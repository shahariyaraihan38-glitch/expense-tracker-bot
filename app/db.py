from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from .config import Settings
from .models import Base


def make_engine(database_url: str):
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    return create_engine(database_url, connect_args=connect_args, pool_pre_ping=True)


class Database:
    def __init__(self, database_url: str):
        self.engine = make_engine(database_url)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)

    def init(self) -> None:
        Base.metadata.create_all(self.engine)

    def session(self):
        return self.Session()


def database_from_settings(settings: Settings) -> Database:
    db = Database(settings.database_url)
    db.init()
    return db
