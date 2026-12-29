#!/usr/bin/env python3
"""
IT 智囊日報 — $0 Cost Global & HK IT News AI Agent
Fetches IT news from TechCrunch, Hacker News, and Unwire.pro,
summarises via OpenRouter (Nemotron 3.5 Super), builds a static web page
(GitHub Pages) and sends a short Telegram message linking to it.

Usage:
  python news_agent.py          # fetch + summarise + write docs/ + stash Telegram message
  python news_agent.py notify   # wait for the page to go live, then send the Telegram message
"""

import html
import json
import os
import re
import sys
import time
import logging
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher
from urllib.parse import urljoin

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

MODEL = "nvidia/nemotron-3.5-super-vl:free"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

HKT = timezone(timedelta(hours=8))
LOOKBACK_HOURS = 24
MAX_PER_SOURCE = 20
LLM_BATCH_SIZE = 10  # articles per LLM call, keeps the reasoning model's output from being truncated
LLM_ATTEMPTS = 3     # passes over the articles that still lack a valid description / category
LLM_CACHE_FILE = os.path.join("docs", "llm_cache.json")  # url -> {category, desc, day}; keeps reruns consistent
LLM_CACHE_DAYS = 7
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
        "2. 每則描述約 80 至 150 字（三至四句話），交代事件背景、重點內容及商業影響或技術重點\n"
        "3. 描述必須全部用繁體中文書寫；即使原文是英文，也必須翻譯，絕不可照抄英文原文\n"
        f"4. category 必須完全照抄以下其中一個：{topics}\n"
        "5. 分類準則：\n"
        "   - AI 與機器學習：AI 模型、AI 公司（OpenAI、Anthropic 等）、LLM、AI 應用及 AI 政策\n"
        "   - 資安與隱私：漏洞、入侵、木馬、供應鏈攻擊、私隱、加密\n"
        "   - 開發與開源：程式語言、框架、開發工具、開源專案及發佈、作業系統、系統管理\n"
        "   - 商業與融資：融資、收購、IPO、初創公司、市場、營運及經濟\n"
        "   - 硬件與消費科技：手機、電腦、晶片、穿戴裝置、電動車、消費電子\n"
        "   - 其他科技：只限以上都不適合的新聞（如科學、時事、政治、一般社會新聞）\n"
        "   同一則新聞若符合多個分類，以其主要主題為準；有明確主題時不要揀「其他科技」。\n"
        f"6. 只輸出一個 JSON 陣列，剛好 {len(articles)} 個元素，順序與新聞編號一致，"
        "每個元素格式為 {\"category\": \"分類\", \"desc\": \"描述\"}。"
        "不要加入前言、後記或 markdown 代碼框。\n\n"
        "新聞原文：\n"
        f"{articles_text}"
    )

HAS_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

def _summarise_batch(articles: list[dict]) -> list[dict]:
    """One OpenRouter call. Returns [{"category", "desc"}] aligned with articles; raises on failure.

    An item whose description is not Chinese or whose category is not one of
    TOPIC_CATEGORIES comes back as {} so the caller can retry it.
    """
    prompt = build_prompt(articles)
    # Body is UTF-8 encoded explicitly. HTTP *headers* must stay ASCII:
    # http.client encodes them as latin-1, so a CJK X-Title raises
    # "'latin-1' codec can't encode characters".
    body = json.dumps(
        {
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 8192,  # reasoning model: thinking tokens count too
            "temperature": 0,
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
    if not content or "[" not in content or "]" not in content:
        raise ValueError("no JSON array in LLM output (empty or truncated)")
    items = json.loads(content[content.index("["): content.rindex("]") + 1])
    if not isinstance(items, list) or len(items) != len(articles):
        raise ValueError(f"expected {len(articles)} items, got {len(items)}")
    results = []
    for item in items:
        if not isinstance(item, dict):
            results.append({})
            continue
        category = str(item.get("category", "")).strip()
        desc = str(item.get("desc", "")).strip()
        valid = category in TOPIC_CATEGORIES and HAS_CJK_RE.search(desc)
        results.append({"desc": desc, "category": category} if valid else {})
    log.info("LLM: %d/%d valid items received", sum(1 for r in results if r), len(results))
    return results

def load_llm_cache() -> dict[str, dict]:
    try:
        with open(LLM_CACHE_FILE, encoding="utf-8") as f:
            cache = json.load(f)
        return cache if isinstance(cache, dict) else {}
    except (OSError, ValueError):
        return {}

def save_llm_cache(cache: dict[str, dict]) -> None:
    cutoff = (now_hkt() - timedelta(days=LLM_CACHE_DAYS)).strftime("%Y-%m-%d")
    kept = {url: v for url, v in cache.items() if v.get("day", "") >= cutoff}
    os.makedirs(os.path.dirname(LLM_CACHE_FILE), exist_ok=True)
    with open(LLM_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(kept, f, ensure_ascii=False, indent=0)

def summarise_with_llm(articles: list[dict]) -> tuple[list[dict], list[str]]:
    """Summarise + classify in batches. Returns (results aligned with articles, error messages).

    Results are cached by URL (docs/llm_cache.json) so re-running on the same day keeps
    the same category and description. Articles without a valid result are retried up to
    LLM_ATTEMPTS times; any still missing come back as {} so callers fall back per article.
    """
    cache = load_llm_cache()
    results: list[dict] = [
        {"desc": cache[a["url"]]["desc"], "category": cache[a["url"]]["category"]}
        if a["url"] in cache else {}
        for a in articles
    ]
    last_error = ""
    for attempt in range(1, LLM_ATTEMPTS + 1):
        pending = [i for i, r in enumerate(results) if not r]
        if not pending:
            break
        log.info("LLM pass %d: %d article(s) to process", attempt, len(pending))
        for start in range(0, len(pending), LLM_BATCH_SIZE):
            idx = pending[start:start + LLM_BATCH_SIZE]
            try:
                for i, res in zip(idx, _summarise_batch([articles[i] for i in idx])):
                    results[i] = res
            except Exception as exc:
                last_error = str(exc)
                log.warning("OpenRouter LLM call failed (pass %d): %s", attempt, exc)

    today = now_hkt().strftime("%Y-%m-%d")
    for art, res in zip(articles, results):
        if res:
            cache[art["url"]] = {**res, "day": today}
    save_llm_cache(cache)

    missing = sum(1 for r in results if not r)
    errors = []
    if missing:
        errors.append(
            f"OpenRouter LLM: {missing} 篇文章經 {LLM_ATTEMPTS} 次嘗試仍未能翻譯／分類"
            + (f"（{last_error}）" if last_error else "")
        )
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


# ─── Message Builder (Telegram) ──────────────────────────────────────────────

BANNER = "━━━━━━━━━━━━━━"

def date_label() -> str:
    weekdays = ["一", "二", "三", "四", "五", "六", "日"]
    now = now_hkt()
    return now.strftime(f"%Y-%m-%d (週{weekdays[now.weekday()]})")

def build_header(total_articles: int, total_categories: int) -> str:
    return (
        f"{BANNER}\n"
        f"📡 <b>IT 智囊日報</b>\n"
        f"📅 <b>{date_label()}</b>\n"
        f"📰 共 {total_articles} 篇 · {total_categories} 個分類\n"
        f"{BANNER}"
    )

def build_telegram_message(groups: dict[str, list], total_articles: int, page_url: str, has_errors: bool) -> str:
    """Short digest message: header, article count per category and the web page link."""
    lines = [build_header(total_articles, len(groups)), ""]
    lines.extend(f"{html.escape(category)}（{len(items)}）" for category, items in groups.items())
    if page_url:
        lines.append(f'\n🔗 <a href="{html.escape(page_url, quote=True)}">打開網頁版睇全部新聞</a>')
    if has_errors:
        lines.append("\n⚠️ 部分數據源異常，詳情見網頁底部")
    return "\n".join(lines)

# ─── Web Page (GitHub Pages) ─────────────────────────────────────────────────

DOCS_DIR = "docs"
PENDING_MESSAGE_FILE = "telegram_message.json"  # handed from the build step to the notify step
PAGE_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.html$")
PAGE_WAIT_SECONDS = 300  # how long `notify` waits for the page to go live before sending anyway

PAGE_CSS = """
body{margin:0;background:#f4f5f7;color:#1c1e21;font:16px/1.6 -apple-system,"Segoe UI","PingFang HK","Noto Sans TC",sans-serif}
.wrap{max-width:760px;margin:0 auto;padding:16px}
header{background:#1f2937;color:#fff;border-radius:12px;padding:20px;margin-bottom:16px}
header h1{margin:0 0 4px;font-size:24px}header p{margin:2px 0;color:#d1d5db}
h2{font-size:18px;margin:28px 0 12px;padding-bottom:6px;border-bottom:2px solid #d1d5db}
.card{display:flex;background:#fff;border-radius:12px;overflow:hidden;margin-bottom:14px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
.card img{flex:0 0 25%;width:25%;min-height:120px;object-fit:cover}
.card .body{flex:1;min-width:0;padding:14px 16px}
.card h3{margin:0 0 6px;font-size:17px}.card h3 a{color:#111827;text-decoration:none}.card h3 a:hover{text-decoration:underline}
.card p{margin:0 0 8px}.src{font-size:13px;color:#6b7280}
nav a,footer a{color:#2563eb}
footer{margin:28px 0 8px;font-size:13px;color:#6b7280}
ul.dates{list-style:none;padding:0;display:flex;flex-wrap:wrap;gap:8px}
ul.dates a{display:block;background:#fff;border-radius:8px;padding:6px 12px;text-decoration:none;color:#2563eb}
"""

def render_article(art: dict, desc: str) -> str:
    title = html.escape(art["title"])
    link = html.escape(art["url"], quote=True)
    image = (
        f'<img src="{html.escape(art["image"], quote=True)}" alt="" loading="lazy" '
        'referrerpolicy="no-referrer" onerror="this.remove()">'
        if art.get("image") else ""
    )
    return (
        f'<article class="card">{image}<div class="body">'
        f'<h3><a href="{link}" target="_blank" rel="noopener">{title}</a></h3>'
        f"<p>{html.escape(desc)}</p>"
        f'<div class="src">{art["emoji"]} {html.escape(art["source"])}</div>'
        "</div></article>"
    )

def render_digest(groups: dict[str, list], total_fetched: int, total_deduped: int, errors: list[str]) -> str:
    """Body HTML of one day's digest (header, categories with articles, footer)."""
    parts = [
        "<header><h1>📡 IT 智囊日報</h1>"
        f"<p>📅 {html.escape(date_label())}</p>"
        f"<p>📰 共 {total_deduped} 篇 · {len(groups)} 個分類</p></header>"
    ]
    for category, items in groups.items():
        parts.append(f"<section><h2>📂 {html.escape(category)}（{len(items)}）</h2>")
        parts.extend(render_article(art, desc) for art, desc in items)
        parts.append("</section>")
    footer = [
        f"📊 分析 {total_fetched} 篇文章（去重後 {total_deduped} 篇）",
        "🤖 Nemotron 3.5 Super via OpenRouter",
        f"⏰ {now_hkt().strftime('%Y-%m-%d %H:%M')} HKT",
    ]
    parts.append("<footer>" + "<br>".join(footer))
    if errors:
        parts.append("<br><br>⚠️ <b>部分數據源異常：</b><br>" + "<br>".join(f"• {html.escape(e)}" for e in errors))
    parts.append("</footer>")
    return "\n".join(parts)

def render_page(title: str, body: str, nav: str = "") -> str:
    return (
        '<!DOCTYPE html><html lang="zh-HK"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title><style>{PAGE_CSS}</style></head>"
        f'<body><div class="wrap">{nav}{body}</div></body></html>'
    )

def write_site(day: str, body: str) -> None:
    """Write docs/<day>.html plus docs/index.html (latest digest + list of past days)."""
    os.makedirs(DOCS_DIR, exist_ok=True)
    open(os.path.join(DOCS_DIR, ".nojekyll"), "a").close()  # serve files as-is, no Jekyll

    title = f"IT 智囊日報 {day}"
    with open(os.path.join(DOCS_DIR, f"{day}.html"), "w", encoding="utf-8") as f:
        f.write(render_page(title, body, '<nav><a href="index.html">← 最新一期 / 過往日期</a></nav>'))

    days = sorted((n[:-5] for n in os.listdir(DOCS_DIR) if PAGE_NAME_RE.match(n)), reverse=True)
    archive = (
        "<h2>🗂️ 過往日期</h2><ul class=\"dates\">"
        + "".join(f'<li><a href="{d}.html">{d}</a></li>' for d in days)
        + "</ul>"
    )
    with open(os.path.join(DOCS_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(render_page("IT 智囊日報", body + archive))

def site_base_url() -> str:
    """Public GitHub Pages URL of this repo (SITE_URL overrides), or '' when unknown."""
    explicit = os.environ.get("SITE_URL", "").strip()
    if explicit:
        return explicit.rstrip("/") + "/"
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in repo:
        return ""
    owner, name = repo.split("/", 1)
    return f"https://{owner.lower()}.github.io/{name}/"

# ─── Main ────────────────────────────────────────────────────────────────────

def build() -> None:
    """Fetch, summarise, write the web page and stash the Telegram message for `notify`."""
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
        # Nothing to publish: warn on Telegram right away, `notify` then has nothing to send.
        send_text(build_header(0, 0))
        send_text("⚠️ 今日未能取得任何新聞文章，請檢查數據源。")
        log.info("=== Done (no articles) ===")
        return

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

    day = now_hkt().strftime("%Y-%m-%d")
    write_site(day, render_digest(non_empty, total_fetched, total_deduped, errors))
    log.info("Web page written to %s/%s.html", DOCS_DIR, day)

    base = site_base_url()
    page_url = f"{base}{day}.html" if base else ""
    message = build_telegram_message(non_empty, total_deduped, page_url, bool(errors))
    with open(PENDING_MESSAGE_FILE, "w", encoding="utf-8") as f:
        json.dump({"text": message, "url": page_url}, f, ensure_ascii=False)
    log.info("=== Done ===")

def notify() -> None:
    """Send the stashed Telegram message once the web page is reachable."""
    if not os.path.exists(PENDING_MESSAGE_FILE):
        log.info("No pending Telegram message, nothing to send.")
        return
    with open(PENDING_MESSAGE_FILE, encoding="utf-8") as f:
        pending = json.load(f)

    url = pending["url"]
    if url:
        deadline = time.time() + PAGE_WAIT_SECONDS
        while True:
            try:
                if requests.get(url, timeout=10).status_code == 200:
                    log.info("Page is live: %s", url)
                    break
            except requests.RequestException as exc:
                log.info("Page check failed: %s", exc)
            if time.time() >= deadline:
                log.warning("Page not live after %ds, sending Telegram message anyway", PAGE_WAIT_SECONDS)
                break
            time.sleep(15)
    send_text(pending["text"])
    log.info("Telegram message sent")


if __name__ == "__main__":
    notify() if sys.argv[1:] == ["notify"] else build()
