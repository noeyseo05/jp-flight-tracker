import random
from datetime import date

import pytest

from tracker import notifier


def test_random_test_embed_is_marked_and_cheaper():
    e = notifier.random_test_embed(random.Random(1), date(2026, 12, 18))
    assert e["title"].startswith("[테스트]")
    assert "실제 가격이 아닙니다" in e["description"]
    assert e["fields"][0]["value"] >= "2027-01-01"


def test_send_requires_webhook(monkeypatch):
    monkeypatch.delenv(notifier.WEBHOOK_ENV, raising=False)
    with pytest.raises(notifier.NotifyError):
        notifier.send_discord([{}])


class Resp:
    def __init__(self, code, body=None):
        self.status_code, self._body = code, body or {}

    def json(self):
        return self._body


def test_send_retries_429_then_succeeds(monkeypatch):
    calls = iter([Resp(429, {"retry_after": 0}), Resp(204)])
    monkeypatch.setattr(notifier.requests, "post", lambda *a, **k: next(calls))
    monkeypatch.setattr(notifier.time, "sleep", lambda s: None)
    notifier.send_discord([{}], webhook_url="https://example.invalid/hook")


def test_send_4xx_raises_without_url(monkeypatch):
    monkeypatch.setattr(notifier.requests, "post", lambda *a, **k: Resp(404))
    with pytest.raises(notifier.NotifyError) as exc:
        notifier.send_discord([{}], webhook_url="https://example.invalid/secret-hook")
    assert "secret-hook" not in str(exc.value)
