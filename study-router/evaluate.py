"""평가셋 채점.
  python evaluate.py route dev [이름]     라우터 비교 (정확도·macro F1·혼동 행렬·넘기기)
  python evaluate.py answer dev [이름]    범주별 처리 결과 채점
  python evaluate.py clarify              되묻기 점검
  python evaluate.py multi                여러 질문 점검
  python evaluate.py checker              채점기 점검 (모범 답안은 통과, 나쁜 답안은 탈락해야 한다)
[이름]을 주면 results/에 기록을 남긴다. holdout은 고치는 일을 마친 뒤 한 번만 연다."""
import csv
import json
import sys
import time
from pathlib import Path

from sklearn.metrics import accuracy_score, confusion_matrix, f1_score

import agent

HERE = Path(__file__).parent


def load(split):
    return [r for r in csv.DictReader(open(HERE / "data/evalset.csv", encoding="utf-8-sig")) if r["split"] == split]


def gold(r):
    return r["route"] or {"ESCALATE": "넘기기", "MULTI": "여러 질문"}[r["action"]]


def save(name, data):
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))


def gate_report(rows, preds, threshold, router):
    pairs = [(r, p) for r, p in zip(rows, preds) if r["action"] != "MULTI"]  # 여러 질문은 나눈 뒤에 따로 채점한다
    rows, preds = [r for r, _ in pairs], [p for _, p in pairs]
    gate = agent.make_gate(threshold)
    acts = [gate({**p, "question": r["question"]})["action"] for r, p in zip(rows, preds)]
    esc = [r["action"] == "ESCALATE" for r in rows]
    auto = [(r, p) for r, p, a in zip(rows, preds, acts) if a != "ESCALATE"]
    return {"threshold": threshold, "auto_rate": len(auto) / len(rows),
            "auto_acc": sum(r["route"] == p["route"] for r, p in auto) / max(len(auto), 1),  # 넘겨야 할 입력에 답하면 오답
            "caught": sum(a == "ESCALATE" and e for a, e in zip(acts, esc)), "should": sum(esc),
            "needless": sum(a == "ESCALATE" and not e for a, e in zip(acts, esc))}


def route(split, name=None, routers=("rule", "llm", "choose", "hybrid")):
    rows, record = load(split), {}
    for router in routers:
        t0 = time.time()
        preds = [agent.CLASSIFIERS[router]({"question": r["question"]}) for r in rows]
        sec = (time.time() - t0) / len(rows)
        clear = [(r, p) for r, p in zip(rows, preds) if r["route"]]  # 정답 범주가 있는 입력만 분류 점수에 넣는다
        y, z = [r["route"] for r, _ in clear], [p["route"] for _, p in clear]
        cm = confusion_matrix(y, z, labels=agent.ROUTES).tolist()
        rec = record[router] = {"n": len(clear), "accuracy": accuracy_score(y, z), "macro_f1": f1_score(y, z, average="macro", labels=agent.ROUTES),
                                "confusion": cm, "sec_per_q": sec,
                                "gate": [gate_report(rows, preds, t, router) for t in (0.3, 0.5, 0.7, 0.8, 0.9, 0.95)],
                                "now": gate_report(rows, preds, agent.THRESHOLD[router], router),
                                "rows": [{"id": r["id"], "question": r["question"], "gold": gold(r), "pred": p["route"], "confidence": round(p["confidence"], 3), "reason": p["reason"]} for r, p in zip(rows, preds)]}
        print(f"\n== {router} | {split} {len(clear)}건 | 정확도 {rec['accuracy']:.3f} | macro F1 {rec['macro_f1']:.3f} | 건당 {sec:.2f}초")
        print("   행=정답 열=예측", agent.ROUTES)
        for r, line in zip(agent.ROUTES, cm): print(f"   {r:11}", line)
        for g in [*rec["gate"], {**rec["now"], "threshold": f"현재 {rec['now']['threshold']}"}]:
            print(f"   기준 {g['threshold']}: 자동 처리 {g['auto_rate']:.0%}, 그중 정답 {g['auto_acc']:.0%}, 넘겨야 할 {g['should']}건 중 {g['caught']}건 넘김, 괜히 넘김 {g['needless']}건")
        for w in rec["rows"]:
            if w["gold"] != w["pred"] and split == "dev": print(f"   {w['id']} {w['gold']}→{w['pred']} {w['confidence']:.2f} {w['question']}")
    if name: save(name, record)
    return record


def grade(row, state):
    """미리 적어 둔 조건으로 채점한다. 틀린 이유 목록을 돌려준다(비면 통과)."""
    if row["action"] == "ESCALATE" and state["action"] == "NEED_INFO":
        return []  # 답하지 않고 필요한 정보를 되물었으면 넘긴 것으로 본다
    if state["action"] != row["action"]:
        return [f"처리 {state['action']} (정답 {row['action']})"]
    if row["action"] == "MULTI":  # 질문마다 맞는 근거를, 적은 순서대로 찾았는지 본다
        found = [(p["refs"] or [{"id": "없음"}])[0]["id"] for p in state["parts"]]
        return [] if found == row["ref"].split(";") else [f"순서와 근거 {found}"]
    if row["action"] != "HANDLE":
        return []
    text, bad = "\n".join(state["result"].values()), []
    if state["route"] != row["route"]: bad.append(f"범주 {state['route']}")
    if not {r["id"] for r in state["refs"]} & set(row["ref"].split("|")): bad.append("근거 " + (",".join(r["id"] for r in state["refs"]) or "없음"))
    bad += [f"빠짐 {m}" for m in row["must"].split(";") if m and not any(o.lower() in text.lower() for o in m.split("|"))]
    bad += [f"금지 {m}" for m in row["must_not"].split(";") if m and m in text]
    return bad


def answer(split, name=None, router="hybrid"):
    graph, rows, record = agent.build(router), load(split), []
    for r in rows:
        t0 = time.time()
        parts = [graph.invoke({"question": q}) for q in agent.split_questions(r["question"])]
        s = parts[0] if len(parts) == 1 else {
            "action": "MULTI", "route": " → ".join(p["route"] for p in parts), "confidence": min(p["confidence"] for p in parts),
            "refs": [x for p in parts for x in p["refs"]], "checked": " / ".join(p.get("checked", "") for p in parts),
            "result": {f"{i}. {k}": v for i, p in enumerate(parts, 1) for k, v in p["result"].items()}, "parts": parts}
        record.append({"id": r["id"], "question": r["question"], "gold": gold(r), "route": s["route"], "confidence": round(s["confidence"], 3), "action": s["action"],
                       "refs": [x["id"] for x in s["refs"]], "result": s["result"], "checked": s.get("checked", ""), "sec": round(time.time() - t0, 2), "problems": grade(r, s)})
    print(f"\n== 처리 결과 | {router} | {split}")
    for g in [*agent.ROUTES, "넘기기", "여러 질문"]:
        part = [x for x in record if x["gold"] == g]
        print(f"   {g:11} {sum(not x['problems'] for x in part)}/{len(part)}")
    print(f"   전체        {sum(not x['problems'] for x in record)}/{len(record)} | 모델 문장을 뺀 답 {sum('빼고' in x['checked'] for x in record)}건 | 평균 {sum(x['sec'] for x in record)/len(record):.1f}초")
    if split == "dev":
        for x in record:
            if x["problems"]: print("  ", x["id"], x["question"], "→", x["problems"])
    if name: save(name, record)
    return record


def clarify():
    """되묻기 점검. 되물어야 할 질문에는 되묻고, 답할 수 있는 질문에는 답하는지 본다."""
    graph, good = agent.build(), 0
    rows = list(csv.DictReader(open(HERE / "data/clarify_cases.csv")))
    for r in rows:
        s = graph.invoke({"question": r["question"]})
        asked = s["result"].get("되묻기", "")
        ok = (bool(asked) and any(w in asked for w in r["ask_has"].split("|"))) if r["action"] == "ESCALATE" else s["action"] == "HANDLE"
        good += ok
        print("통과" if ok else "틀림", "|", r["question"], "→", asked or f"{s['action']} {[x['id'] for x in s['refs']]}")
    print(f"되묻기 {good}/{len(rows)}")


def multi():
    """여러 질문 점검. 순서대로 나누는지, 질문 하나를 잘못 쪼개지 않는지 본다."""
    graph, good = agent.build(), 0
    rows = list(csv.DictReader(open(HERE / "data/multi_cases.csv")))
    for r in rows:
        parts = agent.split_questions(r["question"])
        got = "|".join(graph.invoke({"question": q})["route"] for q in parts)
        good += got == r["routes"]
        print("통과" if got == r["routes"] else "틀림", "|", " ／ ".join(parts), "→", got)
    print(f"여러 질문 {good}/{len(rows)}")


def checker():
    rows = {r["id"]: r for s in ("dev", "holdout") for r in load(s)}
    ok = True
    for c in json.loads((HERE / "data/checker_cases.json").read_text()):
        r = rows[c["id"]]
        s = {"action": c.get("action", r["action"]), "route": c.get("route", r["route"]), "refs": [{"id": c.get("ref", r["ref"].split("|")[0])}], "result": {"답": c["answer"]}}
        passed = not grade(r, s)
        right = passed == c["should_pass"]; ok &= right
        print("맞음" if right else "틀림", "| 통과" if passed else "| 탈락", "|", c["why"], "|", r["question"])
    print("채점기 점검:", "모두 예상대로" if ok else "채점 기준을 고쳐야 함")


if __name__ == "__main__":
    cmd, *args = sys.argv[1:] or ["route", "dev"]
    {"route": route, "answer": answer, "checker": checker, "clarify": clarify, "multi": multi}[cmd](*args)
