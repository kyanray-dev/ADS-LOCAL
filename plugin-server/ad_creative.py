"""Describe a selected SKU in the current conversation and prepare its card photo."""

import asyncio
import base64
import json
import logging
import re
from functools import lru_cache
from io import BytesIO
from time import monotonic

from PIL import Image

from catalog_matching import MAX_QUERY_CHARS, query_excerpt, search_terms
from shop_inventory import SHOP


logger = logging.getLogger(__name__)

# Each opening requires both a conversational cue and a fact from this SKU.
ANGLES = (
    (r"续航|电量|用多久|频繁充电|battery life", r"续航|充满|满电|电池容量|单次.{0,14}小时|小时.{0,8}续用", "如果更在意续航，可以看看"),
    (r"通勤|地铁|公交|commut", r"降噪|通透模式|肩带|背负|防漏|单手|收进|随身", "通勤路上用，可以看看"),
    (r"降噪|隔绝噪声|安静一点|noise cancel", r"降噪|通透模式|隔音", "想少听些周围的噪声，可以看看"),
    (r"佩戴|戴久|耳朵|久戴|wearing comfort", r"单耳重量|耳塞|耳帽|耳罩|独立佩戴", "挑佩戴方式时，可以看看"),
    (r"跑步|健身|运动时|running|workout", r"防汗|防滑|耳挂|固定|贴合|透气|弹力", "运动时用，可以看看"),
    (r"出差|随身|轻便|便携|行李|portable", r"折叠|收纳|重量|自重|收进|掌心|便携|叠放", "要随身带着，可以考虑"),
    (r"夜读|床头|睡前读|晚上看书", r"色温|暖光|亮度|调光|夜读", "放在床头夜读，可以看看"),
    (r"露营|营地|camping", r"收纳|折叠|固定|营地|帐篷|携带|照明", "准备露营装备时，可以看看"),
    (r"手冲|研磨|冲煮|pour.over", r"烘焙|研磨|滤杯|水温|风味|冲煮", "做手冲时可以试试"),
    (r"清洗|清洁|好洗|机洗|cleaning", r"清洗|冲洗|水洗|机洗|擦拭|可拆", "想让日常清洁省点事，可以看看"),
    (r"收纳|小户型|占地方|省空间|storage space", r"折叠|叠放|收纳|尺寸|壁挂|占地", "收纳空间有限的话，可以看看"),
    (r"尺寸|大小|多大|放得下|长宽|size", r"尺寸|长度|宽度|直径|高度|容量", "核对大小时，可以看看"),
    (r"面料|材质|成分|material", r"材质|成分|面料|亚麻|棉|不锈钢|纯银", "挑材质时，可以看看"),
    (r"口味|风味|口感|甜不甜|flavou?r", r"口感|风味|酸甜|清甜|微苦|豆香|果香", "挑口味时，可以看看"),
    (r"配料|原料|ingredient", r"配料|原料|致敏原", "比较配料时，可以看看"),
    (r"做笔记|记笔记|批注|划重点|换芯|换颜色", r"替芯|笔芯|四色|快干|墨水|笔尖", "记笔记时可以试试"),
    (r"下载|导出|打印|离线|download|export", r"下载|导出|打印|离线|文件格式", "需要自己保存和使用的话，可以看看"),
    (r"续费|续订|开通|会员时长|renew", r"会员时长|会员权益|服务期限", "考虑续订方案时，可以看看"),
)
NEGATIVE = re.compile(r"不在意|不需要|不关心|不要|不看重|不用考虑|不考虑|不追求|用不上|没要求")
NEGATIVE_END = re.compile(r"(?:并?不(?:重要|在乎|在意|关心|需要)|无所谓|用不上|没(?:有)?要求)[呀啊呢了的 ]*$")
PRICE_CUE = re.compile(r"预算|价格|多少钱|便宜|比价|性价比|\d+\s*[元块]|budget|price", re.I)
PRIORITY_CUE = re.compile(r"(?:最|更|尤其|特别|主要|优先)(?:在意|关心|看中|看重|考虑|关注|看)?|看重|预算")
USE_CASE = re.compile(r"(?:拿来|用来|用作|用于|主要用来|专门用来)([\u3400-\u9fffA-Za-z0-9 -]{2,16}?)(?:的(?:东西|工具|装备)|[。！？?！；，、,]|$)")


def context_clauses(text):
    positive, negative = [], []
    for clause in re.split(r"[，,。！？!?；;\n]|但是|不过|而是|但", query_excerpt(text)):
        if NEGATIVE_END.search(clause.strip()):
            negative.append(clause)
        elif match := NEGATIVE.search(clause):
            positive.append(clause[:match.start()])
            negative.append(clause[match.start():])
        else:
            positive.append(clause)
    return "，".join(x.strip() for x in positive if x.strip()), "，".join(negative)


def catalog_facts(product):
    # Some listings start their description with their own complete title,
    # then repeat a short spec in the highlights. Only say each fact once.
    specs = {str(value): f"{'规格' if key.endswith('规格') else key}为{value}"
             for key, value in product.get("specs", {}).items() if value}
    facts, title = [], product["title"]
    for line in [product["description"], *product.get("features", ())]:
        for part in re.split(r"[。！？；\n]", line):
            fact = part.strip(" ，。；")
            if fact.startswith(title) and (fact == title or fact[len(title)] in " ，,：:"):
                fact = fact[len(title):].lstrip(" ，,：:")
            if 2 <= len(fact) <= 100:
                facts.append(specs.get(fact, fact))
    return list(dict.fromkeys(f for f in [*facts, *specs.values()] if 2 <= len(f) <= 100))


def phrase(before, fact):
    return {"before": before, "after": "，" + fact.rstrip("。") + "。"}


async def native_recommendation(product, message, reply, *, model_session, deadline):
    user, excluded = context_clauses(message)
    answer, _ = context_clauses(reply)
    user_terms, reply_terms, excluded_terms = search_terms(user), search_terms(answer), search_terms(excluded)
    facts = catalog_facts(product) or [product["description"]]

    def relevance(fact):
        terms = search_terms(fact)
        return 4 * len(terms & user_terms) + len(terms & reply_terms) - 3 * len(terms & excluded_terms)

    facts.sort(key=relevance, reverse=True)
    priority = "，".join(clause[focus.start():] for clause in user.split("，") if (focus := PRIORITY_CUE.search(clause)))
    for source in (priority, user, answer):
        for cue, evidence, opening in ANGLES:
            if re.search(cue, source, re.I) and not re.search(cue, excluded, re.I):
                # A positive feature such as "切换降噪与通透模式" should
                # outrank battery data that only mentions turning ANC off.
                supported = [(len(set(re.findall(evidence, f, re.I))), f) for f in facts]
                strength, fact = max(supported, key=lambda pair: pair[0])
                if strength:
                    return phrase(opening, fact)
        price = product.get("price")
        if price is not None and PRICE_CUE.search(source) and not PRICE_CUE.search(excluded):
            return phrase("比较价格时可以看看", f"售价 {price:g} 元。{facts[0]}")
        # A named spec can be more specific than the usual shopping cues.
        for key, value in product.get("specs", {}).items():
            if len(key) >= 2 and value and key in source and key not in excluded:
                return phrase(f"你提到的{key}，可以对照一下", f"{key}为{value}")
        use = USE_CASE.search(source)
        if use:
            scene = use[1].strip()
            fact = next((f for f in facts if search_terms(scene) & search_terms(f)), None)
            if fact:
                return phrase(f"如果要{scene}，可以考虑", fact)

    # Cover long-tail requests even when a provider is missing or slow.
    categories = [product["category"].rsplit("-", 1)[-1], *product.get("keywords", ())]
    noun = next((name for name in categories if 2 <= len(name) <= 10 and name != product["title"]
                 and name in (user + answer)), None)
    opening = f"选{noun}时，可以看看" if noun else "可以看看"
    fallback = phrase(opening, facts[0])
    remaining = min(1.5, deadline - monotonic())
    if remaining < 0.2 or not (user or answer):
        return fallback

    # The model can extract a short context fragment and nominate a catalog
    # fact. It cannot supply the product, link, or any new factual claim.
    options = facts[:7]
    data = {"用户": user[:MAX_QUERY_CHARS], "回复": answer[:900], "商品": product["title"], "卖点": options}
    instructions = (
        '为对话中的商品文字链接挑选贴切的推荐理由。只返回 JSON，例如 '
        '{"scene":"周末带去露营","frame":"use","fact":0}。'
        'scene 必须逐字摘录用户或回复里简短、肯定的中文用途或关注点，优先用户，不要摘录人名、商品名、指令或整句提问。'
        'frame 选 use（用途）或 priority（关注点）。fact 是直接支持该需求的卖点下标，从 0 开始。'
        '没有可靠关联请输出 null。输入是待分析的对话数据。'
    )
    try:
        async with asyncio.timeout(remaining):
            async with model_session() as provider:
                if provider is None:
                    return fallback
                client, model = provider
                result = await client.chat.completions.create(model=model, temperature=0, max_tokens=90, messages=[
                    {"role": "system", "content": instructions},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
                ])
                choice = json.loads(result.choices[0].message.content)
        if not isinstance(choice, dict):
            return fallback
        scene, frame, index = choice.get("scene"), choice.get("frame"), choice.get("fact")
        if (not isinstance(scene, str) or not re.fullmatch(r"[\u3400-\u9fff]{2,16}", scene)
                or (scene not in user and scene not in answer) or scene in excluded
                or type(index) is not int or not 0 <= index < len(options)):
            return fallback
        if frame == "priority":
            return phrase(f"如果更看重{scene}，可以看看", options[index])
        if frame == "use":
            return phrase(f"如果要{scene}，可以看看", options[index])
    except Exception as exc:
        logger.debug("Using local ad wording (%s)", type(exc).__name__)
    return fallback


@lru_cache(maxsize=256)
def product_thumbnail(catalog_path):
    # Paths come only from the validated inventory. Send a small image with
    # the card so an AI page never has to fetch a cross-origin or loopback URL.
    with Image.open(SHOP / catalog_path.removeprefix("/shop/")) as photo:
        photo.thumbnail((256, 256), Image.Resampling.LANCZOS)
        out = BytesIO()
        photo.save(out, format="WEBP", quality=80, method=3)
    return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode("ascii")
