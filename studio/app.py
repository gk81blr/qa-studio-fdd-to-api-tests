"""QA Studio: FDD in, API tests and load test out.

  1 upload FDD (.docx)  2 AI extracts rules (draft)  3 person reviews + approves
  4 generate combinations  5 run API tests (pytest)  6 run load test (JMeter)

The Job API under test is development's (default http://127.0.0.1:8040).
Run:  python -m uvicorn studio.app:app --port 8045
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from testgen import extract as extract_mod
from testgen import generate as gen
from testgen import spec as spec_mod
from testgen.fdd_reader import docx_to_text

ROOT = Path(__file__).resolve().parent.parent
WS = ROOT / "workspace"
FDD_DIR = WS / "fdd"
FDD_TEXT = WS / "fdd_text.txt"
RULES = WS / "rules.json"
GEN_SUMMARY = WS / "generate_summary.json"
LOAD_SUMMARY = WS / "load_summary.json"
REPORTS = ROOT / "reports"
JMETER = ROOT / "target" / "jmeter"
API = os.environ.get("TTOC_API", "http://127.0.0.1:8040")

app = FastAPI(title="QA Studio - FDD to API tests")
for d in (WS, REPORTS, ROOT / "generated", JMETER / "reports"):
    d.mkdir(parents=True, exist_ok=True)
app.mount("/files/reports", StaticFiles(directory=REPORTS), name="reports")
app.mount("/files/generated", StaticFiles(directory=ROOT / "generated"), name="generated")
app.mount("/files/jmeter", StaticFiles(directory=JMETER / "reports"), name="jmeter")


def _read(p: Path):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _fdd_file() -> Path | None:
    return next(iter(sorted(FDD_DIR.glob("*.docx"))), None) if FDD_DIR.exists() else None


@app.get("/")
def index():
    return FileResponse(Path(__file__).parent / "index.html")


@app.get("/api/state")
def state():
    try:
        api_up = httpx.get(f"{API}/health", timeout=2).status_code == 200
    except httpx.HTTPError:
        api_up = False
    fdd = _fdd_file()
    rules = _read(RULES)
    return {
        "job_api": {"url": API, "up": api_up},
        "fdd": {"name": fdd.name, "chars": len(FDD_TEXT.read_text(encoding="utf-8"))} if fdd else None,
        "rules": rules,
        "generate": _read(GEN_SUMMARY),
        "tests": _read(REPORTS / "results.json"),
        "load": _read(LOAD_SUMMARY),
    }


@app.post("/api/reset")
def reset():
    """Start from nothing: no FDD, no rules, no data, no reports. (LLM cache is kept.)"""
    for p in (WS, ROOT / "generated", JMETER / "results"):
        shutil.rmtree(p, ignore_errors=True)
    for p in REPORTS.glob("*"):
        p.unlink()
    for p in (JMETER / "reports").glob("*"):
        shutil.rmtree(p, ignore_errors=True)
    for d in (WS, ROOT / "generated"):
        d.mkdir(parents=True, exist_ok=True)
    try:
        httpx.post(f"{API}/api/test/reset", timeout=5)
    except httpx.HTTPError:
        pass
    return {"ok": True}


@app.post("/api/fdd")
async def upload_fdd(request: Request):
    name = Path(request.headers.get("x-filename", "fdd.docx")).name
    if not name.lower().endswith(".docx"):
        raise HTTPException(400, "upload a Word .docx FDD")
    data = await request.body()
    reset()
    FDD_DIR.mkdir(parents=True, exist_ok=True)
    path = FDD_DIR / name
    path.write_bytes(data)
    try:
        text = docx_to_text(path)
    except Exception as e:                                # noqa: BLE001 - show any read error to the user
        shutil.rmtree(FDD_DIR)
        raise HTTPException(400, f"could not read the .docx: {e}")
    FDD_TEXT.write_text(text, encoding="utf-8")
    headings = [l.lstrip("# ") for l in text.splitlines() if l.startswith("#")]
    return {"name": name, "bytes": len(data), "chars": len(text), "headings": headings}


@app.get("/api/fdd/text")
def fdd_text():
    return {"text": FDD_TEXT.read_text(encoding="utf-8") if FDD_TEXT.exists() else ""}


@app.post("/api/extract")
def extract(fresh: bool = Body(False, embed=True)):
    if not FDD_TEXT.exists():
        raise HTTPException(400, "upload the FDD first")
    try:
        spec, info = extract_mod.extract(FDD_TEXT.read_text(encoding="utf-8"), use_cache=not fresh)
    except Exception as e:                                # noqa: BLE001
        raise HTTPException(502, f"extraction failed: {e}")
    for p in (GEN_SUMMARY, LOAD_SUMMARY, REPORTS / "results.json"):
        p.unlink(missing_ok=True)
    meta = {"status": "draft", "extracted_at": datetime.now().isoformat(timespec="seconds"), "llm": info,
            "fdd": _fdd_file().name}
    spec_mod.save(RULES, spec, meta)
    return _read(RULES)


@app.post("/api/rules")
def save_rules(body: dict = Body(...)):
    """Reviewer edits: save as draft again (must still match the schema)."""
    try:
        spec = spec_mod.Spec.model_validate(body)
    except ValidationError as e:
        raise HTTPException(422, str(e))
    meta = (_read(RULES) or {}).get("meta", {})
    meta.update(status="draft", edited_at=datetime.now().isoformat(timespec="seconds"))
    spec_mod.save(RULES, spec, meta)
    return _read(RULES)


@app.post("/api/approve")
def approve(reviewer: str = Body("QA reviewer", embed=True)):
    rules = _read(RULES)
    if not rules:
        raise HTTPException(400, "extract the rules first")
    spec = spec_mod.Spec.model_validate(rules["spec"])
    meta = {**rules["meta"], "status": "approved", "approved_by": reviewer,
            "approved_at": datetime.now().isoformat(timespec="seconds")}
    spec_mod.save(RULES, spec, meta)
    return _read(RULES)


@app.post("/api/generate")
def generate(batches: int = Body(200, embed=True)):
    try:
        summary = gen.run(RULES, batches, API)
    except (RuntimeError, httpx.HTTPError, FileNotFoundError) as e:
        raise HTTPException(400, str(e))
    cases = json.loads((ROOT / "generated" / "cases.json").read_text(encoding="utf-8"))
    rule_src = {r["id"]: r["source"] for r in _read(RULES)["spec"]["rules"]}
    sample, seen = [], set()
    for c in cases:                                       # one example per expected outcome
        key = (c["expected"]["status"], c["expected"]["error"] or c["expected"]["warning"])
        if key not in seen:
            seen.add(key)
            sample.append({"case_id": c["case_id"], "client": c["client"], "payload": c["payload"],
                           "expected": c["expected"], "source": rule_src.get(c["expected"]["rule"], "")})
    summary.update(generated_at=datetime.now().isoformat(timespec="seconds"), sample=sample)
    GEN_SUMMARY.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    (REPORTS / "results.json").unlink(missing_ok=True)
    LOAD_SUMMARY.unlink(missing_ok=True)
    return summary


@app.post("/api/run-tests")
def run_tests():
    if not GEN_SUMMARY.exists():
        raise HTTPException(400, "generate the data first")
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=ROOT,
                       capture_output=True, text=True, env={**os.environ, "TTOC_API": API}, timeout=600)
    res = _read(REPORTS / "results.json") or {}
    res["exit_code"] = p.returncode
    res["log_tail"] = p.stdout[-1500:]
    res["failures"] = [r for r in res.get("results", []) if r["outcome"] != "passed"][:50]
    res.pop("results", None)
    return res


def _jmeter_stats(since: float = 0) -> dict:
    """Stats from the newest JMeter results file written after `since` (epoch seconds)."""
    files = sorted((p for p in (JMETER / "results").glob("*.csv") if p.stat().st_mtime >= since),
                   key=lambda p: p.stat().st_mtime)
    if not files:
        return {}
    rows = list(csv.DictReader(open(files[-1], encoding="utf-8")))
    by = defaultdict(list)
    for r in rows:
        by[r["label"]].append(r)
    out = []
    for label, rs in sorted(by.items()):
        t = sorted(int(r["elapsed"]) for r in rs)
        out.append({"label": label, "samples": len(rs), "failed": sum(r["success"] != "true" for r in rs),
                    "avg_ms": round(statistics.mean(t)), "p95_ms": t[max(0, int(len(t) * .95) - 1)],
                    "max_ms": t[-1], "codes": sorted({r["responseCode"] for r in rs})})
    ts = [int(r["timeStamp"]) for r in rows]
    wall = (max(ts) - min(ts)) / 1000 or 1
    total = len(rows)
    failed = sum(r["success"] != "true" for r in rows)
    return {"labels": out, "total": total, "failed": failed, "error_pct": round(100 * failed / total, 2),
            "seconds": round(wall, 1), "throughput": round(total / wall, 1),
            "failures": [{"label": r["label"], "code": r["responseCode"], "message": r["failureMessage"]}
                         for r in rows if r["success"] != "true"][:20]}


@app.post("/api/run-load")
def run_load(threads: int | None = Body(None, embed=True)):
    rules = _read(RULES)
    if not rules or not GEN_SUMMARY.exists():
        raise HTTPException(400, "generate the data first")
    perf = rules["spec"]["performance"]
    threads = threads or perf["threads"]
    host, _, port = API.split("//")[1].partition(":")
    args = ["cmd", "/c", str(ROOT / "mvnw.cmd"), "-q", "verify", f"-Dperf.host={host}",
            f"-Dperf.port={port or 80}", f"-Dperf.threads={threads}", f"-Dperf.batch_size={perf['batch_size']}",
            f"-Dperf.max_ms={perf['max_ms']}", f"-Dperf.max_error_pct={perf['max_error_pct']}"]
    started = time.time()
    p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=1800)
    summary = {**_jmeter_stats(since=started - 1), "threads": threads, "sla_ms": perf["max_ms"],
               "max_error_pct": perf["max_error_pct"], "batch_size": perf["batch_size"],
               "passed": p.returncode == 0, "maven_tail": (p.stdout + p.stderr)[-1500:],
               "dashboard": "/files/jmeter/ttoc_bulk_load/index.html",
               "ran_at": datetime.now().isoformat(timespec="seconds")}
    LOAD_SUMMARY.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary
