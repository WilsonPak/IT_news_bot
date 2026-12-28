# Plan — Telegram 版面改版：每分類一則訊息 (Option 3)

## Overview

**Goal**
減少逐篇碌動，並令日期同分類標題更突出。

**已確認嘅設計決定（來自用戶）**
- 採用 Option 3 版面：每個分類合併成一則（或少量）訊息，每篇只留標題連結 + 短描述，描述用可展開 blockquote。
- 純 Option 3，唔要封面圖（用戶已確認），全部係文字訊息。
- 用戶未表明 chat 類型。Option 3 唔需要訊息跳轉連結，所以唔受影響。

**現況（已讀 `news_agent.py`）**
- `send_article`（line 410）每篇一則訊息：有圖就用 `sendPhoto`，否則 `sendMessage`。
- `main`（line 450）按分類分組，每組先發一則 `━━━━` 標題，再逐篇發送。
- `build_header`（line 431）只係一行 `📡 IT 智囊日報 | 日期`。
- `telegram_call`（line 359）已處理 HTML parse mode、429 retry、1.1 秒間隔。
- Photo caption 上限 1024 字，普通訊息上限 4096 字（`send_article` 已有此處理）。

**風險**
- `<blockquote expandable>` 喺 Telegram HTML parse mode 嘅支援同客戶端版本有關，實作時要先確認 Bot API 接受此標籤。舊客戶端會顯示為普通引用，只係冇摺疊。
- 一個分類最多可有 20 篇以上，合併後可能超 4096 字，需要拆訊息。
- 純文字版面，失去每篇文章嘅圖片。

**非目標**
- 唔改抓取、dedup、LLM 分類邏輯。
- 唔做目錄跳轉按鈕（屬 Option 2）。

---

## Sub-task 1 — 加強日期 header 同分類標題視覺

**Intent**
Telegram 冇得調字體大小，用橫幅線、emoji、`<b>` 令日期同分類標題一眼可見。

**Expected Outcomes**
- 日期 header 有橫幅線、日期獨立一行，並附總篇數同分類數。
- 分類標題有橫幅線，附篇數。

**Todo List**
1. 改 `build_header`：多行橫幅，日期獨立一行（參考對話中嘅 Option 3 頂部示意）。
2. 因為 header 要顯示總篇數，`main` 需喺 dedup 之後先組 header（現時已係 dedup 後先發 header，確認即可）。
3. 定義分類標題格式嘅 helper，供 Sub-task 2 使用。

**Relevant Context**
- `news_agent.py`：`build_header`（line 431）、`main`（line 450）

**Status** `[x] done`

**完成記錄（供 Sub-task 2 參考）**
- 新增常數 `BANNER = "━━━━━━━━━━━━━━"`。
- `build_header(total_articles: int, total_categories: int) -> str`：多行橫幅（📡 標題 / 📅 日期 / 📰 共 N 篇 · M 個分類）。
- `build_category_heading(category: str, count: int) -> str`：回傳 HTML 文字（已 `html.escape` 分類名），格式 `橫幅 / 📂 <b>分類</b>（N） / 橫幅`。Sub-task 2 應用此函數產生每個分類標題，可 `send_text(build_category_heading(...))`，或作為每個分類合併訊息嘅第一段。
- `main` 改動：分類數要等 LLM 分類後先知，所以 header 由「dedup 後即發」改為「LLM 分組完成後先發」（`non_empty` dict = 有文章嘅分類）。無文章時發 `build_header(0, 0)`。迴圈現為 `for category, items in non_empty.items():`，內部仍係 `send_text(build_category_heading(...))` + 逐篇 `send_article`，Sub-task 2 會取代該逐篇迴圈。
- 驗證：語法檢查通過；本機實測 `build_header` / `build_category_heading` 輸出正確。本機 Python 3.15 嘅 PIL 載入失敗（`PIL._imaging` SystemError），實測時 stub 咗 PIL，與今次改動無關。

---

## Sub-task 2 — 每分類合併成一則訊息（含可展開描述）

**Intent**
用一則訊息顯示一個分類全部文章，取代逐篇一則。

**Expected Outcomes**
- 每個分類至少一則文字訊息，每篇有編號、標題連結、描述（可展開 blockquote）、來源。
- 超過 4096 字嘅分類自動拆成多則，唔會喺一篇文章中間切開。
- 單一分類發送失敗唔會中斷整個 digest，並記入 `errors`。

**Todo List**
1. 新增函數：將一個分類嘅 `(art, desc)` 列表格式化成一段或多段 HTML 文字，每段長度受 4096 字限制（以 `html.unescape` 後字數計，沿用 `send_article` 做法）。
2. 描述過長時按同一做法截斷，避免單篇超限。
3. 修改 `main` 嘅分組發送迴圈：用新函數取代逐篇 `send_article`，保留 try/except 錯誤處理。
4. 檢查 `<blockquote expandable>` 喺 `parse_mode: HTML` 下可用；如被拒絕，fallback 為普通 `<blockquote>`。

**Relevant Context**
- `news_agent.py`：`send_article`（line 410）、`send_text`（line 384）、`main`（line 450）、`telegram_call`（line 359）

**Status** `[ ] pending`

---

## Sub-task 3 — 文件更新同驗證

**Intent**
令文件同實際輸出一致，並實測。

**Expected Outcomes**
- README 嘅 sample output 反映新版面。
- 實際 Telegram 輸出符合預期。

**Todo List**
1. 更新 `README.md` 嘅 Sample Telegram Output 同 Features。
2. 本機或用 `workflow_dispatch` 跑一次，檢查訊息拆分、blockquote 顯示、有冇超時或 rate limit。
3. 如發現問題，記入 `Error.md`（沿用現有格式）。

**Relevant Context**
- `README.md`、`Error.md`
- `.github/workflows/daily_news.yml`

**Status** `[ ] pending`
