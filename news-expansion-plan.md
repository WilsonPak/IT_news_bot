# Plan — 每 source 20 條 + 主題分類 (IT 智囊日報)

## Overview

**Goal**
1. 每個 source（TechCrunch、Hacker News、Unwire.pro）由 10 條增加至 20 條。
2. 輸出按分類分組，取代現時平鋪、冇分隔嘅訊息流。

**已確認嘅設計決定（來自用戶）**
- 分類方案 C：按主題分類。主題分類由 LLM 負責。
- 呈現方式：維持每篇一則 Telegram 訊息（有圖），每個分類前面加一則分類標題訊息。

**現況（已讀 `news_agent.py`）**
- `MAX_PER_SOURCE = 10`（line 46），RSS 同 HN fetcher 都用佢。
- 每個 source 有 `category` 欄位，但 `main()` / `send_article()` 完全冇用過，文章只按 fetch 次序逐篇 send。
- 只有一個 LLM call（`summarise_with_llm`），回傳 `list[str]` 描述，要求長度同文章數完全一致，否則整個 call 當失敗。
- `max_tokens` 係 8192，model 係 reasoning model（thinking tokens 都計入）。

**風險**
- 文章最多 60 篇一次過入 LLM，輸出被截斷或長度唔 match 嘅機會上升。
- HN 受 score ≥ 100、24 小時、只掃 `top_ids[:200]` 限制；Unwire 受 24 小時限制。兩者未必夠 20 條，唔係 bug，要接受實際數量可以少過 20。
- 訊息數量增加至約 60 篇加分類標題。workflow `timeout-minutes: 15`，每則訊息有 1.1 秒 sleep、圖片下載同 og fetch，要確認唔會超時。

**非目標**
- 唔改 dedup 邏輯、唔加新 source、唔改 Telegram 發送機制（retry / rate limit）。

---

## Sub-task 1 — 將每個 source 上限增至 20 條

**Intent**
提高每個 source 嘅抓取上限，並確保 fetcher 喺 20 條下行為正確。

**Expected Outcomes**
- 每個 source 最多抓 20 條，實際數量受 24 小時 lookback 同 HN score 門檻限制。
- log 顯示每個 source 嘅實際抓取數量。

**Todo List**
1. 將 `MAX_PER_SOURCE` 由 10 改為 20。
2. 檢查 `fetch_rss` 嘅 over-fetch（`MAX_PER_SOURCE * 2` = 40）對 TechCrunch、Unwire 兩個 feed 嘅實際 entry 數係咪足夠；唔夠就調整。
3. 檢查 `fetch_hacker_news` 掃描範圍（`top_ids[:200]`）喺 score ≥ 100 + 24 小時下通常夠唔夠 20 條。如果通常唔夠，先考慮擴大掃描範圍。因為係逐條 request，要留意加長嘅執行時間。
4. 對照 workflow `timeout-minutes: 15`，確認 60 篇規模唔會超時；有需要先調整。

**Relevant Context**
- `news_agent.py`：`MAX_PER_SOURCE`（line 46）、`HN_MIN_SCORE`（line 47）、`fetch_rss`（line 172）、`fetch_hacker_news`（line 201）
- `.github/workflows/daily_news.yml`：`timeout-minutes`

**Status** `[x] done`

---

## Sub-task 2 — LLM 同時輸出描述同主題分類

**Intent**
令同一個 LLM call 除咗描述之外，亦為每篇全球文章揀一個固定主題，唔使多一次 API call。

**Expected Outcomes**
- 每篇文章有 `desc` 同 `category`。
- 全球文章嘅 `category` 一定係固定清單入面嘅值，LLM 回傳無效值時有 fallback。
- 60 篇規模下，LLM 輸出唔會因為截斷而整批失敗。

**Todo List**
1. 定義固定主題清單（建議，請用戶確認）：
   - 🤖 AI 與機器學習
   - 🔐 資安與隱私
   - 💻 開發與開源
   - 💰 商業與融資
   - 📱 硬件與消費科技
   - 🌐 其他科技
2. 修改 `build_prompt`：要求 LLM 為每則新聞輸出 `{"category": <清單其中一個>, "desc": <描述>}`，仍然要求陣列長度同新聞數量一致。
3. 修改 `summarise_with_llm` 嘅解析同驗證：兼容新格式；category 唔喺清單內就改用 fallback 分類。
4. 將文章分批送入 LLM（例如每批一個合理數量），避免單一 call 輸出過長或被截斷。單一批次失敗唔應該令全部文章失去描述同分類。
5. 香港文章（來源 Unwire.pro）唔經 LLM 分類，直接歸入「🇭🇰 香港本地創科」，由 source 嘅 `category` 決定。
6. LLM 完全失敗時嘅 fallback：描述用 feed 原本嘅 summary（現有行為），分類用「🌐 其他科技」，全球文章仍然可以發出。

**Relevant Context**
- `news_agent.py`：`build_prompt`（line 254）、`summarise_with_llm`（line 275）、`RSS_SOURCES` / `HN_SOURCE` 嘅 `category`（line 51-70）
- `Error.md`：HTTP header 必須 ASCII，不要改 header。

**Status** `[x] done`

---

## Sub-task 3 — 按分類分組發送

**Intent**
用分類標題將訊息分隔，解決「亂」嘅問題。

**Expected Outcomes**
- Telegram 輸出次序：日期 header → 🇭🇰 香港本地創科（標題 + 文章）→ 各全球主題（標題 + 文章）→ footer。
- 冇文章嘅分類唔發標題。
- 每篇文章仍然係一則有圖訊息，格式不變。

**Todo List**
1. 喺 `main()` 完成 LLM 之後，按分類將文章分組，並定義固定嘅分類顯示次序。
2. 每組發送前先發一則分類標題訊息（含該組文章數）。
3. 保留現有 per-article 錯誤處理（單篇失敗唔中斷整個 digest）。
4. 更新 footer：保留現有統計，加入最終按分類嘅數量（如適用）。

**Relevant Context**
- `news_agent.py`：`main`（line 410）、`send_text`（line 344）、`send_article`（line 370）、`build_footer`（line 397）

**Status** `[x] done`

---

## Sub-task 4 — 文件更新同驗證

**Intent**
令 README 同實際行為一致，並驗證整個流程。

**Expected Outcomes**
- README 嘅「數據源」表、sample output、系統架構反映 20 條同分類分組。
- 用 `workflow_dispatch` 手動跑一次，確認輸出符合預期。

**Todo List**
1. 更新 `README.md`：數據源表（10 → 20 篇）、Sample Telegram Output（加分類標題）、Features（加主題分類）。
2. 本機或喺 GitHub Actions 手動 trigger 一次，檢查：每個 source 實際條數、分類是否合理、有冇被 Telegram rate limit 或 timeout 影響。
3. 如發現問題，將結果記入 `Error.md`（沿用現有格式）。

**Relevant Context**
- `README.md`、`Error.md`
- `.github/workflows/daily_news.yml`（`workflow_dispatch` 可手動觸發）

**Status** `[x] done`
