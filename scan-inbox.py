#!/usr/bin/env python3
"""scan-inbox.py — multi-account Gmail scan + heuristic categorize + TODO extract.

Usage:
    ./scan-inbox.py --query "is:unread in:inbox"           # default: all configured accounts
    ./scan-inbox.py --query "after:2026/3/1 in:inbox"
    ./scan-inbox.py --account you@example.com --limit 50
    ./scan-inbox.py --output /tmp/scan-since-3-1.md        # default: <this repo>/tmp/

Output:
    Markdown report grouped by account → category → message.
    Auto-detected TODOs flagged 🔴.
"""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

# Make ops module importable
sys.path.insert(0, str(Path(__file__).parent))
# Accounts come from the shared registry in ops (accounts.json / accounts.example.json)
from ops import build_service, ACCOUNTS as DEFAULT_ACCOUNTS

TOOLS_DIR = Path(__file__).resolve().parent


def resolve_output_path(output_arg, now=None):
    """Default report location = this repo's tmp/ (gitignored), NEVER caller cwd.

    Spec §3.3 rule 2: cross-repo invocation must not write inbox content into
    the calling repo's working tree.
    """
    if output_arg is not None:
        return Path(output_arg)
    ts = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return TOOLS_DIR / "tmp" / f"inbox-scan-{ts}.md"

# ============ Categorization rules (priority order — first match wins) ============

# Customize these to YOUR important senders — replace the example domains below
# with your own company / clients. First match wins, so order matters.
CATEGORIES = [
    # (label, emoji, sender_pattern, subject_pattern)
    ("work",        "👥", r"@(yourcompany|example)\.com$", None),
    ("client",      "💼", r"(@client\.example|@partner\.example)", None),  # extend over time
    ("cloud",       "☁️", r"(CloudPlatform-noreply|googlecloud|@amazonaws\.com)", None),
    ("github",      "🐙", r"(notifications@github\.com|@gitlab\.)", None),
    ("calendar",    "📅", r"calendar-notification@google\.com", r"(邀請|invite|reschedul)"),
    ("apple",       "🍎", r"(@apple\.com|insideapple\.apple|noreply@(email\.)?apple)", None),
    ("marketing",   "📢", r"(noreply@|no-reply@|@mail\.|marketing@|newsletter@)", None),
    ("transactional","🧾",r"(receipt|invoice|order|confirmation|payment|billing|統一發票)", r"(receipt|invoice|order|payment|發票|帳單)"),
    ("social",      "💬", r"(@facebookmail|@linkedin|@instagram|@twitter|@x\.com)", None),
    ("newsletter",  "📰", r"(newsletter|digest|weekly)", r"(newsletter|digest|weekly)"),
]

# ============ TODO heuristics ============

# Subject keywords that strongly suggest action needed
TODO_KEYWORDS_RE = re.compile(
    r"(請\s*回|請\s*確認|請\s*簽|請\s*處理|請\s*回覆|請\s*提供|"
    r"action\s+required|please\s+(reply|confirm|sign|review|approve)|"
    r"urgent|reminder|overdue|逾期|催|"
    r"deadline|due\s+by|by\s+\d|"
    r"approval|approve|簽署|簽核|核准|"
    r"proposal|報價|合約|invoice|發票)",
    re.IGNORECASE,
)

# Subject is a question (ends with ? or 嗎/?)
QUESTION_RE = re.compile(r"[\?？]\s*$")


def categorize(from_addr: str, subject: str) -> tuple[str, str]:
    """Return (category, emoji)."""
    from_lower = (from_addr or "").lower()
    subj_lower = (subject or "").lower()
    for label, emoji, sender_pat, subj_pat in CATEGORIES:
        if sender_pat and re.search(sender_pat, from_lower):
            if subj_pat is None or re.search(subj_pat, subj_lower):
                return label, emoji
    return "other", "📧"


def is_todo(from_addr: str, subject: str, category: str) -> bool:
    """Heuristic: is this email likely to need action from you?"""
    # Work + client mail = always candidate
    if category in ("work", "client"):
        return True
    # Subject keyword match
    if TODO_KEYWORDS_RE.search(subject or ""):
        return True
    # Reply chain from non-marketing
    if (subject or "").lower().startswith(("re:", "回:", "fwd:")):
        if category not in ("marketing", "newsletter", "social"):
            return True
    # Question in subject
    if QUESTION_RE.search(subject or ""):
        return True
    return False


def scan_account(account: str, query: str, limit: int) -> dict:
    """Scan one account. Return {category: [msg_dict, ...]} grouped + flat list."""
    print(f"  → {account}: querying '{query}'...", file=sys.stderr)
    service = build_service(account, interactive=False)

    # Paginate to fetch up to limit
    msg_refs = []
    page_token = None
    while len(msg_refs) < limit:
        resp = service.users().messages().list(
            userId="me", q=query, maxResults=min(500, limit - len(msg_refs)),
            pageToken=page_token,
        ).execute()
        msg_refs.extend(resp.get("messages", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    print(f"     found {len(msg_refs)} message(s), fetching metadata...", file=sys.stderr)

    # Fetch metadata for each
    by_category = {}
    todo_count = 0
    for i, ref in enumerate(msg_refs, 1):
        if i % 50 == 0:
            print(f"     progress: {i}/{len(msg_refs)}", file=sys.stderr)
        m = service.users().messages().get(
            userId="me", id=ref["id"], format="metadata",
            metadataHeaders=["From", "Subject", "Date"],
        ).execute()
        headers = {h["name"]: h["value"] for h in m["payload"]["headers"]}
        from_ = headers.get("From", "(no sender)")
        subj = headers.get("Subject", "(no subject)")
        date = headers.get("Date", "")
        snippet = m.get("snippet", "")[:150]
        cat, emoji = categorize(from_, subj)
        todo = is_todo(from_, subj, cat)
        if todo:
            todo_count += 1
        msg = {
            "id": ref["id"],
            "thread_id": m["threadId"],
            "from": from_,
            "subject": subj,
            "date": date,
            "snippet": snippet,
            "category": cat,
            "emoji": emoji,
            "todo": todo,
        }
        by_category.setdefault(cat, []).append(msg)

    return {"by_category": by_category, "total": len(msg_refs), "todo_count": todo_count}


def render_md(scans: dict, query: str) -> str:
    """Render full report as markdown."""
    lines = []
    lines.append(f"# Inbox Scan — {query}\n")
    lines.append(f"_Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}_\n")

    # Top-level summary table
    lines.append("## Summary\n")
    lines.append("| Account | Total | 🔴 TODO | By category |")
    lines.append("|---|---:|---:|---|")
    for account, scan in scans.items():
        cats_summary = ", ".join(
            f"{msgs[0]['emoji']} {len(msgs)}" if msgs else ""
            for cat, msgs in sorted(scan["by_category"].items(), key=lambda x: -len(x[1]))
        )
        lines.append(f"| {account} | {scan['total']} | {scan['todo_count']} | {cats_summary} |")
    lines.append("")

    # Per-account detail
    for account, scan in scans.items():
        lines.append(f"---\n\n## {account}\n")
        if scan["total"] == 0:
            lines.append("_(none)_\n")
            continue

        # TODO first
        todos = [m for msgs in scan["by_category"].values() for m in msgs if m["todo"]]
        if todos:
            lines.append(f"### 🔴 TODO candidates ({len(todos)})\n")
            for m in todos:
                lines.append(_msg_line(m, account))
            lines.append("")

        # Then by category, largest first
        for cat, msgs in sorted(scan["by_category"].items(), key=lambda x: -len(x[1])):
            lines.append(f"### {msgs[0]['emoji']} {cat} ({len(msgs)})\n")
            for m in msgs:
                lines.append(_msg_line(m, account))
            lines.append("")

    return "\n".join(lines)


def _msg_line(m: dict, account: str) -> str:
    """One markdown line per message — sender, subject, gmail link."""
    flag = " 🔴" if m["todo"] else ""
    # Gmail web link to the thread
    gmail_url = f"https://mail.google.com/mail/u/?authuser={account}#inbox/{m['thread_id']}"
    from_short = m["from"][:50]
    return f"- {m['emoji']}{flag} **{from_short}** — [{m['subject'][:80]}]({gmail_url})\n  <sub>{m['date'][:25]} · {m['snippet']}</sub>"


def mark_non_todo_read(account: str, scan: dict) -> int:
    """Mark all non-TODO messages from this scan as read. Return count."""
    non_todo_ids = [
        m["id"]
        for msgs in scan["by_category"].values()
        for m in msgs
        if not m["todo"]
    ]
    if not non_todo_ids:
        return 0
    service = build_service(account, interactive=False)
    # batchModify accepts up to 1000 ids per call
    for i in range(0, len(non_todo_ids), 500):
        chunk = non_todo_ids[i:i+500]
        service.users().messages().batchModify(
            userId="me",
            body={"ids": chunk, "removeLabelIds": ["UNREAD"]},
        ).execute()
    return len(non_todo_ids)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--account", action="append", help="repeat for multiple; default = all configured accounts")
    p.add_argument("--query", default="is:unread in:inbox", help="Gmail search query")
    p.add_argument("--limit", type=int, default=500, help="max messages per account")
    p.add_argument("--output", default=None, help="output md path; default <repo>/tmp/inbox-scan-<ts>.md")
    p.add_argument("--mark-non-todo-read", action="store_true",
                     help="DESTRUCTIVE: after scan, mark all non-TODO-candidates as read in Gmail")
    args = p.parse_args()

    accounts = args.account or DEFAULT_ACCOUNTS
    output = resolve_output_path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)

    print(f"Scanning {len(accounts)} account(s), query='{args.query}', limit={args.limit}/acc", file=sys.stderr)
    scans = {}
    for acc in accounts:
        scans[acc] = scan_account(acc, args.query, args.limit)

    md = render_md(scans, args.query)
    output.write_text(md)
    total = sum(s["total"] for s in scans.values())
    todos = sum(s["todo_count"] for s in scans.values())
    print(f"\n✓ Scanned {total} messages, {todos} flagged as TODO candidates", file=sys.stderr)
    print(f"✓ Report: {output}", file=sys.stderr)

    if args.mark_non_todo_read:
        print(f"\n🔴 Marking non-TODO as read (DESTRUCTIVE)...", file=sys.stderr)
        for acc in accounts:
            n = mark_non_todo_read(acc, scans[acc])
            kept = scans[acc]["todo_count"]
            print(f"  {acc}: marked {n} read, kept {kept} unread (TODO candidates)", file=sys.stderr)
        total_marked = sum(scans[acc]["total"] - scans[acc]["todo_count"] for acc in accounts)
        print(f"\n✓ Total marked read: {total_marked}", file=sys.stderr)


if __name__ == "__main__":
    main()
