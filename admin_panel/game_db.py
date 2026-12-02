"""
admin_panel/game_db.py — O'yin (bot) bazasiga ulanish.

MUHIM: bu yerda User/Room/DisconnectLog modellari QAYTA YOZILMAYDI.
Ular to'g'ridan-to'g'ri backend/ papkasidan import qilinadi — shunday
qilib admin panel har doim bot ishlatayotgan aynan bitta haqiqiy sxema
bilan ishlaydi va ikkita joyda saqlanadigan modellar bir-biridan
chetlashib qolish (drift) xavfi umuman yo'q.

backend/ ichidagi modullar bir-birini nisbiy nom bilan import qiladi
(masalan `from core.database import Base`, `from models.user import User`),
ya'ni bot backend/main.py orqali ishga tushganda backend/ papkasining
o'zi sys.path'da bo'ladi. Admin panel alohida jarayon sifatida ishga
tushgani uchun xuddi shu holatni sun'iy ravishda ta'minlaymiz: faqat
backend/ manzilini sys.path boshiga qo'shamiz (import vaqtida bir marta).

Admin panel bu bazaning SXEMASINI HECH QACHON o'zgartirmaydi
(Base.metadata.create_all yoki migratsiya bu yerda chaqirilmaydi) —
faqat mavjud jadvallardagi qatorlarni o'qiydi/yozadi.
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from sqlalchemy.orm import Session

from admin_panel import config

_backend_path = str(config.BACKEND_DIR)
if _backend_path not in sys.path:
    sys.path.insert(0, _backend_path)

# noqa: E402 — sys.path sozlangandan keyingina import qilish shart
from core.database import SessionLocal, engine  # noqa: E402
from models.disconnect_log import DisconnectLog  # noqa: E402
from models.room import Room, RoomPlayer, RoomStatus, generate_room_code  # noqa: E402
from models.user import User 

__all__ = [
    "engine",
    "SessionLocal",
    "get_game_db",
    "User",
    "Room",
    "RoomPlayer",
    "RoomStatus",
    "generate_room_code",
    "DisconnectLog",
]


def get_game_db() -> Generator["Session", None, None]:
    """FastAPI dependency: har bir so'rov uchun alohida DB session, oxirida yopiladi."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def game_now():
    """PostgreSQL bilan moslashgan UTC sana-vaqtni qaytaradi."""
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)
