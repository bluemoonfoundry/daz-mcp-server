"""The dazpy client lifecycle: shared config, serialized sync calls, closing."""
from __future__ import annotations

import asyncio
import threading
import time

from daz_mcp_server import _client


async def test_sync_dazpy_calls_run_one_at_a_time():
    active = 0
    peak = 0
    lock = threading.Lock()

    def body():
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return threading.get_ident()

    await asyncio.gather(*(_client.run_dazpy(body) for _ in range(6)))
    assert peak == 1


async def test_run_dazpy_keeps_the_event_loop_free():
    started = threading.Event()
    release = threading.Event()

    def slow():
        started.set()
        release.wait(2)
        return "done"

    task = asyncio.create_task(_client.run_dazpy(slow))
    await asyncio.to_thread(started.wait, 2)
    # the loop still runs other coroutines while a sync call is in flight
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    assert await task == "done"


def test_both_clients_share_one_configuration(monkeypatch):
    monkeypatch.setattr(_client, "DAZ_API_TOKEN", "")
    options = _client.daz_client_options()
    assert options["token"] is None  # dazpy then reads the token file itself
    assert (options["host"], options["port"], options["timeout"]) == (
        _client.DAZ_HOST, _client.DAZ_PORT, _client.DAZ_TIMEOUT)
    monkeypatch.setattr(_client, "DAZ_API_TOKEN", "abc")
    assert _client.daz_client_options()["token"] == "abc"


def test_close_daz_client_closes_the_session_and_its_scene(monkeypatch):
    closed = []

    class FakeClient:
        def __init__(self, **options):
            self.options = options

        def close(self):
            closed.append(self)

    class FakeScene:
        def __init__(self, client):
            self._client = client

    monkeypatch.setattr(_client, "TimedDazClient", FakeClient)
    monkeypatch.setattr(_client, "DazScene", FakeScene)
    monkeypatch.setattr(_client, "_daz_client", None)
    monkeypatch.setattr(_client, "_daz_scene", None)

    first = _client.get_daz_client()
    assert _client.get_daz_client() is first
    scene = _client.get_scene()
    _client.close_daz_client()
    assert closed == [first]
    assert _client.get_scene() is not scene  # a fresh scene on a fresh client
    assert _client.get_daz_client() is not first
    _client.close_daz_client()


def test_close_daz_client_keeps_an_injected_test_scene(monkeypatch):
    class FakeClient:
        def __init__(self, **options):
            pass

        def close(self):
            pass

    injected = object()
    monkeypatch.setattr(_client, "TimedDazClient", FakeClient)
    monkeypatch.setattr(_client, "_daz_client", None)
    monkeypatch.setattr(_client, "_daz_scene", injected)
    _client.get_daz_client()
    _client.close_daz_client()
    assert _client.get_scene() is injected


async def test_lifespan_closes_the_sync_client(monkeypatch):
    from daz_mcp_server import _mcp

    calls = []

    class FakeAsync:
        def __init__(self, **options):
            calls.append(("async", options["token"]))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    async def no_register(client):
        return None

    monkeypatch.setattr(_mcp, "AsyncDazClient", FakeAsync)
    monkeypatch.setattr(_mcp, "_register_scripts", no_register)
    monkeypatch.setattr(_mcp, "close_daz_client", lambda: calls.append(("closed",)))
    async with _mcp._lifespan(None):
        pass
    assert calls[-1] == ("closed",)
