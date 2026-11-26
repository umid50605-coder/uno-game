-- Additive, backward-compatible migration for private-room join-code HMAC storage.
-- Existing rooms.join_code plaintext values are intentionally retained.
-- New private rooms write join_code_hash and do not write join_code.
-- Legacy values are lazily upgraded to join_code_hash after a successful join.

ALTER TABLE rooms
ADD COLUMN IF NOT EXISTS join_code_hash VARCHAR(64);
