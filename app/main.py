import os
from datetime import datetime
from typing import Any, Literal
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from .explore.queries import MAX_RANGE, UUID_RE
from .explore.router import router as explore_router
from .investigator.pipeline import investigate
from .investigator.report import to_markdown
from .agent.runner import investigate_agent, load_investigation
from .agent.streaming import stream_investigation, stream_resume
from .llm_providers import get_chain

app = FastAPI(
    title="Agentic Log Investigation System",
    description="Investigates incidents in application logs and returns a verified root-cause report.",
)

# Optional: let a browser app on another origin call the API directly (the Next.js dev proxy does
# not need this). Example: CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
if _origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

app.include_router(explore_router)


class InvestigationRequest(BaseModel):
    description: str = Field(min_length=1, examples=["Users reported checkout failures around 2 PM"])
    start: datetime = Field(examples=["2026-10-01T00:00:00"])
    end: datetime = Field(examples=["2026-10-01T23:59:59"])

    @field_validator("description")
    @classmethod
    def description_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("description must not be blank")
        return value

    @field_validator("end")
    @classmethod
    def end_after_start(cls, value: datetime, info: ValidationInfo) -> datetime:
        start = info.data.get("start")
        if start is None:
            return value  # start itself failed validation; that error is reported already
        try:
            if value <= start:
                raise ValueError("end must be after start")
            if value - start > MAX_RANGE:
                raise ValueError(f"range too large (max {MAX_RANGE.days} days)")
        except TypeError:
            raise ValueError("start and end must both include, or both omit, a timezone")
        return value


class StreamRequest(InvestigationRequest):
    review: bool = Field(False, description="Let the run pause for a human decision when its answer is uncertain.")


class ReviewDecision(BaseModel):
    action: Literal["approve", "override"]
    service: str | None = Field(None, max_length=100)
    error_type: str | None = Field(None, max_length=100)
    note: str = Field("", max_length=500)

    @model_validator(mode="after")
    def override_needs_a_cause(self):
        if self.action == "override" and not ((self.service or "").strip() and (self.error_type or "").strip()):
            raise ValueError("an override needs both service and error_type")
        return self


SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/investigate")
def run_investigation(req: InvestigationRequest):
    """Full structured result as JSON."""
    return investigate(req.description, req.start, req.end)


@app.post("/investigate/report", response_class=PlainTextResponse)
def run_report(req: InvestigationRequest):
    """Same investigation, returned as a Markdown report."""
    return to_markdown(investigate(req.description, req.start, req.end))


@app.post("/report/render", response_class=PlainTextResponse)
def render_report(result: dict[str, Any]):
    """Render the Markdown report for a result you already have. Runs no new investigation."""
    if result.get("status") not in ("ok", "no_anomaly_found"):
        raise HTTPException(status_code=422, detail="body must be a result returned by /investigate")
    try:
        return to_markdown(result)
    except (KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(status_code=422, detail=f"incomplete investigation result: {exc}")

@app.post("/investigate/agent")
def run_agent_investigation(req: InvestigationRequest):
    """Same investigation, run by the LangGraph agent. Adds "agent" (steps) and "investigation_id"."""
    return investigate_agent(req.description, req.start, req.end, thread_id=str(uuid.uuid4()))

@app.post("/investigate/agent/stream")
def stream_agent_investigation(req: StreamRequest):
    """Server-Sent Events: a 'step' event for every agent step, then 'result' (or 'review' / 'error')."""
    return StreamingResponse(
        stream_investigation(req.description, req.start, req.end, review=req.review),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@app.post("/investigations/{investigation_id}/resume")
def resume_investigation(investigation_id: str, decision: ReviewDecision):
    """Answer a run that is paused for review. Streams the rest of the run like /investigate/agent/stream."""
    if not UUID_RE.match(investigation_id):
        raise HTTPException(status_code=422, detail="investigation_id must be a UUID")
    stored = load_investigation(investigation_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="investigation not found")
    if stored.get("done") or not stored.get("review"):
        raise HTTPException(status_code=409, detail="this investigation is not waiting for a review")
    payload = decision.model_dump(exclude_none=True)
    return StreamingResponse(
        stream_resume(investigation_id, payload), media_type="text/event-stream", headers=SSE_HEADERS,
    )


@app.get("/investigations/{investigation_id}")
def get_investigation(investigation_id: str):
    """A stored agent run: its steps and, when finished, its result."""
    if not UUID_RE.match(investigation_id):
        raise HTTPException(status_code=422, detail="investigation_id must be a UUID")
    stored = load_investigation(investigation_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="investigation not found")
    return stored


@app.post("/investigate/agent/report", response_class=PlainTextResponse)
def run_agent_report(req: InvestigationRequest):
    """Agent investigation returned as a Markdown report."""
    return to_markdown(investigate_agent(req.description, req.start, req.end))

@app.get("/llm/status")
def llm_status():
    """Which LLM providers are configured and whether any is currently skipped after a failure. No keys are shown."""
    return get_chain().status()