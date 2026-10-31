"""ระยะ 1: ไฟล์ตั้งค่า แค็ตตาล็อกสินค้า และ keywords.json"""

import json
from types import SimpleNamespace

import pytest

import config
import products
from config_check import KeywordConfigError, check_all, check_config, check_products, load_keywords

FAKE_TOKEN = "MTIzNDU2Nzg5MDEyMzQ1Njc4.GaBcDe.fake_token_for_tests_only_0123456789"


def make_cfg(**overrides):
    values = {name: getattr(config, name) for name in dir(config) if name.isupper()}
    values["get_token"] = lambda: FAKE_TOKEN
    values.update(overrides)
    return SimpleNamespace(**values)


def write_keywords(tmp_path, entries):
    path = tmp_path / "keywords.json"
    path.write_text(json.dumps({"keywords": entries}, ensure_ascii=False), encoding="utf-8")
    return path


# --- ไฟล์จริงของโปรเจกต์ ---------------------------------------------------

@pytest.mark.real_catalog
def test_real_project_config_is_valid():
    assert check_all(make_cfg(), products.PRODUCTS) == []


def test_real_env_has_token():
    # ตรวจแค่ว่ามีค่า ไม่แสดงค่า Token
    assert config.get_token() is not None, "ไม่พบ DISCORD_TOKEN ใน .env"


def test_data_dir_is_outside_onedrive():
    assert "onedrive" not in str(config.DATA_DIR).casefold()


def test_payment_methods_are_the_approved_three():
    assert config.PAYMENT_METHODS == ("PromptPay", "โอนธนาคาร", "TrueMoney Wallet")


# --- check_config ------------------------------------------------------------

@pytest.mark.parametrize("name", ["ORDER_CHANNEL_ID", "ADMIN_ROLE_ID", "LOG_CHANNEL_ID"])
@pytest.mark.parametrize("bad", [None, 0, 123, "1562932931599536228", 1.5])
def test_invalid_ids_are_reported(name, bad):
    problems = check_config(make_cfg(**{name: bad}))
    assert any(name in p for p in problems)


def test_same_order_and_log_channel_is_reported():
    problems = check_config(make_cfg(LOG_CHANNEL_ID=config.ORDER_CHANNEL_ID))
    assert any("คนละช่อง" in p for p in problems)


def test_missing_token_is_reported():
    problems = check_config(make_cfg(get_token=lambda: None))
    assert any("DISCORD_TOKEN" in p for p in problems)


def test_problems_never_contain_token():
    problems = check_config(make_cfg(ORDER_CHANNEL_ID=None, TIMEZONE="Bad/Zone"))
    assert problems
    assert all(FAKE_TOKEN not in p for p in problems)


@pytest.mark.parametrize("overrides", [
    {"TIMEZONE": "Not/AZone"},
    {"DEFAULT_IMAGE_URL": "http://insecure.example/a.png"},
    {"DEFAULT_IMAGE_URL": ""},
    {"PAYMENT_METHODS": ()},
    {"PAYMENT_METHODS": ("PromptPay", "PromptPay")},
    {"PAYMENT_METHODS": tuple(f"m{i}" for i in range(26))},
    {"VIEW_TIMEOUT_SECONDS": 0},
    {"VIEW_TIMEOUT_SECONDS": 16 * 60},
    {"KEYWORD_COOLDOWN_SECONDS": -1},
    {"GUILD_ID": 42},
])
def test_invalid_settings_are_reported(overrides):
    assert check_config(make_cfg(**overrides))


def test_guild_id_none_or_snowflake_is_ok():
    assert check_config(make_cfg(GUILD_ID=None)) == []
    assert check_config(make_cfg(GUILD_ID=1192059640402415676)) == []


# --- products ----------------------------------------------------------------

@pytest.mark.parametrize("typed", ["Discord Nitro", "discord nitro", "  DISCORD NITRO  "])
def test_find_product_is_case_and_space_insensitive(typed):
    assert products.find_product(typed) == products.Product("Discord Nitro", "https://i.ibb.co/CKyv4TRc/Nitro.png")


def test_find_product_with_emoji_fields():
    assert products.find_product("netflix") == products.Product(
        "Netflix", "https://i.ibb.co/test/netflix.gif",
        "<a:netflix:1080128433591427214>", "<:hot:1154052018105761845>",
    )


def test_product_without_image_is_allowed():
    assert check_products({"Nitro": {"image": "", "emoji": "🎮"}}) == []
    assert products.to_product("Nitro", {"emoji": "🎮"}).image_url == ""


@pytest.mark.parametrize("value, expected", [
    ({"image": "https://a/1.png", "emoji": "nitro"}, "emoji ของสินค้า"),
    ({"image": "https://a/1.png", "emoji": "<:x:123>"}, "emoji ของสินค้า"),
    ({"image": "https://a/1.png", "emoji_after": ":fire:"}, "emoji_after"),
    ({"image": "https://a/1.png", "emoij": "🎮"}, "ไม่รู้จัก"),
    ({"image": "http://a/1.png"}, "https://"),
    (123, "ต้องเป็น"),
])
def test_invalid_product_entries_are_reported(value, expected):
    problems = check_products({"Nitro": value})
    assert any(expected in p for p in problems), problems


def test_emoji_inside_name_is_reported():
    problems = check_products({"<a:x:1080128433591427214> Nitro": "https://a/1.png"})
    assert any("ย้ายไปใส่ในช่อง" in p for p in problems)


@pytest.mark.parametrize("emoji", ["<a:x:1080128433591427214>", "<:x_y:1080128433591427214>", "🎬", "🔥"])
def test_valid_emojis(emoji):
    assert check_products({"Nitro": {"image": "https://a/1.png", "emoji": emoji}}) == []


def test_unknown_product_is_temporary_and_not_added():
    before = dict(products.PRODUCTS)
    assert products.find_product("สินค้าใหม่ที่ไม่มีในร้าน") is None
    assert products.PRODUCTS == before


def test_duplicate_products_are_reported():
    assert check_products({"Nitro": "https://a/1.png", " nitro ": "https://a/2.png"})


def test_product_without_https_image_is_reported():
    assert check_products({"Nitro": "not a url"})


# --- keywords.json -----------------------------------------------------------

def test_keywords_sorted_by_priority_low_number_first(tmp_path):
    path = write_keywords(tmp_path, [
        {"keyword": "a", "reply": "A", "image_url": None, "priority": 5},
        {"keyword": "b", "reply": "B", "image_url": None, "priority": 1},
        {"keyword": "c", "reply": "C", "image_url": None, "priority": 5},
    ])
    assert [e["keyword"] for e in load_keywords(path)] == ["b", "a", "c"]


def test_keyword_with_image_only_is_ok(tmp_path):
    path = write_keywords(tmp_path, [
        {"keyword": "qr", "reply": None, "image_url": "https://i.ibb.co/x.png", "priority": 1},
    ])
    assert len(load_keywords(path)) == 1


@pytest.mark.parametrize("entry", [
    {"keyword": "", "reply": "x", "image_url": None, "priority": 1},
    {"keyword": "x", "reply": None, "image_url": None, "priority": 1},
    {"keyword": "x", "reply": "x", "image_url": "ftp://a", "priority": 1},
    {"keyword": "x", "reply": "x", "image_url": None, "priority": "1"},
    {"keyword": "x", "reply": "x" * 2001, "image_url": None, "priority": 1},
])
def test_invalid_keyword_entries_are_rejected(tmp_path, entry):
    with pytest.raises(KeywordConfigError):
        load_keywords(write_keywords(tmp_path, [entry]))


def test_duplicate_keywords_are_rejected(tmp_path):
    path = write_keywords(tmp_path, [
        {"keyword": "ชำระเงิน", "reply": "a", "image_url": None, "priority": 1},
        {"keyword": " ชำระเงิน ", "reply": "b", "image_url": None, "priority": 2},
    ])
    with pytest.raises(KeywordConfigError, match="ซ้ำ"):
        load_keywords(path)


def test_broken_json_gives_readable_error(tmp_path):
    path = tmp_path / "keywords.json"
    path.write_text('{"keywords": [', encoding="utf-8")
    with pytest.raises(KeywordConfigError, match="JSON"):
        load_keywords(path)


def test_missing_keywords_file_gives_readable_error(tmp_path):
    with pytest.raises(KeywordConfigError, match="ไม่พบไฟล์"):
        load_keywords(tmp_path / "missing.json")
