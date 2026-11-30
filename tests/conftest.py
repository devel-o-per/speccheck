"""Shared test settings."""

import pytest as _pytest


@_pytest.fixture(autouse=True)
def _no_vision_calls(monkeypatch):
    """Tests never call Claude vision on real PDFs (picture pages): a test that needs it sets PDF_VISION=1
    and brings a stand-in."""
    monkeypatch.setenv("PDF_VISION", "0")
