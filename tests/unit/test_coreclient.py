"""Клиент core прежнего процесса (infra/coreclient.py) и прежние функции
блокировок через настоящий сокет core.

Цена ошибки: путь сокета не из окружения юнита — прежний процесс зовёт не
тот core (или никакой), и ни одна блокировка не ставится; подстановка, не
сбросившая заглушки, — тест (или резервный экземпляр) пишет в прежний core.
Перезапуск core (обновление), который роняет вызов вместо пережидания, —
блокировка, не наложенная в секунды обновления; core, которого нет долго, а
вызовы ждут каждый свой срок, — потоки домена стоят в очереди к мёртвому
сокету.
"""
import asyncio
import os
import threading
import time

import pytest

from awgbot.common import timeouts
from awgbot.core import server
from awgbot.infra import awg, coreclient
from awgbot.proto.transport.local import UnixServer
from awgbot.proto.transport.patient import Patient
from tests.corekit import FakeHost, Kernel, LocalCore, core_over
from tests.protokit import sock_dir

pytestmark = pytest.mark.unit


class _Recorder:
    """Синхронный клиент на месте настоящего: запоминает, куда его собрали."""
    made = []

    def __init__(self, path, *, part, via):
        self.args = (path, part, via)
        _Recorder.made.append(self.args)

    @property
    def via(self):
        return "core"

    def call(self, method, params=None, **kw):
        return {"gen": 0, "addrs": []}, []


@pytest.fixture
def recorder(monkeypatch):
    _Recorder.made = []
    monkeypatch.setattr(coreclient, "SyncClient", _Recorder)
    coreclient.use(None)
    return _Recorder


def test_socket_path_comes_from_the_unit_environment(recorder, monkeypatch):
    monkeypatch.setenv("AWG_CORE_SOCK", "/run/test-core/x.sock")
    coreclient.use(None)
    coreclient.fw().drop_get()
    assert recorder.made == [("/run/test-core/x.sock", "agent", "core")], recorder.made


def test_socket_path_defaults_to_the_core_unit_path(recorder, monkeypatch):
    monkeypatch.delenv("AWG_CORE_SOCK", raising=False)
    coreclient.use(None)
    coreclient.fw().drop_get()
    assert recorder.made == [("/run/awg-core/core.sock", "agent", "core")], recorder.made


def test_caller_is_one_per_process_and_patient(recorder):
    a = coreclient.caller()
    assert coreclient.caller() is a
    assert isinstance(a, Patient) and a.via == "core"
    assert coreclient.fw() is coreclient.fw(), "заглушка собирается на каждый вызов"
    assert recorder.made == [], "соединение заведено без вызова"


def test_use_substitutes_and_resets_the_stubs():
    """Подстановка видна сразу, в том числе через заглушку, взятую до неё."""
    a, b = LocalCore(), LocalCore()
    coreclient.use(a)
    coreclient.fw().drop_put(("10.8.0.9",), 1)
    coreclient.use(b)
    assert coreclient.fw().drop_get().gen == 0, "после подстановки вызов ушёл в прежний core"
    assert a.calls == ["fw.drop_put"] and b.calls == ["fw.drop_get"], (a.calls, b.calls)


def test_use_none_returns_to_the_real_caller():
    local = LocalCore()
    coreclient.use(local)
    assert coreclient.caller() is local
    coreclient.use(None)
    assert isinstance(coreclient.caller(), Patient), "use(None) не вернул настоящий"


# ── через настоящий сокет ────────────────────────────────────────────────────
class _CoreOnSocket:
    """Core над подставным ядром на настоящем сокете; поднимается и
    останавливается, как процесс при обновлении. Цикл событий — свой поток."""

    def __init__(self, path, root):
        self.path = path
        self.host = FakeHost()
        self.kernel = Kernel(self.host)
        self.core = core_over(self.host, root)
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.srv = None

    def start(self):
        srv = UnixServer(self.path, self.core.dispatcher, part="core", classify=server.classify(os.getuid()),
                         shares=server.SHARES, mode=0o600, group=None)
        asyncio.run_coroutine_threadsafe(srv.start(), self.loop).result(5)
        self.srv = srv

    def stop(self):
        if self.srv is not None:
            asyncio.run_coroutine_threadsafe(self.srv.close(), self.loop).result(10)
            self.srv = None

    def close(self):
        self.stop()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)


@pytest.fixture
def on_socket(monkeypatch, tmp_path):
    with sock_dir() as dd:
        c = _CoreOnSocket(os.path.join(dd, "core.sock"), str(tmp_path / "desired"))
        monkeypatch.setenv("AWG_CORE_SOCK", c.path)
        coreclient.use(None)
        try:
            yield c
        finally:
            coreclient.use(None)
            c.close()


def test_blocks_go_through_the_socket(on_socket):
    on_socket.start()
    awg.block_ip("10.9.0.1")
    awg.block_ip("10.9.0.2")
    awg.unblock_ip("10.9.0.1")
    assert on_socket.kernel.set == ["10.9.0.2"], on_socket.kernel.set
    assert awg.blocked_ips() == {"10.9.0.2"}


def test_core_restart_between_calls_is_not_noticed(on_socket):
    """Core перезапустился, пока соединение простаивало: вызов не падает и не
    ждёт отступа — не ушедший запрос повторяется сразу по новому соединению."""
    on_socket.start()
    awg.block_ip("10.9.0.1")
    on_socket.stop()
    on_socket.start()
    t0 = time.monotonic()
    awg.block_ip("10.9.0.2")
    took = time.monotonic() - t0
    assert took < timeouts.LOCAL_RETRY_FIRST, f"вызов ждал {took:.2f} с — простоявшее соединение не прощено"
    assert on_socket.kernel.set == ["10.9.0.1", "10.9.0.2"]


def test_call_rides_out_a_short_core_absence(on_socket):
    """Core нет доли секунды (перезапуск): вызов дожидается следующей пробы и
    проходит, а не отказывает."""
    on_socket.start()
    awg.block_ip("10.9.0.1")
    on_socket.stop()
    threading.Timer(0.3, on_socket.start).start()
    t0 = time.monotonic()
    awg.block_ip("10.9.0.3")
    took = time.monotonic() - t0
    assert 0.25 < took < 3.5, f"ждал {took:.2f} с"
    assert on_socket.kernel.set == ["10.9.0.1", "10.9.0.3"]


def test_long_core_absence_fails_fast_after_the_window(on_socket, monkeypatch):
    """Core нет дольше окна: первый вызов отказывает `AwgError` в пределах
    своего срока, следующие — сразу. Окно и отступы ужаты до долей секунды."""
    monkeypatch.setattr(timeouts, "LOCAL_RETRY_FIRST", 0.05)
    monkeypatch.setattr(timeouts, "LOCAL_RETRY_LAST", 0.1)
    monkeypatch.setattr(timeouts, "LOCAL_RIDE", 0.3)
    t0 = time.monotonic()
    with pytest.raises(awg.AwgError) as ei:
        awg.blocked_ips()
    first = time.monotonic() - t0
    assert "absent" in str(ei.value), ei.value
    assert first < 1.5, f"первый отказ через {first:.2f} с"
    t0 = time.monotonic()
    for _ in range(5):
        with pytest.raises(awg.AwgError):
            awg.is_blocked("10.9.0.1")
    assert time.monotonic() - t0 < 0.5, "после окна вызовы ждут"
    on_socket.start()
    time.sleep(0.15)                                     # очередь следующей пробы
    assert awg.blocked_ips() == set(), "core вернулся, а вызовы всё отказывают"
