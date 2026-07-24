"""
每日恋爱速递推送脚本
从微博热搜、知乎热榜、百度热榜、抖音热点等源获取内容 → DeepSeek 筛选整理 → PushPlus 推送到微信
专注亲密关系：恋爱指南、赞美话术、土味情话、撩人文案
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
from pathlib import Path
from urllib.parse import quote
from openai import OpenAI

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
        resp = requests.get("http://api.guiguiya.com/api/hotlist?type=weibo", timeout=15)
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
    try:
        resp = requests.get("http://api.guiguiya.com/api/hotlist?type=zhihu", timeout=15)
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
    try:
        resp = requests.get("http://api.guiguiya.com/api/hotlist?type=baidu", timeout=15)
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
                link = f"https://www.douyin.com/search/{quote(word)}"
                items.append({
                    "title": word,
                    "link": link,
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
        key = re.sub(r"[^\w一-鿿]", "", item["title"]).lower()
        dedup_key = key[:30] if len(key) > 30 else key
        if dedup_key and dedup_key not in seen:
            seen.add(dedup_key)
            unique.append(item)

    logger.info("\nTotal after dedup: %d\n", len(unique))
    return unique


# ============================================================
# 7. DeepSeek filtering — 恋爱向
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
        "你是一个恋爱导师兼情感编辑，专精亲密关系、恋爱技巧、赞美话术、土味情话和撩人文案。"
        "你的文风温暖、幽默、有点小坏，像闺密/兄弟在分享追爱秘籍。\n\n"
        "CRITICAL RULES:\n"
        "1. 只输出有效的 HTML！不要 markdown，不要代码块（```），不要额外废话。\n"
        "2. 每条内容必须用 <details><summary>...</summary>...</details> 格式，方便折叠展开。\n"
        "3. 每一条的链接必须来自我提供的内容，绝不能编造 URL。\n"
        "4. 摘要写 2-3 句详细内容。读者不点链接也能获得完整价值。要写得有代入感、实用。\n"
        "5. 每日一笑：创作 2 个原创短笑话，恋爱/约会/情侣相关，风趣不低俗。\n"
        "6. 过滤广告、垃圾、低俗、政治敏感内容。正常的娱乐和恋爱话题可以保留。\n"
        "7. 输出直接以 <h2> 开头——不要前言。"
    )

    user_prompt = f"""Today is {today}.

下面是来自中国社交媒体的热搜内容合集。请完成以下任务：

## Tasks

1. 扫描所有内容，选出和以下四个领域相关的条目（每个领域 3-5 条，总共约 15-20 条）：

   **❤️ 恋爱指南** — 约会技巧、恋爱心理学、追求攻略、关系维护、情侣相处之道
     （筛选标准：内容涉及如何谈恋爱、如何经营感情、约会建议、两性相处智慧）
     示例话题：怎么追喜欢的人、第一次约会去哪、情侣吵架怎么和好、异地恋怎么维持

   **💕 今日夸夸** — 夸赞对象的技巧、赞美话术、让TA开心的表达方式
     （筛选标准：内容涉及如何夸人、怎么表达爱意、让对方感到被重视和欣赏的方法）
     示例话题：高情商夸人方式、让女朋友瞬间开心的夸法、夸到对方心坎里的话

   **🌹 土味情话** — 肉麻情话、谐音梗、土味撩人语录、让人脸红的情趣表达
     （筛选标准：内容涉及情话、撩人语录、土味但甜的表达、文字梗相关）
     示例话题：最新土味情话合集、谐音梗撩人、那些让人起鸡皮疙瘩但很甜的话

   **📝 撩人文案** — 朋友圈/小红书情感文案、表白短句、恋爱签名、撒狗粮配文
     （筛选标准：内容涉及社交平台文案、表白文字、恋爱相关的短内容创作）
     示例话题：官宣文案、七夕文案、情侣朋友圈怎么发、告白模板

2. 对每条内容，写 2-3 句详细摘要：
   - 解释核心要点或金句
   - 说明什么时候用、怎么用（比如"约会时说这句"、"发朋友圈配这句"）
   - 写得生动自然，像朋友分享秘密武器一样
   - 不点链接也能看懂

3. **关键——每条格式必须严格按照以下模板：**
   <details>
   <summary><b>【标题】</b> — 10字以内亮点概括</summary>
   <p>2-3 句详细总结。讲清楚核心要点和适用场景。写得生动自然。</p>
   <p>🔗 <a href="原始链接">查看原文</a></p>
   </details>

   - 所有内容必须用 <p> 标签包裹，放在 <details> 里面
   - 链接 href 必须来自上面提供的 "link:" 字段——绝不能编造

4. 在末尾创作 "😂 每日一笑" 部分，2 个原创笑话：
   - 主题围绕恋爱、约会、情侣日常、追求趣事
   - 短小精悍（谐音梗、反转梗、生活观察都行）
   - 风趣但不低俗
   - 每个笑话也用 <details> 标签格式

5. 如果某个分类真的没有合适内容，写：<p style="color:#999;">今日暂无相关内容，明天一定有！💪</p>

## Output Structure（必须严格遵循）

<h2>💘 Love Daily | {today}</h2>

<h3>❤️ 恋爱指南</h3>
<details>...</details>
...

<h3>💕 今日夸夸</h3>
<details>...</details>
...

<h3>🌹 土味情话</h3>
<details>...</details>
...

<h3>📝 撩人文案</h3>
<details>...</details>
...

<h3>😂 每日一笑</h3>
<details>
<summary><b>【笑话标题】</b></summary>
<p>笑话完整内容...</p>
</details>
（至少 2 个笑话）

<hr>
<p style="color:#999; font-size:12px;">💘 每日推送 | AI 恋爱速递 | 愿你每天都有人爱 ❤️</p>

=== Content List（仅供参考——链接必须来自这里） ===
{content_text}"""

    logger.info("DeepSeek filtering (love mode)...")
    try:
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.7,
            max_tokens=8000,
        )
        content = response.choices[0].message.content
        logger.info("  Done (%d chars)", len(content) if content else 0)
        return content
    except Exception as e:
        logger.error("  DeepSeek API failed: %s", e)
        return None


# ============================================================
# 8. Fallback — 恋爱向关键字匹配
# ============================================================
def build_fallback(items):
    today = datetime.now().strftime("%Y-%m-%d")
    lines = [
        f"<h2>💘 Love Daily | {today}</h2>",
        '<p style="color:#e67e22;"><b>⚠️ AI 暂时不可用，以下是基于关键字匹配的精选内容</b></p>',
    ]

    categories = {
        "❤️ 恋爱指南": [
            "恋爱", "约会", "追求", "表白", "告白", "异地恋", "分手", "复合",
            "情侣", "男朋友", "女朋友", "相亲", "择偶", "脱单", "单身",
            "date", "crush", "relationship", "love", "couple",
        ],
        "💕 今日夸夸": [
            "夸", "赞美", "表扬", "高情商", "嘴甜", "哄", "宠爱", "宠",
            "夸赞", "夸奖", "称赞", "鼓励",
        ],
        "🌹 土味情话": [
            "情话", "土味", "撩", "肉麻", "甜", "谐音", "梗", "笑话",
            "段子", "搞笑", "幽默", "调侃", "风趣",
        ],
        "📝 撩人文案": [
            "文案", "朋友圈", "签名", "配文", "官宣", "语录", "短句",
            "金句", "文字", "说说", "状态",
        ],
    }

    for cat_name, keywords in categories.items():
        lines.append(f"<h3>{cat_name}</h3>")
        count = 0
        for item in items:
            title_lower = item["title"].lower()
            if any(kw in title_lower for kw in keywords):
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
            lines.append('<p style="color:#999;">今日暂无相关内容，明天一定有！💪</p>')

    # Fallback jokes (love-themed)
    lines.append("<h3>😂 每日一笑</h3>")
    lines.append("<details>")
    lines.append("<summary><b>程序员的浪漫</b></summary>")
    lines.append("<p>女朋友：\"你是不是不爱我了？\"</p>")
    lines.append("<p>程序员：\"怎么会，你是我第一个也是唯一一个 commit，而且我从不 revert。\"</p>")
    lines.append("</details>")
    lines.append("<details>")
    lines.append("<summary><b>数学家的情书</b></summary>")
    lines.append("<p>数学系男生表白：\"你就像 π，无限不循环，我永远猜不透你，但我会用一生去逼近。\"</p>")
    lines.append("<p>女生：\"你是不是在说我无理取闹？\"</p>")
    lines.append("</details>")

    lines.append("<hr>")
    lines.append('<p style="color:#999; font-size:12px;">💘 每日推送 | 关键字匹配模式</p>')

    return "\n".join(lines)


# ============================================================
# 9. Push via PushPlus
# ============================================================
@retry_on_failure(max_attempts=3, base_delay=2)
def push_to_wechat(content):
    title = f"Love Daily | {datetime.now().strftime('%m/%d')}"
    resp = requests.post(
        "https://www.pushplus.plus/send",
        json={
            "token": os.environ["PUSHPLUS_TOKEN"],
            "title": title,
            "content": content,
            "template": "html",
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
    logger.info("Love Daily Pusher | %s", datetime.now().strftime("%Y-%m-%d %H:%M"))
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
