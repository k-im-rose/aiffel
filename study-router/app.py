"""데모 화면 서버. 실행: python app.py → http://localhost:8020"""
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import agent

app = FastAPI()
graph = agent.build()
OFFLINE = f"Ollama에 연결하지 못했어요. Ollama를 켜고 {agent.MODEL} 모델이 있는지 확인해 주세요."


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=2000)  # 되물은 말에 답하면 앞 질문과 이어 붙여 다시 보낸다


@app.get("/")
def home():
    return FileResponse(Path(__file__).parent / "web/index.html")


@app.post("/api/split")
def split(body: Ask):
    """여러 질문을 한 번에 적었으면 순서대로 나눠 돌려준다."""
    try:
        return {"parts": agent.split_questions(body.question.strip())}
    except httpx.HTTPError:
        raise HTTPException(503, OFFLINE)


@app.post("/api/ask")
def ask(body: Ask):
    if not body.question.strip():
        raise HTTPException(422, "질문을 적어 주세요.")
    try:
        s = graph.invoke({"question": body.question.strip()})
    except httpx.HTTPError:
        raise HTTPException(503, OFFLINE)
    return {**s, "route_ko": agent.ROUTE_KO[s["route"]], "threshold": agent.THRESHOLD["hybrid"]}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8020)
