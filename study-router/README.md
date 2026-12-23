# AI 수업 학습 도우미 — 나만의 라우팅 에이전트

수업 질문을 용어·개념, 코드 오류, 과제·실습, 범위 밖으로 나누고 범주마다 다른 자료와 형식으로 답한다. 애매한 질문은 답하지 않고 무엇이 부족한지 되묻고, 한 번에 적은 여러 질문은 순서대로 답한다. 모델은 내 컴퓨터의 Ollama로 돌려서 API 키가 필요 없다.

설계 이유와 측정 결과는 [REPORT.md](REPORT.md)에 있다.

## 실행

[Ollama](https://ollama.com)와 Python 3.12가 필요하다. 저장소의 `study-router` 폴더에서 실행한다.

```bash
ollama pull qwen3.5:2b
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

브라우저에서 http://localhost:8020 을 연다. 다른 모델은 `STUDY_MODEL` 환경 변수로 바꾼다. 모델을 바꾸면 넘기는 기준도 다시 재야 한다.

## 채점

```bash
.venv/bin/python evaluate.py route dev       # 라우터 네 개 비교
.venv/bin/python evaluate.py answer dev      # 범주별 처리 결과
.venv/bin/python evaluate.py clarify         # 되묻기 점검
.venv/bin/python evaluate.py multi           # 여러 질문 점검
.venv/bin/python evaluate.py checker         # 채점기 점검
```

`dev`를 `holdout`으로 바꾸면 최종 채점이다. 고치는 일을 마친 뒤 한 번만 쓴다.

## 파일

| 파일 | 내용 |
|---|---|
| `agent.py` | 라우터, 넘기기, 범주별 처리를 잇는 LangGraph 그래프 |
| `evaluate.py` | 분류와 처리 결과 채점 |
| `app.py`, `web/index.html` | 데모 화면 |
| `data/terms.json` | 용어 사전 1,238개 (`export_terms.js`로 `study-terms-app`에서 내보냄) |
| `data/errors.md`, `data/practice.md` | 코드 오류 카드 12장, 과제·실습 카드 9장 |
| `data/evalset.csv`, `data/clarify_cases.csv`, `data/multi_cases.csv`, `data/checker_cases.json` | 평가셋 84건, 되묻기 점검 23건, 여러 질문 점검 14건, 채점기 점검용 답안 12개 |
| `results/` | 채점 기록 (`-v2`는 되묻기를 고친 뒤, `-v3`는 정답 확인과 여러 질문 처리까지 마친 뒤) |
