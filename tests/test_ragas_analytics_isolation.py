"""Isolation check: ragas's import-time analytics thread is stopped by tests/conftest.py before any test runs."""
import threading
import time

import pytest

analytics = pytest.importorskip("ragas._analytics")


def _alive_flush_threads():
    return [t for t in threading.enumerate() if t.name.endswith("(_flush_loop)") and t.is_alive()]


def test_no_ragas_analytics_thread_alive_after_import():
    assert analytics._analytics_batcher._running is False
    assert not analytics._analytics_batcher._flush_thread.is_alive()
    assert _alive_flush_threads() == []


def test_patched_global_sleep_is_not_called_by_ragas(monkeypatch):
    caller_names = []

    def fake_sleep(_seconds):
        caller_names.append(threading.current_thread().name)

    monkeypatch.setattr(time, "sleep", fake_sleep)
    threading.Event().wait(1.5)  # Event.wait does not call time.sleep
    assert [name for name in caller_names if name.endswith("(_flush_loop)")] == []
