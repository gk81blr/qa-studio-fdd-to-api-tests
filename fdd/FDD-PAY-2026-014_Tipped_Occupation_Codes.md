---
title: "Functional Design Document: Tipped Occupation Codes on Job Data"
subtitle: "FDD-PAY-2026-014 · Version 1.2 · Payroll Platform - HR Integration"
---

# 1. Document control

| Item | Value |
|---|---|
| Document ID | FDD-PAY-2026-014 |
| Change driver | One Big Beautiful Bill Act (OBBBA), "no tax on tips" deduction |
| Affected interface | Job API (inbound job data from client HR systems) |
| Author | Payroll product management |
| Status | Approved for build |

# 2. Business background

From tax year 2026 employees may deduct qualified tips, but only if they work in an occupation on the
Treasury list of occupations that customarily and regularly received tips. To report qualified tips on the
W-2 the payroll platform must know, for every job, the employee's occupation.

Two codes are used. The **SOC code** is the Bureau of Labor Statistics Standard Occupational Classification,
written as two digits, a hyphen and four digits (for example 35-3031 for Waiters and Waitresses). The
**Treasury Tipped Occupation Code (TTOC)** is a three-digit code. Every tipped SOC has exactly one TTOC.
SOC codes that are not tipped have no TTOC.

Clients adopt the change at different times. Each client has a feature switch called TIPS_REPORTING with its
own go-live date, so the new fields cannot simply be made mandatory for everyone.

# 3. Current interface

Client HR systems send job records to the platform. Existing fields, unchanged by this design:

| Field | Description | Example |
|---|---|---|
| emplid | Employee ID: "KU" followed by 4 to 6 digits | KU100231 |
| effective_date | Date the job record takes effect (YYYY-MM-DD) | 2026-02-01 |
| job_code | Client job code, 1 to 10 characters | SRV01 |

Endpoints:

- Single job: `POST /api/clients/{client_id}/jobs`, returns 201 with the created job.
- Bulk load: `POST /api/clients/{client_id}/jobs/bulk`, body `{"jobs": [...]}`.
- A job is identified by client, employee and effective date; sending the same one again is rejected with
  HTTP 409 and error `duplicate_job`.
- A request the API cannot read (missing existing field, wrong date, wrong employee ID) is rejected as a
  whole with HTTP 422 and error `request_validation`. An unknown client gives HTTP 404 `unknown_client`.

Reference data is published by the platform:

- `GET /api/reference/soc`: every SOC with `soc_code`, `title`, `is_tipped` and its `ttoc_code` (empty for
  non-tipped occupations).
- `GET /api/reference/ttoc`: every valid TTOC with `ttoc_code` and `title`.
- `GET /api/clients`: the clients, and `GET /api/clients/{client_id}/features`: each client's feature
  switches with `feature`, `enabled` and `effective_from`.

# 4. Change: new fields

Two new optional fields are added to the job record:

| Field | Description | Example |
|---|---|---|
| soc_code | SOC code of the employee's occupation | 35-3031 |
| ttoc_code | Treasury Tipped Occupation Code | 102 |

# 5. Validation

The platform must protect W-2 reporting from bad codes, while letting clients that have not gone live keep
sending their current files.

Checks on the values themselves apply to every client, whether the switch is on or not. If a SOC code is sent
it must have the right shape, two digits, a hyphen and four digits; otherwise reject the job with HTTP 422 and
error `invalid_soc_format`. A correctly shaped SOC code that is not in the SOC reference list is rejected with
422 `unknown_soc`. A TTOC that is not in the TTOC reference list is rejected with 422 `invalid_ttoc`.

A TTOC on its own means nothing: if `ttoc_code` is sent without `soc_code`, reject with 422
`soc_required_for_ttoc`. When both are sent, the TTOC must be the one the SOC reference data gives for that
SOC. Anything else, including any TTOC on a non-tipped SOC, is rejected with 422 `soc_ttoc_mismatch`.

Completeness depends on the client's go-live. The feature counts as active for a job when the client's
TIPS_REPORTING switch is enabled and the job's effective date is on or after the switch's `effective_from`
date. For an active job:

- a missing SOC code is rejected with 422 `soc_required`;
- a tipped SOC without a TTOC is rejected with 422 `ttoc_required`.

Where the switch is enabled but the job is dated before the go-live date, the same gaps must not block the
client. The job is accepted (201) and the response carries a warning: `soc_missing_before_effective_date` or
`ttoc_missing_before_effective_date`, so the client can clean up before go-live.

Clients with the switch disabled may leave out both new fields; only the value checks above apply to them.

When a job breaks more than one rule, report the first one in this order: SOC format, unknown SOC, invalid
TTOC, TTOC without SOC, SOC-TTOC mismatch, missing SOC, missing TTOC.

# 6. Bulk load

Clients will backfill occupation codes for all existing employees close to the payroll cut-off, so the bulk
endpoint carries most of the volume.

- A batch holds at most 500 jobs. A larger batch is refused with HTTP 413 `batch_too_large`; an empty batch
  with HTTP 422 `empty_batch`.
- Each job in a batch is checked on its own with the rules above. Valid jobs are saved even if others in the
  batch fail. The response gives a summary (received, created, skipped, rejected) and one result per job in
  the order sent.
- With the query parameter `skip_existing=true`, jobs that already exist are reported as skipped rather than
  rejected.
- The HTTP status of the whole batch: 201 if nothing was rejected; 207 if some jobs were rejected and others
  saved or skipped; 409 if everything was rejected and all rejections were duplicates; otherwise 422.

# 7. Non-functional requirements

- A batch of 50 jobs must be answered within 2 seconds while 10 client systems load at the same time.
- Fewer than 1% of requests may give an unexpected result during the load.

# 8. Out of scope

Tip amounts, the deduction calculation, and the W-2 layout are covered by FDD-PAY-2026-015 and -016.
