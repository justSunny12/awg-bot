"""Хранилища модулей шлюза: одиночное чтение ключа состояния идёт без читающей транзакции, пачка ключей одного ответа
(`gw.keep.state`) — под одним снимком.

Цена ошибки: каждое чтение одной строки обёрнуто снимком — `BEGIN`, чтение схемы, само чтение и `ROLLBACK`, больше
половины запросов шлюза в покое; пачка без общего снимка — ответ из ключей разных моментов.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent.gw.cfg.store import Store as CfgStore
from awgbot.agent.gw.join.store import Store as JoinStore
from awgbot.agent.gw.keep.ops import Keep
from awgbot.agent.gw.keep.store import Store as KeepStore
from awgbot.agent.gw.lan.store import Store as LanStore
from awgbot.agent.gw.mon.store import Store as MonStore
from awgbot.agent.gw.own.store import Store as OwnStore
from awgbot.agent.gw.rekey.store import Store as RekeyStore
from awgbot.agent.gw.sshaccess.store import Store as SshStore
from awgbot.agent.gw.svc.store import Store as SvcStore
from awgbot.agent.gw.upd.store import Store as UpdStore
from tests5.kit import FakeClock, kernel_db


@pytest.fixture
def kernel(tmp_path):
    k = kernel_db(tmp_path / "gw.db")
    yield k
    k.close()


def _begins(kernel, read) -> int:
    """Сколько транзакций открыло чтение `read()` на соединении потока."""
    seen: list[str] = []
    conn = kernel.conn()
    conn.set_trace_callback(seen.append)
    try:
        read()
    finally:
        conn.set_trace_callback(None)
    return sum(1 for s in seen if s.lstrip().upper().startswith("BEGIN"))


READS = {
    "rekey.rec": lambda k, c: RekeyStore(k, clock=c).rec(),
    "rekey.text": lambda k, c: RekeyStore(k, clock=c).text("next"),
    "join.join": lambda k, c: JoinStore(k, clock=c).join(),
    "upd.cmd": lambda k, c: UpdStore(k, clock=c).cmd(),
    "keep.sent": lambda k, c: KeepStore(k, clock=c).sent(),
    "keep.base": lambda k, c: KeepStore(k, clock=c).base(),
    "cfg.doc": lambda k, c: CfgStore(k, clock=c).doc(),
    "lan.counters": lambda k, c: LanStore(k, clock=c).counters(),
    "mon.health": lambda k, c: MonStore(k, clock=c).health(),
    "svc.obj": lambda k, c: SvcStore(k, clock=c).obj("peer"),
    "svc.arr": lambda k, c: SvcStore(k, clock=c).arr("local"),
    "own.obj": lambda k, c: OwnStore(k, clock=c).obj("base"),
    "own.text": lambda k, c: OwnStore(k, clock=c).text("files_print"),
    "sshaccess.port_seen": lambda k, c: SshStore(k, clock=c).port_seen(),
}


@pytest.mark.parametrize("name", sorted(READS))
def test_a_single_key_read_opens_no_transaction(kernel, name):
    clock = FakeClock().clock
    assert _begins(kernel, lambda: READS[name](kernel, clock)) == 0


def test_the_keep_state_reads_its_four_keys_under_one_snapshot(kernel):
    store = KeepStore(kernel, clock=FakeClock().clock)
    with store.tx():
        store.synced_put()
        store.acked_put("ab")
        store.sent_put({"hash": "ab", "at": "2026-12-25 10:00:00"})
    got = [None]
    assert _begins(kernel, lambda: got.__setitem__(0, Keep(SimpleNamespace(store=store)).state())) == 1
    kept = got[0]
    assert kept is not None and (kept.synced, kept.acked, kept.fw_pending) == (True, True, False)
    assert kept.sent_at is not None


def test_a_broken_record_reads_empty_as_before(kernel):
    clock = FakeClock().clock
    rekey = RekeyStore(kernel, clock=clock)
    rekey.put_text("state", "{не json")
    assert rekey.rec() == {}
    svc = SvcStore(kernel, clock=clock)
    svc.put("local", {"a": 1})
    assert svc.arr("local") == [] and svc.obj("local") == {"a": 1}
