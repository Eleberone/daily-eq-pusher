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
from datetime import datetime
from openai import OpenAI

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
# Configuration
# ============================================================
def validate_env():
    """Validate required environment variables with clear error messages."""
    required = {
        "PUSHPLUS_TOKEN": "PushPlus token for WeChat push",
        "DEEPSEEK_API_KEY": "DeepSeek API key for AI filtering",
    }
    missing = []
    for key, desc in required.items():
        if not os.environ.get(key):
            missing.append(f"  - {key}: {desc}")
    if missing:
        logger.error("Missing required environment variables:\n%s", "\n".join(missing))
        sys.exit(1)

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
    try:
        resp = requests.get("https://weibo.com/ajax/side/hotSearch", headers=HEADERS, timeout=15)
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
        logger.info("  weibo -> %d", len(items))
    except Exception as e:
        logger.warning("  weibo failed: %s", e)
    return items


# ============================================================
# 2. Zhihu Hot List
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=2)
def fetch_zhihu_hot():
    items = []
    try:
        resp = requests.get(
            "https://www.zhihu.com/api/v3/feed/topstory/hot-lists/total",
            params={"limit": 50},
            headers={**HEADERS, "Referer": "https://www.zhihu.com/"},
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
        logger.info("  zhihu -> %d", len(items))
    except Exception as e:
        logger.warning("  zhihu failed: %s", e)
    return items


# ============================================================
# 3. Baidu Hot Search
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=2)
def fetch_baidu_hot():
    items = []
    try:
        from bs4 import BeautifulSoup
        resp = requests.get("https://top.baidu.com/board?tab=realtime", headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        # class-prefix matching for robustness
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
        logger.info("  baidu -> %d", len(items))
    except Exception as e:
        logger.warning("  baidu failed: %s", e)
    return items


# ============================================================
# 4. Douyin Hot Search
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=2)
def fetch_douyin_hot():
    """Fetch Douyin hot search via the public API endpoint."""
    items = []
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
                items.append({
                    "title": word,
                    "link": f"https://www.douyin.com/search/{word}",
                    "summary": entry.get("label_name", ""),
                    "source": "douyin",
                })
        logger.info("  douyin -> %d", len(items))
    except Exception as e:
        logger.warning("  douyin failed: %s", e)
    return items


# ============================================================
# 5. Xiaohongshu Hot Topics
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=2)
def fetch_xiaohongshu_hot():
    """Fetch Xiaohongshu hot search via the public API."""
    items = []
    try:
        resp = requests.get(
            "https://www.xiaohongshu.com/web_api/sns/v1/hot_search",
            params={"page": "1", "page_size": "50"},
            headers={
                **HEADERS,
                "Referer": "https://www.xiaohongshu.com/explore",
                "Accept": "application/json",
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
        logger.warning("  xiaohongshu failed: %s", e)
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

    today = datetime.now().strftime("%Y-%m-%d")

    system_prompt = (
        "You are a senior editor specialized in relationships, communication skills, "
        "emotional intelligence, and humor. Your writing is warm, witty, and insightful. "
        "Output strictly in the specified Markdown format with no extra commentary."
    )

    user_prompt = f"""Today is {today}.

Below is a collection of trending content. Complete the following:

## Tasks

1. Scan all entries and select those relevant to these five areas:
   - [Communication]: dialogue skills, conversation art, how to respond, compliments, apologies
   - [Relationships]: dating psychology, flirting tips, date ideas, relationship advice
   - [Humor]: stand-up style jokes, funny quotes, witty comebacks, wordplay
   - [EQ Boost]: emotion management, empathy, social awareness, workplace relationships
   - [Social Spark]: party topics, icebreakers, friend-making tips, WeChat Moments copy

2. Pick 3-4 best entries per category, ~15-18 total.

3. Summarize each entry in one engaging sentence. Don't just copy the title.
   Add a brief note on why it's useful or in what scenario it applies.

4. **CRITICAL: Every entry MUST include its original link as → [link](original_link).
   The link must come from the "link:" field above. Never invent or omit links!**

5. If a category truly has nothing good, write "No notable content today."

6. Filter out ads, spam, vulgar content. Normal entertainment and dating topics are fine.

## Output Format (strict Markdown)

## EQ Daily | {today}

### Communication
- **One-line summary** -- why it's good / when to use → [link](url)

### Relationships
- ...

### Humor
- ...

### EQ Boost
- ...

### Social Spark
- ...

---
### Quote of the Day
> The best line / insight / joke from today's content

---
Daily 8:00 AM push | Curated by DeepSeek

=== Content List ===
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
            max_tokens=6000,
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
    lines = [
        f"## EQ Daily | {datetime.now().strftime('%Y-%m-%d')}",
        "",
        "> AI unavailable, here are today's trending picks",
        "",
    ]

    categories = {
        "Communication": ["speak", "talk", "conversation", "reply", "respond"],
        "Relationships": ["love", "date", "crush", "relationship", "breakup", "marriage"],
        "Humor": ["funny", "joke", "comedy", "laugh", "humor"],
        "EQ Boost": ["EQ", "emotion", "empathy", "social", "psychology"],
        "Social Spark": ["party", "friend", "icebreaker", "networking"],
    }

    for cat_name in categories:
        lines.append(f"### {cat_name}")
        count = 0
        for item in items:
            title_lower = item["title"].lower()
            if any(kw in title_lower for kw in categories[cat_name]):
                lines.append(f"- **{item['title']}**")
                if item.get("link"):
                    lines.append(f"  -> [link]({item['link']})")
                count += 1
                if count >= 3:
                    break
        if count == 0:
            lines.append("- No notable content today")
        lines.append("")

    return "\n".join(lines)


# ============================================================
# 9. Push via PushPlus
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=2)
def push_to_wechat(content):
    title = f"EQ Daily | {datetime.now().strftime('%m/%d')}"
    resp = requests.post(
        "https://www.pushplus.plus/send",
        json={
            "token": os.environ["PUSHPLUS_TOKEN"],
            "title": title,
            "content": content,
            "template": "markdown",
        },
        timeout=15,
    )
    result = resp.json()
    if result.get("code") == 200:
        logger.info("  Push success!")
        return True
    else:
        logger.error("  Push failed: %s", result.get("msg", resp.text))
        return False


# ============================================================
# 10. Main
# ============================================================
def main():
    logger.info("=" * 50)
    logger.info("EQ Daily Pusher | %s", datetime.now().strftime("%Y-%m-%d %H:%M"))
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
