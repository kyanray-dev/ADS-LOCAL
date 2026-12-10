"""Build the simulated shop's RMB assortment prices, independently of order history.

Reference points (Chinese consumer retail listings, December 2026) are comparable
goods, not identical articles or former prices. Only the resulting sale price is shown.
IKEA China: DINERA 30 cl mug ¥9.99, portable NÖDMAST lamp ¥79.99,
FLÖJT 250 g beans ¥59.99, BILD 30 × 40 cm ¥24.99–29.99 / 50 × 70 cm ¥49.99.
https://www.ikea.cn/cn/zh/p/dinera-mug-dark-grey-10362821/
https://www.ikea.cn/cn/zh/cat/shou-ji-ping-ban-pei-jian-40843/
https://www.ikea.cn/cn/zh/cat/tai-deng-10732/
https://www.ikea.cn/cn/zh/cat/rui-dian-mei-shi-wu-fb001/
https://www.ikea.cn/cn/zh/cat/hai-bao-10787/
Xiaomi REDMI Buds 8 Active ¥99, Buds 8 ¥229: https://www.mi.com/shop
UNIQLO basic cotton tee ¥99 / AIRism cotton mix ¥79:
https://www.uniqlo.cn/c/3mtshirt.html?lineUpCode=4310011163
Shanghai Foreign Language Education Press's English classics (¥14–39):
https://www.sflep.com/uploadfile/2024/0605/20240605035427375.pdf#page=37
Time Weekly's documented Sam's Club inflatable board offer (¥949.90):
https://static.time-weekly.com/time-weekly/e6a54e93ffdee26992a0fcb4f0bf5c77/20250922/8e0bf71381bf4b9f874e0f35820cefd3.pdf#page=22
"""

import math
import re
from collections import defaultdict
from statistics import median


# Stable individual tickets for the flagship collection and supplier records with verified specifications.
ITEM_TICKETS = {
    2001: 549, 2002: 32, 2003: 229, 2004: 149, 2005: 59, 2006: 799,
    2007: 29, 2008: 59, 2009: 27, 2010: 23.9, 2011: 8.9, 2012: 16.9,
}

# Entry single-unit prices for the nine documented designs in each assortment table.
SERIES = {
    "CA": (46, 56, 42, 45, 38, 5.5, 26, 36, 24),
    "WA": (7.5, 12.9, 27, 17.9, 8.9, 4.9, 6.9, 7.9, 32),
    "DR": (1.9, 6.9, 5.9, 17.9, 3.9, 4.9, 17.9, 7.9, 9.9),
    "CF": (9.9, 32, 21, 8.9, 3.9, 15.9, 7.9, 17.9, 2.9),
    "KT": (12.9, 3.9, 8.9, 5.9, 2.9, 7.9, 4.9, 3.9, 6.9),
    "ST": (14.9, 8.9, 6.9, 13.9, 1.9, 5.9, 8.9, 5.9, 23),
    "TX": (11.9, 12.9, 18.9, 7.9, 3.9, 11.9, 9.9, 12.9, 3.9),
    "PA": (5.9, 3.9, 3.9, 3.9, 1.9, 4.9, 5.9, 5.9, 2.9),
    "WE": (13.9, 9.9, 6.9, 11.9, 35, 8.9, 12.9, 4.9, 7.9),
    "PH": (22, 8.9, 14.9, 17.9, 17.9, 19, 4.9, 12.9, 4.9),
    "FT": (19.9, 5.9, 10.9, 6.9, 23, 4.9, 7.9, 6.9, 4.9),
    "TE": (19.9, 15.9, 2.9, 18.9, 5.9, 19.9, 12.9, 45, 9.9),
}
DEPARTMENT_FACTOR = {
    "食品饮料": 0.34, "美妆个护": 0.37, "厨房餐饮": 0.37, "办公文创": 0.32,
    "家居生活": 0.43, "数码家电": 0.51, "家装出行": 0.38, "运动娱乐": 0.43,
    "服饰箱包": 0.39, "母婴玩具": 0.38, "宠物园艺": 0.39,
}

# Working ticket for a conventional single unit, before material / pack adjustments.
# Titles override heterogeneous importer headings (e.g. USB hubs tagged as computers).
RULES = [
    (3, r"牙签|回形针|图钉"), (3.5, r"书签|替芯|记号笔|中性笔|圆珠笔|索引贴|便利贴"),
    (3.9, r"玻璃杯(?!组|套)|陶瓷杯|马克杯|漱口杯|mug\b|coffee cup"),
    (2.9, r"手机支架|phone stand|phone holder"), (3.9, r"手机壳|手机保护壳|phone case|屏幕贴膜|屏幕保护膜"),
    (4.9, r"数据线|充电线|USB.?C cable|USB cable|HDMI线|HDMI cable|鼠标垫|mouse pad"),
    (9.9, r"三键 USB 光电鼠标|optical mouse"), (13.9, r"无线鼠标|wireless mouse"),
    (19.9, r"显示器增高架|monitor riser|monitor stand for desks"),
    (29, r"十口 USB|10.port USB|10 port USB"), (22, r"七口 USB|7.port USB|7.port hub"),
    (15.9, r"集线器|扩展坞|USB hub"), (19.9, r"无线充电板|无线充电器|wireless charg"),
    (39, r"(?:45|65)\s*W.*充电器|(?:45|65)\s*W.*charger"), (14.9, r"墙插充电器|交流充电器|墙充|wall charger"),
    (8.9, r"手机袋|相机肩带|眼镜盒|墨镜盒"), (8.9, r"茶盘|滤杯|烘焙模具|烤盘|玻璃分享壶"),
    (15.9, r"保温杯|保温瓶|insulated bottle|vacuum flask"), (6.9, r"运动水壶|随行水瓶|water bottle"),
    (2.9, r"矿泉水|饮用水|天然泉水|spring water|purified water"), (4.9, r"气泡水|苏打水|sparkling water"),
    (5.9, r"橡皮糖|软糖|gummy|冰棒|popsicle"), (7.9, r"饼干|薄脆饼|蛋白棒|曲奇|cookie|cracker|薯片|potato chips"),
    (6.9, r"面包|百吉饼|bagel|bread|意大利面|面食"), (6.9, r"果蔬饮|椰子水|果汁|果蔬汁|果蔬奶昔"),
    (7.9, r"果酱|芥末酱|番茄酱|tomato ketchup"), (24, r"咖啡豆|咖啡粉|ground coffee|roasted coffee"),
    (6.9, r"门拉钮|橱柜拉钮|cabinet knob|门把手|door lever"), (3.9, r"收纳挂钩|衣帽钩|robe hook"),
    (6.9, r"手机转接头|转接器|存储卡收纳盒"), (8.9, r"白炽灯泡|LED 灯泡|LED bulb|LED light bulb"),
    (15.9, r"婴儿推车收纳挂包|stroller organi[sz]er"), (6.9, r"尿布收集桶替换袋|diaper pail refill"),
    (19.9, r"可折叠立方体猫床|猫窝|宠物窝|猫吊床|pet bed|cat bed"),
    (8.9, r"娱乐飞盘|宠物玩具|逗猫棒|狗狗玩具|dog toy|cat toy"),
    (9.9, r"基础棉短袖|圆领短袖|圆领T恤|纯棉T恤|crewneck t.shirt"),
    (9.9, r"手提帆布袋|帆布托特|canvas tote"), (3.9, r"湿巾|baby wipes"),
    (6.9, r"线装.*笔记本|横线笔记本|ruled notebook|lined notebook|graph notebook"),
]
RULES = [(ticket, re.compile(pattern, re.I)) for ticket, pattern in RULES]

# A broader ticket is used when no specific title rule matches. Unlisted kinds retain
# their design's relative position within the department's price band.
TYPE_TICKETS = {}
for ticket, kinds in (
    (2.9, "牙签 饮用吸管 饮用水 便利贴 回形针 烘焙纸"),
    (4.9, "标签贴 书写笔 杯垫 灯泡 棉质护理用品 烘焙膨松剂 订书器"),
    (6.9, "椰子水 气泡水 乳饮 薄脆饼 糖品 糖果 便当容器 冰格 唇妆 牙刷 纸本文具"),
    (7.9, "曲奇 燕麦饮 果品 果蔬饮 面包 面食 杂豆 面粉 饼干 食醋 清洁剂 垃圾袋 信封 文件夹 手机保护袋"),
    (9.9, "调味料 复合调味料 香辛调料 酱料 谷物早餐 混合零食 冰淇淋 清洁工具 清洁湿巾 家居清洁剂 洗衣清洁剂 书写纸 标签贴 抽屉收纳"),
    (12.9, "奶酪 黄油 奶油 沙拉调味 草莓果酱 蜂蜜 坚果 蔬菜制品 食用油 橄榄油 巧克力 坚果酱 保鲜袋 密封罐 围巾 运动头巾 托特包 证件套"),
    (14.9, "书立 旅行收纳 手机壳 手套 帽子 漱口护理 洗发露 护发素 太阳镜 电脑配件 数码配件"),
    (19.9, "防晒用品 保湿护理 洗护发用品 购物袋 化妆收纳袋 水壶 镜头滤镜 鼠标 旅行分装袋 烘焙模具"),
    (24, "宠物衣物 训练弹力带 靠垫 窗帘 保温瓶 收纳篮 电话设备 插线板"),
    (29, "蓝牙音箱 奶瓶 画框 瑜伽垫 台灯 营地灯 手袋 钱包 凉鞋 斜挎包 手拿包 女式浅口鞋 地毯衬垫"),
    (39, "双肩包 学生双肩包 电热水壶 键盘 乐福鞋 一脚蹬凉鞋 船鞋"),
    (49, "切尔西靴 芭蕾平底鞋 布洛克鞋 耳机 牛津鞋"),
    (69, "靴子 短靴 运动鞋 休闲运动鞋 纸尿裤 烤面包机"),
    (99, "扶手椅 拉杆行李箱 拉杆旅行箱 行李箱 户外保温箱 电饭煲"),
    (169, "搅拌机 料理搅拌器 储物柜 餐桌 旋转椅 电脑转椅 边几 书架 斗柜 床头板"),
    (299, "平台床 床架 床 投影幕布 床垫"),
    (549, "双人沙发 沙发床 沙发 组合沙发 双层床 冰箱"),
):
    for kind in kinds.split():
        TYPE_TICKETS[kind] = ticket


def price_tag(value):
    """Small items use 0.1 yuan precision, larger tickets whole yuan."""
    if value < 20:
        return max(0.9, math.floor(value * 10 + 1e-6) / 10)
    return int(math.floor(value + 1e-6))


# Product heads take priority over incidental components and bad machine translations.
# A floor lamp supplied with an LED bulb is priced as a lamp; an air conditioner is
# not a hair conditioner even when an imported category says so.
HEAD_RULES = [
    (599, r"便携式空调|窗式空调|窗户安装空调|窗口安装空调|air conditioner|portable air condition|window.mounted air condition"),
    (89, r"台式.*烤箱|toaster oven"), (59, r"面包机|bread maker"), (39, r"烤面包机|多士炉|toaster\b"),
    (45, r"榨汁杯|搅拌机(?!替换)|stand blender|countertop blender"), (89, r"气泡水机|soda maker"),
    (69, r"咖啡机(?!滤|配件|清洁)|coffee maker"), (55, r"电视壁挂.*支架|TV wall mount|TV.*wall.mount|wall mount.*TV"),
    (59, r"落地灯|floor lamp"), (28, r"台灯|桌灯|desk lamp|table lamp"), (45, r"吊灯|ceiling pendant|pendant light"),
    (29, r"台式风扇|桌面风扇|desk fan|desktop fan"), (39, r"游戏手柄|有线手柄|wireless controller|wired controller"),
    (49, r"键盘[与及和].*鼠标|keyboard and (?:wireless )?mouse|蓝牙键盘及鼠标垫"),
    (19, r"面包刀|bread knife"), (29, r"浴室硬件套装|bathroom hardware set"),
    (25, r"靠垫收纳盒|cushion storage"), (32, r"皮面托特包|皮革旅行工具袋|leather tote"),
]
HEAD_RULES = [(ticket, re.compile(pattern, re.I)) for ticket, pattern in HEAD_RULES]



def group_type_ticket(item, basis):
    department = item.get("department", "")
    title = item.get("title", "").split(" · ")[0]
    english = item.get("nameEn", "")
    kind = item.get("specs", {}).get("商品类型", "")
    text = f"{title} {english}"
    if department == "图书阅读":
        # Common trade paperback formats. A change of cover does not add a premium.
        if re.search(r"moby.dick|middlemarch|war and peace|les misérables", english, re.I):
            return 17.9
        if re.search(r"pride and prejudice|jane eyre", english, re.I):
            return 12.9
        return price_tag(8 + min(6, max(0, (basis - 26) / 10)))
    if department == "艺术装饰":
        dimensions = re.findall(r"[\d.]+", item["specs"]["成品纸张尺寸"])
        area = float(dimensions[0]) * float(dimensions[1])
        return price_tag(4.5 + area * 0.0055)
    primary = title + " " + re.split(r"\b(?:with|includes?|including)\b|[,;]", english, maxsplit=1, flags=re.I)[0]
    for ticket, pattern in HEAD_RULES:
        if pattern.search(primary):
            return ticket
    if kind in {"键盘", "游戏手柄", "落地灯", "台灯"}:
        return {"键盘": 39, "游戏手柄": 39, "落地灯": 59, "台灯": 28}[kind]
    for ticket, pattern in RULES:
        if pattern.search(primary):
            return ticket
    # Solid precious metal pieces and plated costume jewelry are different goods.
    if kind in {"戒指","手链","耳钉","耳环","吊坠项链","项链","首饰","吊坠","耳圈","镶石耳钉","垂坠耳环","时尚戒指","耳饰","首饰组合"}:
        if re.search(r"(?:10|14|18)\s*k(?:\b|t|金)|(?:10|14|18)\s*k\s*(gold|yellow|white|黄金)", text, re.I) and not re.search(r"plated|tone|镀", text, re.I):
            return max(65, basis * 0.65)
        return 29 if re.search(r"sterling|925|纯银", text, re.I) else 14.9
    return TYPE_TICKETS.get(kind)


# These products are ordinarily sold as individual pieces or sealed units. Counted
# contents such as sheets of paper, grams, or 168 nappies are not retail multipacks.
MULTIPACK = re.compile(r"\bpack of (\d{1,3})\b|\b(\d{1,3})[- ]pack\b|(\d{1,3})\s*(?:瓶装|袋装|盒装|罐装|支装)")

def pack_count(item):
    text = (item.get("nameEn", "") + " " + item["title"]).lower()
    match = MULTIPACK.search(text)
    if not match:
        return 1
    return max(1, int(next(value for value in match.groups() if value)))


def single_price(item, basis):
    if item["id"] in ITEM_TICKETS:
        return ITEM_TICKETS[item["id"]]
    ticket = group_type_ticket(item, basis)
    if item.get("department") in {"图书阅读", "艺术装饰"}:
        return price_tag(min(basis * 0.78, ticket))
    if ticket is None:
        return price_tag(basis * DEPARTMENT_FACTOR.get(item.get("department"), 0.40))
    # Design differences affect price slightly; implausible importer prices cannot
    # turn an inexpensive mouse or hub into a four-figure purchase.
    if not item.get("family"):
        count = pack_count(item)
        if count > 1:
            ticket *= count ** 0.8
    ratio = max(0.86, min(1.13, (basis / max(ticket * 2.3, 1)) ** 0.18))
    return price_tag(min(basis * 0.77, ticket * ratio))


# Explicit supplier variants whose imported prices do not follow their contents.
# Keys are option values, so reordering the catalog never changes an offer.
OPTION_PRICES = {
    "ABOV-14CA0358481A": {"Twin XL": 315, "Full": 349},
    "ABOV-43926F2B5769": {"夸脱袋 · 40 只": 7.9, "加仑袋 · 30 只": 8.9},
    "ABOV-10EB00391C62": {"镍色 · 双杆": 35, "深古铜色 · 双杆": 35, "镍色 · 单杆": 21, "深古铜色 · 单杆": 21},
    "ABOV-BA192EFE89B4": {"1 L · 6 瓶装": 29, "1 L · 单瓶": 5.9},
    "ABOV-B20A81147544": {"23.6 fl oz": 1.5, "128 fl oz": 6.9},
    "ABOV-45FF9E8C5FFF": {"8.5 fl oz · 单瓶": 3.9, "8.5 fl oz · 4 瓶装": 13.9},
    "ABOV-7BEFE71AACBD": {"钢色 · 40 mm": 9.9, "镀玫瑰金 · 70 mm": 12.9},
    "ABOV-BB05690C1F18": {"36 英寸": 32, "16 英寸": 19},
    "ABOV-63058D0FFD4C": {"混合尺寸 · 15 件装": 26, "中号 · 5 件装": 11.9},
    "ABOV-E0262954BD44": {"红色 · 20 英尺 / 210 灯": 16.9, "蓝色 · 40 英尺 / 420 灯": 29, "白色 · 20 英尺 / 210 灯": 16.9},
    "ABOV-B269609A5BC5": {"绿色 · 26 英寸": 115, "灰色 · 21 与 30 英寸套装": 198, "蓝色 · 20 英寸": 89},
    "ABOV-0C6F846000EF": {"镍色 · 双杆": 35, "深古铜色 · 双杆": 35, "镍色 · 单杆": 21, "深古铜色 · 单杆": 21},
    "ABOV-BB2212D55248": {"蓝色 · 6 英寸": 12.9, "珊瑚粉 · 7.5 英寸": 16.9, "云白 · 6 英寸": 12.9},
    "ABOV-7D456BD8AF41": {"红色 · 4 × 6 英尺": 89, "红色 · 5 × 8 英尺": 139},
    "ABOV-573961A0FFAF": {"S · 黑色 · 1,000 只": 39, "XXL · 浅蓝 · 900 只": 35},
    "ABOV-4C36ACBD7E70": {"绿色 · 两件套": 169, "橙色 · 55 与 78 cm 套装": 169, "日落色 · 两件套": 169, "黑色 · 27.2 英寸": 109},
    "ABOV-A18D884AC2D5": {"黑红 · 4 件装": 42, "白色": 12.9},
    "ABOV-B0CD62D6FB3C": {"100 × 70 cm · 红色": 16.9, "70 × 50 cm · 藏蓝 / 水绿": 10.9, "70 × 50 cm · 宝蓝 / 红色": 10.9},
    "ABOV-CC17C11BC2B6": {"银色 · 5 mm": 18.9, "镀玫瑰金 · 10 mm": 27},
    "ABOV-EE96B63761C0": {"保鲜袋 150 只 + 夸脱冷冻袋 120 只": 15.9, "保鲜袋 150 只 + 加仑冷冻袋 90 只": 17.9},
    "ABOV-4DC5AA798330": {"黑色 · 双杆": 35, "黑色 · 单杆": 21},
    "ABOV-0A72949E8DF7": {"藏蓝 · 20 与 28 英寸套装": 158, "粉色 · 55 cm": 85},
    "ABOV-359683A0B486": {"50.7 fl oz": 3.5, "16.9 fl oz": 1.5},
    "ABOV-1563FF0B3F7A": {"镍色 · 双杆": 35, "深古铜色 · 双杆": 35, "镍色 · 单杆": 21},
    "ABOV-D7D160CA5318": {"绿色 · 21.8 英寸": 89, "蓝色 · 24 英寸": 99},
    "ABOV-EEB76890E8C1": {"18 cm · 单只": 29, "两件套": 49},
    "ABOV-BA52ABA22E2E": {"4 fl oz": 6.9, "16 oz": 19.9},
    "ABOV-F667D88F718B": {"紫色 · 28 英寸": 115, "灰色 · 两件套": 178, "紫色 · 24 英寸": 99},
    "ABOV-47E70BB9BE3F": {"蓝色 · 双包装": 1.9, "黑绳蓝球 · 50 条装": 23, "红绳蓝球 · 双包装": 1.9, "红绳黑球 · 双包装": 1.9},
    "ABOV-304574FEBC62": {"铜色 · 3 只装": 16.9, "银色 · 单只": 6.9},
    "ABOV-347A49A6B0ED": {"蓝色 · 7 件套": 15.9, "透明 · 3 件套": 7.9},
    "ABOV-32A63F7BF325": {"黑色 · 两件套": 169, "紫色 · 23 英寸": 89, "红色 · 25 英寸": 99},
    "ABOV-BFB4A7399AB2": {"3/16 英寸气泡 · 175 英尺卷": 13.9, "1/2 英寸气泡 · 65 英尺卷": 11.9},
    "ABOV-AB522A96A942": {"1 加仑": 16.9, "半加仑": 9.9},
    "ABOV-32FA223E1786": {"亮铬色 · 50 个": 37, "油擦古铜色 · 10 个": 8.9},
    "ABOV-2F01B9A7FD24": {"夸脱袋 · 50 只": 8.9, "加仑袋 · 40 只": 9.9},
    "ABOV-91DAF5E26F16": {"1 加仑": 16.9, "半加仑": 9.9},
    "ABOV-193B7909486A": {"1 L · 单瓶": 5.9, "1 L · 4 瓶装": 19.9},
    "ABOV-F454B4CE0A47": {"1 L · 单瓶": 4.9, "1 L · 双瓶": 8.9},
    "ABOV-38175F0B618B": {"总高 41 英寸": 89, "总高 37 英寸": 79},
    "ABOV-D360C8401B70": {"青棕 · 183 × 80 × 0.6 cm": 27, "紫粉 · 183 × 66 × 0.6 cm": 22},
    "ABOV-2200845D1F0A": {"5 × 8 英尺": 139, "4 × 6 英尺": 89},
    "ABOV-272A4AAB3FBF": {"1 L": 11.9, "500 mL": 6.9},
    "ABOV-162BF2DB5492": {"拉丝镍色 · 50 个": 39, "油擦古铜色 · 10 个": 9.9},
    "ABOV-469EC07C31C7": {"Full / Queen · 金色叉纹": 39, "Twin / Twin XL · 鲑粉叉纹": 29, "Twin / Twin XL · 浅粉花卉": 29},
    "ABOV-05D2D3CE90E8": {"500 g": 12.9, "100 g × 7 袋": 16.9},
    "ABOV-BB6184B7EF24": {"1 L 规格": 11.9, "500 mL 规格": 6.9},
    "ABOV-9313D1A3515F": {"镀铂金 · 8 mm": 32, "镀玫瑰金 · 5 mm": 24, "镀黄金 · 5 mm": 24},
    "ABOV-51291DFBE977": {"250 g": 6.9, "500 g": 11.9},
    "ABOV-D8EBA336225F": {"特大尺寸": 29, "标准尺寸": 19.9},
    "ABOV-E2B10C779AA7": {"Full": 315, "Twin": 259},
    "ABOV-EB42245FCB87": {"1 L": 11.9, "500 mL": 6.9},
    "ABOV-213864E3B498": {"30 英寸 · 双只装": 119, "24 英寸 · 双只装": 99},
}


def price_series(group):
    first = group[0]
    section, number = first["family"].split("-")
    entry = SERIES[section][int(number) - 1]
    for article in group:
        # Each family has five documented sizes and two pack counts. Clothing fit
        # does not cost more just because it is a larger size.
        step = int(article["model"].rsplit("-", 1)[1][:-1]) - 1
        if first["family"] in {"WE-01", "WE-02", "WE-03", "WA-04"}:
            step = 0
        # Weights and power banks grow materially faster than a width adjustment.
        if first["family"] in {"FT-04", "FT-05"}:
            weight = float(re.search(r"[\d.]+", article["size"]).group())
            single = price_tag(2 + weight * (4.9 if first["family"] == "FT-04" else 5.25))
        else:
            single = price_tag(entry + step * max(0.35, entry * 0.135))
        article["price"] = single if article["pack"] == 1 else price_tag(single * 1.82)


def membership_price_fen(reference_fen):
    return (reference_fen * 3 + 2) // 5


def apply_prices(catalog):
    groups = defaultdict(list)
    for item in catalog:
        if item.get("deliveryType") == "official":
            reference_fen = item.get("official", {}).get("priceFen")
            if reference_fen is not None:
                item["price"] = membership_price_fen(reference_fen) / 100
            continue
        # This internal design basis is not a comparison/strike-through price. It
        # also freezes the historical demand distribution when the sales price moves.
        item.setdefault("priceBasis", item["price"])
        groups[item.get("family") or item["id"]].append(item)
    for key, group in groups.items():
        if group[0].get("pack") and isinstance(key, str) and key.split("-")[0] in SERIES:
            price_series(group)
        elif key in OPTION_PRICES:
            for item in group:
                item["price"] = OPTION_PRICES[key][item["option"]]
        elif len(group) > 1 and not str(key).startswith("print-"):
            # Colour, letter, stone colour and ordinary footwear sizes share a ticket.
            representative = min(group, key=lambda x: x["id"])
            basis = median(p["priceBasis"] for p in group)
            common = price_tag(min(single_price(representative, basis), min(p["priceBasis"] for p in group) * 0.78))
            for item in group:
                item["price"] = common
        else:
            for item in group:
                item["price"] = single_price(item, item["priceBasis"])
        if any(not 0 < item["price"] < item["priceBasis"] for item in group):
            raise ValueError(f"Invalid assortment price in {key}")
    return catalog
