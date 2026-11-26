# UNO Game Bot - Comprehensive Security Audit Report

**Audit date:** 2026-11-26
**Repository:** `umid50605-coder/uno-game`
**Scope:** Backend REST/WebSocket/Telegram integration, admin panel, frontend integrations, database access, deployment configuration, and game/tournament business logic
**Change policy:** Read-only. No source files, database data, environment variables, migrations, deployment settings, or Git history were modified.

## Executive Summary

The application has several well-implemented security controls: Telegram `initData` HMAC verification, issuer/audience/expiry/type validation for JWTs, short-lived WebSocket tickets, WebSocket room and tournament membership checks, stale-connection protection, SQLAlchemy ORM usage, tournament invite hashing, atomic finish handling, CSRF checks for administrative mutations, and secure admin session/CSRF behavior.

No confirmed CRITICAL finding was identified in the inspected execution paths. The most important confirmed risks are the lack of session/JWT revocation for a default 24-hour access token, reusable short-lived WebSocket tickets, plaintext private-room join codes at rest, and horizontally unsafe process-local runtime state.

## Audit Methodology and Limitations

- Inspected the repository structure and source execution paths rather than relying on the supplied architecture summary.
- Reviewed authentication, REST routing, WebSocket handling, Telegram webhook handling, ORM/database access, admin authentication, tournament logic, frontend token handling, Docker configuration, and dependency manifests.
- Did not connect to Supabase or Render.
- Did not modify or query production data.
- Did not install or upgrade dependencies.
- Could not run the existing pytest suite because `pytest` is not installed in the current environment. Therefore test findings are source/test-coverage observations, not runtime test failures.
- Deployment environment variables and Render/Supabase runtime settings were not available for inspection.

## Confirmed and Potential Findings

### SEC-001 - High - Long-Lived Access JWT Has No Logout or Revocation Mechanism

**Remediation status (2026-11-26):** Partially remediated. Access JWTs now contain a unique `jti`; logout records that `jti` in `revoked_sessions`, and protected REST dependencies reject recorded JTIs. Selective refresh/session revocation and mass-account logout are still separate improvements.

**Affected files and exact locations**
- `backend/core/security.py:121-149` - access token creation
- `backend/core/config.py:48-58` - default expiry of 1440 minutes
- `backend/api/deps.py:52-75` - access token validation
- `backend/api/routes/auth.py:37-71` - authentication and ticket endpoint
- `backend/services/auth_service.py:110-114` - token issuance

**Description**

The application issues an access JWT with a default lifetime of 24 hours (`1440` minutes). It validates signature, issuer, audience, expiry, subject, and token type, but there is no refresh-token family, server-side session registry, token version, revocation list, or logout endpoint for backend bearer sessions.

**Attack scenario**

If a valid access JWT is stolen through browser storage, an XSS log, a malicious extension, a compromised client, or an exposed device, the attacker can reuse it for REST actions until the token expires or the JWT secret is rotated. Rotating the global secret revokes all users, not only the affected session. Blacklisting or account lock state does not appear to invalidate an existing REST JWT.

**Preconditions**

- An attacker obtains a valid access token.
- The configured JWT lifetime is not shorter in deployment.

**Impact**

Extended unauthorized account access, room/tournament actions, and resource access as the victim. No selective session invalidation or logout/rotation behavior is available.

**Evidence**

- `create_session_token()` sets `exp` from `JWT_EXPIRE_MINUTES`, defaulting to `1440` in `backend/core/config.py:48-50`.
- `decode_session_token()` only cryptographically validates and decodes the token; it does not check a server-side session or revocation state.
- No refresh-token or session-revocation implementation was found.

**Recommended remediation**

Use short-lived access tokens plus rotating, server-recorded refresh tokens, or signed opaque sessions. Add logout, refresh-token revocation, password/account compromise invalidation, and a token/session identifier that can be revoked selectively.

**Suggested verification test**

Authenticate, copy the access token, call a protected endpoint successfully, log out or revoke the session, and verify that the copied token is rejected. Also verify refresh-token replay and reuse are rejected.

---

### SEC-002 - Medium - Reusable WebSocket Tickets Are Not Replay-Bound

**Affected files and exact locations**
- `backend/core/security.py:229-265` - 30-second ticket creation
- `backend/core/security.py:268-332` - ticket validation
- `backend/api/routes/websocket/router.py:13-40` - query-string ticket endpoints
- `backend/services/ws_auth.py:85-147` - room membership validation
- `backend/api/routes/websocket/tournament_ws.py:47-119` - tournament membership validation

**Description**

WebSocket tickets expire after 30 seconds and are separated from access JWTs, but each ticket has no `jti`, room/tournament binding, or one-time-use record. Any holder of a valid ticket can use it to open multiple room or tournament WebSocket connections for the subject while the ticket remains valid.

**Attack scenario**

An attacker who obtains a ticket from browser history, screenshots, network tooling, reverse-proxy logs, or a compromised browser can open an additional WebSocket as the victim. The ticket is accepted for any room/tournament in which the victim is already a member. Duplicate socket handling protects against stale actions, but it does not revoke the stolen ticket or prevent a replacement connection.

**Preconditions**

- Ticket theft or disclosure.
- Ticket is used within 30 seconds.
- Victim is a member of the targeted room/tournament.

**Impact**

Temporary identity impersonation or duplicate connection replacement. This can affect game actions or socket lifecycle but is limited by the 30-second ticket lifetime and room membership checks.

**Evidence**

- Ticket payload contains `sub`, `iat`, `nbf`, `exp`, `iss`, `aud`, and `type`, but no `jti` or target room ID.
- Validation only decodes the ticket and verifies type and subject.
- Connection replacement logic only controls stale socket state; it does not revoke a valid ticket.

**Recommended remediation**

Prefer one-time WS tickets containing a random `jti`, room/tournament ID, and subject. Store/consume the `jti` atomically and reject reuse. Keep tickets out of query strings if a secure upgrade or cookie/header mechanism is feasible.

**Suggested verification test**

Obtain one ticket and attempt to use it twice concurrently and after disconnect; only the first authorized use should succeed. Attempt it against a room/tournament the subject does not belong to and verify rejection.

---

### SEC-003 - Medium - Private-Room Join Codes Are Stored and Compared as Plaintext

**Affected files and exact locations**
- `backend/models/room.py:52-54` - join code database column
- `backend/services/room_service.py:120-148` - private-room creation
- `backend/services/room_service.py:223-248` - join-code validation
- `backend/api/routes/rooms.py:128-136` - join attempt limiter
- `admin_panel/routers/rooms.py:4-6` - inaccurate plaintext-hashing comment

**Description**

Private-room join codes are persisted directly in `Room.join_code` and compared using direct string equality. The admin panel source comment claims the code is hashed, but the actual room model and service perform no hashing.

**Attack scenario**

If database rows, snapshots, backups, logs, or an excessively privileged database connection are exposed, private room codes are immediately reusable. An authenticated attacker can brute-force codes only if they know a private room ID, but join attempts are limited to five per user per 60 seconds in process memory.

**Preconditions**

- Database or snapshot access, or visibility of a room host's response containing `join_code`.
- For brute force, knowledge of a private room ID and bypass of the process-local attempt counter by another process/IP reuse.

**Impact**

Unauthorized joining of private rooms and disclosure of room access secrets after a database or host-account compromise.

**Evidence**

- Creation assigns `join_code=join_code` without hashing at `backend/services/room_service.py:147`.
- Join validation uses `join_code != room.join_code` at `backend/services/room_service.py:248`.
- The model stores `join_code` as `String(16)` with no computed hash field at `backend/models/room.py:54`.

**Recommended remediation**

Store a salted high-work-factor hash or a keyed HMAC, maintain the plaintext only during request handling, and return it only to the private-room creator. Enforce a distributed join-attempt limit with room/user-level lockouts and validate code length at the API boundary.

**Suggested verification test**

Create a private room and inspect the database row: it must contain only a hash, not the submitted code. Verify wrong codes remain rate-limited across multiple application instances.

---

### SEC-004 - Medium - Public REST Endpoints Lack General Application Rate Limiting

**Affected files and exact locations**
- `backend/api/routes/rooms.py:13-45` - process-local private-room join limiter
- `backend/api/routes/auth.py:24-71` - authentication and token endpoints
- `backend/api/routes/tournament.py:27-119` - tournament endpoints
- `backend/main.py:104-143` - application router setup

**Description**

Only private-room join attempts have explicit rate limiting, and that limiter is stored in process memory. Authentication, WebSocket ticket creation, tournament joins, room creation, ready actions, and general REST endpoints do not have an application-level distributed rate limit.

**Attack scenario**

An attacker can automate authentication, room/tournament mutations, or `/auth/ws-ticket` requests within platform capacity. A distributed deployment or multiple processes bypasses the private-room join counter because it is not shared. This increases brute-force, resource exhaustion, and duplicate-request risk.

**Preconditions**

- Valid or invalid account access to call authenticated endpoints.
- Network access to the deployed service.
- Sufficient request volume or number of workers/instances.

**Impact**

Abuse of authentication/ticket issuance, private-room brute forcing across instances, database/pool pressure, and operational denial of service.

**Evidence**

- `_join_attempts` is a module-level `dict[int, deque]` in `backend/api/routes/rooms.py:20-45`.
- No FastAPI/Starlette general rate-limit middleware or distributed limiter was found.

**Recommended remediation**

Add distributed rate limiting at the reverse proxy or a shared store such as Redis, with limits for authentication, ticket issuance, mutations, and join endpoints. Retain per-user and per-IP limits and fail safely.

**Suggested verification test**

Run only against a dedicated test deployment and verify limits remain effective across instances and for repeated bearer authentication/ticket/join requests.

---

### SEC-005 - Medium - Process-Local Game and WebSocket State Limits Horizontal Deployment and Consistency

**Affected files and exact locations**
- `backend/api/routes/websocket/state.py:16-45` - process-local manager/game/lock state
- `backend/services/connection_manager.py:12-27` - in-memory room/tournament sockets
- `backend/services/ws_game_manager.py:11-37` - in-memory game engines
- `backend/Dockerfile:5-12` - forced single Uvicorn worker
- `backend/main.py:97-102` - warns about `WEB_CONCURRENCY > 1`

**Description**

Room connections, GameEngine instances, WebSocket replacement state, and finish locks are process-local. The Docker configuration intentionally forces one worker, but a platform may create multiple containers or the setting may be changed; that would split room state across processes.

**Attack scenario**

With multiple instances, a player may receive a WebSocket routed to instance A while REST or game cleanup is handled by instance B. Instance B cannot see A's GameEngine or connection, and broadcasts/finish locks can diverge. Attack traffic can amplify inconsistent state or stale-room behavior. It can also make process-local rate limits ineffective.

**Preconditions**

- Horizontal scaling or multiple workers/instances.
- Requests or WebSockets distributed across instances.

**Impact**

Lost state, inconsistent gameplay, missed broadcasts, duplicate or missed finish handling, operational availability risk, and bypass of process-local abuse controls.

**Evidence**

- `ConnectionManager` and `GameManager` are plain process dictionaries.
- `_game_finish_locks` is module-local.
- Docker explicitly runs `--workers 1`, documenting the single-worker constraint.

**Recommended remediation**

Preserve the single-instance constraint until externalizing state to Redis or a shared game/session store and distributed locks. Document Render instance counts and prevent accidental scale-out.

**Suggested verification test**

Deploy a two-instance test environment and verify that WebSocket, REST mutations, and finish handling stay consistent. Verify a player cannot lose state or receive mismatched room state.

---

### SEC-006 - Medium - Admin Sessions Have No Server-Side Revocation

**Affected files and exact locations**
- `admin_panel/security.py:67-112` - signed session and cookie validation
- `admin_panel/routers/auth.py:66-88` - cookie issuance
- `admin_panel/deps.py:35-48` - session dependency
- `admin_panel/config.py:64-68` - default 12-hour session lifetime
- `admin_panel/routers/auth.py:91-98` - logout

**Description**

Admin sessions are signed and expire after 12 hours by default, but logout only deletes the browser cookie. The server does not maintain a session registry or revocation marker, so a copied cookie remains valid until expiry.

**Attack scenario**

If an admin cookie is stolen through device compromise or browser-extension compromise, logout on the original browser does not invalidate the copied cookie. The attacker retains administrative access for the remaining configured session lifetime.

**Preconditions**

- Theft of the valid `admin_session` cookie.
- Cookie theft while not mitigated by HTTPS or device controls.

**Impact**

Prolonged unauthorized access to user/game administration, data modification, room deletion, lock changes, rating edits, and audit operations.

**Evidence**

- `read_session_token()` verifies only signature and `max_age`.
- Logout calls `delete_cookie()` but creates no revocation record.
- `SESSION_MAX_AGE_SECONDS` defaults to 12 hours.

**Recommended remediation**

Add server-side session IDs or revocation records with one-time logout invalidation. Support forced logout, credential compromise reset, and session rotation after login.

**Suggested verification test**

Capture a valid admin cookie in an isolated test, log out in the original browser, and verify the captured cookie is rejected. Repeat after forced password/session reset.

---

### SEC-007 - Low - Backend Missing Shared Security Headers and Exposes API Documentation

**Affected files and exact locations**
- `backend/main.py:104` - FastAPI app created with default docs routes
- `backend/main.py:106-143` - no CORS, trusted-host, or security-header middleware
- `admin_panel/main.py:31` - admin docs explicitly disabled
- `admin_panel/main.py:61-82` - admin security headers

**Description**

The main backend app uses FastAPI defaults, leaving `/docs`, `/redoc`, and `/openapi.json` available and no application-level security headers such as HSTS, CSP, frame protection, MIME-sniffing protection, or a trusted-host/CORS policy. This is separate from the admin panel, which has explicit CSP and frame/mime/cache headers.

**Attack scenario**

Public API documentation reveals endpoints and schema details. Missing backend headers can increase browser-based attack surface if the backend is embedded or proxied under a permissive origin. Runtime proxy configuration is required to assess CORS and HTTPS behavior.

**Preconditions**

- Backend exposed to untrusted origins or end users.
- Deployment lacks equivalent headers at the reverse proxy.

**Impact**

Reduced defense-in-depth and additional API reconnaissance; not independently sufficient for account takeover.

**Evidence**

- No `CORSMiddleware`, `TrustedHostMiddleware`, or security-header middleware is registered.
- FastAPI app is instantiated without `docs_url=None`, `redoc_url=None`, or `openapi_url=None`.

**Recommended remediation**

Disable Swagger/ReDoc/OpenAPI in production or restrict access. Add explicit CORS allowlists, trusted hosts, CSP/frame protection/MIME-sniffing headers, HSTS, and ensure proxy/TLS configuration. Confirm headers are added at the application or proxy level.

**Suggested verification test**

Check `/docs`, `/openapi.json`, `/redoc`, response headers, and cross-origin requests against a deployed test instance. Verify only approved origins and hosts are accepted.

---

### SEC-008 - Low - Webhook Processing Exceptions Are Returned as HTTP 200

**Affected files and exact locations**
- `backend/main.py:254-270` - webhook secret verification and update handling
- `backend/main.py:266` - webhook payload debug logging
- `backend/core/config.py:80-82` - webhook secret minimum length

**Description**

The webhook validates Telegram's secret header and minimum secret length, but a broad `except Exception` around JSON parsing and `dp.feed_update()` logs and then always returns `{"ok": True}`. Telegram therefore sees no processing failure and may not retry a failed update.

**Attack scenario**

An attacker cannot pass the secret check, but a malformed or authorized update can trigger an internal exception; the response masks it and can cause a Telegram update to be lost. Broad payload logging at debug level may also enlarge sensitive log content if debug is enabled in deployment.

**Preconditions**

- Processing exception after secret verification.
- Telegram update delivery retry semantics or debug logging are enabled at runtime.

**Impact**

Lost updates and unreliable bot behavior, plus possible excessive logging of user/update data.

**Evidence**

- `/webhook` catches all processing exceptions and still returns success.
- `logger.debug("Webhook update: %s", data)` can log complete Telegram update payloads.

**Recommended remediation**

On processing errors return an appropriate 500/503 only after preserving/retrying the update safely. Avoid broad success-shaped responses and remove or redact payload debug logging in production. Preserve webhook secret constant-time validation as defense in depth.

**Suggested verification test**

Send a valid secret and malformed payload to a test deployment and verify the response and retry/recovery behavior. Verify production logs do not contain full init/update payload secrets.

---

### SEC-009 - Low - Tournament Invite Tokens Are Included in Frontend URLs

**Affected files and exact locations**
- `backend/bot/keyboards.py:42-68` - tournament WebApp URL construction
- `frontend/js/screens/tournamentLobby.js:99-106,278` - invite parsing and URL sharing
- `backend/services/tournament/lifecycle.py:88-111` - invite validation
- `backend/services/tournament/utils.py:6-12` - token generation and SHA-256 storage

**Description**

Tournament invite tokens are generated as high-entropy URL-safe secrets and stored only as SHA-256 hashes, but they are transmitted in the browser WebApp query string. This increases exposure to browser history, referrer leakage, screenshots, and analytics if reverse proxies or third-party resources mishandle URLs.

**Attack scenario**

An invite token disclosed through a browser URL or copied link can be used to join the tournament during registration. The link is bearer-like and does not bind to one Telegram identity.

**Preconditions**

- The URL or token is disclosed.
- Tournament registration remains open.

**Impact**

Unauthorized tournament registration if the disclosed token remains valid.

**Evidence**

- `tournament_keyboard()` adds `tournament` and `invite_token` to `_base_webapp_url()` query parameters.
- The frontend reads these values from `window.location.search`.

**Recommended remediation**

Where Telegram client capabilities allow, prefer start parameters or server-issued short-lived invite handoff tokens. Add token rotation and binding to the intended Telegram ID if possible. Set a strict referrer policy and avoid third-party requests on invite pages.

**Suggested verification test**

Open an invite, verify one-time or intended-use protections if implemented, and inspect browser/proxy logs for query-string exposure.

---

### SEC-010 - Low - Private-Room Join Code Lacks Strong API Boundary Validation

**Affected files and exact locations**
- `backend/models/schemas.py:75-86` - join/create Pydantic fields
- `backend/models/room.py:54` - 16-character database limit
- `backend/services/room_service.py:120-128,223-248` - code validation

**Description**

`CreateRoomRequest.join_code` and `JoinRoomRequest.join_code` are unconstrained strings. The database column has a maximum length of 16, but PostgreSQL length violations can surface as server errors rather than controlled 400 responses. There is no minimum length or character policy for private-room codes.

**Attack scenario**

A caller can submit oversized or ambiguous code values, causing database errors or inconsistent behavior. Weak codes also make brute force easier even though join attempt limiting exists.

**Preconditions**

- Ability to create or join private rooms.
- A weak or oversized supplied code.

**Impact**

Input abuse, availability/error response risk, and weak private-room secret strength.

**Evidence**

- Pydantic fields have no length constraints.
- Creation requires only a non-empty code.
- The model defines `String(16)` but does not enforce a minimum or character set.

**Recommended remediation**

Add Pydantic length and character constraints. Generate a cryptographically random code for private rooms instead of accepting arbitrary user strings, or hash the submitted code and enforce a strong minimum entropy.

**Suggested verification test**

Send empty, overlong, whitespace-only, and malformed codes and verify controlled 400 responses. Verify private-room codes meet a defined entropy policy.

## Areas Requiring Manual or Runtime Verification

- Supabase TLS/SSL mode, database privileges, RLS/PgBouncer settings, connection URL handling, and backup exposure.
- Render instance count, horizontal scaling, environment-variable values, proxy trust, TLS/HSTS termination, and whether reverse-proxy logs expose WebSocket query parameters.
- CORS behavior and browser origin assumptions for the deployed frontend and backend domains.
- Whether Telegram `initData` replay or repeated authentication is blocked beyond age validation.
- Whether application JWT secrets rotate and how compromise recovery is performed.
- Whether Docker or platform logs capture authorization headers, WebSocket query strings, webhook payloads, or admin cookies.
- Dependency vulnerability status; manifests are pinned for the backend but an SBOM/CVE scan was not performed.
- Admin `ADMIN_COOKIE_SECURE`, `ADMIN_TRUST_PROXY`, `ADMIN_ALLOWED_IPS`, and proxy headers in deployment.
- Whether private-room join codes are visible in application or database backups.

## False Positives and Resolved Controls

- **SQL injection:** No confirmed SQL injection path found. Most database access uses SQLAlchemy ORM methods. Startup schema hardening uses fixed SQL text; test-only raw SQL is not production user input.
- **WebSocket outside-room/room-start bypass:** Confirmed controls reject invalid tickets and users not present in a room, and require the room status to be `PLAYING`.
- **Multiple WebSocket actions as the victim:** Stale sockets are checked before processing and the connection manager replaces a player's socket. Old disconnect events avoid marking the replacement as disconnected.
- **Tournament result forgery:** No public tournament result-submission endpoint was found. Tournament winner state is derived from server-side GameEngine finish handling and recorded in database transactions.
- **Duplicate reward/rating application:** Finish and tournament transition code includes database transaction and state/idempotency checks.
- **Admin mutation CSRF:** Administrative mutation routes consistently use `verify_csrf` and a hidden/session CSRF token.
- **Webhook secret:** Telegram webhook secret presence is required and checked before update processing.

## Remediation Priority

1. Introduce refresh/opaque sessions and selective revocation for both backend and admin sessions.
2. Convert WebSocket tickets to one-time, room-bound tickets and consider a secure exchange mechanism.
3. Hash private-room join codes and add distributed rate limits.
4. Prevent Render horizontal scaling until game, connection, lock, and limiter state are externalized.
5. Add backend security headers, disable production API docs, and add explicit CORS/trusted-host configuration.
6. Make webhook processing failures observable and correct; reduce payload debug logging.
7. Validate private-room codes and tournament invite usage at stronger boundaries.

