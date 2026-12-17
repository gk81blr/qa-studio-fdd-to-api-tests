"""Bulk endpoint rules from the FDD's bulk section (limits, per-record results, overall status)."""
import itertools

import pytest

from testgen.generate import Ids
from testgen.oracle import bulk_overall
from tests.conftest import load_cases, load_spec

SPEC = load_spec()
CASES = [c for c in load_cases() if c["kind"] == "combination"]
if not CASES or SPEC is None:
    pytest.skip("no generated cases - approve the rules and generate first", allow_module_level=True)

E, B = SPEC.api_errors, SPEC.bulk
CLIENTS = sorted({c["client"] for c in CASES})
# client with the most accepted combinations (feature off usually)
OPEN_CLIENT = max(CLIENTS, key=lambda cl: sum(c["client"] == cl and c["expected"]["status"] == 201 for c in CASES))
STRICT_CLIENT = min(CLIENTS, key=lambda cl: sum(c["client"] == cl and c["expected"]["status"] == 201 for c in CASES))
_ids = Ids(SPEC.base_payload[SPEC.id_field], 2)


def rows(client, accepted=None, n=None):
    picked = [c for c in CASES if c["client"] == client
              and (accepted is None or (c["expected"]["status"] == 201) == accepted)]
    picked = picked[:n] if n else picked
    return [({**c["payload"], SPEC.id_field: _ids.next()}, c["expected"]) for c in picked]


def post_bulk(api, client, jobs, **params):
    return api.post(SPEC.bulk_endpoint.format(client_id=client), json={SPEC.bulk_body_key: jobs}, params=params)


def check(record_property, r, expected_status):
    body = r.json()
    record_property("expected", str(expected_status))
    record_property("actual", f"{r.status_code} {body.get('summary', body.get('error', ''))}")
    assert r.status_code == expected_status, body
    return body


@pytest.mark.parametrize("client", CLIENTS)
def test_all_combinations_in_one_batch(api, client, record_property):
    """Every combination for one client in one batch: each record's result matches the oracle."""
    data = rows(client)
    body = check(record_property, post_bulk(api, client, [j for j, _ in data]),
                 bulk_overall([e["status"] for _, e in data], SPEC))
    assert body["summary"]["received"] == len(data)
    for (job, exp), res in zip(data, body["results"]):
        assert res["http_status"] == exp["status"], (job, res)
        assert res.get("error", "") == exp["error"], (job, res)


def test_all_accepted(api, record_property):
    data = rows(OPEN_CLIENT, accepted=True)
    body = check(record_property, post_bulk(api, OPEN_CLIENT, [j for j, _ in data]), B.status_all_ok)
    assert body["summary"]["created"] == len(data)


def test_all_rejected(api, record_property):
    data = rows(STRICT_CLIENT, accepted=False, n=20)
    body = check(record_property, post_bulk(api, STRICT_CLIENT, [j for j, _ in data]), B.status_all_rejected)
    assert body["summary"]["created"] == 0


def test_resend_is_duplicate_and_skip_param_skips(api, record_property):
    jobs = [j for j, _ in rows(OPEN_CLIENT, accepted=True, n=5)]
    assert post_bulk(api, OPEN_CLIENT, jobs).status_code == B.status_all_ok
    assert post_bulk(api, OPEN_CLIENT, jobs).status_code == B.status_all_duplicates
    body = check(record_property, post_bulk(api, OPEN_CLIENT, jobs, **{B.skip_param: "true"}), B.status_all_ok)
    assert body["summary"]["skipped"] == 5


def test_duplicate_inside_one_batch(api, record_property):
    job = rows(OPEN_CLIENT, accepted=True, n=1)[0][0]
    body = check(record_property, post_bulk(api, OPEN_CLIENT, [job, job]), B.status_mixed)
    assert [x["http_status"] for x in body["results"]] == [201, E.duplicate.status]


def test_max_batch_is_allowed(api, record_property):
    t = rows(OPEN_CLIENT, accepted=True, n=1)[0][0]
    jobs = [{**t, SPEC.id_field: _ids.next()} for _ in range(B.max_batch)]
    check(record_property, post_bulk(api, OPEN_CLIENT, jobs), B.status_all_ok)


def test_one_over_max_batch_is_refused(api, record_property):
    t = rows(OPEN_CLIENT, accepted=True, n=1)[0][0]
    jobs = [{**t, SPEC.id_field: _ids.next()} for _ in range(B.max_batch + 1)]
    body = check(record_property, post_bulk(api, OPEN_CLIENT, jobs), E.batch_too_large.status)
    assert body["error"] == E.batch_too_large.error


def test_empty_batch(api, record_property):
    body = check(record_property, post_bulk(api, OPEN_CLIENT, []), E.empty_batch.status)
    assert body["error"] == E.empty_batch.error


def test_unknown_client(api, record_property):
    body = check(record_property, post_bulk(api, "UNKNOWN01", [j for j, _ in rows(OPEN_CLIENT, True, 2)]),
                 E.unknown_client.status)
    assert body["error"] == E.unknown_client.error


def test_one_unreadable_record_refuses_whole_batch(api, record_property):
    jobs = [j for j, _ in rows(OPEN_CLIENT, accepted=True, n=3)]
    jobs[1][SPEC.date_field] = "not-a-date"
    body = check(record_property, post_bulk(api, OPEN_CLIENT, jobs), E.request_validation.status)
    assert body["error"] == E.request_validation.error
