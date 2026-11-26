"""SEC-010 and SEC-003 private-room security regression tests."""

import pytest
import threading
import asyncio
from types import SimpleNamespace
from fastapi import HTTPException
from pydantic import ValidationError

from core.database import SessionLocal
from core.config import Settings
from models.room import Room, RoomPlayer, RoomStatus
from models.schemas import CreateRoomRequest, JoinRoomRequest
from models.user import User
from services import room_service

from .conftest import make_users


@pytest.mark.parametrize("value", [None, "", "   ", "abc", "A" * 17, "bad code", "bad!code"])
def test_private_room_creation_rejects_invalid_codes(value):
    if value is None:
        with pytest.raises(ValidationError):
            CreateRoomRequest(is_public=False, join_code=None)
    else:
        with pytest.raises(ValidationError):
            CreateRoomRequest(is_public=False, join_code=value)


def test_private_room_creation_accepts_valid_code_and_stores_only_hash():
    tids = make_users(1, base=3100)
    with SessionLocal() as db:
        result = room_service.create_room(
            db,
            tids[0],
            is_public=False,
            join_code="Secret6",
        )
        assert result.join_code == "Secret6"

        room = db.query(Room).filter(Room.id == result.id).first()
        assert room.join_code is None
        assert room.join_code_hash is not None
        assert len(room.join_code_hash) == 64
        assert "Secret6" not in room.join_code_hash


def test_private_room_join_accepts_correct_code_and_rejects_wrong_code():
    tids = make_users(2, base=3200)
    with SessionLocal() as db:
        created = room_service.create_room(
            db,
            tids[0],
            is_public=False,
            join_code="JoinMe6",
        )

    with SessionLocal() as db:
        with pytest.raises(HTTPException) as exc:
            room_service.join_room(db, created.id, tids[1], "Wrong99")
        assert exc.value.status_code == 403

    with SessionLocal() as db:
        joined = room_service.join_room(db, created.id, tids[1], "JoinMe6")
        assert joined.join_code is None


def test_join_request_validation_keeps_legacy_values_joinable():
    for code in ("legacy-code", " legacy-code", "legacy-code ", "legacy!code", " legacy!code "):
        payload = JoinRoomRequest(join_code=code)
        assert payload.join_code == code

    with pytest.raises(ValidationError):
        JoinRoomRequest(join_code="A" * 17)


@pytest.mark.parametrize(
    ("stored_code", "submitted_code", "should_match"),
    [
        (" O'zbekcha-kod ", " O'zbekcha-kod ", True),
        (" O'zbekcha-kod ", "O'zbekcha-kod", False),
        (" legacy-code ", "legacy-code", False),
        ("legacy-code ", "legacy-code", False),
        ("日本語ルーム", "日本語ルーム", True),
        ("日本語ルーム", "英語ルーム", False),
        ("ASCII-LEGACY", "ASCII-LEGACY", True),
        ("ASCII-LEGACY", "ascii-legacy", False),
    ],
)
def test_unicode_ascii_and_whitespace_legacy_code_comparison(
    stored_code,
    submitted_code,
    should_match,
):
    room = SimpleNamespace(join_code=stored_code, join_code_hash=None)
    assert room_service._join_code_matches(room, submitted_code) is should_match


def test_public_room_accepts_unused_invalid_join_code():
    payload = CreateRoomRequest(is_public=True, join_code="bad code")
    assert payload.is_public is True
    assert payload.join_code == "bad code"


def test_public_room_create_ignores_join_code():
    tids = make_users(1, base=3550)
    with SessionLocal() as db:
        created = room_service.create_room(
            db,
            tids[0],
            is_public=True,
            join_code="bad code",
        )
        assert created.is_public is True
        assert created.join_code is None


def test_legacy_plaintext_room_is_not_lost_and_is_upgraded_after_successful_join():
    tids = make_users(2, base=3300)
    with SessionLocal() as db:
        # Create legacy data explicitly to simulate a pre-remediation row.
        from models.room import Room, RoomPlayer, RoomStatus
        from models.user import User

        users = {u.telegram_id: u for u in db.query(User).filter(User.telegram_id.in_(tids)).all()}
        room = Room(
            code="LEGACY1",
            host_id=users[tids[0]].id,
            status=RoomStatus.WAITING,
            is_public=False,
            join_code="OLD-CODE",
            join_code_hash=None,
        )
        db.add(room)
        db.flush()
        db.add(RoomPlayer(room_id=room.id, user_id=users[tids[0]].id, is_ready=False))
        db.commit()
        room_id = room.id

    with SessionLocal() as db:
        legacy = db.query(Room).filter(Room.id == room_id).first()
        assert legacy.join_code == "OLD-CODE"

        joined = room_service.join_room(db, room_id, tids[1], "OLD-CODE")
        assert joined.join_code is None

        legacy = db.query(Room).filter(Room.id == room_id).first()
        assert legacy.join_code_hash is not None
        assert legacy.join_code == "OLD-CODE"


def test_private_room_search_and_public_listing_do_not_expose_join_code():
    tids = make_users(1, base=3400)
    with SessionLocal() as db:
        created = room_service.create_room(
            db,
            tids[0],
            is_public=False,
            join_code="Search6",
        )
        assert room_service.search_rooms_by_code(db, created.code)[0].join_code is None
        assert room_service.list_open_rooms(db) == []


def test_missing_join_code_secret_fails_private_creation(monkeypatch):
    monkeypatch.setattr(room_service, "get_settings", lambda: SimpleNamespace(JOIN_CODE_SECRET=None))
    tids = make_users(1, base=3500)
    with SessionLocal() as db:
        with pytest.raises(HTTPException) as exc:
            room_service.create_room(db, tids[0], is_public=False, join_code="Secret6")
        assert exc.value.status_code == 503


def test_settings_accept_public_app_without_join_code_secret(monkeypatch):
    monkeypatch.delenv("JOIN_CODE_SECRET", raising=False)
    settings = Settings()
    assert settings.JOIN_CODE_SECRET is None


def test_changed_join_code_secret_rejects_existing_hash(monkeypatch):
    monkeypatch.setattr(
        room_service,
        "get_settings",
        lambda: SimpleNamespace(JOIN_CODE_SECRET="A" * 48),
    )
    tids = make_users(2, base=3600)
    with SessionLocal() as db:
        created = room_service.create_room(db, tids[0], is_public=False, join_code="Secret6")

    monkeypatch.setattr(
        room_service,
        "get_settings",
        lambda: SimpleNamespace(JOIN_CODE_SECRET="B" * 48),
    )
    with SessionLocal() as db:
        with pytest.raises(HTTPException) as exc:
            room_service.join_room(db, created.id, tids[1], "Secret6")
        assert exc.value.status_code == 403


def test_different_instance_secrets_produce_different_hashes(monkeypatch):
    monkeypatch.setattr(
        room_service,
        "get_settings",
        lambda: SimpleNamespace(JOIN_CODE_SECRET="C" * 48),
    )
    hash_from_instance_a = room_service._join_code_hash("CaseSensitive")

    monkeypatch.setattr(
        room_service,
        "get_settings",
        lambda: SimpleNamespace(JOIN_CODE_SECRET="D" * 48),
    )
    hash_from_instance_b = room_service._join_code_hash("CaseSensitive")

    assert hash_from_instance_a != hash_from_instance_b


@pytest.mark.parametrize(
    ("legacy_code", "submitted"),
    [
        (" legacy-code", " legacy-code"),
        ("legacy-code ", "legacy-code "),
        ("legacy!code", "legacy!code"),
        ("LegacyCode", "legacycode"),
    ],
)
def test_legacy_join_code_is_exact_and_case_sensitive(legacy_code, submitted):
    tids = make_users(2, base=3700)
    with SessionLocal() as db:
        users = {u.telegram_id: u for u in db.query(User).filter(User.telegram_id.in_(tids)).all()}
        room = Room(
            code=f"L{len(legacy_code)}{legacy_code[-1].upper()}",
            host_id=users[tids[0]].id,
            status=RoomStatus.WAITING,
            is_public=False,
            join_code=legacy_code,
            join_code_hash=None,
        )
        db.add(room)
        db.flush()
        db.add(RoomPlayer(room_id=room.id, user_id=users[tids[0]].id, is_ready=False))
        db.commit()
        room_id = room.id

    with SessionLocal() as db:
        if legacy_code.lower() == submitted.lower() and legacy_code != submitted:
            with pytest.raises(HTTPException) as exc:
                room_service.join_room(db, room_id, tids[1], submitted)
            assert exc.value.status_code == 403
        else:
            joined = room_service.join_room(db, room_id, tids[1], submitted)
            assert joined.join_code is None


def test_concurrent_legacy_joins_upgrade_hash_consistently():
    tids = make_users(3, base=3800)
    with SessionLocal() as db:
        from models.room import RoomPlayer, RoomStatus
        from models.user import User

        users = {u.telegram_id: u for u in db.query(User).filter(User.telegram_id.in_(tids)).all()}
        room = Room(
            code="CONCUR1",
            host_id=users[tids[0]].id,
            status=RoomStatus.WAITING,
            is_public=False,
            join_code=" legacy! ",
            join_code_hash=None,
        )
        db.add(room)
        db.flush()
        db.add(RoomPlayer(room_id=room.id, user_id=users[tids[0]].id, is_ready=False))
        db.commit()
        room_id = room.id

    barrier = threading.Barrier(2)
    results = []

    def join(tid):
        with SessionLocal() as db:
            barrier.wait(timeout=5)
            try:
                room_service.join_room(db, room_id, tid, " legacy! ")
                results.append(("ok", tid))
            except Exception as exc:
                results.append((type(exc).__name__, tid))

    threads = [
        threading.Thread(target=join, args=(tids[1],)),
        threading.Thread(target=join, args=(tids[2],)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert sorted(status for status, _ in results) == ["ok", "ok"]
    with SessionLocal() as db:
        room = db.query(Room).filter(Room.id == room_id).first()
        assert room.join_code == " legacy! "
        assert room.join_code_hash is not None
