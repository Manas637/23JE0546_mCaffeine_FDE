from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.db import Base, SessionLocal, engine
from app.logging_config import logger
from app.models import User

TEST_USERS = [
    {
        "username": "creator1",
        "email": "creator1@pepbrands.internal",
        "full_name": "Riya Sharma (Ops Executive 1)",
        "password": "Creator1@2026",
        "roles": ["CREATOR"],
    },
    {
        "username": "creator2",
        "email": "creator2@pepbrands.internal",
        "full_name": "Arjun Mehta (Ops Executive 2)",
        "password": "Creator2@2026",
        "roles": ["CREATOR"],
    },
    {
        "username": "approver1",
        "email": "approver1@pepbrands.internal",
        "full_name": "Neha Kapoor (Finance Manager)",
        "password": "Approver1@2026",
        "roles": ["APPROVER"],
    },
    {
        "username": "lead1",
        "email": "lead1@pepbrands.internal",
        "full_name": "Vikram Nair (Ops & Finance Lead)",
        "password": "Lead1@2026",
        "roles": ["CREATOR", "APPROVER"],
    },
]


def ensure_test_users(db: Session) -> None:
    """Create the 4 compulsory test users if they do not already exist."""
    created_count = 0
    for spec in TEST_USERS:
        existing = db.execute(
            select(User).where(User.username == spec["username"])
        ).scalar_one_or_none()
        if existing:
            continue
        user = User(
            username=spec["username"],
            email=spec["email"],
            full_name=spec["full_name"],
            password_hash=hash_password(spec["password"]),
            roles=spec["roles"],
        )
        db.add(user)
        created_count += 1

    if created_count > 0:
        db.commit()
        logger.info("Seeded %d test users.", created_count)


def init_db_and_seed() -> None:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        ensure_test_users(db)
    finally:
        db.close()


if __name__ == "__main__":
    init_db_and_seed()
    print("Database initialized and test users seeded.")
