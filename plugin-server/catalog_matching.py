"""Keyword matching shared by both ad entry points."""

from dataclasses import dataclass
from collections import Counter, defaultdict
from math import log1p
import re
import unicodedata

from shop_inventory import CATALOG, get_product

MAX_QUERY_CHARS = 1500

SERIES: dict[str, list[dict]] = {}
for ad in CATALOG:
    SERIES.setdefault(ad.get("family", str(ad["id"])), []).append(ad)

REPRESENTATIVES = {
    key: next((ad for ad in options if ad.get("featured")), options[0])
    for key, options in SERIES.items()
}
KEYWORD_INDEX: dict[str, set[str]] = {}
for key, ad in REPRESENTATIVES.items():
    for kw in [*ad.get("keywords", ()), ad.get("familyName") or ad["title"], ad.get("nameEn", "")]:
        if len(kw) >= 2 and not (len(kw) == 2 and kw.isascii()):
            KEYWORD_INDEX.setdefault(kw.casefold(), set()).add(key)

# At request time inspect only keywords that share a prefix with the input.
KEYWORDS_BY_PREFIX = defaultdict(list)
for keyword in KEYWORD_INDEX:
    KEYWORDS_BY_PREFIX[keyword[:2]].append(keyword)

# Index every SKU title, including non-featured sizes whose wording differs from
# the family name. Commercial framing is evaluated separately from this identity.
TITLE_INDEX = defaultdict(list)
TITLE_LOOKUP = {}
ORIGINAL_TITLES = {}
for item in CATALOG:
    title = item["title"].strip().casefold()
    if len(title) >= 2:
        TITLE_INDEX[title[:2]].append((title, item))
        TITLE_LOOKUP.setdefault(title, item)
        ORIGINAL_TITLES.setdefault(item["title"].strip(), item)


def title_matches(text):
    matches = []
    for prefix in {text[i:i + 2] for i in range(len(text) - 1)}:
        matches.extend((title, row) for title, row in TITLE_INDEX.get(prefix, ()) if mentions_keyword(text, title))
    longest = max((len(title) for title, _ in matches), default=0)
    return [row for title, row in matches if len(title) == longest]


MODEL_OPTIONS = {ad["model"].casefold(): ad for ad in CATALOG}
# A model code identifies one exact SKU, including the original short model codes.
MODEL_PREFIXES = {model.split("-", 1)[0] for model in MODEL_OPTIONS}
MODEL_CODE = re.compile(r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, sorted(MODEL_PREFIXES))) +
                        r")(?:-[a-z0-9]+)+(?![a-z0-9-])")
SKU_REFERENCE = re.compile(r"(?:(?<![a-z0-9_])sku\s*(?:[:：#号]\s*)?|商品编号\s*[:：#]?\s*)([0-9]+)(?![a-z0-9])", re.I)


def search_terms(text):
    """Catalog words in Latin scripts and adjacent Chinese characters."""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    terms = {run[i:i + 2] for run in re.findall(r"[\u3400-\u9fff]+", normalized) for i in range(len(run) - 1)}
    terms.update(re.findall(r"(?<![a-z0-9])[a-z][a-z0-9]{1,}(?![a-z0-9])", normalized))
    return terms.difference({"an", "and", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with"})


# The model can only choose a product recalled from this query. All editions use
# the same index, with rare title words contributing more than a broad department.
TERM_FAMILIES = defaultdict(list)
for key, item in REPRESENTATIVES.items():
    identity = " ".join([item["title"], item.get("nameEn", ""), item["category"],
                         item["collection"], *item.get("keywords", ())])
    for term in search_terms(identity):
        TERM_FAMILIES[term].append(key)
TERM_WEIGHTS = {term: log1p(len(REPRESENTATIVES) / len(keys)) for term, keys in TERM_FAMILIES.items()}


PURCHASE_VERB = r"^(?:(?:请问|可以|麻烦|帮我|给我|请|我))*(?:想买|要买|购买|买|推荐|选购|挑选|入手|想找)"
CLASSIFIER = r"(?:一?[个件款台部副本套只张把种]|一些|几款)"
PURCHASE_START = re.compile(PURCHASE_VERB)
OPTIONAL_CLASSIFIER = re.compile(r"^" + CLASSIFIER)
PURCHASE_PREFIX = re.compile(PURCHASE_VERB + CLASSIFIER + "?")


def title_lookup(text):
    return ORIGINAL_TITLES.get(text) or TITLE_LOOKUP.get(text.casefold())


def literal_product(text):
    # “想买个护用品” starts with the title 个护用品, not a classifier 个.
    subject = text.strip()
    row = title_lookup(subject)
    prefix = PURCHASE_START.match(subject)
    if row or not prefix:
        return row
    subject = subject[prefix.end():].strip()
    return title_lookup(subject) or title_lookup(OPTIONAL_CLASSIFIER.sub("", subject, count=1).strip())


def explicit_reference(text):
    """Return (was specified, canonical product) without substituting another SKU."""
    product = literal_product(text)
    if product is not None:
        return True, product
    sku = SKU_REFERENCE.search(text)
    if sku:
        digits = sku.group(1)
        product = get_product(int(digits)) if len(digits) <= 15 and not digits.startswith("0") else None
        return True, product
    code = MODEL_CODE.search(text.casefold())
    if code:
        return True, MODEL_OPTIONS.get(code.group())
    return False, None


COMMERCIAL_SIGNAL_RE = re.compile(
    r"(想买|要买|买|购买|下单|入手|换一?个|换一?台|推荐|怎么选|哪[个款家种].*好|"
    r"对比|比较|价格|多少钱|优惠|折扣|预订|订购|性价比|值得入|选购|挑选|"
    r"选哪|哪里有卖|哪里卖|哪里能买|预算|开通|充值|续费|续期|续订)"
)
GENERIC_AD_KEYWORDS = {
    "推荐",
    "品牌",
    "价格",
    "优惠",
    "活动",
    "购买",
    "下单",
    "团购",
    "套餐",
    "服务",
    "官网",
    "平台",
    "排行",
    "测评",
    "攻略",
    "怎么选",
    "哪家好",
    "附近",
    "预约",
    "预订",
    "折扣",
    "正品",
    "售后",
    "体验",
    "会员",
    "新品",
    "方案",
    "比较",
    "工具",
    "软件",
}
# The end of a merchandise name usually identifies the object in Chinese. Index
# these once so longer requests with qualifiers can distinguish a headset from
# generic headphones, or a coffee scale from the beans it weighs.
NOUN_FAMILIES = defaultdict(list)
# Colloquial heads such as “装相机的包” can be a single character. Limit
# single-character indexing to concrete objects to avoid arbitrary suffix hits.
SHORT_HEADS = set("包袋杯瓶盒箱架垫枕鞋布灯秤锅盆碗刷带伞料")
for key, row in REPRESENTATIVES.items():
    name = (row.get("familyName") or row["title"]).casefold().split(" · ")[0]
    name = re.split(r"(?:\s+[-–]|适用于|\s+(?:附带|带|配|含)|\s+[黑白红橙黄绿蓝紫粉灰棕金银米]色)", name, maxsplit=1)[0]
    nouns = set()
    for label in (name, row.get("specs", {}).get("商品类型", "")):
        tail = re.search(r"[\u3400-\u9fff]+$", label)
        if tail:
            if tail[0][-1] in SHORT_HEADS:
                nouns.add(tail[0][-1])
            nouns.update(tail[0][-size:] for size in range(2, min(len(tail[0]), 12) + 1))
    for noun in nouns:
        NOUN_FAMILIES[noun].append(key)


# Expand a shopping use case into catalog nouns, never hardcoded SKU IDs.
# A purpose can imply several kinds of merchandise and is only a model hint.
LISTEN = r"(?:听歌|听音乐|听书|听播客)"
SPORT = r"(?:跑步|跑马拉松|运动|健身|骑行)"
QUIET = (r"(?:(?:隔绝|隔离|隔开|屏蔽|过滤|阻隔|挡住|降低|减少|消除|不想听到)"
         r".{0,12}(?:声音|说话声|杂音|噪音|噪声)|(?:周围|地铁|办公室).{0,8}太吵)")
USE_CASES = (
    (re.compile(r"(?:奶瓶|奶液|母乳).{0,16}(?:加热|回温|温热)|(?:加热|温热|暖一?下).{0,8}(?:奶瓶|奶液|母乳)"),
     ("温奶器", "暖奶器")),
    (re.compile(r"^(?=.*(?:窗户|墙壁|房门|隔音墙|机房))(?=.*(?:隔音|吸音|" + QUIET + r"))", re.S),
     ("隔音条", "隔音窗帘", "吸音板", "隔音板", "隔音棉")),
    (re.compile(QUIET), ("降噪耳机", "隔音耳罩")),
    (re.compile(SPORT + r".{0,12}" + LISTEN + "|" + LISTEN + r".{0,12}" + SPORT), ("运动耳机",)),
    (re.compile(r"通勤.{0,12}" + LISTEN + "|" + LISTEN + r".{0,12}通勤"), ("通勤耳机", "降噪耳机")),
    (re.compile(LISTEN), ("无线耳机", "降噪耳机", "运动耳机", "耳机")),
    (re.compile(r"站.{0,6}水(?:面|上).{0,6}(?:划|滑行)|站着划水"), ("桨板",)),
    (re.compile(r"(?:露营|帐篷|营地).{0,10}(?:照明|照亮)|照亮.{0,6}(?:帐篷|营地)"), ("露营灯",)),
    (re.compile(r"手机.{0,8}(?:没电|电量不够|电量不足)|外出.{0,6}给手机充电"), ("充电宝", "移动电源")),
)
USE_CASE_FAMILIES = {
    noun: tuple(sorted(set(NOUN_FAMILIES.get(noun, ())) | KEYWORD_INDEX.get(noun, set()),
                       key=lambda key: REPRESENTATIVES[key]["id"]))
    for _, nouns in USE_CASES for noun in nouns
}
USE_CASE_TERMS = {
    key: search_terms(" ".join((p["title"], p.get("description", ""), p.get("story", ""))))
    for keys in USE_CASE_FAMILIES.values() for key in keys for p in (REPRESENTATIVES[key],)
}
EAR_PROTECTION = re.compile(r"noise[- ]?(?:reduc|cancel)|hearing protection|ear defenders?|safety ear[- ]?muffs?|"
                            r"ear protection.{0,24}(?:safety|noise|shooting)|防噪音|听力保护|隔音降噪", re.I)


def supports_purpose(row, noun):
    if noun != "隔音耳罩":
        return True
    # Some imported items share a translated category with hearing protectors
    # but their source names identify winter ear warmers or other accessories.
    evidence = " ".join((row.get("nameEn", ""), row.get("description", ""), row.get("story", ""),
                         *row.get("features", ())))
    return bool(EAR_PROTECTION.search(evidence))


def purpose_candidates(text):
    for pattern, nouns in USE_CASES:
        if pattern.search(text):
            # An explicit object wins over what its intended use happens to
            # suggest (a speaker for music is a different product from earbuds).
            ending = text.rstrip("。！？!?吗呢吧 ")
            for size in range(min(len(ending), 12), 1, -1):
                noun = ending[-size:]
                if noun in GENERIC_HEADS:
                    break
                if noun in NOUN_FAMILIES:
                    return named_families(noun), False
            terms = search_terms(text)
            ranked = {}
            for order, noun in enumerate(nouns):
                for key in USE_CASE_FAMILIES[noun]:
                    if not supports_purpose(REPRESENTATIVES[key], noun):
                        continue
                    rank = (len(terms & USE_CASE_TERMS[key]), -order, -REPRESENTATIVES[key]["id"])
                    if key not in ranked or rank > ranked[key]:
                        ranked[key] = rank
            rows = [REPRESENTATIVES[key] for key in sorted(ranked, key=ranked.get, reverse=True)]
            # Without a concrete listening context, several product types could
            # fit; only a responding model may choose from that generic list.
            return rows, pattern.pattern != LISTEN
    return None, False


def named_families(noun):
    return [REPRESENTATIVES[key] for key in NOUN_FAMILIES.get(noun, ())]


HEAD_ALIASES = {"杯子": "杯", "盒子": "盒", "箱子": "箱", "袋子": "袋", "架子": "架",
                "鞋子": "鞋", "枕头": "枕", "刷子": "刷", "垫子": "垫"}
GENERIC_HEADS = {"设备", "装备", "东西", "商品", "用品", "产品", "工具", "方案", "选择",
                 "机器", "装置", "器具", "物件"}
# Each pair maps a requested property to positive evidence in the Chinese or
# original-language listing. Title overlap alone cannot establish these claims.
PROPERTY_RULES = (
    (r"雨天|下雨|雨季|防雨|防泼水", r"防雨|防水(?!台)|防泼水|拒水|雨罩|雨衣|waterproof|water.resistant|rain\s?(?:cover|proof|coat|fly|jacket)"),
    (r"潜水|浸水|浸没|泡水", r"潜水|可(?:以)?浸[水没]|支持浸[水没]|submersible|scuba|ipx[78]\b"),
    (r"静音|静声", r"静音|低噪|silent|quiet"),
    (r"无线", r"无线|蓝牙|wireless|bluetooth"),
    (r"usb[ -]?c|type[ -]?c", r"usb[ -]?c|type[ -]?c"),
    (r"出风口", r"出风口|air[ -]?vent"),
    (r"锥形", r"锥形|圆锥|conical|cone"),
    (r"单风扇", r"单风扇|single[ -]?fan"),
    (r"拍视频|拍摄视频|拍短视频", r"拍摄|自拍|直播|photograph|selfie|vlog|video recording"),
    (r"给手机充电", r"给手机充电|手机充电|为手机.{0,3}充电|无线充电|phone charg|wireless charg"),
    (r"塑料", r"塑料|聚丙烯|聚乙烯|plastic|polypropylene|polyethylene|\b(?:pp|pe|abs)\b"),
    (r"不锈钢", r"不锈钢|stainless"),
    (r"硅胶", r"硅胶|silicone"),
    (r"布面", r"布面|棉布|织物|\bcloth\b|fabric"),
    (r"自粘", r"自粘|自黏|背胶|self[ -]?adhesive"),
    (r"卷口|卷顶", r"卷口|卷顶|roll[ -]?top"),
    (r"软木", r"软木|\bcork\b"),
    (r"双格|两格|双室", r"双格|两格|双室|双隔层|2\s*(?:格|个分区|compartments)"),
    (r"冲泡|焖泡", r"冲泡|焖泡|冲调|热水.{0,8}泡|沸水.{0,8}泡"),
    (r"即食|开袋(?:就|即|可)吃", r"开袋即食|即食|直接(?:食用|吃)|拆袋.{0,5}吃|ready.to.eat"),
    (r"(?:小米|红米|xiaomi|redmi)\s*.{0,8}(?:手机|耳机|平板|手环|路由器|电视|手表|贴膜|保护壳)",
     r"小米|红米|xiaomi|redmi"),
)
# A device or its contents can be a compatibility condition (“装电脑的包”).
# A bare “笔记本” is ambiguous; “笔记本散热” identifies the device.
COMPATIBILITY = (
    (r"笔记本电脑|电脑|笔电|笔记本(?=散热|充电)", r"电脑|笔电|laptop|notebook computer|macbook"),
    (r"相机|单反", r"相机|单反|摄影|camera|dslr"),
    (r"手机", r"手机|iphone|smartphone|mobile phone|cell phone"),
    (r"咖啡(?:豆)?", r"咖啡|coffee|espresso"),
    (r"眼镜", r"眼镜|镜片|eyeglass|spectacles"),
    (r"首饰|珠宝", r"首饰|珠宝|jewel"),
    (r"黑胶|唱片", r"黑胶|唱片|vinyl|record cleaning"),
    (r"奶瓶", r"奶瓶|baby bottle|feeding bottle"),
    (r"罐盖|瓶盖", r"开盖|开罐|罐盖|瓶盖|jar (?:lid|opener)"),
    (r"书脊|书背|修书", r"书脊|书背|修书|book (?:binding|repair)|bookbinding"),
    (LISTEN, r"音乐|音频|耳机|音箱|音响|播放器|扬声器|speaker|headphone"),
)


def product_evidence(item):
    fields = (item["title"], item.get("nameEn", ""), *item.get("keywords", ()),
              item.get("description", ""), *item.get("features", ()), *item.get("specs", {}).values())
    evidence = " ".join(map(str, fields)).casefold()
    # A care warning such as “不可浸水” is not evidence of immersion support.
    return re.sub(r"(?:不支持|不适合|不具备|不适用|不防|不可|不能|无法|禁止|不建议)[^，。；;,.]{0,14}", " ", evidence)


LAPTOP_INCHES = re.compile(r'(?<![\d.])(\d{1,2}(?:\.\d+)?)\s*[- ]?(?:英寸|寸|inch(?:es)?\b|")', re.I)


def fits_laptop(item, size):
    # “43 × 28 × 16 cm” gives bag dimensions, not a laptop compatibility claim.
    fields = [item["title"], item.get("nameEn", "")]
    fields.extend(str(v) for k, v in item.get("specs", {}).items() if re.search(r"电脑|笔记本|适配", k))
    sizes = [float(m[1]) for field in fields for m in LAPTOP_INCHES.finditer(field)
             if not re.search(r"[x×]\s*$", field[:m.start()], re.I)]
    laptop_mentioned = re.search(r"笔记本|电脑|笔电|laptop|macbook", " ".join(fields), re.I)
    return bool(laptop_mentioned and sizes) and max(sizes) >= size


def qualified_object_rows(text):
    """Bind modifiers to the thing being bought before searching related products."""
    required = [pattern for trigger, pattern in PROPERTY_RULES if re.search(trigger, text)]
    if re.search(r"防水(?!台)", text) and not re.search(r"雨天|下雨|雨季|防雨", text):
        required.append(r"防水(?!台)|waterproof")
    # Wearing glasses describes the shopper, not an accessory for glasses.
    device_context = re.sub(r"(?:戴着?|佩戴)眼镜", "", text)
    requested_inches = LAPTOP_INCHES.search(text) if re.search(r"电脑|笔记本|笔电", text) else None
    has_property = bool(required or requested_inches)
    for trigger, evidence in COMPATIBILITY:
        if re.search(trigger, device_context):
            required.append(evidence)
    clauses = re.split(r"[，,、。；;！？!?\n]", text)
    # In “自己手冲咖啡，想买锥形滤纸” the purchase clause supplies the object.
    for clause in sorted(clauses, key=lambda part: not PURCHASE_START.match(part.strip())):
        phrase = clause.strip()
        for pattern in (PRICE_RANGE, MAX_PRICE, PRICE_BELOW, MIN_PRICE, STRICT_CEILING):
            phrase = pattern.sub(" ", phrase)
        phrase = re.sub(r"(?:怎么选|哪款好|哪个好|有推荐吗|求推荐|推荐一下|[吗呢吧\s])+$", "", phrase)
        modifier, separator, tail = phrase.rpartition("的")
        if not separator:
            if not has_property and not (len(clauses) > 1 and PURCHASE_START.match(phrase)):
                continue
            tail = phrase
        if not tail or any(tail.endswith(word) for word in GENERIC_HEADS):
            continue
        # Occasion adjectives may be present in specs rather than a title,
        # e.g. a “通勤双肩包” can be listed as “卷口电脑双肩包”.
        tail = re.sub(r"^(?:通勤|家用|户外|便携|商务|防雨|防水|布面)+", "", tail)
        # The longest stock object name at the end of the noun phrase wins.
        # A keyword elsewhere in a modifier (e.g. “相机”) cannot become its head.
        noun = None
        for size in range(min(len(tail), 12), 0, -1):
            ending = tail[-size:]
            name = HEAD_ALIASES.get(ending, ending)
            if name in NOUN_FAMILIES or name in KEYWORD_INDEX and name not in GENERIC_AD_KEYWORDS:
                noun = name
                break
        if noun is None:
            # An explicit unknown target must not fall back to its modifier.
            if separator and re.fullmatch(r"[\u3400-\u9fff]{1,8}", tail):
                return []
            continue
        keys = set(NOUN_FAMILIES.get(noun, ())) | KEYWORD_INDEX.get(noun, set())
        query_terms = search_terms(text)
        # In an explicit “X 用的 Y” request, require evidence of the job as
        # well as Y. This also handles purposes outside our synonym list.
        purpose_terms = set()
        if separator and not required:
            goal = re.search(r"(?:用来|用于|拿来|可以|能够|能)([\u3400-\u9fff]+)$", modifier)
            if goal:
                purpose_terms = search_terms(goal[1])
            elif modifier.endswith("用"):
                subject = PURCHASE_START.sub("", modifier[:-1])
                subject = OPTIONAL_CLASSIFIER.sub("", subject).removeprefix("给")
                purpose_terms = search_terms(subject)
        ranks = []
        laptop = requested_inches if noun.endswith(("包", "袋", "套", "架")) else None
        for key in keys:
            item = REPRESENTATIVES[key]
            if (noun.endswith(("外套", "衣", "鞋", "帽", "裤")) and "宠物" in item["collection"]
                    and not re.search(r"宠物|猫|狗|犬", text)):
                continue
            evidence = product_evidence(item)
            if any(not re.search(pattern, evidence) for pattern in required):
                continue
            if laptop and not fits_laptop(item, float(laptop[1])):
                continue
            evidence_terms = search_terms(evidence)
            if purpose_terms and not purpose_terms & evidence_terms:
                continue
            terms = query_terms & evidence_terms
            score = sum(TERM_WEIGHTS.get(term, 1) for term in sorted(terms))
            ranks.append((score, key))
        ranks.sort(key=lambda pair: (-pair[0], REPRESENTATIVES[pair[1]]["id"]))
        return [REPRESENTATIVES[key] for _, key in ranks]
    return None


def named_candidates(text):
    lowered = text.strip().casefold()
    exact = title_matches(lowered)
    prefix = PURCHASE_PREFIX.match(lowered)
    noun = lowered[prefix.end():].rstrip("。！？!?") if prefix else ""
    if not re.fullmatch(r"[\u3400-\u9fff]{2,30}", noun):
        noun = ""
    longest_keyword = max((len(kw) for kw in matching_keywords(lowered)), default=0)
    if exact:
        title_length = len(exact[0]["title"].strip())
        if title_length >= max(len(noun), longest_keyword):
            return exact
    if noun and noun not in KEYWORD_INDEX and noun in NOUN_FAMILIES:
        return named_families(noun)
    # Match a longer stock noun embedded in a qualified request; short suffixes
    # like “耳机” must not override a more specific alias such as “蓝牙耳机”.
    for length in range(min(12, len(lowered)), max(2, longest_keyword), -1):
        for at in range(len(lowered) - length + 1):
            candidate = lowered[at:at + length]
            if candidate in NOUN_FAMILIES:
                return named_families(candidate)
    return []


# Drop a genuinely unavailable request as a whole. Removing “尾鳍” from
# “买桨板尾鳍” would wrongly turn an accessory request into a paddleboard ad.
def excluded_phrase(term):
    prefix = max((kw for kw in KEYWORD_INDEX if term.startswith(kw) and len(kw) < len(term)),
                 key=len, default="")
    if not prefix:
        return re.escape(term)
    join = r"(?:的|专用的?|用的?|配套的?|[配买]一?[个张条副款件]?)?"
    return re.escape(prefix) + join + re.escape(term[len(prefix):])


UNAVAILABLE_TERMS = {
    term.casefold() for product in CATALOG for term in product.get("excludes", ())
} | {"酒店", "民宿", "保险", "机票", "贷款", "旅行团", "培训班", "培训课", "课程", "租赁", "租用", "维修"}
UNAVAILABLE_TERMS.difference_update(KEYWORD_INDEX)
# Some accessories excluded by a specific early listing are now sold in their own right.
UNAVAILABLE_TERMS = {noun for noun in UNAVAILABLE_TERMS if not named_families(noun)}
UNAVAILABLE_RE = re.compile("|".join(excluded_phrase(term) for term in sorted(UNAVAILABLE_TERMS, key=len, reverse=True)))
STOCKED_COMPOUNDS = tuple(kw for kw in KEYWORD_INDEX if UNAVAILABLE_RE.search(kw))
REQUEST_SEPARATOR = re.compile(r"[，,、。；;！？!?\n]|以及|同时|并且|还有|或者|[和与或]")
NEGATED_ITEM = re.compile(r"^(?:请|我|目前|暂时|现在|先|并)*(?:不要|不用推荐|不买|不需要|不想买|不考虑|已经有|已有)")


def mentions_keyword(text, keyword):
    if keyword.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(keyword) + r"(?![a-z0-9])", text) is not None
    return keyword in text


def matching_keywords(text):
    prefixes = {text[i:i + 2] for i in range(len(text) - 1)}
    return (kw for prefix in prefixes for kw in KEYWORDS_BY_PREFIX.get(prefix, ())
            if mentions_keyword(text, kw))


def has_unavailable_term(text):
    if re.search(r"(?:点|叫|订|配送)(?:一?份|一?个)?外卖|外卖(?:代点|配送|订餐|送上门|红包|优惠券)|外卖(?:吧|吗)?$", text):
        return True
    blocked = list(UNAVAILABLE_RE.finditer(text))
    if not blocked:
        return False
    stocked = [(hit.start(), hit.end()) for keyword in STOCKED_COMPOUNDS
               for hit in re.finditer(re.escape(keyword), text)]
    return any(not any(start <= match.start() and match.end() <= end for start, end in stocked)
               for match in blocked)


def filter_catalog_request(text: str) -> str:
    """Keep independently requested merchandise when another clause asks for an unavailable item."""
    if literal_product(text) is not None:
        return text
    parts = [part.strip() for part in REQUEST_SEPARATOR.split(text) if part.strip()]
    kept = [part for part in parts if not has_unavailable_term(part.casefold())
            and not NEGATED_ITEM.match(part) and explicit_reference(part) != (True, None)
            and requested_memberships(part.casefold()) != []]
    if len(kept) == len(parts):
        return text
    remainder = "、".join(kept)
    normalized = remainder.casefold()
    if not explicit_reference(normalized)[1] and not any(matching_keywords(normalized)):
        if not any(named_candidates("推荐" + part) for part in kept):
            return ""
    # “买桨板尾鳍和耳机” still expresses purchase intent for the surviving earphones.
    signal = COMMERCIAL_SIGNAL_RE.search(" ".join(part for part in parts if not NEGATED_ITEM.match(part)))
    if not signal and any(NEGATED_ITEM.match(part) for part in parts):
        return ""
    if signal and not COMMERCIAL_SIGNAL_RE.search(remainder):
        return signal.group() + remainder
    return remainder


MEASUREMENT = re.compile(r"(?<![a-z0-9.])(\d+(?:\.\d+)?(?:×\d+(?:\.\d+)?)*)"
                         r"(ml|l|mm|cm|kg|g|张|格|层)(?![a-z0-9])")


def compact_option(text):
    text = unicodedata.normalize("NFKC", text).casefold().replace("毫升", "ml").replace("升", "l")
    text = text.replace("厘米", "cm").replace("毫米", "mm")
    text = re.sub(r"(?<=\d)\s*[x*]\s*(?=\d)", "×", text)
    return re.sub(r"\s+", "", text)


# A family may stock a 6 L box and a 12 L box but no 3 L version. The
# SKU is selected before its price is checked; never advertise a default
# variant in place of an explicitly requested, unavailable size.
FAMILY_OPTIONS = {}
for family, products in SERIES.items():
    if not products[0].get("family"):
        continue
    field = "size" if "pack" in products[0] else "option"
    options = {p[field]: compact_option(p[field]) for p in products if p.get(field)}
    units = {m[2] for option in options.values() for m in MEASUREMENT.finditer(option)}
    labels = [(label, re.compile(r"(?<![a-z0-9.])" + re.escape(option) + r"(?![a-z0-9.])"))
              for label, option in sorted(options.items(), key=lambda pair: -len(pair[1]))]
    FAMILY_OPTIONS[family] = (field, units, labels)


def variant_for(product, text):
    product = get_product(product.get("id"))
    if product is None or not product.get("family"):
        return product
    family = product["family"]
    compact = compact_option(text)
    field, units, labels = FAMILY_OPTIONS[family]
    label = next((label for label, pattern in labels if pattern.search(compact)), None)
    if label is None and any(m[2] in units for m in MEASUREMENT.finditer(compact)):
        return None
    label = label or product.get(field)
    pack = product.get("pack")
    if pack is not None:
        if re.search(r"双组装|两组装|2组装|双份", compact):
            pack = 2
        elif re.search(r"单组装|一组装|1组装|单份", compact):
            pack = 1
    return next((p for p in SERIES[family] if p.get(field) == label and p.get("pack") == pack), None)


# Price constraints apply to the actual resolved SKU, including the pack/size.
PRICE_VALUE = r"([0-9]+(?:\.[0-9]+)?)"
PRICE_UNIT = r"\s*(?:元|块钱|块|人民币)?"
MAX_PRICE = re.compile(r"(?:预算(?:在|为|是)?|不(?:要)?超过|最多|至多|上限)\s*[¥￥]?\s*" + PRICE_VALUE + PRICE_UNIT)
STRICT_CEILING = re.compile(r"(?:低于|少于)\s*[¥￥]?\s*" + PRICE_VALUE + r"\s*(?:元|块|人民币)")
PRICE_BELOW = re.compile(PRICE_VALUE + PRICE_UNIT + r"\s*(?:以内|以下|封顶)")
MIN_PRICE = re.compile(PRICE_VALUE + PRICE_UNIT + r"\s*(?:以上|起步)")
PRICE_RANGE = re.compile(PRICE_VALUE + r"\s*(?:元|块)?\s*(?:至|到|[-~–])\s*" + PRICE_VALUE +
                         r"\s*(?:元|块|人民币)")
ACCESSORY = re.compile(r"充电[仓盒]|替换件|排水软管|清洁刷|保护套|替换滤芯")
NON_SHOPPING = re.compile(r"推荐(?:系统|算法|模型|引擎)|(?:如何|怎么)(?:设置|重置|修复|维修|恢复|编写|开发|实现|连接)|恢复出厂设置|(?:为什么|工作原理|使用教程)")
MODEL_CANDIDATE_LIMIT = 8

# Match brand and tier names from the stocked official subscriptions.
MEMBER_REQUEST = re.compile(r"会员|充值|代充|续费|续期|续订|订阅|[年月季周]卡|vip", re.I)
MEMBER_PLANS = tuple(p for p in CATALOG if p.get("deliveryType") == "official")
PLAN_IDS = {p["id"] for p in MEMBER_PLANS}
MEMBER_PERIOD = re.compile(r"(\d+|[一两二三六十]+)\s*(?:个|整)?\s*(天|日|周|星期|个月|月|季度|季|年)"
                           r"|(?:按|每|包)([周月季年])|([周月季年])(?:卡|度|费|付)")
PERIOD_DAYS = {"天": 1, "日": 1, "周": 7, "星期": 7, "月": 30, "个月": 30, "季度": 90, "季": 90, "年": 365}
MEMBER_FILLER = re.compile(
    r"我想|打算|我|请问|请|帮忙|帮我|麻烦|推荐|一个|一份|一张|个|张|份|想|需要|要|购买|买|"
    r"给|开通|开个|开|办理|办|代充|充值|续费|续期|续订|充|订阅|订购|订|会员卡?|vip|月卡|"
    r"平台|权益|服务|官方(?:网站|渠道|入口)?|官网|直充|正品|"
    r"哪里能|哪里|怎么|如何|可以|有没有|多少钱|价格|多少|的|了|吗|吧|[\s，,。！？!?、·/：:]+", re.I)
MEMBER_CATEGORIES = {
    "影视会员": ("影视", "视频", "追剧", "看剧", "看电影"),
    "音乐会员": ("音乐", "听歌"),
    "云存储会员": ("云存储", "网盘", "云盘"),
    "办公订阅": ("办公",),
}


PLAN_LABELS = tuple(
    (p, tuple(re.sub(r"\s+", "", label.casefold()) for label in (offer["brand"], *offer.get("aliases", ()))),
     tuple(re.sub(r"\s+", "", label.casefold()) for label in offer.get("planAliases", ())))
    for p in MEMBER_PLANS for offer in (p["official"],)
)
OFFICIAL_BRANDS = tuple(brand for _, names, _ in PLAN_LABELS for brand in names)


def requested_memberships(text):
    text = re.sub(r"\s+", "", text.casefold())
    if not MEMBER_REQUEST.search(text) and not any(brand in text for brand in OFFICIAL_BRANDS):
        return None
    # Ordinary goods for carrying membership cards are physical merchandise.
    if re.search(r"(?:会员卡|充值卡)(?:的)?(?:收纳|保护套|卡?[套包夹])", text):
        return None
    periods = []
    for match in MEMBER_PERIOD.finditer(text):
        number, unit, recurring, card = match.groups()
        card = card or recurring
        count = 1 if card else int(number) if number.isdecimal() else {
            "一": 1, "两": 2, "二": 2, "三": 3, "六": 6, "十": 10, "三十": 30,
        }.get(number, 0)
        factor = PERIOD_DAYS[card or unit]
        periods.append(count // 12 * 365 if factor == 30 and count and count % 12 == 0 else count * factor)
    remainder = MEMBER_PERIOD.sub(" ", text)
    remainder = MODEL_CODE.sub("", SKU_REFERENCE.sub("", remainder))
    for pattern in (PRICE_RANGE, STRICT_CEILING, MAX_PRICE, PRICE_BELOW, MIN_PRICE):
        remainder = pattern.sub(" ", remainder)
    known_brand = any(brand in text for brand in OFFICIAL_BRANDS)
    result = []
    for plan, brands, tiers in PLAN_LABELS:
        category_terms = MEMBER_CATEGORIES.get(plan["collection"], ())
        if known_brand and not any(brand in text for brand in brands):
            continue
        if not known_brand and not any(term in remainder for term in category_terms):
            continue
        available = plan["official"].get("durationsDays", ())
        if any(days not in available for days in periods):
            continue
        words = remainder
        for label in sorted(brands, key=len, reverse=True):
            words = words.replace(label, " ")
        for label in sorted((*tiers, *category_terms), key=len, reverse=True):
            words = words.replace(label, " ")
        if not MEMBER_FILLER.sub("", words):
            result.append(plan)
    return result


NET_AMOUNT = re.compile(r"(?<![\da-z.])(\d+(?:\.\d+)?|半|一|两)\s*"
                        r"(千克|公斤|毫升|公升|kg|ml|克|斤|升|g|l)(?![a-z])", re.I)
AMOUNT_UNITS = {"g": ("g", 1), "克": ("g", 1), "斤": ("g", 500), "千克": ("g", 1000),
                "公斤": ("g", 1000), "kg": ("g", 1000), "ml": ("ml", 1), "毫升": ("ml", 1),
                "升": ("ml", 1000), "公升": ("ml", 1000), "l": ("ml", 1000)}


def metric_amount(match):
    number, unit = match.groups()
    dimension, scale = AMOUNT_UNITS[unit.casefold()]
    value = {"半": .5, "一": 1, "两": 2}.get(number)
    return dimension, round((float(number) if value is None else value) * scale, 6)


def requested_amounts(text):
    result = []
    for match in NET_AMOUNT.finditer(text):
        dimension, value = metric_amount(match)
        before, after = text[:match.start()].rstrip(), text[match.end():].lstrip()
        lower, upper = value, value
        if before.endswith(("至少", "不少于", "不低于")) or after.startswith("以上"):
            upper = float("inf")
        elif before.endswith(("最多", "不超过", "至多")) or after.startswith(("以内", "以下")):
            lower = 0
        result.append((dimension, lower, upper))
    return result


def food_net_amount(item):
    specs = item.get("specs", {})
    label = next((value for key, value in specs.items() if key.startswith("净含量")), "")
    if not label and item.get("department") != "食品饮料":
        return None
    return [metric_amount(match) for match in NET_AMOUNT.finditer(str(label or item.get("option", "")))]


def is_food(item):
    return item.get("department") == "食品饮料" or "配料" in item.get("specs", {})


# Food labels identify ingredients, but an ingredient list alone cannot
# establish absence of cross-contact for an allergy.
ALLERGEN_NAMES = (
    r"牛奶|牛乳|奶粉|乳制品|奶制品|乳蛋白|乳清|黄油|奶油|乳糖|干酪|奶酪|(?<=无)奶|(?:含|[（、])乳",
    r"花生", r"芝麻", r"坚果|杏仁|核桃|榛子|腰果|开心果|扁桃仁|碧根果",
    r"鸡蛋|鸭蛋|禽蛋|蛋黄|蛋清|蛋液|鸡蛋白", r"大豆|黄豆|豆乳|豆制品|豆腐|豆浆|酱油",
    r"小麦|面粉|麸质|面筋|麦麸", r"虾|蟹|甲壳类", r"鱼", r"鱿鱼|贝类|软体动物",
)
FOOD_RESTRICTION = re.compile(r"(?<!不)过敏|不耐受|不含|无(?:奶|乳|蛋|花生|麸质|大豆|芝麻|坚果)|"
                              r"不要(?:含|加)?|不能吃|不想吃|不吃|不加|避开|避免")


def food_restrictions(text):
    restricted, allergy = set(), False
    for part in re.split(r"[，,。；;！？!?\n]", text):
        if not FOOD_RESTRICTION.search(part):
            continue
        strict = bool(re.search(r"(?<!不)过敏|不耐受", part))
        restrictions = {pattern for pattern in ALLERGEN_NAMES if re.search(pattern, part)}
        restricted.update(restrictions)
        if strict and not restrictions:
            restricted.add("未明确过敏原")
        allergy = allergy or strict
    return restricted, allergy


def matches_food_label(item, restrictions, allergy):
    specs = item.get("specs", {})
    if not is_food(item):
        return True
    ingredients, declaration = specs.get("配料", ""), specs.get("致敏原信息", "")
    if not ingredients or not declaration:
        return False
    for pattern in restrictions:
        absent = r"(?:不含|无)(?:" + pattern + ")"
        # A warning or conditional statement cannot serve as an absence claim.
        if allergy and (not re.fullmatch(absent, declaration.strip("。 "))
                        or re.search(r"可能|同线|交叉|无法|不能保证", declaration)):
            return False
        if re.search(pattern, ingredients) or re.search(pattern, re.sub(absent, "", declaration)):
            return False
    return True


@dataclass(frozen=True, slots=True)
class CatalogMatch:
    text: str
    direct: dict | None = None
    candidates: tuple = ()
    on_unavailable: dict | None = None

    def constrained_by(self, message):
        limits = product_constraints(query_excerpt(message).casefold())
        return CatalogMatch(self.text, self.direct if meets_constraints(self.direct, limits) else None,
                            tuple(p for p in self.candidates if meets_constraints(p, limits)),
                            self.on_unavailable if meets_constraints(self.on_unavailable, limits) else None)


@dataclass(frozen=True, slots=True)
class ProductConstraints:
    low_price: float
    high_price: float
    accessories: list
    excluded_terms: list
    amounts: list
    physical_only: bool
    digital_only: bool
    allergens: set
    allergy: bool
    edible_only: bool


def product_constraints(text):
    quantities = requested_amounts(text)
    allergens, allergy = food_restrictions(text)
    physical_only = bool(re.search(r"纸质|纸本|印刷本|实体(?:版|书|本|商品|计时器|番茄钟)", text))
    digital_only = bool(re.search(r"电子表格|电子模板|电子记账|电子账本|数字版|可下载的?|离线软件|打印模板", text))
    edible_only = bool(re.search(r"想吃|想喝", text))
    # “最多 500 克” describes a net quantity, not a ceiling in yuan.
    price_text = NET_AMOUNT.sub("", text)
    low, high = 0, float("inf")
    for match in PRICE_RANGE.finditer(price_text):
        low, high = max(low, float(match[1])), min(high, float(match[2]))
    # A range already includes its lower endpoint; do not also treat that as a ceiling.
    rest = PRICE_RANGE.sub("", price_text)
    for match in MIN_PRICE.finditer(rest):
        low = max(low, float(match[1]))
    rest = MIN_PRICE.sub("", rest)
    for match in STRICT_CEILING.finditer(rest):
        high = min(high, float(match[1]) - 0.01)
    for pattern in (MAX_PRICE, PRICE_BELOW):
        for match in pattern.finditer(rest):
            high = min(high, float(match[1]))
    accessories = []
    for match in ACCESSORY.finditer(text):
        before = text[:match.start()].rstrip()
        if before.endswith(("带", "赠", "配有", "包含")):
            continue
        # “耳机的充电仓” requests a case compatible with headphones. A generic
        # case or headphones merely supplied with a case cannot fulfill it.
        before = re.sub(r"(?:专用的?|用的?|配套的?|的)$", "", before)
        owner = next((before[-n:] for n in range(min(12, len(before)), 1, -1)
                      if before[-n:] in NOUN_FAMILIES or before[-n:] in KEYWORD_INDEX), "")
        if match[0] != "替换件" or not accessories:
            accessories.append((match[0], owner))
    excluded = [part.strip()[found.end():].strip() for part in REQUEST_SEPARATOR.split(text)
                if (found := NEGATED_ITEM.match(part.strip()))]
    return ProductConstraints(low, high, accessories, [term for term in excluded if term],
                              quantities, physical_only, digital_only, allergens, allergy, edible_only)


def meets_constraints(item, limits):
    if item is None:
        return False
    price = item.get("price")
    if price is None:
        if limits.low_price > 0 or limits.high_price != float("inf"):
            return False
    elif not limits.low_price <= price <= limits.high_price:
        return False
    if limits.edible_only and not is_food(item):
        return False
    digital = item.get("deliveryType") == "digital"
    if (limits.physical_only and digital) or (limits.digital_only and not digital):
        return False
    if limits.allergens and not matches_food_label(item, limits.allergens, limits.allergy):
        return False
    if limits.amounts:
        contents = food_net_amount(item)
        if contents is not None and not all(
            any(unit == dimension and lower <= value <= upper for unit, value in contents)
            for dimension, lower, upper in limits.amounts
        ):
            return False
    if not limits.accessories and not limits.excluded_terms:
        return True
    name = " ".join((item["title"], item.get("familyName", ""), *item.get("keywords", ()),
                     item.get("color", ""))).casefold()
    if any(term in name for term in limits.excluded_terms):
        return False
    compatible = name + " " + item.get("description", "").casefold()
    return all(part in name and owner in compatible for part, owner in limits.accessories)


def constrained_candidates(rows, text, limits):
    distinct = {}
    for row in rows:
        # Memberships are matched by provider, entitlement and duration above.
        # A generic alias such as “黄金” or “个人版” cannot advertise a plan.
        if row["id"] in PLAN_IDS:
            continue
        item = variant_for(row, text) if row.get("family") else row
        if meets_constraints(item, limits):
            distinct[item["id"]] = item
            if len(distinct) == MODEL_CANDIDATE_LIMIT:
                break
    return tuple(distinct.values())


def rank_aliases(text):
    scores = {}
    for kw in matching_keywords(text):
        if kw in GENERIC_AD_KEYWORDS:
            continue
        for key in KEYWORD_INDEX[kw]:
            row = REPRESENTATIVES[key]
            longest, count, in_title = scores.get(key, (0, 0, False))
            scores[key] = (max(longest, len(kw)), count + 1, in_title or kw in row["title"].casefold())
    if not scores:
        return ()
    longest = max(score[0] for score in scores.values())
    keys = [key for key in scores if scores[key][0] == longest]
    keys.sort(key=lambda key: (*scores[key], -REPRESENTATIVES[key]["id"]), reverse=True)
    return (REPRESENTATIVES[key] for key in keys)


RESOURCE_TERMS = {
    p["id"]: search_terms(" ".join((p["title"], *p.get("keywords", ()))))
    for p in CATALOG if p.get("service", {}).get("kind") == "resource"
}
RESOURCE_STOP = search_terms("购买 推荐 我想下载 电子表格 电子版 数字版 可下载的 离线软件 打印模板 清单模板")


def digital_resources(text, limits):
    terms = search_terms(text) - RESOURCE_STOP
    scored = [(len(terms & identity), sku) for sku, identity in RESOURCE_TERMS.items()]
    maximum = max((n for n, _ in scored), default=0)
    # Two matching Chinese bigrams anchor e.g. “旅行行程” or “家庭记账”.
    # A common word like “模板” must not decide between independent resources.
    return tuple(get_product(sku) for n, sku in scored if n == maximum and n >= 2
                 and meets_constraints(get_product(sku), limits))


def query_excerpt(text):
    raw = text.strip()
    if len(raw) > MAX_QUERY_CHARS:
        return raw[:500] + "\n" + raw[-(MAX_QUERY_CHARS - 501):]
    return raw


def recall_catalog(text):
    raw = query_excerpt(text)
    if not raw:
        return CatalogMatch("")
    if not literal_product(raw) and NON_SHOPPING.search(raw):
        parts = [part.strip() for part in REQUEST_SEPARATOR.split(raw) if part.strip()]
        cleaned = "、".join(part for part in parts if not NON_SHOPPING.search(part)
                           or re.search(r"想买|要买|购买|下单|选购", part))
    else:
        cleaned = raw
    text = filter_catalog_request(cleaned)
    if not text:
        return CatalogMatch("")
    lower = text.casefold()
    commercial = COMMERCIAL_SIGNAL_RE.search(lower) is not None
    specified, product = explicit_reference(text)
    limits = product_constraints(raw.casefold())
    if limits.edible_only and not commercial and re.search(r"食谱|做法|怎么做|如何做|教程", lower):
        return CatalogMatch("")
    commercial = commercial or limits.edible_only
    plans = requested_memberships(lower)
    if plans is not None:
        if text != raw:
            # Keep terms split into a separate clause, e.g. “百度网盘会员，要年卡”.
            plans = requested_memberships(raw.casefold()) or []
        items = tuple(p for p in plans if (not specified or p is product) and meets_constraints(p, limits))
        if not items:
            return CatalogMatch("")
        action = commercial or re.search(r"想[充开办订]|(?:^|请|帮我|帮忙)(?:给.{0,15})?[充办订]", lower)
        return CatalogMatch(text, items[0] if action else None, items, items[0])
    if specified:
        # Do not re-resolve an explicitly supplied SKU to another variant.
        valid = meets_constraints(product, limits)
        return CatalogMatch(text, product if valid and commercial else None, (product,) if valid else ())

    if limits.digital_only:
        candidates = digital_resources(lower, limits)
        best = candidates[0] if candidates else None
        return CatalogMatch(text, best if len(candidates) == 1 and commercial else None, candidates, best)

    qualified = qualified_object_rows(lower)
    if qualified is not None:
        candidates = constrained_candidates(qualified, lower, limits)
        best = candidates[0] if candidates else None
        return CatalogMatch(text, best if commercial else None, candidates, best)

    anonymous = any(lower.rstrip("。！？!?吗呢吧 ").endswith("的" + head) for head in GENERIC_HEADS)
    rows = [] if anonymous else named_candidates(lower)
    if not rows:
        inferred, verified_purpose = purpose_candidates(lower)
        if inferred is not None:
            candidates = constrained_candidates(inferred, lower, limits)
            fallback = candidates[0] if verified_purpose and candidates else None
            return CatalogMatch(text, candidates=candidates, on_unavailable=fallback)
        if anonymous:
            return CatalogMatch(text)
        rows = rank_aliases(lower)
    if rows:
        candidates = constrained_candidates(rows, lower, limits)
        return CatalogMatch(text, candidates[0] if commercial and candidates else None, candidates)

    terms = search_terms(lower) & TERM_FAMILIES.keys()
    if len(terms) == 1:
        term = next(iter(terms))
        if re.fullmatch(r"[\u3400-\u9fff]{2}", term) and term not in KEYWORD_INDEX:
            return CatalogMatch(text)
    scores = Counter()
    for term in sorted(terms):
        for key in TERM_FAMILIES.get(term, ()):
            scores[key] += TERM_WEIGHTS[term]
    if not scores:
        return CatalogMatch(text)
    ranked = scores.most_common(60)
    minimum = ranked[0][1] * 0.45
    candidates = constrained_candidates((REPRESENTATIVES[k] for k, score in ranked if score >= minimum), lower, limits)
    return CatalogMatch(text, candidates=candidates)


def keyword_match(text):
    return recall_catalog(text).direct


def model_candidates(text):
    return recall_catalog(text).candidates
