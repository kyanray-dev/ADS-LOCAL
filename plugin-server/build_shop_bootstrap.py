"""Build versioned, browser/file-compatible storefront resources from the full catalogue."""
import hashlib
import json
import re
from html import escape
from pathlib import Path
from urllib.parse import quote

SHOP = Path(__file__).resolve().parent / 'public' / 'shop'
SHARDS = 128
PICKS = [31504, 2005, 31024, 32605, 30601, 31207, 3062472113487, 32901]
LEGACY_DEPARTMENTS = {
    '随行数码': '数码家电', '日用器皿': '厨房餐饮', '咖啡茶事': '厨房餐饮', '厨房烘焙': '厨房餐饮',
    '家居织物': '家居生活', '家居收纳': '家居生活', '日常选物': '办公文创', '穿着配件': '服饰箱包',
    '摄影配件': '数码家电', '水上装备': '运动娱乐', '野外生活': '运动娱乐', '运动训练': '运动娱乐',
}
# Storefront aisles use the existing collection names so saved filters and product links stay valid.
SHOPPING_CATEGORIES = {
    '手机数码': ('手机电脑', '随行数码', '影音摄影', '摄影与录音', '摄影配件', '音视频设备',
             '影音与游戏配件', '屏幕与保护配件', '配件与供电', '充电与电源', '影音安装'),
    '电脑办公': ('移动与桌面设备', '键盘与电脑外设', '办公设备', '文具与文件', '书写与桌面整理',
             '桌面整理', '打印与包装耗材', '绘画手工', '日常选物'),
    '家用电器': ('厨房小家电', '台面小家电', '清洁电器', '温控与家电', '舒适环境', '清洁与环境电器', '智能家居'),
    '家居日用': ('家居收纳', '收纳清洁', '卧室床品', '布艺与床品', '家居织物', '卫浴洗衣',
             '卫浴收纳', '卫浴与清洁', '清洁与洗涤', '地毯地垫', '购物与搬运', '缝纫与服装工具'),
    '家具灯饰': ('客厅家具', '客厅沙发', '沙发与座椅', '桌柜与架', '床架与床屏', '床垫与软垫',
             '脚凳与长凳', '吧台与工作凳', '灯具软装', '灯具光源', '墙饰与摆件', '窗饰与摆件'),
    '厨具餐具': ('锅具刀具', '烹饪器具', '炖煮与备餐', '厨房烘焙', '烘焙模具', '餐桌器物',
             '杯盘与餐具', '便当与杯碗', '日用器皿', '咖啡茶事', '餐饮收纳'),
    '食品饮料': ('零食甜点', '坚果糖点', '薯片与脆食', '烘焙小食', '零食与食材', '茶饮冲调', '咖啡与饮品',
             '咖啡调饮', '米面粮油', '粮油调味', '烘焙原料与调味', '香辛料与调味', '冷藏与乳品', '果酱与抹酱',
             '五谷杂粮', '早餐冲调', '方便速食', '中式酱料', '山海干货', '豆制品', '地方食材', '常温即食菜',
             '汤羹汤料', '海味零食', '中式糕点', '中式烘焙原料'),
    '品牌会员': ('影视会员', '音乐会员', '办公订阅', '云存储会员'),
    '数字服务': ('数字模板', '效率工具'),
    '服饰鞋靴': ('女装', '男装', '连体衣与内搭', '服装与配件', '穿着配件', '领带与配饰',
             '鞋履', '日常鞋履', '皮靴与短靴', '凉鞋与便鞋'),
    '箱包皮具': ('随身包袋', '双肩与通勤', '手袋旅行', '行李与旅行箱', '箱包旅行'),
    '珠宝配饰': ('首饰腕表', '时尚首饰', '耳环与耳饰', '戒指与指环', '饰品陈列与配件'),
    '美妆个护': ('护肤保养', '彩妆工具', '化妆工具与彩妆', '洗护用品', '洗护口腔', '口腔清洁', '剃须与理容', '日常个人清洁'),
    '母婴玩具': ('母婴用品', '喂养与出行', '婴儿穿衣', '婴童纺织', '益智玩具', '启蒙与拼搭', '育儿与玩具'),
    '运动户外': ('运动器材', '运动训练', '健身球类', '运动穿戴', '户外宿营与训练', '野外生活', '水上装备'),
    '宠物生活': ('猫狗用品', '水族小宠', '宠物玩具', '宠物服饰与猫砂', '宠物用品'),
    '园艺花卉': ('花园种植', '花器与种植', '绿植与庭院'),
    '五金建材': ('家装工具', '家装五金', '维修与安装工具', '水暖配件', '门窗配件'),
    '汽车用品': ('汽车通勤', '驾乘内饰', '车辆配件'),
    '图书阅读': ('经典小说', '侦探推理', '科幻小说', '奇幻文学', '儿童文学', '历史小说', '爱情小说',
             '冒险小说', '短篇小说', '悬疑文学', '海洋文学', '喜剧作品', '讽刺文学', '诗歌', '戏剧剧本',
             '传记与回忆录', '哲学思想', '思想与文化', '人文非虚构', '旅行与探险', '图书学习'),
    '艺术装饰': ('油画经典', '水彩与水粉', '墨彩作品', '古典摄影', '纸本素描', '木版艺术',
             '铜版与凹版', '石版画', '纸上版画', '绘画精选'),
    '乐器文娱': ('乐器爱好', '乐器周边', '音乐与桌面游戏'),
}
FIELDS = ['id', 'title', 'price', 'image', 'collection', 'department', 'edition', 'family',
          'familyName', 'option', 'featured', 'priceBasis', 'brand', 'color', 'deliveryType', 'service', 'priceNote']


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def general_shelf_order(products):
    return sorted(products, key=lambda p: p['collection'] == '水上装备')


def brand_values(product):
    specs = product.get('specs', {})
    return [x for x in [product.get('brand'), specs.get('品牌'), specs.get('原始商品品牌')] if x]


def search_fields(product):
    # Keep the original field boundaries. Brand normalization and numeric matching are
    # shared with the browser so drawing a search result cannot change its semantics.
    return [' '.join(str(product.get(k, '')) for k in ('title', 'familyName', 'option', 'nameEn', 'model')),
            ' '.join(brand_values(product)),
            ' '.join([product.get('category', ''), product.get('description', ''), *product.get('keywords', [])])]


def lightweight(product):
    row = [product.get(key) for key in FIELDS]
    row[FIELDS.index('brand')] = next(iter(brand_values(product)), None)
    row[FIELDS.index('image')] = product['image'].removeprefix('/shop/')
    while row[-1] is None:
        row.pop()
    return row


def build(shop=SHOP):
    raw = (shop / 'catalog.json').read_bytes()
    revision = hashlib.sha256(Path(__file__).read_bytes() + raw).hexdigest()[:16]
    dest = shop / 'data' / revision
    dest.mkdir(parents=True, exist_ok=True)
    products = json.loads(raw)
    image_paths = {photo['image'] for p in products for photo in (p, *p.get('gallery', []))}
    for image in image_paths:
        if not image.startswith('/shop/images/') or not (shop / image.removeprefix('/shop/')).is_file():
            raise ValueError(f'Unpackaged catalogue image: {image}')
    groups = {}
    for p in products:
        groups.setdefault(p.get('family', p['id']), []).append(p)
    reps = [next((v for v in group if v.get('featured')), group[0]) for group in groups.values()]
    departments = dict.fromkeys(p['department'] for p in products if p.get('department'))

    def department(p):
        return p.get('department') or LEGACY_DEPARTMENTS.get(p['collection'], p['collection'])

    for p in products:
        departments.setdefault(department(p))
    inventory = {p['collection']: department(p) for p in products}
    aisles = {label: [name for name in leaves if name in inventory]
              for label, leaves in SHOPPING_CATEGORIES.items()}
    category_of = {name: label for label, leaves in aisles.items() for name in leaves}
    if len(category_of) != sum(len(leaves) for leaves in aisles.values()):
        raise ValueError('A stocked collection is listed more than once in SHOPPING_CATEGORIES')
    # Newly stocked collections remain discoverable before their merchandising group is assigned.
    for name, fallback in inventory.items():
        if name not in category_of:
            aisles.setdefault(fallback, []).append(name)
            category_of[name] = fallback
    navigation = [{'label': label, 'collections': leaves} for label, leaves in aisles.items() if leaves]
    stocked_editions = {p.get('edition') for p in products}
    edition = next((key for key in ('market', 'essentials', 'discovery') if key in stocked_editions), 'expansion')

    def featured(records, limit):
        buckets = {d: [] for d in departments}
        for p in general_shelf_order(records):
            buckets[department(p)].append(p['id'])
        return [items[i] for i in range(limit) for items in buckets.values() if i < len(items)][:limit]

    by_id = {p['id']: p for p in products}
    pick_keys = {by_id[i].get('family', i) for i in PICKS if i in by_id}
    arrivals = featured((p for p in reps if p.get('edition') == edition and p.get('family', p['id']) not in pick_keys), 8)
    first = featured(reps, 24)
    seed_keys = pick_keys | {by_id[i].get('family', i) for i in first + arrivals}
    partitions = [[] for _ in range(SHARDS)]
    overrides = {}
    for group in groups.values():
        bucket = group[0]['id'] % SHARDS
        for p in group:
            partitions[bucket].append(p)
            if p['id'] % SHARDS != bucket:
                overrides[p['id']] = bucket

    def write(name, content):
        path = dest / name
        data = content.encode('utf-8')
        if not path.exists() or path.read_bytes() != data:
            path.write_bytes(data)

    def part(name, records):
        write(name + '.js', f'window.CoastfieldData.receive("{revision}","{name}",' + compact(records) + ');\n')

    # Most shopper navigation is a single channel, new arrivals or a collection.
    # Cache its exact first page and count without loading the general filter index.
    channels = {}
    pages = {}
    buckets = {}
    category_buckets = {group['label']: {} for group in navigation}
    for product in products:
        department_name = department(product)
        collection = product['collection']
        keys = [(department_name, '', ''), ('', collection, ''), (department_name, collection, '')]
        if product.get('edition'):
            keys.append(('', '', product['edition']))
        family = product.get('family', product['id'])
        destinations = [buckets.setdefault(key, {}) for key in keys]
        destinations.append(category_buckets[category_of[collection]])
        for bucket in destinations:
            if family not in bucket or (product.get('featured') and not bucket[family].get('featured')):
                bucket[family] = product

    def channel_page(bucket, spread=False):
        ids = featured(bucket.values(), 24) if spread else [x['id'] for x in general_shelf_order(bucket.values())[:24]]
        signature = (len(bucket), tuple(ids))
        if signature not in pages:
            name = 'channel-' + str(len(pages))
            keys = dict.fromkeys(by_id[i].get('family', i) for i in ids)
            rows = [lightweight(p) for key in keys for p in groups[key]]
            part(name, {'first': ids, 'total': len(bucket), 'rows': rows})
            pages[signature] = name
        return pages[signature]

    for key, bucket in buckets.items():
        channels['\n'.join(key)] = channel_page(bucket, spread=bool(key[2]))
    category_channels = {label: channel_page(bucket) for label, bucket in category_buckets.items()}

    boot = {'channels': channels, 'revision': revision, 'shards': SHARDS, 'overrides': overrides,
            'navigation': navigation, 'categoryChannels': category_channels,
            'fields': FIELDS, 'departments': list(departments), 'edition': edition,
            'picks': [i for i in PICKS if i in by_id], 'arrivals': arrivals, 'first': first,
            'total': len(reps), 'rows': [lightweight(v) for k,g in groups.items() if k in seed_keys for v in g]}
    write('bootstrap.js', 'window.COASTFIELD_BOOT=' + compact(boot) + ';\n')

    part('browse', [lightweight(p) for p in products])
    part('search', [search_fields(p) for p in products])
    for i, records in enumerate(partitions):
        part('detail-' + str(i), records)

    # Each client loads catalogue and runtime resources belonging to its own release.
    index = shop / 'index.html'
    html = index.read_text()
    links = [f'<a href="/shop/?category={quote(label, safe="")}#catalog" data-route>{escape(label)}</a>'
             for label in category_channels]
    fallback = '\n' + '\n'.join('              ' + link for link in links) + '\n            '
    html = re.sub(r'(<div class="category-fallback">).*?(</div>)',
                  lambda m: m[1] + fallback + m[2], html, flags=re.S)
    html = re.sub(r'/shop/data/[\w-]+/bootstrap\.js', f'/shop/data/{revision}/bootstrap.js', html)
    html = re.sub(r'href="/shop/\?edition=[\w-]+#catalog" data-route data-newest',
                  f'href="/shop/?edition={edition}#catalog" data-route data-newest', html)
    def version_asset(match):
        name = match[1]
        stamp = hashlib.sha256((shop / name).read_bytes()).hexdigest()[:12]
        return f'/shop/{name}?v={stamp}'
    html = re.sub(r'/shop/([\w-]+\.(?:css|js))\?v=[\w-]+', version_asset, html)
    if index.read_text() != html:
        index.write_text(html)
    return dest


if __name__ == '__main__':
    print(build())
