"""Every generated combination returns the status, error code and warning the FDD says."""
import pytest

from tests.conftest import CASES_FILE, load_cases, load_spec

CASES, SPEC = load_cases(), load_spec()
GENERATED = CASES_FILE.parent
if not CASES or SPEC is None:
    pytest.skip("no generated cases - approve the rules and generate first", allow_module_level=True)


def describe(status, body):
    if status in (200, 201):
        return f"{status} {','.join(w['code'] for w in body.get('warnings', []))}".strip()
    return f"{status} {body.get('error', '')}"


@pytest.mark.parametrize("case", CASES, ids=[c["case_id"] for c in CASES])
def test_single_record(api, case, record_property):
    exp = case["expected"]
    record_property("expected", f"{exp['status']} {exp['error'] or exp['warning']}".strip())
    record_property("rule", exp["rule"])
    # the request body is the payload file byte for byte: only that file is ingested
    body_file = GENERATED / case["payload_file"]
    r = api.post(SPEC.single_endpoint.format(client_id=case["client"]), content=body_file.read_bytes(),
                 headers={"Content-Type": "application/json"})
    body = r.json()
    record_property("actual", describe(r.status_code, body))

    assert r.status_code == exp["status"], body
    if exp["status"] == 201:
        assert [w["code"] for w in body.get("warnings", [])] == ([exp["warning"]] if exp["warning"] else []), body
    else:
        assert body.get("error") == exp["error"], body
