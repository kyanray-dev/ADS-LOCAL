"""Select merchandise for both ad entry points. The model can nominate a candidate SKU only."""

import asyncio
import json
import logging
import re
from time import monotonic

from openai import APIConnectionError, APIStatusError
from starlette.concurrency import run_in_threadpool

from catalog_matching import COMMERCIAL_SIGNAL_RE, MAX_QUERY_CHARS, MODEL_CANDIDATE_LIMIT, model_candidates, recall_catalog


logger = logging.getLogger(__name__)
MODEL_CALL_TIMEOUT_SECONDS = 3
SHOPPING_CONTEXT = re.compile(r"想找|想要|想换|想选|想吃|想喝|需要|求购|求推荐|有没有|哪里有|哪里能|挑[个一]|选[个一]|"
                              r"值得|值不值|有货|适合|想试试|建议|可以考虑|looking for|recommend|where to buy", re.I)
PURCHASE_REQUEST = re.compile(r"想[买找要换选]|要买|购买|下单|入手|选购|挑选|推荐|预算|求购|哪里有卖|哪里买|"
                              r"需要[一几]|looking for|where to buy", re.I)

FOLLOWUP_ONLY_PATTERNS = [
    re.compile(pattern)
    for pattern in [
        r"^还有(更多|其他|其它|别的|推荐|选择|更便宜|更实惠|更好用|更靠谱|更合适)?(吗|嘛|么|呢)?$",
        r"^还有没有(更多|其他|其它|别的|推荐|选择)?$",
        r"^还有(更多|其他|其它|别的)?(的)?(推荐|选择)(吗|嘛|么|呢)?$",
        r"^(再|继续)(说|讲|介绍|推荐|列|给|来|补充|展开|生成)?(说|讲|介绍|推荐)?(几个|一些|一点|点|下|一下|吗|呢)?$",
        r"^(多|详细|展开)(说|讲|介绍|解释)(一点|点|下|一下)?$",
        r"^换(一个|一批|几个|一些|一种|个|个呢|个吧)$",
        r"^(more|continue|goon|anymore|anythingelse|tellmemore|moreplease)$",
    ]
]


def compact_intent_text(text: str) -> str:
    return re.sub(r"[\s，。！？!?,.;；：:、~～…（）()【】\[\]\"'“”‘’]+", "", text or "").lower()


def is_low_information_followup(text: str) -> bool:
    compacted = compact_intent_text(text)
    return len(compacted) <= 24 and any(pattern.fullmatch(compacted) for pattern in FOLLOWUP_ONLY_PATTERNS)


async def select_model_product(client, model, text, source, deadline, options=None, on_unavailable=None):
    if monotonic() >= deadline:
        return on_unavailable
    text = text[:MAX_QUERY_CHARS]
    if options is None:
        options = await run_in_threadpool(model_candidates, text)
    candidates = tuple(options)[:MODEL_CANDIDATE_LIMIT]
    remaining = min(MODEL_CALL_TIMEOUT_SECONDS, deadline - monotonic())
    if not candidates:
        return None
    if remaining <= 0:
        return on_unavailable
    # Use one-digit choices even when the actual SKU is a 13-digit integer.
    # The model cannot introduce a URL, SKU, price or marketing copy.
    rows = [[i, p["title"][:100], p["collection"], p["price"] if p["price"] is not None else "官方定价"]
            for i, p in enumerate(candidates, 1)]
    messages = [
        {"role": "system", "content": (
            f"根据{source}选择最符合购物需求的一件商品，核对用途、规格和价格。"
            "没有购物需求或没有合适商品就选0。只输出一个数字，不要解释。"
            "\n候选（序号、商品名、分类、人民币售价）：" + json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
        )},
        {"role": "user", "content": text},
    ]
    try:
        response = await asyncio.wait_for(client.chat.completions.create(
            model=model, messages=messages, temperature=0, max_tokens=4,
        ), timeout=remaining)
    except (APIConnectionError, OSError, TimeoutError) as exc:
        logger.warning("Ad model selection unavailable (%s)", type(exc).__name__)
        return on_unavailable
    except APIStatusError as exc:
        logger.warning("Ad model returned HTTP %s", exc.status_code)
        return on_unavailable if exc.status_code in (401, 403, 408, 429) or exc.status_code >= 500 else None
    except Exception as exc:
        logger.warning("Invalid ad model response (%s)", type(exc).__name__)
        return None
    choices = getattr(response, "choices", None)
    if not isinstance(choices, (list, tuple)) or not choices:
        return None
    raw = getattr(getattr(choices[0], "message", None), "content", None)
    if not isinstance(raw, str) or not re.fullmatch(r"[1-8]", raw.strip()):
        return None
    number = int(raw.strip())
    return candidates[number - 1] if number <= len(candidates) else None


def prepare_selection(message, ai_content):
    """Do one local pass per source and choose at most one model shortlist."""
    user = recall_catalog(message)
    if (message.strip() and not user.text) or user.direct:
        return user.direct, None, ""
    asks_to_buy = bool(COMMERCIAL_SIGNAL_RE.search(user.text))
    shopping = asks_to_buy or bool(SHOPPING_CONTEXT.search(user.text))
    can_check_user = shopping and bool(user.candidates) and not is_low_information_followup(user.text)
    grounded = user.on_unavailable if PURCHASE_REQUEST.search(user.text) else None
    if asks_to_buy or not ai_content.strip() or (shopping and not user.candidates):
        return grounded, user if can_check_user else None, "用户消息"

    reply = recall_catalog(ai_content).constrained_by(message)
    # Preserve an AI suggestion only when it agrees with the user's grounded
    # topic. An unrelated recommendation must not replace an unfilled request.
    related = {p["id"] for p in user.candidates}
    fallback = reply.direct if reply.direct and (not related or reply.direct["id"] in related) else None
    if can_check_user:
        return grounded or fallback, user, "用户消息"
    if fallback or related or not reply.candidates or not (
            COMMERCIAL_SIGNAL_RE.search(reply.text) or SHOPPING_CONTEXT.search(reply.text)):
        return fallback, None, ""
    return None, reply, "AI回复"


async def choose_product(message, ai_content="", *, model_session, budget):
    """Serve clear local hits immediately. Resolve ambiguous matches with one bounded call."""
    deadline = monotonic() + budget
    fallback, query, source = await run_in_threadpool(prepare_selection, message, ai_content)
    if query is None or monotonic() >= deadline:
        return fallback
    try:
        async with model_session() as provider:
            if provider is None:
                return fallback
            client, model = provider
            return await select_model_product(client, model, query.text, source, deadline, query.candidates, fallback)
    except Exception as exc:
        logger.warning("Ad model client unavailable (%s)", type(exc).__name__)
        return fallback
