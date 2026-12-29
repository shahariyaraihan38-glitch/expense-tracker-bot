import time
from decimal import Decimal

from aiogram import BaseMiddleware, Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    Update,
)

from . import services
from .db import Database
from .i18n import TIMEZONES, t
from .models import Transaction, User
from .money import CURRENCIES, format_money, parse_amount
from .parser import parse_entry

MENU_KEYS = [
    "menu_income", "menu_expense", "menu_balance", "menu_history",
    "menu_wallets", "menu_transfer", "menu_budget", "menu_settings", "menu_help",
]


def menu_labels(key: str) -> set[str]:
    return {t("bn", key), t("en", key)}


class Onboarding(StatesGroup):
    wallet_name = State()
    wallet_opening = State()


class AddTx(StatesGroup):
    amount = State()
    category = State()
    wallet = State()
    note = State()
    confirm = State()


class WalletFlow(StatesGroup):
    name = State()
    currency = State()
    opening = State()
    adjust_target = State()


class TransferFlow(StatesGroup):
    amount = State()
    confirm = State()


class SimpleInput(StatesGroup):
    budget_amount = State()
    month_start = State()
    rate_value = State()
    category_name = State()
    edit_amount = State()


class DedupeRateLimitMiddleware(BaseMiddleware):
    """Same Telegram update is never processed twice; basic per-user rate limit."""

    def __init__(self, db: Database, limit: int = 30, window: float = 60.0):
        self.db = db
        self.limit = limit
        self.window = window
        self.hits: dict[int, list[float]] = {}

    async def __call__(self, handler, event: Update, data):
        session = self.db.session()
        try:
            if not services.claim_update(session, event.update_id):
                return None
        finally:
            session.close()
        user_id = None
        if event.message and event.message.from_user:
            user_id = event.message.from_user.id
        elif event.callback_query and event.callback_query.from_user:
            user_id = event.callback_query.from_user.id
        if user_id is not None:
            now = time.monotonic()
            hits = [h for h in self.hits.get(user_id, []) if now - h < self.window]
            hits.append(now)
            self.hits[user_id] = hits
            if len(hits) > self.limit:
                if event.message:
                    await event.message.answer(t("bn", "rate_limited"))
                return None
        return await handler(event, data)


def main_menu(lang: str) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text=t(lang, "menu_income")), KeyboardButton(text=t(lang, "menu_expense"))],
        [KeyboardButton(text=t(lang, "menu_balance")), KeyboardButton(text=t(lang, "menu_history"))],
        [KeyboardButton(text=t(lang, "menu_wallets")), KeyboardButton(text=t(lang, "menu_transfer"))],
        [KeyboardButton(text=t(lang, "menu_budget")), KeyboardButton(text=t(lang, "menu_settings"))],
        [KeyboardButton(text=t(lang, "menu_help"))],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def inline(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=data) for label, data in row]
        for row in rows
    ])


def chunk(items, size=3):
    return [items[i:i + size] for i in range(0, len(items), size)]


def format_tx(tx: Transaction, lang: str) -> str:
    sign = {"income": "➕", "expense": "➖", "transfer_out": "🔄➖",
            "transfer_in": "🔄➕", "adjustment": "⚖️"}.get(tx.type, "•")
    cat = tx.category.label(lang) if tx.category else t(lang, tx.type if tx.type in
          ("income", "expense", "adjustment") else "transfer")
    date = tx.occurred_at.strftime("%d %b") if tx.occurred_at else ""
    note = f" — {tx.note}" if tx.note and tx.type in ("income", "expense") else ""
    return f"{sign} {format_money(Decimal(tx.amount), tx.currency)} · {cat} · {date}{note}"


def build_bot(token: str) -> Bot:
    return Bot(token=token)


def build_dispatcher(db: Database) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp["db"] = db
    dp.update.outer_middleware(DedupeRateLimitMiddleware(db))

    def session():
        return db.session()

    def current_user(s, telegram_id: int) -> User | None:
        user = services.get_user(s, telegram_id)
        return user if user and user.onboarded else None

    # ---------------- onboarding ----------------
    @dp.message(CommandStart())
    async def cmd_start(message: Message, state: FSMContext):
        await state.clear()
        s = session()
        try:
            user = services.get_or_create_user(s, message.from_user.id)
            if user.onboarded:
                await message.answer(t(user.language, "balance_title"),
                                     reply_markup=main_menu(user.language))
                return
            await message.answer(t("bn", "welcome"), reply_markup=inline([
                [("বাংলা", "ob_lang:bn"), ("English", "ob_lang:en")],
            ]))
        finally:
            s.close()

    @dp.callback_query(F.data.startswith("ob_lang:"))
    async def ob_lang(cb: CallbackQuery):
        lang = cb.data.split(":")[1]
        s = session()
        try:
            user = services.get_or_create_user(s, cb.from_user.id)
            user.language = lang
            s.commit()
            rows = chunk([(c, f"ob_cur:{c}") for c in CURRENCIES])
            await cb.message.answer(t(lang, "choose_currency"), reply_markup=inline(rows))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data.startswith("ob_cur:"))
    async def ob_cur(cb: CallbackQuery):
        currency = cb.data.split(":")[1]
        s = session()
        try:
            user = services.get_or_create_user(s, cb.from_user.id)
            user.base_currency = currency
            s.commit()
            rows = chunk([(tz, f"ob_tz:{tz}") for tz in TIMEZONES], 2)
            await cb.message.answer(t(user.language, "choose_timezone"),
                                    reply_markup=inline(rows))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data.startswith("ob_tz:"))
    async def ob_tz(cb: CallbackQuery, state: FSMContext):
        tz = cb.data.split(":", 1)[1]
        s = session()
        try:
            user = services.get_or_create_user(s, cb.from_user.id)
            user.timezone = tz
            s.commit()
            await state.set_state(Onboarding.wallet_name)
            await cb.message.answer(t(user.language, "wallet_name"))
        finally:
            s.close()
        await cb.answer()

    @dp.message(Onboarding.wallet_name)
    async def ob_wallet_name(message: Message, state: FSMContext):
        await state.update_data(wallet_name=message.text.strip()[:80] or "Cash")
        await state.set_state(Onboarding.wallet_opening)
        s = session()
        try:
            user = services.get_or_create_user(s, message.from_user.id)
            await message.answer(t(user.language, "wallet_opening"))
        finally:
            s.close()

    @dp.message(Onboarding.wallet_opening)
    async def ob_wallet_opening(message: Message, state: FSMContext):
        text = message.text.strip()
        opening = Decimal("0") if text in ("0", "০") else parse_amount(text)
        s = session()
        try:
            user = services.get_or_create_user(s, message.from_user.id)
            if opening is None:
                await message.answer(t(user.language, "invalid_amount"))
                return
            data = await state.get_data()
            services.seed_categories(s, user)
            if not services.list_wallets(s, user):
                services.create_wallet(s, user, data.get("wallet_name", "Cash"),
                                       user.base_currency, opening, is_default=True)
            user.onboarded = True
            s.commit()
            await state.clear()
            await message.answer(t(user.language, "onboard_done"),
                                 reply_markup=main_menu(user.language))
        finally:
            s.close()

    # ---------------- common ----------------
    @dp.message(Command("cancel"))
    async def cmd_cancel(message: Message, state: FSMContext):
        await state.clear()
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            lang = user.language if user else "bn"
            await message.answer(t(lang, "cancelled"),
                                 reply_markup=main_menu(lang) if user else None)
        finally:
            s.close()

    @dp.message(Command("help"))
    @dp.message(F.text.in_(menu_labels("menu_help")))
    async def cmd_help(message: Message):
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            lang = user.language if user else "bn"
            await message.answer(t(lang, "help"),
                                 reply_markup=main_menu(lang) if user else None)
        finally:
            s.close()

    @dp.callback_query(F.data == "cancel")
    async def cb_cancel(cb: CallbackQuery, state: FSMContext):
        await state.clear()
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            lang = user.language if user else "bn"
            await cb.message.answer(t(lang, "cancelled"))
        finally:
            s.close()
        await cb.answer()

    # ---------------- dashboard ----------------
    @dp.message(Command("balance"))
    @dp.message(F.text.in_(menu_labels("menu_balance")))
    async def show_balance(message: Message):
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if not user:
                await message.answer(t("bn", "not_onboarded"))
                return
            lang, base = user.language, user.base_currency
            data = services.dashboard(s, user)
            lines = [t(lang, "balance_title"),
                     f"{t(lang, 'total_balance')}: {format_money(data['total_balance'], base)}", ""]
            for wallet in services.list_wallets(s, user):
                lines.append(f"👛 {wallet.name}: "
                             f"{format_money(services.wallet_balance(s, wallet), wallet.currency)}")
            lines.append("")
            for key in ("today", "week", "month"):
                totals = data[key]
                lines.append(
                    f"{t(lang, key)}: ➕ {format_money(totals['income'], base)} · "
                    f"➖ {format_money(totals['expense'], base)}")
            lines.append("")
            lines.append(t(lang, "recent") + ":")
            if data["recent"]:
                lines += [format_tx(tx, lang) for tx in data["recent"]]
            else:
                lines.append(t(lang, "no_tx"))
            status = services.budget_status(s, user)
            if status:
                lines.append("")
                lines.append(f"🎯 {t(lang, 'budget_used')}: "
                             f"{format_money(status['spent'], base)} / "
                             f"{format_money(status['limit'], base)} "
                             f"({status['percent']:.0f}%)")
            await message.answer("\n".join(lines), reply_markup=main_menu(lang))
        finally:
            s.close()

    # ---------------- guided add income/expense ----------------
    async def start_add(message: Message, state: FSMContext, tx_type: str):
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if not user:
                await message.answer(t("bn", "not_onboarded"))
                return
            await state.clear()
            await state.update_data(tx_type=tx_type)
            await state.set_state(AddTx.amount)
            await message.answer(t(user.language, "ask_amount"))
        finally:
            s.close()

    @dp.message(F.text.in_(menu_labels("menu_income")))
    async def add_income(message: Message, state: FSMContext):
        await start_add(message, state, "income")

    @dp.message(F.text.in_(menu_labels("menu_expense")))
    async def add_expense(message: Message, state: FSMContext):
        await start_add(message, state, "expense")

    @dp.message(AddTx.amount)
    async def add_amount(message: Message, state: FSMContext):
        amount = parse_amount(message.text)
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if amount is None:
                await message.answer(t(user.language, "invalid_amount"))
                return
            data = await state.get_data()
            await state.update_data(amount=str(amount), currency=user.base_currency)
            cats = services.list_categories(s, user, data["tx_type"])
            rows = chunk([(c.label(user.language), f"cat:{c.id}") for c in cats], 3)
            rows.append([(t(user.language, "cancel"), "cancel")])
            await state.set_state(AddTx.category)
            await message.answer(t(user.language, "ask_category"), reply_markup=inline(rows))
        finally:
            s.close()

    @dp.callback_query(AddTx.category, F.data.startswith("cat:"))
    async def add_category(cb: CallbackQuery, state: FSMContext):
        category_id = int(cb.data.split(":")[1])
        await state.update_data(category_id=category_id)
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            wallets = services.list_wallets(s, user)
            if len(wallets) == 1:
                await state.update_data(wallet_id=wallets[0].id)
                await state.set_state(AddTx.note)
                await cb.message.answer(t(user.language, "ask_note"), reply_markup=inline([
                    [(t(user.language, "skip"), "skip_note")]]))
            else:
                rows = [[(f"{w.name} ({w.currency})", f"wal:{w.id}")] for w in wallets]
                await state.set_state(AddTx.wallet)
                await cb.message.answer(t(user.language, "ask_wallet"), reply_markup=inline(rows))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(AddTx.wallet, F.data.startswith("wal:"))
    async def add_wallet(cb: CallbackQuery, state: FSMContext):
        await state.update_data(wallet_id=int(cb.data.split(":")[1]))
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await state.set_state(AddTx.note)
            await cb.message.answer(t(user.language, "ask_note"), reply_markup=inline([
                [(t(user.language, "skip"), "skip_note")]]))
        finally:
            s.close()
        await cb.answer()

    async def show_confirm(target_message: Message, state: FSMContext, user: User, s):
        data = await state.get_data()
        lang = user.language
        wallet = services.get_wallet(s, user, data["wallet_id"])
        category = None
        if data.get("category_id"):
            category = next((c for c in services.list_categories(s, user, data["tx_type"])
                             if c.id == data["category_id"]), None)
        lines = [
            t(lang, "confirm_entry"),
            f"{t(lang, 'type_label')}: {t(lang, data['tx_type'])}",
            f"{t(lang, 'amount_label')}: "
            f"{format_money(Decimal(data['amount']), data.get('currency', user.base_currency))}",
            f"{t(lang, 'category_label')}: {category.label(lang) if category else '-'}",
            f"{t(lang, 'wallet_label')}: {wallet.name if wallet else '-'}",
        ]
        if data.get("note"):
            lines.append(f"{t(lang, 'note_label')}: {data['note']}")
        await state.set_state(AddTx.confirm)
        await target_message.answer("\n".join(lines), reply_markup=inline([
            [(t(lang, "confirm"), "confirm_save"), (t(lang, "cancel"), "cancel")]]))

    @dp.callback_query(AddTx.note, F.data == "skip_note")
    async def add_note_skip(cb: CallbackQuery, state: FSMContext):
        await state.update_data(note="")
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await show_confirm(cb.message, state, user, s)
        finally:
            s.close()
        await cb.answer()

    @dp.message(AddTx.note)
    async def add_note(message: Message, state: FSMContext):
        await state.update_data(note=message.text.strip()[:200])
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            await show_confirm(message, state, user, s)
        finally:
            s.close()

    @dp.callback_query(AddTx.confirm, F.data == "confirm_save")
    async def confirm_save(cb: CallbackQuery, state: FSMContext):
        data = await state.get_data()
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            lang = user.language
            wallet = services.get_wallet(s, user, data["wallet_id"])
            category = None
            if data.get("category_id"):
                category = next((c for c in services.list_categories(s, user, data["tx_type"])
                                 if c.id == data["category_id"]), None)
            before = services.budget_status(s, user)
            tx = services.add_transaction(
                s, user, wallet, data["tx_type"], Decimal(data["amount"]),
                currency=data.get("currency"), category=category,
                note=data.get("note", ""),
            )
            await state.clear()
            text = f"{t(lang, 'saved')}\n{format_tx(tx, lang)}"
            if data["tx_type"] == "expense" and before:
                after = services.budget_status(s, user)
                level = services.budget_warning_level(before["percent"], after["percent"])
                if level:
                    text += "\n" + t(lang, f"budget_warn_{level}")
            await cb.message.answer(text, reply_markup=main_menu(lang))
        finally:
            s.close()
        await cb.answer()

    # ---------------- history ----------------
    async def send_history(message: Message, user: User, s, page: int):
        lang = user.language
        items, total = services.history(s, user, page=page, page_size=5)
        if not items:
            await message.answer(t(lang, "no_tx"), reply_markup=main_menu(lang))
            return
        lines = [t(lang, "history_title")] + [format_tx(tx, lang) for tx in items]
        rows = []
        for tx in items:
            rows.append([
                (f"🗑 #{tx.id}", f"del:{tx.id}"),
                (f"✏️ #{tx.id}", f"edit:{tx.id}"),
            ])
        nav = []
        if page > 0:
            nav.append((t(lang, "prev"), f"hist:{page - 1}"))
        if (page + 1) * 5 < total:
            nav.append((t(lang, "next"), f"hist:{page + 1}"))
        if nav:
            rows.append(nav)
        await message.answer("\n".join(lines), reply_markup=inline(rows))

    @dp.message(F.text.in_(menu_labels("menu_history")))
    async def show_history(message: Message):
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if not user:
                await message.answer(t("bn", "not_onboarded"))
                return
            await send_history(message, user, s, 0)
        finally:
            s.close()

    @dp.callback_query(F.data.startswith("hist:"))
    async def history_page(cb: CallbackQuery):
        page = int(cb.data.split(":")[1])
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await send_history(cb.message, user, s, page)
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data.startswith("del:"))
    async def delete_tx(cb: CallbackQuery):
        tx_id = int(cb.data.split(":")[1])
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            tx = services.soft_delete(s, user, tx_id)
            lang = user.language
            if tx:
                await cb.message.answer(
                    f"{t(lang, 'deleted')}\n{format_tx(tx, lang)}",
                    reply_markup=inline([[(t(lang, "undo"), f"undo:{tx_id}")]]))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data.startswith("undo:"))
    async def undo_tx(cb: CallbackQuery):
        tx_id = int(cb.data.split(":")[1])
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            services.restore(s, user, tx_id)
            await cb.message.answer(t(user.language, "restored"))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data.startswith("edit:"))
    async def edit_tx(cb: CallbackQuery, state: FSMContext):
        await state.update_data(edit_tx_id=int(cb.data.split(":")[1]))
        await state.set_state(SimpleInput.edit_amount)
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await cb.message.answer(t(user.language, "ask_new_amount"))
        finally:
            s.close()
        await cb.answer()

    @dp.message(SimpleInput.edit_amount)
    async def edit_amount(message: Message, state: FSMContext):
        amount = parse_amount(message.text)
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if amount is None:
                await message.answer(t(user.language, "invalid_amount"))
                return
            data = await state.get_data()
            tx = services.edit_amount(s, user, data["edit_tx_id"], amount)
            await state.clear()
            await message.answer(f"{t(user.language, 'edited')}\n{format_tx(tx, user.language)}")
        finally:
            s.close()

    # ---------------- wallets ----------------
    @dp.message(F.text.in_(menu_labels("menu_wallets")))
    async def show_wallets(message: Message):
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if not user:
                await message.answer(t("bn", "not_onboarded"))
                return
            lang = user.language
            lines = [t(lang, "wallets_title")]
            rows = []
            for w in services.list_wallets(s, user):
                lines.append(f"👛 {w.name}: "
                             f"{format_money(services.wallet_balance(s, w), w.currency)}")
                rows.append([(f"{t(lang, 'adjust')} · {w.name}", f"wal_adj:{w.id}")])
            rows.append([(t(lang, "new_wallet"), "wal_new")])
            await message.answer("\n".join(lines), reply_markup=inline(rows))
        finally:
            s.close()

    @dp.callback_query(F.data == "wal_new")
    async def wallet_new(cb: CallbackQuery, state: FSMContext):
        await state.set_state(WalletFlow.name)
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await cb.message.answer(t(user.language, "wallet_name"))
        finally:
            s.close()
        await cb.answer()

    @dp.message(WalletFlow.name)
    async def wallet_name(message: Message, state: FSMContext):
        await state.update_data(wallet_name=message.text.strip()[:80] or "Wallet")
        await state.set_state(WalletFlow.currency)
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            rows = chunk([(c, f"wal_cur:{c}") for c in CURRENCIES])
            await message.answer(t(user.language, "choose_currency"), reply_markup=inline(rows))
        finally:
            s.close()

    @dp.callback_query(WalletFlow.currency, F.data.startswith("wal_cur:"))
    async def wallet_currency(cb: CallbackQuery, state: FSMContext):
        await state.update_data(wallet_currency=cb.data.split(":")[1])
        await state.set_state(WalletFlow.opening)
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await cb.message.answer(t(user.language, "wallet_opening"))
        finally:
            s.close()
        await cb.answer()

    @dp.message(WalletFlow.opening)
    async def wallet_opening(message: Message, state: FSMContext):
        text = message.text.strip()
        opening = Decimal("0") if text in ("0", "০") else parse_amount(text)
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if opening is None:
                await message.answer(t(user.language, "invalid_amount"))
                return
            data = await state.get_data()
            wallet = services.create_wallet(
                s, user, data["wallet_name"], data["wallet_currency"], opening)
            await state.clear()
            await message.answer(
                f"{t(user.language, 'saved')}\n👛 {wallet.name}: "
                f"{format_money(opening, wallet.currency)}",
                reply_markup=main_menu(user.language))
        finally:
            s.close()

    @dp.callback_query(F.data.startswith("wal_adj:"))
    async def wallet_adjust(cb: CallbackQuery, state: FSMContext):
        await state.update_data(adjust_wallet_id=int(cb.data.split(":")[1]))
        await state.set_state(WalletFlow.adjust_target)
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await cb.message.answer(t(user.language, "ask_adjust_target"))
        finally:
            s.close()
        await cb.answer()

    @dp.message(WalletFlow.adjust_target)
    async def wallet_adjust_target(message: Message, state: FSMContext):
        text = message.text.strip()
        target = Decimal("0") if text in ("0", "০") else parse_amount(text)
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if target is None:
                await message.answer(t(user.language, "invalid_amount"))
                return
            data = await state.get_data()
            wallet = services.get_wallet(s, user, data["adjust_wallet_id"])
            services.adjust_wallet(s, user, wallet, target)
            await state.clear()
            await message.answer(
                f"{t(user.language, 'adjusted')}\n👛 {wallet.name}: "
                f"{format_money(services.wallet_balance(s, wallet), wallet.currency)}")
        finally:
            s.close()

    # ---------------- transfer ----------------
    @dp.message(F.text.in_(menu_labels("menu_transfer")))
    async def transfer_start(message: Message, state: FSMContext):
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if not user:
                await message.answer(t("bn", "not_onboarded"))
                return
            wallets = services.list_wallets(s, user)
            if len(wallets) < 2:
                await message.answer(t(user.language, "need_two_wallets"))
                return
            await state.clear()
            rows = [[(f"{w.name} ({w.currency})", f"tr_from:{w.id}")] for w in wallets]
            await message.answer(t(user.language, "transfer_from"), reply_markup=inline(rows))
        finally:
            s.close()

    @dp.callback_query(F.data.startswith("tr_from:"))
    async def transfer_from(cb: CallbackQuery, state: FSMContext):
        from_id = int(cb.data.split(":")[1])
        await state.update_data(from_wallet_id=from_id)
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            rows = [[(f"{w.name} ({w.currency})", f"tr_to:{w.id}")]
                    for w in services.list_wallets(s, user) if w.id != from_id]
            await cb.message.answer(t(user.language, "transfer_to"), reply_markup=inline(rows))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data.startswith("tr_to:"))
    async def transfer_to(cb: CallbackQuery, state: FSMContext):
        await state.update_data(to_wallet_id=int(cb.data.split(":")[1]))
        await state.set_state(TransferFlow.amount)
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await cb.message.answer(t(user.language, "ask_amount"))
        finally:
            s.close()
        await cb.answer()

    @dp.message(TransferFlow.amount)
    async def transfer_amount(message: Message, state: FSMContext):
        amount = parse_amount(message.text)
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if amount is None:
                await message.answer(t(user.language, "invalid_amount"))
                return
            data = await state.get_data()
            from_w = services.get_wallet(s, user, data["from_wallet_id"])
            to_w = services.get_wallet(s, user, data["to_wallet_id"])
            await state.update_data(transfer_amount=str(amount))
            await state.set_state(TransferFlow.confirm)
            await message.answer(
                f"{t(user.language, 'confirm_entry')}\n"
                f"🔄 {format_money(amount, from_w.currency)} · {from_w.name} → {to_w.name}",
                reply_markup=inline([[(t(user.language, "confirm"), "tr_confirm"),
                                      (t(user.language, "cancel"), "cancel")]]))
        finally:
            s.close()

    @dp.callback_query(TransferFlow.confirm, F.data == "tr_confirm")
    async def transfer_confirm(cb: CallbackQuery, state: FSMContext):
        data = await state.get_data()
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            from_w = services.get_wallet(s, user, data["from_wallet_id"])
            to_w = services.get_wallet(s, user, data["to_wallet_id"])
            services.transfer(s, user, from_w, to_w, Decimal(data["transfer_amount"]))
            await state.clear()
            await cb.message.answer(t(user.language, "transfer_done"),
                                    reply_markup=main_menu(user.language))
        finally:
            s.close()
        await cb.answer()

    # ---------------- budget ----------------
    @dp.message(F.text.in_(menu_labels("menu_budget")))
    async def show_budget(message: Message):
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if not user:
                await message.answer(t("bn", "not_onboarded"))
                return
            lang, base = user.language, user.base_currency
            status = services.budget_status(s, user)
            if status is None:
                text = f"{t(lang, 'budget_title')}\n{t(lang, 'budget_none')}"
            else:
                text = (
                    f"{t(lang, 'budget_title')}\n"
                    f"{t(lang, 'budget_used')}: {format_money(status['spent'], base)} / "
                    f"{format_money(status['limit'], base)} ({status['percent']:.0f}%)\n"
                    f"{t(lang, 'budget_left')}: {format_money(status['left'], base)}"
                )
            await message.answer(text, reply_markup=inline([
                [(t(lang, "budget_set"), "budget_set")]]))
        finally:
            s.close()

    @dp.callback_query(F.data == "budget_set")
    async def budget_set(cb: CallbackQuery, state: FSMContext):
        await state.set_state(SimpleInput.budget_amount)
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await cb.message.answer(t(user.language, "ask_budget"))
        finally:
            s.close()
        await cb.answer()

    @dp.message(SimpleInput.budget_amount)
    async def budget_amount(message: Message, state: FSMContext):
        amount = parse_amount(message.text)
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if amount is None:
                await message.answer(t(user.language, "invalid_amount"))
                return
            services.set_budget(s, user, amount)
            await state.clear()
            await message.answer(t(user.language, "budget_saved"))
        finally:
            s.close()

    # ---------------- settings ----------------
    @dp.message(F.text.in_(menu_labels("menu_settings")))
    async def show_settings(message: Message):
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if not user:
                await message.answer(t("bn", "not_onboarded"))
                return
            lang = user.language
            rows = [
                [(t(lang, "set_language"), "set_lang")],
                [(t(lang, "set_currency"), "set_cur")],
                [(t(lang, "set_timezone"), "set_tz")],
                [(t(lang, "set_month_start"), "set_month")],
                [(t(lang, "set_rate"), "set_rate")],
                [(t(lang, "add_category"), "add_cat")],
                [(t(lang, "export"), "export")],
                [(t(lang, "delete_all"), "del_all")],
            ]
            text = (f"{t(lang, 'settings_title')}\n"
                    f"{user.base_currency} · {user.timezone} · "
                    f"{t(lang, 'set_month_start')}: {user.month_start_day}\n"
                    f"{t(lang, 'approx_note')}")
            await message.answer(text, reply_markup=inline(rows))
        finally:
            s.close()

    @dp.callback_query(F.data == "set_lang")
    async def set_lang(cb: CallbackQuery):
        await cb.message.answer("বাংলা / English", reply_markup=inline([
            [("বাংলা", "slang:bn"), ("English", "slang:en")]]))
        await cb.answer()

    @dp.callback_query(F.data.startswith("slang:"))
    async def set_lang_value(cb: CallbackQuery):
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            user.language = cb.data.split(":")[1]
            s.commit()
            await cb.message.answer(t(user.language, "saved"),
                                    reply_markup=main_menu(user.language))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data == "set_cur")
    async def set_cur(cb: CallbackQuery):
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            rows = chunk([(c, f"scur:{c}") for c in CURRENCIES])
            await cb.message.answer(t(user.language, "choose_currency"),
                                    reply_markup=inline(rows))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data.startswith("scur:"))
    async def set_cur_value(cb: CallbackQuery):
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            user.base_currency = cb.data.split(":")[1]
            s.commit()
            await cb.message.answer(t(user.language, "saved"))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data == "set_tz")
    async def set_tz(cb: CallbackQuery):
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            rows = chunk([(tz, f"stz:{tz}") for tz in TIMEZONES], 2)
            await cb.message.answer(t(user.language, "choose_timezone"),
                                    reply_markup=inline(rows))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data.startswith("stz:"))
    async def set_tz_value(cb: CallbackQuery):
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            user.timezone = cb.data.split(":", 1)[1]
            s.commit()
            await cb.message.answer(t(user.language, "saved"))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data == "set_month")
    async def set_month(cb: CallbackQuery, state: FSMContext):
        await state.set_state(SimpleInput.month_start)
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await cb.message.answer(t(user.language, "ask_month_start"))
        finally:
            s.close()
        await cb.answer()

    @dp.message(SimpleInput.month_start)
    async def month_start_value(message: Message, state: FSMContext):
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            try:
                day = int(message.text.strip().translate(
                    str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")))
            except ValueError:
                day = 0
            if not 1 <= day <= 28:
                await message.answer(t(user.language, "invalid_amount"))
                return
            user.month_start_day = day
            s.commit()
            await state.clear()
            await message.answer(t(user.language, "saved"))
        finally:
            s.close()

    @dp.callback_query(F.data == "set_rate")
    async def set_rate(cb: CallbackQuery):
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            rows = chunk([(c, f"rate_cur:{c}") for c in CURRENCIES
                          if c != user.base_currency])
            await cb.message.answer(t(user.language, "ask_rate_currency"),
                                    reply_markup=inline(rows))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data.startswith("rate_cur:"))
    async def set_rate_currency(cb: CallbackQuery, state: FSMContext):
        currency = cb.data.split(":")[1]
        await state.update_data(rate_currency=currency)
        await state.set_state(SimpleInput.rate_value)
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await cb.message.answer(
                t(user.language, "ask_rate_value", cur=currency, base=user.base_currency))
        finally:
            s.close()
        await cb.answer()

    @dp.message(SimpleInput.rate_value)
    async def rate_value(message: Message, state: FSMContext):
        rate = parse_amount(message.text)
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if rate is None:
                await message.answer(t(user.language, "invalid_amount"))
                return
            data = await state.get_data()
            services.set_manual_rate(s, user, data["rate_currency"], rate)
            await state.clear()
            await message.answer(t(user.language, "rate_saved"))
        finally:
            s.close()

    @dp.callback_query(F.data == "add_cat")
    async def add_cat(cb: CallbackQuery):
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await cb.message.answer(t(user.language, "ask_category_kind"), reply_markup=inline([
                [(t(user.language, "expense"), "cat_kind:expense"),
                 (t(user.language, "income"), "cat_kind:income")]]))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data.startswith("cat_kind:"))
    async def add_cat_kind(cb: CallbackQuery, state: FSMContext):
        await state.update_data(new_category_kind=cb.data.split(":")[1])
        await state.set_state(SimpleInput.category_name)
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await cb.message.answer(t(user.language, "ask_category_name"))
        finally:
            s.close()
        await cb.answer()

    @dp.message(SimpleInput.category_name)
    async def add_cat_name(message: Message, state: FSMContext):
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            data = await state.get_data()
            services.add_custom_category(
                s, user, message.text.strip()[:80], data["new_category_kind"])
            await state.clear()
            await message.answer(t(user.language, "category_saved"))
        finally:
            s.close()

    @dp.callback_query(F.data == "export")
    async def export_data(cb: CallbackQuery):
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            data = services.export_csv(s, user)
            await cb.message.answer_document(
                BufferedInputFile(data, filename="expense-tracker-export.csv"))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data == "del_all")
    async def delete_all_ask(cb: CallbackQuery):
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            await cb.message.answer(t(user.language, "delete_confirm"), reply_markup=inline([
                [(t(user.language, "delete_yes"), "del_all_yes"),
                 (t(user.language, "cancel"), "cancel")]]))
        finally:
            s.close()
        await cb.answer()

    @dp.callback_query(F.data == "del_all_yes")
    async def delete_all_yes(cb: CallbackQuery, state: FSMContext):
        s = session()
        try:
            user = current_user(s, cb.from_user.id)
            lang = user.language
            services.delete_all_data(s, user)
            await state.clear()
            await cb.message.answer(t(lang, "deleted_all"))
        finally:
            s.close()
        await cb.answer()

    # ---------------- natural language / fallback ----------------
    @dp.message(F.text)
    async def natural_language(message: Message, state: FSMContext):
        s = session()
        try:
            user = current_user(s, message.from_user.id)
            if not user:
                await message.answer(t("bn", "not_onboarded"))
                return
            parsed = parse_entry(message.text)
            if parsed is None:
                await message.answer(t(user.language, "unknown"),
                                     reply_markup=main_menu(user.language))
                return
            wallet = services.default_wallet(s, user)
            category = services.category_by_key(s, user, parsed.category_key)
            await state.clear()
            await state.update_data(
                tx_type=parsed.type, amount=str(parsed.amount),
                currency=parsed.currency or user.base_currency,
                category_id=category.id if category else None,
                wallet_id=wallet.id, note=parsed.note,
            )
            await show_confirm(message, state, user, s)
        finally:
            s.close()

    @dp.errors()
    async def on_error(event, **kwargs):
        return True  # never crash the bot on a single bad update

    return dp
