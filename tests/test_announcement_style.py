"""การจัดแถวของประกาศ: รูปใหญ่ด้านล่าง แถวสินค้า / วันที่ / บุคคล"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from order_utils import OrderInput
from orders import OrderDraft, build_announcement

TZ = ZoneInfo("Asia/Bangkok")
SENT = datetime(2026, 10, 26, 9, 4, tzinfo=TZ)
BLANK = "​"


def make_draft(purchase=None):
    draft = OrderDraft(admin_id=2, order=OrderInput("Netflix Premium 4K", 30, 130, 123456789012345678, 30),
                       payment_method="PromptPay")
    draft.purchase_date = purchase
    return draft


def rows(embed):
    """แบ่งฟิลด์เป็นแถวละ 3 ตามที่ Discord แสดง (ทุกฟิลด์ใน embed นี้เป็น inline)"""
    names = [f.name for f in embed.fields]
    return [names[i:i + 3] for i in range(0, len(names), 3)]


def test_title_has_no_shop_name():
    _, embed, _ = build_announcement(make_draft(), date(2026, 11, 24), SENT)
    assert embed.title == "🛒 คำสั่งซื้อใหม่"


def test_large_image_grouped_rows():
    _, embed, _ = build_announcement(make_draft(), date(2026, 11, 24), SENT)
    assert embed.image.url == "https://i.ibb.co/CKyv4TRc/Nitro.png"
    assert embed.thumbnail.url is None
    assert rows(embed) == [
        ["📦 แพ็กเกจ", "💰 ราคา", "💳 ชำระผ่าน"],
        ["⏳ หมดอายุ", BLANK, BLANK],
        ["👤 ลูกค้า", "🛡️ ผู้บันทึก", BLANK],
    ]


def test_backdated_rows():
    _, embed, _ = build_announcement(make_draft(purchase=date(2026, 10, 1)), date(2026, 10, 30), SENT)
    assert rows(embed) == [
        ["📦 แพ็กเกจ", "💰 ราคา", "💳 ชำระผ่าน"],
        ["📅 วันที่ซื้อ", "⏳ หมดอายุ", BLANK],
        ["👤 ลูกค้า", "🛡️ ผู้บันทึก", BLANK],
    ]


def test_fits_discord_limits():
    _, embed, _ = build_announcement(make_draft(purchase=date(2026, 10, 1)), date(2026, 10, 30), SENT)
    assert len(embed.fields) <= 25
    assert len(embed) <= 6000
    assert embed.footer.text == "ส่งเมื่อ 26/10/2026 09:04 น."
