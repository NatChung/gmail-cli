# 帳號設定指南 · Accounts guide

> 怎麼把你自己的 Gmail / Workspace 帳號接進來。所有工具(`ops.py` / `scan-inbox.py` /
> `auth-check.sh`)都讀同一份 `accounts.json`。

---

## `accounts.json` 欄位

從 `accounts.example.json` 複製一份成 `accounts.json`(已被 `.gitignore`),填你自己的帳號:

| 欄位 | 說明 |
|---|---|
| `config_dir` | `credentials.json` 與每帳號 `token-<email>.json` 放的目錄,預設 `~/.config/gmail-cli` |
| `accounts[].email` | 你的帳號 email(會被掃描 / 授權) |
| `accounts[].alias` | 短名,`send --to <alias>` 或心智記憶用 |
| `accounts[].display` | 寄信時 `From:` 顯示名(選填) |
| `accounts[].label` | 自由分類標籤(work / personal / …),目前僅文件用途 |
| `accounts[].noise` | 預期雜訊量(low / medium / high),幫你判斷掃描優先序 |
| `recipients` | 額外的「收件人 alias → email」捷徑,不是你自己的帳號 |

範例(佔位帳號,請換成你自己的):

| Account | 用途範例 | Token file | 預期 noise |
|---|---|---|---|
| `you@example.com` | 主工作帳號 | `token-you@example.com.json` | 中 |
| `work@example.com` | 第二工作 / 客戶端 Workspace | `token-work@example.com.json` | 中 |
| `personal@example.com` | 個人、訂閱、平台註冊 | `token-personal@example.com.json` | 高(大量行銷信) |
| `admin@example.com` | 行政 / alias | `token-admin@example.com.json` | 低 |
| `you.apple@example.com` | Apple ID 通知集中 | `token-you.apple@example.com.json` | 低 |

## Token 佈局

每個帳號授權後,token 落在 `config_dir`:

```
~/.config/gmail-cli/
├── credentials.json              # 你的 GCP OAuth client(自己下載,chmod 600)
├── token-you@example.com.json    # 每帳號一個,授權後自動產生
├── token-work@example.com.json
└── ...
```

換機 / token 被撤銷 / 新增帳號時,跑 `./auth-check.sh --fix` 重建壞掉的 token 即可。

## 保留 policy(範例慣例)

`ops.py` 與 skill 不會自動刪信;`trash` 是顯式指令。一個常見慣例(可自行採用 / 調整):

- 公司 / 工作帳號 = **永不 trash**(audit / 稅務),只 archive / mark-read
- 個人帳號 = 自由刪

你可以把這條慣例寫進 `skill/SKILL.md`,讓 AI 在 triage 時遵守。

## 一致性 setup 流程

1. 跟 `README.md` 的 Setup 建好 GCP OAuth client + `credentials.json`
2. `cp accounts.example.json accounts.json`,填你的帳號
3. 在 GCP OAuth consent screen → Test users 加上每個 email
4. `./auth-check.sh --fix` 逐帳號 browser 授權
5. `./auth-check.sh` 全部應 `auth: OK`

## 為什麼集中成一份 config

- 新增 / 移除帳號只改一個檔,三個工具自動同步(避免清單 drift)
- 真實帳號不進 source code,公開 repo 也安全
- token rotation / 撤銷 / 換機時,清楚知道哪些檔要重建
