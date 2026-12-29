# Patch Notes — IT 智囊日報

記錄每個版本嘅更新內容。最新版本喺最頂。版本號同日期取自 git commit（`git log`）。

**目前版本：v4**

---

## v4 — 2026-12-29 (未 commit)

新聞改為生成網頁（GitHub Pages），Telegram 只發一則短訊息連去網頁。

### 更新
- 新增網頁生成：`render_article`、`render_digest`、`render_page`、`write_site`。用固定 HTML template（內嵌 CSS、響應式），輸出 `docs/YYYY-MM-DD.html` 同 `docs/index.html`（最新一期 + 過往日期列表），並寫 `docs/.nojekyll`。LLM 仍只做分類同摘要。
- Telegram 改為只發一則短訊息（`build_telegram_message`）：header、各分類篇數、網頁 URL；有數據源異常時提示睇網頁底部。數據源／LLM 錯誤清單改放網頁 footer。
- 網頁 URL 由 `GITHUB_REPOSITORY` 推算（`https://<owner>.github.io/<repo>/YYYY-MM-DD.html`），可用 `SITE_URL` 覆蓋，唔需要新 secret。
- `news_agent.py` 分為兩個模式：`python news_agent.py`（`build`：抓取、摘要、寫 `docs/`、將 Telegram 訊息存入 `telegram_message.json`）同 `python news_agent.py notify`（輪詢網頁 URL 直至 HTTP 200，最多等 300 秒，逾時照發，然後發 Telegram）。
- `daily_news.yml`：加 `permissions: contents: write`；步驟改為 build → commit + push `docs/`（無變更則跳過）→ notify。
- 移除逐篇發送相關代碼：`send_article`、`download_image`、`build_category_heading`、`build_footer`，以及 `Pillow` dependency。
- 全部來源無文章時：維持即時發 Telegram 警告，唔生成網頁。
- README 更新（features、架構、Pages 設定步驟、sample output）。新增 `web-digest-plan.md`。

### 需要手動設定
- Repo Settings → Pages → Source 選 `main` / `/docs`。
- Public repo 嘅網頁係公開 URL。

### 影響檔案
`news_agent.py`、`.github/workflows/daily_news.yml`、`requirements.txt`、`README.md`、`web-digest-plan.md`

---

## v3 — 2026-12-28 (`c12f173`)

Telegram 版面改版第 1 步：令日期同分類標題更突出。

### 更新
- `build_header` 改成多行橫幅：橫幅線、📡 標題、📅 日期獨立一行、📰「共 N 篇 · M 個分類」。
- 新增 `build_category_heading`：每個分類標題有橫幅線、📂 加粗分類名同篇數。
- `main`：header 改為 LLM 分類完成後先發，因為分類數要到呢個時候先知。無文章時發 `build_header(0, 0)`。
- 新增 `telegram-layout-plan.md`，記錄 Telegram 版面改版計劃。

### 未完成（計劃中，詳見 `telegram-layout-plan.md`）
- 每個分類合併成一則訊息，描述用可展開 blockquote。
- README 嘅 Sample Telegram Output 更新。

### 影響檔案
`news_agent.py`、`telegram-layout-plan.md`

---

## v2 — 2026-12-28 (`29ff6e4`)

每個 source 增至 20 條 + 主題分類。

### 更新
- `MAX_PER_SOURCE` 由 10 增至 20（TechCrunch、Hacker News、Unwire.pro）。
- LLM 同一個 call 輸出描述同主題分類，文章分批送入 LLM（`LLM_BATCH_SIZE = 20`），單批失敗唔影響其他批。
- 固定主題清單（`TOPIC_CATEGORIES`）：🤖 AI 與機器學習、🔐 資安與隱私、💻 開發與開源、💰 商業與融資、📱 硬件與消費科技、🌐 其他科技。LLM 回傳無效分類時 fallback 做「🌐 其他科技」。
- Unwire.pro 文章唔經 LLM 分類，直接歸入「🇭🇰 香港本地創科」。
- 輸出按分類分組發送，每個分類前面有一則標題訊息。
- LLM 完全失敗時，描述用 feed 原本嘅 summary，分類用「🌐 其他科技」。
- GitHub Actions `timeout-minutes` 由 15 增至 30，應付更多文章。
- README 更新（數據源、sample output、features）。
- 新增 `news-expansion-plan.md`。

### 影響檔案
`news_agent.py`、`.github/workflows/daily_news.yml`、`README.md`、`news-expansion-plan.md`

---

## v1.3.1 — 2026-12-28 (`97b513c`)

Telegram 發送穩定性。

### 更新
- `telegram_call` 加 retry：連線錯誤最多重試 3 次；遇到 HTTP 429 按 Telegram 要求等候後重試。
- 每篇文章發送包 try/except，單篇失敗唔會中斷整個 digest，並記入 footer 嘅異常列表。

### 影響檔案
`news_agent.py`

---

## error fix + earlier workflow trigger — 2026-12-28 (`936eb21`)

呢個 commit 冇版本號，排喺 v1.3 同 v1.3.1 之間。

### 更新
- 新增 `download_image`：自己下載圖片，再以 multipart 上傳俾 Telegram。WebP 等格式用 Pillow 轉成 JPEG。Unwire 嘅 `-150x150` 縮圖會優先試原尺寸圖。
- `requirements.txt` 加 `Pillow>=10.0.0`。
- 排程由 09:00 HKT（`0 1 * * *`）改為 08:43 HKT（`43 0 * * *`）。
- `Error.md` Error #1 補充：HTTP header 必須係 ASCII，`X-Title` 改用 `IT Daily Brief`。

### 影響檔案
`news_agent.py`、`.github/workflows/daily_news.yml`、`requirements.txt`

---

## v1.3 — 2026-12-28 (`c2e4873`)

### 更新
- 模型由 `nvidia/nemotron-super-49b-v1:free` 改為 `nvidia/nemotron-3.5-super-vl:free`。
- `max_tokens` 由 4096 增至 8192，因為 reasoning model 嘅 thinking tokens 都計入。
- LLM 出錯時報錯內容包含 HTTP status 同 response 內容（前 300 字）。
- `telegram_call` 支援 multipart 上傳（`files`）。
- 圖片 URL 俾 Telegram 抓取失敗時，改為自己下載再上傳。
- README 同 footer 嘅模型名稱更新。

### 影響檔案
`news_agent.py`、`README.md`

---

## v1.2 — 2026-12-28 (`0e14f63`)

### 更新
- 新增 `strip_html`：清走 RSS summary 嘅 HTML 標籤、重複編碼同「The post … appeared first on …」字尾。
- 新增 `rss_image`、`fetch_og`、`enrich_articles`：從 feed 或文章頁面（og:image、og:description）取圖片；HN 文章嘅描述改用 og:description。
- 文章加 `emoji` 同 `image` 欄位。
- LLM prompt 由「按來源分類嘅文字摘要」改為「JSON 字串陣列，長度同文章數一致」。
- 每篇文章獨立一則 Telegram 訊息，有圖用 `sendPhoto`。
- 新增 `.vscode/settings.json`，更新 `Error.md`。

### 影響檔案
`news_agent.py`、`Error.md`、`.vscode/settings.json`

---

## v1.1 — 2026-12-02 (`27bd50b`)

### 更新
- 啟動時檢查 `TELEGRAM_TOKEN`、`TELEGRAM_CHAT_ID`、`OPENROUTER_API_KEY` 有冇值，缺少就即刻報錯，取代之前深處嘅 404。
- LLM 請求改為手動 `json.dumps(..., ensure_ascii=False).encode("utf-8")`，並加 `charset=utf-8`。
- Telegram 出錯時 log 完整 response。
- 新增 `Error.md`，記錄 Error #1（latin-1 編碼）同 Error #2（Telegram 404）。

### 影響檔案
`news_agent.py`、`Error.md`

---

## v1 — 2026-12-01 (`ff6bbff`)

初始版本。

### 內容
- 每日由 TechCrunch、Hacker News、Unwire.pro 抓取新聞，每個 source 10 條。
- 跨 source 去重。
- 經 OpenRouter LLM 翻譯並提煉成繁體中文（香港用語）。
- 推送到 Telegram。
- GitHub Actions 每日定時執行（`.github/workflows/daily_news.yml`）。
- README、`requirements.txt`。

### 影響檔案
`news_agent.py`、`.github/workflows/daily_news.yml`、`README.md`、`requirements.txt`

---

## 之後新增版本嘅格式

```
## vX — YYYY-MM-DD (`commit hash`)

一句總結。

### 更新
- …

### 影響檔案
…
```
