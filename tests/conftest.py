"""Pytest fixtures + FakeGmailService for ops.py tests.

Critical design: FakeGmailService splits messages/labels into separate sub-objects
to mirror real Gmail API chain (avoids labels().list() collision with messages().list()).
"""
import base64
import sys
from pathlib import Path

# Make ops module importable from scripts/
sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest


# Gmail strips trailing '=' in some response shapes; production handles
# both via "+ '=='" padding in parse_message.
def _b64_for(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


class _Exec:
    """Mimics googleapiclient .execute() chaining."""
    def __init__(self, value): self._v = value
    def execute(self): return self._v


class _Messages:
    """messages() namespace — list/get/send/modify/trash."""
    def __init__(self, parent):
        self._p = parent

    def send(self, userId="me", body=None):
        mid = f"msg{self._p.next_id}"
        tid = body.get("threadId") or f"thread{self._p.next_id}"
        self._p.next_id += 1
        rec = {
            "id": mid, "threadId": tid, "labelIds": ["SENT"],
            "raw": body.get("raw"),
            "from": self._p.self_email, "subject": "", "body": "",
        }
        self._p.messages_db[mid] = rec
        self._p.sent_log.append({"id": mid, "threadId": tid, "raw": body.get("raw")})
        return _Exec({"id": mid, "threadId": tid})

    def list(self, userId="me", q=None, maxResults=None):
        matches = []
        q = q or ""
        for mid, m in self._p.messages_db.items():
            labels = m.get("labelIds", [])
            # is:unread filter
            if "is:unread" in q and "UNREAD" not in labels:
                continue
            # label:ops filter
            if "label:ops" in q:
                ops_lid = self._p.labels_db.get("ops")
                if not ops_lid or ops_lid not in labels:
                    continue
            # -from:me filter (exclude messages from self)
            if "-from:me" in q and m.get("from", "") == self._p.self_email:
                continue
            matches.append({"id": mid, "threadId": m["threadId"]})
        return _Exec({"messages": matches})

    def get(self, userId="me", id=None, format=None):
        """Fetch a message by ID. Diverges from real Gmail API: raises KeyError
        instead of HttpError(404) when not found — acceptable for unit tests.
        """
        m = self._p.messages_db.get(id)
        if not m:
            raise KeyError(id)
        return _Exec(_format_message(m))

    def modify(self, userId="me", id=None, body=None):
        m = self._p.messages_db[id]
        add = body.get("addLabelIds", [])
        rm = body.get("removeLabelIds", [])
        lids = set(m.get("labelIds", []))
        lids.update(add)
        lids.difference_update(rm)
        m["labelIds"] = list(lids)
        self._p.modify_log.append({"id": id, "add": add, "remove": rm})
        return _Exec(m)

    def trash(self, userId="me", id=None):
        self._p.messages_db.pop(id, None)
        self._p.trash_log.append({"id": id})
        return _Exec({"id": id})


class _Labels:
    """labels() namespace — list/create only (modify is on messages)."""
    def __init__(self, parent):
        self._p = parent

    def list(self, userId="me"):
        return _Exec({"labels": [
            {"id": v, "name": k} for k, v in self._p.labels_db.items()
        ]})

    def create(self, userId="me", body=None):
        name = body["name"]
        lid = f"Label_{len(self._p.labels_db) + 1}"
        self._p.labels_db[name] = lid
        return _Exec({"id": lid, "name": name})


class FakeGmailService:
    """In-memory Gmail API fake. Records calls + returns canned responses.

    API chain matches real google-api-python-client:
      service.users().messages().<method>() — _Messages
      service.users().labels().<method>()   — _Labels
      service.users().getProfile()          — _Profile (forwarded from FakeGmailService)
    """

    def __init__(self, self_email="self@example.com"):
        self.messages_db = {}        # id -> message dict
        self.labels_db = {"INBOX": "INBOX", "UNREAD": "UNREAD"}
        self.next_id = 1
        self.sent_log = []
        self.modify_log = []
        self.trash_log = []
        self.self_email = self_email

    # service.users() — returns self (sub-namespaces are messages/labels)
    def users(self):
        return self

    # .users().messages() / .labels() — return correctly-scoped sub-objects
    def messages(self):
        return _Messages(self)

    def labels(self):
        return _Labels(self)

    def getProfile(self, userId="me"):
        return _Exec({"emailAddress": self.self_email})

    # ----- test helpers -----
    def inject_inbox_message(
        self, from_addr, subject, body_text,
        labels=None, message_id_header=None, multipart=False,
    ):
        """Inject a message as if received in inbox. Returns id.

        labels: list of label NAMES (auto-created if missing). UNREAD + INBOX
                are added automatically unless explicitly excluded.
        multipart: if True, body is stored in payload.parts[0].body.data
                   instead of payload.body.data (mimics Gmail web composed mail).
        """
        mid = f"msg{self.next_id}"
        tid = f"thread{self.next_id}"
        self.next_id += 1
        names = list(dict.fromkeys(list(labels or []) + ["INBOX", "UNREAD"]))
        lids = []
        for name in names:
            if name not in self.labels_db:
                self.labels_db[name] = f"Label_{len(self.labels_db) + 1}"
            lids.append(self.labels_db[name])
        msg = {
            "id": mid, "threadId": tid, "labelIds": lids,
            "from": from_addr, "subject": subject, "body": body_text,
            "message_id_header": message_id_header or f"<{mid}@mail.gmail.com>",
            "multipart": multipart,
        }
        self.messages_db[mid] = msg
        return mid


def _format_message(m):
    """Convert internal Fake msg to Gmail API 'full' format response shape."""
    headers = [
        {"name": "From", "value": m.get("from", "self@example.com")},
        {"name": "Subject", "value": m.get("subject", "")},
        {"name": "Date", "value": "Tue, 19 May 2026 10:00:00 +0800"},
        {"name": "Message-ID", "value": m.get("message_id_header", f"<{m['id']}@mail.gmail.com>")},
    ]
    body_text = m.get("body", "")
    if m.get("multipart"):
        payload = {
            "headers": headers,
            "mimeType": "multipart/alternative",
            "body": {},
            "parts": [
                {"mimeType": "text/plain", "body": {"data": _b64_for(body_text)}},
                {"mimeType": "text/html", "body": {"data": _b64_for(f"<p>{body_text}</p>")}},
            ],
        }
    else:
        payload = {
            "headers": headers,
            "mimeType": "text/plain",
            "body": {"data": _b64_for(body_text)},
        }
    return {
        "id": m["id"],
        "threadId": m["threadId"],
        "labelIds": m.get("labelIds", []),
        "payload": payload,
    }


# ============ Autouse fixtures (apply to every test) ============

@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """Redirect ops.CONFIG_DIR to a tmp dir for every test.

    Critical: prevents tests from reading/writing real ~/.config/gmail-cli/
    (eliminates entire class of cross-test contamination + production pollution).
    """
    # Defer import so tests can run even before ops.py exists (Task 0 collection)
    try:
        import ops
        monkeypatch.setattr("ops.CONFIG_DIR", tmp_path)
    except ImportError:
        pass  # ops.py not yet created at Task 0 collection time
    return tmp_path


# ============ Per-test fixtures ============

@pytest.fixture
def fake_service():
    return FakeGmailService(self_email="you@example.com")
