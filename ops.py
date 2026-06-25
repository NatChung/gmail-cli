#!/usr/bin/env python3
"""gmail-cli — multi-account Gmail CRUD over your own GCP OAuth client.

Accounts, aliases and the config-dir come from accounts.json (yours, gitignored)
or accounts.example.json (committed placeholder fallback). Setup: see README.md.
"""
import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import stat
import subprocess
import sys
from pathlib import Path

# ---------------- Constants ----------------

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
OPS_LABEL = "ops"
LOG_MAX_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3

# Exit codes
EXIT_NETWORK = 1
EXIT_AUTH_NEEDED = 2
EXIT_MALFORMED = 3
EXIT_UNKNOWN_RECIPIENT = 4
EXIT_CREDS_MISSING = 5
EXIT_BAD_IDENTITY = 6

log = logging.getLogger("ops")


class OpsError(Exception):
    """CLI-level error carrying an exit code."""
    def __init__(self, message, exit_code=1):
        super().__init__(message)
        self.exit_code = exit_code


# ---------------- Account config ----------------

def _load_account_config() -> dict:
    """Load the account registry from accounts.json (yours, gitignored) or
    accounts.example.json (committed placeholder fallback).

    A fresh clone with no accounts.json falls back to the example file, so the
    CLI and the test suite both have a deterministic set of accounts to work
    with. Both files missing is a hard error.
    """
    here = Path(__file__).resolve().parent
    for name in ("accounts.json", "accounts.example.json"):
        p = here / name
        if p.exists():
            try:
                return json.loads(p.read_text())
            except json.JSONDecodeError as e:
                raise OpsError(f"{p} is not valid JSON: {e}", EXIT_MALFORMED)
    raise OpsError(
        f"no accounts.json or accounts.example.json in {here}. "
        "Copy accounts.example.json to accounts.json and fill in your accounts.",
        EXIT_CREDS_MISSING,
    )


_CFG = _load_account_config()
_ACCT_CFG = _CFG.get("accounts", [])

# Your own Gmail accounts (the ones you've auth'd). Single source of truth —
# scan-inbox.py and auth-check.sh both read this list.
ACCOUNTS = [a["email"] for a in _ACCT_CFG]

# alias -> email for `send --to <alias>`: your accounts' own aliases, plus any
# extra people listed under "recipients".
TEAM = {a["alias"]: a["email"] for a in _ACCT_CFG if a.get("alias")}
TEAM.update(_CFG.get("recipients", {}))

# email -> display name for the From: header
TEAM_DISPLAY = {a["email"]: a["display"] for a in _ACCT_CFG if a.get("display")}

CONFIG_DIR = Path(os.path.expanduser(_CFG.get("config_dir", "~/.config/gmail-cli")))


def _snooze_path() -> Path:
    """Path to snooze-until.iso. UNCHANGED from Task 4 stub."""
    return CONFIG_DIR / "snooze-until.iso"


def is_snoozed() -> bool:
    """REPLACED in Task 6: real check against snooze-until.iso timestamp."""
    from datetime import datetime, timezone
    p = _snooze_path()
    if not p.exists():
        return False
    try:
        until = datetime.fromisoformat(p.read_text().strip())
        return datetime.now(timezone.utc) < until
    except ValueError:
        return False


def snooze_remaining_minutes() -> int:
    """NEW in Task 6: minutes until snooze ends (0 if not snoozed)."""
    from datetime import datetime, timezone
    p = _snooze_path()
    if not p.exists():
        return 0
    try:
        until = datetime.fromisoformat(p.read_text().strip())
        delta = until - datetime.now(timezone.utc)
        return max(0, int(delta.total_seconds() / 60))
    except ValueError:
        return 0


# ---------------- Logging ----------------

def setup_logging(verbose: bool = False):
    """Install rotating file handler + stderr WARNING+ handler.

    IMP-2 fix: TRULY idempotent. Calling setup_logging() twice does NOT
    accumulate duplicate handlers (would cause every log line to be written
    twice — common when ops.py is imported by skill + invoked as CLI in same
    process).
    """
    # Always update level FIRST — verbose flag must take effect on re-init even
    # if handlers already exist (e.g. test importing twice with different verbose)
    log.setLevel(logging.DEBUG if verbose else logging.INFO)

    # Idempotency guard: skip handler setup if already done (avoid duplicate logs)
    if log.handlers:
        return

    # Stderr — WARNING+ only
    stderr = logging.StreamHandler(sys.stderr)
    stderr.setLevel(logging.WARNING)
    stderr.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(stderr)

    # File — INFO+ (rotating)
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        log_path = CONFIG_DIR / "ops.log"
        fh = RotatingFileHandler(
            str(log_path), maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUP_COUNT
        )
        fh.setLevel(logging.INFO)
        fh.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
        ))
        log.addHandler(fh)
    except Exception as e:
        # Logging failure is non-fatal — print warning, continue
        print(f"WARNING: could not init log file: {e}", file=sys.stderr)


# ---------------- Helpers ----------------

def resolve_recipient(name_or_email: str) -> str:
    """Resolve an alias (e.g. 'teammate') to its email. Pass through full emails."""
    if "@" in name_or_email:
        return name_or_email
    if name_or_email in TEAM:
        return TEAM[name_or_email]
    raise OpsError(f"unknown recipient: {name_or_email}", EXIT_UNKNOWN_RECIPIENT)


def get_default_account() -> str:
    """Return git config user.email if it's one of your configured accounts. Else raise."""
    test_override = os.environ.get("OPS_TEST_GIT_EMAIL")
    if test_override is not None:
        email = test_override
    else:
        try:
            email = subprocess.check_output(
                ["git", "config", "user.email"], text=True
            ).strip()
        except (subprocess.CalledProcessError, FileNotFoundError):
            email = ""

    if not email:
        raise OpsError(
            "git config user.email is empty. Run: git config user.email <one of your accounts>",
            EXIT_BAD_IDENTITY,
        )
    if email not in ACCOUNTS:
        raise OpsError(
            f"git config user.email '{email}' is not a configured account. "
            f"Set it to one of: {ACCOUNTS}",
            EXIT_BAD_IDENTITY,
        )
    return email


def chmod_secure(path: Path) -> None:
    """Set file mode to 0600."""
    path.chmod(0o600)


# ---------------- Gmail service ----------------

def build_service(account: str, interactive: bool = True):
    """Build authenticated Gmail API service.

    interactive=True: if token missing, launch OAuth browser flow.
    interactive=False: if token missing, raise OpsError(EXIT_AUTH_NEEDED) instead.
    """
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    creds_path = CONFIG_DIR / "credentials.json"
    token_path = CONFIG_DIR / f"token-{account}.json"

    if not creds_path.exists():
        raise OpsError(
            f"credentials.json missing at {creds_path}. See README.md (Setup).",
            EXIT_CREDS_MISSING,
        )

    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as e:
                log.error("token refresh failed for %s: %s", account, e)
                if not interactive:
                    raise OpsError(
                        f"token refresh failed for {account}: {e}. Re-run: ops.py --account {account} auth",
                        EXIT_AUTH_NEEDED,
                    )
                # revoked/expired refresh token + interactive → fall through to
                # browser flow below (otherwise `ops.py auth` can never recover
                # from a revoked token while the stale token file exists)
                creds = None
        if not creds or not creds.valid:
            if not interactive:
                raise OpsError(
                    f"no valid token for {account}. Run: ops.py --account {account} auth",
                    EXIT_AUTH_NEEDED,
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(creds_path), SCOPES)
            creds = flow.run_local_server(port=0, login_hint=account)

        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json())
        chmod_secure(token_path)

    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def get_or_create_label(service, name: str) -> str:
    """Return labelId for name. Create if missing."""
    resp = service.users().labels().list(userId="me").execute()
    for lab in resp.get("labels", []):
        if lab["name"] == name:
            return lab["id"]
    created = service.users().labels().create(
        userId="me",
        body={"name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
    ).execute()
    return created["id"]


# ---------------- Body extraction ----------------

def _extract_body_data(payload):
    """Walk MIME tree to find body data. Single + multipart + null guards + text/plain pref.

    CRIT-A: at each multipart level, PREFER text/plain over text/html before
    recursing. Gmail does NOT guarantee parts ordering (web client may emit
    text/html first), so naive recursion can return HTML markup as raw body.

    I-2 policy (explicit text/plain wins, even if empty): if a text/plain part
    is present at this level, return its data even when empty. Rationale:
    ops use case is team-internal text messages — surfacing raw HTML markup
    when sender explicitly chose text/plain is worse than empty body.

    I-3 known limitation: if there is no text/plain part anywhere in the tree
    (only text/html), this returns the HTML base64 — caller will surface raw
    markup. Phase 2 candidate: html-to-text strip. Real risk is low for ops
    use (team peers send text), high if extended to forwarded marketing mail.

    Defensive: Gmail returns `body: null` for some forwarded/malformed messages;
    `parts: null` is also legal. None.get() crashes — tolerate both.
    """
    if not isinstance(payload, dict):
        return ""
    body = payload.get("body") or {}  # tolerate body: null
    if isinstance(body, dict) and body.get("data"):
        return body["data"]
    parts = payload.get("parts") or []  # tolerate parts: null
    # Pass 1: explicit text/plain at THIS level wins (even if empty — I-2 policy)
    for part in parts:
        if isinstance(part, dict) and part.get("mimeType") == "text/plain":
            pb = part.get("body") or {}
            if isinstance(pb, dict):
                return pb.get("data", "")
    # Pass 2: recurse for nested multipart (e.g., multipart/mixed → multipart/alternative)
    for part in parts:
        nested = _extract_body_data(part)
        if nested:
            return nested
    return ""


def parse_message(service, msg_id) -> dict:
    """Fetch + parse a Gmail message into standard ops JSON shape."""
    import base64
    raw = service.users().messages().get(
        userId="me", id=msg_id, format="full"
    ).execute()
    headers = {h["name"]: h["value"] for h in raw["payload"]["headers"]}
    body_data = _extract_body_data(raw["payload"])
    body_bytes = base64.urlsafe_b64decode(body_data + "==") if body_data else b""
    body = body_bytes.decode("utf-8", errors="replace")
    return {
        "id": raw["id"],
        "thread_id": raw["threadId"],
        "message_id": headers.get("Message-ID", ""),
        "from": headers.get("From", ""),
        "subject": headers.get("Subject", ""),
        "body": body,
        "date": headers.get("Date", ""),
    }


# ---------------- Subcommands ----------------

def _account_from_git_or_arg(args):
    return args.account if getattr(args, "account", None) else get_default_account()


def cmd_auth(args):
    """Run OAuth flow; create ops label."""
    account = _account_from_git_or_arg(args)
    service = build_service(account, interactive=True)
    label_id = get_or_create_label(service, OPS_LABEL)
    log.info("auth complete for %s; label ops id=%s", account, label_id)
    print(f"✓ authenticated as {account}. Token: {CONFIG_DIR}/token-{account}.json")
    print(f"✓ label 'ops' ready (id: {label_id})")


def build_message(from_addr, to, subject, body, in_reply_to=None, cc=None,
                  attachments=None):
    """Build an email.message.EmailMessage with optional reply headers + display name.

    `attachments`: iterable of file paths; each is attached with a guessed MIME
    type (EmailMessage promotes the message to multipart/mixed automatically).
    """
    import mimetypes
    from email.message import EmailMessage
    msg = EmailMessage()
    display = TEAM_DISPLAY.get(from_addr)
    msg["From"] = f"{display} <{from_addr}>" if display else from_addr
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    msg["Subject"] = subject
    msg.set_content(body)
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    for path in (attachments or []):
        p = Path(path)
        if not p.is_file():
            raise OpsError(f"attachment not found: {path}", EXIT_MALFORMED)
        ctype, _ = mimetypes.guess_type(p.name)
        maintype, subtype = (ctype.split("/", 1) if ctype
                             else ("application", "octet-stream"))
        msg.add_attachment(p.read_bytes(), maintype=maintype, subtype=subtype,
                           filename=p.name)
    return msg


def cmd_send(args):
    """Send email; optional --label (e.g. 'ops' for team ops protocol)."""
    import base64

    account = _account_from_git_or_arg(args)
    service = build_service(account, interactive=False)
    to = resolve_recipient(args.to)
    body = args.body
    body_file = getattr(args, "body_file", None)
    if body_file:
        body = Path(body_file).read_text(encoding="utf-8")
    if body is None:
        raise OpsError("need --body or --body-file", EXIT_MALFORMED)
    _cc = getattr(args, "cc", None)
    cc = ",".join(resolve_recipient(x.strip()) for x in _cc.split(",")) if _cc else None
    subject = args.subject if args.subject else "(no subject)"

    msg = build_message(
        from_addr=account,
        to=to,
        subject=subject,
        body=body,
        in_reply_to=args.in_reply_to,
        cc=cc,
        attachments=getattr(args, "attach", None),
    )
    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    send_body = {"raw": raw_b64}
    if args.reply_to_thread:
        send_body["threadId"] = args.reply_to_thread

    sent = service.users().messages().send(userId="me", body=send_body).execute()
    sent_id = sent["id"]

    label_name = getattr(args, "label", None)
    if label_name:
        label_id = get_or_create_label(service, label_name)
        service.users().messages().modify(
            userId="me", id=sent_id,
            body={"addLabelIds": [label_id]},
        ).execute()

    log.info("sent %s to %s thread=%s", sent_id, to, sent["threadId"])
    print(f"✓ sent {sent_id} to {to} (thread {sent['threadId']})")
def cmd_check(args):
    """List new ops messages as JSON."""
    account = _account_from_git_or_arg(args)

    if is_snoozed():
        log.info("snoozed until %s — skipping check", _snooze_path().read_text().strip())
        print("[]")
        return

    service = build_service(account, interactive=False)
    query = f"label:{OPS_LABEL} is:unread -from:me"
    resp = service.users().messages().list(userId="me", q=query).execute()
    msg_ids = [m["id"] for m in resp.get("messages", [])]

    out = [parse_message(service, mid) for mid in msg_ids]
    print(json.dumps(out, ensure_ascii=False))
def cmd_mark_read(args):
    """Remove UNREAD label from message(s)."""
    account = _account_from_git_or_arg(args)
    service = build_service(account, interactive=False)
    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    for mid in ids:
        service.users().messages().modify(
            userId="me", id=mid, body={"removeLabelIds": ["UNREAD"]}
        ).execute()
    log.info("mark-read: %s", ",".join(ids))
    print(f"✓ marked read: {len(ids)} message(s)")


def cmd_mark_unread(args):
    """Add UNREAD label to message(s)."""
    account = _account_from_git_or_arg(args)
    service = build_service(account, interactive=False)
    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    for mid in ids:
        service.users().messages().modify(
            userId="me", id=mid, body={"addLabelIds": ["UNREAD"]}
        ).execute()
    log.info("mark-unread: %s", ",".join(ids))
    print(f"✓ marked unread: {len(ids)} message(s)")
def cmd_trash(args):
    """Move message(s) to trash."""
    account = _account_from_git_or_arg(args)
    service = build_service(account, interactive=False)
    ids = [x.strip() for x in args.ids.split(",") if x.strip()]
    for mid in ids:
        service.users().messages().trash(userId="me", id=mid).execute()
    log.info("trash: %s", ",".join(ids))
    print(f"✓ trashed: {len(ids)} message(s)")
def cmd_read(args):
    """Fetch + print a single message body."""
    account = _account_from_git_or_arg(args)
    service = build_service(account, interactive=False)
    msg = parse_message(service, args.id)
    print(f"From: {msg['from']}")
    print(f"Subject: {msg['subject']}")
    print(f"Date: {msg['date']}")
    print(f"Thread: {msg['thread_id']}")
    print(f"Message-ID: {msg['message_id']}")
    print("---")
    print(msg["body"])
def cmd_status(args):
    """Print one-line status: auth / unread / snoozed."""
    account = _account_from_git_or_arg(args)
    token_path = CONFIG_DIR / f"token-{account}.json"
    snoozed = f"yes ({snooze_remaining_minutes()}m)" if is_snoozed() else "no"

    if not token_path.exists():
        # C2 fix: short-circuit — do NOT call build_service (would trigger browser OAuth)
        print(f"auth: MISSING | unread: - | snoozed: {snoozed}")
        return

    # Token exists — try non-interactive lookup
    try:
        service = build_service(account, interactive=False)
        query = f"label:{OPS_LABEL} is:unread -from:me"
        resp = service.users().messages().list(userId="me", q=query).execute()
        unread = len(resp.get("messages", []))
        print(f"auth: OK | unread: {unread} | snoozed: {snoozed}")
    except OpsError as e:
        print(f"auth: ERR({e.exit_code}) | unread: - | snoozed: {snoozed}")


def cmd_snooze(args):
    """Snooze ops loop for N minutes."""
    from datetime import datetime, timedelta, timezone
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    until = datetime.now(timezone.utc) + timedelta(minutes=args.minutes)
    _snooze_path().write_text(until.isoformat())
    log.info("snoozed for %d min (until %s)", args.minutes, until.isoformat())
    print(f"✓ snoozed for {args.minutes} min (until {until.isoformat()})")


# log-event — IMP-7 fix: explicit logging subcommand for skills to call
def cmd_log_event(args):
    """Write a log line (used by /ops-check skill to log skipped ticks etc)."""
    level_fn = getattr(log, args.level, log.info)
    level_fn(args.msg)
    # No stdout — silent


# ---------------- CLI ----------------

def build_parser():
    p = argparse.ArgumentParser(prog="ops.py", description="Multi-account Gmail CRUD CLI")
    p.add_argument("--account", help="override git config user.email")
    p.add_argument("--verbose", action="store_true", help="DEBUG logging")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp_auth = sub.add_parser("auth", help="run OAuth + create ops label")
    sp_auth.set_defaults(func=cmd_auth)

    sp_send = sub.add_parser("send", help="send email")
    sp_send.add_argument("--to", required=True)
    sp_send.add_argument("--cc", default=None, help="comma-separated cc list (names or emails)")
    sp_send.add_argument("--subject", default=None)
    sp_send.add_argument("--body", default=None,
                         help="email body text (or use --body-file)")
    sp_send.add_argument("--body-file", default=None,
                         help="read body from a file (alternative to --body)")
    sp_send.add_argument("--reply-to-thread", default=None)
    sp_send.add_argument("--in-reply-to", default=None)
    sp_send.add_argument("--attach", action="append", default=None,
                         help="file path to attach (repeatable)")
    sp_send.add_argument("--label", default=None,
                         help="apply Gmail label to sent message (ops protocol uses --label ops)")
    sp_send.set_defaults(func=cmd_send)

    sp_check = sub.add_parser("check", help="list new ops messages as JSON")
    sp_check.set_defaults(func=cmd_check)

    for name, fn in [
        ("mark-read", cmd_mark_read),
        ("mark-unread", cmd_mark_unread),
        ("trash", cmd_trash),
    ]:
        sp = sub.add_parser(name)
        sp.add_argument("--ids", required=True, help="comma-separated message ids")
        sp.set_defaults(func=fn)

    sp_read = sub.add_parser("read")
    sp_read.add_argument("--id", required=True)
    sp_read.set_defaults(func=cmd_read)

    sp_status = sub.add_parser("status")
    sp_status.set_defaults(func=cmd_status)

    sp_snooze = sub.add_parser("snooze")
    sp_snooze.add_argument("--minutes", type=int, required=True)
    sp_snooze.set_defaults(func=cmd_snooze)

    # IMP-7 fix: log-event subcommand for skills to log without hacky tricks
    # IMP-B fix: include "critical" — full Python logging level set
    sp_log = sub.add_parser("log-event", help="write a log line (for skill use)")
    sp_log.add_argument("--msg", required=True)
    sp_log.add_argument("--level", default="info",
                         choices=["debug", "info", "warning", "error", "critical"])
    sp_log.set_defaults(func=cmd_log_event)

    return p


def main():
    parser = build_parser()
    args = parser.parse_args()
    setup_logging(verbose=args.verbose)
    try:
        args.func(args)
    except OpsError as e:
        log.error("ops error (exit %d): %s", e.exit_code, e)
        sys.exit(e.exit_code)


if __name__ == "__main__":
    main()
