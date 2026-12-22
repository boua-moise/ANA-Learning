from sqlalchemy.orm import Session

from app.models import AdminLog, User


def log(db: Session, admin: User, action: str, details: str = "") -> None:
    db.add(AdminLog(user_id=admin.id, action=action, details=details[:1000]))
