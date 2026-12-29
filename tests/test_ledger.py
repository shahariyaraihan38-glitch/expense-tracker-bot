from datetime import datetime, timezone
from decimal import Decimal

from app import services


def test_opening_income_expense_balance(user_wallet):
    s, user, wallet = user_wallet
    services.add_transaction(s, user, wallet, "expense", Decimal("25"))
    services.add_transaction(s, user, wallet, "income", Decimal("3000"))
    assert services.wallet_balance(s, wallet) == Decimal("3975")


def test_opening_balance_is_not_income(user_wallet):
    s, user, wallet = user_wallet
    data = services.dashboard(s, user)
    assert data["month"]["income"] == Decimal("0")
    assert data["total_balance"] == Decimal("1000")


def test_transfer_is_neutral(user_wallet):
    s, user, wallet = user_wallet
    bank = services.create_wallet(s, user, "ব্যাংক", "SAR", Decimal("0"))
    services.transfer(s, user, wallet, bank, Decimal("500"))
    assert services.wallet_balance(s, wallet) == Decimal("500")
    assert services.wallet_balance(s, bank) == Decimal("500")
    data = services.dashboard(s, user)
    assert data["month"]["income"] == Decimal("0")
    assert data["month"]["expense"] == Decimal("0")
    assert data["total_balance"] == Decimal("1000")


def test_soft_delete_and_undo_restore_balance(user_wallet):
    s, user, wallet = user_wallet
    tx = services.add_transaction(s, user, wallet, "expense", Decimal("100"))
    assert services.wallet_balance(s, wallet) == Decimal("900")
    services.soft_delete(s, user, tx.id)
    assert services.wallet_balance(s, wallet) == Decimal("1000")
    services.restore(s, user, tx.id)
    assert services.wallet_balance(s, wallet) == Decimal("900")


def test_edit_amount_keeps_frozen_rate(user_wallet):
    s, user, wallet = user_wallet
    tx = services.add_transaction(s, user, wallet, "expense", Decimal("100"))
    services.edit_amount(s, user, tx.id, Decimal("80"))
    assert services.wallet_balance(s, wallet) == Decimal("920")


def test_adjustment(user_wallet):
    s, user, wallet = user_wallet
    services.adjust_wallet(s, user, wallet, Decimal("950"))
    assert services.wallet_balance(s, wallet) == Decimal("950")
    data = services.dashboard(s, user)
    assert data["month"]["expense"] == Decimal("0")  # adjustment is not expense


def test_budget_usage_and_warning_levels(user_wallet):
    s, user, wallet = user_wallet
    services.set_budget(s, user, Decimal("1000"))
    services.add_transaction(s, user, wallet, "expense", Decimal("800"))
    status = services.budget_status(s, user)
    assert status["spent"] == Decimal("800")
    assert status["percent"] == Decimal("80")
    assert status["left"] == Decimal("200")
    assert services.budget_warning_level(Decimal("40"), Decimal("55")) == 50
    assert services.budget_warning_level(Decimal("55"), Decimal("85")) == 80
    assert services.budget_warning_level(Decimal("85"), Decimal("110")) == 100
    assert services.budget_warning_level(Decimal("10"), Decimal("20")) is None


def test_month_boundary_with_month_start_day(user_wallet):
    s, user, wallet = user_wallet
    user.month_start_day = 25
    s.commit()
    # 2026-12-29 in Riyadh is inside the budget month that started 2026-12-25.
    start, end = services.month_period(
        user, datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc))
    assert start == datetime(2026, 12, 24, 21, 0, tzinfo=timezone.utc)  # 25 Dec 00:00 +03
    assert end == datetime(2027, 1, 24, 21, 0, tzinfo=timezone.utc)
    # An expense on 2026-12-20 belongs to the previous budget month.
    services.add_transaction(
        s, user, wallet, "expense", Decimal("70"),
        occurred_at=datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc))
    services.add_transaction(
        s, user, wallet, "expense", Decimal("30"),
        occurred_at=datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc))
    totals = services.period_totals(s, user, start, end)
    assert totals["expense"] == Decimal("30")


def test_multi_currency_frozen_base_amount(user_wallet):
    s, user, wallet = user_wallet
    services.set_manual_rate(s, user, "BDT", Decimal("0.03"))  # 1 BDT = 0.03 SAR
    tx = services.add_transaction(s, user, wallet, "expense", Decimal("500"), currency="BDT")
    assert tx.base_amount == Decimal("15.00")
    # Changing the rate later must not change the old transaction.
    services.set_manual_rate(s, user, "BDT", Decimal("0.05"))
    s.refresh(tx)
    assert tx.base_amount == Decimal("15.00")


def test_user_isolation(db, user_wallet):
    s, user, wallet = user_wallet
    tx = services.add_transaction(s, user, wallet, "expense", Decimal("100"))
    other = services.get_or_create_user(s, 222)
    other.onboarded = True
    s.commit()
    services.seed_categories(s, other)
    assert services.get_transaction(s, other, tx.id) is None
    assert services.get_wallet(s, other, wallet.id) is None
    items, total = services.history(s, other)
    assert total == 0 and items == []
    assert services.soft_delete(s, other, tx.id) is None
    assert services.wallet_balance(s, wallet) == Decimal("900")


def test_idempotent_update_claim(db):
    s = db.session()
    assert services.claim_update(s, 424242) is True
    assert services.claim_update(s, 424242) is False
    assert services.claim_update(s, 424243) is True
    s.close()


def test_export_and_delete_all(user_wallet):
    s, user, wallet = user_wallet
    services.add_transaction(s, user, wallet, "expense", Decimal("25"), note="খাবার")
    csv_bytes = services.export_csv(s, user)
    text = csv_bytes.decode("utf-8-sig")
    assert "expense" in text and "25" in text
    services.delete_all_data(s, user)
    assert services.get_user(s, 111) is None
