# UNO Game Bot - Security Audit Summary

**Audit date:** 2026-11-26
**Status:** Read-only audit completed

## Finding Totals

| Severity | Count |
|---|---:|
| CRITICAL | 0 |
| HIGH | 1 |
| MEDIUM | 5 |
| LOW | 4 |
| INFO | 0 |
| **Total** | **10** |

## Most Important Confirmed Risks

1. **SEC-001 - High:** Access JWTs last 24 hours by default and have no server-side revocation or refresh-token rotation.
2. **SEC-003 - Medium:** Private-room join codes are stored and compared as plaintext.
3. **SEC-002 - Medium:** WebSocket tickets are reusable for 30 seconds and are not one-time or room-bound.
4. **SEC-005 - Medium:** Game engines, sockets, finish locks, and rate-limit state are process-local; horizontal scaling can split state.
5. **SEC-006 - Medium:** Admin logout does not revoke a stolen or copied signed admin cookie.

## Areas Requiring Manual/Runtime Verification

- Supabase SSL/RLS/permissions, database URL handling, and backup exposure.
- Render worker/instance configuration, trusted proxy settings, TLS/HSTS, and log redaction.
- Production CORS, trusted-host, security headers, and API documentation exposure.
- Webhook retry and debug-log behavior.
- JWT/refresh compromise recovery and session revocation.
- Redis/shared-store deployment needed for distributed limits and game state.
- Dependency CVE/SBOM status.

## Recommended Remediation Order

1. Extend the partial access-session revocation implementation with rotating refresh/opaque sessions and account-wide forced logout.
2. Make WebSocket tickets one-time and target them to a specific room/tournament.
3. Store private-room codes securely and add distributed join/authentication limits.
4. Externalize process-local state or enforce and enforce a single-instance deployment.
5. Add backend security headers, explicit CORS/trusted-host policy, and production docs restrictions.
6. Improve webhook failure and logging behavior.
7. Add stronger input constraints and hardened invite handling.

## Overall Coverage and Limitations

- Authentication and authorization execution paths were reviewed.
- REST route dependencies and room/tournament authorization were reviewed.
- Room and tournament WebSocket authentication and lifecycle handling were reviewed.
- Telegram webhook secret verification and bot handlers were reviewed.
- SQLAlchemy/database access and transaction patterns were reviewed.
- Admin authentication, CSRF, authorization dependencies, and dangerous operations were reviewed.
- Docker and backend/admin configuration were reviewed.
- Game action, finish, rating, and tournament transition logic were reviewed.

The existing pytest suite could not be executed because `pytest` is not installed in the environment. Supabase, Render, platform secrets, proxy headers, TLS configuration, and runtime logs were not available for inspection. No source code, database, environment variables, migrations, or deployment configuration was modified.
