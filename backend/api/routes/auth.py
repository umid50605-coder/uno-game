"""
backend/api/routes/auth.py
"""
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from api.deps import get_current_user_id
from core.database import get_db
from core.security import create_ws_ticket, decode_session_token
from models.revoked_session import RevokedSession
from models.schemas import AuthRequest, AuthResponse, WsTicketOut
from services.auth_service import authenticate_with_init_data

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
)


@router.post(
    "",
    response_model=AuthResponse,
    summary="Telegram WebApp autentifikatsiyasi",
    description="Telegram initData orqali foydalanuvchini autentifikatsiya qiladi va JWT session token qaytaradi.",
)
def auth(
    payload: AuthRequest,
    db: Session = Depends(get_db),
) -> AuthResponse:
    """
    Telegram WebApp initData ni tekshiradi.

    Muvaffaqiyatli bo'lsa foydalanuvchini yaratadi (yoki yangilaydi)
    va JWT session token qaytaradi.
    """

    logger.debug("Autentifikatsiya so'rovi qabul qilindi")

    try:
        return authenticate_with_init_data(
            db=db,
            init_data=payload.initData,
        )
    except HTTPException:
        # re-raise known HTTP errors (401/400 etc.) so FastAPI can handle them
        raise
    except Exception:
        logger.exception("Autentifikatsiya ishlovida kutilmagan xato")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Serverda xatolik yuz berdi",
        )


@router.post(
    "/ws-ticket",
    response_model=WsTicketOut,
    summary="WebSocket ulanishi uchun qisqa muddatli ticket",
    description=(
        "Asosiy session JWT WebSocket URL'ga to'g'ridan-to'g'ri qo'yilmasligi "
        "uchun, bu endpoint orqali (Authorization header bilan, URL'da emas) "
        "atigi bir necha soniya amal qiladigan alohida ticket olinadi."
    ),
)
async def get_ws_ticket(
    telegram_id: int = Depends(get_current_user_id),
) -> WsTicketOut:
    ticket = create_ws_ticket(telegram_id)
    return WsTicketOut(ticket=ticket)


@router.post(
    "/logout",
    summary="Joriy sessionni bekor qilish",
)
def logout(
    authorization: str = Header(...),
    telegram_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> dict:
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header noto'g'ri",
        )

    payload = decode_session_token(parts[1].strip())
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token yaroqsiz yoki muddati o'tgan",
        )

    jti = payload.get("jti")
    subject = payload.get("sub")
    expires_at = payload.get("exp")
    if not isinstance(jti, str) or str(subject) != str(telegram_id):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token noto'g'ri",
        )

    try:
        expiration = datetime.fromtimestamp(int(expires_at), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token noto'g'ri",
        )

    existing = db.query(RevokedSession).filter(RevokedSession.jti == jti).first()
    if existing is None:
        db.add(
            RevokedSession(
                jti=jti,
                telegram_id=telegram_id,
                expires_at=expiration,
            )
        )
    db.query(RevokedSession).filter(
        RevokedSession.expires_at <= datetime.now(timezone.utc)
    ).delete(synchronize_session=False)
    db.commit()

    return {"ok": True}