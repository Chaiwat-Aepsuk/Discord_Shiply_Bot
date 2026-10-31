"""ตั้งค่าร่วมของชุดทดสอบ

ชุดทดสอบใช้แค็ตตาล็อกทดสอบของตัวเอง ไม่ขึ้นกับสินค้าจริงใน products.py
ทดสอบที่ต้องการแค็ตตาล็อกจริงให้ติด @pytest.mark.real_catalog
"""

import pytest

import products

TEST_PRODUCTS = {
    # รูปแบบเก่า "ชื่อ": "URL" ยังต้องใช้ได้
    "Discord Nitro": "https://i.ibb.co/CKyv4TRc/Nitro.png",
    "Netflix": {
        "image": "https://i.ibb.co/test/netflix.gif",
        "emoji": "<a:netflix:1080128433591427214>",
        "emoji_after": "<:hot:1154052018105761845>",
    },
}


def pytest_configure(config):
    config.addinivalue_line("markers", "real_catalog: ใช้ PRODUCTS จริงใน products.py")


@pytest.fixture(autouse=True)
def test_catalog(request, monkeypatch):
    if request.node.get_closest_marker("real_catalog"):
        return
    monkeypatch.setattr(products, "PRODUCTS", dict(TEST_PRODUCTS))
    try:
        import orders
    except ImportError:
        return
    monkeypatch.setattr(orders, "PRODUCTS", products.PRODUCTS)
