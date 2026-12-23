import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.database import get_db
from app.models import User

bearer = HTTPBearer(auto_error=False)


async def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    unauthorized = HTTPException(401, "Session expirée ou invalide. Reconnectez-vous.")
    if credentials is None:
        raise unauthorized
    try:
        payload = decode_token(credentials.credentials)
        user = await db.get(User, int(payload["sub"]))
    except (jwt.PyJWTError, ValueError, KeyError):
        raise unauthorized
    if not user or not user.is_active or payload.get("ver") != user.token_version:
        raise unauthorized
    if user.role == "student" and not user.establishment.is_active:
        raise HTTPException(403, "Votre établissement est désactivé.")
    return user


async def require_admin(user: User = Depends(current_user)) -> User:
    if user.role == "student":
        raise HTTPException(403, "Accès réservé à l'administrateur.")
    return user


async def require_principal(user: User = Depends(current_user)) -> User:
    if user.role != "super_admin":
        raise HTTPException(403, "Accès réservé à l'administrateur principal.")
    return user


async def require_manager(user: User = Depends(current_user)) -> User:
    """Peut gérer des comptes administrateurs : principal ou super admin d'établissement."""
    if user.role not in ("super_admin", "school_admin"):
        raise HTTPException(403, "Vous ne pouvez pas gérer les comptes administrateurs.")
    return user


async def require_student(user: User = Depends(current_user)) -> User:
    if user.role != "student":
        raise HTTPException(403, "Accès réservé aux étudiants.")
    return user
