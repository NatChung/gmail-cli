"""Contract tests for FakeGmailService.

Verify the Fake's API chain matches the shape real Gmail returns,
BEFORE any production code depends on it. Catches chain collisions
and misnamed methods.
"""
from tests.conftest import FakeGmailService


def test_users_returns_namespace():
    s = FakeGmailService()
    assert s.users() is s


def test_messages_and_labels_return_distinct_objects():
    s = FakeGmailService()
    msgs = s.users().messages()
    labels = s.users().labels()
    assert msgs is not labels, "messages() and labels() must NOT both return self"


def test_messages_list_returns_messages_key():
    s = FakeGmailService()
    s.inject_inbox_message("someone@x.com", "s", "b")
    resp = s.users().messages().list(userId="me").execute()
    assert "messages" in resp
    assert isinstance(resp["messages"], list)


def test_labels_list_returns_labels_key_not_messages():
    s = FakeGmailService()
    resp = s.users().labels().list(userId="me").execute()
    assert "labels" in resp
    assert "messages" not in resp, "labels.list must NOT return messages.list shape"


def test_labels_list_contains_default_labels():
    s = FakeGmailService()
    resp = s.users().labels().list(userId="me").execute()
    names = [l["name"] for l in resp["labels"]]
    assert "INBOX" in names
    assert "UNREAD" in names


def test_labels_create_adds_to_db():
    s = FakeGmailService()
    created = s.users().labels().create(userId="me", body={"name": "ops"}).execute()
    assert created["name"] == "ops"
    assert "ops" in s.labels_db


def test_messages_send_returns_id_and_thread():
    s = FakeGmailService()
    resp = s.users().messages().send(userId="me", body={"raw": "rawcontent"}).execute()
    assert "id" in resp
    assert "threadId" in resp


def test_messages_send_with_thread_id_preserves_it():
    s = FakeGmailService()
    resp = s.users().messages().send(
        userId="me", body={"raw": "x", "threadId": "thread99"}
    ).execute()
    assert resp["threadId"] == "thread99"


def test_messages_get_returns_payload_with_headers():
    s = FakeGmailService()
    mid = s.inject_inbox_message("k@x.com", "subj", "body")
    msg = s.users().messages().get(userId="me", id=mid, format="full").execute()
    assert "payload" in msg
    headers = {h["name"]: h["value"] for h in msg["payload"]["headers"]}
    assert headers["From"] == "k@x.com"
    assert headers["Subject"] == "subj"
    assert "Message-ID" in headers


def test_messages_get_singlepart_body_in_payload_body_data():
    s = FakeGmailService()
    mid = s.inject_inbox_message("k@x.com", "s", "hello")
    msg = s.users().messages().get(userId="me", id=mid).execute()
    assert "data" in msg["payload"]["body"]
    assert msg["payload"]["mimeType"] == "text/plain"


def test_messages_get_multipart_body_in_parts():
    s = FakeGmailService()
    mid = s.inject_inbox_message("k@x.com", "s", "hello", multipart=True)
    msg = s.users().messages().get(userId="me", id=mid).execute()
    assert msg["payload"]["mimeType"] == "multipart/alternative"
    assert msg["payload"]["body"] == {}
    assert len(msg["payload"]["parts"]) == 2


def test_messages_modify_add_label():
    s = FakeGmailService()
    mid = s.inject_inbox_message("k@x.com", "s", "b")
    s.users().messages().modify(
        userId="me", id=mid, body={"addLabelIds": ["FOO"]}
    ).execute()
    assert "FOO" in s.messages_db[mid]["labelIds"]


def test_messages_modify_remove_label():
    s = FakeGmailService()
    mid = s.inject_inbox_message("k@x.com", "s", "b")
    assert "UNREAD" in s.messages_db[mid]["labelIds"]
    s.users().messages().modify(
        userId="me", id=mid, body={"removeLabelIds": ["UNREAD"]}
    ).execute()
    assert "UNREAD" not in s.messages_db[mid]["labelIds"]


def test_messages_trash_removes_from_db():
    s = FakeGmailService()
    mid = s.inject_inbox_message("k@x.com", "s", "b")
    assert mid in s.messages_db
    s.users().messages().trash(userId="me", id=mid).execute()
    assert mid not in s.messages_db


def test_list_filter_label_ops():
    s = FakeGmailService()
    s.labels_db["ops"] = "Label_ops"
    mid_with = s.inject_inbox_message("k@x.com", "with-ops", "x", labels=["ops"])
    mid_without = s.inject_inbox_message("k@x.com", "no-ops", "y")
    resp = s.users().messages().list(userId="me", q="label:ops").execute()
    ids = [m["id"] for m in resp["messages"]]
    assert mid_with in ids
    assert mid_without not in ids


def test_list_filter_is_unread():
    s = FakeGmailService()
    mid_unread = s.inject_inbox_message("k@x.com", "unread", "x")
    mid_read = s.inject_inbox_message("k@x.com", "read", "y")
    # Mark mid_read as read
    s.users().messages().modify(userId="me", id=mid_read,
                                  body={"removeLabelIds": ["UNREAD"]}).execute()
    resp = s.users().messages().list(userId="me", q="is:unread").execute()
    ids = [m["id"] for m in resp["messages"]]
    assert mid_unread in ids
    assert mid_read not in ids


def test_list_filter_minus_from_me_excludes_self_sender():
    s = FakeGmailService(self_email="you@example.com")
    s.labels_db["ops"] = "Label_ops"
    self_id = s.inject_inbox_message("you@example.com", "self", "x", labels=["ops"])
    other_id = s.inject_inbox_message("teammate@example.com", "other", "y", labels=["ops"])
    resp = s.users().messages().list(
        userId="me", q="label:ops is:unread -from:me"
    ).execute()
    ids = [m["id"] for m in resp["messages"]]
    assert self_id not in ids, "messages from self should be excluded"
    assert other_id in ids
