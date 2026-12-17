"""Generate test data combinations from the APPROVED rules spec + live reference data from the API.

Nothing here is specific to tipped occupations: fields, rules, reference lists,
clients and go-live dates all come from the spec (FDD) and the API.

  per new field (no mapping):  one valid value per flag value (e.g. tipped / not tipped), bad format,
                               unknown code, absent
  per mapped field:            correct for the key field, wrong (valid but other), unknown, absent
  x every client x effective dates around each go-live date
  + structural cases (unknown client, missing / bad id, bad date)

Outputs (generated/):
  cases.json / cases.csv     single-record cases with expected result and the FDD rule behind it
  jmeter/batch_NNNN.json     bulk payloads for the load test
  jmeter/batches.csv         path, client, expected status, kind  (JMeter CSV Data Set)

Run:  python -m testgen.generate [--spec workspace/rules.json] [--batches 200]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
from collections import Counter
from datetime import date, timedelta
from itertools import product
from pathlib import Path

import httpx

from testgen import spec as spec_mod
from testgen.oracle import RefData, bulk_overall, expected_for
from testgen.spec import Spec

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "generated"
SPEC_FILE = ROOT / "workspace" / "rules.json"
BASE_URL = os.environ.get("TTOC_API", "http://127.0.0.1:8040")


# ---------------------------------------------------------------- inputs from the API
def fetch(spec: Spec, base_url: str = BASE_URL) -> tuple[RefData, dict]:
    with httpx.Client(base_url=base_url, timeout=10) as c:
        rows = {r.name: c.get(r.endpoint).raise_for_status().json() for r in spec.references}
        clients = c.get(spec.clients_endpoint).raise_for_status().json()
        features = {}
        for cl in clients:
            cid = cl.get("client_id") or next(iter(cl.values()))
            f = c.get(spec.features_endpoint.format(client_id=cid)).raise_for_status().json()
            features[cid] = next((x for x in f if x.get("feature") == spec.feature_switch), {"enabled": False})
    return RefData(spec, rows), features


def effective_dates(features: dict, spec: Spec) -> list[str]:
    """One date before the first go-live, one between each pair, one after the last."""
    golive = sorted({date.fromisoformat(f["effective_from"]) for f in features.values()
                     if f.get("enabled") and f.get("effective_from")})
    if not golive:
        return [spec.base_payload[spec.date_field]]
    dates = [golive[0] - timedelta(days=17)]
    dates += [a + (b - a) / 2 for a, b in zip(golive, golive[1:])]
    dates.append(golive[-1] + timedelta(days=17))
    return [d.isoformat() for d in dates]


# ---------------------------------------------------------------- values per field
def _bad_format(valid: str, pattern: str) -> str:
    for cand in (re.sub(r"[^A-Za-z0-9]", "", valid), "X" + valid, valid + "0"):
        if not re.fullmatch(pattern, cand):
            return cand
    return "?"


def _unknown(valid: str, pattern: str | None, codes: list[str]) -> str:
    for d, l in (("9", "Z"), ("8", "Y"), ("7", "X")):
        cand = re.sub(r"[A-Za-z]", l, re.sub(r"\d", d, valid))
        if cand not in codes and (pattern is None or re.fullmatch(pattern, cand)):
            return cand
    return "UNKNOWN"


def field_cases(spec: Spec, ref: RefData) -> tuple[dict, dict]:
    """Returns (independent, mapped):
    independent: {field: {case_name: value}}
    mapped:      {field: (mapping rule, unknown value or None)}  values depend on the key field's value."""
    rules = spec.ordered_rules()
    mapping = {r.field: r for r in rules if r.type == "must_match_mapping"}
    flags = {}                                                 # field -> boolean columns used in only_if
    for r in rules:
        if r.type == "required_when_active" and r.only_if:
            fld, _, col = r.only_if.partition(".")
            flags.setdefault(fld, []).append(col)

    independent, mapped = {}, {}
    for f in spec.new_fields:
        refname = spec.reference_of(f)
        pattern = next((r.pattern for r in rules if r.type == "format" and r.field == f), None)
        codes = ref.codes(refname) if refname else []
        unknown = _unknown(codes[0], pattern, codes) if codes else None
        if f in mapping:
            mapped[f] = (mapping[f], unknown)
            continue
        cases = {}
        if flags.get(f) and refname:
            for col in flags[f]:
                label = col.removeprefix("is_")
                yes = next((c for c in codes if ref.row(refname, c).get(col)), None)
                no = next((c for c in codes if not ref.row(refname, c).get(col)), None)
                if yes:
                    cases[label] = yes
                if no:
                    cases[f"not_{label}"] = no
        elif codes:
            cases["valid"] = codes[0]
        valid = next(iter(cases.values()), None)
        if pattern and valid:
            cases["bad_format"] = _bad_format(valid, pattern)
        if unknown:
            cases["unknown"] = unknown
        cases["absent"] = None
        independent[f] = cases
    return independent, mapped


def mapped_cases(rule, unknown, job: dict, spec: Spec, ref: RefData) -> dict:
    key_row = ref.row(rule.reference, job.get(rule.key_field))
    correct = key_row.get(rule.mapping_value) if key_row else None
    codes = ref.codes(spec.reference_of(rule.field)) if spec.reference_of(rule.field) else []
    wrong = next((c for c in codes if c != correct), None)
    cases = {}
    if correct:
        cases["correct"] = correct
    if wrong:
        cases["wrong"] = wrong
    if unknown:
        cases["unknown"] = unknown
    cases["absent"] = None
    return cases


# ---------------------------------------------------------------- build
class Ids:
    """Unique employee ids in the shape of the FDD example (prefix + same number of digits)."""

    def __init__(self, example: str, block: int):
        self.prefix = re.match(r"^\D*", example).group()
        self.width = len(example) - len(self.prefix)
        self.n = block * 10 ** (self.width - 1)

    def next(self) -> str:
        self.n += 1
        return f"{self.prefix}{self.n:0{self.width}d}"


def build_cases(spec: Spec, ref: RefData, features: dict) -> list[dict]:
    independent, mapped = field_cases(spec, ref)
    ids, cases = Ids(spec.base_payload[spec.id_field], 1), []
    ind_fields = list(independent)
    for client, eff in product(sorted(features), effective_dates(features, spec)):
        for combo in product(*[independent[f].items() for f in ind_fields]):
            job = {**spec.base_payload, spec.date_field: eff}
            labels = []
            for f, (name, val) in zip(ind_fields, combo):
                labels.append(f"{f}={name}")
                if val is not None:
                    job[f] = val
            variants = [(job, labels)]
            for f, (rule, unknown) in mapped.items():
                variants = [({**j, **({f: v} if v is not None else {})}, l + [f"{f}={n}"])
                            for j, l in variants for n, v in mapped_cases(rule, unknown, j, spec, ref).items()]
            for j, l in variants:
                j = {**j, spec.id_field: ids.next()}
                exp = expected_for(j, features[client], ref, spec)
                cases.append(_case(len(cases) + 1, "combination", client, j, exp.__dict__, l))

    # structural cases: the request as a whole is refused (FDD section "current interface")
    e, good = spec.api_errors, {**spec.base_payload}
    for f, cs in independent.items():
        good[f] = next((v for v in cs.values() if v is not None), None)
    for f, (rule, _) in mapped.items():
        corr = mapped_cases(rule, None, good, spec, ref).get("correct")
        if corr:
            good[f] = corr
    good = {k: v for k, v in good.items() if v is not None}
    any_client = sorted(features)[0]
    bad_id = "ZZ" + good[spec.id_field][len(ids.prefix):] if ids.prefix != "ZZ" else "QQ12"
    structural = [
        ("unknown_client", "UNKNOWN01", {**good, spec.id_field: ids.next()}, e.unknown_client),
        (f"missing_{spec.id_field}", any_client, {k: v for k, v in good.items() if k != spec.id_field},
         e.request_validation),
        (f"bad_{spec.id_field}", any_client, {**good, spec.id_field: bad_id}, e.request_validation),
        (f"bad_{spec.date_field}", any_client, {**good, spec.id_field: ids.next(), spec.date_field: "2026-13-01"},
         e.request_validation),
    ]
    for name, client, job, err in structural:
        cases.append(_case(len(cases) + 1, "structural", client, job,
                           {"status": err.status, "error": err.error, "rule": "FDD 3", "warning": ""}, [name]))
    return cases


def _case(n: int, kind: str, client: str, job: dict, exp: dict, labels: list[str]) -> dict:
    return {"case_id": f"C{n:03d}_{client}_" + "_".join(labels), "kind": kind, "client": client,
            "labels": labels, "payload": job, "expected": exp}


def write_payloads(cases: list[dict]) -> None:
    """generated/payloads/<case_id>.json: only the request body, exactly what is sent to the API.
    Sets c["payload_file"] (relative to generated/) on every case."""
    folder = OUT / "payloads"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.json"):
        old.unlink()
    for c in cases:
        name = f"payloads/{c['case_id']}.json"
        (OUT / name).write_text(json.dumps(c["payload"], indent=1), encoding="utf-8")
        c["payload_file"] = name


def write_cases(cases: list[dict], spec: Spec) -> None:
    OUT.mkdir(exist_ok=True)
    write_payloads(cases)
    (OUT / "cases.json").write_text(json.dumps(cases, indent=1), encoding="utf-8")
    rule_src = {r.id: r.source for r in spec.rules}
    with open(OUT / "cases.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["case_id", "kind", "client", "combination", "expected_status", "expected_error",
                    "expected_warning", "fdd_rule", "fdd_text", "payload_file", "payload"])
        for c in cases:
            e = c["expected"]
            w.writerow([c["case_id"], c["kind"], c["client"], " ".join(c["labels"]), e["status"], e["error"],
                        e["warning"], e["rule"], rule_src.get(e["rule"], ""), c["payload_file"],
                        json.dumps(c["payload"])])


def write_jmeter_batches(cases: list[dict], spec: Spec, n_batches: int, seed: int = 7) -> Counter:
    size, rnd = spec.performance.batch_size, random.Random(seed)
    combos = [c for c in cases if c["kind"] == "combination"]
    clients = sorted({c["client"] for c in combos})
    good = {cl: [c for c in combos if c["client"] == cl and c["expected"]["status"] == 201] for cl in clients}
    bad = {cl: [c for c in combos if c["client"] == cl and c["expected"]["status"] != 201] for cl in clients}
    clients = [cl for cl in clients if good[cl] and bad[cl]]

    folder = OUT / "jmeter"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("batch_*.json"):
        old.unlink()
    ids = Ids(spec.base_payload[spec.id_field], 3)
    rows, mix = [], Counter()
    for b in range(1, n_batches + 1):
        client = clients[b % len(clients)]
        kind = "invalid" if b % 40 == 0 else "mixed" if b % 8 == 0 else "valid"
        n_bad = {"valid": 0, "mixed": max(1, size // 10), "invalid": size}[kind]
        templates = rnd.choices(bad[client], k=n_bad) + rnd.choices(good[client], k=size - n_bad)
        rnd.shuffle(templates)
        jobs = [{**t["payload"], spec.id_field: ids.next()} for t in templates]
        expected = bulk_overall([t["expected"]["status"] for t in templates], spec)
        path = folder / f"batch_{b:04d}.json"
        path.write_text(json.dumps({spec.bulk_body_key: jobs}))
        rows.append([path.as_posix(), spec.bulk_endpoint.format(client_id=client), client, expected, kind])
        mix[f"{kind} -> {expected}"] += 1
    with open(folder / "batches.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["batch_file", "path", "client", "expected_status", "kind"])
        w.writerows(rows)
    return mix


def run(spec_file: Path = SPEC_FILE, n_batches: int = 200, base_url: str = BASE_URL) -> dict:
    spec, meta = spec_mod.load(spec_file)
    if meta.get("status") != "approved":
        raise RuntimeError("rules spec is not approved yet - review it first")
    ref, features = fetch(spec, base_url)
    cases = build_cases(spec, ref, features)
    write_cases(cases, spec)
    mix = write_jmeter_batches(cases, spec, n_batches)
    outcome = Counter(f"{c['expected']['status']} {c['expected']['error'] or c['expected']['warning'] or 'ok'}"
                      for c in cases)
    return {"cases": len(cases), "by_outcome": dict(sorted(outcome.items())), "batches": dict(sorted(mix.items())),
            "batch_size": spec.performance.batch_size, "clients": sorted(features),
            "dates": effective_dates(features, spec),
            "dimensions": {f: list(v) for f, v in field_cases(spec, ref)[0].items()}
                          | {f: ["correct", "wrong", "unknown", "absent"] for f in field_cases(spec, ref)[1]}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", type=Path, default=SPEC_FILE)
    ap.add_argument("--batches", type=int, default=200)
    a = ap.parse_args()
    print(json.dumps(run(a.spec, a.batches), indent=1))


if __name__ == "__main__":
    main()
