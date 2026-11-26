# SEC-010 / SEC-003 Independent Technical Verification

Date: 2026-11-26
Scope: Independent review of implementation already made for private-room join-code validation and storage

## Executive Verdict

| Finding | Status | Summary |
|---|---|---|
| SEC-010 | PARTIALLY VERIFIED | Creation/join rules are generally enforced, but public-room compatibility and legacy join normalization need correction or a documented compatibility decision. |
| SEC-003 | PARTIALLY VERIFIED | New rooms use HMAC storage and legacy rows remain compatible, but plaintext legacy data is intentionally retained and secret coupling/mandatory-deployment concerns remain unresolved. |

Neither finding is marked fully FIXED as an independent verification conclusion.

---

## 1. Implementation Execution Paths

### Private-room creation

1. Frontend [createCode.js](/home/umid/Projects/uno-game-fixed/uno-game-main/frontend/js/screens/createCode.js) checks empty, 6–16 character length, and `[A-Za-z0-9_-]+`.
2. [schemas.py](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/models/schemas.py) independently validates `CreateRoomRequest.join_code`.
3. [rooms.py](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/api/routes/rooms.py) passes the Pydantic payload to `room_service.create_room()`.
4. [room_service.py](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/services/room_service.py) defensively validates private creation again in `_validate_join_code()`.
5. `_join_code_hash()` computes HMAC-SHA256 using `JOIN_CODE_SECRET`, or the fallback `JWT_SECRET`.
6. [room.py](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/models/room.py) stores `join_code=None` and `join_code_hash=<64 hex chars>` for the new private room.
7. `_to_room_out()` receives the plaintext code only for the initial creator response.

### Private-room join

1. [rooms.py](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/api/routes/rooms.py) accepts `JoinRoomRequest` and applies the existing process-local join attempt limiter when a code is present.
2. [schemas.py](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/models/schemas.py) strips whitespace and rejects values over 16 characters.
3. [room_service.py](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/services/room_service.py) locks the room row with `FOR UPDATE`.
4. It rejects a missing or mismatched code for private rooms.
5. `_join_code_matches()` uses the hash when present or compares plaintext for legacy rows.
6. Legacy plaintext success sets `join_code_hash` in the same database transaction that adds the room player.
7. The plaintext `join_code` column is not cleared.

### Search and listing

- Public listing [room_service.py](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/services/room_service.py) only includes public NORMAL rooms.
- Search matches `Room.code`, status, and NORMAL room type; it does not use `join_code_hash`.
- `_to_room_out()` omits `join_code` unless the caller is the room host or the initial creation plaintext parameter is supplied.
- The admin panel reads ORM Room rows and does not include join-code fields in [rooms_list.html](/home/umid/Projects/uno-game-fixed/uno-game-main/admin_panel/templates/rooms_list.html).

### Legacy compatibility

- Existing plaintext rows remain readable.
- Hash precedence is used for rows with `join_code_hash`.
- If the hash column is absent or unavailable in deployment, startup migration behavior determines whether the ORM insert is usable.
- A successful legacy join writes a hash but deliberately retains plaintext.

---

## 2. SEC-003 Verification

### 1. Is JOIN_CODE_SECRET mandatory in production?

**NEEDS MANUAL VERIFICATION**

`JOIN_CODE_SECRET` is optional in [config.py](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/core/config.py). It falls back to `JWT_SECRET`. Production environment configuration could omit it and the application would still start, but it would not have a dedicated independent secret.

### 2. Does fallback to JWT_SECRET create coupling?

**VERIFIED — risk confirmed**

Rotating `JWT_SECRET` will change every HMAC result for new and existing hash-verification calls. Legacy plaintext rows remain joinable until hash upgrade, but new hash-based rooms would become unverifiable under the old hashes. If both secrets are the same without versioning, JWT rotation can invalidate private-room join codes.

### 3. Can missing or incorrect secret cause unsafe behavior?

**PARTIALLY VERIFIED**

- Missing `JOIN_CODE_SECRET` is not itself unsafe because fallback uses required `JWT_SECRET`.
- An incorrect dedicated secret or an unplanned secret change causes hash mismatches and private-room join denial.
- It does not appear to allow incorrect codes to be accepted.
- Secret rotation is an availability risk and may confuse legacy upgrade behavior.

### 4. Is HMAC generation identical at creation, verification, and upgrade?

**VERIFIED**

All three paths call `_join_code_hash()` in [room_service.py](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/services/room_service.py), so generation is currently identical:

- Creation: `_join_code_hash(join_code)`
- Verification: `_join_code_hash(submitted)`
- Legacy upgrade: `_join_code_hash(join_code)`

### 5. Are comparisons safe?

**VERIFIED**

Hash verification uses `hmac.compare_digest` for both 64-character HMAC strings and legacy plaintext strings.

### 6. Can plaintext leak through API, logs, exceptions, admin endpoints, or serialization?

**PARTIALLY VERIFIED**

- New private-room codes are returned once to the creator in the initial `RoomOut`.
- New private-room database writes set `join_code=None`.
- Legacy plaintext remains available to `RoomOut` for `host_telegram_id == room.host.telegram_id`.
- Joiner responses do not expose a private code unless that joiner is also the host.
- Public listings/search responses do not return private join codes.
- Admin room listing exposes only public room code and does not serialize `join_code` or `join_code_hash`.
- No join-code logging was found.
- Pydantic/FastAPI validation messages do not echo the supplied join-code value.

The remaining plaintext exposure is legacy database storage and legacy host API serialization. The requirement to eliminate legacy plaintext exposure remains unresolved.

### 7. Can concurrent legacy joins create inconsistent states?

**PARTIALLY VERIFIED**

The join path obtains `Room ... with_for_update()` before verification and upgrade, so concurrent PostgreSQL joins are serialized at the room row. The hash/plaintext transition occurs in the same session as room-player creation and commit.

No concurrency test was added or executed for:

- Two simultaneous correct joins
- One correct and one incorrect join
- Hash upgrade across multiple sessions

The locking design indicates consistent commit behavior, but concurrent legacy upgrade needs explicit verification.

### 8. Does successful legacy upgrade eliminate plaintext exposure?

**FAILED**

It sets `join_code_hash` but does not set `join_code=None`. Therefore plaintext remains stored after a successful join. This does not satisfy complete elimination of legacy plaintext.

### 9. Does search work with hash storage?

**VERIFIED**

Search uses the public room code, not the private join code. Hash storage does not affect room-code search. Private-room search responses omit join-code fields unless the caller is the host.

### 10. Does implementation preserve existing room codes?

**VERIFIED for migration; NEEDS MANUAL VERIFICATION for secret rollout**

- Migration is additive and leaves `join_code` unchanged.
- Legacy code values remain in place.
- No migration rewrites or deletes plaintext.
- Secret rollout can change future hash verification; legacy plaintext rows remain usable until converted.

---

## Safe Future Legacy-Migration Strategy

Do not execute this migration during verification.

1. Require and deploy a dedicated `JOIN_CODE_SECRET`.
2. Add a reversible migration that adds `join_code_hash`.
3. Backfill only in a maintenance/test process from existing plaintext values.
4. Before clearing plaintext, run join tests for a copy of all legacy rows.
5. Use dual verification for a rollout window:
   - Prefer `join_code_hash`
   - If no hash exists, verify legacy plaintext
6. After every legacy plaintext row has a verified hash and compatibility window passes:
   - Set `join_code=None`
   - Commit in bounded batches
7. Remove `join_code` in a later migration only after application compatibility is verified.
8. Preserve rollback SQL that only restores the nullable column and does not automatically clear new hashes.

The current implementation does not perform that future backfill or plaintext clearing.

---

## 3. SEC-010 Verification

### Creation consistency

**PARTIALLY VERIFIED**

- Frontend: 6–16 characters, approved ASCII characters.
- Pydantic: 6–16 characters, approved ASCII characters.
- Service: 6–16 characters, approved ASCII characters.

The Pydantic validator does not know whether the room is public. `CreateRoomRequest(join_code="x", is_public=True)` will be rejected even though public-room creation previously ignored `join_code`. This is an unnecessary public-room compatibility change.

### Join validation and legacy compatibility

**NEEDS MANUAL VERIFICATION**

- New join values over 16 characters are rejected in Pydantic and service.
- Legacy join values over 16 characters cannot be supported because of the existing `String(16)` schema and join overlength check.
- Legacy values containing unusual characters are not rejected by the join Pydantic validator or service join check, because join validation only strips/limits length.
- Legacy values with leading or trailing whitespace are potentially altered by `.strip()`.
- The join code meaning is changed when surrounding whitespace existed in a legacy plaintext value.

### Trimming and normalization

**FAILED for exact legacy compatibility**

Both Pydantic and service join paths call `.strip()`. An existing code `" LEGACY "` would previously match only an exact `" LEGACY "` value. It would now normalize submitted `" LEGACY "` and `"LEGACY"` to `"LEGACY"` and compare against:

- legacy plaintext `" LEGACY "` -> mismatch
- a future hash of `"LEGACY"` rather than `" LEGACY "` -> mismatch or changed meaning

Thus normalization does not preserve exact legacy semantics.

### Case sensitivity

**VERIFIED**

HMAC hashes are case-sensitive. Legacy plaintext comparison is exact except for whitespace trimming.

### Invalid input database access

**VERIFIED for private creation**

Private creation validation occurs before room lock and database operations in `_validate_join_code()`. Pydantic also rejects invalid payloads before the route is called.

Join values over 16 characters are rejected before `_join_code_matches()`. Null/whitespace private join values are rejected without hash operations.

### Public-room behavior

**PARTIALLY VERIFIED**

- Public creation ignores join code in the service.
- Public join payload is not used by private-room join logic.
- Public-room Pydantic validation can reject an otherwise ignored join code.
- Public list/search/random/list behavior is unchanged in the focused tests.

The public-room compatibility change needs a targeted fix or explicit breaking-change documentation.

---

## 4. Regression Failures

### Exact failing tests

All 12 failures are in `backend/tests/test_tournament.py`:

1. `test_13_single_match_finishes_tournament_and_pays_reward`
2. `test_14_15_16_17_full_bracket_round_creation_final_and_reward`
3. `test_18_24_duplicate_finish_and_reward_applied_once`
4. `test_24_concurrent_t2_transitions_pay_reward_once`
5. `test_20b_finish_with_reward_failure_rolls_back_whole_transition`
6. `test_t2_runs_in_worker_thread_with_own_session`
7. `test_15b_finish_tournament_rejects_non_participant`
8. `test_game_finishing_after_cancel_does_not_resurrect_tournament`
9. `test_14_room_id_unique_constraint_in_fresh_schema`
10. `test_14c_schema_hardening_does_not_crash_startup_when_duplicates_exist`
11. `test_start_removes_not_ready_players_and_excludes_them_from_matches`
12. `test_24b_db_row_lock_alone_prevents_double_transition`

### Exact outcomes

- Most fail because `start_tournament()` returns `status=CANCELLED` and creates no round/matches.
- `open_matches()` consequently returns no rows.
- Tests expecting a match unpacking one match fail with `not enough values to unpack (expected 1, got 0)`.
- `test_14_15_16_17_full_bracket_round_creation_final_and_reward` reaches its later reward assertion and reports `32` instead of `40`, reflecting a separate tournament state issue.
- The same cancellation/reward behavior reproduces outside pytest.

### Pristine baseline comparison

Tested against an isolated worktree at pristine HEAD `90e511a` with a separate PostgreSQL 16 database:

- Baseline: **32 passed, 12 failed**
- Current implementation: **45 passed, 12 failed**

The additional 13 passing tests are the focused private-room tests and normal suite increase. The exact 12 failing tournament test names and failure shapes are identical in baseline and current worktrees.

**Result: these 12 tournament failures are pre-existing in this Git baseline, not introduced by SEC-010/SEC-003 changes.**

### Startup hook and migration influence

The startup `ALTER TABLE rooms ADD COLUMN IF NOT EXISTS join_code_hash` hook executes only for backend startup/import. It was not exercised in the baseline worktree and is unrelated to tournament room creation. Tournament match rooms explicitly set `join_code=None`; private-room code logic is not invoked in `_create_round_in_tx()`.

The tournament start failures reproduce in direct service diagnosis without the startup hook influencing tournament match creation. They are therefore not attributable to the SEC-010/SEC-003 migration hook.

### Environment and fixture assessment

- Separate isolated PostgreSQL databases were used.
- Baseline and current suites used clean database fixtures.
- The failures reproduce in the pristine worktree.
- They are not caused by shared room test state or the focused private-room tests.
- They indicate existing tournament application/test-environment logic requiring separate investigation.

---

## 5. Test Quality

### Focused tests

File:

- [test_private_room_security.py](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/tests/test_private_room_security.py)

Observed focused result: **12 passed**.

The tests cover:

- Invalid Pydantic creation inputs
- Valid private-room creation
- HMAC column presence
- Plaintext absence for new rooms
- Correct join
- Wrong join
- Legacy join Pydantic behavior
- Legacy room compatibility
- Lazy hash creation
- Search/list exposure

### Missing adversarial tests

The current focused tests do not cover:

- Public room with an ignored join code
- Exact legacy code with leading/trailing whitespace
- Legacy code containing unusual characters
- Concurrent legacy hash upgrades
- Repeated replay join attempts
- Secret missing at startup
- Secret changed after hash creation
- Secret mismatch across two app instances
- HMAC mismatch with a same-format stored hash
- API response leakage for every role and endpoint
- Log/exception leakage
- Legacy plaintext migration/clearing rollout

These are unresolved verification gaps, not passing-test evidence.

---

## 6. Database and Startup Verification

### Migration

Migration file:

- [20261126_add_room_join_code_hash.sql](/home/umid/Projects/uno-game-fixed/uno-game-main/backend/migrations/20261126_add_room_join_code_hash.sql)

Verification:

- Migration SQL is additive.
- `ADD COLUMN IF NOT EXISTS` is idempotent.
- No existing plaintext value is deleted or changed.
- No rollback SQL is currently provided.

Rollback implications:

- Safe rollback can leave `join_code_hash` unused and retain the old `join_code`.
- Removing `join_code_hash` would require a separate reversible migration.
- Existing backfilled hashes would be lost, but legacy plaintext would remain if they were retained.
- The startup hook catches migration failure and does not stop startup, allowing application startup with an inconsistent ORM/database schema.

### Startup behavior

**NEEDS MANUAL VERIFICATION**

The startup hook is fail-open for migration errors: it logs an exception but continues. If the database column cannot be added and the application later inserts `join_code_hash`, private-room creation can fail with database errors instead of controlled security configuration failures.

---

## 7. Final Statuses

### SEC-010

**PARTIALLY VERIFIED**

Root validation and private-room join behavior are implemented at frontend, Pydantic, and service layers. Exact legacy normalization and public-room-with-ignored-code compatibility require correction or explicit compatibility handling.

### SEC-003

**PARTIALLY VERIFIED**

New private rooms use HMAC-SHA256, and legacy rows remain backward compatible. However:

- Existing plaintext remains stored after lazy upgrade.
- A dedicated mandatory secret is not implemented.
- JWT-secret fallback couples two security domains.
- Secret change behavior and concurrent legacy upgrades need explicit tests.
- Complete plaintext elimination requires a future audited migration.

### No finding is marked FIXED in this independent verification report.
