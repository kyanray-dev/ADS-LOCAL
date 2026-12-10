"""Rebuild the COASTFIELD assortment from its product designs.

The first 12 listings are hand-authored in catalog.json. Subsequent designs use
the assortment, standalone, essentials, food and service product tables. Preserve section and row positions
when editing these tables to keep order and attribution IDs stable.
"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog_pricing import apply_prices

ROOT = Path(__file__).resolve().parent
SHOP = ROOT / "public" / "shop"
SOURCE = ROOT / "shop_assortment.txt"
DISTINCT = ROOT / "shop_distinct.txt"
DISTINCT_SPECS = ROOT / "shop_distinct_specs.txt"
CATEGORY_BATCHES = (
    ("essentials", "shop_essentials.json"),
    ("market", "shop_foods.json"),
    ("market", "shop_brand_memberships.json"),
    ("market", "shop_services.json"),
)
CATALOG = SHOP / "catalog.json"
PHOTO_DIRECTORY = "/shop/images/assortment"
SECTION_CODES = {"camp": "CA", "water": "WA", "drink": "DR", "coffee": "CF", "kitchen": "KT",
                 "storage": "ST", "textile": "TX", "paper": "PA", "wear": "WE",
                 "camera": "PH", "fitness": "FT", "tech": "TE"}

SEARCH_TERMS = """
折叠手机 游戏手机 三防手机 阅读手机 迷你主机 台式电脑 工作站电脑 创作笔记本 触控笔记本 笔记本电脑
一体机电脑 安卓平板 平板电脑 电子纸手写板 数位板 绘画板 固态硬盘 网络存储 光驱 硬盘盒 激光笔 散热器
旅行键盘 U盘 USB切换器 键盘套 条形音响 头戴式耳机 降噪耳机 耳夹耳机 骨传导耳机 监听耳塞 黑胶唱机
磁带播放机 收音机 CD播放器 书架音箱 投影仪 投影幕 摄像头 麦克风 混音器 环灯 相纸打印机 胶片相机
电子相框 摄影转盘 摄影背包 稳定器 自拍支架 路由器 信号扩展器 网络交换机 智能插座 插排 灯带 门铃
传感器 温湿度计 质量监测器 门锁 挂锁 漏水探测器 窗帘电机 卷帘机 监控摄像头 标签打印机 闹钟 气象站
吸尘器 扫地机器人 洗地机 清洁机 清洁枪 挂烫机 电熨斗 毛球修剪器 鞋底烘干器 擦窗器 高压喷壶 皮鞋护理机
循环扇 桌面风扇 电风扇 吊扇灯 取暖器 暖气片 空气净化器 除湿机 加湿器 暖风机 移动空调 排气扇 冷风扇
制冰机 冷藏柜 冷藏箱 烘衣架 咖啡机 意式咖啡机 美式咖啡机 奶泡机 冷萃咖啡器 电水壶 饮水机 多士炉 吐司机
三明治机 打蛋器 揉面机 料理机 搅拌棒 榨汁机 榨汁杯 电蒸锅 空气炸锅 蒸烤一体机 烤箱 电饭煲 压力锅 酸奶机
薄饼机 华夫饼机 气泡水机 封口机 洗碗机 汤锅 炖锅 奶锅 煎锅 炒锅 玉子烧锅 蒸笼 烤皿 刨丝板 磨刀器
压蒜器 擀面杖 披萨切刀 压面机 削皮刀 挤汁夹 煎鱼夹 牛排盘 拉面碗 点心碟 冷汤碗 餐具 筷子 冰勺
香槟杯 威士忌杯 调味瓶 油醋壶 盐罐 胡椒研磨器 黄油碟 果盘 沙拉碗 点心架 醒酒瓶 杯架 便当盒 餐巾架
茉莉米 藜麦 全麦面包粉 燕麦米 乌冬面 意大利面 面疙瘩 核桃油 橄榄油 芝麻油 山茶油 意面酱 芥末酱 海盐
咖喱 干菌 鹰嘴豆 黄桃罐头 玉米罐头 高汤包 曲奇 麦芽糖 黑巧克力 酸奶脆片 山楂条 琥珀核桃 蚕豆 米饼
玉米片 鹰嘴豆 脆丁 燕麦棒 果泥 果干 华夫饼 海苔 薯条 果冻 软糖 白巧克力 糯米小方 茉莉茶 乌龙茶
玄米茶 红茶 茶饼 茶包 洛神茶 姜黄饮 可可粉 早餐粉 拿铁粉 挂耳咖啡 无咖啡因咖啡豆 冷萃茶 椰子水
金桔蜜 柚子蜜 气泡饮 荔枝苏打 菠萝汁 苹果汁 燕麦奶 燕麦饮 杏仁露 抹茶粉 菊花膏 卸妆膏 卸妆水 洁面泡沫
洁面啫喱 洁面粉 保湿喷雾 精华水 面霜 防晒乳 眼部凝露 护肤油 唇膜 磨膏 防晒棒 面膜 泥膜 洁面纸
美容滚轮 刮痧板 洁面腕带 面扑 洗脸发箍 挤膏器 气垫粉底 口红 唇蜜 腮红 修容盘 眼影 眼线液 眉笔
睫毛夹 睫毛膏 散粉 粉饼 美妆蛋 粉底刷 腮红刷 化妆刷 棉签 化妆镜 化妆包 卸甲棉 洗发皂 洗发露 发膜
护发膜 护发精油 发绳 防静电梳 头皮刷 吹风机 电推剪 直发器 卷发棒 浴刷 浴球 沐浴盐 沐浴露 润肤乳
牙刷杯 电动牙刷 冲牙器 牙刷 舌苔刷 漱口杯 足底滚轮 双人沙发 模块沙发 阅读椅 摇椅 脚凳 边几 茶几
茶桌 餐桌 餐椅 换鞋凳 电视柜 书架 边桌 吧台凳 餐边柜 玄关柜 花架 床垫 床笠 枕芯 颈椎枕 抱枕
腰枕 凉被 冬被 午睡毯 床单 被套 四件套 儿童睡袋 床架 折叠床 儿童床 梳妆桌 床头柜 遮光帘 睡眠眼罩
衣帽架 吊灯 落地灯 壁灯 唤醒灯 融蜡灯 脚灯 地毯 挂钟 桌钟 烛台 花瓶 花器 陶罐 风铃 置物架 书立
化妆收纳 首饰收纳 衣物收纳 压缩袋 收纳盒 鞋盒 鞋架 排钩 挂架 分隔板 晾衣架 除尘掸 簸箕 行李秤
垃圾桶 厨余桶 花洒 顶喷 龙头 喷枪 地漏 马桶刷 浴帘 浴帘杆 晒鞋架 洗衣篮 洗衣袋 针线包 烘衣球
开信器 碎纸机 装订机 打孔器 裁纸机 塑封机 扫描仪 打印机 中性笔 钢笔 自动铅笔 圆珠笔 笔筒 荧光笔
直尺 桌垫 白板 计时器 计算器 数字小键盘 键盘托 升降桌 食谱 图鉴 词卡 练习册 练字册 书签 阅读支架
水彩 水粉 彩铅 马克笔 水彩笔 画架 画布 橡皮砖 刺绣绷圈 蜡烛材料 颜料粉 牛仔外套 粗花呢外套 风衣
羊毛大衣 棉马甲 打底衫 针织吊带 雪纺衫 开衫 西装裤 牛仔裤 直筒裤 亚麻短裤 半身裙 长裙 连衣裙 连身裤
家居套装 工装夹克 夹克 背心 毛衣 摇粒绒 连帽衫 休闲衬衫 短袖 西装外套 浴袍 睡衣 泳裤 步行鞋
训练鞋 跑鞋 帆布鞋 乐福鞋 德比鞋 牛津鞋 板鞋 芭蕾舞鞋 玛丽珍鞋 凉鞋 拖鞋 徒步靴 雨靴 切尔西靴
旅行鞋 安全鞋 手拿包 手提包 医生包 腰包 钱包 登机箱 拉杆箱 行李箱 公文包 便当包 证件夹 眼镜盒
项链 锁骨链 吊坠 耳圈 耳钉 耳环 胸针 发簪 抓夹 发箍 对戒 戒指 腕表 手表 手链 手镯 手环 袖扣 怀表
奶瓶 学饮杯 辅食碗 围兜 奶粉盒 妈咪包 口水巾 儿童推车 浴巾 尿布垫 餐椅 爬行地垫 安全角 积木
七巧板 拼图 万花筒 火车玩具 玩具咖啡机 绒玩偶 涂鸦板 玩具琴 策略棋 猫碗 慢食碗 宠物饮水机 狗碗
投喂器 存粮桶 宠物窝 猫吊床 猫抓板 猫砂盆 猫砂垫 猫砂铲 宠物梳 指甲剪 胸背带 牵引带 航空箱 逗猫棒
飞盘 磨牙玩具 鱼缸 虾缸 过滤器 气泵 氧气石 水温计 鱼粮器 水草镊 沉木 水族灯 龟晒台 仓鼠窝
仓鼠跑轮 鸟食罐 花盆 育苗盘 育苗盆 浇水喷壶 园艺铲 修枝剪 园艺手套 矮花架 种植标签 滴灌 草坪耙
路径灯 堆肥桶 棘轮扳手 螺丝刀 六角匙 电批 电钻 充气机 虎钳 镊钳 水泵钳 钢丝剪 剥线钳 胶锤 羊角锤
手动钉枪 钢锯 手锯 木工尺 卷尺 激光水平仪 数显卡尺 伸缩梯 胎压表 停车警示牌 洗车手套 自行车锁
自行车铃 篮球 足球 排球 网球拍 匹克球拍 羽毛球网 羽毛球拍 羽毛球 乒乓球拍 充气泵 跨栏 护膝 护腕
俯卧撑架 引体向上器 健腹轮 平衡盘 骑行头盔 秒表 尤克里里 木吉他 电吉他 电贝司 电子琴 数码钢琴 手风琴
口琴 陶笛 葫芦丝 竖笛 拇指琴 手鼓 三角铃 谱架 变调夹 拨片 调音器 节拍器 练习垫 鼓机
""".split()
TITLE_ALIASES = {
    "窄边安卓平板": ["平板电脑"], "小型家用投影仪": ["家用投影仪"],
    "磁吸相册电子画框": ["电子相框"], "复古多士炉": ["吐司机"],
    "三明治压烤机": ["三明治机"], "小型电饭煲": ["家用电饭锅", "电饭锅"],
    "双人可折叠睡眠沙发": ["双人沙发", "折叠沙发", "沙发床"],
    "厚格立体冬季纤维被": ["冬被"], "棉柔暗花四件床笠组": ["床上四件套", "四件套"],
    "柔软双把学饮杯": ["儿童吸管杯"], "便携干袋妈咪背包": ["妈咪包"],
    "双坡猫抓磨爪板": ["猫抓板"],
    "弯颈铜色手持喷壶": ["浇水壶", "园艺喷壶"], "激光十字吊顶定位器": ["激光水平仪"],
    "门框短杆免螺丝引体器": ["引体向上器"], "多扣可弯网眼骑行盔": ["骑行头盔"],
    "量杯翻口存粮桶": ["猫粮收纳"], "指纹加密随身 U 盘": ["U盘", "指纹U盘"],
    "薄款防风直筒风衣": ["女士风衣"], "有机棉胸袋圆领短袖": ["男士T恤"],
}
TITLE_EXCLUDES = {
    "半自动家用意式咖啡机": ["咖啡机滤网", "咖啡机滤芯", "咖啡机配件", "咖啡机清洁片"],
}


def design_rows():
    for line in SOURCE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            collection, section = line[1:-1].split(" ")
            index = 0
            continue
        yield collection, section, index, line.split("|")
        index += 1


def series_options(collection, section, index, fields):
    name, english, kind, material, color, spec_label, sizes, base, detail, usage, keywords = fields
    sizes = sizes.split("/")
    if len(set(sizes)) != 5:
        raise ValueError(f"{name} requires five distinct specifications")
    family = f"{SECTION_CODES[section]}-{index + 1:02}"
    keywords = list(dict.fromkeys([*keywords.split("/"), kind, f"{name}{kind}", family]))
    price_step = max(2, round(int(base) * 0.11))
    photo = f"{PHOTO_DIRECTORY}/{section}-{index + 1:02}.webp"
    for size_index, size in enumerate(sizes):
        for pack in (1, 2):
            option = f"{size} · {['单组装', '双组装'][pack - 1]}"
            # ID blocks leave room to add designs in a section without moving others.
            number = 3000 + list(SECTION_CODES).index(section) * 1000 + index * 20 + size_index * 2 + pack - 1
            single_price = int(base) + size_index * price_step
            yield {
                "id": number,
                "category": f"{collection}-{kind}",
                "collection": collection,
                "family": family,
                "familyName": f"{name} {kind}",
                "title": f"{name} {kind} {option}",
                "nameEn": english,
                "description": f"{spec_label} {size}。{detail}",
                "story": f"{usage}这一款采用{material}，为 {size} 规格。",
                "features": [detail, usage],
                "specs": {spec_label: size, "主要材质": material, "配色": color,
                          "包装": f"{pack} 组同款同规格"},
                "includes": f"{kind} × {pack} 组，均为 {size} 规格",
                "price": single_price if pack == 1 else round(single_price * 1.86),
                "model": f"{family}-{size_index + 1}{'S' if pack == 1 else 'D'}",
                "color": color,
                "size": size,
                "pack": pack,
                "option": option,
                "featured": size_index == 2 and pack == 1,
                "image": photo,
                "keywords": keywords,
            }


def standalone_products():
    profiles = {}
    for row in DISTINCT_SPECS.read_text(encoding="utf-8").splitlines():
        key, label, usage, specs, prices = row.split("|")
        profiles[key] = label, usage, specs.split("/"), [int(value) for value in prices.split()]
    sections = DISTINCT.read_text(encoding="utf-8").strip()[1:].split("\n[")
    for section_index, section in enumerate(sections, 1):
        header, *rows = section.splitlines()
        key, department, collection = header.removesuffix("]").split("|")
        if len(rows) != 25:
            raise ValueError(f"{key} requires 25 independent products")
        for index, row in enumerate(rows, 1):
            title, _photography_subject, *manual = row.split("|")
            model = f"DS-{section_index:02}{index:02}"
            if manual:
                summary, value = manual
                summary = summary.rstrip("。") + "。"
                spec_name = "结构特点"
                spec = summary.removesuffix("。")
                usage = ""
                price = int(value)
            else:
                spec_name, usage, specs, prices = profiles[key]
                spec, price = specs[index - 1], prices[index - 1]
                summary = f"{title}，{spec}。"
            keywords = list(dict.fromkeys([title, *(word for word in SEARCH_TERMS if word in title),
                                           *TITLE_ALIASES.get(title, [])]))
            yield {
                "id": 30000 + section_index * 100 + index,
                "category": f"{collection}-{title}",
                "department": department,
                "collection": collection,
                "edition": "standalone",
                "title": title,
                "description": summary,
                "story": f"{summary}{usage}",
                "features": [spec, usage] if usage else [spec],
                "specs": {spec_name: spec, "商品编号": model},
                "includes": f"{title} × 1",
                "price": price,
                "model": model,
                "color": "图片所示",
                "image": f"/shop/images/standalone/{key}-{index:02}.webp",
                "keywords": keywords,
                **({"excludes": TITLE_EXCLUDES[title]} if title in TITLE_EXCLUDES else {}),
            }


def main():
    source = json.loads(CATALOG.read_text(encoding="utf-8"))
    featured = [item for item in source if "family" not in item and "edition" not in item]
    expanded = [item for item in source if item.get("edition") in {"expansion", "discovery"}]
    variants = [item for row in design_rows() for item in series_options(*row)]
    independent = list(standalone_products())
    additions = [
        dict(item, edition=edition)
        for edition, filename in CATEGORY_BATCHES
        for item in json.loads((ROOT / filename).read_text(encoding="utf-8"))
    ]
    catalog = [*featured, *variants, *independent, *expanded, *additions]
    if (len(variants) < 1000 or len({item["id"] for item in catalog}) != len(catalog)
            or len({item["title"] for item in independent}) != len(independent) or len(independent) < 900):
        raise ValueError("Catalog requires original listings, unique IDs and at least 900 distinct new products")
    missing = {item["image"] for item in catalog if not (SHOP / item["image"].removeprefix("/shop/")).is_file()}
    if missing:
        raise FileNotFoundError(f"Missing series photographs: {', '.join(sorted(missing))}")
    apply_prices(catalog)
    lines = (json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in catalog)
    with TemporaryDirectory(dir=SHOP) as staging:
        staged = Path(staging) / CATALOG.name
        staged.write_text("[\n" + ",\n".join(lines) + "\n]\n", encoding="utf-8")
        staged.chmod(CATALOG.stat().st_mode & 0o777)
        staged.replace(CATALOG)
    print(f"{len(featured)} original listings, {len(variants)} new listings, "
          f"{len({item['family'] for item in variants})} series, {len(independent)} standalone designs, "
          f"{len(expanded)} imported listings, {len(additions)} curated listings")


if __name__ == "__main__":
    main()
