from decimal import Decimal, InvalidOperation

BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

CURRENCIES = ["SAR", "BDT", "USD", "EUR", "GBP", "AED", "INR", "PKR", "QAR", "KWD"]
# Decimal places per currency (KWD uses 3).
CURRENCY_DECIMALS = {c: 2 for c in CURRENCIES}
CURRENCY_DECIMALS["KWD"] = 3

# Approximate default rates: value of 1 unit in USD. Only a starting point —
# the user can override any rate in Settings, and the UI labels these approximate.
# A live provider (e.g. Frankfurter) can replace get_rate_to_base() later.
DEFAULT_USD_VALUE = {
    "USD": Decimal("1"),
    "EUR": Decimal("1.08"),
    "GBP": Decimal("1.27"),
    "SAR": Decimal("0.2666"),
    "AED": Decimal("0.2723"),
    "QAR": Decimal("0.2747"),
    "KWD": Decimal("3.25"),
    "BDT": Decimal("0.0085"),
    "INR": Decimal("0.012"),
    "PKR": Decimal("0.0036"),
}


def normalize_digits(text: str) -> str:
    return text.translate(BANGLA_DIGITS)


def parse_amount(text: str) -> Decimal | None:
    """Parse '৫০০', '1,500.50', '25' into Decimal. Returns None if invalid."""
    if text is None:
        return None
    cleaned = normalize_digits(str(text)).strip().replace(",", "").replace(" ", "")
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if value <= 0:
        return None
    return value


def format_money(amount: Decimal, currency: str) -> str:
    places = CURRENCY_DECIMALS.get(currency, 2)
    q = Decimal(1).scaleb(-places)
    value = Decimal(amount).quantize(q)
    return f"{value:,.{places}f} {currency}"
