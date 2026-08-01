"""
每日情商速递推送脚本
从微博热搜、知乎热榜、百度热榜等源获取内容 → DeepSeek 筛选整理 → PushPlus 推送到微信
从微博热搜、知乎热榜、百度热榜、抖音热点、小红书热门等源获取内容
→ DeepSeek 筛选整理 → PushPlus 推送到微信
"""

import json
import os
import sys
import io
import re
import time
import logging
import functools
import requests
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from openai import OpenAI

# GitHub Actions runners default to UTC; China has no DST, so UTC+8 is always correct.
_BEIJING_TZ = timezone(timedelta(hours=8))

def now_beijing():
    """Current local time in Asia/Shanghai, used for push dates and titles."""
    return datetime.now(_BEIJING_TZ)

# Load .env file if present
_ENV_PATH = Path(__file__).parent / ".env"
if _ENV_PATH.exists():
    with open(_ENV_PATH, encoding="utf-8") as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _key, _, _val = _line.partition("=")
                _key, _val = _key.strip(), _val.strip().strip('"').strip("'")
                if _key not in os.environ:
                    os.environ[_key] = _val

# Fix Windows terminal UTF-8 encoding
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# ============================================================
# Helpers
# ============================================================
def _parse_guiguiya_response(resp_text):
    """Parse guiguiya API response, stripping any HTML warnings that may prefix the JSON."""
    # The API sometimes emits PHP warnings as HTML before the JSON
    # e.g. "<br />\n<b>Warning</b>: ..." before the actual JSON
    json_start = resp_text.find("{")
    if json_start > 0:
        resp_text = resp_text[json_start:]
    return json.loads(resp_text)


# ============================================================
# Configuration
# ============================================================
def validate_env():
    """Validate required environment variables with clear error messages."""
    required = {
        "PUSHPLUS_TOKEN": "PushPlus token(s) for WeChat push (comma-separated for multi-user)",
        "DEEPSEEK_API_KEY": "DeepSeek API key for AI filtering",
    }
    missing = []
    for key, desc in required.items():
        if not os.environ.get(key):
            missing.append(f"  - {key}: {desc}")
    if missing:
        logger.error("Missing required environment variables:\n%s", "\n".join(missing))
        sys.exit(1)

def get_push_tokens():
    """Parse PUSHPLUS_TOKEN into a list; supports comma-separated multi-user config."""
    raw = os.environ.get("PUSHPLUS_TOKEN", "")
    return [t.strip() for t in raw.split(",") if t.strip()]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}

# ============================================================
# Retry decorator
# ============================================================
def retry_on_failure(max_attempts=3, base_delay=2):
    """Retry with exponential backoff; returns None on total failure."""
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_exception = None
            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    last_exception = e
                    if attempt < max_attempts:
                        wait = base_delay ** attempt
                        logger.warning(
                            "%s attempt %d/%d failed, retry in %ds: %s",
                            func.__name__, attempt, max_attempts, wait, e,
                        )
                        time.sleep(wait)
            logger.error("%s all %d attempts failed: %s", func.__name__, max_attempts, last_exception)
            return None
        return wrapper
    return decorator


# ============================================================
# 1. Weibo Hot Search
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=2)
def fetch_weibo_hot():
    items = []
    # Try free aggregation API first (no cookie needed, more reliable)
    try:
        resp = requests.get("https://api.guiguiya.com/api/hotlist?type=weibo", timeout=15)
        resp.raise_for_status()
        data = _parse_guiguiya_response(resp.text)
        if data.get("success") and data.get("data"):
            for entry in data["data"][:50]:
                title = entry.get("title", "").strip()
                if title:
                    items.append({
                        "title": title,
                        "link": entry.get("url") or entry.get("mobilUrl") or f"https://s.weibo.com/weibo?q={title}",
                        "summary": entry.get("hot", ""),
                        "source": "weibo",
                    })
            logger.info("  weibo (guiguiya) -> %d", len(items))
            return items
    except Exception as e:
        logger.warning("  weibo guiguiya failed: %s, trying direct API...", e)

    # Fallback: direct Weibo API (requires Cookie in env)
    try:
        cookie = os.environ.get("WEIBO_COOKIE", "")
        _headers = {**HEADERS, "Referer": "https://weibo.com", "X-Requested-With": "XMLHttpRequest"}
        if cookie:
            _headers["Cookie"] = cookie
        resp = requests.get("https://weibo.com/ajax/side/hotSearch", headers=_headers, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        for entry in data.get("data", {}).get("realtime", [])[:50]:
            word = entry.get("word", "").strip()
            if word:
                items.append({
                    "title": word,
                    "link": f"https://s.weibo.com/weibo?q={word}",
                    "summary": entry.get("label_name", ""),
                    "source": "weibo",
                })
        logger.info("  weibo (direct) -> %d", len(items))
    except Exception as e:
        logger.warning("  weibo direct also failed: %s", e)
    return items


# ============================================================
# 2. Zhihu Hot List
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=2)
def fetch_zhihu_hot():
    items = []
    # Try guiguiya aggregation API first
    try:
        resp = requests.get("https://api.guiguiya.com/api/hotlist?type=zhihu", timeout=15)
        resp.raise_for_status()
        data = _parse_guiguiya_response(resp.text)
        if data.get("success") and data.get("data"):
            for entry in data["data"][:50]:
                title = entry.get("title", "").strip()
                if title:
                    items.append({
                        "title": title,
                        "link": entry.get("url") or entry.get("mobilUrl") or f"https://www.zhihu.com/search?q={title}",
                        "summary": entry.get("desc") or entry.get("hot", "") or "",
                        "source": "zhihu",
                    })
            logger.info("  zhihu (guiguiya) -> %d", len(items))
            return items
        else:
            logger.warning("  zhihu guiguiya returned empty data, trying direct API...")
    except Exception as e:
        logger.warning("  zhihu guiguiya failed: %s, trying direct API...", e)

    # Fallback: direct Zhihu v3 API (now requires z_c0 cookie)
    try:
        cookie = os.environ.get("ZHIHU_COOKIE", "")
        _headers = {
            **HEADERS,
            "Referer": "https://www.zhihu.com/hot",
            "Accept": "application/json, text/plain, */*",
            "Origin": "https://www.zhihu.com",
        }
        if cookie:
            _headers["Cookie"] = cookie
        resp = requests.get(
            "https://www.zhihu.com/api/v3/feed/topstory/hot-lists/total",
            params={"limit": 50},
            headers=_headers,
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        for entry in data.get("data", []):
            target = entry.get("target", {})
            title = target.get("title", "").strip()
            if title:
                qid = target.get("id", "")
                link = f"https://www.zhihu.com/question/{qid}" if qid else f"https://www.zhihu.com/search?q={title}"
                excerpt = re.sub(r"<[^>]*>", "", target.get("excerpt", "") or "")[:200]
                items.append({"title": title, "link": link, "summary": excerpt, "source": "zhihu"})
        logger.info("  zhihu (direct) -> %d", len(items))
    except Exception as e:
        logger.warning("  zhihu direct also failed: %s", e)
    return items


# ============================================================
# 3. Baidu Hot Search
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=2)
def fetch_baidu_hot():
    items = []
    # Try guiguiya aggregation API first (richer data with descriptions)
    try:
        resp = requests.get("https://api.guiguiya.com/api/hotlist?type=baidu", timeout=15)
        resp.raise_for_status()
        data = _parse_guiguiya_response(resp.text)
        if data.get("success") and data.get("data"):
            for entry in data["data"][:40]:
                title = entry.get("title", "").strip()
                if title:
                    items.append({
                        "title": title,
                        "link": entry.get("url") or entry.get("mobilUrl") or f"https://www.baidu.com/s?wd={title}",
                        "summary": entry.get("desc", "") or "",
                        "source": "baidu",
                    })
            logger.info("  baidu (guiguiya) -> %d", len(items))
            return items
        else:
            logger.warning("  baidu guiguiya returned empty data, trying direct scraping...")
    except Exception as e:
        logger.warning("  baidu guiguiya failed: %s, trying direct scraping...", e)

    # Fallback: direct Baidu scraping
    try:
        from bs4 import BeautifulSoup
        resp = requests.get("https://top.baidu.com/board?tab=realtime", headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        cards = soup.select('[class*="category-wrap"]') or soup.select('[class*="content_"]') or []
        for card in cards[:40]:
            title_el = card.select_one('[class*="ellipsis"]') or card.select_one('[class*="title"]')
            link_el = card.select_one("a")
            if title_el:
                title = title_el.text.strip()
                link = link_el.get("href", "") if link_el else ""
                if not link:
                    link = f"https://www.baidu.com/s?wd={title}"
                items.append({"title": title, "link": link, "summary": "", "source": "baidu"})
        logger.info("  baidu (direct) -> %d", len(items))
    except Exception as e:
        logger.warning("  baidu direct also failed: %s", e)
    return items


# ============================================================
# 4. Douyin Hot Search
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=2)
def fetch_douyin_hot():
    """Fetch Douyin hot search: guiguiya aggregation API first, direct API as fallback."""
    items = []
    # Try guiguiya aggregation API first (more stable, no signature required)
    try:
        resp = requests.get("https://api.guiguiya.com/api/hotlist?type=douyin", timeout=15)
        resp.raise_for_status()
        data = _parse_guiguiya_response(resp.text)
        if data.get("success") and data.get("data"):
            for entry in data["data"][:50]:
                title = entry.get("title", "").strip()
                if title:
                    items.append({
                        "title": title,
                        "link": entry.get("url") or entry.get("mobilUrl") or f"https://www.douyin.com/search/{quote(title)}",
                        "summary": entry.get("hot", ""),
                        "source": "douyin",
                    })
            logger.info("  douyin (guiguiya) -> %d", len(items))
            return items
        else:
            logger.warning("  douyin guiguiya returned empty data, trying direct API...")
    except Exception as e:
        logger.warning("  douyin guiguiya failed: %s, trying direct API...", e)

    # Fallback: direct Douyin API
    try:
        resp = requests.get(
            "https://www.douyin.com/aweme/v1/web/hot/search/list/",
            params={"detail_list": "0", "source": "1"},
            headers={**HEADERS, "Referer": "https://www.douyin.com/"},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        word_list = data.get("data", {}).get("word_list", [])
        for entry in word_list[:50]:
            word = entry.get("word", "").strip()
            if word:
                link = f"https://www.douyin.com/search/{quote(word)}"
                items.append({
                    "title": word,
                    "link": link,
                    "summary": entry.get("label_name", ""),
                    "source": "douyin",
                })
        logger.info("  douyin (direct) -> %d", len(items))
    except Exception as e:
        logger.warning("  douyin direct also failed: %s", e)
    return items


# ============================================================
# 5. Xiaohongshu Hot Topics
# ============================================================
@retry_on_failure(max_attempts=2, base_delay=2)
def fetch_xiaohongshu_hot():
    """Fetch Xiaohongshu hot topics. The public API requires device registration;
    if it fails, we skip gracefully since we have 4 other sources."""
    items = []
    try:
        resp = requests.get(
            "https://www.xiaohongshu.com/web_api/sns/v1/hot_search",
            params={"page": "1", "page_size": "50"},
            headers={
                **HEADERS,
                "Referer": "https://www.xiaohongshu.com/explore",
                "Accept": "application/json",
                "Origin": "https://www.xiaohongshu.com",
            },
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        hot_list = data.get("data", {}).get("items", []) or data.get("data", {}).get("hot_search_list", [])
        for entry in hot_list[:50]:
            word = entry.get("name", "").strip() or entry.get("word", "").strip()
            if word:
                items.append({
                    "title": word,
                    "link": f"https://www.xiaohongshu.com/search_result?keyword={word}",
                    "summary": entry.get("desc", "") or "",
                    "source": "xiaohongshu",
                })
        logger.info("  xiaohongshu -> %d", len(items))
    except Exception as e:
        logger.warning("  xiaohongshu failed (API requires device auth): %s", e)
    return items


# ============================================================
# 6. Aggregate
# ============================================================
def fetch_all_content():
    logger.info("Fetching content...\n")
    all_items = []
    all_items.extend(fetch_weibo_hot())
    all_items.extend(fetch_zhihu_hot())
    all_items.extend(fetch_baidu_hot())
    all_items.extend(fetch_douyin_hot())
    all_items.extend(fetch_xiaohongshu_hot())

    # Improved dedup: normalize title (strip all non-alphanumeric, lowercase)
    seen = set()
    unique = []
    for item in all_items:
        key = re.sub(r"[^\w\u4e00-\u9fff]", "", item["title"]).lower()
        dedup_key = key[:30] if len(key) > 30 else key
        if dedup_key and dedup_key not in seen:
            seen.add(dedup_key)
            unique.append(item)

    logger.info("\nTotal after dedup: %d\n", len(unique))
    return unique


# ============================================================
# 7. DeepSeek filtering
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=3)
def filter_with_deepseek(items):
    if not items:
        return None

    client = OpenAI(api_key=os.environ["DEEPSEEK_API_KEY"], base_url="https://api.deepseek.com/v1")

    content_text = ""
    for i, item in enumerate(items[:150]):
        content_text += f"[{i}] {item['title']}  [{item.get('source', '')}]\n"
        content_text += f"    link: {item.get('link', '')}\n"
        if item.get("summary"):
            content_text += f"    summary: {item['summary'][:150]}\n"

    today = now_beijing().strftime("%Y-%m-%d")

    system_prompt = (
        "You are a senior editor specialized in relationships, communication skills, "
        "emotional intelligence, and humor. Your writing is warm, witty, and insightful — "
        "like a close friend sharing interesting finds over coffee.\n\n"
        "CRITICAL RULES:\n"
        "1. Output ONLY valid HTML — no markdown, no code fences (```), no extra commentary.\n"
        "2. Every entry MUST use <details><summary>...</summary>...</details> format "
        "so readers can expand/collapse content.\n"
        "3. Every link must come directly from the provided content — never invent URLs.\n"
        "4. Summaries must be 2-3 detailed sentences. Readers should get the full insight "
        "WITHOUT clicking any link. Be conversational and specific.\n"
        "5. Jokes section: create 2 original, tasteful, short jokes. They can be puns, "
        "wordplay, or light observational humor — ideally inspired by today's topics.\n"
        "6. Filter out ads, spam, vulgar content. Normal entertainment and dating topics are fine.\n"
        "7. Output directly starts with <h2> — no preamble."
    )

    user_prompt = f"""Today is {today}.

Below is a collection of trending content from Chinese social media. Complete the following:

## Tasks

1. Scan all entries and select items relevant to these five areas (3-4 per category, ~15-18 total):
   - [Communication]: dialogue skills, conversation art, how to respond, compliments, apologies
   - [Relationships]: dating psychology, flirting tips, date ideas, relationship advice
   - [Humor]: stand-up style jokes, funny quotes, witty comebacks, wordplay
   - [EQ Boost]: emotion management, empathy, social awareness, workplace relationships
   - [Social Spark]: party topics, icebreakers, friend-making tips, social media copy

2. For EACH entry, write a 2-3 sentence detailed summary that:
   - Explains the core idea or insight
   - Mentions when or how to use it in daily life
   - Is engaging and conversational — like a friend sharing a tip
   - Makes complete sense WITHOUT clicking any link

3. **CRITICAL — Format EVERY entry exactly like this:**
   <details>
   <summary><b>【标题】</b> — 10字以内的亮点概括</summary>
   <p>2-3句详细总结。解释核心要点，说明适用场景。写得生动自然。</p>
   <p>🔗 <a href="原始链接">查看原文</a></p>
   </details>

   - All content goes INSIDE <p> tags inside <details>
   - The link href MUST come from the "link:" field — never invent or guess

4. Create a "😂 每日一笑" section at the end with 2 original jokes:
   - Can be inspired by today's trending topics
   - Short and punchy (puns, wordplay, light observational humor)
   - Tasteful and family-friendly
   - Format each joke the same way with <details> tags

5. If a category truly has nothing good, write: <p style="color:#999;">今日暂无相关内容</p>

## Output Structure (must follow exactly)

<h2>📰 EQ Daily | {today}</h2>

<h3>💬 沟通技巧</h3>
<details>...</details>
...

<h3>❤️ 情感关系</h3>
...

<h3>😄 幽默段子</h3>
...

<h3>🧠 情商提升</h3>
...

<h3>🎉 社交火花</h3>
...

<h3>😂 每日一笑</h3>
<details>
<summary><b>【笑话标题】</b></summary>
<p>笑话完整内容...</p>
</details>
（至少 2 个笑话）

<hr>
<p style="color:#999; font-size:12px;">📮 每日推送 | AI 精选策划</p>

=== Content List (for reference only — links must come from here) ===
{content_text}"""

    logger.info("DeepSeek filtering...")
    try:
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.5,
            max_tokens=8000,
        )
        content = response.choices[0].message.content
        logger.info("  Done (%d chars)", len(content) if content else 0)
        return content
    except Exception as e:
        logger.error("  DeepSeek API failed: %s", e)
        return None


# ============================================================
# 8. Fallback
# ============================================================
def build_fallback(items):
    today = now_beijing().strftime("%Y-%m-%d")
    lines = [
        f"<h2>📰 EQ Daily | {today}</h2>",
        '<p style="color:#e67e22;"><b>⚠️ AI 暂时不可用，以下是基于关键字匹配的精选内容</b></p>',
    ]

    categories = {
        "💬 沟通技巧": {
            "keywords": [
                "沟通", "说话", "聊天", "回复", "回应", "表达", "道歉", "赞美", "夸",
                "高情商", "嘴甜", "话术", "朋友圈", "文案",
                "speak", "talk", "conversation", "reply", "respond", "say", "word", "how to",
            ],
            "emoji": "💬",
        },
        "❤️ 情感关系": {
            "keywords": [
                "恋爱", "约会", "表白", "分手", "复合", "婚姻", "情侣", "相亲",
                "脱单", "单身", "男朋友", "女朋友", "异地恋", "夫妻",
                "love", "date", "crush", "relationship", "breakup", "marriage", "couple",
            ],
            "emoji": "❤️",
        },
        "😄 幽默段子": {
            "keywords": [
                "段子", "笑话", "搞笑", "幽默", "梗", "神回复", "沙雕", "谐音", "趣闻",
                "funny", "joke", "comedy", "laugh", "humor", "fun",
            ],
            "emoji": "😄",
        },
        "🧠 情商提升": {
            "keywords": [
                "情商", "情绪", "心理", "共情", "同理心", "职场", "社交", "压力",
                "焦虑", "情绪管理",
                "EQ", "emotion", "empathy", "social", "psychology", "mind",
            ],
            "emoji": "🧠",
        },
        "🎉 社交火花": {
            "keywords": [
                "聚会", "社交", "朋友", "破冰", "交友", "人脉", "饭局", "酒局", "话题",
                "party", "friend", "icebreaker", "networking", "social", "chat",
            ],
            "emoji": "🎉",
        },
    }

    for cat_name, cfg in categories.items():
        lines.append(f"<h3>{cat_name}</h3>")
        count = 0
        for item in items:
            title_lower = item["title"].lower()
            if any(kw in title_lower for kw in cfg["keywords"]):
                lines.append("<details>")
                lines.append(f"<summary><b>{item['title']}</b></summary>")
                lines.append(f"<p>{item.get('summary', '点击查看原文了解更多')}</p>")
                if item.get("link"):
                    lines.append(f'<p>🔗 <a href="{item["link"]}">查看原文</a></p>')
                lines.append("</details>")
                count += 1
                if count >= 3:
                    break
        if count == 0:
            lines.append('<p style="color:#999;">今日暂无相关内容</p>')

    # Jokes section (static fallback jokes since AI is unavailable)
    lines.append("<h3>😂 每日一笑</h3>")
    lines.append("<details>")
    lines.append("<summary><b>乐观一点</b></summary>")
    lines.append("<p>我问朋友：\"为什么你总是这么乐观？\"</p>")
    lines.append("<p>他说：\"因为我把所有的悲观都存进了花呗，下个月再还。\"</p>")
    lines.append("</details>")
    lines.append("<details>")
    lines.append("<summary><b>当代年轻人的运动</b></summary>")
    lines.append("<p>医生说：\"你缺乏运动。\"</p>")
    lines.append("<p>我说：\"医生你不懂，我每天都在手机上划来划去，手指肌肉已经很发达了。\"</p>")
    lines.append("</details>")

    lines.append("<hr>")
    lines.append('<p style="color:#999; font-size:12px;">📮 每日推送 | 关键字匹配模式</p>')

    return "\n".join(lines)


# ============================================================
# 9. Push via PushPlus
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=2)
def push_to_wechat(content):
    tokens = get_push_tokens()
    if not tokens:
        raise RuntimeError("PUSHPLUS_TOKEN is empty")
    title = f"EQ Daily | {now_beijing().strftime('%m/%d')}"
    failures = []
    for idx, token in enumerate(tokens, 1):
        try:
            resp = requests.post(
                "https://www.pushplus.plus/send",
                json={
                    "token": token,
                    "title": title,
                    "content": content,
                    "template": "html",
                },
                timeout=15,
            )
            result = resp.json()
            if result.get("code") == 200:
                logger.info("  Push success (%d/%d)", idx, len(tokens))
            else:
                failures.append(result.get("msg", resp.text))
        except Exception as e:
            failures.append(str(e))
    if failures:
        raise RuntimeError("push failed: " + " | ".join(failures))
    return True


# ============================================================
# 10. Main
# ============================================================
def main():
    logger.info("=" * 50)
    logger.info("EQ Daily Pusher | %s", now_beijing().strftime("%Y-%m-%d %H:%M"))
    logger.info("=" * 50)

    validate_env()

    items = fetch_all_content()
    if not items:
        logger.error("No content fetched")
        sys.exit(1)

    formatted = filter_with_deepseek(items)

    if not formatted:
        logger.warning("Falling back to keyword classification")
        formatted = build_fallback(items)

    success = push_to_wechat(formatted)

    logger.info("=" * 50)
    if success:
        logger.info("Done!")
    else:
        logger.error("Push failed")
        sys.exit(1)


if __name__ == "__main__":
    main()
