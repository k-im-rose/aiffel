"""AI 뉴스레터 에이전트 — 수집부터 발행까지.

다섯 노드를 LangGraph 그래프로 이어 하루치 AI 소식을 모으고(collect),
중요한 다섯 건을 고르고(select), 브리핑을 쓰고(report), 받은 요약과 대조해
검수한 뒤(verify), Discord로 발행한다(publish).

필요한 환경 변수
    OPENAI_API_KEY       선별·작성·검수에 쓰는 OpenAI 키 (코드에 적지 않는다)
    DISCORD_WEBHOOK_URL  발행할 Discord 웹훅 주소 (코드에 적지 않는다)
    NEWSLETTER_HOURS     최근 몇 시간의 기사를 모을지 (기본 168 = 최근 일주일)
    DRY_RUN              "0"일 때만 실제로 보낸다 (그 외에는 내용만 출력)
"""

import json
import operator
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Annotated, TypedDict

import feedparser
import requests
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from openai import OpenAI
from pydantic import BaseModel, Field

# ─────────────────────────────────────────────────────────────
# 공통 설정
# ─────────────────────────────────────────────────────────────

# 누가 요청하는지 알리는 이름표. 없으면 요청을 거절하는 사이트가 있다
UA = {"User-Agent": "Mozilla/5.0 (newsletter-agent)"}

KST = timezone(timedelta(hours=9))      # 한국 시간

MIN_SUMMARY = 60                        # 브리핑을 쓰려면 요약이 이 정도는 있어야 한다고 정한 글자 수

MODEL = "gpt-4.1-mini"                  # 선별, 요약, 검수에 함께 쓰는 모델

DEFAULT_HOURS = 168                     # 기본값은 최근 일주일치


def llm() -> OpenAI:
    """OpenAI 클라이언트를 처음 필요할 때 만든다.

    키는 환경 변수에서만 읽는다. 수집 함수만 시험할 때는 키 없이도 import할 수 있도록
    클라이언트를 모듈을 읽는 시점이 아니라 호출하는 시점에 만든다.
    """
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = OpenAI()              # OPENAI_API_KEY 환경 변수를 자동으로 읽는다
    return _CLIENT


_CLIENT = None


def default_hours() -> int:
    """최근 몇 시간의 기사를 모을지. 환경 변수 NEWSLETTER_HOURS가 있으면 그 값을 쓴다."""
    raw = os.environ.get("NEWSLETTER_HOURS", "").strip()
    try:
        return int(raw) if raw else DEFAULT_HOURS
    except ValueError:
        return DEFAULT_HOURS


# ─────────────────────────────────────────────────────────────
# State: 다섯 노드가 함께 읽고 쓰는 칸
# Annotated[list, operator.add]가 붙은 칸은 새 값이 오면 덮어쓰지 않고 뒤에 이어 붙인다
# 여러 곳에서 값이 들어오는 drafted와 log에만 붙인다
# ─────────────────────────────────────────────────────────────

class Brief(TypedDict):
    hours:     int                              # 최근 몇 시간의 기사를 모을지
    collected: list                             # ① 수집한 기사
    picked:    list                             # ② 선별한 기사
    drafted:   Annotated[list, operator.add]    # ③ 요약한 초안
    verified:  list                             # ④ 검수를 통과한 기사
    log:       Annotated[list, operator.add]    # 노드마다 남기는 기록


# ─────────────────────────────────────────────────────────────
# RSS·API 읽기 도구
# ─────────────────────────────────────────────────────────────

SOURCES = [
    ("OpenAI",     "https://openai.com/blog/rss.xml"),
    ("Google AI",  "https://blog.google/technology/ai/rss/"),
    ("TechCrunch", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("The Verge",  "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("AI타임스",    "https://www.aitimes.com/rss/allArticle.xml"),
]


def strip_tags(s: str) -> str:
    """<p> 같은 HTML 태그를 지우고 글자만 남긴다."""
    return re.sub(r"<[^>]+>", "", s or "").strip()


def published_at(entry):
    """글이 올라온 시각을 돌려준다. 날짜가 없으면 None."""
    t = entry.get("published_parsed")
    if not t:
        return None
    # 시간대를 적지 않은 소스(AI타임스)는 한국 시간으로 읽는다
    # 그대로 두면 세계 표준시로 읽혀 아홉 시간 어긋난다
    has_zone = re.search(r"(Z|[A-Z]{3}|[+-]\d{2}:?\d{2})$", (entry.get("published") or "").strip())
    return datetime(*t[:6], tzinfo=timezone.utc if has_zone else KST)


def load_feed(url: str):
    """피드를 내려받아 글 목록을 돌려준다."""
    r = requests.get(url, headers=UA, timeout=20)
    r.raise_for_status()                # 404나 403이면 여기서 에러를 낸다
    return feedparser.parse(r.content).entries


def intro_text(entry) -> str:
    """RSS 글 한 건에서 기사 소개 글을 꺼낸다.

    피드마다 소개 글을 넣는 칸이 다르다. content 칸에 글이 들어 있으면 그 칸을 쓰고,
    칸이 없거나 비어 있으면 summary 칸을 쓴다.
    """
    content = strip_tags(entry["content"][0]["value"]) if entry.get("content") else ""
    return content or strip_tags(entry.get("summary", ""))


def link_key(url: str) -> str:
    """같은 글인지 비교할 때 쓸 주소를 만든다.

    ?utm_source=... 같은 추적용 꼬리표를 떼고 비교해야 같은 글을 알아볼 수 있다.
    ? 뒤를 모두 지우면 안 된다. AI타임스는 ?idxno=번호로 기사를 구분한다.
    """
    return re.sub(r"utm_\w+=[^&]*&?", "", url).rstrip("?&/")


def drop_duplicates(items: list) -> list:
    """주소가 같은 글은 처음 나온 하나만 남긴다."""
    first = {}
    for it in items:
        first.setdefault(link_key(it["url"]), it)
    return list(first.values())


def from_rss(hours: int):
    """RSS에서 최근 글을 모아 (기사 목록, 응답이 없던 소스의 이름)을 돌려준다."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)     # 이 시각보다 오래된 글은 버린다
    items, dead = [], []
    for name, url in SOURCES:
        try:
            entries = load_feed(url)
        except Exception:
            dead.append(name)           # 한 곳이 실패해도 멈추지 않고, 이름을 적어 둔다
            continue
        for e in entries:
            at = published_at(e)
            if not at or at < cutoff:   # 날짜가 없거나 오래된 글은 건너뛴다
                continue
            # 소스가 달라도 기사 한 건의 모양은 항상 같다
            # summary에는 정한 규칙으로 꺼낸 소개 글을 담고, 브리핑의 근거가 되므로 1000자까지 남긴다
            items.append({"title": e.title, "url": e.link, "source": name, "at": at,
                          "summary": intro_text(e)[:1000]})
    return items, dead


def from_hf_papers(hours: int, min_upvotes: int = 10) -> list:
    """Hugging Face Daily Papers에서 추천을 많이 받은 논문을 가져온다."""
    r = requests.get("https://huggingface.co/api/daily_papers", headers=UA, timeout=20,
                     params={"limit": 50})
    r.raise_for_status()

    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    items = []
    for x in r.json():
        p = x["paper"]
        # 논문을 발표한 날이 아니라 Daily Papers에 소개된 날을 기준으로 거른다
        at = datetime.fromisoformat(p["submittedOnDailyAt"].replace("Z", "+00:00"))
        # 이 요청에는 기간과 추천 수 조건을 붙이지 않았으므로 받은 뒤에 거른다
        if at < cutoff or p.get("upvotes", 0) < min_upvotes:
            continue
        items.append({"title": p["title"],
                      "url": f"https://huggingface.co/papers/{p['id']}",   # 번호로 주소를 만든다
                      "source": "HF Papers", "at": at, "summary": p.get("summary", "")[:1000]})
    return items


# 이름과 함수를 짝지어 둔다. 다른 API를 더할 때는 여기에 한 줄을 추가한다
API_SOURCES = [("HF Papers", from_hf_papers)]


def collect_log(hours: int, items: list, dead: list) -> str:
    """수집 결과를 로그 한 줄로 만든다."""
    line = f"① 수집   최근 {hours}시간 · {len(items)}건"
    return line + (f" · 응답 없음 {dead}" if dead else "")


# ─────────────────────────────────────────────────────────────
# ① 수집 노드: RSS + API
# ─────────────────────────────────────────────────────────────

def collect(s: Brief) -> dict:
    items, dead = from_rss(s["hours"])           # 1) RSS에서 모은다
    for name, fetch in API_SOURCES:              # 2) API에서 모아 뒤에 붙인다
        try:
            items += fetch(s["hours"])
        except Exception:
            dead.append(name)                    # RSS와 똑같이 실패한 곳의 이름을 남긴다
    items = drop_duplicates(items)               # 3) 모두 합친 다음 중복을 거른다
    return {"collected": items, "log": [collect_log(s["hours"], items, dead)]}


# ─────────────────────────────────────────────────────────────
# ② 선별 노드: 예선(40건 → 8건)과 본선(→ 5건)
# ─────────────────────────────────────────────────────────────

BATCH = 40         # 예선에서 한 번에 비교할 기사 수
PASS = 8           # 예선 묶음마다 통과시킬 기사 수
TARGET = 5         # 최종으로 고를 기사 수

# 무엇을 중요하게 볼지 정하는 기준. 예선과 본선이 같은 기준을 쓴다
CRITERIA = ("독자는 AI를 실제 제품에 붙이는 국내 개발팀입니다.\n"
            "- 이번 주 일하는 방식이 바뀔 만한가\n"
            "- 지금 쓰는 도구와 API의 가격, 한도, 정책이 실제로 변했나\n"
            "버릴 것: 발표 예정이나 로드맵만 있는 소식, 업무 협약, 투자 유치, 수상 같은 홍보성 소식")


class Pick(BaseModel):
    """고른 기사 한 건에 대해 받을 칸."""
    index: int = Field(description="후보 목록에서의 번호")
    reason: str = Field(description="왜 골랐는지 한 문장")
    event: str = Field(description="이 기사가 다루는 사건을 짧은 이름으로. 같은 사건이면 같은 이름")


class Shortlist(BaseModel):
    """고른 기사 여러 건을 담는 목록."""
    picks: list[Pick]


def ask_picks(items: list, n: int) -> list:
    """기사 목록을 한 번에 보여 주고 중요한 순서대로 n건을 고르게 한다."""
    listing = "\n".join(f"{i}. [{it['source']}] {it['title']}" for i, it in enumerate(items))
    out = llm().chat.completions.parse(
        model=MODEL, temperature=0,
        messages=[{"role": "system", "content":
                   f"{CRITERIA}\n\n아래 목록을 서로 비교해 중요한 순서대로 {n}건을 고르세요. "
                   "같은 사건을 다룬 기사는 하나만 고르세요."},
                  {"role": "user", "content": listing}],
        response_format=Shortlist).choices[0].message.parsed
    # 목록에 없는 번호를 답할 수 있으므로 확인하고, 부탁한 건수까지만 쓴다
    return [items[p.index] for p in out.picks if 0 <= p.index < len(items)][:n]


def select(s: Brief) -> dict:
    items = s["collected"]
    if not items:                                  # 모은 기사가 없으면 고를 것도 없다
        return {"picked": [], "log": ["② 선별   0건"]}

    # 예선: 40건씩 잘라 묶음마다 8건을 남긴다
    survivors = []
    for i in range(0, len(items), BATCH):
        survivors += ask_picks(items[i:i + BATCH], PASS)

    # 본선: 예선을 통과한 기사를 한 번에 비교해 5건을 고른다
    finals = ask_picks(survivors, TARGET)
    return {"picked": finals,
            "log": [f"② 선별   {len(items)} → 예선 {len(survivors)} → {len(finals)}건"]}


# ─────────────────────────────────────────────────────────────
# ③ 작성 노드: 기사마다 브리핑 세 칸
# ─────────────────────────────────────────────────────────────

class Draft(BaseModel):
    """브리핑을 받을 세 칸."""
    headline: str = Field(description="20자 내외의 한국어 헤드라인")
    summary: str = Field(description="받은 요약의 내용을 한국어 한두 문장으로. ~합니다체, 과장 없이 건조하게")
    why: str = Field(description="국내 개발팀에게 왜 중요한지 한국어 한 문장")


# 누구를 위해 어떤 말투로 쓸지, 무엇을 근거로 쓸지 정한다
WRITER = ("당신은 국내 개발팀을 위한 AI 뉴스레터 기자입니다.\n"
          "아래 기사의 제목과 요약만 읽고 헤드라인, 요약, 왜 중요한지를 쓰세요.\n"
          "요약에 없는 숫자, 이름, 날짜, 사실은 쓰지 마세요.\n"
          "'주목된다', '기대를 모은다' 같은 기자체 표현은 쓰지 마세요.")


def draft(title: str, given: str) -> Draft:
    """기사 제목과 받은 요약을 읽고 세 칸짜리 브리핑을 쓴다."""
    return llm().chat.completions.parse(
        model=MODEL, temperature=0,
        messages=[{"role": "system", "content": WRITER},
                  {"role": "user", "content": f"[제목]\n{title}\n\n[요약]\n{given}"}],
        response_format=Draft).choices[0].message.parsed


class ReportIn(TypedDict):
    """report 하나가 받는 입력. 전체 State가 아니라 기사 한 건만 받는다."""
    item: dict


def fan_report(s: Brief):
    """select가 끝난 뒤 어디로 갈지 정한다."""
    if not s["picked"]:
        return "publish"                 # 고른 기사가 없으면 바로 발행으로 간다
    # Send("노드 이름", 그 노드에 줄 입력)을 기사 수만큼 만든다
    return [Send("report", {"item": it}) for it in s["picked"]]


def report(s: ReportIn) -> dict:
    """기사 한 건의 받은 요약으로 세 칸짜리 브리핑을 쓴다."""
    it = s["item"]
    given = it["summary"]
    if len(given) < MIN_SUMMARY:
        return {"drafted": [], "log": [f"③ 작성   {it['source']} · 제외 (요약 {len(given)}자)"]}
    d = draft(it["title"], given)
    # summary 칸은 새로 쓴 한국어 요약으로 바뀌므로, 검수에 쓸 받은 요약은 given에 따로 남긴다
    # drafted에는 리듀서가 붙어 있어 여러 report의 결과가 차례로 이어 붙는다
    return {"drafted": [{**it, "given": given, **d.model_dump()}],
            "log": [f"③ 작성   {it['source']} · 요약 {len(given)}자"]}


# ─────────────────────────────────────────────────────────────
# ④ 검수 노드: 브리핑이 받은 요약에서 뒷받침되는지 뜻으로 대조한다
# ─────────────────────────────────────────────────────────────

class Verdict(BaseModel):
    """검수 결과를 받을 칸."""
    ok: bool = Field(description="브리핑이 받은 요약에 근거하면 true")
    problems: list[str] = Field(description="받은 요약에 근거가 없는 부분. 없으면 빈 목록")


CHECKER = ("뉴스 브리핑이 받은 요약에서 뒷받침되는지 판정하세요.\n"
           "- 헤드라인과 요약: 받은 요약에 있는 내용만 담아야 합니다.\n"
           "- why: 받은 요약에서 이끌어 낸 해석과 권고는 괜찮습니다. "
           "받은 요약에 없는 숫자, 이름, 날짜, 출시 여부 같은 사실을 새로 주장하면 문제입니다.\n"
           "번역이나 단위 환산은 문제가 아닙니다.")


def check(d: dict) -> Verdict:
    """브리핑 한 건을 받은 요약과 대조한다. why까지 함께 본다."""
    return llm().chat.completions.parse(
        model=MODEL, temperature=0,
        messages=[{"role": "system", "content": CHECKER},
                  {"role": "user", "content": f"[받은 요약]\n{d['given']}\n\n[헤드라인]\n{d['headline']}\n\n"
                                              f"[요약]\n{d['summary']}\n\n[why]\n{d['why']}"}],
        response_format=Verdict).choices[0].message.parsed


def verify(s: Brief) -> dict:
    kept, log = [], []
    for d in s["drafted"]:                     # 다섯 건 정도라 차례로 검사한다
        v = check(d)
        if v.ok:
            kept.append(d)
        else:
            log.append(f"   불합격 {d['source']} · {d['headline']} · {v.problems}")
    return {"verified": kept,
            "log": [f"④ 검수   {len(s['drafted'])} → {len(kept)}건"] + log}


# ─────────────────────────────────────────────────────────────
# ⑤ 발행 노드: Discord 카드 만들기와 보내기
# ─────────────────────────────────────────────────────────────

# Discord가 정한 한도. 넘으면 전송이 실패한다
TITLE_MAX, DESC_MAX, EMBED_MAX = 256, 4096, 10
TOTAL_MAX = 5800                     # 실제 한도는 6000자이고, 조금 여유를 둔다


def embed_size(embeds: list) -> int:
    """카드 전체의 글자 수를 센다."""
    return sum(len(e["title"]) + len(e["description"]) + len(e.get("footer", {}).get("text", ""))
               for e in embeds)


def build_embeds(day: str, articles: list) -> list:
    """기사 목록을 Discord 카드 목록으로 바꾼다."""
    if not articles:                 # 기사가 없는 날에도 한 장은 보낸다
        return [{"title": f"🗞️ {day}", "description": "오늘은 새 소식이 없습니다."}]

    # 첫 장은 머리말이고, 그다음부터 기사 한 건에 카드 한 장이다
    embeds = [{"title": f"🗞️ {day} · AI 브리핑",
               "description": f"오늘은 {len(articles)}건을 골랐습니다."}]
    for i, a in enumerate(articles, 1):
        embeds.append({
            "title": f"{i}. {a['headline']}"[:TITLE_MAX],
            "description": f"{a['summary']}\n\n💡 **{a['why']}**"[:DESC_MAX],
            "url": a["url"],         # 제목을 누르면 원문으로 간다
            "footer": {"text": f"{a['source']} · {a['when']}"},
        })

    # 한도를 넘으면 뒤에 있는 기사부터 뺀다
    while len(embeds) > EMBED_MAX or embed_size(embeds) > TOTAL_MAX:
        embeds.pop()
    return embeds


def send(day: str, articles: list, dry_run: bool = True) -> bool:
    """카드를 만들어 보낸다. dry_run이면 보내지 않고 내용만 출력한다."""
    embeds = build_embeds(day, articles)
    webhook = os.environ.get("DISCORD_WEBHOOK_URL")
    if dry_run or not webhook:
        print(f"[dry-run] embed {len(embeds)}개 · 보내지 않음")
        print(json.dumps(embeds, ensure_ascii=False, indent=2))
        return False
    r = requests.post(webhook, json={"username": "편집실", "embeds": embeds}, timeout=20)
    r.raise_for_status()             # 전송에 실패하면 에러를 내서 바로 알 수 있게 한다
    return True


def publish(s: Brief) -> dict:
    # 받은 요약(given)처럼 발행에 필요 없는 값은 빼고 넘긴다
    articles = [{"headline": a["headline"], "summary": a["summary"], "why": a["why"],
                 "url": a["url"], "source": a["source"],
                 "when": a["at"].astimezone(KST).strftime("%m-%d %H:%M")}      # 한국 시간으로 바꾼다
                for a in s["verified"]]
    today = datetime.now(KST).strftime("%Y-%m-%d")

    # DRY_RUN이 "0"일 때만 실제로 보낸다. 설정하지 않으면 보내지 않는다
    sent = send(today, articles, dry_run=os.environ.get("DRY_RUN", "1") != "0")

    count = f"{len(articles)}건" if articles else "새 소식 없음"
    return {"log": [f"⑤ 발행   {count} · {'보냄' if sent else 'dry-run'}"]}


# ─────────────────────────────────────────────────────────────
# 그래프
# ─────────────────────────────────────────────────────────────

# 실행할 때 처음 넣는 State
INIT = {"hours": DEFAULT_HOURS, "collected": [], "picked": [], "drafted": [], "verified": [], "log": []}


def build():
    """다섯 노드를 순서대로 잇는다. select 다음만 갈래가 있다(report 여러 개 또는 publish)."""
    g = StateGraph(Brief)
    for name in ("collect", "select", "report", "verify", "publish"):
        g.add_node(name, globals()[name])
    g.add_edge(START, "collect")
    g.add_edge("collect", "select")
    g.add_conditional_edges("select", fan_report, ["report", "publish"])   # 갈 수 있는 노드를 적는다
    g.add_edge("report", "verify")       # report가 모두 끝나면 verify가 한 번 실행된다
    g.add_edge("verify", "publish")
    g.add_edge("publish", END)
    return g


def run(hours: int | None = None) -> dict:
    """그래프를 실행한다. hours를 주지 않으면 환경 변수나 기본값(최근 일주일)을 쓴다."""
    return build().compile().invoke({**INIT, "hours": default_hours() if hours is None else hours})


if __name__ == "__main__":
    result = run()
    for line in result["log"]:
        print(line)

    # 어디에서 몇 건이 왔는지 센다
    if result["collected"]:
        print()
        for source, n in Counter(it["source"] for it in result["collected"]).most_common():
            print(f"{source}: {n}건")
