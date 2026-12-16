r"""แค็ตตาล็อกสินค้าถาวรของ Heaven Shop (สูงสุด 24 รายการ ตามขีดจำกัด Dropdown ของ Discord)

รูปแบบแต่ละรายการ:
    "ชื่อสินค้า": {
        "image": "URL รูปภาพ",
        "emoji": "<a:ชื่อ:ID>",        # ไม่บังคับ แสดงหน้าชื่อ และเป็นไอคอนใน Dropdown
        "emoji_after": "<a:ชื่อ:ID>",  # ไม่บังคับ แสดงหลังชื่อ (เฉพาะในประกาศ)
    },

- ชื่อสินค้าใส่แค่ตัวหนังสือ ห้ามใส่ emoji ในชื่อ (ให้ใส่ในช่อง emoji แทน)
- emoji ใช้ได้ทั้ง emoji ของ Discord เซิร์ฟเวอร์ (<:ชื่อ:ID> หรือ <a:ชื่อ:ID> แบบเคลื่อนไหว) และ emoji ทั่วไป เช่น 🎬
  วิธีหา: พิมพ์ \:ชื่อemoji: ในแชท Discord แล้วกดส่ง จะได้รหัส <a:ชื่อ:ID>
- การจับคู่ชื่อไม่สนตัวพิมพ์เล็ก/ใหญ่ และตัดช่องว่างหน้า/หลังออก
- สินค้าที่ไม่อยู่ในรายการนี้จะถือเป็นสินค้าชั่วคราว และจะไม่ถูกเพิ่มเข้ามาอัตโนมัติ
"""

from dataclasses import dataclass

PRODUCTS = {
    'Discord Nitro Boost Mail-Pass': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793404312/%E0%B9%81%E0%B8%9A%E0%B8%99%E0%B9%80%E0%B8%99%E0%B8%AD%E0%B8%A3%E0%B9%8C_Discord_Nitro_Boost_Mail-Pass_Neon.png',
        "emoji": '<a:957161068046725140:1080128433591427214>',
    },
    'Discord Nitro Basic Mail-Pass': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793404312/%E0%B9%81%E0%B8%9A%E0%B8%99%E0%B9%80%E0%B8%99%E0%B8%AD%E0%B8%A3%E0%B9%8C_Discord_Nitro_Basic_Neon_Heaven_Shop.png',
        "emoji": '<a:1005967809290969198:1080128461072506960>',
    },
    'Discord Nitro Boost GIFT': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405712/%E0%B9%82%E0%B8%9B%E0%B8%A3%E0%B9%82%E0%B8%A1%E0%B8%8A%E0%B8%B1%E0%B9%88%E0%B8%99%E0%B8%82%E0%B8%AD%E0%B8%87%E0%B8%82%E0%B8%A7%E0%B8%B1%E0%B8%8D_Discord_Nitro_%E0%B9%81%E0%B8%AB%E0%B9%88%E0%B8%87%E0%B8%AA%E0%B8%A7%E0%B8%A3%E0%B8%A3%E0%B8%84%E0%B9%8C.png',
        "emoji": '<a:957161068046725140:1080128433591427214>',
        "emoji_after": '<a:Q3:1154052018105761845>',
    },
    'Discord Nitro Basic GIFT': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405711/%E0%B9%81%E0%B8%9A%E0%B8%99%E0%B9%80%E0%B8%99%E0%B8%AD%E0%B8%A3%E0%B9%8C%E0%B8%82%E0%B8%AD%E0%B8%87%E0%B8%82%E0%B8%A7%E0%B8%B1%E0%B8%8D_Discord_Nitro_Basic.png',
        "emoji": '<a:1005967809290969198:1080128461072506960>',
        "emoji_after": '<a:Q3:1154052018105761845>',
    },
    'Discord Nitro Boost Promo Link': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405711/%E0%B9%82%E0%B8%86%E0%B8%A9%E0%B8%93%E0%B8%B2_Nitro_Boost_%E0%B9%81%E0%B8%AB%E0%B9%88%E0%B8%87_Heaven_Shop.png',
        "emoji": '<a:957161068046725140:1080128433591427214>',
    },
    'Server Boost': {
    "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405711/%E0%B9%82%E0%B8%86%E0%B8%A9%E0%B8%93%E0%B8%B2_Nitro_Boost_%E0%B9%81%E0%B8%AB%E0%B9%88%E0%B8%87_Heaven_Shop.png',
    "emoji": '<a:957161068046725140:1080128433591427214>',
    },
    'Netflix': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793869659/%E0%B8%AD%E0%B8%B4%E0%B8%99%E0%B9%80%E0%B8%97%E0%B8%AD%E0%B8%A3%E0%B9%8C%E0%B9%80%E0%B8%9F%E0%B8%8B_Netflix_%E0%B9%84%E0%B8%97%E0%B8%A2%E0%B9%80%E0%B8%A3%E0%B8%B7%E0%B8%AD%E0%B8%87%E0%B9%81%E0%B8%AA%E0%B8%87%E0%B8%99%E0%B8%B5%E0%B8%AD%E0%B8%AD%E0%B8%99.png',
        "emoji": '<a:977500703398436895:1080128451559825478>',
    },
    'Disney Plus': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405668/DNY.gif',
        "emoji":'<:emoji_74:1080128535081009173>  ',
    },
    'Youtube Premium': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793933950/%E0%B9%82%E0%B8%9B%E0%B8%AA%E0%B9%80%E0%B8%95%E0%B8%AD%E0%B8%A3%E0%B9%8C_YouTube_Premium_%E0%B9%81%E0%B8%AA%E0%B8%87%E0%B8%99%E0%B8%B5%E0%B8%AD%E0%B8%AD%E0%B8%99%E0%B9%81%E0%B8%94%E0%B8%87.png',
        "emoji":'<a:9107987858552586551:1080128514071744613> ',
    },
    'Spotify Premium': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405667/Spotify_Animated_Logo_Mnemonic_by_Oliver_Keane.gif',
        "emoji":'<a:spotifyanimation:1271209652113379398> ',
    },
    'BiliBili VIP': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405666/%E0%B8%A1%E0%B8%B2%E0%B8%AA%E0%B8%84%E0%B8%AD%E0%B8%95%E0%B8%9A%E0%B8%B4%E0%B8%A5%E0%B8%B4%E0%B8%9A%E0%B8%B4%E0%B8%A5%E0%B8%B4%E0%B9%83%E0%B8%99%E0%B9%82%E0%B8%A5%E0%B8%81%E0%B9%81%E0%B8%AA%E0%B8%87%E0%B9%84%E0%B8%8B%E0%B9%81%E0%B8%AD%E0%B8%99%E0%B8%AA%E0%B8%94%E0%B9%83%E0%B8%AA.png',
        "emoji": '<:pngtransparentbilibilithumbnails:1074209749157036142> ',
    },
    'IQIYI VIP': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405667/%E0%B9%81%E0%B8%9A%E0%B8%99%E0%B9%80%E0%B8%99%E0%B8%AD%E0%B8%A3%E0%B9%8C_iQIYI_VIP_%E0%B8%99%E0%B8%B5%E0%B8%AD%E0%B8%AD%E0%B8%99%E0%B8%AA%E0%B8%B8%E0%B8%94%E0%B8%9E%E0%B8%A3%E0%B8%B5%E0%B9%80%E0%B8%A1%E0%B8%B5%E0%B8%A2%E0%B8%A1.png',
        "emoji":'<:IQ04da5372:1074234685640679424> ',
    },
    'WETV VIP': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405666/WeTV_VIP__%E0%B9%82%E0%B8%A5%E0%B8%81%E0%B8%AA%E0%B8%95%E0%B8%A3%E0%B8%B5%E0%B8%A1%E0%B8%A1%E0%B8%B4%E0%B9%88%E0%B8%87%E0%B8%99%E0%B8%B5%E0%B8%AD%E0%B8%AD%E0%B8%99.png',
        "emoji":'<:pngclipartlogotencentvideoothers:1074213118219145276> ',
    },
    'AIS PLAY': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405665/%E0%B9%81%E0%B8%9A%E0%B8%99%E0%B9%80%E0%B8%99%E0%B8%AD%E0%B8%A3%E0%B9%8C_AIS_PLAY_%E0%B8%99%E0%B8%B5%E0%B8%AD%E0%B8%AD%E0%B8%99%E0%B9%84%E0%B8%8B%E0%B9%80%E0%B8%9A%E0%B8%AD%E0%B8%A3%E0%B9%8C.png',
        "emoji":'<:favicon:1074236317778583582> ',
    },
    'TRUE ID+': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405665/%E0%B8%97%E0%B8%A3%E0%B8%B9%E0%B9%84%E0%B8%AD%E0%B8%94%E0%B8%B5_%E0%B8%AA%E0xB8%95%E0xB8%A3%E0xB8%B5%E0xB8%A1%E0xB8%A1%E0xB8%B4%E0xB9%88%E0xB8%87%E0xB9%82%E0xB8%A5%E0xB8%81%E0xB8%AD%E0xB8%99%E0xB8%B2%E0xB8%84%E0xB８%95.png',
        "emoji":'<:9_:1074236070394339349> ',
    },
    'Viu Premium': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405665/%E0%B9%82%E0%B8%A5%E0%B9%82%E0%B8%81%E0%B9%89_viu_%E0%B8%81%E0%B8%B1%E0%B8%9A%E0%B9%82%E0%B8%A5%E0%B8%81%E0%B9%81%E0%B8%AB%E0%B9%88%E0%B8%87%E0%B8%84%E0%B8%A7%E0%B8%B2%E0%B8%A1%E0%B8%9A%E0%B8%B1%E0%B8%99%E0%B9%80%E0%B8%97%E0%B8%B4%E0%B8%87.png',
        "emoji":'<:viu:1061995715770986546> ',
    },
    'Amazon Prime Video': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405665/%E0%B8%AD%E0%B8%B2%E0%B8%93%E0%B8%B2%E0%B8%88%E0%B8%B1%E0%B8%81%E0%B8%A3%E0%B8%AA%E0%B8%95%E0%B8%A3%E0%B8%B5%E0%B8%A1%E0%B8%A1%E0%B8%B4%E0%B9%88%E0%B8%87%E0%B9%84%E0%B8%9E%E0%B8%A3%E0%B8%A1%E0%B9%8C%E0%B8%A7%E0%B8%B4%E0%B8%94%E0%B8%B5%E0%B9%82%E0%B8%AD%E0xB9%81%E0xB8%AB%E0xB9%88%E0xB8%87%E0xB8%AD%E0xB8%99%E0xB8%B2%E0xB8%84%E0xB８%95.png',
        "emoji":'<:amazonprimevideo:1074235576812834816> ',
    },
    'HBO Max': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405664/HBO_max_.png',
        "emoji": "<:images:1324634499878883400> ",
    },
    'Mono Max': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793405664/%E0%B9%81%E0%B8%9A%E0%B8%99%E0%B9%80%E0%B8%99%E0%B8%AD%E0%B8%A3%E0%B9%8C%E0%B8%AA%E0%B8%95%E0%B8%A3%E0%B8%B5%E0%B8%A1%E0%B8%A1%E0%B8%B4%E0%B8%87_MONO_MAX_rs.png',
        "emoji": "<:q9w3u0m3jnoxtKxmu3mo:1074238440712982581> ",
    },
        'Crunchyroll Mega Fan': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1793416024/%E0%B9%81%E0%B8%9A%E0%B8%99%E0%B9%80%E0%B8%99%E0%B8%AD%E0%B8%A3%E0%B9%8C_Crunchyroll_%E0%B8%94%E0%B8%B9%E0%B8%AD%E0%B8%99%E0%B8%B4%E0%B9%80%E0%B8%A1%E0%B8%B0%E0%B8%84%E0%B8%A3%E0%B8%9A%E0%B8%88%E0%B8%9A%E0%B9%83%E0%B8%99%E0%B8%97%E0%B8%B5%E0%B9%88%E0%B9%80%E0%B8%94%E0%B8%B5%E0%B8%A2%E0%B8%A7.png',
        "emoji": "<:crunchyroll:1565924642319769620> ",
    }, 
        'GPT Go': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1797447308/%E0%B8%A5%E0%B8%9A%E0%B9%81%E0%B8%82%E0%B8%99%E0%B8%A2%E0%B8%81%E0%B8%8A%E0%B8%B4%E0%B8%94%E0%B9%81%E0%B8%81%E0%B9%89%E0%B8%A1%E0%B8%AD%E0%B8%AD%E0%B8%81.png',
        "emoji": "<:emoji_173:1569785609474678826>",
    },   
        'GPT Plus': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1797447308/%E0%B8%A5%E0%B8%9A%E0%B9%81%E0%B8%82%E0%B8%99%E0%B8%A2%E0%B8%81%E0%B8%8A%E0%B8%B4%E0%B8%94%E0%B9%81%E0%B8%81%E0%B9%89%E0%B8%A1%E0%B8%AD%E0%B8%AD%E0%B8%81.png',
        "emoji": "<:emoji_173:1569785609474678826>",
    },   
        'GPT Pro': {
        "image": 'https://res.cloudinary.com/gxloidjr/image/upload/v1797447308/%E0%B8%A5%E0%B8%9A%E0%B9%81%E0%B8%82%E0%B8%99%E0%B8%A2%E0%B8%81%E0%B8%8A%E0%B8%B4%E0%B8%94%E0%B9%81%E0%B8%81%E0%B9%89%E0%B8%A1%E0%B8%AD%E0%B8%AD%E0%B8%81.png',
        "emoji": "<:emoji_173:1569785609474678826>",
    },   
}



@dataclass(frozen=True)
class Product:
    name: str
    image_url: str
    emoji: str | None = None
    emoji_after: str | None = None


def normalize_name(name: str) -> str:
    return name.strip().casefold()


def to_product(name: str, value) -> Product:
    """แปลงรายการใน PRODUCTS เป็น Product (รองรับรูปแบบเก่า "ชื่อ": "URL" ด้วย)"""
    if isinstance(value, str):
        return Product(name, value)
    return Product(name, value.get("image", ""), value.get("emoji") or None, value.get("emoji_after") or None)


def find_product(name: str) -> Product | None:
    """หาสินค้าถาวรจากชื่อที่กรอก คืน Product หรือ None ถ้าเป็นสินค้าชั่วคราว"""
    key = normalize_name(name)
    for catalog_name, value in PRODUCTS.items():
        if normalize_name(catalog_name) == key:
            return to_product(catalog_name, value)
    return None