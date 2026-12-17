"""FDD text -> rules spec, using an LLM (OpenAI). Output is a DRAFT for a person to review.

- JSON mode + Pydantic validation; one repair retry with the validation error.
- Cached by hash of (FDD text, model, prompt version): re-running the demo costs nothing.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from dotenv import load_dotenv
from pydantic import ValidationError

from testgen.spec import Spec

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "llm"   # kept on reset: re-runs are free and work offline
PROMPT_VERSION = "v3"

# key: project .env first, else the payroll_run project's .env (no copy of the secret)
load_dotenv(ROOT / ".env")
load_dotenv(ROOT.parent / "payroll_run" / ".env")
MODEL = os.getenv("EXTRACT_MODEL", "gpt-4o")   # gpt-4o-mini mis-modelled the feature switch
PRICE_PER_MTOK = {"gpt-4o-mini": (0.15, 0.60), "gpt-4o": (2.50, 10.00)}          # input, output USD

SYSTEM = """You are a senior payroll QA analyst. You turn a Functional Design Document (FDD) for an API change
into a machine-readable rules spec that test data will be generated from.

Rules:
- Use only facts written in the FDD. Never invent endpoints, codes, statuses or limits.
- Error codes, status codes, field names and paths exactly as written in the FDD.
- Every rule gets a `source`: the FDD sentence(s) it comes from, quoted word for word.
- Rule `order` follows the precedence the FDD gives. id R01, R02 ... in that order.
- Return one JSON object that matches the JSON schema below. No extra keys.

Rule types (use only these):
- format: field, if sent, must fully match `pattern` (write a regex).
- exists_in_reference: field, if sent, must be a key of reference `reference`.
- requires_field: field, if sent, needs field `requires` to be sent too.
- must_match_mapping: field, if sent, must equal column `mapping_value` of the `reference` row
  found by request field `key_field`.
- required_when_active: field must be sent when the client's feature switch is active
  (enabled and record date >= effective_from). The feature switch, its go-live date and "switch off = optional"
  are handled by the test engine: NEVER put the switch name in a rule.
  ONE rule per field. If it only applies to some records (e.g. "a tipped SOC needs a TTOC"), set
  `only_if` = "<request field>.<boolean column of that field's reference row>", e.g. "soc_code.is_tipped".
  If the FDD says records before go-live are accepted with a warning, put that warning code in
  `warning_before_effective` of the SAME rule.
- references: only code lists that request fields are checked against (not clients or features).

Example from a DIFFERENT FDD (bank details), to show the shape of two rules only:
{"id":"R01","order":1,"type":"format","field":"iban","pattern":"^[A-Z]{2}\\\\d{2}[A-Z0-9]{11,30}$",
 "status":422,"error":"invalid_iban","source":"An IBAN must start with a country code and check digits ..."}
{"id":"R04","order":4,"type":"required_when_active","field":"bic","only_if":"bank_id.is_foreign","status":422,"error":"bic_required","warning_before_effective":"bic_missing_early",
 "source":"For foreign banks the BIC is required once the client is live ..."}

JSON schema:
"""


def _cache_key(text: str) -> str:
    return hashlib.sha256(f"{PROMPT_VERSION}|{MODEL}|{text}".encode()).hexdigest()[:16]


def extract(fdd_text: str, use_cache: bool = True) -> tuple[Spec, dict]:
    """Returns (spec, info). info: model, cached, tokens, cost_usd, seconds, attempts."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cfile = CACHE / f"{_cache_key(fdd_text)}.json"
    if use_cache and cfile.exists():
        data = json.loads(cfile.read_text(encoding="utf-8"))
        return Spec.model_validate(data["spec"]), {**data["info"], "cached": True}

    from openai import OpenAI
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY not set (looked in .env and ../payroll_run/.env)")
    client = OpenAI(timeout=120, max_retries=2)
    messages = [
        {"role": "system", "content": SYSTEM + json.dumps(Spec.model_json_schema())},
        {"role": "user", "content": f"FDD:\n\n{fdd_text}"},
    ]
    t0, tokens_in, tokens_out, last = time.time(), 0, 0, None
    for attempt in (1, 2):
        resp = client.chat.completions.create(model=MODEL, messages=messages, temperature=0,
                                              response_format={"type": "json_object"})
        tokens_in += resp.usage.prompt_tokens
        tokens_out += resp.usage.completion_tokens
        text = resp.choices[0].message.content or ""
        try:
            spec = Spec.model_validate_json(text)
            break
        except ValidationError as e:
            last = e
            (CACHE / "last_invalid_output.json").write_text(text, encoding="utf-8")
            messages += [{"role": "assistant", "content": text},
                         {"role": "user", "content": f"That JSON does not match the schema:\n{e}\nReturn the corrected JSON only."}]
    else:
        raise RuntimeError(f"LLM output still invalid after repair: {last}")

    pin, pout = PRICE_PER_MTOK.get(MODEL, (0, 0))
    info = {"model": MODEL, "cached": False, "attempts": attempt, "tokens_in": tokens_in,
            "tokens_out": tokens_out, "cost_usd": round((tokens_in * pin + tokens_out * pout) / 1e6, 5),
            "seconds": round(time.time() - t0, 1)}
    cfile.write_text(json.dumps({"spec": spec.model_dump(), "info": info}, indent=1), encoding="utf-8")
    return spec, info


if __name__ == "__main__":
    import sys
    from testgen.fdd_reader import docx_to_text
    s, i = extract(docx_to_text(Path(sys.argv[1])), use_cache="--fresh" not in sys.argv)
    print(json.dumps(i))
    print(json.dumps(s.model_dump(), indent=1))
