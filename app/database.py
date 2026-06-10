from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from app.config import settings

sqlite_args = {}
if "sqlite" in settings.DATABASE_URL:
    sqlite_args = {
        "check_same_thread": False,
        "timeout": 30,
    }

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=sqlite_args,
    pool_pre_ping=True,
    pool_recycle=3600,
    future=True,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
