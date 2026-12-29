# 📡 IT 智囊日報 — $0 Cost Global & HK IT News AI Agent

> 每天早上自動生成一個新聞網頁（GitHub Pages），並用 Telegram 發一則短訊息連去網頁。用 3 分鐘掌握過去 24 小時全球科技巨頭與香港本地創科市場的最新動態。

[![GitHub Actions](https://img.shields.io/badge/Runs%20on-GitHub%20Actions-2088FF?logo=github-actions&logoColor=white)](https://github.com/features/actions)
[![OpenRouter](https://img.shields.io/badge/LLM-OpenRouter%20%7C%20Nemotron--Super-412991?logo=nvidia&logoColor=white)](https://openrouter.ai)
[![Telegram](https://img.shields.io/badge/Delivery-Telegram%20Bot-26A5E4?logo=telegram&logoColor=white)](https://core.telegram.org/bots)
[![Cost](https://img.shields.io/badge/Monthly%20Cost-%240-brightgreen)](https://github.com/features/actions)

---

## ✨ Features

- **$0 運行成本** — 完全依賴各大平台免費額度，無需伺服器
- **全自動排程** — GitHub Actions cron 每天 09:00 HKT 觸發，無需長開機器
- **三大數據源** — 覆蓋全球 IT 商業、極客技術前線及香港本地創科
- **AI 提煉翻譯** — OpenRouter (NVIDIA Nemotron 3.5 Super) 將英文原文翻譯並提煉為繁體中文（香港用語），保留英文技術術語
- **智能去重** — 跨數據源 URL/標題相似度去重，避免重複資訊
- **主題分類** — 香港本地新聞獨立一區；全球新聞由 AI 按主題（AI、資安、開發與開源、商業與融資、硬件與消費科技、其他科技）分組，每組前附分類標題
- **新聞網頁** — 每日生成一頁靜態 HTML（`docs/YYYY-MM-DD.html`），放上 GitHub Pages；`index.html` 係最新一期，並附過往日期列表
- **Telegram 短訊息** — 只發一則：日期、各分類篇數同網頁 URL；等網頁上線後先發
- **容錯推送** — 任一數據源或 AI 失敗時，仍生成可用內容，錯誤提示顯示喺網頁底部

---

## 🗞️ 數據源

| 數據源 | 類別 | 篩選邏輯 |
|---|---|---|
| [TechCrunch RSS](https://techcrunch.com/feed/) | 全球 IT 商業・融資・Startups | 最新 20 篇（過去 24 小時） |
| [Hacker News API](https://hacker-news.firebaseio.com) | 極客技術・開源・資安漏洞 | Score ≥ 100，取前 20 篇（過去 24 小時，實際數量可能少於 20） |
| [Unwire.pro RSS](https://unwire.pro/feed/) | 香港本地企業 IT・創科政策・大灣區 | 最新 20 篇（過去 24 小時） |

---

## 🏗️ 系統架構

```
┌─────────────────────────────────────────────────────────┐
│                  GitHub Actions (09:00 HKT)             │
└─────────────────────────┬───────────────────────────────┘
                           │ Trigger
                           ▼
                   news_agent.py
                           │
          ┌───────────────┼───────────────┐
          ▼               ▼               ▼
   TechCrunch RSS   Hacker News API  Unwire.pro RSS
          │               │               │
          └───────────────┼───────────────┘
                           │ Merge + De-duplicate + Filter 24h
                           ▼
              OpenRouter API (Nemotron 3.5 Super)
              Summarise + Translate → 繁中 HK
                          │
                          ▼
             固定 HTML template → docs/*.html
                          │ git commit + push
                          ▼
                     GitHub Pages
                          │ 網頁上線後
                          ▼
                 Telegram Bot API
         一則短訊息（分類篇數 + 網頁 URL）
```

Workflow 分三步：`python news_agent.py`（抓取、摘要、寫 `docs/`）→ commit + push `docs/` → `python news_agent.py notify`（輪詢網頁上線，最多等 5 分鐘，然後發 Telegram）。

---

## 📁 Project Structure

```
your-repo/
├── .github/
│   └── workflows/
│       └── daily_news.yml      # Scheduler & runner
├── news_agent.py               # Core: fetch → dedupe → summarise → build page → notify
├── docs/                       # Generated web pages (served by GitHub Pages)
│   ├── index.html              #   latest digest + list of past days
│   └── YYYY-MM-DD.html         #   one page per day
├── requirements.txt            # Python dependencies
└── README.md                   # This file
```

---

## ⚙️ Tech Stack & Cost Breakdown

| Component | Tool | Free Tier Limit | Est. Monthly Usage |
|---|---|---|---|
| Scheduler | GitHub Actions | 2,000 min/month | < 60 min |
| RSS Parsing | `feedparser` Python | N/A (open source) | — |
| AI Brain | OpenRouter — `nvidia/nemotron-3.5-super-vl:free` | Free tier | ~30 req/month |
| Delivery | Telegram Bot API | Unlimited | ~30 pushes |
| **Total Cost** | | | **$0 / month** |

---

## 🚀 Setup & Deployment

### Step 1 — Create Your Telegram Bot

1. Open Telegram and search for **@BotFather**
2. Send `/newbot` and follow the prompts
3. Copy your **Bot Token** (looks like `123456:ABCdef...`)
4. Start a chat with your new bot, then visit:
   ```
   https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates
   ```
5. Send any message to your bot, refresh the URL above, and copy your **Chat ID** (a number like `987654321`)

### Step 2 — Get Your OpenRouter API Key

1. Sign up at [openrouter.ai](https://openrouter.ai)
2. Go to **Keys** → **Create Key**
3. Copy your API key (starts with `sk-or-...`)
4. The model used is **`nvidia/nemotron-3.5-super-vl:free`** (no credits needed)

### Step 3 — Create a GitHub Repository

1. Go to [github.com/new](https://github.com/new)
2. Create the repository （GitHub Pages 免費版需要 **Public** repo）

> ⚠️ Public repo 嘅網頁同 `docs/` 內容係公開，知 URL 嘅人都睇到。

### Step 4 — Add GitHub Secrets

Go to your repo → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**

Add the following **3 secrets**:

| Secret Name | Value |
|---|---|
| `TELEGRAM_TOKEN` | Your Telegram Bot Token |
| `TELEGRAM_CHAT_ID` | Your Telegram Chat ID |
| `OPENROUTER_API_KEY` | Your OpenRouter API Key |

> ⚠️ **Never commit credentials to your code.** GitHub Secrets are encrypted and injected as environment variables at runtime only.

### Step 5 — Upload Project Files

Upload these files to your repository root:
- `news_agent.py`
- `requirements.txt`
- `.github/workflows/daily_news.yml`

The workflow will automatically activate and run on the next scheduled time.

### Step 5b — Enable GitHub Pages

Repo → **Settings** → **Pages** → **Build and deployment** → Source: **Deploy from a branch** → Branch: **`main`** / folder **`/docs`** → Save.

網頁 URL：`https://<owner>.github.io/<repo>/`（最新一期），`https://<owner>.github.io/<repo>/YYYY-MM-DD.html`（指定日期）。URL 由 Actions 內嘅 `GITHUB_REPOSITORY` 自動推算；如用自訂網域，可加環境變數 `SITE_URL` 覆蓋。

### Step 6 — Test Immediately (Optional)

To trigger a manual run without waiting for 09:00 HKT:

1. Go to your repo → **Actions** tab
2. Select **IT 智囊日報 Daily News**
3. Click **Run workflow** → **Run workflow**

---

## 📱 Sample Telegram Output

```
━━━━━━━━━━━━━━
📡 IT 智囊日報
📅 2026-12-01 (週二)
📰 共 28 篇 · 5 個分類
━━━━━━━━━━━━━━

🇭🇰 香港本地創科（6）
🤖 AI 與機器學習（9）
🔐 資安與隱私（4）
💻 開發與開源（5）
💰 商業與融資（4）

🔗 打開網頁版睇全部新聞
```

網頁內容：每個分類一個區塊，每篇文章一張卡片（圖片、標題連結、繁中描述、來源），底部有統計、模型同數據源異常提示。

---

## 🔧 Customisation

### Change Scheduled Time

Edit `.github/workflows/daily_news.yml`:
```yaml
schedule:
  - cron: '0 1 * * *'   # 09:00 HKT = 01:00 UTC
```

Use [crontab.guru](https://crontab.guru) to calculate UTC time from HKT (UTC+8).

### Change AI Model

Edit `news_agent.py` and update the model string:
```python
MODEL = "nvidia/nemotron-3.5-super-vl:free"
```
Browse available free models at [openrouter.ai/models](https://openrouter.ai/models?order=newest&supported_parameters=free).

### Add More News Sources

Add any RSS feed URL to the `RSS_SOURCES` list in `news_agent.py`:
```python
RSS_SOURCES = [
    {"name": "TechCrunch", "url": "https://techcrunch.com/feed/", "category": "🌐 全球科技動態"},
    {"name": "Unwire.pro", "url": "https://unwire.pro/feed/",    "category": "🇭🇰 香港本地創科"},
    # Add your source here:
    {"name": "The Register", "url": "https://www.theregister.com/headlines.atom", "category": "🔐 資安前線"},
]
```

---

## ❓ FAQ

**Q: Why can't I use Google AI Studio / Gemini API directly from Hong Kong?**
A: Google AI Studio is currently unavailable in Hong Kong. OpenRouter.ai is an accessible alternative that proxies multiple LLM providers, including free-tier models.

**Q: What if I exceed the OpenRouter free tier?**
A: This project makes ~1 API call/day (~30/month). The Nemotron Super free tier is generous. You can also swap to any other free model on OpenRouter with a one-line change.

**Q: Will it run if one news source is down?**
A: Yes. The agent fetches each source independently. If one fails, it proceeds with the remaining sources and appends a small error note at the bottom of the digest.

**Q: Is my API key safe in GitHub Secrets?**
A: Yes. GitHub Secrets are encrypted at rest, never shown in logs, and only injected into the runner environment at execution time.

---

## 📄 License

MIT — free to use, fork, and modify.

---

*Built with GitHub Actions · OpenRouter · Telegram Bot API · feedparser*
