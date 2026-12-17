"""Rules spec: the structured form of an FDD that the generator, oracle, tests and JMeter run from.

The LLM fills this in from the FDD; a person reviews and approves it. After that
everything is deterministic: no LLM is used to generate data or decide pass/fail.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

RuleType = Literal["format", "exists_in_reference", "requires_field", "must_match_mapping",
                   "required_when_active"]


class Reference(BaseModel):
    name: str = Field(description="short name, e.g. 'soc'")
    endpoint: str = Field(description="GET path that lists the reference rows")
    key: str = Field(description="column in each row that holds the code")


class Rule(BaseModel):
    id: str = Field(description="R01, R02 ... in the FDD's precedence order")
    order: int = Field(description="1 = checked first; when a job breaks several rules the lowest order is reported")
    type: RuleType
    field: str = Field(description="request field the rule checks")
    pattern: Optional[str] = Field(None, description="format: full-match regex")
    reference: Optional[str] = Field(None, description="exists_in_reference / must_match_mapping: reference name")
    requires: Optional[str] = Field(None, description="requires_field: the other field that must be present")
    key_field: Optional[str] = Field(None, description="must_match_mapping: request field whose reference row gives the right value")
    mapping_value: Optional[str] = Field(None, description="must_match_mapping: column in that reference row holding the right value")
    only_if: Optional[str] = Field(None, description="required_when_active only: '<request field>.<boolean column of that "
                                   "field's reference row>', e.g. 'bank_id.is_foreign'. Omit when the field is always required")
    status: int
    error: str
    warning_before_effective: Optional[str] = Field(None, description="required_when_active: warning code when switch on but date before go-live")
    source: str = Field(description="the sentence(s) of the FDD this rule comes from, quoted")


class ApiError(BaseModel):
    status: int
    error: str


class ApiErrors(BaseModel):
    unknown_client: ApiError
    request_validation: ApiError
    duplicate: ApiError
    batch_too_large: ApiError
    empty_batch: ApiError


class Bulk(BaseModel):
    max_batch: int
    skip_param: str = Field(description="NAME of the query parameter that turns duplicates into skipped, "
                                        "without '=' or value, e.g. 'skip_existing'")
    status_all_ok: int
    status_mixed: int
    status_all_duplicates: int
    status_all_rejected: int

    @field_validator("skip_param")
    @classmethod
    def _name_only(cls, v: str) -> str:
        return v.split("=")[0].strip().lstrip("?")      # LLM sometimes returns 'skip_existing=true'


class Performance(BaseModel):
    batch_size: int
    threads: int
    max_ms: int
    max_error_pct: float = Field(description="percent: 1 means 1%, not 0.01")


class Spec(BaseModel):
    fdd_id: str
    title: str
    single_endpoint: str = Field(description="POST path for one record, with {client_id}")
    bulk_endpoint: str = Field(description="POST path for a batch, with {client_id}")
    bulk_body_key: str = Field(description="key in the bulk body that holds the list, e.g. 'jobs'")
    clients_endpoint: str
    features_endpoint: str = Field(description="path with {client_id}")
    feature_switch: str
    id_field: str = Field(description="field that identifies the employee")
    date_field: str = Field(description="effective date field")
    base_payload: dict = Field(description="example values of the existing (unchanged) fields")
    new_fields: list[str]
    references: list[Reference]
    rules: list[Rule]
    api_errors: ApiErrors
    bulk: Bulk
    performance: Performance

    @model_validator(mode="after")
    def _consistent(self):
        names = {r.name for r in self.references}
        for r in self.rules:
            if r.type == "required_when_active":
                r.reference = None                          # resolved from only_if
            if r.reference and r.reference not in names:
                raise ValueError(f"rule {r.id}: reference '{r.reference}' is not in references {sorted(names)}")
            need = {"format": ["pattern"], "exists_in_reference": ["reference"], "requires_field": ["requires"],
                    "must_match_mapping": ["reference", "key_field", "mapping_value"],
                    "required_when_active": []}[r.type]
            missing = [k for k in need if getattr(r, k) is None]
            if missing:
                raise ValueError(f"rule {r.id} ({r.type}) needs {missing}")
        seen = set()
        for r in self.rules:
            if r.type != "required_when_active":
                continue
            if r.field in seen:
                raise ValueError(f"rule {r.id}: only ONE required_when_active rule per field; put the "
                                 "before-go-live warning in warning_before_effective of the same rule")
            seen.add(r.field)
            if r.only_if:
                fld, _, col = r.only_if.partition(".")
                if not col or fld not in self.new_fields + list(self.base_payload):
                    raise ValueError(f"rule {r.id}: only_if '{r.only_if}' must be '<request field>.<column>'; "
                                     "the feature switch is handled automatically, never put it in a rule")
                if not self.reference_of(fld):
                    raise ValueError(f"rule {r.id}: only_if field '{fld}' has no exists_in_reference rule")
        if self.id_field not in self.base_payload or self.date_field not in self.base_payload:
            raise ValueError("base_payload must contain id_field and date_field")
        return self

    def reference_of(self, field: str) -> Optional[str]:
        """Reference a request field is checked against (from its exists_in_reference rule)."""
        return next((r.reference for r in self.rules if r.type == "exists_in_reference" and r.field == field), None)

    def ordered_rules(self) -> list[Rule]:
        return sorted(self.rules, key=lambda r: r.order)


def load(path: Path) -> tuple[Spec, dict]:
    """Returns (spec, meta). File layout: {"meta": {...status...}, "spec": {...}}"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Spec.model_validate(data["spec"]), data.get("meta", {})


def save(path: Path, spec: Spec, meta: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps({"meta": meta, "spec": spec.model_dump()}, indent=1), encoding="utf-8")
