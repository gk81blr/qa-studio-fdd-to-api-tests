"""Shared fixtures + a small HTML report (reports/api_test_report.html)."""
from __future__ import annotations

import html
import json
import os
from collections import Counter
from datetime import datetime
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
BASE_URL = os.environ.get("TTOC_API", "http://127.0.0.1:8040")
CASES_FILE = ROOT / "generated" / "cases.json"
SPEC_FILE = ROOT / "workspace" / "rules.json"
_results: list[dict] = []


def load_cases() -> list[dict]:
    if not CASES_FILE.exists():
        return []
    return json.loads(CASES_FILE.read_text())


@pytest.fixture(scope="session")
def api():
    with httpx.Client(base_url=BASE_URL, timeout=30) as c:
        try:
            c.get("/health").raise_for_status()
        except httpx.HTTPError:
            pytest.exit(f"Job API not reachable at {BASE_URL}. Start it first (scripts/start-api.ps1).", 2)
        c.post("/api/test/reset").raise_for_status()
        yield c


def load_spec():
    from testgen import spec
    return spec.load(SPEC_FILE)[0] if SPEC_FILE.exists() else None


def _title() -> str:
    sp = load_spec()
    return f"{sp.fdd_id} {sp.title}" if sp else "no spec"


def pytest_runtest_logreport(report):
    if report.when == "call" or (report.when == "setup" and report.outcome != "passed"):
        _results.append({"test": report.nodeid.split("::", 1)[-1], "outcome": report.outcome,
                         **dict(report.user_properties)})


def pytest_sessionfinish(session):
    if not _results:
        return
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    counts = Counter(r["outcome"] for r in _results)
    by_rule = Counter((r.get("expected", ""), r["outcome"]) for r in _results)
    rows = "\n".join(
        f"<tr class='{r['outcome']}'><td>{html.escape(r['test'])}</td>"
        f"<td>{html.escape(str(r.get('expected', '')))}</td><td>{html.escape(str(r.get('actual', '')))}</td>"
        f"<td>{r['outcome']}</td></tr>" for r in _results)
    rule_rows = "\n".join(f"<tr><td>{html.escape(k[0])}</td><td>{k[1]}</td><td>{n}</td></tr>"
                          for k, n in sorted(by_rule.items()))
    (out / "results.json").write_text(json.dumps({"total": len(_results), "passed": counts["passed"],
                                                   "failed": counts["failed"], "results": _results}), encoding="utf-8")
    (out / "api_test_report.html").write_text(f"""<!doctype html><html><head><meta charset="utf-8">
<title>API test report</title><style>
body{{font-family:Segoe UI,Arial;margin:24px;color:#1f2933}} table{{border-collapse:collapse;margin-bottom:24px}}
td,th{{border:1px solid #ccc;padding:4px 8px;font-size:13px;text-align:left}} th{{background:#eef}}
tr.failed td{{background:#fde2e2}} tr.passed td:last-child{{color:#0a7a3e}} .k{{font-size:20px;margin-right:24px}}
</style></head><body><h1>API test report: {html.escape(_title())}</h1>
<p>{datetime.now():%Y-%m-%d %H:%M} &middot; API {BASE_URL}</p>
<p><span class="k">Total {len(_results)}</span><span class="k">Passed {counts['passed']}</span>
<span class="k">Failed {counts['failed']}</span></p>
<h2>By expected result</h2><table><tr><th>Expected</th><th>Outcome</th><th>Tests</th></tr>{rule_rows}</table>
<h2>All tests</h2><table><tr><th>Test</th><th>Expected</th><th>Actual</th><th>Outcome</th></tr>{rows}</table>
</body></html>""", encoding="utf-8")
