from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AdminLog, User


def log(db: AsyncSession, admin: User, action: str, details: str = "") -> None:
    db.add(AdminLog(user_id=admin.id, action=action, details=details[:1000]))
