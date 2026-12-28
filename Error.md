# Error Log — IT 智囊日報

This file records all runtime errors encountered, their root causes, and the applied fixes.

---

## Error #1 — `latin-1` Codec Cannot Encode CJK Characters

### Observed Log
```
WARNING — OpenRouter LLM call failed: 'latin-1' codec can't encode characters
in position 3-6: ordinal not in range(256)
```

### Affected File
`news_agent.py` → `summarise_with_llm()`

### Root Cause
When you pass `json=` kwarg to `requests.post()` **and also manually set** the
`Content-Type` header, `requests` internally produces a Python `str` from
`json.dumps()` and then hands it to Python's `http.client`, which defaults to
encoding the body as `latin-1`. CJK characters (Chinese, emoji) fall outside
the `latin-1` range (> U+00FF), causing the codec to raise `UnicodeEncodeError`.

### Fix Applied
Replaced `json=` kwarg with manual serialisation:

```python
# Before (broken):
resp = requests.post(url, headers={"Content-Type": "application/json"}, json={...})

# After (fixed):
body = json.dumps({...}, ensure_ascii=False).encode("utf-8")
resp = requests.post(url, headers={"Content-Type": "application/json; charset=utf-8"}, data=body)
```

Key changes:
- `json.dumps(..., ensure_ascii=False)` — keeps CJK/emoji as real Unicode, not `\uXXXX` escapes
- `.encode("utf-8")` — explicitly converts to UTF-8 bytes before sending
- `Content-Type: application/json; charset=utf-8` — declares encoding to the server
- `data=body` instead of `json=` — bypasses `requests`' internal encoding path

### Correction (2026-12-28)
The error persisted after the fix above. The actual culprit was the **request header**
`"X-Title": "IT 智囊日報"`: `http.client` encodes header values as `latin-1`, so any
non-ASCII header raises this error. Fixed by using the ASCII value `"IT Daily Brief"`.
Keep all HTTP headers ASCII-only.

### Status
✅ Fixed — `news_agent.py` → `summarise_with_llm()`

---

## Error #2 — Telegram `404 Not Found` for `/bot/sendMessage`

### Observed Log
```
requests.exceptions.HTTPError: 404 Client Error: Not Found
for url: https://api.telegram.org/bot/sendMessage
```

### Affected File
`news_agent.py` → `send_telegram()` / GitHub Secrets configuration

### Root Cause
The Telegram Bot API URL is constructed as:
```
https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage
```
When `TELEGRAM_TOKEN` is an **empty string**, the URL becomes:
```
https://api.telegram.org/bot/sendMessage   ← missing token
```
Telegram returns `404` because it cannot route to any bot.

The `TELEGRAM_TOKEN` GitHub Secret was either:
- Not created in the repository's Secrets settings, **or**
- Created with a different name (e.g. `TELEGRAM_BOT_TOKEN` instead of `TELEGRAM_TOKEN`)

### Fix Applied

**Two-part fix:**

**Part 1 — Startup validation guard** (catches the issue before any API call):
```python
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
```
Now the job fails immediately at startup with a clear message instead of a
cryptic 404 deep in the stack trace.

**Part 2 — Improved error logging in `send_telegram()`**:
```python
if not resp.ok:
    log.error("Telegram error %s: %s", resp.status_code, resp.text)
resp.raise_for_status()
```
Logs the full Telegram error body (e.g. `{"ok":false,"error_code":404,"description":"Not Found"}`)
before raising, making future diagnosis much faster.

### How to Resolve the Secrets Configuration
1. Go to your GitHub repository
2. Navigate to **Settings → Secrets and variables → Actions**
3. Confirm all three secrets exist with **exactly** these names:

| Secret Name | Expected Value Format |
|---|---|
| `TELEGRAM_TOKEN` | `123456789:ABCdefGHIjklMNOpqrSTUvwxYZ` |
| `TELEGRAM_CHAT_ID` | A numeric ID like `987654321` (or `-100...` for groups) |
| `OPENROUTER_API_KEY` | `sk-or-v1-...` |

4. If a secret is missing, click **New repository secret** to add it
5. Re-run the workflow via **Actions → Run workflow**

### Status
✅ Fixed in commit — startup validation added to `news_agent.py` lines 28–37;
   enhanced error logging added to `send_telegram()` at line 268

---

## How to Re-run After Fixing

1. Ensure all 3 GitHub Secrets are correctly set (see Error #2 above)
2. Go to **Actions** tab in your GitHub repository
3. Select **IT 智囊日報 Daily News**
4. Click **Run workflow** → **Run workflow** to trigger a manual test run
5. Check the job log — a successful run ends with `INFO — === Done ===`

---

*Last updated: 2026-12-02*
