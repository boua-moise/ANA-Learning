from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.deps import current_user
from app.core.security import (DUMMY_HASH, create_token, hash_password, throttle, verify_password)
from app.database import get_db
from app.models import Establishment, User
from app.schemas import Login, PasswordChange, Register

router = APIRouter(tags=["Authentification"])


def public_user(user: User) -> dict:
    return {
        "id": user.id, "full_name": user.full_name, "email": user.email, "role": user.role,
        "establishment": user.establishment.name if user.establishment else None,
        "managed": [e.name for e in user.managed],
    }


def session_for(user: User) -> dict:
    return {"access_token": create_token(user.id, user.token_version), "user": public_user(user)}


@router.get("/establishments")
async def establishments(db: AsyncSession = Depends(get_db)):
    rows = await db.scalars(select(Establishment).where(Establishment.is_active).order_by(Establishment.name))
    return [{"id": e.id, "name": e.name} for e in rows]


@router.post("/auth/register", status_code=201)
async def register(data: Register, db: AsyncSession = Depends(get_db)):
    establishment = await db.get(Establishment, data.establishment_id)
    if not establishment or not establishment.is_active:
        raise HTTPException(422, "Établissement inconnu ou désactivé.")
    user = User(full_name=data.full_name, email=data.email, role="student",
                establishment=establishment, password_hash=await run_in_threadpool(hash_password, data.password))
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Un compte existe déjà avec cette adresse e-mail.")
    return session_for(await db.get(User, user.id, populate_existing=True))


@router.post("/auth/login")
async def login(data: Login, request: Request, db: AsyncSession = Depends(get_db)):
    email = data.email.lower()
    key = f"{request.client.host if request.client else '?'}|{email}"
    if throttle.blocked(key):
        raise HTTPException(429, "Trop de tentatives. Réessayez dans quelques minutes.")
    user = await db.scalar(select(User).where(User.email == email))
    valid = await run_in_threadpool(verify_password, data.password, user.password_hash if user else DUMMY_HASH)
    if not user or not valid or not user.is_active:
        throttle.fail(key)
        raise HTTPException(401, "Adresse e-mail ou mot de passe incorrect.")
    throttle.reset(key)
    return session_for(user)


@router.get("/auth/me")
async def me(user: User = Depends(current_user)):
    return public_user(user)


@router.post("/auth/password")
async def change_password(data: PasswordChange, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not await run_in_threadpool(verify_password, data.current_password, user.password_hash):
        raise HTTPException(400, "Mot de passe actuel incorrect.")
    user.password_hash = await run_in_threadpool(hash_password, data.new_password)
    user.token_version += 1
    await db.commit()
    return session_for(user)
