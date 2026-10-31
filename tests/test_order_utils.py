"""ระยะ 2: วันหมดอายุ การตรวจข้อมูล และรูปแบบวันที่"""

from datetime import date, datetime, timedelta, timezone

import pytest

from order_utils import (
    MAX_DAYS,
    MAX_REMAINING_DAYS,
    calculate_expiry,
    format_date,
    format_datetime,
    format_price,
    now_bangkok,
    parse_user_id,
    validate_image_url,
    validate_order_form,
)

VALID = dict(
    product_name="Discord Nitro",
    package_days="30",
    price="150",
    customer_id="123456789012345678",
    remaining_days="10",
)


# --- วันหมดอายุ --------------------------------------------------------------

def test_spec_example_23_oct_plus_10_days_is_1_nov():
    assert calculate_expiry(10, date(2026, 10, 23)) == date(2026, 11, 1)


def test_one_remaining_day_expires_today():
    assert calculate_expiry(1, date(2026, 10, 23)) == date(2026, 10, 23)


@pytest.mark.parametrize("today, days, expected", [
    (date(2026, 12, 25), 10, date(2027, 1, 3)),   # ข้ามปี
    (date(2028, 2, 28), 2, date(2028, 2, 29)),    # ปีอธิกสุรทิน
    (date(2027, 2, 28), 2, date(2027, 3, 1)),     # ปีปกติ
    (date(2026, 1, 31), 30, date(2026, 3, 1)),
])
def test_expiry_across_month_and_year(today, days, expected):
    assert calculate_expiry(days, today) == expected


def test_max_days_does_not_overflow():
    assert calculate_expiry(MAX_DAYS, date(2026, 10, 23)).year > 2026


@pytest.mark.parametrize("days", [0, -1])
def test_expiry_rejects_less_than_one(days):
    with pytest.raises(ValueError):
        calculate_expiry(days, date(2026, 10, 23))


def test_now_is_bangkok_utc_plus_7():
    assert now_bangkok().utcoffset() == timedelta(hours=7)


def test_bangkok_date_differs_from_utc_near_midnight():
    # 20:00 UTC วันที่ 23 คือ 03:00 วันที่ 24 ที่กรุงเทพฯ
    utc = datetime(2026, 10, 23, 20, 0, tzinfo=timezone.utc)
    assert format_datetime(utc) == "24/10/2026 03:00"


# --- รูปแบบ ------------------------------------------------------------------

def test_format_date_is_dd_mm_yyyy_ce():
    assert format_date(date(2026, 11, 1)) == "01/11/2026"


def test_format_price():
    assert format_price(1500) == "1,500 บาท"
    assert format_price(0) == "0 บาท"


# --- ตรวจข้อมูล Modal --------------------------------------------------------

def test_valid_form():
    order, errors = validate_order_form(**VALID)
    assert errors == []
    assert order.product_name == "Discord Nitro"
    assert (order.package_days, order.price, order.remaining_days) == (30, 150, 10)
    assert order.customer_id == 123456789012345678


def test_package_and_remaining_are_kept_separate():
    order, _ = validate_order_form(**{**VALID, "package_days": "30", "remaining_days": "7"})
    assert order.package_days == 30
    assert order.remaining_days == 7


def test_remaining_may_exceed_package():
    order, errors = validate_order_form(**{**VALID, "package_days": "30", "remaining_days": "45"})
    assert errors == [] and order.remaining_days == 45


def test_whitespace_and_commas_are_accepted():
    order, errors = validate_order_form(**{**VALID, "product_name": "  Nitro  ", "price": " 1,500 "})
    assert errors == []
    assert order.product_name == "Nitro" and order.price == 1500


def test_price_zero_is_allowed():
    _, errors = validate_order_form(**{**VALID, "price": "0"})
    assert errors == []


@pytest.mark.parametrize("field, value", [
    ("product_name", "   "),
    ("product_name", "x" * 101),
    ("package_days", "0"),
    ("package_days", "abc"),
    ("package_days", "1.5"),
    ("package_days", "-3"),
    ("package_days", str(MAX_DAYS + 1)),
    ("remaining_days", "0"),
    ("remaining_days", "366"),
    ("remaining_days", ""),
    ("price", "149.50"),
    ("price", "-1"),
    ("price", "150 บาท"),
    ("price", "1e5"),
    ("customer_id", "12345"),
    ("customer_id", "abc"),
    ("customer_id", "123456789012345678901"),
])
def test_invalid_fields_are_reported(field, value):
    order, errors = validate_order_form(**{**VALID, field: value})
    assert order is None
    assert len(errors) == 1


def test_all_errors_reported_at_once():
    order, errors = validate_order_form("", "x", "y", "z", "0")
    assert order is None
    assert len(errors) == 5


def test_non_ascii_digits_rejected():
    # ตัวเลขไทยหรืออักขระพิเศษไม่ถูกรับเป็นตัวเลข
    _, errors = validate_order_form(**{**VALID, "price": "๑๕๐"})
    assert errors


# --- User ID -----------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "123456789012345678",
    " 123456789012345678 ",
    "<@123456789012345678>",
    "<@!123456789012345678>",
])
def test_parse_user_id_accepts_id_and_mention(text):
    assert parse_user_id(text) == 123456789012345678


@pytest.mark.parametrize("text", ["", "<@123>", "<#123456789012345678>", "@someone", "1234567890123456789012"])
def test_parse_user_id_rejects_invalid(text):
    assert parse_user_id(text) is None


# --- URL รูปสินค้าชั่วคราว ---------------------------------------------------

def test_valid_image_url():
    assert validate_image_url("  https://i.ibb.co/CKyv4TRc/Nitro.png ") == "https://i.ibb.co/CKyv4TRc/Nitro.png"


@pytest.mark.parametrize("url", ["", "http://a.com/x.png", "https://", "not a url", "https://a.com/x y.png"])
def test_invalid_image_url(url):
    assert validate_image_url(url) is None


def test_remaining_days_limit_is_365():
    assert MAX_REMAINING_DAYS == 365
    _, errors = validate_order_form(**{**VALID, "remaining_days": "365"})
    assert errors == []
    _, errors = validate_order_form(**{**VALID, "remaining_days": "366"})
    assert errors == ["จำนวนวันคงเหลือ ต้องอยู่ระหว่าง 1 ถึง 365"]
