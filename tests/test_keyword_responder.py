"""ระยะ 6: Keyword Responder"""

import asyncio
import json
from types import SimpleNamespace

import discord
import pytest

import config
from config_check import KeywordConfigError
from keyword_responder import KeywordResponder

LOG_CHANNEL = 1562933366859239496
CHANNEL = 1111111111111111111
OTHER_CHANNEL = 2222222222222222222


class FakeEvents:
    def __init__(self):
        self.logged = []

    async def log(self, event, **kwargs):
        self.logged.append((event, kwargs))
        return True


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make_message(content, *, bot=False, webhook=False, dm=False, channel_id=CHANNEL, parent_id=None,
                 fail_with=None):
    replies = []

    async def reply(**kwargs):
        if fail_with:
            raise fail_with
        replies.append(kwargs)

    message = SimpleNamespace(
        content=content,
        author=SimpleNamespace(bot=bot),
        webhook_id=123 if webhook else None,
        guild=None if dm else SimpleNamespace(id=1),
        channel=SimpleNamespace(id=channel_id, parent_id=parent_id),
        reply=reply,
    )
    return message, replies


def write_keywords(tmp_path, entries):
    path = tmp_path / "keywords.json"
    path.write_text(json.dumps({"keywords": entries}, ensure_ascii=False), encoding="utf-8")
    return path


def entry(keyword, priority, reply=None, image_url=None):
    return {"keyword": keyword, "reply": reply or f"ตอบ {keyword}", "image_url": image_url, "priority": priority}


@pytest.fixture
def make(tmp_path):
    def factory(entries, cooldown=30):
        events, clock = FakeEvents(), Clock()
        responder = KeywordResponder(write_keywords(tmp_path, entries), events, LOG_CHANNEL, cooldown, clock)
        return responder, events, clock
    return factory


def run(coro):
    return asyncio.run(coro)


# --- ไฟล์จริง ----------------------------------------------------------------

def test_real_keywords_file_loads_and_matches_payment():
    responder = KeywordResponder(config.KEYWORDS_FILE, FakeEvents(), LOG_CHANNEL, 30)
    assert responder.match("อยากทราบวิธีชำระเงินครับ")["keyword"] == "ชำระเงิน"


def test_invalid_keywords_file_raises(tmp_path):
    with pytest.raises(KeywordConfigError):
        KeywordResponder(write_keywords(tmp_path, [{"keyword": ""}]), FakeEvents(), LOG_CHANNEL, 30)


# --- การจับคู่ ---------------------------------------------------------------

def test_contains_and_case_insensitive(make):
    responder, _, _ = make([entry("Nitro", 1)])
    assert responder.match("ขอราคา NITRO หน่อย")
    assert responder.match("nitro")
    assert responder.match("ไม่เกี่ยว") is None


def test_highest_priority_wins_low_number_first(make):
    responder, _, _ = make([entry("ราคา", 5), entry("ชำระเงิน", 1), entry("เงิน", 3)])
    assert responder.match("ราคาและการชำระเงิน")["keyword"] == "ชำระเงิน"


def test_equal_priority_uses_file_order(make):
    responder, _, _ = make([entry("ก", 2), entry("ข", 2)])
    assert responder.match("ข ก")["keyword"] == "ก"


# --- ข้อความที่ต้องไม่ตอบ ----------------------------------------------------

@pytest.mark.parametrize("kwargs", [
    {"bot": True},
    {"webhook": True},
    {"dm": True},
    {"channel_id": LOG_CHANNEL},
    {"channel_id": 333, "parent_id": LOG_CHANNEL},  # เธรดในช่อง Log
])
def test_ignored_messages(make, kwargs):
    responder, _, _ = make([entry("ชำระเงิน", 1)])
    message, replies = make_message("ชำระเงิน", **kwargs)
    assert run(responder.on_message(message)) is False
    assert replies == []


def test_empty_content_ignored(make):
    responder, _, _ = make([entry("ชำระเงิน", 1)])
    message, replies = make_message("")
    assert run(responder.on_message(message)) is False


# --- การตอบกลับ --------------------------------------------------------------

def test_reply_only_highest_priority_once(make):
    responder, _, _ = make([entry("ราคา", 5, reply="R"), entry("ชำระเงิน", 1, reply="P")])
    message, replies = make_message("ราคา ชำระเงิน")
    assert run(responder.on_message(message)) is True
    assert len(replies) == 1
    assert replies[0]["embed"].description == "P"


def test_reply_does_not_ping(make):
    responder, _, _ = make([entry("ชำระเงิน", 1, reply="@everyone สวัสดี")])
    message, replies = make_message("ชำระเงิน")
    run(responder.on_message(message))
    sent = replies[0]
    assert sent["mention_author"] is False
    assert sent["allowed_mentions"].everyone is False
    assert sent["allowed_mentions"].users is False and sent["allowed_mentions"].roles is False


def test_reply_with_image(make):
    responder, _, _ = make([entry("qr", 1, reply="สแกน", image_url="https://i.ibb.co/qr.png")])
    message, replies = make_message("ขอ QR")
    run(responder.on_message(message))
    assert replies[0]["embed"].description == "สแกน"
    assert replies[0]["embed"].image.url == "https://i.ibb.co/qr.png"


def test_image_only_reply_has_no_content(make):
    responder, _, _ = make([{"keyword": "qr", "reply": None, "image_url": "https://i.ibb.co/qr.png", "priority": 1}])
    message, replies = make_message("qr")
    run(responder.on_message(message))
    assert "content" not in replies[0]
    assert replies[0]["embed"].description is None
    assert replies[0]["embed"].image.url == "https://i.ibb.co/qr.png"


# --- Cooldown ----------------------------------------------------------------

def test_cooldown_per_channel_and_keyword(make):
    responder, _, clock = make([entry("ชำระเงิน", 1), entry("ราคา", 2)])

    def send(text, channel_id=CHANNEL):
        message, replies = make_message(text, channel_id=channel_id)
        run(responder.on_message(message))
        return len(replies)

    assert send("ชำระเงิน") == 1
    assert send("ชำระเงิน") == 0                           # ช่องเดิม ภายใน 30 วินาที
    assert send("ชำระเงิน", channel_id=OTHER_CHANNEL) == 1  # ช่องอื่นไม่ติด cooldown
    assert send("ราคา") == 1                               # คีย์เวิร์ดอื่นไม่ติด cooldown
    clock.now += 29.9
    assert send("ชำระเงิน") == 0
    clock.now += 0.1
    assert send("ชำระเงิน") == 1                           # ครบ 30 วินาที


def test_zero_cooldown_always_replies(make):
    responder, _, _ = make([entry("ชำระเงิน", 1)], cooldown=0)
    for _ in range(3):
        message, replies = make_message("ชำระเงิน")
        run(responder.on_message(message))
        assert len(replies) == 1


# --- ข้อผิดพลาด --------------------------------------------------------------

def test_forbidden_logged_as_permission_error(make):
    responder, events, _ = make([entry("ชำระเงิน", 1)])
    error = discord.Forbidden(SimpleNamespace(status=403, reason="x"), "Missing Permissions")
    message, _ = make_message("ชำระเงิน", fail_with=error)
    assert run(responder.on_message(message)) is False
    [(event, kwargs)] = events.logged
    assert event.name == "PERMISSION_ERROR"
    assert str(CHANNEL) in kwargs["details"]


def test_failures_do_not_spam_log_within_cooldown(make):
    responder, events, _ = make([entry("ชำระเงิน", 1)])
    for _ in range(5):
        message, _ = make_message("ชำระเงิน", fail_with=RuntimeError("x"))
        run(responder.on_message(message))
    assert len(events.logged) == 1
    assert events.logged[0][0].name == "UNEXPECTED_ERROR"


# --- หน้าตา Embed ------------------------------------------------------------

def test_reply_is_single_embed_with_footer_and_color(make):
    responder, _, _ = make([{
        "keyword": "ชำระเงิน", "reply": "**ชำระเงินได้เลย !**\nโอนแล้วแจ้งสลิป",
        "image_url": "https://i.ibb.co/x.png", "footer": "รอทำรายการสักครู่", "color": "#3B82F6", "priority": 1,
    }])
    message, replies = make_message("ชำระเงิน")
    run(responder.on_message(message))
    [sent] = replies
    assert "content" not in sent  # ทุกอย่างอยู่ในกล่องเดียว
    embed = sent["embed"]
    assert embed.description == "**ชำระเงินได้เลย !**\nโอนแล้วแจ้งสลิป"
    assert embed.image.url == "https://i.ibb.co/x.png"
    assert embed.footer.text == "รอทำรายการสักครู่"
    assert embed.color.value == 0x3B82F6


def test_default_color_and_no_footer(make):
    responder, _, _ = make([entry("ชำระเงิน", 1)])
    message, replies = make_message("ชำระเงิน")
    run(responder.on_message(message))
    embed = replies[0]["embed"]
    assert embed.color.value == 0x5865F2
    assert embed.footer.text is None


@pytest.mark.parametrize("field, value", [
    ("color", "blue"), ("color", "#12345"), ("color", 123), ("footer", 5), ("footer", "x" * 2049),
])
def test_invalid_footer_or_color_rejected(tmp_path, field, value):
    bad = {**entry("ชำระเงิน", 1), field: value}
    with pytest.raises(KeywordConfigError, match=field):
        KeywordResponder(write_keywords(tmp_path, [bad]), FakeEvents(), LOG_CHANNEL, 30)


@pytest.mark.parametrize("value, expected", [("#3B82F6", 0x3B82F6), ("3b82f6", 0x3B82F6), (" #FFFFFF ", 0xFFFFFF)])
def test_color_formats(value, expected):
    from config_check import parse_color
    assert parse_color(value) == expected


def test_real_keywords_file_has_footer_and_image():
    responder = KeywordResponder(config.KEYWORDS_FILE, FakeEvents(), LOG_CHANNEL, 30)
    [real] = [e for e in responder.entries if e["keyword"] == "ชำระเงิน"]
    assert real["footer"] and real["image_url"].startswith("https://")
