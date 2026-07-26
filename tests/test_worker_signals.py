"""WP2: the worker installs SIGTERM child-cleanup at startup."""

from __future__ import annotations

import signal

from app.pipeline.worker import _install_sigterm_child_cleanup


def test_sigterm_handler_installed():
    previous = signal.getsignal(signal.SIGTERM)
    try:
        _install_sigterm_child_cleanup()
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        assert handler not in (signal.SIG_DFL, signal.SIG_IGN)
    finally:
        signal.signal(signal.SIGTERM, previous)
