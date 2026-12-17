# QA Studio: FDD to API tests and load test

Start from nothing, upload the FDD, and get combination test data, API tests and a JMeter load test.
Example change: OBBBA "no tax on tips" adds `soc_code` and `ttoc_code` to the Job API
([FDD-PAY-2026-014](fdd/FDD-PAY-2026-014_Tipped_Occupation_Codes.md)).

```
 FDD (.docx)                       product team
     |
 1 read text                       testgen/fdd_reader.py   (stdlib, no Word needed)
 2 AI extracts rules (DRAFT)       testgen/extract.py      gpt-4o, JSON mode, Pydantic schema, repair retry, cache
     |                                                     every rule quotes the FDD sentence it came from
 3 person reviews + APPROVES       studio UI               nothing below runs on a draft
     |
 4 generate combinations           testgen/generate.py     NO AI: reference codes, clients, go-live dates read
     |                             testgen/oracle.py       from the API; expected result from the approved rules
     +--> generated/cases.csv      single-record cases with expected status / error / warning + FDD rule
     +--> generated/jmeter/        bulk batches (valid 201 / mixed 207 / invalid 422)
     |
 5 API tests                       pytest (tests/)         -> reports/api_test_report.html
 6 load test                       JMeter via Maven        -> target/jmeter/reports/ttoc_bulk_load/index.html
                                   batch size, SLA, threads and error limit come from the FDD
```

The AI is used once, to read the FDD. Test data and pass/fail are deterministic, so every run is repeatable.

## What is what

| Path | What |
|---|---|
| `fdd/` | Sample FDD (.docx to upload, .md source) |
| `studio/` | QA Studio web UI (FastAPI + one HTML page), port 8045 |
| `testgen/spec.py` | Rules spec schema: the contract between the AI and the test engine |
| `testgen/extract.py` | FDD text to rules spec (OpenAI). Cached in `cache/llm/` by FDD hash, so reruns are free and work offline |
| `testgen/generate.py`, `oracle.py` | Combinations and expected results, driven only by the spec |
| `tests/` | pytest: every case on the single endpoint, bulk rules on the bulk endpoint |
| `jmeter/ttoc_bulk_load.jmx`, `pom.xml` | JMeter plan run through Maven; build fails above the FDD error limit |
| `api/`, `db/` | Stand-in for the Job API that development provides (FastAPI + SQLite, port 8040) |
| `workspace/` | Current run: uploaded FDD, rules spec (draft/approved). Cleared by **Reset** |

## Rule types the AI may use

`format`, `exists_in_reference`, `requires_field`, `must_match_mapping`, `required_when_active`
(with optional `only_if` such as `soc_code.is_tipped` and a warning before go-live).
Feature switch and go-live date logic is built into the engine, so the AI cannot get it wrong.

Checks that caught real AI mistakes while building this:
- gpt-4o-mini modelled the feature switch as a reference flag; the schema validator rejects that, and gpt-4o is the default.
- The AI returned `skip_existing=true` as the parameter name; the bulk test failed on it, and the spec now keeps only the name.

## Run

Uses the `payroll_kg` venv (has fastapi, uvicorn, httpx, pytest, openai). Own venv:
`python -m venv .venv` then `.venv\Scripts\pip install -r requirements.txt`.
OpenAI key: `OPENAI_API_KEY` in `.env` here, else it is read from `..\payroll_run\.env`.

Terminal 1, the API under test:

```powershell
.\scripts\start-api.ps1
```

Terminal 2, the studio, then open http://127.0.0.1:8045:

```powershell
.\scripts\start-studio.ps1
```

In the studio: **Reset**, drop `fdd\FDD-PAY-2026-014_Tipped_Occupation_Codes.docx`,
**Extract rules**, check the table, **Approve rules**, **Generate**, **Run API tests**, **Run load test**.

Without the UI (needs an approved `workspace\rules.json`):

```powershell
.\scripts\run-all.ps1
```

## Points for the demo

- Start empty: the only input is the FDD. The AI drafts, a person approves, then the machine does the volume.
- Traceability: each rule and each test case points back to the FDD sentence (`fdd_rule`, `fdd_text` in cases.csv).
- The generator reads reference data from the API, so a new tipped occupation produces new cases without code changes.
- The oracle is QA's reading of the FDD, separate from the API code. A mismatch is a finding: API bug or unclear FDD.
- In JMeter a 207 or 422 can be the right answer, so the assertion compares with `expected_status` from the CSV.
- Real project: point `TTOC_API` at development's test environment; `/api/test/reset` becomes a test-data reset.
- Cost: one extraction is about 5k tokens, $0.02 with gpt-4o, cached after that.
