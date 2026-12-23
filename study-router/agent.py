"""AI 수업 학습 도우미 — 질문을 범주로 나누고, 범주마다 다른 근거와 형식으로 답하는 라우팅 에이전트.

split_questions(여러 질문을 하나씩) → classify(범주·확신도) → gate(처리 방법) → concept | code_error | practice | out_of_scope | escalate

모델은 내 컴퓨터의 Ollama로 돌린다. API 키가 필요 없고 질문이 밖으로 나가지 않는다."""
import json
import math
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Callable, TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from sklearn.feature_extraction.text import TfidfVectorizer

OLLAMA = os.environ.get("OLLAMA_URL", "http://localhost:11434")
MODEL = os.environ.get("STUDY_MODEL", "qwen3.5:2b")
DATA = Path(__file__).parent / "data"
ROUTES = ["CONCEPT", "CODE_ERROR", "PRACTICE", "OTHER"]
ROUTE_KO = {"CONCEPT": "용어·개념", "CODE_ERROR": "코드 오류", "PRACTICE": "과제·실습", "OTHER": "범위 밖"}


class State(TypedDict, total=False):
    question: str
    route: str          # classify가 고른 범주
    confidence: float
    reason: str
    probs: dict         # 선택지별 확률 (choose 라우터만)
    action: str         # gate가 정한 처리: HANDLE | OUT_OF_SCOPE | ESCALATE | NEED_INFO
    action_reason: str
    ask: str            # 넘길 때 되물을 말
    refs: list          # 처리에 쓴 근거 카드
    result: dict        # 범주마다 모양이 다른 결과
    checked: str        # 결과 검증 기록


# ── 모델 호출 ────────────────────────────────────────────────────────────────
def chat(system: str, user: str, **extra) -> dict:
    body = {"model": MODEL, "think": False, "stream": False, "keep_alive": "30m",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0, "seed": 42, **extra.pop("options", {})}, **extra}
    r = httpx.post(f"{OLLAMA}/api/chat", json=body, timeout=120)
    r.raise_for_status()
    return r.json()


def chat_json(system: str, user: str, fields: dict) -> dict:
    schema = {"type": "object", "properties": fields, "required": list(fields)}
    return json.loads(chat(system, user, format=schema, options={"num_predict": 500})["message"]["content"])


# ── 1. classify: 라우터 세 개. 같은 자리에 바꿔 끼운다 ─────────────────────────
ROUTE_GUIDE = """AI 개발 수업을 듣는 초보 수강생의 질문을 분류한다. 쓰인 단어가 아니라 질문한 사람이 원하는 결과로 판단한다.
- CONCEPT: AI·개발 용어나 개념의 뜻, 이유, 차이를 알고 싶다.
- CODE_ERROR: 실행하다가 오류가 났거나 동작하지 않아서 고치고 싶다. 오류 문장만 붙여 넣은 경우도 여기다.
- PRACTICE: 수업의 과제·실습·퀘스트·프로젝트를 어떻게 하는지 알고 싶다. 시작하는 순서, 주제와 재료 고르기, 채점 시기, README와 보고서 쓰기, 제출 전 확인도 여기다.
- OTHER: 위 셋이 아니다. 일상 대화, 날씨, 투자, 취업, 출석·장려금 같은 행정 문의.
우선순위: 오류가 났다는 말이 있으면 CODE_ERROR. 용어가 들어 있어도 과제를 하는 방법을 물으면 PRACTICE.
예: "가상환경이 뭐였지" → CONCEPT / "SyntaxError 떠" → CODE_ERROR / "보고서에는 뭘 넣어야 해?" → PRACTICE / "주말에 뭐 하지" → OTHER"""

RULES = [
    ("CODE_ERROR", r"error|에러|오류|exception|\b(401|404|429|500)\b|rejected|conflict|안 ?(돼|되|켜)|undefined|traceback"),
    ("PRACTICE", r"과제|실습|퀘스트|프로젝트|제출"),
    ("CONCEPT", r"뭐야|뭐예요|뭔가요|뭐임|무슨 (뜻|의미)|뜻|차이|개념|설명"),
]


def rule_classify(state: State) -> State:
    for route, pattern in RULES:
        m = re.search(pattern, state["question"], re.I)
        if m:
            return {"route": route, "confidence": 0.8, "reason": f"키워드 '{m.group(0)}'"}
    return {"route": "OTHER", "confidence": 0.3, "reason": "걸린 키워드 없음"}


def llm_classify(state: State) -> State:
    """글로 답하는 라우터. 확신도는 모델이 직접 적은 숫자다."""
    try:
        d = chat_json(ROUTE_GUIDE + "\n애매하면 confidence를 0.5보다 낮게 적는다. reason은 한 문장으로 쓴다.", state["question"],
                      {"reason": {"type": "string"}, "route": {"type": "string", "enum": ROUTES}, "confidence": {"type": "number", "minimum": 0, "maximum": 1}})
        return {"route": d["route"], "confidence": float(d["confidence"]), "reason": d["reason"]}
    except (ValueError, KeyError):
        return {"route": "OTHER", "confidence": 0.0, "reason": "모델이 형식에 맞게 답하지 않음"}


def choose_classify(state: State) -> State:
    """선택지를 고르는 라우터. 번호 하나만 답하게 하고, 번호별 확률로 확신도를 계산한다."""
    menu = "\n".join(f"{i} = {r}" for i, r in enumerate(ROUTES, 1))
    out = chat(f"{ROUTE_GUIDE}\n\n{menu}\n번호 하나만 답한다.", state["question"],
               logprobs=True, top_logprobs=20, options={"num_predict": 1})
    top = {t["token"].strip(): t["logprob"] for t in reversed(out["logprobs"][0]["top_logprobs"])}
    raw = [math.exp(top.get(str(i), -20)) for i in range(1, len(ROUTES) + 1)]
    total = sum(raw)
    probs = {r: p / total for r, p in zip(ROUTES, raw)}
    route = max(probs, key=probs.get)
    k = len(ROUTES)
    second = sorted(probs, key=probs.get)[-2]
    return {"route": route, "confidence": (probs[route] - 1 / k) / (1 - 1 / k), "probs": probs,
            "reason": f"{ROUTE_KO[route]} {probs[route]:.0%}, 다음은 {ROUTE_KO[second]} {probs[second]:.0%}"}


# 확실한 단서만 모은 규칙. 넓은 표현(안 돼, 뭐야)은 넣지 않는다
STRONG = {
    "CODE_ERROR": r"[a-z]*error(?![a-z])|에러|오류|exception|traceback|(?<!\d)(?:401|404|429|500)(?!\d)|rejected|conflict|eaddrinuse|already in use|out of memory|blocked by|cannot read|<<<<",
    "PRACTICE": r"과제|실습|퀘스트|제출",
}


MEANING = r"뭐|무ㅓ|뭔|먼지|머야|무슨|뜻|의미|차이|달라|개념|설명|역할|왜"  # 용어 이름과 함께 나올 때만 쓴다


def strong_signals(question: str) -> dict:
    hits = {k: m.group(0) for k, p in STRONG.items() if (m := re.search(p, question, re.I))}
    if re.search(MEANING, question) and (named := find_terms(question, 1)):
        hits["CONCEPT"] = named[0]["term"]
    return hits


def hybrid_classify(state: State) -> State:
    """확실한 단서가 한 범주에서만 나오면 규칙으로 정하고, 나머지는 choose에게 맡긴다."""
    hits = strong_signals(state["question"])
    if (word := hits.get("CODE_ERROR")) and "PRACTICE" not in hits and not re.fullmatch(GENERIC, word, re.I):
        hits = {"CODE_ERROR": word}  # 오류 이름이 있으면 "왜", "뭐야"라고 물어도 코드 오류가 먼저다
    if len(hits) == 1:
        [(route, word)] = hits.items()
        return {"route": route, "confidence": 0.95, "reason": f"확실한 단서 '{word}' (규칙)"}
    return choose_classify(state)


CLASSIFIERS: dict[str, Callable] = {"rule": rule_classify, "llm": llm_classify, "choose": choose_classify, "hybrid": hybrid_classify}


# ── 2. gate: 사람에게 넘길지 정한다. 분류와 따로 둔다 ─────────────────────────
THRESHOLD = {"rule": 0.5, "llm": 0.5, "choose": 0.5, "hybrid": 0.5}
POINTER = r"이거|이건|이게|그거|그건|그게|저거|이 부분|이렇게|아까|방금|저번에|어제 말한|지난번|[이그] (?:에러|오류|과제|실습|문제|코드)|\d+번"
GENERIC = r"에러|오류|error|exception|과제|실습|퀘스트|제출"  # 이 말만으로는 무엇인지 알 수 없다
ERROR_TALK = r"에러|오류|안 ?(돼|되|됨|켜)|이상해|왜 이래"
WHERE = {"CONCEPT": "용어의 뜻이 궁금한가요", "CODE_ERROR": "오류를 고치고 싶은가요", "PRACTICE": "과제 하는 방법이 궁금한가요", "OTHER": "수업과 다른 질문인가요"}


COMMON = {"어떻게", "전에", "없다고", "나옴", "없음", "이름", "만들기", "하기", "사용", "있는데", "생김", "확인", "공통", "너무", "페이지를", "찾을", "이미", "꺼냄", "비어", "있음"}


def card_words() -> set:
    """카드의 제목과 신호에서 뽑은, 무엇인지 알려 주는 낱말."""
    text = " ".join(f"{i['title']} {i['signal']}" for n in ("practice", "errors") for i in cards(n)[0] if i["title"] != COMMON_CARD)
    return {w for w in re.findall(r"[가-힣A-Za-z][가-힣A-Za-z0-9.]+", text) if w not in COMMON and not re.search(GENERIC, w, re.I)}


SUBMIT = r"README|리드미|REPORT(?:\.md)?|보고서|제출"  # 어느 과제에나 있는 말이라 과제 이름이 되지 못한다
COMMON_CARD = "제출 전 공통 점검"


def is_specific(question: str) -> bool:
    """무엇에 대한 질문인지 문장만 보고 알 수 있는가."""
    if "PRACTICE" in strong_signals(question):
        question = re.sub(SUBMIT, " ", question, flags=re.I)
    bare = re.sub(f"{POINTER}|{GENERIC}", " ", question, flags=re.I)
    error = re.search(STRONG["CODE_ERROR"], question, re.I)
    return bool(re.search(r"\d\d-\d\d", question) or find_terms(bare, 1)
                or (error and not re.fullmatch(GENERIC, error.group(0), re.I))
                or any(w.lower() in bare.lower() for w in card_words()))


def unclear(question: str) -> tuple[str, str] | None:
    """사람이 봐야 하는 이유와 되물을 말. 그대로 답해도 되면 None."""
    hits = strong_signals(question)
    if is_specific(question):
        return None
    pointer = re.search(POINTER, question)
    word = pointer.group(0) if pointer else ""
    this = {"이": "이거", "그": "그거", "저": "저거"}.get(word[:1], "") if re.fullmatch(r"[이그저][거건게]", word) else ""
    if re.search(ERROR_TALK, question):
        lead = "말한 그 오류가 어떤 것인가요?" if pointer else "어떤 오류가 났나요?"
        return "어떤 오류인지 알 수 없음", f"{lead} 화면에 나온 오류 문장의 마지막 줄을 붙여 넣어 주세요. 오류 문장이 없다면 무엇을 했을 때 어떻게 됐는지 적어 주세요."
    if "PRACTICE" in hits:
        lead = f"'{this}'가 무엇인가요?" if this else "어떤 과제인가요?"
        return "어떤 과제인지 알 수 없음", f"{lead} 과제 이름이나 교안 번호를 적어 주세요."
    if pointer:
        lead = f"'{this}'가 무엇인가요?" if this else "무엇에 대한 이야기인가요?"
        return "무엇을 가리키는지 알 수 없음", f"{lead} 용어 이름이나 오류 문장, 과제 이름을 적어 주세요."
    if not hits and len(norm(question)) <= 3:
        return "질문이 너무 짧음", "무엇을 도와드릴까요? 궁금한 용어, 오류 문장, 과제 이름 가운데 하나를 적어 주세요."
    return None


def split_questions(text: str) -> list[str]:
    """한 번에 적은 여러 질문을 순서대로 나눈다. 혼자서는 무슨 질문인지 알 수 없는 조각은 앞 질문에 다시 붙인다."""
    pieces = [p for p in re.split(r"(?<=[?!.])\s+|\n+|\s+(?=그리고 )|(?<=주고)\s+|(?<=싶고)\s+|(?<=[은는인뭔]지랑)\s+", text.strip()) if p.strip()]
    parts, topics = [], []
    for piece in pieces:
        hits = strong_signals(piece)
        route = next((k for k in ("CODE_ERROR", "PRACTICE", "CONCEPT") if k in hits), None)
        topic = (route, "" if route == "PRACTICE" else hits.get(route)) if route and (piece.startswith("그리고 ") or is_specific(piece)) else None  # '그리고' 뒤가 애매하면 그 질문만 되묻는다
        # '그리고'로 이어진 온전한 질문은 수업 밖 이야기라도 따로 본다
        if not topic and re.match(r"그리고 ", piece) and not find_terms(piece, 1) and "또 " not in piece:
            guess = choose_classify({"question": piece})
            if guess["route"] == "OTHER" and guess["confidence"] >= 0.8:
                topic = ("OTHER", piece)
        last = topics[-1] if topics else None
        vague_error = last and topic and last[0] == topic[0] == "CODE_ERROR" and re.fullmatch(GENERIC, last[1], re.I)  # "에러 나. KeyError래"는 한 질문
        if parts and (topic is None or topic in topics or last is None or vague_error):
            parts[-1] += " " + piece
            topics[-1] = topic if vague_error else last or topic
        else:
            parts.append(piece); topics.append(topic)
    return [re.sub(r"^그리고 |\s(아|음)$", "", p).strip() for p in parts]


def make_gate(threshold: float):
    def gate(state: State) -> State:
        if found := unclear(state["question"]):
            return {"action": "ESCALATE", "action_reason": found[0], "ask": found[1]}
        if state["confidence"] < threshold:
            return {"action": "ESCALATE", "action_reason": f"확신도 {state['confidence']:.2f}가 기준 {threshold}보다 낮음"}
        if state["route"] == "OTHER":
            return {"action": "OUT_OF_SCOPE", "action_reason": "수업 질문이 아님"}
        return {"action": "HANDLE", "action_reason": f"{ROUTE_KO[state['route']]} 처리로 보냄"}
    return gate


# ── 3. 근거 찾기: 범주마다 다른 자료에서만 찾는다 ─────────────────────────────
def norm(s: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", s.lower())


@lru_cache
def terms() -> list[dict]:
    items = json.loads((DATA / "terms.json").read_text())
    for t in items:
        names = {t["term"], re.sub(r"\(.*?\)", "", t["term"]), re.sub(r"\(.*?\)", "", t["ko"]), t["id"]}
        t["names"] = sorted({norm(n) for n in names if len(norm(n)) >= 2}, key=len, reverse=True)
    return items


def find_terms(question: str, limit: int = 2) -> list[dict]:
    """질문에 이름이 그대로 나온 용어를 찾는다. 긴 이름이 먼저고, 이미 쓴 글자는 다시 쓰지 않는다."""
    q, found = norm(question), []
    for name, t in sorted(((n, t) for t in terms() for n in t["names"]), key=lambda x: -len(x[0])):
        if name in q and t["id"] not in [f["id"] for f in found]:
            found.append({**t, "at": q.index(name)})
            q = q.replace(name, "·" * len(name))
    return sorted(found, key=lambda t: t["at"])[:limit]


@lru_cache
def cards(name: str):
    text = re.sub(r"<!--.*?-->", "", (DATA / f"{name}.md").read_text(), flags=re.S)
    items = []
    for block in text.split("\n## ")[1:]:
        title, *lines = block.strip().split("\n")
        fields = dict(l.split(": ", 1) for l in lines if ": " in l)
        items.append({"title": title, "signal": fields.pop("신호"), "term": fields.pop("용어", ""), "fields": fields})
    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True)
    return items, vec, vec.fit_transform([f"{i['title']} {i['signal']} {i['signal']}" for i in items])


def find_card(name: str, question: str, floor: float = 0.08, skip: str = ""):
    items, vec, matrix = cards(name)
    scores = (matrix @ vec.transform([question]).T).toarray().ravel()
    scores[[i["title"] == skip for i in items]] = 0
    best = scores.argmax()
    return items[best] if scores[best] >= floor else None


# ── 4. 범주별 처리: 근거도 결과 형식도 다르다 ─────────────────────────────────
TONE = "처음 배우는 사람에게 말하듯 쉬운 한국어 '~요'체로 쓴다. 아래 자료에 있는 내용만 쓰고, 없는 내용은 지어내지 않는다."
S = {"type": "string"}


def need_info(ask: str) -> State:
    return {"action": "NEED_INFO", "action_reason": "맞는 근거 자료를 찾지 못함", "refs": [], "result": {"되묻기": ask}}


def verify(result: dict, source: str, question: str) -> list[str]:
    """결과의 숫자·코드·영어 낱말이 근거나 질문에 있는지 본다. 없는 것을 돌려준다."""
    base = (source + " " + question).lower()
    text = " ".join(result.values()).lower()
    return sorted({t for t in re.findall(r"[a-z][a-z0-9_.\-]{2,}|\d+", text) if t.strip(".-") not in base})


def write(state: State, system: str, source: str, fields: dict, fallback: dict) -> State:
    """모델로 쓰고 검증한다. 근거에 없는 값이나 어긋난 말투가 있으면 fallback(자료 원문)을 쓴다."""
    try:
        result = chat_json(f"{system}\n{TONE}\n\n[자료]\n{source}", state["question"], fields)
        extra = verify(result, source, state["question"])
        rude = [v for v in result.values() if not re.search(r"(요|죠)[.!?)\"'\s]*$", v)]
        if not extra and not rude:
            return {"result": result, "checked": "근거 대조 통과"}
        why = f"근거에 없는 표현({', '.join(extra[:3])})" if extra else "말투나 형식이 맞지 않는 문장"
    except ValueError:
        why = "읽을 수 없는 형식"
    return {"result": fallback, "checked": f"{why}이 있어 모델 문장을 빼고 자료 원문만 보여 줌"}


def concept(state: State) -> State:
    found = find_terms(state["question"])
    if not found:
        return need_info("어떤 용어가 궁금한가요? 용어 이름을 그대로 적어 주세요.")
    source = "\n\n".join(f"용어: {t['term']} ({t['ko']})\n뜻: {t['def']}\n쉬운 설명: {t['easy']}\n예: {t['ex']}" for t in found)
    out = write(state, "용어 질문에 답한다. '쉬운 설명'은 질문에 맞춰 두세 문장으로 쓰고, 용어가 둘이면 차이를 설명한다. '예시'는 한 문장으로 쓴다.",
                source, {"쉬운 설명": S, "예시": S},
                {"쉬운 설명": "\n".join(t["easy"] for t in found), "예시": found[0]["ex"]})
    meaning = "\n".join(f"{t['term']}: {t['def']}" for t in found)  # 뜻은 모델이 고쳐 쓰지 않고 사전 그대로 보여 준다
    related = ", ".join(dict.fromkeys(r for t in found for r in t["related"] if r not in [f["term"] for f in found]))
    out["result"] = {"사전 뜻": meaning, **out["result"], "함께 볼 용어": related or "없음"}
    return {**out, "refs": [{"id": t["id"], "title": f"{t['term']} ({t['ko']})", "from": f"용어 사전 · 교안 {t['src']}"} for t in found]}


def card_handler(name: str, label: str, system: str, mapping: dict, ask: str):
    def handle(state: State) -> State:
        question, submit = state["question"], None
        if name == "practice" and re.search(SUBMIT, question, re.I):
            submit = next(c for c in cards(name)[0] if c["title"] == COMMON_CARD)
            question = re.sub(SUBMIT, " ", question, flags=re.I)
        card = find_card(name, question, skip=COMMON_CARD) or submit  # 과제 카드가 먼저, 공통 점검은 그다음
        if not card:
            return need_info(ask)
        steps = {k: card["fields"][v] for k, v in mapping.items()}
        if word := next((t for t in terms() if t["id"] == card["term"]), None):
            steps["알아 둘 용어"] = f"{word['ko']}: {word['def']}"
        if submit and card is not submit:
            steps["제출할 때"] = f"{submit['fields']['첫걸음']} {submit['fields']['확인']}"
        ref = {"id": re.split(r"[(,]", card["title"])[0].strip(), "title": card["title"], "from": label}
        if not system:  # 모델을 쓰지 않는 범주
            return {"result": steps, "checked": "모델을 쓰지 않고 카드 원문만 보여 줌", "refs": [ref]}
        source = f"제목: {card['title']}\n" + "\n".join(f"{k}: {v}" for k, v in card["fields"].items())
        # 단계 안내는 카드 원문 그대로 보여 준다. 모델은 질문에 맞춘 한마디만 쓰고, 검증에 걸리면 그 칸을 뺀다
        out = write(state, system, source, {"한마디": S}, {})
        if any(norm(v) in norm(out["result"].get("한마디", "")) for v in steps.values()):
            out["result"] = {}  # 바로 아래 칸을 그대로 되풀이하는 한마디는 뺀다
        out["result"] = {**out["result"], **steps}
        return {**out, "refs": [ref]}
    return handle


code_error = card_handler("errors", "코드 오류 카드",
    "",  # 모델이 원인을 반대로 바꿔 말한 적이 있어, 오류는 카드 원문만 쓴다
    {"원인": "원인", "확인할 것": "확인", "고치는 법": "해결"},
    "어떤 오류가 났나요? 화면에 나온 오류 문장의 마지막 줄을 그대로 붙여 넣어 주세요.")
practice = card_handler("practice", "과제·실습 카드",
    "과제 질문에 답한다. '한마디'에 질문이 물은 것에 대한 답을 자료에서 골라 한 문장으로 쓴다. 과제를 대신 풀거나 코드를 쓰지 않는다.",
    {"먼저 정할 것": "먼저 정할 것", "첫걸음": "첫걸음", "스스로 확인": "확인"},
    "어떤 과제인가요? 교안 번호나 과제 이름을 함께 적어 주세요.")


def out_of_scope(state: State) -> State:
    return {"refs": [], "result": {"안내": "AI 수업의 용어, 코드 오류, 과제 질문만 도와드려요. 출석이나 행정 문의는 과정 운영 담당자에게 해 주세요."}}


def escalate(state: State) -> State:
    ask = state.get("ask")
    if not ask:  # 확신도가 낮아서 넘긴 경우: 가장 그럴듯한 범주가 맞는지 묻는다
        probs = state.get("probs") or {state["route"]: 1}
        top = sorted((k for k in probs if k != "OTHER"), key=probs.get, reverse=True) or ["CONCEPT"]
        ask = f"{WHERE[top[0]]}, 아니면 다른 이야기인가요? 무엇에 대한 질문인지 이름을 넣어 적어 주세요."
    return {"refs": [], "result": {"되묻기": ask}}


# ── 그래프 ───────────────────────────────────────────────────────────────────
def build(router: str = "hybrid", threshold: float | None = None, handle: bool = True):
    """router만 바꾸면 분류 방법이 바뀐다. handle=False면 gate까지만 실행한다(분류 채점용)."""
    g = StateGraph(State)
    g.add_node("classify", CLASSIFIERS[router])
    g.add_node("gate", make_gate(THRESHOLD[router] if threshold is None else threshold))
    g.add_edge(START, "classify")
    g.add_edge("classify", "gate")
    if not handle:
        g.add_edge("gate", END)
        return g.compile()
    nodes = {"CONCEPT": concept, "CODE_ERROR": code_error, "PRACTICE": practice, "OUT_OF_SCOPE": out_of_scope, "ESCALATE": escalate}
    for name, fn in nodes.items():
        g.add_node(name.lower(), fn)
        g.add_edge(name.lower(), END)
    g.add_conditional_edges("gate", lambda s: s["route"] if s["action"] == "HANDLE" else s["action"], {n: n.lower() for n in nodes})
    return g.compile()


if __name__ == "__main__":
    import sys
    graph = build()
    for part in split_questions(" ".join(sys.argv[1:]) or "holdout 검증이 뭐야?"):
        print(json.dumps(graph.invoke({"question": part}), ensure_ascii=False, indent=1))
