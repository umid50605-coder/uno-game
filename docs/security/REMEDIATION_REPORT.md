# UNO Game Bot - SEC-010 and SEC-003 Remediation Report

Date: 2026-11-26
Scope: Private-room join-code validation and private-room join-code storage only

## SEC-010 — Private Room Join Code Validation

**Status:** FIXED

### Changed files

- `backend/models/schemas.py`
- `backend/services/room_service.py`
- `frontend/index.html`
- `frontend/js/screens/createCode.js`

### Implementation

- Added Pydantic validation for private-room creation.
- New private-room codes must contain 6–16 characters.
- New private-room codes accept only ASCII letters, digits, `_`, and `-`.
- Whitespace-only, empty, overlong, and malformed codes are rejected.
- Added defensive service-level validation because direct service calls must not rely only on Pydantic.
- Join values are normalized and limited to 16 characters.
- Legacy join values remain accepted because join validation does not impose the newer creation character policy.
- Frontend validation mirrors creation policy.

### Database migration

No data migration is required for SEC-010.

### Frontend changes

- Added `minlength`, `maxlength`, and `pattern` to the private-room code input.
- Added JavaScript checks for length and characters.

### Tests

Added `backend/tests/test_private_room_security.py` with creation, join, legacy, search, and exposure tests.

Focused result: **12 passed**.

### Remaining risks

- The process-local private-room join limiter remains outside this remediation scope.
- SEC-004 remains unimplemented.

---

## SEC-003 — Private Room Join Code Storage

**Status:** FIXED for new rooms; legacy compatibility preserved

### Changed files

- `backend/models/room.py`
- `backend/services/room_service.py`
- `backend/main.py`
- `backend/migrations/20261126_add_room_join_code_hash.sql`
- `admin_panel/routers/rooms.py`

### Implementation

- Added nullable `rooms.join_code_hash VARCHAR(64)`.
- New private rooms store an HMAC-SHA256 hash and do not write plaintext into `join_code`.
- HMAC verification uses `JOIN_CODE_SECRET` when configured, with `JWT_SECRET` as a backward-compatible fallback.
- `hmac.compare_digest` is used for hash and legacy plaintext comparisons.
- New private-room creation returns the plaintext code once to the creator response.
- Search, public listing, and subsequent room responses do not return the hash.
- Existing plaintext `join_code` values are not deleted or overwritten.
- A successful legacy join sets `join_code_hash` lazily while retaining `join_code` for backward compatibility.
- The admin-panel comment no longer claims plaintext hashing incorrectly.

### Database migration

Migration:

- `backend/migrations/20261126_add_room_join_code_hash.sql`

The migration only adds `join_code_hash VARCHAR(64)`. It is additive and idempotent.

An existing legacy plaintext column is intentionally retained. This avoids destructive migration and prevents existing private-room codes from being lost before a verified full rollout.

Migration smoke test against isolated PostgreSQL 16:

- Ran the migration twice.
- Verified `join_code` remained `VARCHAR(16)`.
- Verified `join_code_hash` was created as `VARCHAR(64)`.
- Verified an existing plaintext value remained unchanged after migration.

The migration test used a local Docker PostgreSQL database only.

### Frontend changes

No token-storage change was required. The plaintext code remains available in the room creation response.

### Tests

Focused result: **12 passed**.

The focused suite verified:

- Empty/short/long/malformed code rejection
- Valid private-room creation
- No plaintext `join_code` for new rooms
- 64-character HMAC hash storage
- Correct join accepted
- Wrong join rejected
- Legacy join compatibility
- Lazy HMAC upgrade after a successful legacy join
- Private-room search/list responses do not expose join codes

### Remaining risks

- Existing plaintext legacy values remain in the database until a full migration policy is applied.
- `JOIN_CODE_SECRET` is currently optional and falls back to `JWT_SECRET`. A dedicated secret should be deployed before rotating or replacing the JWT secret.
- The lazy upgrade happens after successful verification and is the only compatibility migration.

---

## Test Results

### Focused SEC-010/SEC-003

Command:

`pytest -q tests/test_private_room_security.py`

Result: **12 passed**

### Migration

Isolated PostgreSQL 16 container:

- Migration applied twice successfully.
- Existing plaintext row remained unchanged.
- New hash column and existing join-code column were both present.

### Full Backend Regression

Command:

`pytest -q`

Result: **45 passed, 12 failed**

The 12 failures are concentrated in existing tournament-start tests: tournament 2-player starts returned `CANCELLED` and no open tournament matches were created. A direct isolated diagnosis reproduced the same tournament cancellation. These failures were not changed in SEC-010/SEC-003 implementation and are left for separate investigation; they are not claimed FIXED.

## Git Diff Review

The implementation diff was reviewed for:

- Additive room model change
- Pydantic and service validation
- HMAC storage and legacy compatibility
- Migration SQL and startup migration hook
- Frontend validation
- Admin-panel comment correction
- Focused tests

No production database or external Telegram/Render/Supabase configuration was modified.

## Manual Verification Still Required

- Set and rotate a dedicated `JOIN_CODE_SECRET` in deployment.
- Verify the migration against a copy or maintenance window in the real database platform.
- Confirm database backups/snapshots do not expose legacy plaintext values.
- Confirm admin panel never displays or exports join codes.
- Confirm private-room legacy codes remain functional after deployment.
- Investigate the 12 tournament-start failures before release.
