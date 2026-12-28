#!/usr/bin/env python3
"""
IT 智囊日報 — $0 Cost Global & HK IT News AI Agent
Fetches IT news from TechCrunch, Hacker News, and Unwire.pro,
summarises via OpenRouter (Nemotron 3.5 Super), and pushes to Telegram.
"""

import html
import io
import json
import os
import re
import time
import logging
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher
from urllib.parse import urljoin

import feedparser
import requests
from PIL import Image

# ─── Configuration ──────────────────────────────────────────────────────────

TELEGRAM_TOKEN     = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID   = os.environ["TELEGRAM_CHAT_ID"]
OPENROUTER_API_KEY = os.environ["OPENROUTER_API_KEY"]

# ─── Startup Validation ──────────────────────────────────────────────────────
_missing = [name for name, val in {
    "TELEGRAM_TOKEN": TELEGRAM_TOKEN,
    "TELEGRAM_CHAT_ID": TELEGRAM_CHAT_ID,
    "OPENROUTER_API_KEY": OPENROUTER_API_KEY,
}.items() if not val.strip()]
if _missing:
    raise EnvironmentError(
        f"Missing or empty required secrets: {', '.join(_missing)}\n"
        "Go to GitHub → Settings → Secrets and variables → Actions and add them."
    )

MODEL = "nvidia/nemotron-3.5-super-vl:free"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

HKT = timezone(timedelta(hours=8))
LOOKBACK_HOURS = 24
MAX_PER_SOURCE = 20
LLM_BATCH_SIZE = 20  # articles per LLM call, keeps the reasoning model's output from being truncated
HN_MIN_SCORE   = 100
# Title similarity threshold for cross-source deduplication (0–1)
DEDUP_THRESHOLD = 0.75

# Display category for Hong Kong articles (fixed by source, not classified by the LLM)
HK_CATEGORY = "🇭🇰 香港本地創科"
# Topic categories the LLM picks from for global articles, in display order
TOPIC_CATEGORIES = [
    "🤖 AI 與機器學習",
    "🔐 資安與隱私",
    "💻 開發與開源",
    "💰 商業與融資",
    "📱 硬件與消費科技",
    "🌐 其他科技",
]
DEFAULT_TOPIC = TOPIC_CATEGORIES[-1]

# "category": None means the LLM classifies each article by topic
RSS_SOURCES = [
    {
        "name": "TechCrunch",
        "url": "https://techcrunch.com/feed/",
        "category": None,
        "emoji": "🌐",
    },
    {
        "name": "Unwire.pro",
        "url": "https://unwire.pro/feed/",
        "category": HK_CATEGORY,
        "emoji": "🇭🇰",
    },
]

HN_SOURCE = {
    "name": "Hacker News",
    "category": None,
    "emoji": "🔧",
}

logging.basicConfig(level=logging.INFO, format="%(levelname)s — %(message)s")
log = logging.getLogger(__name__)

# ─── Helpers ────────────────────────────────────────────────────────────────

def now_hkt() -> datetime:
    return datetime.now(tz=HKT)

def parse_entry_time(entry) -> datetime | None:
    """Return a timezone-aware datetime from a feedparser entry, or None."""
    for attr in ("published_parsed", "updated_parsed"):
        t = getattr(entry, attr, None)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc)
    return None

def is_within_lookback(dt: datetime | None) -> bool:
    if dt is None:
        return True  # include if no date metadata
    cutoff = datetime.now(tz=timezone.utc) - timedelta(hours=LOOKBACK_HOURS)
    return dt >= cutoff

def strip_html(text: str) -> str:
    """Remove tags / boilerplate from RSS summaries and collapse whitespace."""
    text = html.unescape(html.unescape(re.sub(r"<[^>]+>", " ", text or "")))  # feeds double-encode
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s*The post .*? appeared first on .*$", "", text).strip()

def rss_image(entry) -> str:
    """Best-effort image URL from a feedparser entry."""
    for key in ("media_content", "media_thumbnail"):
        for m in entry.get(key, []) or []:
            if m.get("url"):
                return m["url"]
    for enc in entry.get("enclosures", []) or []:
        if enc.get("type", "").startswith("image") and enc.get("href"):
            return enc["href"]
    raw = entry.get("summary", "") + "".join(
        c.get("value", "") for c in entry.get("content", []) or []
    )
    m = re.search(r'<img[^>]+src=["\']([^"\']+)', raw)
    return m.group(1) if m else ""

def fetch_og(url: str) -> tuple[str, str]:
    """Return (og:image, og:description) of a web page; empty strings on failure."""
    try:
        resp = requests.get(
            url, timeout=10, headers={"User-Agent": "Mozilla/5.0 (compatible; ITDailyBot/1.0)"}
        )
        head = resp.text[:200000]

        def meta(prop: str) -> str:
            p = re.escape(prop)
            m = (
                re.search(rf'<meta[^>]+(?:property|name)=["\']{p}["\'][^>]*content=["\']([^"\']*)', head, re.I)
                or re.search(rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\']{p}["\']', head, re.I)
            )
            return html.unescape(m.group(1)).strip() if m else ""

        image = meta("og:image")
        return (urljoin(url, image) if image else ""), meta("og:description")
    except Exception as exc:
        log.info("og fetch failed for %s: %s", url, exc)
        return "", ""

def enrich_articles(articles: list[dict]) -> None:
    """Fill in missing images (and HN descriptions) from each article's page."""
    for art in articles:
        is_hn = art["source"] == HN_SOURCE["name"]
        if art.get("image") and not is_hn:
            continue
        image, desc = fetch_og(art["url"])
        if not art.get("image"):
            art["image"] = image
        if is_hn and desc:
            art["summary"] = desc[:500]

def similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()

def deduplicate(articles: list[dict]) -> list[dict]:
    """Remove duplicate articles across sources by URL and title similarity."""
    seen_urls: set[str] = set()
    seen_titles: list[str] = []
    unique = []
    for art in articles:
        url = art.get("url", "")
        title = art.get("title", "")
        if url in seen_urls:
            continue
        if any(similar(title, t) >= DEDUP_THRESHOLD for t in seen_titles):
            log.info("Dedup: skipping similar title — %s", title[:60])
            continue
        seen_urls.add(url)
        seen_titles.append(title)
        unique.append(art)
    return unique

# ─── Fetchers ────────────────────────────────────────────────────────────────

def fetch_rss(source: dict) -> tuple[list[dict], str | None]:
    """Fetch and parse an RSS feed. Returns (articles, error_msg)."""
    articles = []
    try:
        feed = feedparser.parse(source["url"])
        if feed.bozo and not feed.entries:
            raise ValueError(f"feedparser bozo error: {feed.bozo_exception}")
        for entry in feed.entries[:MAX_PER_SOURCE * 2]:  # over-fetch then filter
            dt = parse_entry_time(entry)
            if not is_within_lookback(dt):
                continue
            articles.append({
                "source": source["name"],
                "emoji": source["emoji"],
                "category": source["category"],
                "title": entry.get("title", "").strip(),
                "url": entry.get("link", ""),
                "summary": strip_html(entry.get("summary", entry.get("description", "")))[:500],
                "image": rss_image(entry),
            })
            if len(articles) >= MAX_PER_SOURCE:
                break
        log.info("RSS [%s]: fetched %d articles", source["name"], len(articles))
    except Exception as exc:
        err = f"{source['name']} RSS fetch failed: {exc}"
        log.warning(err)
        return [], err
    return articles, None


def fetch_hacker_news() -> tuple[list[dict], str | None]:
    """Fetch top Hacker News stories with score >= HN_MIN_SCORE."""
    articles = []
    try:
        top_ids = requests.get(
            "https://hacker-news.firebaseio.com/v0/topstories.json",
            timeout=15,
        ).json()

        collected = 0
        for story_id in top_ids[:200]:  # scan first 200 for score threshold
            if collected >= MAX_PER_SOURCE:
                break
            try:
                item = requests.get(
                    f"https://hacker-news.firebaseio.com/v0/item/{story_id}.json",
                    timeout=10,
                ).json()
            except Exception:
                continue

            if not item or item.get("type") != "story":
                continue
            score = item.get("score", 0)
            if score < HN_MIN_SCORE:
                continue

            ts = item.get("time")
            dt = datetime.fromtimestamp(ts, tz=timezone.utc) if ts else None
            if not is_within_lookback(dt):
                continue

            articles.append({
                "source": HN_SOURCE["name"],
                "emoji": HN_SOURCE["emoji"],
                "category": HN_SOURCE["category"],
                "title": item.get("title", "").strip(),
                "url": item.get("url", f"https://news.ycombinator.com/item?id={story_id}"),
                "summary": f"Score: {score} | Comments: {item.get('descendants', 0)}",
                "image": "",
            })
            collected += 1
            time.sleep(0.05)  # be polite to Firebase API

        log.info("HN: fetched %d articles (score >= %d)", len(articles), HN_MIN_SCORE)
    except Exception as exc:
        err = f"Hacker News fetch failed: {exc}"
        log.warning(err)
        return [], err
    return articles, None


# ─── AI Summarisation ────────────────────────────────────────────────────────

def build_prompt(articles: list[dict]) -> str:
    lines = []
    for i, art in enumerate(articles, 1):
        lines.append(
            f"{i}. [{art['source']}] {art['title']}\n"
            f"   Context: {art['summary'][:300]}"
        )
    articles_text = "\n\n".join(lines)

    topics = "、".join(f"「{c}」" for c in TOPIC_CATEGORIES)
    return (
        "你是一位專業的香港 IT 財經科技記者。\n"
        "請為以下每則新聞寫一段繁體中文（香港用語）的簡短描述，並為它揀選一個主題分類。\n\n"
        "規則：\n"
        "1. 保留所有英文技術術語（如 API、LLM、open-source、PoC、CVE、IPO、SaaS 等）\n"
        "2. 每則描述一至兩句話，突出商業影響或技術重點\n"
        f"3. category 必須完全照抄以下其中一個：{topics}\n"
        f"4. 只輸出一個 JSON 陣列，剛好 {len(articles)} 個元素，順序與新聞編號一致，"
        "每個元素格式為 {\"category\": \"分類\", \"desc\": \"描述\"}。"
        "不要加入前言、後記或 markdown 代碼框。\n\n"
        "新聞原文：\n"
        f"{articles_text}"
    )

def _summarise_batch(articles: list[dict]) -> list[dict]:
    """One OpenRouter call. Returns [{"category", "desc"}] aligned with articles; raises on failure."""
    prompt = build_prompt(articles)
    # Body is UTF-8 encoded explicitly. HTTP *headers* must stay ASCII:
    # http.client encodes them as latin-1, so a CJK X-Title raises
    # "'latin-1' codec can't encode characters".
    body = json.dumps(
        {
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 8192,  # reasoning model: thinking tokens count too
            "temperature": 0.3,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    resp = requests.post(
        OPENROUTER_URL,
        headers={
            "Authorization": f"Bearer {OPENROUTER_API_KEY}",
            "Content-Type": "application/json; charset=utf-8",
            "HTTP-Referer": "https://github.com/it-daily-agent",
            "X-Title": "IT Daily Brief",
        },
        data=body,
        timeout=90,
    )
    if not resp.ok:
        raise RuntimeError(f"{resp.status_code} {resp.text[:300]}")
    content = resp.json()["choices"][0]["message"]["content"]
    items = json.loads(content[content.index("["): content.rindex("]") + 1])
    if not isinstance(items, list) or len(items) != len(articles):
        raise ValueError(f"expected {len(articles)} items, got {len(items)}")
    results = []
    for item in items:
        if not isinstance(item, dict):  # tolerate a bare description string
            item = {"desc": item}
        category = str(item.get("category", "")).strip()
        results.append({
            "desc": str(item.get("desc", "")).strip(),
            "category": category if category in TOPIC_CATEGORIES else DEFAULT_TOPIC,
        })
    log.info("LLM: %d descriptions received", len(results))
    return results

def summarise_with_llm(articles: list[dict]) -> tuple[list[dict], list[str]]:
    """Summarise + classify in batches. Returns (results aligned with articles, error messages).

    A failed batch yields empty dicts for its articles, so callers fall back per article.
    """
    results: list[dict] = []
    errors: list[str] = []
    for start in range(0, len(articles), LLM_BATCH_SIZE):
        batch = articles[start:start + LLM_BATCH_SIZE]
        try:
            results.extend(_summarise_batch(batch))
        except Exception as exc:
            err = f"OpenRouter LLM call failed (articles {start + 1}-{start + len(batch)}): {exc}"
            log.warning(err)
            errors.append(err)
            results.extend({} for _ in batch)
    return results, errors

# ─── Telegram Delivery ───────────────────────────────────────────────────────

def telegram_call(method: str, payload: dict, files: dict | None = None) -> bool:
    """POST to the Telegram Bot API. Returns True on success."""
    data = {"chat_id": TELEGRAM_CHAT_ID, "parse_mode": "HTML", **payload}
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}"
    for attempt in range(1, 4):
        try:
            if files:  # multipart upload
                resp = requests.post(url, data=data, files=files, timeout=60)
            else:
                resp = requests.post(url, json=data, timeout=20)
        except requests.RequestException as exc:  # e.g. connection reset by peer
            log.warning("Telegram %s attempt %d/3 failed: %s", method, attempt, exc)
            time.sleep(2 * attempt)
            continue
        if resp.status_code == 429:  # rate limited: wait as Telegram asks, then retry
            wait = resp.json().get("parameters", {}).get("retry_after", 5)
            log.warning("Telegram rate limit, waiting %ss", wait)
            time.sleep(wait + 1)
            continue
        if not resp.ok:
            log.error("Telegram %s error %s: %s", method, resp.status_code, resp.text)
        time.sleep(1.1)  # stay under Telegram's ~1 msg/sec per-chat limit
        return resp.ok
    return False

def send_text(text: str) -> None:
    if not telegram_call("sendMessage", {"text": text, "disable_web_page_preview": True}):
        raise RuntimeError("Telegram sendMessage failed")

def download_image(url: str) -> bytes | None:
    """Download an image and return JPEG/PNG bytes Telegram accepts (WebP etc. are converted)."""
    if not url:
        return None
    # Unwire/WordPress feeds give "-150x150" thumbnails; prefer the full-size original
    candidates = [re.sub(r"-\d+x\d+(?=\.\w+(\?|$))", "", url), url]
    for candidate in dict.fromkeys(candidates):
        try:
            r = requests.get(candidate, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; ITDailyBot/1.0)"})
            if not r.ok or len(r.content) > 10_000_000:
                continue
            img = Image.open(io.BytesIO(r.content))
            if img.format in ("JPEG", "PNG"):
                return r.content
            buf = io.BytesIO()
            img.convert("RGB").save(buf, "JPEG", quality=90)
            return buf.getvalue()
        except Exception as exc:
            log.info("Image unusable %s: %s", candidate, exc)
    log.warning("No usable image for %s", url)
    return None

def send_article(art: dict, desc: str) -> None:
    """Send one article: image + hyperlinked title + description."""
    title = html.escape(art["title"])
    link = html.escape(art["url"], quote=True)
    head = f'<b><a href="{link}">{title}</a></b>\n\n'
    tail = f"\n\n<i>{art['emoji']} {html.escape(art['source'])}</i>"
    photo = download_image(art.get("image", ""))

    # Photo captions are capped at 1024 chars, messages at 4096 (counted after parsing,
    # so escaped entities count as one char; trimming raw text keeps entities intact).
    limit = (1024 if photo else 4096) - len(html.unescape(head + tail)) - 5
    desc = desc if len(desc) <= limit else desc[:max(limit, 0)].rstrip() + "…"
    text = head + html.escape(desc) + tail

    if photo and telegram_call("sendPhoto", {"caption": text}, files={"photo": ("image.jpg", photo)}):
        return
    # No usable image, or Telegram rejected it → plain message with the same content
    send_text(text)

# ─── Message Builder ─────────────────────────────────────────────────────────

BANNER = "━━━━━━━━━━━━━━"

def build_header(total_articles: int, total_categories: int) -> str:
    now = now_hkt()
    weekdays = ["一", "二", "三", "四", "五", "六", "日"]
    date_str = now.strftime(f"%Y-%m-%d (週{weekdays[now.weekday()]})")
    return (
        f"{BANNER}\n"
        f"📡 <b>IT 智囊日報</b>\n"
        f"📅 <b>{date_str}</b>\n"
        f"📰 共 {total_articles} 篇 · {total_categories} 個分類\n"
        f"{BANNER}"
    )

def build_category_heading(category: str, count: int) -> str:
    return f"{BANNER}\n📂 <b>{html.escape(category)}</b>（{count}）\n{BANNER}"

def build_footer(total_fetched: int, total_deduped: int, errors: list[str]) -> str:
    parts = [
        f"📊 分析 {total_fetched} 篇文章（去重後 {total_deduped} 篇）",
        "🤖 Nemotron 3.5 Super via OpenRouter",
        f"⏰ {now_hkt().strftime('%Y-%m-%d %H:%M')} HKT",
    ]
    if errors:
        parts.append("\n⚠️ <b>部分數據源異常：</b>")
        parts.extend(f"  • {html.escape(e)}" for e in errors)
    return "\n".join(parts)

# ─── Main ────────────────────────────────────────────────────────────────────

def main():
    log.info("=== IT 智囊日報 starting at %s ===", now_hkt().strftime("%Y-%m-%d %H:%M HKT"))
    all_articles: list[dict] = []
    errors: list[str] = []

    # Fetch RSS sources
    for source in RSS_SOURCES:
        arts, err = fetch_rss(source)
        all_articles.extend(arts)
        if err:
            errors.append(err)

    # Fetch Hacker News
    hn_arts, hn_err = fetch_hacker_news()
    all_articles.extend(hn_arts)
    if hn_err:
        errors.append(hn_err)

    total_fetched = len(all_articles)
    log.info("Total fetched before dedup: %d", total_fetched)

    # Deduplicate across sources
    unique_articles = deduplicate(all_articles)
    total_deduped = len(unique_articles)
    log.info("After dedup: %d articles", total_deduped)

    log.info("Sending to Telegram...")

    if not unique_articles:
        send_text(build_header(0, 0))
        errors.append("All sources returned no articles.")
        send_text("⚠️ 今日未能取得任何新聞文章，請檢查數據源。")
    else:
        enrich_articles(unique_articles)
        results, llm_errs = summarise_with_llm(unique_articles)
        errors.extend(llm_errs)

        # Group by category: HK first (fixed by source), then LLM topics. When the LLM
        # failed, global articles fall back to the feed's own description / default topic.
        groups: dict[str, list[tuple[dict, str]]] = {c: [] for c in [HK_CATEGORY, *TOPIC_CATEGORIES]}
        for art, res in zip(unique_articles, results):
            category = art["category"] or res.get("category", DEFAULT_TOPIC)
            groups[category].append((art, res.get("desc") or art["summary"]))

        non_empty = {c: items for c, items in groups.items() if items}
        send_text(build_header(total_deduped, len(non_empty)))

        for category, items in non_empty.items():
            send_text(build_category_heading(category, len(items)))
            for art, desc in items:
                try:
                    send_article(art, desc)
                except Exception as exc:  # don't let one failed article abort the whole digest
                    log.error("Failed to send '%s': %s", art["title"][:60], exc)
                    errors.append(f"Telegram send failed: {art['title'][:40]}")

    send_text(build_footer(total_fetched, total_deduped, errors))
    log.info("=== Done ===")


if __name__ == "__main__":
    main()
