"""
backend/services/room_service.py
"""
import hashlib
import hmac
import logging
import re
from datetime import datetime, timezone, timedelta

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, joinedload

from models.room import Room, RoomPlayer, RoomStatus, RoomType, generate_room_code
from models.schemas import LeaveRoomResponse, RoomOut, RoomPlayerOut
from models.user import User
from services import abuse_service
from core.config import get_settings

logger = logging.getLogger(__name__)

MIN_PLAYERS_TO_START = 2
WAIT_EXTEND_SECONDS = 60

PRIVATE_JOIN_CODE_PATTERN = re.compile(r"[A-Za-z0-9_-]+")


def _validate_join_code(join_code: str | None, *, for_creation: bool) -> str:
    if join_code is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Security xona uchun kod kerak")
    normalized = join_code
    if normalized is not None and normalized == "":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Join kodi bo'sh bo'lishi mumkin emas")
    if len(normalized) > 16:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Join kodi 16 belgidan uzun bo'lishi mumkin emas")
    if for_creation:
        if len(normalized) < 6:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Join kodi kamida 6 belgidan iborat bo'lishi kerak")
        if PRIVATE_JOIN_CODE_PATTERN.fullmatch(normalized) is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Join kodi noto'g'ri formatda")
    return normalized


def _join_code_hash(join_code: str) -> str:
    secret = getattr(get_settings(), "JOIN_CODE_SECRET", None)
    if not isinstance(secret, str) or len(secret) < 32:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Private room code secret sozlanmagan",
        )
    secret_bytes = secret.encode("utf-8")
    return hmac.new(secret_bytes, join_code.encode("utf-8"), hashlib.sha256).hexdigest()


def _join_code_matches(room: Room, submitted: str) -> bool:
    if room.join_code_hash:
        return hmac.compare_digest(
            _join_code_hash(submitted),
            room.join_code_hash,
        )

    # Backward compatibility: existing rooms may still contain plaintext.
    # A successful legacy check is lazily upgraded to an HMAC hash.
    if room.join_code is None:
        return False
    return hmac.compare_digest(
        submitted.encode("utf-8"),
        room.join_code.encode("utf-8"),
    )


def _to_room_out(
    room: Room,
    host_telegram_id: int | None = None,
    plaintext_join_code: str | None = None,
) -> RoomOut:
    """RoomOut yasash. Plaintext kod faqat yangi yaratilgan private room javobida qaytadi."""
    players_out = [
        RoomPlayerOut(
            user_id=p.user_id,
            telegram_id=p.user.telegram_id,
            first_name=p.user.first_name,
            is_ready=p.is_ready,
        )
        for p in room.players
    ]
    show_code = None
    if (
        plaintext_join_code is not None
        and host_telegram_id is not None
        and room.host.telegram_id == host_telegram_id
    ):
        show_code = plaintext_join_code
    elif host_telegram_id is not None and room.host.telegram_id == host_telegram_id:
        show_code = room.join_code

    return RoomOut(
        id=room.id,
        code=room.code,
        status=room.status.value,
        max_players=room.max_players,
        players=players_out,
        is_public=room.is_public,
        join_code=show_code,
    )


def _get_user_or_404(db: Session, telegram_id: int) -> User:
    user = db.query(User).filter(User.telegram_id == telegram_id).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Foydalanuvchi topilmadi")
    return user


def _get_room_or_404(db: Session, room_id: int) -> Room:
    room = (
        db.query(Room)
        .options(joinedload(Room.players).joinedload(RoomPlayer.user), joinedload(Room.host))
        .filter(Room.id == room_id)
        .first()
    )
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Xona topilmadi")
    return room


def _leave_current_waiting_room(db: Session, user: User):
    player = (
        db.query(RoomPlayer)
        .join(Room)
        .filter(
            RoomPlayer.user_id == user.id,
            Room.status == RoomStatus.WAITING,
        )
        .first()
    )

    if player is None:
        return

    room = db.query(Room).filter(Room.id == player.room_id).first()

    db.delete(player)
    db.flush()

    if room is None:
        return

    remaining = (
        db.query(RoomPlayer)
        .filter(RoomPlayer.room_id == room.id)
        .all()
    )

    if not remaining:
        db.delete(room)
        db.flush()
        return

    if room.host_id == user.id:
        room.host_id = min(
            remaining,
            key=lambda p: p.joined_at
        ).user_id

    db.flush()


def _lock_message(lock: dict) -> str:
    if lock.get("blacklisted"):
        return "Ko'p marta ataylab uzilganingiz aniqlandi — hozircha o'yin o'ynay olmaysiz."
    until = lock["until"]
    remaining = until - datetime.now(timezone.utc)
    minutes = max(1, int(remaining.total_seconds() // 60))
    if minutes >= 60:
        hours = minutes // 60
        return f"Ko'p marta uzilganingiz uchun {hours} soatga bloklangansiz."
    return f"Ko'p marta uzilganingiz uchun {minutes} daqiqaga bloklangansiz."


def create_room(db: Session, host_telegram_id: int, is_public: bool = True, join_code: str | None = None) -> RoomOut:
    """Oddiy (normal) xona yaratish. Tournament matchlar buni ISHLATMAYDI —
    ular uchun create_tournament_match_room() bor (pastda)."""
    # TUZATILDI: kirish ma'lumoti tekshiruvi endi eng boshida — avval bu
    # tekshiruv _leave_current_waiting_room() (DB'ni allaqachon o'zgartirib
    # bo'lgan) chaqiruvidan KEYIN edi, ya'ni xato holatda ham foydalanuvchi
    # eski xonasidan chiqarib yuborilgan bo'lardi (session rollback'ga
    # tayanmasdan, aniqrog'i shu yerda tekshirish to'g'riroq).
    if not is_public:
        join_code = _validate_join_code(join_code, for_creation=True)

    lock = abuse_service.check_lock(db, host_telegram_id)
    if lock["locked"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_lock_message(lock))

    host = _get_user_or_404(db, host_telegram_id)

    _leave_current_waiting_room(db, host)

    code = generate_room_code()
    while db.query(Room).filter(Room.code == code).first() is not None:
        code = generate_room_code()

    room = Room(
        code=code,
        host_id=host.id,
        is_public=is_public,
        join_code=None,
        join_code_hash=_join_code_hash(join_code) if not is_public and join_code else None,
        room_type=RoomType.NORMAL,
    )
    db.add(room)
    db.flush()

    room.players.append(RoomPlayer(room_id=room.id, user_id=host.id, is_ready=False))

    db.commit()
    room = _get_room_or_404(db, room.id)

    logger.info("Yangi xona yaratildi: %s (host: %s, public=%s)", room.code, host_telegram_id, is_public)
    return _to_room_out(
        room,
        host_telegram_id=host_telegram_id,
        plaintext_join_code=join_code if not is_public else None,
    )


def get_room(db: Session, room_id: int, telegram_id: int | None = None) -> RoomOut:
    room = _get_room_or_404(db, room_id)
    return _to_room_out(room, host_telegram_id=telegram_id)


def get_room_player_ids(db: Session, room_id: int) -> list[int]:
    room = _get_room_or_404(db, room_id)
    players = sorted(room.players, key=lambda p: p.joined_at)
    return [p.user.telegram_id for p in players]


def list_open_rooms(db: Session) -> list[RoomOut]:
    """Faqat NORMAL xonalar — tournament xonalari bu yerda hech qachon chiqmaydi."""
    rooms = (
        db.query(Room)
        .options(joinedload(Room.players).joinedload(RoomPlayer.user))
        .filter(
            Room.status == RoomStatus.WAITING,
            Room.is_public == True,
            Room.room_type == RoomType.NORMAL,
        )
        .order_by(Room.created_at.desc())
        .all()
    )
    return [_to_room_out(room) for room in rooms]


def search_rooms_by_code(db: Session, code: str) -> list[RoomOut]:
    """Kodga mos xonalarni qaytaradi (security va public) — faqat NORMAL."""
    rooms = (
        db.query(Room)
        .options(joinedload(Room.players).joinedload(RoomPlayer.user))
        .filter(
            Room.code == code,
            Room.status == RoomStatus.WAITING,
            Room.room_type == RoomType.NORMAL,
        )
        .all()
    )
    return [_to_room_out(room) for room in rooms]


def get_random_public_room(db: Session) -> RoomOut:
    """Faqat NORMAL public xonalar orasidan tasodifiy tanlaydi."""
    import random
    rooms = (
        db.query(Room)
        .options(joinedload(Room.players).joinedload(RoomPlayer.user))
        .filter(
            Room.status == RoomStatus.WAITING,
            Room.is_public == True,
            Room.room_type == RoomType.NORMAL,
        )
        .all()
    )
    if not rooms:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hozircha ochiq xona yo'q")
    room = random.choice(rooms)
    return _to_room_out(room)


def join_room(db: Session, room_id: int, telegram_id: int, join_code: str | None = None) -> RoomOut:
    """Oddiy xonaga qo'shilish. Tournament matchlar buni ISHLATMAYDI."""
    lock = abuse_service.check_lock(db, telegram_id)
    if lock["locked"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_lock_message(lock))

    # TUZATILDI (poyga holati / race condition): avval bu yerda faqat
    # "SELECT, keyin agar joy bo'lsa INSERT" mantig'i bor edi. Agar ikki
    # kishi AYNAN bir vaqtda xonaning oxirgi bo'sh joyiga qo'shilishga
    # urinsa, ikkalasi ham hali "joy bor" ko'rinishidagi eski holatni
    # o'qib, ikkalasi ham qo'shilib ketishi mumkin edi — natijada xona
    # max_players'dan oshib ketardi. `SELECT ... FOR UPDATE` shu Room
    # qatorini ushbu tranzaksiya tugaguncha qulflaydi, shu bilan bir xil
    # room_id uchun bir vaqtdagi join so'rovlari navbat bilan, xavfsiz
    # ishlanadi.
    locked_room = db.query(Room).filter(Room.id == room_id).with_for_update().first()
    if locked_room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Xona topilmadi")

    room = _get_room_or_404(db, room_id)

    if room.status != RoomStatus.WAITING:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Xona endi qo'shilish uchun ochiq emas")

    if not room.is_public:
        if join_code is not None and len(join_code) > 16:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Join kodi 16 belgidan uzun bo'lishi mumkin emas")
        if not join_code or not _join_code_matches(room, join_code):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Noto'g'ri kod",
            )
        if room.join_code_hash is None:
            room.join_code_hash = _join_code_hash(join_code)

    user = _get_user_or_404(db, telegram_id)
    _leave_current_waiting_room(db, user)

    already_in = any(p.user_id == user.id for p in room.players)

    if not already_in:
        if len(room.players) >= room.max_players:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Xona to'lgan")
        db.add(RoomPlayer(room_id=room.id, user_id=user.id, is_ready=False))

    db.commit()

    room = _get_room_or_404(db, room_id)
    return _to_room_out(room, host_telegram_id=telegram_id)


def set_ready(db: Session, room_id: int, telegram_id: int, ready: bool) -> RoomOut:
    room = _get_room_or_404(db, room_id)

    if room.status != RoomStatus.WAITING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Xona endi kutish holatida emas",
        )

    user = _get_user_or_404(db, telegram_id)

    player = next((p for p in room.players if p.user_id == user.id), None)
    if player is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Siz bu xonada emassiz")

    player.is_ready = ready
    db.commit()

    room = _get_room_or_404(db, room_id)

    if (
        len(room.players) >= MIN_PLAYERS_TO_START
        and all(p.is_ready for p in room.players)
    ):
        room.status = RoomStatus.PLAYING
        db.commit()
        room = _get_room_or_404(db, room_id)
        logger.info("Xona %s o'yinni boshladi (barcha o'yinchilar tayyor).", room.code)

    return _to_room_out(room)


def extend_wait(db: Session, room_id: int, telegram_id: int) -> RoomOut:
    room = _get_room_or_404(db, room_id)

    if room.status != RoomStatus.WAITING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Xona endi kutish holatida emas",
        )

    user = _get_user_or_404(db, telegram_id)
    player = next((p for p in room.players if p.user_id == user.id), None)
    if player is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Siz bu xonada emassiz")

    room.wait_deadline = datetime.now(timezone.utc) + timedelta(seconds=WAIT_EXTEND_SECONDS)
    db.commit()

    room = _get_room_or_404(db, room_id)
    logger.info("Xona %s kutish muddati uzaytirildi.", room.code)
    return _to_room_out(room)


def leave_room(db: Session, room_id: int, telegram_id: int) -> LeaveRoomResponse:
    room = _get_room_or_404(db, room_id)

    if room.status != RoomStatus.WAITING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O'yin davomida xonadan chiqib bo'lmaydi",
        )

    user = _get_user_or_404(db, telegram_id)

    player = next((p for p in room.players if p.user_id == user.id), None)
    if player is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Siz bu xonada emassiz")

    was_host = room.host_id == user.id

    db.delete(player)
    db.commit()

    room = _get_room_or_404(db, room_id)

    if len(room.players) == 0:
        room_code = room.code
        db.delete(room)
        db.commit()
        logger.info("Xona %s bekor qilindi (hamma chiqib ketdi).", room_code)
        return LeaveRoomResponse(deleted=True, room=None)

    if was_host:
        new_host = min(room.players, key=lambda p: p.joined_at)
        room.host_id = new_host.user_id
        db.commit()
        room = _get_room_or_404(db, room_id)
        logger.info("Xona %s da yangi host: user_id=%s", room.code, new_host.user_id)

    return LeaveRoomResponse(deleted=False, room=_to_room_out(room, host_telegram_id=telegram_id))


def cleanup_stale_rooms(db: Session) -> None:
    """Faqat NORMAL xonalarga tegishli — tournament xonalari wait_deadline'ga
    umuman ega bo'lmaydi (WAITING holatidan o'tmaydi), shuning uchun bu
    funksiya ularga hech qachon tegmaydi, lekin aniqlik uchun filtr qo'shildi."""
    now = datetime.now(timezone.utc)

    stale_rooms = (
        db.query(Room)
        .options(joinedload(Room.players))
        .filter(
            Room.status == RoomStatus.WAITING,
            Room.wait_deadline < now,
            Room.room_type == RoomType.NORMAL,
        )
        .all()
    )

    for room in stale_rooms:
        ready_players = [p for p in room.players if p.is_ready]
        not_ready_players = [p for p in room.players if not p.is_ready]

        if len(ready_players) >= MIN_PLAYERS_TO_START:
            for p in not_ready_players:
                db.delete(p)
            room.status = RoomStatus.PLAYING
            logger.info(
                "Xona %s: kutish muddati tugadi — %d ta tayyor o'yinchi bilan "
                "avtomatik boshlandi (%d kishi chiqarib yuborildi).",
                room.code, len(ready_players), len(not_ready_players),
            )
        else:
            logger.info(
                "Xona %s avtomatik o'chirildi (kutish muddatida yetarli o'yinchi tayyor bo'lmadi).",
                room.code,
            )
            db.delete(room)

    if stale_rooms:
        db.commit()


def finish_room(db: Session, room_id: int) -> None:
    """O'yin tugagach xona statusini FINISHED qiladi. Normal va tournament
    xonalar uchun bir xil — status boshqarish umumiy.

    TRANSACTION QOIDASI (audit F-02/F-03): bu funksiya commit QILMAYDI —
    faqat statusni o'zgartirib flush qiladi. Commit chaqiruvchi (finish.py,
    o'yin natijasi bilan BIR tranzaksiyada) tomonidan qilinadi. Avval bu
    yerda o'z commit()i bor edi — natijada reyting va room statusi ikki
    alohida tranzaksiyada commit bo'lib, biri muvaffaqiyatsiz bo'lsa
    ikkinchisi rollback qilinmasdi.

    Idempotent: status allaqachon FINISHED bo'lsa hech narsa qilmaydi."""
    room = db.query(Room).filter(Room.id == room_id).first()

    if room is not None and room.status != RoomStatus.FINISHED:
        room.status = RoomStatus.FINISHED
        db.flush()
        logger.info("Xona %s yakunlandi (commit kutilmoqda).", room.code)


# ==========================================================
# TOURNAMENT — maxsus xona yaratish yo'li
# ==========================================================

def create_tournament_match_room(
    db: Session,
    player_ids: list[int],
) -> tuple[Room, list[int]]:
    """
    Tournament match uchun maxsus xona yaratadi.

    create_room()/join_room() dan FARQI:
      - join_code/is_public tekshiruvi umuman yo'q (bu xonaga faqat
        tournament_service orqali, allaqachon tekshirilgan o'yinchilar
        qo'shiladi — normal xonaning "kod bilan kirish" mantig'i bu yerga
        aloqasi yo'q).
      - Barcha o'yinchilar BITTA tranzaksiyada qo'shiladi (join_room'ni
        tsiklda chaqirib, xatoni yutib yuborish yo'q). Funksiyaning o'zi
        commit QILMAYDI (flush qiladi) — chaqiruvchi commit qiladi.
      - Xona to'g'ridan-to'g'ri PLAYING holatida yaratiladi (tournament
        o'z ready-check bosqichini allaqachon bajargan, soxta "hammani
        ready qilib qo'yish" kerak emas).
      - Bloklangan (abuse_service) o'yinchilar xonaga QO'SHILMAYDI, lekin
        xato tashlab butun matchni yiqitmaydi — ular ro'yxatda alohida
        qaytariladi, chaqiruvchi (tournament_service) ularni shu tur uchun
        eliminatsiya qiladi.

    Returns:
        (room, locked_out_telegram_ids) — room haqiqiy Room obyekti,
        locked_out — xonaga bloklanganligi sababli qo'shilmagan o'yinchilar.
    """
    if len(player_ids) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tournament match uchun kamida 2 o'yinchi kerak",
        )

    users_by_tid: dict[int, User] = {
        u.telegram_id: u
        for u in db.query(User).filter(User.telegram_id.in_(player_ids)).all()
    }

    missing = [tid for tid in player_ids if tid not in users_by_tid]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Foydalanuvchilar topilmadi: {missing}",
        )

    locked_out: list[int] = []
    admitted_ids: list[int] = []
    for tid in player_ids:
        lock = abuse_service.check_lock(db, tid)
        if lock["locked"]:
            locked_out.append(tid)
        else:
            admitted_ids.append(tid)

    if len(admitted_ids) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Bloklanmagan yetarli o'yinchi yo'q, match yaratib bo'lmadi",
        )

    code = generate_room_code()
    while db.query(Room).filter(Room.code == code).first() is not None:
        code = generate_room_code()

    host_user = users_by_tid[admitted_ids[0]]

    room = Room(
        code=code,
        host_id=host_user.id,
        is_public=False,
        join_code=None,
        room_type=RoomType.TOURNAMENT,
        status=RoomStatus.PLAYING,
        max_players=len(admitted_ids),
    )
    db.add(room)
    db.flush()

    for tid in admitted_ids:
        db.add(RoomPlayer(room_id=room.id, user_id=users_by_tid[tid].id, is_ready=True))

    # TRANSACTION QOIDASI (audit F-07): bu helper commit QILMAYDI. U
    # tournament_service.create_round() tranzaksiyasining bir qismi sifatida
    # chaqiriladi — avval bu yerdagi db.commit() round/match yaratish
    # tranzaksiyasini o'rtasida bo'lib yuborardi (ba'zi xonalar commit bo'lib,
    # round esa yarim qolishi mumkin edi). Final commit chaqiruvchida.
    db.flush()
    room = _get_room_or_404(db, room.id)

    logger.info(
        "Tournament match xonasi yaratildi (commit kutilmoqda): %s (players=%s, locked_out=%s)",
        room.code, admitted_ids, locked_out,
    )
    return room, locked_out