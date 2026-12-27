"""`link`, сторона шлюза: правки строк юнита обвязки под замком идущей транзакции аплинка, одно
чтение юнита в начале транзакции, уборка недописанных копий конфига.

Цена ошибки: две правки юнита под замком транзакции, прочитавшие один текст, — вторая запись
стирает первую (ключ признания или параметр обвязки молча пропадает, агент считает его
записанным); лишнее чтение юнита в начале транзакции — ещё один отказ чтения посреди неё;
недописанная копия конфига от оборванного прогона — закрытый ключ остаётся на диске; конфиг линка,
его каталог или юнит обвязки, открытые не только владельцу, — ключ и доступы читает любой процесс хоста.
"""
from __future__ import annotations

import os
import threading
from typing import Any

import pytest

from awgbot.core.link.gw_env import PATH, GwEnvFile
from awgbot.core.link.model import GwEnv, UplinkKeys
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.os.host import Done

from tests5.core.link import _make as mk
from tests5.kit.core import outcome

LIMIT_S = 20.0                       # потолок ожидания события в тесте
TMP = "/var/lib/awg-core/link"
TEXT = "[Interface]\nAddress = 198.51.100.2/30\n"
UNIT_ENV = {"CLIENT_SUBNET": "192.0.2.0/24", "LINK_IF": "awglink1"}
KEYS = UplinkKeys(pub=mk.PEER_PUB, prev_pub=mk.PUB)


@pytest.fixture()
def scripts(core_system, core_gateway):
    mk.install(core_system)
    core_system.install("systemctl")
    return core_system


class _Unit:
    """Юнит обвязки в памяти: первое чтение отдаёт текст и стоит, пока тест не откроет `go`;
    любое следующее чтение отмечает `other`."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.reads = 0
        self.first = threading.Event()
        self.go = threading.Event()
        self.other = threading.Event()
        self._mu = threading.Lock()

    def read(self, path: str, *, limit: int) -> bytes:
        assert path == PATH
        with self._mu:
            self.reads += 1
            n, text = self.reads, self.text
        if n == 1:
            self.first.set()
            assert self.go.wait(LIMIT_S)
        else:
            self.other.set()
        return text.encode()

    def write(self, path: str, data: bytes, *, mode: int = 0o600) -> None:
        with self._mu:
            self.text = data.decode()

    def run(self, argv: Any, *, timeout: float, stdin: bytes | None = None, ok: Any = None) -> Done:
        return Done(0, "", "")


class _Watched:
    """Замок правки, который отмечает `waiting`, когда его ждёт не первый поток."""

    def __init__(self, inner: Any, unit: _Unit, first: list[threading.Thread]) -> None:
        self._inner, self._unit, self._first = inner, unit, first

    def acquire(self, timeout: float = -1) -> bool:
        if threading.current_thread() is not self._first[0]:
            self._unit.other.set()
        return bool(self._inner.acquire(timeout=timeout))

    def release(self) -> None:
        self._inner.release()


def test_two_edits_under_a_running_transaction_both_reach_the_unit(tmp_path):
    unit = _Unit(mk.unit_text(UNIT_ENV))
    lock = ApplyLock(str(tmp_path / "apply.lock"))
    env = GwEnvFile(unit, lock)                                 # type: ignore[arg-type]
    lock.hold(1.0)                                              # транзакция аплинка идёт
    box: dict[str, Any] = {}

    def first() -> None:
        box["a"] = env.put(GwEnv(gateway_pubkey=mk.PEER_PUB), ())

    a = threading.Thread(target=first)
    if hasattr(env, "_edit"):
        env._edit = _Watched(env._edit, unit, [a])              # type: ignore[misc]
    a.start()
    try:
        assert unit.first.wait(LIMIT_S), "первая правка не читает юнит"
        b = threading.Thread(target=lambda: box.setdefault("b", env.put(GwEnv(link_if="awglink2"), ())))
        b.start()
        assert unit.other.wait(LIMIT_S), "вторая правка не дошла ни до чтения, ни до ожидания"
    finally:
        unit.go.set()
        a.join(LIMIT_S)
    b.join(LIMIT_S)
    lock.release()
    assert box["a"][0].changed and box["b"][0].changed, box
    assert mk.PEER_PUB in unit.text and "LINK_IF=awglink2" in unit.text, f"одна правка потеряна:\n{unit.text}"


def test_a_begin_reads_the_unit_once_under_the_lock_and_gives_the_script_the_written_keys(
        scripts, core_as, monkeypatch):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    mk.answer(scripts, mk.GW, out="uplink: installed\n", has=())
    agent = core_as("agent")
    agent.call("link.gw_state")                                 # сборка и старт — до счёта
    reads: list[int] = []
    real = GwEnvFile.read

    def counted(self: GwEnvFile) -> str | None:
        reads.append(1)
        return real(self)

    monkeypatch.setattr(GwEnvFile, "read", counted)
    ran = agent.call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS, wait=5)
    outcome.assert_ran(ran, "ok", how="installed")
    assert len(reads) == 2, f"юнит прочитан {len(reads)} раз: сверка имени до замка и правка ключей под ним"
    assert scripts.mode(mk.UNIT) == 0o600, "переписанный юнит обвязки открыт не только владельцу"
    [call] = scripts.calls(mk.GW)
    assert mk.PEER_PUB in mk.env_values(call) and "awglink1" in mk.env_values(call), call.env


def test_the_start_sweep_takes_a_staged_copy_of_a_broken_run(scripts, core_as):
    staged = f"{TMP}/.link-{os.getpid()}-999999.conf.{os.getpid()}.0a1b2c3d.tmp"
    scripts.file(staged, TEXT, 0o600)
    core_as("agent").call("link.gw_state")
    assert not scripts.exists(staged), "недописанная копия конфига с ключом пережила старт"


def test_a_sweep_during_a_call_leaves_the_staged_copy_of_that_call(scripts, core_as, core_built):
    mk.answer(scripts, mk.GW, out="link: unchanged\n", gate="sweep")
    agent = core_as("agent")
    agent.call("link.gw_state")
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("ran", agent.call(
        "link.gw_link_apply", conf=mk.conf(), iface_nets=())))
    t.start()
    try:
        [call] = scripts.wait_started(mk.GW)
        live = next(a for a in call.args if a.startswith(TMP))
        assert scripts.mode(live) == 0o600, "конфиг с ключом линка под прогоном скрипта открыт не только владельцу"
        assert scripts.mode(TMP) == 0o700, "каталог конфигов с ключами открыт не только владельцу"
        name = live.rsplit("/", 1)[1]
        ours = f"{TMP}/.{name}.{os.getpid()}.0a1b2c3d.tmp"            # копия, которую этот вызов ещё пишет
        stale = f"{TMP}/.link-{os.getpid()}-999999.conf.{os.getpid()}.0a1b2c3d.tmp"
        scripts.file(ours, TEXT, 0o600)
        scripts.file(stale, TEXT, 0o600)
        core_built.core.settle()
        assert scripts.exists(ours), "уборка сняла копию идущего вызова"
        assert scripts.exists(stale), "уборка остатков записей идёт после открытия сокета"
    finally:
        scripts.open_gate("sweep")
        t.join(60)
    outcome.assert_ran(box["ran"], "ok", how="unchanged")
    scripts.remove(ours)
