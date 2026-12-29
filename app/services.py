"""Ledger logic. Every function is scoped to one user; money is Decimal."""
import csv
import io
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .i18n import DEFAULT_EXPENSE_CATEGORIES, DEFAULT_INCOME_CATEGORIES
from .models import Budget, Category, ExchangeRate, ProcessedUpdate, Transaction, User, Wallet
from .money import DEFAULT_USD_VALUE

ZERO = Decimal("0")


# ---------- users ----------
def get_or_create_user(session: Session, telegram_id: int) -> User:
    user = session.scalar(select(User).where(User.telegram_id == telegram_id))
    if user is None:
        user = User(telegram_id=telegram_id)
        session.add(user)
        session.commit()
    return user


def get_user(session: Session, telegram_id: int) -> User | None:
    return session.scalar(select(User).where(User.telegram_id == telegram_id))


def seed_categories(session: Session, user: User) -> None:
    existing = session.scalar(
        select(func.count(Category.id)).where(Category.user_id == user.id)
    )
    if existing:
        return
    for key, bn, en in DEFAULT_EXPENSE_CATEGORIES:
        session.add(Category(user_id=user.id, key=key, name_bn=bn, name_en=en, kind="expense"))
    for key, bn, en in DEFAULT_INCOME_CATEGORIES:
        session.add(Category(user_id=user.id, key=key, name_bn=bn, name_en=en, kind="income"))
    session.commit()


def list_categories(session: Session, user: User, kind: str) -> list[Category]:
    return list(session.scalars(
        select(Category).where(Category.user_id == user.id, Category.kind == kind)
        .order_by(Category.id)
    ))


def category_by_key(session: Session, user: User, key: str) -> Category | None:
    return session.scalar(
        select(Category).where(Category.user_id == user.id, Category.key == key)
    )


def add_custom_category(session: Session, user: User, name: str, kind: str) -> Category:
    cat = Category(
        user_id=user.id, key="custom", name_bn=name, name_en=name,
        kind=kind, is_custom=True,
    )
    session.add(cat)
    session.commit()
    return cat


# ---------- exchange rates ----------
def get_rate_to_base(session: Session, user: User, currency: str) -> Decimal:
    """1 unit of `currency` = ? units of user's base currency.

    User-set manual rate wins; otherwise an approximate built-in default.
    This is the single place a live provider (Frankfurter) will plug in later.
    """
    if currency == user.base_currency:
        return Decimal("1")
    row = session.scalar(
        select(ExchangeRate).where(
            ExchangeRate.user_id == user.id, ExchangeRate.currency == currency
        )
    )
    if row is not None:
        return Decimal(row.rate_to_base)
    cur_usd = DEFAULT_USD_VALUE.get(currency, Decimal("1"))
    base_usd = DEFAULT_USD_VALUE.get(user.base_currency, Decimal("1"))
    return cur_usd / base_usd


def set_manual_rate(session: Session, user: User, currency: str, rate: Decimal) -> None:
    row = session.scalar(
        select(ExchangeRate).where(
            ExchangeRate.user_id == user.id, ExchangeRate.currency == currency
        )
    )
    if row is None:
        session.add(ExchangeRate(user_id=user.id, currency=currency, rate_to_base=rate))
    else:
        row.rate_to_base = rate
    session.commit()


# ---------- wallets ----------
def create_wallet(session: Session, user: User, name: str, currency: str,
                  opening_balance: Decimal = ZERO, is_default: bool = False) -> Wallet:
    wallet = Wallet(
        user_id=user.id, name=name, currency=currency,
        opening_balance=opening_balance, is_default=is_default,
    )
    session.add(wallet)
    session.commit()
    return wallet


def list_wallets(session: Session, user: User) -> list[Wallet]:
    return list(session.scalars(
        select(Wallet).where(Wallet.user_id == user.id, Wallet.deleted_at.is_(None))
        .order_by(Wallet.id)
    ))


def get_wallet(session: Session, user: User, wallet_id: int) -> Wallet | None:
    return session.scalar(
        select(Wallet).where(Wallet.id == wallet_id, Wallet.user_id == user.id)
    )


def default_wallet(session: Session, user: User) -> Wallet | None:
    wallets = list_wallets(session, user)
    for w in wallets:
        if w.is_default:
            return w
    return wallets[0] if wallets else None


def wallet_balance(session: Session, wallet: Wallet) -> Decimal:
    """opening + income - expense - transfer_out + transfer_in + adjustment(signed)."""
    rows = session.execute(
        select(Transaction.type, func.coalesce(func.sum(Transaction.amount), 0))
        .where(
            Transaction.wallet_id == wallet.id,
            Transaction.user_id == wallet.user_id,
            Transaction.deleted_at.is_(None),
        )
        .group_by(Transaction.type)
    ).all()
    balance = Decimal(wallet.opening_balance)
    for tx_type, total in rows:
        total = Decimal(total)
        if tx_type in ("income", "transfer_in", "adjustment"):
            balance += total
        elif tx_type in ("expense", "transfer_out"):
            balance -= total
    return balance


def total_balance_base(session: Session, user: User) -> Decimal:
    total = ZERO
    for wallet in list_wallets(session, user):
        balance = wallet_balance(session, wallet)
        total += balance * get_rate_to_base(session, user, wallet.currency)
    return total


# ---------- transactions ----------
def add_transaction(session: Session, user: User, wallet: Wallet, tx_type: str,
                    amount: Decimal, currency: str | None = None,
                    category: Category | None = None, note: str = "",
                    occurred_at: datetime | None = None) -> Transaction:
    if wallet.user_id != user.id:
        raise ValueError("wallet does not belong to user")
    currency = currency or wallet.currency
    rate = get_rate_to_base(session, user, currency)
    tx = Transaction(
        user_id=user.id, wallet_id=wallet.id,
        category_id=category.id if category else None,
        type=tx_type, amount=amount, currency=currency,
        base_amount=amount * rate, exchange_rate=rate,
        note=note, occurred_at=occurred_at or datetime.now(timezone.utc),
    )
    session.add(tx)
    session.commit()
    return tx


def transfer(session: Session, user: User, from_wallet: Wallet, to_wallet: Wallet,
             amount: Decimal) -> tuple[Transaction, Transaction]:
    """Atomic wallet-to-wallet transfer. Never counts as income/expense."""
    if from_wallet.id == to_wallet.id:
        raise ValueError("same wallet")
    if from_wallet.user_id != user.id or to_wallet.user_id != user.id:
        raise ValueError("wallet does not belong to user")
    # Convert into the destination wallet's currency using rates via base.
    from_rate = get_rate_to_base(session, user, from_wallet.currency)
    to_rate = get_rate_to_base(session, user, to_wallet.currency)
    received = amount * from_rate / to_rate
    group = uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    out_tx = Transaction(
        user_id=user.id, wallet_id=from_wallet.id, type="transfer_out",
        amount=amount, currency=from_wallet.currency,
        base_amount=amount * from_rate, exchange_rate=from_rate,
        note=f"→ {to_wallet.name}", occurred_at=now, transfer_group=group,
    )
    in_tx = Transaction(
        user_id=user.id, wallet_id=to_wallet.id, type="transfer_in",
        amount=received, currency=to_wallet.currency,
        base_amount=received * to_rate, exchange_rate=to_rate,
        note=f"← {from_wallet.name}", occurred_at=now, transfer_group=group,
    )
    session.add_all([out_tx, in_tx])
    session.commit()
    return out_tx, in_tx


def adjust_wallet(session: Session, user: User, wallet: Wallet,
                  target_balance: Decimal) -> Transaction:
    diff = target_balance - wallet_balance(session, wallet)
    rate = get_rate_to_base(session, user, wallet.currency)
    tx = Transaction(
        user_id=user.id, wallet_id=wallet.id, type="adjustment",
        amount=diff, currency=wallet.currency,
        base_amount=diff * rate, exchange_rate=rate,
        note="balance adjustment", occurred_at=datetime.now(timezone.utc),
    )
    session.add(tx)
    session.commit()
    return tx


def get_transaction(session: Session, user: User, tx_id: int) -> Transaction | None:
    return session.scalar(
        select(Transaction).where(Transaction.id == tx_id, Transaction.user_id == user.id)
    )


def soft_delete(session: Session, user: User, tx_id: int) -> Transaction | None:
    tx = get_transaction(session, user, tx_id)
    if tx is None or tx.deleted_at is not None:
        return None
    now = datetime.now(timezone.utc)
    tx.deleted_at = now
    if tx.transfer_group:  # delete both legs of a transfer together
        others = session.scalars(
            select(Transaction).where(
                Transaction.transfer_group == tx.transfer_group,
                Transaction.user_id == user.id,
                Transaction.deleted_at.is_(None),
            )
        )
        for other in others:
            other.deleted_at = now
    session.commit()
    return tx


def restore(session: Session, user: User, tx_id: int) -> Transaction | None:
    tx = get_transaction(session, user, tx_id)
    if tx is None or tx.deleted_at is None:
        return None
    tx.deleted_at = None
    if tx.transfer_group:
        others = session.scalars(
            select(Transaction).where(
                Transaction.transfer_group == tx.transfer_group,
                Transaction.user_id == user.id,
            )
        )
        for other in others:
            other.deleted_at = None
    session.commit()
    return tx


def edit_amount(session: Session, user: User, tx_id: int, new_amount: Decimal) -> Transaction | None:
    tx = get_transaction(session, user, tx_id)
    if tx is None or tx.deleted_at is not None:
        return None
    tx.amount = new_amount
    tx.base_amount = new_amount * Decimal(tx.exchange_rate)  # frozen rate kept
    session.commit()
    return tx


def history(session: Session, user: User, page: int = 0, page_size: int = 10):
    stmt = (
        select(Transaction)
        .where(Transaction.user_id == user.id, Transaction.deleted_at.is_(None))
        .order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
    )
    total = session.scalar(
        select(func.count(Transaction.id)).where(
            Transaction.user_id == user.id, Transaction.deleted_at.is_(None)
        )
    )
    items = list(session.scalars(stmt.offset(page * page_size).limit(page_size)))
    return items, int(total or 0)


# ---------- periods & dashboard ----------
def _tz(user: User) -> ZoneInfo:
    try:
        return ZoneInfo(user.timezone)
    except Exception:
        return ZoneInfo("Asia/Riyadh")


def month_period(user: User, now_utc: datetime | None = None):
    """(start_utc, end_utc) of the budget month containing now, in user's timezone."""
    tz = _tz(user)
    now_local = (now_utc or datetime.now(timezone.utc)).astimezone(tz)
    start_day = min(max(user.month_start_day or 1, 1), 28)
    if now_local.day >= start_day:
        start_local = now_local.replace(day=start_day, hour=0, minute=0, second=0, microsecond=0)
    else:
        prev = now_local.replace(day=1) - timedelta(days=1)
        start_local = prev.replace(day=start_day, hour=0, minute=0, second=0, microsecond=0)
    if start_local.month == 12:
        end_local = start_local.replace(year=start_local.year + 1, month=1)
    else:
        end_local = start_local.replace(month=start_local.month + 1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def period_totals(session: Session, user: User, start_utc: datetime, end_utc: datetime):
    rows = session.execute(
        select(Transaction.type, func.coalesce(func.sum(Transaction.base_amount), 0))
        .where(
            Transaction.user_id == user.id,
            Transaction.deleted_at.is_(None),
            Transaction.type.in_(("income", "expense")),
            Transaction.occurred_at >= start_utc,
            Transaction.occurred_at < end_utc,
        )
        .group_by(Transaction.type)
    ).all()
    totals = {"income": ZERO, "expense": ZERO}
    for tx_type, total in rows:
        totals[tx_type] = Decimal(total)
    return totals


def dashboard(session: Session, user: User, now_utc: datetime | None = None) -> dict:
    tz = _tz(user)
    now = now_utc or datetime.now(timezone.utc)
    now_local = now.astimezone(tz)
    day_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = day_start - timedelta(days=day_start.weekday())
    month_start, month_end = month_period(user, now)
    recent, _ = history(session, user, page=0, page_size=5)
    return {
        "total_balance": total_balance_base(session, user),
        "today": period_totals(session, user, day_start.astimezone(timezone.utc),
                               (day_start + timedelta(days=1)).astimezone(timezone.utc)),
        "week": period_totals(session, user, week_start.astimezone(timezone.utc),
                              (week_start + timedelta(days=7)).astimezone(timezone.utc)),
        "month": period_totals(session, user, month_start, month_end),
        "recent": recent,
    }


# ---------- budget ----------
def set_budget(session: Session, user: User, amount: Decimal) -> Budget:
    budget = session.scalar(select(Budget).where(Budget.user_id == user.id))
    if budget is None:
        budget = Budget(user_id=user.id, monthly_amount=amount)
        session.add(budget)
    else:
        budget.monthly_amount = amount
    session.commit()
    return budget


def budget_status(session: Session, user: User, now_utc: datetime | None = None) -> dict | None:
    budget = session.scalar(select(Budget).where(Budget.user_id == user.id))
    if budget is None:
        return None
    start, end = month_period(user, now_utc)
    spent = period_totals(session, user, start, end)["expense"]
    limit = Decimal(budget.monthly_amount)
    percent = (spent / limit * 100) if limit > 0 else ZERO
    return {"limit": limit, "spent": spent, "left": limit - spent, "percent": percent}


def budget_warning_level(before_percent: Decimal, after_percent: Decimal) -> int | None:
    """Highest threshold (50/80/100) newly crossed, else None."""
    for level in (100, 80, 50):
        if before_percent < level <= after_percent:
            return level
    return None


# ---------- export / delete / idempotency ----------
def export_csv(session: Session, user: User) -> bytes:
    rows = session.scalars(
        select(Transaction)
        .where(Transaction.user_id == user.id, Transaction.deleted_at.is_(None))
        .order_by(Transaction.occurred_at)
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["date_utc", "type", "amount", "currency", "base_amount",
                     "base_currency", "category", "wallet", "note"])
    for tx in rows:
        writer.writerow([
            tx.occurred_at.isoformat() if tx.occurred_at else "",
            tx.type, str(tx.amount), tx.currency, str(tx.base_amount),
            user.base_currency,
            tx.category.name_en if tx.category else "",
            tx.wallet.name if tx.wallet else "",
            tx.note or "",
        ])
    return buf.getvalue().encode("utf-8-sig")


def delete_all_data(session: Session, user: User) -> None:
    for model in (Transaction, Budget, ExchangeRate, Category, Wallet):
        for row in session.scalars(select(model).where(model.user_id == user.id)):
            session.delete(row)
    session.delete(user)
    session.commit()


def claim_update(session: Session, update_id: int) -> bool:
    """True if this update is new (process it), False if already processed."""
    existing = session.get(ProcessedUpdate, update_id)
    if existing is not None:
        return False
    session.add(ProcessedUpdate(update_id=update_id))
    try:
        session.commit()
    except Exception:
        session.rollback()
        return False
    return True
