"""ระยะ 0: ตรวจว่าสภาพแวดล้อมพร้อมใช้งาน"""

import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_python_version():
    assert sys.version_info >= (3, 10)


def test_dependencies_importable():
    import discord
    import dotenv
    import openpyxl
    import tzdata  # noqa: F401

    assert discord.version_info.major == 2
    assert dotenv and openpyxl


def test_bangkok_timezone_available():
    # Windows ไม่มีฐานข้อมูลเขตเวลาในตัว ต้องได้จากแพ็กเกจ tzdata
    tz = ZoneInfo("Asia/Bangkok")
    assert datetime(2026, 10, 23, tzinfo=tz).utcoffset() == timedelta(hours=7)


def test_env_is_gitignored():
    lines = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in lines
