import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import services
from app.db import Database


@pytest.fixture()
def db(tmp_path):
    database = Database(f"sqlite:///{tmp_path}/test.db")
    database.init()
    return database


@pytest.fixture()
def user_wallet(db):
    s = db.session()
    user = services.get_or_create_user(s, 111)
    user.language = "bn"
    user.base_currency = "SAR"
    user.timezone = "Asia/Riyadh"
    user.onboarded = True
    s.commit()
    services.seed_categories(s, user)
    wallet = services.create_wallet(s, user, "নগদ", "SAR", Decimal("1000"), is_default=True)
    yield s, user, wallet
    s.close()
