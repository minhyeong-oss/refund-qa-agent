import fcntl
import os
from contextlib import asynccontextmanager, contextmanager
from datetime import date
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import model, store
from .config import PLANNER, SCENES, SOURCE, STATE, STATIC, Unavailable
from .mcp_client import call
from .plans import Proposal, Rule, evidence_check
from .runner import fix_draft


@asynccontextmanager
async def lifespan(app):
    store.init()
    yield


app = FastAPI(title="환불 검증실", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
hosts = ["localhost", "127.0.0.1", "[::1]"]
if os.getenv("REFUND_PUBLIC_HOST"):
    hosts.append(os.environ["REFUND_PUBLIC_HOST"])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)
app.mount("/assets", StaticFiles(directory=STATIC), name="assets")


@app.middleware("http")
async def local_requests(req, next_handler):
    origin = req.headers.get("origin")
    if req.method == "POST" and origin and urlsplit(origin).netloc != req.headers.get("host"):
        return JSONResponse({"detail": "이 대시보드에서 실행해 주세요."}, status_code=403)
    response = await next_handler(req)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(Unavailable)
async def not_available(req, exc):
    return JSONResponse({"detail": str(exc)}, status_code=503)


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class Reviewer(BaseModel):
    name: Name


class Report(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=5000)]
    source: Literal["manual", "notion"] = "manual"


class RunRequest(BaseModel):
    build: Literal["v1", "v2"]
    request_id: UUID


class Revision(BaseModel):
    value: Literal["R1", "R2"]


class Assignment(BaseModel):
    owner: Name
    due: date


class Amount(BaseModel):
    amount: int = Field(strict=True, ge=1, le=10_000_000)


@contextmanager
def operation():
    with (STATE / "review.lock").open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise HTTPException(409, "다른 검증이 진행 중입니다. 잠시 후 다시 시도해 주세요.")
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def require_plan(key):
    item = store.get_plan(key)
    if not item:
        raise HTTPException(404, "검사표를 찾을 수 없습니다.")
    return item


async def fresh(record):
    revision = store.revision()
    if record["revision"] != (revision if record["scene"] == "expiry" else "R1"):
        raise HTTPException(409, "기준이 변경됐습니다. 새 승인본으로 검사표를 작성해 주세요.")
    result = await call("retrieve_criteria", report=record["report"], expiry_revision=revision, scene=record["scene"])
    snapshot = Rule(**record["rule"])
    if not any(Rule(**r) == snapshot for r in result["rules"]):
        raise HTTPException(409, "기준 원문 또는 출처가 달라졌습니다. 새 검사표가 필요합니다.")
    try:
        evidence_check(Proposal(**record["proposal"]), snapshot)
    except ValueError as exc:
        raise HTTPException(409, "현재 검증 규칙을 충족하는 새 검사표가 필요합니다.") from exc


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


@app.get("/api/state")
def state():
    return {"source": SOURCE, "planner": PLANNER, "database": "PostgreSQL" if store.POSTGRES else "SQLite",
            "notion": bool(os.getenv("NOTION_TOKEN") and os.getenv("NOTION_PAGE_ID")),
            "expiry_revision": store.revision(), "scenes": SCENES, "plans": store.list_plans()}


@app.post("/api/revision")
async def change_revision(data: Revision):
    with operation():
        result = await call("retrieve_criteria", report="환불 가능 기간과 마감 경계",
                            expiry_revision=data.value, scene="expiry")
        if not any(r["revision"] == data.value for r in result["rules"]):
            raise HTTPException(409, "선택한 기간 기준이 KB에 동기화되지 않았습니다.")
        store.set_revision(data.value)
    return {"value": data.value}


@app.get("/api/report")
async def read_report():
    return await call("read_report")


@app.post("/api/plans")
async def create(data: Report):
    report_source = "직접 입력"
    if data.source == "notion":
        shared = await call("read_report")
        if shared["report"] != data.text:
            raise HTTPException(409, "Notion 원문이 변경됐습니다. 다시 불러오거나 직접 입력으로 저장해 주세요.")
        report_source = shared["source"]
    rev = store.revision()
    raw = await call("retrieve_criteria", report=data.text, expiry_revision=rev)
    rules = [Rule(**r) for r in raw["rules"]]
    draft = await model.propose(data.text, rules)
    if draft.status == "question":
        return {"status": "question", "question": draft.question}
    rule = next(r for r in rules if r.scene == draft.scene)
    evidence_check(draft, rule)
    if rule.scene == "expiry" and rev != store.revision():
        raise HTTPException(409, "조회 중 기준이 변경됐습니다. 다시 생성해 주세요.")
    return {"status": "ready", "id": store.save(data.text, report_source, rule, draft)}


@app.get("/api/plans/{key}")
def detail(key: str):
    return require_plan(key)


@app.post("/api/plans/{key}/approve")
async def approve(key: str, reviewer: Reviewer):
    with operation():
        item = require_plan(key)
        await fresh(item)
        store.approve(key, reviewer.name)
    return require_plan(key)


@app.post("/api/plans/{key}/runs")
async def run(key: str, data: RunRequest):
    with operation():
        item = require_plan(key)
        if not item["approved_at"]:
            raise HTTPException(409, "QA가 검사표를 승인해야 실행할 수 있습니다.")
        run_id = str(data.request_id)
        try:
            is_new = store.new_run(key, data.build, run_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        if is_new:
            try:
                await fresh(item)
                result = await call("run_approved_plan", plan_id=key, build=data.build)
                status, checks, note = result["status"], result["checks"], result["note"]
                draft = ""
                if status == "failed":
                    draft = await model.add_repair_suggestion(fix_draft(item, data.build, checks), checks)
                store.finish(run_id, status, checks, note, draft)
            except (Unavailable, HTTPException, ValueError) as exc:
                note = exc.detail if isinstance(exc, HTTPException) else str(exc)
                store.finish(run_id, "blocked", [], note, "")
    return require_plan(key)


@app.post("/api/plans/{key}/runs/{run_id}/assign")
def assign(key: str, run_id: UUID, data: Assignment):
    require_plan(key)
    try:
        store.assign(key, str(run_id), data.owner, data.due.isoformat())
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return require_plan(key)


@app.post("/api/plans/{key}/runs/{run_id}/accept")
async def accept(key: str, run_id: UUID, reviewer: Reviewer):
    with operation():
        item = require_plan(key)
        await fresh(item)
        try:
            store.accept(key, str(run_id), reviewer.name)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
    return require_plan(key)


@app.get("/lab/{trial}", response_class=HTMLResponse)
def lab(trial: UUID):
    item = store.trial_info(trial.hex)
    if not item:
        raise HTTPException(404, "만료된 가상 주문입니다.")
    return (STATIC / "checkout.html").read_text().replace("{{trial}}", trial.hex).replace("{{build}}", item["build"])


@app.post("/api/lab/{trial}")
def checkout(trial: UUID, data: Amount):
    result = store.submit_trial(trial.hex, data.amount)
    if result is None:
        raise HTTPException(404, "가상 주문을 찾을 수 없습니다.")
    return result
