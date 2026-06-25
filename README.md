# gmail-cli

**多帳號 Gmail 命令列工具 + Claude Code skill** — 在一條命令裡跨多個 Gmail / Workspace 帳號做
讀信 / 寄信 / 標記 / 掃描 / triage,走你自己的 Google Cloud OAuth client,token 留在本機 `~/.config`。

> _A multi-account Gmail CLI (+ optional Claude Code skill) built on your own GCP OAuth client.
> Read / send / label / scan / triage across several accounts at once. Tokens stay on your machine._

---

## 為什麼不用內建的 App Connector?<br><sub>Why not the built-in Gmail connector?</sub>

很多 AI 工具(包含 Claude 自己)都有內建的 Gmail / Google 連接器。我刻意不用它,改自己接 Gmail API,原因有二:

1. **多帳號 — Multiple accounts.**
   內建連接器是「一次綁一個 Google 帳號、為單一使用者」設計的。我同時有 5 個 Gmail / Workspace 帳號
   (公司、客戶端 Workspace、個人、行政、Apple ID 專用)要管,需要**一條命令同時跨所有帳號平行掃描 / 操作**,
   而不是一個個切換登入。

2. **完整 CRUD / 最大權限 — Full CRUD, my own scopes.**
   內建連接器的 OAuth scope 由平台方控管、通常偏受限(偏向唯讀)。我要的是完整的
   read + send + modify(標記 / 加 label)+ trash。**只有自己建 GCP OAuth client**,才能自己宣告
   `https://www.googleapis.com/auth/gmail.modify` 這個 scope,token 也由我自己持有、放在本機 `~/.config`,
   完全在我掌控之下。

附帶好處:可程式化、可進 CI、可包成跨 repo 重用的 Claude Code skill,而且不依賴任何第三方連接器的可用性。

> _The managed connector binds one Google account at a time and you don't control its OAuth scopes.
> Running your own GCP OAuth client lets you (1) connect as many accounts as you want and
> (2) request the full `gmail.modify` scope yourself, with tokens stored locally under your control._

---

## 功能 · Features

- **`ops.py`** — 單帳號 Gmail CRUD CLI:`auth` / `read` / `send`(含附件、回 thread)/ `mark-read` /
  `mark-unread` / `trash` / `status` / `snooze` / `check` / `log-event`
- **`scan-inbox.py`** — 多帳號收件匣掃描:啟發式分類(work / client / cloud / github / …)、自動標出
  🔴 TODO 候選、輸出 Markdown 報告
- **`auth-check.sh`** — 一次掃所有帳號的 auth 狀態;`--fix` 對壞掉的逐一跑 browser OAuth
- **`skill/SKILL.md`** — 選用的 Claude Code skill,讓你用自然語言(「看 email」/「回信給 X」)驅動上面工具

## Setup

1. **Clone + 建 venv**

   ```bash
   git clone https://github.com/NatChung/gmail-cli ~/projects/gmail-cli
   cd ~/projects/gmail-cli
   python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
   ```

2. **建你自己的 Google Cloud OAuth client**(這是不用內建連接器的代價,也是拿到完整權限的關鍵)

   - 到 [Google Cloud Console](https://console.cloud.google.com/) 建一個 project
   - **Enable** Gmail API
   - **OAuth consent screen**:把你要接的每個帳號加進 **Test users**
   - **Credentials → Create OAuth client ID → Desktop app**,下載 client JSON
   - 存到 `~/.config/gmail-cli/credentials.json` 並 `chmod 600`

3. **填你的帳號清單**

   ```bash
   cp accounts.example.json accounts.json   # accounts.json 已被 .gitignore,不會進版控
   $EDITOR accounts.json                     # 填入你自己的 email / alias / 顯示名
   ```

4. **逐帳號授權**(會開 browser;未驗證警告點「進階 → 前往」)

   ```bash
   ./auth-check.sh --fix
   # 或單一帳號:.venv/bin/python ops.py --account you@example.com auth
   ```

5. **驗證** — 全部帳號應顯示 `auth: OK`

   ```bash
   ./auth-check.sh
   ```

## 帳號設定 · `accounts.json`

帳號清單、alias、顯示名、config 目錄都集中在 `accounts.json`(範本 `accounts.example.json`)。
`ops.py` / `scan-inbox.py` / `auth-check.sh` 三者共用這一份,改一個地方就好。

```jsonc
{
  "config_dir": "~/.config/gmail-cli",        // credentials.json + token-*.json 放這
  "accounts": [
    {"email": "you@example.com", "alias": "you", "display": "You", "label": "work", "noise": "medium"}
    // ... 你的其他帳號
  ],
  "recipients": { "teammate": "teammate@example.com" }  // 寄信時 --to teammate 的捷徑
}
```

- `accounts` = **你自己**的帳號(會被掃描 / 授權的)
- `recipients` = 額外的收件人 alias,方便 `send --to <alias>`
- 沒有 `accounts.json` 時會 fallback 讀 `accounts.example.json`(所以 clone 下來就能跑測試)

## Claude Code skill(選用)

把 `skill/` symlink 進 Claude Code 的 skills 目錄,就能用自然語言驅動:

```bash
ln -s ~/projects/gmail-cli/skill ~/.claude/skills/gmail-cli
```

細節見 [`skill/SKILL.md`](skill/SKILL.md) 與 [`accounts.md`](accounts.md)。

## Tests

```bash
.venv/bin/pytest tests/ -q     # 74 passed
```

測試用 `FakeGmailService`(in-memory Gmail API 假物件),不碰網路、不碰真帳號,並把 `CONFIG_DIR`
導到暫存目錄,完全隔離。

## 架構 · Architecture

| 檔案 | 職責 |
|---|---|
| `ops.py` | 單帳號 Gmail CRUD + OAuth + 帳號 config 載入(single source of truth) |
| `scan-inbox.py` | 多帳號掃描 + 分類 + TODO 啟發式 + Markdown 報告 |
| `auth-check.sh` | 全帳號 auth 巡檢 + `--fix` 互動補授權 |
| `accounts.example.json` | 帳號 registry 範本(copy 成 `accounts.json` 自填) |
| `skill/SKILL.md` | Claude Code skill 入口 |
| `tests/` | pytest + FakeGmailService,離線隔離 |

OAuth secrets(`credentials.json`、`token-*.json`)永遠不進 repo — 只存在 `~/.config/gmail-cli/`,
且 `.gitignore` 有 defense-in-depth 擋一層。

## License

[MIT](LICENSE)
