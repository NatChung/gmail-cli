"""Tests for mark-read / mark-unread (Task 5a)."""
import pytest

from ops import cmd_mark_read, cmd_mark_unread


@pytest.fixture
def setup(fake_service, monkeypatch):
    monkeypatch.setattr("ops.build_service",
                          lambda account, interactive=True: fake_service)
    monkeypatch.setenv("OPS_TEST_GIT_EMAIL", "you@example.com")
    fake_service.labels_db["ops"] = "Label_ops"
    return fake_service


def test_mark_read_removes_unread_label(setup):
    mid = setup.inject_inbox_message("teammate@example.com", "x", "y", labels=["ops"])
    assert "UNREAD" in setup.messages_db[mid]["labelIds"]

    class Args:
        account = None
        ids = mid
    cmd_mark_read(Args())

    assert "UNREAD" not in setup.messages_db[mid]["labelIds"]


def test_mark_read_handles_multiple_ids(setup):
    m1 = setup.inject_inbox_message("teammate@example.com", "a", "1", labels=["ops"])
    m2 = setup.inject_inbox_message("teammate@example.com", "b", "2", labels=["ops"])

    class Args:
        account = None
        ids = f"{m1},{m2}"
    cmd_mark_read(Args())

    assert "UNREAD" not in setup.messages_db[m1]["labelIds"]
    assert "UNREAD" not in setup.messages_db[m2]["labelIds"]


def test_mark_unread_adds_unread_label(setup):
    mid = setup.inject_inbox_message("teammate@example.com", "x", "y", labels=["ops"])
    setup.users().messages().modify(userId="me", id=mid,
                                       body={"removeLabelIds": ["UNREAD"]}).execute()
    assert "UNREAD" not in setup.messages_db[mid]["labelIds"]

    class Args:
        account = None
        ids = mid
    cmd_mark_unread(Args())

    assert "UNREAD" in setup.messages_db[mid]["labelIds"]


from ops import cmd_trash


def test_trash_removes_message(setup):
    mid = setup.inject_inbox_message("teammate@example.com", "x", "y", labels=["ops"])
    assert mid in setup.messages_db

    class Args:
        account = None
        ids = mid
    cmd_trash(Args())

    assert mid not in setup.messages_db
    assert any(e["id"] == mid for e in setup.trash_log)


from ops import cmd_read


def test_read_prints_full_message_body(setup, capsys):
    mid = setup.inject_inbox_message(
        from_addr="teammate@example.com",
        subject="full read", body_text="content here", labels=["ops"],
    )
    class Args:
        account = None
        id = mid
    cmd_read(Args())
    out = capsys.readouterr().out
    assert "content here" in out
    assert "full read" in out
    assert "teammate@example.com" in out
