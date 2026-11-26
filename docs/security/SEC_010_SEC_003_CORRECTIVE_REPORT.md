# SEC-010 / SEC-003 Corrective Implementation Report

Date: 2026-11-26
Scope: Corrective implementation only for private-room join-code validation and storage

## Final Status

| Finding | Status |
|---|---|
| SEC-010 | FIXED |
| SEC-003 | PARTIALLY FIXED |

SEC-010 is fully addressed in code and tests for the private-room/public-room validation split and exact legacy join semantics.

SEC-003 is fixed for new private-room storage and secret handling, but legacy plaintext rows remain retained deliberately. Complete plaintext elimination requires a separately planned, deployed migration and therefore is not claimed FIXED.

---

## SEC-003 — Join-Code Storage

### Root cause

The initial implementation used `JWT_SECRET` as a fallback for `JOIN_CODE_SECRET`. This coupled room-code verification to JWT secret rotation and could silently create hashes under an unintended secret.

It also ran a fail-open startup migration for `join_code_hash`, so application startup could continue after the required schema change failed.

### Files changed

- `backend/core/config.py`
- `backend/services/room_service.py`
- `backend/main.py`
- `backend/tests/conftest.py`
- `backend/tests/test_private_room_security.py`

### Implementation details

`JOIN_CODE_SECRET` is now optional in configuration but is never replaced by `JWT_SECRET`.

- Missing secret: `JOIN_CODE_SECRET is None`.
- Invalid secret length: application configuration raises a clear configuration error.
- Private-room HMAC operations call `_join_code_hash()`.
- `_join_code_hash()` fails private-room operations with HTTP 503 if no dedicated secret exists or is shorter than 32 characters.
- Public-room creation and listing do not require or invoke private join-code HMAC operations.
- HMAC generation uses HMAC-SHA256 with the dedicated secret.
- Hash verification uses `hmac.compare_digest`.
- JWT secret rotation does not alter private-room HMAC verification.

Legacy plaintext behavior is preserved:

- Legacy rooms remain readable.
- Correct legacy plaintext joins remain accepted.
- A successful legacy join adds `join_code_hash`.
- The plaintext `join_code` value is not cleared or deleted.

### Secret consistency

All application instances must receive the same `JOIN_CODE_SECRET`. Test coverage confirms that:

- A missing secret does not produce hashes.
- An incorrect/changed secret prevents verification of an existing hash.
- Two instance configurations with different secrets create different hashes.

### Migration failure behavior

`_ensure_room_join_code_hash_column()` now raises `RuntimeError` and stops startup if the required additive migration cannot be applied.

No destructive operation is added.

### Deployment requirements

- Set `JOIN_CODE_SECRET` in every backend instance.
- Use at least 32 characters from secure environment/secret management.
- Use a secret unrelated to `JWT_SECRET`.
- Deploy the secret before private-room creation or hash-verification traffic.
- Apply the additive migration before or with the application deployment.
- Use the same secret across horizontally scaled instances.
- Monitor startup failure if `join_code_hash` cannot be added.

### Legacy plaintext migration plan

No destructive migration was executed.

Future migration should be separate and staged:

1. Require and verify the dedicated secret.
2. Add `join_code_hash`.
3. In bounded batches, hash existing plaintext values using exact stored strings.
4. Verify hash-based joins in a copy/test environment.
5. Maintain dual verification for legacy/hash rows during rollout.
6. Only after verification, set legacy `join_code=None` in bounded batches.
7. Remove `join_code` in a later migration only after compatibility is confirmed.

Existing plaintext remains until that future migration is deployed.

---

## SEC-010 — Validation and Legacy Compatibility

### Root cause

The original Pydantic validator always validated `join_code`, including for public rooms where the field is unused.

The join path used `.strip()`, which could change exact legacy code semantics and reject or alter leading/trailing whitespace codes.

### Files changed

- `backend/models/schemas.py`
- `backend/services/room_service.py`
- `frontend/index.html`
- `frontend/js/screens/createCode.js`
- `backend/tests/test_private_room_security.py`

### Implementation details

`CreateRoomRequest` now uses a model-level privacy check:

- Public room: any unused `join_code` is ignored and not rejected.
- Private room: code must be 6–16 characters.
- Private room: code uses `[A-Za-z0-9_-]+`.

The service repeats private-room creation validation defensively.

The join path no longer calls `.strip()`:

- Submitted join codes remain exact.
- Leading whitespace remains significant.
- Trailing whitespace remains significant.
- Unusual database-compatible characters remain accepted for legacy join values.
- Join values over 16 characters are rejected.
- `String(16)` remains the database constraint.
- Comparison remains exact and case-sensitive.

The public-room service path does not use or validate join code.

### Frontend

The private-room UI retains 6–16 character and character-pattern hints.

Public-room UI behavior remains unchanged because public creation sends no private code through its normal flow.

No frontend build tool was available locally, so Node syntax/build checks could not be completed.

---

## Tests Added and Results

### Focused SEC-010/SEC-003 suite

File: `backend/tests/test_private_room_security.py`

Command:

`pytest -q tests/test_private_room_security.py`

Result: **23 passed**

Coverage includes:

- Missing join-code secret
- Settings operating without join-code secret while not creating hashes
- Private-room missing/short/long/malformed code rejection
- Public room with invalid unused join code
- Public room creation ignoring join code
- Valid private-room HMAC storage
- Correct join
- Incorrect join
- Legacy plaintext compatibility
- Leading-whitespace legacy code
- Trailing-whitespace legacy code
- Legacy code unusual characters
- Case sensitivity
- Secret changed after hash creation
- Different-instance secret hashes
- Concurrent legacy hash upgrades

### Full backend suite

Command:

`pytest -q`

Final result: **56 passed, 12 failed**

The 12 failing tests are the same names and failure shapes previously verified in the pristine baseline.

Pristine baseline result: **32 passed, 12 failed**

Current result: **56 passed, 12 failed**

The 24 additional passing tests include existing suite variation plus 23 focused private-room tests. The 12 tournament failures were not modified and remain separate.

### Migration test

Isolated PostgreSQL 16:

- Migration applied twice successfully.
- Existing legacy value `' legacy! '` remained unchanged.
- `join_code_hash` remained `NULL` until hash upgrade.
- Migration smoke test passed without plaintext deletion or rewriting.

### Syntax and diff checks

- Python compile check passed.
- `git diff --check` passed.
- Node was unavailable; relevant frontend build/syntax checks could not run.

---

## Existing 12 Tournament Failures

The exact 12 failures are in `backend/tests/test_tournament.py`.

Representative final failure:

- `start_tournament()` produces `CANCELLED`.
- No tournament match room or round is created.
- Tests fail when `open_matches()` returns an empty list.

An isolated pristine HEAD worktree reproduced the same 12 failures: baseline 32 passed / 12 failed.

Therefore these failures are not claimed fixed or introduced by SEC-010/SEC-003.

Tournament implementation and tournament tests were not modified.

---

## Remaining Limitations

- Legacy plaintext values remain stored and are not automatically cleared.
- A complete backfill and plaintext-clearing migration is not executed.
- Dedicated secret rotation strategy requires dual-secret/versioning for zero-database downtime.
- Concurrent hash upgrades need real deployment observation beyond the focused PostgreSQL test.
- The startup migration is explicit for the join-code hash column, but database permissions and production rollout remain manual.
- Production deployment behavior and actual environment secret consistency could not be verified locally.
- Frontend build tooling was unavailable.

## Database and Rollback

The migration remains additive:

- Adds `join_code_hash VARCHAR(64)`.
- Does not delete or rewrite existing `join_code`.
- Can be applied repeatedly with `IF NOT EXISTS`.

Safe rollback for this task:

- Leave the new column unused and continue legacy plaintext compatibility.
- Remove the column only in a later reviewed migration after confirming no new hash verification depends on it.

The migration does not need to clear plaintext to be reversible.
