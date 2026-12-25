"""Repo-wide test default: stub mode for every test under tests/, as `python tasks.py test` sets it.

Plain `pytest` (without tasks.py) must never build a live LLM client just because ANTHROPIC_API_KEY or
AZURE_OPENAI_API_KEY is in the OS environment (llm.provider.live_configured() is False only when
REGCLAW_STUB == '1'). Tests that check the non-stub path override this inside the test with
monkeypatch.setenv('REGCLAW_STUB', '0') / delenv. No network blocking here (some env-only tests download).
"""
import sys

import pytest


@pytest.fixture(autouse=True)
def regclaw_stub(monkeypatch):
    monkeypatch.setenv('REGCLAW_STUB', '1')


def _stop_ragas_analytics_thread():
    """Stop ragas's import-time analytics thread (ragas/_analytics.py:149-158, :287) so it never calls a test's
    patched time.sleep. RAGAS_DO_NOT_TRACK only stops sending (ragas/_analytics.py:224), not the thread.
    Never imports ragas; acts only once a test module has imported it."""
    analytics = sys.modules.get('ragas._analytics')
    batcher = getattr(analytics, '_analytics_batcher', None)
    thread = getattr(batcher, '_flush_thread', None)
    if thread is None:
        return
    batcher._running = False
    thread.join(timeout=5)
    assert not thread.is_alive(), 'ragas analytics thread still running after stop (tests/conftest.py)'


@pytest.fixture(autouse=True)
def stop_ragas_analytics():
    _stop_ragas_analytics_thread()
