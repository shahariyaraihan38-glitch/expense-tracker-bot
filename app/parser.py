"""Rule-based natural-language entry parser (Bangla + English).

Examples it understands:
  আজ বাজারে ৫০০ টাকা খরচ   -> expense 500 BDT, groceries
  খাবার 25 SAR              -> expense 25 SAR, food
  Salary 3000 SAR           -> income 3000 SAR, salary
  Received 200 USD          -> income 200 USD, other_income
The bot always shows a confirmation before saving a parsed entry.
"""
import re
from dataclasses import dataclass
from decimal import Decimal

from .money import normalize_digits

CURRENCY_WORDS = [
    ("BDT", ["টাকা", "taka", "bdt", "৳"]),
    ("SAR", ["রিয়াল", "রিয়াল", "riyal", "sar", "sr"]),
    ("USD", ["ডলার", "dollar", "usd", "$"]),
    ("EUR", ["ইউরো", "euro", "eur", "€"]),
    ("GBP", ["পাউন্ড", "pound", "gbp", "£"]),
    ("AED", ["দিরহাম", "dirham", "aed"]),
    ("INR", ["রুপি", "rupee", "inr"]),
    ("PKR", ["pkr"]),
    ("QAR", ["qar"]),
    ("KWD", ["দিনার", "dinar", "kwd"]),
]

INCOME_KEYWORDS = [
    "বেতন", "salary", "পেলাম", "পেয়েছি", "পেয়েছি", "received", "income", "আয়",
    "bonus", "বোনাস", "উপহার", "gift", "freelance", "ফ্রিল্যান্স", "ব্যবসা", "business",
]
EXPENSE_KEYWORDS = [
    "খরচ", "spent", "spend", "কিনলাম", "bought", "দিলাম", "paid", "pay",
    "খেলাম", "গেল", "লাগল", "expense",
]

CATEGORY_KEYWORDS = [
    ("salary", ["বেতন", "salary"]),
    ("freelance", ["freelance", "ফ্রিল্যান্স"]),
    ("business", ["ব্যবসা", "business"]),
    ("gift", ["উপহার", "gift"]),
    ("groceries", ["বাজার", "groceries", "grocery", "সবজি", "মাছ", "চাল"]),
    ("food", ["খাবার", "food", "খেলাম", "রেস্টুরেন্ট", "restaurant", "চা", "কফি", "coffee", "নাস্তা", "lunch", "dinner"]),
    ("transport", ["যাতায়াত", "transport", "রিকশা", "বাস", "bus", "ট্যাক্সি", "taxi", "uber", "পেট্রোল", "fuel", "ভাড়া গাড়ি"]),
    ("rent", ["বাসা ভাড়া", "rent", "রুম ভাড়া"]),
    ("bills", ["বিল", "bill", "বিদ্যুৎ", "electricity", "ইন্টারনেট", "internet", "মোবাইল রিচার্জ", "recharge"]),
    ("medical", ["ওষুধ", "medicine", "ডাক্তার", "doctor", "medical", "হাসপাতাল"]),
    ("shopping", ["কেনাকাটা", "shopping", "জামা", "কাপড়", "shoes", "জুতা"]),
    ("family", ["পরিবার", "family", "বাড়িতে পাঠালাম", "বাড়ি পাঠালাম", "মাকে", "বাবাকে"]),
    ("education", ["পড়াশোনা", "education", "বই", "book", "কোর্স", "course", "স্কুল"]),
    ("travel", ["ভ্রমণ", "travel", "টিকিট", "ticket", "হোটেল", "hotel"]),
]

AMOUNT_RE = re.compile(r"\d+(?:[.,]\d+)?")


@dataclass
class ParsedEntry:
    type: str  # income | expense
    amount: Decimal
    currency: str | None
    category_key: str
    note: str


def parse_entry(text: str) -> ParsedEntry | None:
    if not text:
        return None
    original = text.strip()
    normalized = normalize_digits(original)
    lower = normalized.lower()

    match = AMOUNT_RE.search(normalized.replace(",", ""))
    if not match:
        return None
    try:
        amount = Decimal(match.group(0))
    except Exception:
        return None
    if amount <= 0:
        return None

    currency = None
    for code, words in CURRENCY_WORDS:
        if any(w in lower for w in words):
            currency = code
            break

    category_key = None
    for key, words in CATEGORY_KEYWORDS:
        if any(w in lower for w in words):
            category_key = key
            break

    is_income = any(w in lower for w in INCOME_KEYWORDS)
    is_expense = any(w in lower for w in EXPENSE_KEYWORDS)
    income_categories = {"salary", "freelance", "business", "gift"}

    if is_income and not is_expense:
        entry_type = "income"
    elif category_key in income_categories:
        entry_type = "income"
    elif is_expense or category_key is not None:
        entry_type = "expense"
    elif currency is not None:
        entry_type = "expense"
    else:
        return None  # just a bare number with no context — not an entry

    if category_key is None:
        category_key = "other_income" if entry_type == "income" else "other_expense"
    if entry_type == "income" and category_key not in income_categories:
        category_key = "other_income"
    if entry_type == "expense" and category_key in income_categories:
        category_key = "other_expense"

    return ParsedEntry(
        type=entry_type, amount=amount, currency=currency,
        category_key=category_key, note=original,
    )
