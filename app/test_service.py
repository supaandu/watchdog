import asyncio

import pytest

import service


@pytest.mark.asyncio
async def test_guarded_keeps_running_after_an_unexpected_error(caplog):
    calls = []

    async def body():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database locked")
        if len(calls) == 3:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await service.guarded("demo", body, pause=0)
    assert len(calls) == 3 and "demo failed" in caplog.text


@pytest.mark.asyncio
async def test_watcher_warns_when_subscription_never_starts(monkeypatch):
    shown, now = [], [0.0]
    monkeypatch.setattr(service.alerts, "show", shown.append)
    monkeypatch.setattr(service.time, "monotonic", lambda: now[0])
    health = service.LinkHealth()
    written = []
    status = type("FakeStatus", (), {"write": lambda self, flowing, now: written.append(flowing)})()
    check = service.link_watcher(health, status)
    for t in (10, 61):
        now[0] = t
        await check()
    health.subscribed, now[0] = True, 70
    await check()
    assert shown == ["lost", "restored"]
    assert written == [False, False, True]
