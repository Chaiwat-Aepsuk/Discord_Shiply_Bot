"""ระยะ 4: Logging, fallback และการปิดบัง Token"""

import asyncio
import io
import logging

import pytest

from bot_logging import (
    DISCORD_MAX_LENGTH,
    LOG_FILE_NAME,
    REDACTED,
    TO_FILE,
    Event,
    EventLogger,
    Redactor,
    setup_local_logging,
)

TOKEN = "MTE5MjA0NzIwODc2NjM3ODAyNA.GxYzAb.abcdefghijklmnopqrstuvwxyz0123456789AB"
OTHER_TOKEN_LIKE = "OTk5OTk5OTk5OTk5OTk5OTk5OQ.HaBcDe.zyxwvutsrqponmlkjihgfedcba9876543210"


class FakeChannel:
    def __init__(self, fail_with: Exception | None = None, hang: bool = False):
        self.sent: list[str] = []
        self.fail_with = fail_with
        self.hang = hang

    async def send(self, content: str):
        if self.hang:
            await asyncio.sleep(3600)
        if self.fail_with:
            raise self.fail_with
        self.sent.append(content)


def close_handlers(logger):
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


@pytest.fixture
def terminal():
    return io.StringIO()


@pytest.fixture
def setup(tmp_path, terminal):
    redactor = Redactor([TOKEN])
    logger = setup_local_logging(tmp_path / "logs", redactor, terminal_stream=terminal)
    yield tmp_path / "logs" / LOG_FILE_NAME, logger, redactor
    close_handlers(logger)


def read_log(path):
    for handler in logging.getLogger("heaven_shop").handlers:
        handler.flush()
    return path.read_text(encoding="utf-8")


def run(coro):
    return asyncio.run(coro)


def raise_and_catch(message):
    try:
        raise RuntimeError(message)
    except RuntimeError as e:
        return e


# --- Redactor ----------------------------------------------------------------

def test_redactor_hides_known_token():
    assert Redactor([TOKEN])(f"token={TOKEN}!") == f"token={REDACTED}!"


def test_redactor_hides_unknown_token_shaped_text():
    assert OTHER_TOKEN_LIKE not in Redactor([])(f"x {OTHER_TOKEN_LIKE} y")


def test_redactor_ignores_empty_secret():
    assert Redactor([None, ""])("ปกติ") == "ปกติ"


def test_redactor_keeps_discord_ids():
    text = "message_id=1562999999999999999 admin=1192059640402415676"
    assert Redactor([TOKEN])(text) == text


# --- ไฟล์และ terminal --------------------------------------------------------

def test_event_written_to_file_with_required_fields(setup):
    log_file, logger, redactor = setup
    events = EventLogger(logger, redactor)
    run(events.log(Event.ANNOUNCE_OK, status="สำเร็จ", admin_id=111, message_id=222))
    text = read_log(log_file)
    assert "ส่งประกาศ Discord สำเร็จ" in text
    assert "event=ANNOUNCE_OK" in text
    assert "status=สำเร็จ" in text and "admin_id=111" in text and "message_id=222" in text
    assert "[INFO]" in text


def test_error_written_with_exception_type_and_traceback(setup):
    log_file, logger, redactor = setup
    events = EventLogger(logger, redactor)
    run(events.log(Event.DB_FAILED, status="ล้มเหลว", exc=raise_and_catch("disk full")))
    text = read_log(log_file)
    assert "[ERROR]" in text
    assert "RuntimeError: disk full" in text
    assert "Traceback (most recent call last)" in text


def test_token_never_written_to_file_or_terminal(setup, terminal):
    log_file, logger, redactor = setup
    events = EventLogger(logger, redactor)
    run(events.log(Event.CONFIG_ERROR, status="ล้มเหลว", details=f"token {TOKEN}",
                   exc=raise_and_catch(f"bad {TOKEN}")))
    assert REDACTED in read_log(log_file)
    assert REDACTED in terminal.getvalue()
    assert TOKEN not in read_log(log_file)
    assert TOKEN not in terminal.getvalue()


def test_terminal_receives_log(setup, terminal):
    _, logger, redactor = setup
    run(EventLogger(logger, redactor).log(Event.BOT_READY, status="ok"))
    assert "บอทพร้อมทำงาน" in terminal.getvalue()


def test_unwritable_log_dir_does_not_crash_and_terminal_still_works(tmp_path, terminal, monkeypatch):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")
    monkeypatch.setattr(logging, "raiseExceptions", False)  # ไม่พิมพ์ "--- Logging error ---" ระหว่างทดสอบ
    logger = setup_local_logging(blocker / "logs", Redactor([]), terminal_stream=terminal)
    try:
        run(EventLogger(logger, Redactor([])).log(Event.BOT_READY, status="ok"))
        assert "บอทพร้อมทำงาน" in terminal.getvalue()
    finally:
        close_handlers(logger)


# --- ไฟล์สำรองเฉพาะตอน Discord ใช้ไม่ได้ ----------------------------------------

def test_no_log_file_created_at_startup(setup):
    log_file, _, _ = setup
    assert not log_file.exists()
    assert not log_file.parent.exists()


def test_delivered_to_discord_writes_no_file(setup, terminal):
    log_file, logger, redactor = setup
    channel = FakeChannel()
    for event in (Event.BOT_READY, Event.ORDER_CONFIRMED, Event.DB_FAILED):
        assert run(EventLogger(logger, redactor, channel.send).log(event, status="ok")) is True
    assert len(channel.sent) == 3
    assert not log_file.exists()
    assert "บอทพร้อมทำงาน" in terminal.getvalue()  # terminal ยังแสดงเสมอ


def test_only_failed_deliveries_go_to_file(setup):
    log_file, logger, redactor = setup
    ok_channel, bad_channel = FakeChannel(), FakeChannel(fail_with=RuntimeError("down"))
    run(EventLogger(logger, redactor, ok_channel.send).log(Event.EXPORT_OK, status="ไปได้"))
    run(EventLogger(logger, redactor, bad_channel.send).log(Event.EXPORT_FAILED, status="ส่งไม่ได้"))
    text = read_log(log_file)
    assert "EXPORT_FAILED" in text
    assert "EXPORT_OK" not in text


def test_startup_errors_with_to_file_go_to_file(setup, terminal):
    log_file, logger, _ = setup
    logger.info("ข้อความทั่วไป")
    logger.error("config ผิด", extra=TO_FILE)
    text = read_log(log_file)
    assert "config ผิด" in text and "ข้อความทั่วไป" not in text
    assert "ข้อความทั่วไป" in terminal.getvalue()


def test_discord_library_logs_never_go_to_file(setup):
    # log ของ discord.py ไม่มี to_file จึงขึ้นแค่ terminal
    log_file, logger, _ = setup
    record = logging.LogRecord("discord.gateway", logging.WARNING, "", 0, "Shard stopped responding", None, None)
    for handler in logger.handlers:
        handler.handle(record)
    assert not log_file.exists()


# --- Discord Log Channel -----------------------------------------------------

def test_event_sent_to_discord(setup):
    _, logger, redactor = setup
    channel = FakeChannel()
    ok = run(EventLogger(logger, redactor, channel.send).log(
        Event.ORDER_CONFIRMED, status="สำเร็จ", admin_id=111, message_id=222))
    assert ok is True
    [msg] = channel.sent
    assert "ยืนยันและสร้างคำสั่งซื้อ" in msg
    assert "<@111>" in msg and "`222`" in msg
    assert "เวลา:" in msg


def test_discord_failure_falls_back_and_keeps_details(setup):
    log_file, logger, redactor = setup
    channel = FakeChannel(fail_with=PermissionError("Missing Access"))
    ok = run(EventLogger(logger, redactor, channel.send).log(
        Event.DB_FAILED, status="ล้มเหลว", message_id=333, exc=raise_and_catch("locked")))
    assert ok is False
    text = read_log(log_file)
    # รายละเอียดเดิมยังอยู่ในไฟล์
    assert "event=DB_FAILED" in text and "message_id=333" in text and "RuntimeError: locked" in text
    # และมีบันทึกว่าส่ง Discord ไม่สำเร็จ
    assert "ส่ง Log ไป Discord ไม่สำเร็จ" in text and "PermissionError" in text


def test_discord_hang_times_out(setup, monkeypatch):
    log_file, logger, redactor = setup
    monkeypatch.setattr("bot_logging.DISCORD_SEND_TIMEOUT", 0.05)
    ok = run(EventLogger(logger, redactor, FakeChannel(hang=True).send).log(Event.BOT_READY, status="ok"))
    assert ok is False
    assert "TimeoutError" in read_log(log_file)


def test_no_discord_sender_only_logs_locally(setup):
    log_file, logger, redactor = setup
    assert run(EventLogger(logger, redactor).log(Event.BOT_READY, status="ok")) is False
    assert "บอทพร้อมทำงาน" in read_log(log_file)


def test_token_never_sent_to_discord(setup):
    _, logger, redactor = setup
    channel = FakeChannel()
    run(EventLogger(logger, redactor, channel.send).log(
        Event.UNEXPECTED_ERROR, status="ล้มเหลว", details=TOKEN, exc=raise_and_catch(TOKEN)))
    assert TOKEN not in channel.sent[0]


def test_long_traceback_fits_discord_limit(setup):
    _, logger, redactor = setup
    channel = FakeChannel()
    run(EventLogger(logger, redactor, channel.send).log(
        Event.UNEXPECTED_ERROR, status="ล้มเหลว", details="x" * 500, exc=raise_and_catch("y" * 5000)))
    assert len(channel.sent[0]) <= DISCORD_MAX_LENGTH


def test_token_at_truncation_boundary_is_still_hidden(setup):
    # Token อยู่ช่วงที่ถูกตัด ต้องไม่หลุดออกไปแม้แต่บางส่วน
    _, logger, redactor = setup
    channel = FakeChannel()
    for pad in range(0, 3000, 37):
        channel.sent.clear()
        run(EventLogger(logger, redactor, channel.send).log(
            Event.UNEXPECTED_ERROR, status="x", exc=raise_and_catch("a" * pad + TOKEN + "b" * 1500)))
        assert TOKEN[-20:] not in channel.sent[0]


@pytest.mark.parametrize("event", list(Event))
def test_every_event_can_be_logged(setup, event):
    _, logger, redactor = setup
    channel = FakeChannel()
    assert run(EventLogger(logger, redactor, channel.send).log(event, status="ทดสอบ")) is True
    assert event.label in channel.sent[0]


def test_spec_required_events_exist():
    required = {
        "ORDER_STARTED", "ORDER_CONFIRMED", "ANNOUNCE_OK", "DB_OK", "ORDER_EDIT", "ORDER_CANCELLED", "EXPORT_OK",
        "ANNOUNCE_FAILED", "DB_FAILED", "EXPORT_FAILED", "PERMISSION_ERROR", "CONFIG_ERROR", "LOG_DELIVERY_FAILED",
    }
    assert required <= {e.name for e in Event}
