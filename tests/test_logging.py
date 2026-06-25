"""Tests for log file setup + rotation + idempotency."""
import logging
import logging.handlers  # IMP-1 fix: explicit import (not implicit via ops.py)

import pytest

from ops import setup_logging, log


@pytest.fixture(autouse=True)
def reset_log_handlers():
    """Each test starts with no handlers (avoid cross-test pollution)."""
    for h in list(log.handlers):
        log.removeHandler(h)
    yield
    for h in list(log.handlers):
        log.removeHandler(h)


def test_setup_logging_creates_file(isolated_config):
    setup_logging()
    log.info("hello")
    for h in log.handlers:
        h.flush()
    log_file = isolated_config / "ops.log"
    assert log_file.exists()
    assert "hello" in log_file.read_text()


def test_setup_logging_truly_idempotent_back_to_back(isolated_config):
    """IMP-2 fix: calling setup_logging twice must NOT accumulate handlers."""
    setup_logging()
    setup_logging()
    # 2 handlers (stderr + file), NOT 4
    assert len(log.handlers) == 2, f"got {len(log.handlers)} handlers (expected 2 — idempotency broken)"


def test_setup_logging_no_duplicate_log_lines(isolated_config):
    """IMP-2 fix: double init must not double-write log lines."""
    setup_logging()
    setup_logging()
    log.info("once")
    for h in log.handlers:
        h.flush()
    content = (isolated_config / "ops.log").read_text()
    assert content.count("once") == 1, f"log written {content.count('once')} times (expected 1)"


def test_setup_logging_rotation_config(isolated_config):
    setup_logging()
    file_handlers = [h for h in log.handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(file_handlers) == 1
    fh = file_handlers[0]
    assert fh.maxBytes == 1_000_000
    assert fh.backupCount == 3


# IMP-C fix: cmd_log_event coverage (skill calls this on every tick-skip)
def test_cmd_log_event_writes_message_at_info_level(isolated_config):
    from ops import cmd_log_event
    setup_logging()

    class Args:
        msg = "tick skipped: awaiting response"
        level = "info"
    cmd_log_event(Args())
    for h in log.handlers:
        h.flush()

    content = (isolated_config / "ops.log").read_text()
    assert "tick skipped: awaiting response" in content
    assert "[INFO]" in content


def test_cmd_log_event_honors_warning_level(isolated_config):
    from ops import cmd_log_event
    setup_logging()

    class Args:
        msg = "loop tick failed"
        level = "warning"
    cmd_log_event(Args())
    for h in log.handlers:
        h.flush()

    content = (isolated_config / "ops.log").read_text()
    assert "[WARNING]" in content
    assert "loop tick failed" in content
