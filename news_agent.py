#!/usr/bin/env python3
"""
IT 智囊日報 — $0 Cost Global & HK IT News AI Agent
Fetches IT news from TechCrunch, Hacker News, and Unwire.pro,
summarises via OpenRouter (Nemotron Super 49B), and pushes to Telegram.
"""

import json
import os
import time
import logging
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher

import feedparser
import requests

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

MODEL = "nvidia/nemotron-super-49b-v1:free"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

HKT = timezone(timedelta(hours=8))
LOOKBACK_HOURS = 24
MAX_PER_SOURCE = 10
HN_MIN_SCORE   = 100
# Title similarity threshold for cross-source deduplication (0–1)
DEDUP_THRESHOLD = 0.75

RSS_SOURCES = [
    {
        "name": "TechCrunch",
        "url": "https://techcrunch.com/feed/",
        "category": "🌐 全球科技動態",
        "emoji": "🌐",
    },
    {
        "name": "Unwire.pro",
        "url": "https://unwire.pro/feed/",
        "category": "🇭🇰 香港本地創科",
        "emoji": "🇭🇰",
    },
]

HN_SOURCE = {
    "name": "Hacker News",
    "category": "🔧 極客技術前線",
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
                "category": source["category"],
                "title": entry.get("title", "").strip(),
                "url": entry.get("link", ""),
                "summary": entry.get("summary", entry.get("description", ""))[:500],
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
                "category": HN_SOURCE["category"],
                "title": item.get("title", "").strip(),
                "url": item.get("url", f"https://news.ycombinator.com/item?id={story_id}"),
                "summary": f"Score: {score} | Comments: {item.get('descendants', 0)}",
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
            f"   URL: {art['url']}\n"
            f"   Context: {art['summary'][:300]}"
        )
    articles_text = "\n\n".join(lines)

    return (
        "你是一位專業的香港 IT 財經科技記者。\n"
        "請將以下英文/中文新聞標題及摘要，提煉並翻譯成繁體中文（香港用語）。\n\n"
        "規則：\n"
        "1. 保留所有英文技術術語（如 API、LLM、open-source、PoC、CVE、IPO、SaaS 等）\n"
        "2. 每則新聞用一至兩句話總結，突出商業影響或技術重點\n"
        "3. 嚴格按新聞的來源分類輸出，格式如下：\n\n"
        "🌐 全球科技動態 (TechCrunch)\n"
        "1. [一句繁體中文摘要]\n"
        "2. [一句繁體中文摘要]\n\n"
        "🔧 極客技術前線 (Hacker News)\n"
        "1. [一句繁體中文摘要]\n\n"
        "🇭🇰 香港本地創科 (Unwire.pro)\n"
        "1. [一句繁體中文摘要]\n\n"
        "只輸出格式化摘要，不要加入前言、後記或任何額外說明。\n\n"
        "新聞原文：\n"
        f"{articles_text}"
    )

def summarise_with_llm(articles: list[dict]) -> tuple[str, str | None]:
    """Call OpenRouter API and return (summary_text, error_msg)."""
    if not articles:
        return "", "No articles to summarise."
    try:
        prompt = build_prompt(articles)
        # Serialize manually with ensure_ascii=False to preserve CJK/emoji chars.
        # Using requests' json= kwarg can default to latin-1 encoding when the
        # Content-Type header is set explicitly, causing UnicodeEncodeError.
        body = json.dumps(
            {
                "model": MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 2048,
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
                "X-Title": "IT 智囊日報",
            },
            data=body,
            timeout=90,
        )
        resp.raise_for_status()
        data = resp.json()
        summary = data["choices"][0]["message"]["content"].strip()
        log.info("LLM: summary received (%d chars)", len(summary))
        return summary, None
    except Exception as exc:
        err = f"OpenRouter LLM call failed: {exc}"
        log.warning(err)
        return "", err

# ─── Telegram Delivery ───────────────────────────────────────────────────────

def send_telegram(text: str) -> None:
    """Send a message via Telegram Bot API (MarkdownV2, split if > 4096 chars)."""
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    # Telegram max message length is 4096 chars
    chunks = [text[i:i+4000] for i in range(0, len(text), 4000)]
    for chunk in chunks:
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": chunk,
            "parse_mode": "Markdown",
            "disable_web_page_preview": True,
        }
        resp = requests.post(url, json=payload, timeout=15)
        if not resp.ok:
            log.error("Telegram error %s: %s", resp.status_code, resp.text)
        resp.raise_for_status()
        log.info("Telegram: chunk sent (%d chars)", len(chunk))
        time.sleep(0.3)

# ─── Message Builder ─────────────────────────────────────────────────────────

def build_message(
    summary: str,
    total_fetched: int,
    total_deduped: int,
    errors: list[str],
) -> str:
    now = now_hkt()
    weekdays = ["一", "二", "三", "四", "五", "六", "日"]
    weekday = weekdays[now.weekday()]
    date_str = now.strftime(f"%Y-%m-%d (週{weekday})")

    header = (
        f"📡 *IT 智囊日報 | {date_str}*\n"
        f"{'─' * 30}\n\n"
    )

    footer_parts = [
        f"\n{'─' * 30}",
        f"📊 分析 {total_fetched} 篇文章（去重後 {total_deduped} 篇）",
        f"🤖 Nemotron Super 49B via OpenRouter",
        f"⏰ {now.strftime('%Y-%m-%d %H:%M')} HKT",
    ]
    if errors:
        footer_parts.append("\n⚠️ *部分數據源異常：*")
        for e in errors:
            footer_parts.append(f"  • {e}")
    footer = "\n".join(footer_parts)

    return header + summary + footer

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

    if not unique_articles:
        summary = "⚠️ 今日未能取得任何新聞文章，請檢查數據源。"
        errors.append("All sources returned no articles.")
    else:
        summary, llm_err = summarise_with_llm(unique_articles)
        if llm_err:
            errors.append(llm_err)
            summary = "⚠️ AI 摘要生成失敗，以下為原始標題：\n\n" + "\n".join(
                f"• [{a['source']}] {a['title']}" for a in unique_articles
            )

    message = build_message(summary, total_fetched, total_deduped, errors)

    log.info("Sending to Telegram...")
    send_telegram(message)
    log.info("=== Done ===")


if __name__ == "__main__":
    main()
