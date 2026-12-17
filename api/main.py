"""Stand-in for the Job API that development provides (REQ-TTOC-001).

In the real project this API is owned by development. QA only gets the URL,
the OpenAPI spec (/openapi.json) and the requirement. It exists here so the
demo runs on one laptop.

Run:  python -m uvicorn api.main:app --port 8040
"""
from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("TTOC_DB", ROOT / "data" / "ttoc.db"))
FEATURE = "TIPS_REPORTING"
MAX_BATCH = 500
SOC_FORMAT = re.compile(r"^\d{2}-\d{4}$")

app = FastAPI(
    title="Job API - tipped occupation codes",
    version="1.1.0",
    description="Adds soc_code and ttoc_code to jobs (OBBBA no tax on tips). See REQ-TTOC-001.",
)


# ---------------------------------------------------------------- database
def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript((ROOT / "db" / "schema.sql").read_text())
        conn.executescript((ROOT / "db" / "seed.sql").read_text())
        conn.execute("PRAGMA journal_mode=WAL")


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


init_db()


# ---------------------------------------------------------------- models
class JobIn(BaseModel):
    emplid: str = Field(pattern=r"^KU\d{4,6}$", examples=["KU0001"])
    effective_date: date
    job_code: str = Field(min_length=1, max_length=10, examples=["SRV01"])
    soc_code: Optional[str] = Field(default=None, examples=["35-3031"])
    ttoc_code: Optional[str] = Field(default=None, examples=["102"])


class BulkIn(BaseModel):
    jobs: list[JobIn]


class RuleError(Exception):
    def __init__(self, status: int, code: str, rule: str, field: str | None, message: str):
        self.status, self.code, self.rule, self.field, self.message = status, code, rule, field, message

    def body(self) -> dict:
        return {"error": self.code, "rule": self.rule, "field": self.field, "message": self.message}


@app.exception_handler(RequestValidationError)
async def _validation_handler(_, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    field = ".".join(str(p) for p in first.get("loc", []) if p != "body")
    return JSONResponse(
        status_code=422,
        content={"error": "request_validation", "rule": "BR-12", "field": field or None,
                 "message": first.get("msg", "invalid request")},
    )


# ---------------------------------------------------------------- rules
def load_client(conn, client_id: str) -> dict:
    row = conn.execute(
        "SELECT c.client_id, f.enabled, f.effective_from FROM client c "
        "LEFT JOIN client_feature f ON f.client_id = c.client_id AND f.feature = ? "
        "WHERE c.client_id = ?", (FEATURE, client_id)).fetchone()
    if row is None:
        raise RuleError(404, "unknown_client", "BR-01", "client_id", f"client {client_id} not found")
    return dict(row)


def load_reference(conn) -> dict:
    socs = {r["soc_code"]: bool(r["is_tipped"]) for r in conn.execute("SELECT * FROM soc")}
    ttocs = {r["ttoc_code"] for r in conn.execute("SELECT ttoc_code FROM ttoc")}
    mapping = {r["soc_code"]: r["ttoc_code"] for r in conn.execute("SELECT * FROM soc_ttoc")}
    return {"soc": socs, "ttoc": ttocs, "map": mapping}


def validate(job: JobIn, client: dict, ref: dict) -> list[dict]:
    """Apply BR-02..BR-10 in order. Raise the first error, return warnings."""
    soc, ttoc = job.soc_code, job.ttoc_code
    if soc is not None and not SOC_FORMAT.match(soc):
        raise RuleError(422, "invalid_soc_format", "BR-02", "soc_code", "soc_code must look like NN-NNNN")
    if soc is not None and soc not in ref["soc"]:
        raise RuleError(422, "unknown_soc", "BR-03", "soc_code", f"soc_code {soc} is not in the SOC list")
    if ttoc is not None and ttoc not in ref["ttoc"]:
        raise RuleError(422, "invalid_ttoc", "BR-04", "ttoc_code", f"ttoc_code {ttoc} is not a valid TTOC")
    if ttoc is not None and soc is None:
        raise RuleError(422, "soc_required_for_ttoc", "BR-05", "soc_code", "ttoc_code needs a soc_code")
    if ttoc is not None and ref["map"].get(soc) != ttoc:
        raise RuleError(422, "soc_ttoc_mismatch", "BR-06", "ttoc_code",
                        f"soc_code {soc} maps to ttoc {ref['map'].get(soc)}, not {ttoc}")

    if not client["enabled"]:
        return []                                               # BR-10
    tipped = soc is not None and ref["soc"].get(soc, False)
    active = job.effective_date.isoformat() >= client["effective_from"]
    warnings = []
    if soc is None:
        if active:
            raise RuleError(422, "soc_required", "BR-07", "soc_code",
                            f"soc_code is required from {client['effective_from']}")
        warnings.append({"code": "soc_missing_before_effective_date", "rule": "BR-09"})
    elif tipped and ttoc is None:
        if active:
            raise RuleError(422, "ttoc_required", "BR-08", "ttoc_code",
                            f"ttoc_code is required for tipped SOC {soc}")
        warnings.append({"code": "ttoc_missing_before_effective_date", "rule": "BR-09"})
    return warnings


def insert(conn, client_id: str, job: JobIn) -> int:
    try:
        cur = conn.execute(
            "INSERT INTO job (client_id, emplid, effective_date, job_code, soc_code, ttoc_code) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (client_id, job.emplid, job.effective_date.isoformat(), job.job_code, job.soc_code, job.ttoc_code))
        return cur.lastrowid
    except sqlite3.IntegrityError:
        raise RuleError(409, "duplicate_job", "BR-11", None,
                        f"job for {job.emplid} on {job.effective_date} already exists")


# ---------------------------------------------------------------- endpoints
@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/reference/soc")
def list_soc():
    with db() as conn:
        rows = conn.execute(
            "SELECT s.soc_code, s.title, s.is_tipped, m.ttoc_code FROM soc s "
            "LEFT JOIN soc_ttoc m ON m.soc_code = s.soc_code ORDER BY s.soc_code").fetchall()
    return [{**dict(r), "is_tipped": bool(r["is_tipped"])} for r in rows]


@app.get("/api/reference/ttoc")
def list_ttoc():
    with db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM ttoc ORDER BY ttoc_code")]


@app.get("/api/clients")
def list_clients():
    with db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM client ORDER BY client_id")]


@app.get("/api/clients/{client_id}/features")
def client_features(client_id: str):
    with db() as conn:
        try:
            load_client(conn, client_id)
        except RuleError as e:
            return JSONResponse(status_code=e.status, content=e.body())
        rows = conn.execute("SELECT feature, enabled, effective_from FROM client_feature WHERE client_id = ?",
                            (client_id,)).fetchall()
    return [{**dict(r), "enabled": bool(r["enabled"])} for r in rows]


@app.post("/api/clients/{client_id}/jobs", status_code=201)
def create_job(client_id: str, job: JobIn):
    with db() as conn:
        try:
            client = load_client(conn, client_id)
            warnings = validate(job, client, load_reference(conn))
            job_id = insert(conn, client_id, job)
        except RuleError as e:
            return JSONResponse(status_code=e.status, content=e.body())
    return {"job_id": job_id, "client_id": client_id, **job.model_dump(mode="json"), "warnings": warnings}


@app.post("/api/clients/{client_id}/jobs/bulk")
def create_jobs_bulk(client_id: str, body: BulkIn, skip_existing: bool = Query(False)):
    if not body.jobs:
        return JSONResponse(status_code=422, content={"error": "empty_batch", "rule": "BK-01",
                                                      "field": "jobs", "message": "batch has no jobs"})
    if len(body.jobs) > MAX_BATCH:
        return JSONResponse(status_code=413, content={"error": "batch_too_large", "rule": "BK-02",
                                                      "field": "jobs",
                                                      "message": f"max {MAX_BATCH} jobs, got {len(body.jobs)}"})
    results = []
    with db() as conn:
        try:
            client = load_client(conn, client_id)
        except RuleError as e:
            return JSONResponse(status_code=e.status, content=e.body())
        ref = load_reference(conn)
        for i, job in enumerate(body.jobs):
            row = {"index": i, "emplid": job.emplid}
            try:
                warnings = validate(job, client, ref)
                # a failed INSERT only rolls back that statement, not the batch
                row.update(status="created", http_status=201, job_id=insert(conn, client_id, job),
                           warnings=warnings)
            except RuleError as e:
                if e.code == "duplicate_job" and skip_existing:
                    row.update(status="skipped", http_status=409, error=e.code, rule="BK-04")
                else:
                    row.update(status="rejected", http_status=e.status, error=e.code, rule=e.rule,
                               field=e.field, message=e.message)
            results.append(row)

    summary = {"received": len(results)}
    for s in ("created", "skipped", "rejected"):
        summary[s] = sum(r["status"] == s for r in results)
    rejected = [r for r in results if r["status"] == "rejected"]
    if not rejected:
        status = 201
    elif len(rejected) < len(results):
        status = 207
    elif all(r["error"] == "duplicate_job" for r in rejected):
        status = 409
    else:
        status = 422
    return JSONResponse(status_code=status, content={"client_id": client_id, "summary": summary,
                                                     "results": results})


@app.get("/api/clients/{client_id}/jobs")
def list_jobs(client_id: str, limit: int = Query(100, le=1000)):
    with db() as conn:
        rows = conn.execute("SELECT * FROM job WHERE client_id = ? ORDER BY job_id DESC LIMIT ?",
                            (client_id, limit)).fetchall()
        total = conn.execute("SELECT COUNT(*) FROM job WHERE client_id = ?", (client_id,)).fetchone()[0]
    return {"total": total, "jobs": [dict(r) for r in rows]}


@app.post("/api/test/reset", tags=["test-support"])
def reset():
    """Test support only: delete all jobs, keep reference data."""
    with db() as conn:
        n = conn.execute("DELETE FROM job").rowcount
    return {"deleted": n}
