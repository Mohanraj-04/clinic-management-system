from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.user import User
from app.schemas.user import UserRegisterRequest, normalize_email


class DuplicateEmailError(Exception):
    """Raised when attempting to register with an already-used email address."""

    def __init__(self, email: str) -> None:
        self.email = email
        super().__init__("An account with this email already exists.")


def _email_exists(db: Session, email: str) -> bool:
    return db.scalar(select(User.id).where(User.email == email)) is not None


def register_user(db: Session, payload: UserRegisterRequest) -> User:
    """Register a new user with normalized email and Argon2-hashed password."""
    email = normalize_email(str(payload.email))
    if _email_exists(db, email):
        raise DuplicateEmailError(email)

    user = User(
        email=email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name,
    )
    db.add(user)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if _email_exists(db, email):
            raise DuplicateEmailError(email)
        raise

    db.refresh(user)
    return user
