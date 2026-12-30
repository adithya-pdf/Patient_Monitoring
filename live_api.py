"""Small synthetic-only API for the patient replay demo."""
import os
import sys
import threading
import time
from collections import deque
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent / "src" / "patient_agent"))

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from client_rate_limit import ClientRateLimiter, client_address
from assistant_flow import build_graph
from cases import demo
from evidence import investigate, handoff_evidence
from monitor import SHORT, episodes, score

load_dotenv(Path(__file__).resolve().parent / ".env")
client_limiter = ClientRateLimiter.from_environment()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CORSMiddleware, allow_origins=[
    "https://patient-monitoring-demo.pages.dev", "https://adithya-pdf.github.io", "http://localhost:8000"
], allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
frame = score(demo().readings)
events = episodes(frame)
signals = list(SHORT)
lock = threading.Lock()
slots = threading.BoundedSemaphore(1)
requests = deque()
reviews = {}


def limit_client(request: Request):
    try:
        address = client_address(request.client.host if request.client else None,
                                 request.headers.getlist("x-forwarded-for"),
                                 client_limiter.trusted_proxies)
    except ValueError:
        raise HTTPException(400, "Invalid client address")
    retry = client_limiter.check(address)
    if retry is not None:
        raise HTTPException(429, "Client rate limit reached. Try again later.",
                            headers={"Retry-After": str(retry)})


def acquire():
    now = time.monotonic()
    with lock:
        while requests and requests[0] < now - 3600:
            requests.popleft()
        if len(requests) >= 30 or not slots.acquire(blocking=False):
            raise HTTPException(429, "Demo capacity reached. Try again later.")
        requests.append(now)


class Investigation(BaseModel):
    event: int = Field(ge=0)
    question: str = Field(min_length=1, max_length=300)


class Handoff(BaseModel):
    time: int = Field(ge=0, le=1200)


class Decision(BaseModel):
    thread: str = Field(min_length=32, max_length=32)
    status: str = Field(pattern="^(Approved|Rejected)$")
    text: str = Field(min_length=1, max_length=4000)


@app.get("/health")
def health():
    return {"ok": True, "model_configured": bool(os.getenv("GEMINI_API_KEY"))}


@app.post("/investigate", dependencies=[Depends(limit_client)])
def investigate_alert(body: Investigation):
    if body.event >= len(events):
        raise HTTPException(404, "Unknown alert")
    event = events[body.event]
    facts = investigate(frame, event, body.question, signals)
    acquire()
    try:
        result = build_graph().invoke(dict(facts=facts, question=body.question,
                                          cutoff=event.start, handoff=False))
        return {k: result[k] for k in ("draft", "mode", "facts")}
    finally:
        slots.release()


@app.post("/handoff", dependencies=[Depends(limit_client)])
def draft_handoff(body: Handoff):
    acquire()
    try:
        visible = frame[frame.time <= body.time]
        active = episodes(visible)
        facts = handoff_evidence(visible, active, body.time)
        thread = uuid4().hex
        memory = InMemorySaver()
        graph = build_graph(memory)
        config = {"configurable": {"thread_id": thread}}
        result = graph.invoke(dict(title="Synthetic case 01", cutoff=body.time,
                                   question="Summarize this shift.", facts=facts,
                                   handoff=True), config)
        with lock:
            now = time.monotonic()
            for key in list(reviews):
                if reviews[key][0] < now - 1800:
                    del reviews[key]
            if len(reviews) >= 30:
                raise HTTPException(429, "Review capacity reached")
            reviews[thread] = (now, graph, config)
        return dict(thread=thread, draft=result["draft"], mode=result["mode"], facts=facts)
    finally:
        slots.release()


@app.post("/decision", dependencies=[Depends(limit_client)])
def decide(body: Decision):
    with lock:
        review = reviews.pop(body.thread, None)
    if not review:
        raise HTTPException(404, "Review expired or already submitted")
    _, graph, config = review
    result = graph.invoke(Command(resume={"status": body.status, "text": body.text}), config)
    return result["decision"]
