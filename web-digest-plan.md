# Web Digest Plan — Telegram 只發連結，新聞放上 GitHub Pages 網頁

> **已確認（用家）**：Telegram 短訊息喺 `docs/` push 之後先發，作為 workflow 內獨立 step，確保點開 URL 時網頁已上線。

## Top-Level Overview

**目標**：[`news_agent.py`](news_agent.py) 而家逐篇將新聞 push 去 Telegram。改為：每日將同一批新聞（已去重、LLM 分類同摘要）砌成一個靜態網頁，放上 GitHub Pages；Telegram 只發**一則短訊息**（標題 + 日期 + 各分類文章數 + 網頁 URL）。

**已確認嘅決定**
- 網頁由程式用**固定 HTML template** 生成；LLM 只做分類同摘要（同而家一樣），唔直接寫 HTML。
- Telegram 只發一則短訊息 + URL。
- 托管：GitHub Pages（沿用現有 GitHub Actions，$0）。Public repo 嘅網頁係公開 URL。
- 保留歷史：每日一頁 `YYYY-MM-DD.html`，`index.html` 係最新一期並附過往日期列表。

**做法**
- 抓取、去重、enrich、LLM 分類／摘要、分組邏輯（`main()` 內嘅 `groups`）全部不變。
- 新增「網頁生成」步驟，輸出去 `docs/`；workflow 將 `docs/` commit 返 repo，Pages 由 `main` 分支 `/docs` 提供。
- 唔加新 dependency（用 Python 標準庫 `html`／字串 template，不用 Jinja）。
- 網頁圖片直接 hotlink 文章 `image` URL（唔需要下載／轉檔）。

**Non-goals**：互動功能（搜尋、設定）、LLM 生成版面、private／需登入嘅網頁、時間估算。

---

## Sub-Tasks

### 1. 網頁生成模組（HTML renderer）
- **Intent**：將已分組嘅文章渲染成每日頁面，並維護 `index.html` 同日期存檔列表。
- **Expected Outcomes**
  - 執行後 `docs/YYYY-MM-DD.html` 同 `docs/index.html` 生成；內容有 header（日期、文章數、分類數）、按分類分組嘅文章卡（標題連結、描述、來源、圖片）、footer（分析數、去重後數、model、時間、數據源錯誤）。
  - `index.html` 顯示最新一期 + 過往日期列表（由 `docs/` 內 `YYYY-MM-DD.html` 檔名掃描得出）。
  - 所有文字經 `html.escape`；頁面 responsive、含 `<meta charset>`／viewport，內嵌 CSS（單檔，無外部資源）。
- **Todo List**
  1. 喺 `news_agent.py` 新增 renderer 函數（沿用 `build_header`／`build_category_heading`／`build_footer` 嘅內容與 `BANNER` 風格 emoji、`HK_CATEGORY` 先行嘅順序）。
  2. 實作寫檔：輸出目錄 `docs/`，建立目錄、寫 dated 頁、重建 `index.html`。
  3. 加 `docs/.nojekyll`（避免 Pages Jekyll 處理）。
  4. 本機用假資料行一次，目視檢查 HTML。
- **Relevant Context**：[`news_agent.py`](news_agent.py) 嘅 `main()`（約 461–518 行）、`build_header`／`build_footer`（433–457）、文章 dict 欄位 `title`／`url`／`summary`／`image`／`source`／`category`、`now_hkt()`、`HK_CATEGORY`／`TOPIC_CATEGORIES`。
- **Status**: `[x] done`

### 2. 整合入 `main()`，Telegram 改為短訊息 + URL
- **Intent**：用網頁取代逐篇 Telegram 發送。
- **Expected Outcomes**
  - `main()` 流程：抓取 → 去重 → enrich → LLM → 分組 → 生成網頁；Telegram 短訊息由 push 後嘅獨立 step 發送（見 Sub-Task 3）。
  - Telegram 訊息：`📡 IT 智囊日報`、日期、共 N 篇／M 分類、每分類文章數、網頁 URL（當日頁面）；有數據源錯誤時附簡短提示。
  - 網頁 URL 由環境變數 `GITHUB_REPOSITORY` 推算（`https://<owner>.github.io/<repo>/YYYY-MM-DD.html`），唔需新 secret；本機無此變數時 fallback 唔發 URL 或用可選 `SITE_URL`。
  - 全部來源無文章時：維持現有行為（Telegram 警告），不生成頁面。
- **Todo List**
  1. 新增短訊息 builder，重用 `send_text`。
  2. 改寫 `main()` 發送部分：移除逐篇 `send_article` 迴圈同分類 heading 訊息；錯誤清單改放網頁 footer，Telegram 只提示有異常。
  3. 確認 `groups` 邏輯、LLM fallback 行為不變。
- **Relevant Context**：`main()`、`send_text`（384–386）、`telegram_call`（359–382）。
- **Status**: `[x] done`

### 3. GitHub Actions + Pages 設定
- **Intent**：令 workflow 生成嘅 `docs/` 可持久保存並上線。
- **Expected Outcomes**
  - Workflow 行完 agent 後，將 `docs/` 變更 commit + push 返 `main`（歷史存檔靠 repo 保存）。
  - GitHub Pages 設為 `main` / `/docs`，URL 可開。
- **Todo List**
  1. [`daily_news.yml`](.github/workflows/daily_news.yml) 加 `permissions: contents: write`；checkout 後保持現狀。
  2. 加 commit & push 步驟（`github-actions[bot]`，無變更時跳過）。
  3. Telegram 發送拆成 commit/push 之後嘅獨立 step（例如 `news_agent.py` 加參數／模式，或 agent 將短訊息內容寫入檔案再由後續 step 發送）；push 後仍需等 Pages 部署完成（可輪詢 URL 直至 200 或設定上限逾時），先發 Telegram。實作時揀最簡單方式。
  4. 用戶手動：Repo Settings → Pages → Source 選 `main` / `/docs`。
- **Relevant Context**：[`daily_news.yml`](.github/workflows/daily_news.yml)（現有 secrets：`TELEGRAM_TOKEN`、`TELEGRAM_CHAT_ID`、`OPENROUTER_API_KEY`）。
- **Status**: `[x] done`

### 4. 清理無用代碼同更新文件
- **Intent**：移除只為逐篇 Telegram 發送而存在嘅代碼，更新說明。
- **Expected Outcomes**
  - 無人再用嘅函數同 dependency 被移除；README 反映新流程。
- **Todo List**
  1. 確認 `send_article`、`download_image`、`build_category_heading` 無其他引用後移除（用 `FindReferencingSymbols`）。
  2. `Pillow` 只用於 `download_image` → 從 [`requirements.txt`](requirements.txt) 移除（先確認無其他使用）。
  3. 更新 [`README.md`](README.md)：新流程、Pages 設定步驟、網頁 URL 格式、公開性提示。
  4. 在 [`patch.md`](patch.md) 加一條版本記錄（沿用現有格式）。
  5. 端到端驗證：本機用假資料生成頁面；有 secrets 時手動 `workflow_dispatch` 一次，確認 Telegram 收到短訊息、URL 可開、歷史頁累積。
- **Relevant Context**：`requirements.txt`、`README.md`、`patch.md`。
- **Status**: `[x] done`

---

## Risks / Open Points
- Public repo ⇒ 網頁同 `docs/` 內容公開；URL 唔係保密。
- 頁面累積會令 repo 增長（純文字 HTML，增長緩慢）。
- 圖片 hotlink：個別來源可能擋 hotlink，頁面需對缺圖／載入失敗優雅降級（無圖卡片）。
- Push 完成不等於 Pages 已部署；Sub-Task 3 需處理等待（輪詢）同逾時後仍發送嘅 fallback。
