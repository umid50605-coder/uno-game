# UNO Game Bot — Security Remediation Plan

Date: 2026-11-26
Status: Planning only; no implementation changes made in this step

## Scope and Constraints

This plan covers SEC-001 through SEC-010 while preserving the existing FastAPI, aiogram, SQLAlchemy, PostgreSQL/Supabase, Telegram Mini App, WebSocket, tournament, and admin-panel architecture.

Production database, Render, Supabase, Telegram bot, secrets, and environment variables will not be contacted or modified. Destructive migrations are not allowed. Where migration recovery is uncertain, implementation stops and the migration remains BLOCKED in the remediation report.

## Phase Order

1. SEC-010 private-room input validation
2. SEC-003 private-room code storage
3. SEC-002 one-time WebSocket tickets
4. SEC-001 access/refresh session revocation
5. SEC-006 admin session revocation
6. SEC-004 distributed rate limiting
7. SEC-005 process-local game state
8. SEC-007 backend headers and API docs
9. SEC-008 webhook error handling
10. SEC-009 tournament invite exposure

SEC-003 and SEC-010 must be implemented together because validation and storage are coupled. SEC-004 should follow SEC-003 so the private-room brute-force limit is available in the shared limiter design.

---

## SEC-010 — Private Room Join Code Validation

### Real cause

Private-room fields are unconstrained Pydantic strings. The database column is `String(16)`, while creation only checks whether a code is absent and join logic compares the received string directly.

### Affected files

- `backend/models/schemas.py`
- `backend/models/room.py`
- `backend/services/room_service.py`
- `backend/api/routes/rooms.py`
- `frontend/js/screens/createCode.js`
- `frontend/index.html`

### Related functions

- `CreateRoomRequest`
- `JoinRoomRequest`
- `create_room()`
- `join_room()`
- `_enforce_join_attempt_limit()`

### Proposed solution

- Add Pydantic constraints for private-room codes: trimmed non-empty text, 6–16 characters, and an explicit allowed character set.
- Prefer ASCII letters and digits or a securely generated code.
- Add early service validation so database-length errors never reach PostgreSQL.
- Return `400` or `422` consistently and avoid exposing join-code details.
- Keep public-room code values `null`.

### Database migration

Not required if validation is only added. Existing values may need a future data audit if migration to generated/hash storage is implemented.

### Frontend changes

- Reuse the same length/character policy in `frontend/index.html` and `createCode.js`.
- Display a controlled validation message instead of relying on backend-only validation.

### Regression risks

- Existing private rooms created with whitespace or special characters would become incompatible at join time.
- An overly strict character policy could reject existing codes.
- Changing code generation or format could affect the room lobby UI.

### Required tests

- Empty code
- Whitespace-only code
- Code over 16 characters
- Invalid characters
- Valid code creates a private room
- Valid code joins a private room
- Public room ignores join code
- Existing legacy code behavior

---

## SEC-003 — Private Room Join Code Storage

### Real cause

`Room.join_code` stores plaintext and join logic uses direct string equality. The admin-panel comment describes hashing, but the model and service do not implement it.

### Affected files

- `backend/models/room.py`
- `backend/services/room_service.py`
- `backend/api/routes/rooms.py`
- `admin_panel/routers/rooms.py`
- `admin_panel/game_db.py`
- `backend/models/schemas.py`

### Related functions

- `create_room()`
- `join_room()`
- `_to_room_out()`
- `search_rooms_by_code()`
- private-room creation and response serialization

### Proposed solution

- Add a keyed HMAC or salted hash for join-code verification.
- Store only the HMAC/hash plus no recoverable plaintext.
- Require a new server secret in environment configuration. Do not log or expose the secret.
- Compare submitted codes using `hmac.compare_digest`.
- Return the plaintext code only to the creator and do not include it in admin responses or general room listings.
- Integrate join attempts with shared SEC-004 limiting.

### Database migration

Required only for new storage columns. A backward-compatible plan is:

1. Add nullable `join_code_hash` and keep `join_code` temporarily.
2. Backfill hashes for existing plaintext codes using the HMAC secret.
3. Verify row counts and join behavior in a test database.
4. Only after verification, stop writing plaintext and then remove `join_code` in a later migration.

If existing plaintext values cannot be read or a replacement secret cannot be established safely, do not run a destructive migration. Keep the existing column and mark SEC-003 PARTIALLY FIXED until a verified plan is available.

### Frontend changes

- Preserve the private-room code response for the creator.
- Ensure future responses never accidentally render `join_code_hash`.

### Regression risks

- Existing private rooms will remain joinable only if migration/backfill succeeds.
- HMAC secret rotation can invalidate existing codes unless dual-secret verification is implemented.
- Shared rate limiting and database migration must not block WebSocket or gameplay flows.

### Required tests

- Database row contains no plaintext code
- Correct code joins
- Incorrect code is rejected
- API responses do not expose hash or plaintext except creator-required response
- Admin rooms output does not expose code
- Legacy-row compatibility
- HMAC-secret mismatch fails safely

---

## SEC-002 — One-Time WebSocket Tickets

### Real cause

Tickets are signed short-lived JWTs but have no `jti`, target room/tournament binding, consume record, or replay protection.

### Affected files

- `backend/core/security.py`
- `backend/api/routes/auth.py`
- `backend/api/routes/websocket/router.py`
- `backend/services/ws_auth.py`
- `backend/api/routes/websocket/tournament_ws.py`
- `frontend/js/ws-client.js`
- `frontend/js/screens/tournament.js`

### Related functions

- `create_ws_ticket()`
- `decode_ws_ticket()`
- `authenticate_websocket()`
- `authenticate_tournament_ws()`
- `_openSocket()`

### Proposed solution

- Add random `jti`, `target_type`, and `target_id` claims.
- Issue separate room tickets or tournament tickets.
- Store consumed `jti` values in shared storage or a database table.
- Atomically consume each ticket immediately before accepted WebSocket registration.
- Verify subject, target ID, ticket type, expiry, issuer, audience, signature, and membership.
- Retain 30-second expiry, with a one-use replay window.
- If shared storage is unavailable, document that one-time tickets remain constrained to the existing single-instance deployment and do not claim multi-instance replay protection.

### Ticket transport

First preserve query-string compatibility for existing clients. Evaluate WebSocket subprotocol or one-time upgrade cookie as a follow-up. Do not break reconnects: each reconnect request must obtain a fresh ticket.

### Database migration

A database consume table may be used if no Redis dependency is approved:

- `jti` primary key
- `telegram_id`
- `target_type`
- `target_id`
- `consumed_at`
- `expires_at`

The table requires a migration. Cleanup should remove expired rows.

### Frontend changes

- Continue calling `/auth/ws-ticket`.
- Request a fresh ticket on every initial/reconnect connection.
- Tournament reconnect should request a tournament-bound ticket.

### Regression risks

- Strict consumption can break reconnect when a second `onopen` or duplicate socket handler tries to consume the same ticket.
- Room/tournament ticket binding must not break the existing stale-connection replacement behavior.
- Database consumption adds latency and a race across concurrent replay requests.

### Required tests

- Ticket succeeds once
- Second use rejected
- Parallel replay only one succeeds
- Wrong room rejected
- Wrong tournament rejected
- Expired ticket rejected
- Ticket subject mismatch rejected
- Reconnect obtains and uses a fresh ticket
- Stale socket does not become usable

---

## SEC-001 — Access JWT Session Revocation

### Real cause

Access JWTs have an expiry but no server-side session registry or refresh family. The prior partial implementation adds `jti` and a revoked-JTI table but does not provide refresh-token rotation or account-wide invalidation.

### Affected files

- `backend/core/security.py`
- `backend/core/config.py`
- `backend/api/deps.py`
- `backend/api/routes/auth.py`
- `backend/services/auth_service.py`
- `backend/models/revoked_session.py`
- `frontend/js/api.js`
- `frontend/js/main.js`
- `frontend/js/state.js`

### Related functions

- `create_session_token()`
- `decode_session_token()`
- `get_current_user_id()`
- `authenticate_with_init_data()`
- `/auth/logout`

### Proposed solution

- Preserve Telegram `initData` authentication.
- Add short-lived access tokens, likely 5–15 minutes.
- Add opaque rotating refresh tokens.
- Store refresh-token hashes, never plaintext.
- Add session ID (`sid`/`jti`), user ID, issued/rotated/expiry timestamps, revoked state, and device metadata free of secrets.
- On refresh, atomically validate and rotate the token.
- On refresh-token reuse, revoke the session family.
- Add `/auth/logout`, `/auth/refresh`, and account compromise invalidation by user/session family.
- Keep the existing access-token contract while adding refresh support to the frontend.
- Do not globally invalidate old users during rollout; issue new tokens normally and revoke only compromised sessions.

### Database migration

Required for:

- refresh/session records
- optional revocation family
- refresh-token hash
- account/session invalidation metadata

The existing `revoked_sessions` table is part of an in-progress partial rollout. It must be reviewed for indexes and cleanup behavior before refresh support is added.

### Frontend changes

- Store access and refresh tokens with appropriate client safeguards.
- Refresh on `401` with a serialized retry queue.
- Serialize concurrent refresh requests.
- Clear session state on logout or reuse detection.
- Preserve Telegram reauthentication behavior.

### Regression risks

- Concurrent refresh requests can rotate one token twice.
- Long-lived access JWTs issued before rollout lack refresh/session identifiers.
- Logout tests must ensure only the current session is revoked.
- Refresh-secret storage or database failure could block login.

### Required tests

- Login and protected endpoint
- Access expiry
- Refresh success
- Refresh rotation
- Reuse of old refresh token rejected
- Concurrent refresh handled once
- Logout revokes current session only
- Other user's session unaffected
- Account compromise invalidates all sessions
- Frontend refresh and logout regression

---

## SEC-006 — Admin Session Revocation

### Real cause

Admin sessions are signed timestamped cookies, and logout deletes only the browser cookie.

### Affected files

- `admin_panel/security.py`
- `admin_panel/routers/auth.py`
- `admin_panel/deps.py`
- `admin_panel/config.py`
- `admin_panel/admin_db.py`

### Proposed solution

- Add an opaque random session ID to the signed cookie.
- Store session records in the admin SQLite/database store with expiry and revoked state.
- Require session ID, username, expiry, and CSRF-token consistency.
- Revoke the record on logout.
- Support forced logout and optional password-change invalidation.
- Rotate session ID after login and privilege-sensitive operations.
- Preserve `HttpOnly`, `Secure`, `SameSite=Strict`, and CSRF validation.

### Database migration

A migration is required for the admin session table. Use an additive table and no change to existing game/user tables.

### Regression risks

- Existing admin cookies must be handled as unauthenticated or transparently migrated only if safe.
- Cookie deletion and server revocation must succeed independently enough to avoid a session remaining valid.
- CSRF dependency behavior must remain unchanged.

### Required tests

- Admin login
- Session auth
- Logout
- Captured cookie rejected after logout
- Forced logout
- Session expiry
- Secure/SameSite/HttpOnly cookie settings
- CSRF mutations remain protected

---

## SEC-004 — Distributed Rate Limiting

### Real cause

Private-room join limiting is a module-level dictionary. Authentication, tickets, room creation, tournament joins, and other mutations lack application-level limits.

### Affected files

- `backend/api/routes/rooms.py`
- `backend/api/routes/auth.py`
- `backend/api/routes/tournament.py`
- `backend/main.py`
- `backend/services/room_service.py`

### Proposed solution

- Define endpoint-specific policies for login/auth, refresh, WS-ticket, private join, public join, room creation, tournament join, and mutation endpoints.
- Use a shared Redis store if already available or approved.
- Apply account and IP dimensions as appropriate.
- For private joins, key room ID + user ID + IP.
- Set `429` and `Retry-After`.
- Resolve client IP only from trusted proxies.
- If Redis is unavailable, retain a fail-safe single-instance limiter and explicit deployment constraint. Do not claim cross-instance protection.

### Database migration

Not required for an external Redis implementation. A database-backed fallback would require migration or audit tables and should be reviewed separately.

### Frontend changes

- Handle `429` and show retry timing.
- Back off reconnect and mutation retries.

### Regression risks

- NAT/shared IP limits can block multiple legitimate users.
- Spoofed `X-Forwarded-For` can bypass or create false blocks.
- Redis outage may accidentally fail open or block all traffic.

### Required tests

- Request within limit succeeds
- Request over limit returns 429
- `Retry-After` is present
- Users do not share account limits
- Private join keys account/IP/room correctly
- Shared Redis behavior across test processes
- Redis unavailable fallback behavior

---

## SEC-005 — Process-Local Game State

### Real cause

GameEngine, connection/broadcast state, tournament socket state, finish locks, and local rate limiting exist only in process memory.

### Affected files

- `backend/api/routes/websocket/state.py`
- `backend/services/connection_manager.py`
- `backend/services/ws_game_manager.py`
- `backend/Dockerfile`
- `backend/main.py`

### Proposed solution

- Preserve the intentional single-worker/single-instance constraint until a fully designed shared-state implementation exists.
- Hard-block unsafe worker or instance scaling via deployment configuration and startup validation.
- Evaluate Redis only as part of a complete design that includes game state, event ordering, reconnect ownership, distributed finish locks, and broadcast fan-out.
- Do not implement Redis as a standalone cache and claim complete fix.

### Database migration

No migration is proposed in the initial remediation. Persisted room and tournament state already exist, but shared process state would require a separate architecture migration.

### Frontend changes

- No immediate change if single-instance behavior is preserved.
- Reconnect behavior remains current and must be regression-tested.

### Regression risks

- Multi-instance rollout would split WebSocket connections and game state.
- Distributed locks could deadlock or reorder finish events.
- External state serialization could expose cards or other private game state.

### Required tests

- Reconnect consistency
- Disconnect/reconnect grace period
- Game finish idempotency
- Parallel finish events
- Multi-worker startup rejection
- Deployment instance-count verification

---

## SEC-007 — Backend Security Headers and API Docs

### Real cause

The backend FastAPI app uses default docs routes and does not register application-level CORS, trusted-host, or security-header middleware.

### Affected files

- `backend/main.py`
- `backend/core/config.py`

### Proposed solution

- Add environment-based development/production behavior.
- Disable `/docs`, `/redoc`, and `/openapi.json` in production or protect them.
- Add explicit CORS allowlist for deployed frontend/admin origins.
- Never use wildcard origins with credentials.
- Add `TrustedHostMiddleware` only with configuration verified against Render proxy hostnames.
- Add standard security headers and production HSTS after TLS verification.
- Coordinate headers with reverse-proxy configuration.

### Database migration

None.

### Regression risks

- Hostname mismatch can return 400 for every request.
- Incorrect CORS origin blocks Telegram Mini App or frontend API calls.
- CSP may break inline styling or external scripts.

### Required tests

- Production docs unavailable
- Development docs available
- Allowed origin succeeds
- Disallowed origin fails
- Security headers present
- Trusted host accepted/rejected behavior
- Telegram Mini App remains usable

---

## SEC-008 — Telegram Webhook Error Handling

### Real cause

The webhook broad-catches processing errors and always returns success. Complete update payloads may be logged at debug level.

### Affected files

- `backend/main.py`
- `backend/core/config.py`
- `backend/bot/handlers/start.py`

### Proposed solution

- Preserve exact Telegram secret-header validation.
- Separate header failure, JSON parsing failure, validation failure, and dispatcher failure.
- Return controlled 400/422/500/503 responses that match Telegram retry behavior.
- Remove full update payload debug logging or redact IDs/secrets.
- Add safe duplicate-update handling after identifying Telegram update ID semantics.

### Database migration

None initially. A persisted update ID table would require migration only if long-term duplicate suppression is implemented.

### Regression risks

- Returning too many 5xx responses can generate Telegram retries but not application duplication.
- Broad payload logging removal can reduce diagnostics.

### Required tests

- Valid webhook
- Invalid secret
- Malformed JSON
- Processing exception
- Duplicate update
- Production log redaction

---

## SEC-009 — Tournament Invite Token Exposure

### Real cause

Tournament invite tokens are bearer-like secrets placed in frontend query parameters and bot-generated WebApp URLs.

### Affected files

- `backend/bot/keyboards.py`
- `frontend/js/screens/tournamentLobby.js`
- `backend/services/tournament/lifecycle.py`
- `backend/services/tournament/utils.py`

### Proposed solution

- First test Telegram start parameters and direct WebApp handoff compatibility.
- Prefer an ephemeral server-issued handoff or short-lived invite token.
- Bind token use to the authenticated Telegram subject where feasible.
- Implement one-time use or replay invalidation for tournament registration.
- Preserve SHA-256 hashed storage.
- Add strict referrer policy and avoid third-party requests on invite pages.

### Database migration

May require invite expiry/used state or an invite-use table. No migration should be performed without a compatibility and rollback plan.

### Regression risks

- Telegram start parameters may differ between attachment-menu and inline-WebApp flows.
- Existing links must remain usable during rollout where possible.
- Binding too tightly to Telegram ID may break legitimate shared devices.

### Required tests

- Valid invite
- Invalid invite
- Expired invite
- Replayed invite
- Wrong Telegram subject
- Existing links compatibility
- URL/proxy/referrer exposure checks

---

## Existing Test Baseline

Pytest is not installed in the current environment. The test suite is configured under `backend/pytest.ini` and requires `TEST_DATABASE_URL` with a database name containing `test`.

Before implementation:

1. Inspect project dependency manifests and environment.
2. Determine whether pytest and pytest-asyncio are already listed.
3. Do not install dependencies until implementation reaches a phase that requires test execution and the project environment is confirmed.
4. Do not use the production database.

## Global Verification Gates

Before each implementation phase:

- Confirm the exact source files and execution path.
- Capture a baseline test result if the test environment is available.
- Add focused tests before or alongside the implementation.
- Run the smallest relevant test set first.
- Run existing WebSocket/game/tournament/admin tests that are affected.
- Inspect the final diff.

Before implementation is considered complete:

- Confirm no secrets or plaintext tokens were logged.
- Confirm no production database was modified.
- Confirm no external deployment was changed.
- Generate remediation report and summary from real test/diff evidence.
