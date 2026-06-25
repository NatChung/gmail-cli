---
name: gmail-cli
description: Read/send/triage your Gmail accounts from ANY repo. Use when the user says "check email" / "看 email" / "mail status" / "did X reply" / "reply to X" / "send email to X" / "mark read" — any natural inbox request. Tools live in ~/projects/gmail-cli (works from any cwd).
---

# gmail-cli — 跨 repo Gmail 能力

工具 repo:`~/projects/gmail-cli/`(code + tests + 帳號 registry)。本檔是入口;帳號細節(token 對照、
保留 policy)見該 repo `accounts.md`。把這個 skill 改成你自己的:帳號表 / query 對照 / 評分規則都可調。

## 前置檢查(每次最先跑)

```bash
test -x ~/projects/gmail-cli/.venv/bin/python && echo OK || echo MISSING
```

`MISSING` → **停**,提示 user:`git clone` 該 repo 到 `~/projects/gmail-cli` 並按其 `README.md` setup
(venv + credentials + auth)。不可 fallback 用系統 python、不可靜默失敗。

## 帳號表(範例 — 改成你 `accounts.json` 裡的帳號)

| Account | 用途 | noise |
|---|---|---|
| `you@example.com` | 主工作:客戶 / 同事 / 帳務 | 中 |
| `work@example.com` | 第二工作 / 客戶端 Workspace | 中 |
| `personal@example.com` | 個人:訂閱 / 私人 / 平台註冊 | 高(大量 marketing) |
| `admin@example.com` | 行政 / alias | 低 |
| `you.apple@example.com` | Apple ID 通知集中 | 低 |

## 硬規則(不可違反)

1. **`ops.py` 一律顯式 `--account <email>`** — 不給時 default 解析靠呼叫 repo 的 `git config user.email`
   + 你 config 裡的帳號白名單,跨 repo 會 `EXIT_BAD_IDENTITY`(exit 6)。
2. **scan 報告固定落 `~/projects/gmail-cli/tmp/`** — script default 已如此;**絕不**傳呼叫 repo 的相對路徑給
   `--output`(inbox 內容不可進別的 repo working tree)。
3. **寄信前 MUST 給 user confirm** — 收件人 / 主旨 / 內文都確認過才送。

## 工具呼叫

**一律用下列完整字面路徑開頭、不可用 `PY=...` 之類 env var 前綴**(shell state 不跨 Bash call 持續;且
permission allowlist 是 prefix match — 命令以 `PY=` 開頭會 match 不到 rule、每次都跳 prompt):

```bash
# 掃描(預設掃 accounts.json 全部帳號;--account 可重複指定)
~/projects/gmail-cli/.venv/bin/python ~/projects/gmail-cli/scan-inbox.py --query "is:unread in:inbox"
~/projects/gmail-cli/.venv/bin/python ~/projects/gmail-cli/scan-inbox.py --account you@example.com --query "from:boss"

# 讀單封
~/projects/gmail-cli/.venv/bin/python ~/projects/gmail-cli/ops.py --account <email> read --id <msg_id>

# 寄信 / 回 thread(寄前 MUST 給 user confirm 收件人+主旨+內文)
~/projects/gmail-cli/.venv/bin/python ~/projects/gmail-cli/ops.py --account <email> send --to <addr> --subject "..." --body "..."
~/projects/gmail-cli/.venv/bin/python ~/projects/gmail-cli/ops.py --account <email> send --to <addr> --reply-to-thread <tid> \
  --in-reply-to "<message_id>" --subject "Re: ..." --body "..."

# 標記 / 刪
~/projects/gmail-cli/.venv/bin/python ~/projects/gmail-cli/ops.py --account <email> mark-read --ids id1,id2
~/projects/gmail-cli/.venv/bin/python ~/projects/gmail-cli/ops.py --account <email> mark-unread --ids id1
~/projects/gmail-cli/.venv/bin/python ~/projects/gmail-cli/ops.py --account <email> trash --ids id1   # 見保留慣例
```

## Query / account 對照(自然語言 → 參數)

| User 說 | 參數 |
|---|---|
| 「看 email」/「檢查 email」/「mail 狀態」 | 預設:`is:unread in:inbox`、全帳號掃 |
| 「看工作 email」 | `--account you@example.com --account work@example.com` |
| 「看個人 email」 | `--account personal@example.com --account you.apple@example.com` |
| 「X 有沒有回」 | `--query "from:X"` |
| 「近 X 天」 | `--query "after:<date> in:inbox"` |

## Triage 流程(「看 email」類請求)

1. 跑 scan-inbox.py(等 30sec-2min),讀 `~/projects/gmail-cli/tmp/` 的報告
2. Score + tier + dedupe(inline Python — **把下面 regex 換成你自己的重要寄件人 / 關鍵字**):

```python
import re

def score(from_, subj, snippet, age_days):
    p = 0; reasons = []
    # 換成你重視的寄件人(老闆 / 客戶 / 帳務系統 …)
    if re.search(r"(@yourcompany\.com|@client\.example|billing@|invoicing@|payments-noreply@google)", from_):
        p += 30; reasons.append("HIGH sender")
    if re.search(r"(發票|invoice|past due|逾期|payment|簽|報價|合約)", subj, re.I):
        p += 25; reasons.append("money/contract")
    if re.search(r"(action required|please (confirm|sign|reply|approve)|urgent|請(回|確認|簽))", subj, re.I):
        p += 20; reasons.append("explicit action")
    if re.search(r"^(re:|回:|fwd:)", subj, re.I):
        p += 15; reasons.append("Re:/Fwd: thread")
    if re.search(r"(reminder.*month|migration|maintenance.*mode|webinar|newsletter)", subj + snippet[:200], re.I):
        p -= 15; reasons.append("FYI flavor (-)")
    if age_days <= 1: p += 5
    elif age_days > 14: p -= 5
    return p, reasons

def tier(s):
    if s >= 40: return "🔴 P0"
    if s >= 20: return "🟡 P1"
    if s >= 0:  return "🟢 P2"
    return "🔵 FYI"

def normalize_subject(s):
    return re.sub(r"[\d\-\[\]:]+", "", s).strip().lower()[:50]
# dedupe key = (sender_domain, normalize_subject(subj)) — 例:同系統 9 封 past-due 算 1 group
```

3. Surface 為一則訊息:🔴 要動的(最多 5-7 個)/ 🟡 待 archive / 🔵 noise + 操作選項
   (A 全清 noise / B 幫回某封 / C 列細節 / D 不動)

## 慣例(可自行調整)

- 工作帳號預設只 archive / mark-read,不輕易 trash(audit / 稅務);個人帳號 delete 較自由 — 細節見 `accounts.md`
- 寄信前 MUST 給 user confirm(收件人 / 主旨 / 內文)
- 不默默 mark-read 整個 inbox(只在 user 明選後)
- 最多 surface 5-7 個 TODO + 分類 summary,不 dump 全部

## 學到新規則時

評分規則 / query 對照 / 慣例有演化,改 `~/projects/gmail-cli/skill/SKILL.md` 並 commit 該 repo
(本檔是 symlink、source 在 repo,直接改就有版控)。
