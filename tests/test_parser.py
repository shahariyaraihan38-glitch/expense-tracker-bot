from decimal import Decimal

from app.money import parse_amount
from app.parser import parse_entry


def test_bangla_digits_and_taka():
    entry = parse_entry("আজ বাজারে ৫০০ টাকা খরচ")
    assert entry is not None
    assert entry.type == "expense"
    assert entry.amount == Decimal("500")
    assert entry.currency == "BDT"
    assert entry.category_key == "groceries"


def test_food_sar():
    entry = parse_entry("খাবার 25 SAR")
    assert entry.type == "expense"
    assert entry.amount == Decimal("25")
    assert entry.currency == "SAR"
    assert entry.category_key == "food"


def test_salary_income():
    entry = parse_entry("Salary 3000 SAR")
    assert entry.type == "income"
    assert entry.amount == Decimal("3000")
    assert entry.currency == "SAR"
    assert entry.category_key == "salary"


def test_received_usd():
    entry = parse_entry("Received 200 USD")
    assert entry.type == "income"
    assert entry.amount == Decimal("200")
    assert entry.currency == "USD"


def test_bangla_salary_riyal():
    entry = parse_entry("বেতন পেলাম ৩০০০ রিয়াল")
    assert entry.type == "income"
    assert entry.amount == Decimal("3000")
    assert entry.currency == "SAR"
    assert entry.category_key == "salary"


def test_transport_expense():
    entry = parse_entry("রিকশা ভাড়া 50 টাকা")
    assert entry.type == "expense"
    assert entry.currency == "BDT"


def test_bare_number_is_not_an_entry():
    assert parse_entry("500") is None
    assert parse_entry("হ্যালো") is None
    assert parse_entry("") is None


def test_parse_amount():
    assert parse_amount("৫০০") == Decimal("500")
    assert parse_amount("1,500.50") == Decimal("1500.50")
    assert parse_amount("abc") is None
    assert parse_amount("-5") is None
    assert parse_amount("0") is None
