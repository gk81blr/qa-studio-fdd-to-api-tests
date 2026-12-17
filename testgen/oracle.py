"""Expected result for one record, from the APPROVED rules spec (extracted from the FDD).

The oracle is QA's reading of the FDD, separate from the API code. If the API and
the oracle disagree, either the API has a bug or the FDD is unclear: both are findings.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from testgen.spec import Spec


@dataclass
class Expected:
    status: int
    error: str = ""
    rule: str = ""
    warning: str = ""


class RefData:
    """Reference rows from the API, indexed by code: {'soc': {'35-3031': {...row...}}}"""

    def __init__(self, spec: Spec, rows: dict[str, list[dict]]):
        self.spec = spec
        self.by_name = {r.name: {str(row[r.key]): row for row in rows[r.name]} for r in spec.references}

    def row(self, ref: str, code):
        return self.by_name.get(ref, {}).get(code) if code is not None else None

    def codes(self, ref: str) -> list[str]:
        return sorted(self.by_name[ref])


def feature_active(job: dict, feature: dict, spec: Spec) -> bool:
    return bool(feature.get("enabled")) and job[spec.date_field] >= (feature.get("effective_from") or "9999")


def expected_for(job: dict, feature: dict, ref: RefData, spec: Spec) -> Expected:
    """feature: {'enabled', 'effective_from'} of the client's switch."""
    warning = None
    for r in spec.ordered_rules():
        v = job.get(r.field)
        fail = False
        if r.type == "format":
            fail = v is not None and not re.fullmatch(r.pattern, str(v))
        elif r.type == "exists_in_reference":
            fail = v is not None and ref.row(r.reference, v) is None
        elif r.type == "requires_field":
            fail = v is not None and job.get(r.requires) is None
        elif r.type == "must_match_mapping":
            key_row = ref.row(r.reference, job.get(r.key_field))
            fail = v is not None and (key_row is None or str(key_row.get(r.mapping_value)) != str(v))
        elif r.type == "required_when_active":
            if not feature.get("enabled") or v is not None:
                continue                                    # switch off: new fields optional
            if r.only_if:
                fld, _, col = r.only_if.partition(".")
                cond_row = ref.row(spec.reference_of(fld), job.get(fld))
                if not (cond_row and cond_row.get(col)):
                    continue
            if feature_active(job, feature, spec):
                fail = True
            elif r.warning_before_effective and warning is None:
                warning = (r.warning_before_effective, r.id)
                continue
        if fail:
            return Expected(r.status, r.error, r.id)
    if warning:
        return Expected(201, warning=warning[0], rule=warning[1])
    return Expected(201)


def bulk_overall(row_statuses: list[int], spec: Spec, skip_existing: bool = False) -> int:
    """Overall batch status from per-row statuses, as the FDD's bulk section says."""
    b, dup = spec.bulk, spec.api_errors.duplicate.status
    ok = {201}
    rejected = [s for s in row_statuses if s not in ok and not (s == dup and skip_existing)]
    if not rejected:
        return b.status_all_ok
    if len(rejected) < len(row_statuses):
        return b.status_mixed
    if all(s == dup for s in rejected):
        return b.status_all_duplicates
    return b.status_all_rejected
