"""Швы сборки стороны лидера сервера: что каждая сторона получила от `build_server` — по наблюдаемому следствию."""
from __future__ import annotations

import threading
from typing import Any, Iterator

import pytest

from awgbot.agent.reserve.fsm.table import PairSay
from awgbot.agent.reserve.quorum.build import build_server
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum.words import AwgOpt, ProbeParams, QProbe
from tests5.reserve.qbuild import _make as bench_make
from tests5.reserve.qbuild._make import ENABLED, INDEX, make, watched
from tests5.reserve.qlead import _make as lead_make
from tests5.reserve.qlead._make import PEER
from tests5.reserve.qprobe._make import ROW_HOST, key

FRESH = "203.0.113.9"                    # адрес второго сервера, каким его видит сессия


@pytest.fixture(autouse=True)
def _watched(caplog: Any) -> Iterator[None]:
    yield from watched(caplog)


def rebuilt(b: Any, **named: Any) -> Any:
    """Новый движок и сборка над той же базой с аргументами теста сверх обязательных."""
    rig = b.rig
    lead_make.engine_of(rig)
    rig.engine.executor(PairSay, b._pair_say)
    b.built = build_server(rig.engine, rig.kernel, b.base.state, rig.keys, rig.session, rig.store, b.host, rig.slots,
                           b.peers, rig.traffic, rig.updates, rig.conf, b._net, rig.clock.clock, rig.clock.monotonic,
                           bench_make._low, record=b.record, name=lambda: str(rig.me), **named)
    rig.side = b.built.lead
    rig.engine.start()
    return b


def test_the_build_and_the_start_open_no_threads(tmp_path: Any, caplog: Any) -> None:
    """Цена ошибки: сборка заводит свой поток мимо планировщика ядра — остановка службы его не ждёт."""
    before = set(threading.enumerate())
    b = make(tmp_path, start=False)
    assert set(threading.enumerate()) == before
    b.rig.engine.start()
    b.enable().confirm()
    b.q.probe_tick()
    assert set(threading.enumerate()) == before


def test_networks_crossing_the_probe_block_reach_the_leader_side(tmp_path: Any, caplog: Any) -> None:
    """Цена ошибки: сеть шлюза накрывает адреса зондов, а голосование включается — пробы уходят не туда."""
    b = make(tmp_path)
    net = str(qaddrs.PROBE_NET)
    b.rig.slots.reset("lan_space").answer("lan_space", net)
    b.q.tick()
    assert [off.net for off in b.q.off() if off.code == "overlap"] == [net]


def test_the_enable_event_names_both_servers_and_the_gateways_by_slot(tmp_path: Any, caplog: Any) -> None:
    """Цена ошибки: событие о включении голосования несёт букву линии вместо имени сервера и номера вместо слотов."""
    b = make(tmp_path).enable()
    fields = b.rig.told(ENABLED)[0].fields
    assert fields == {"peer": PEER, "me": b.rig.me, "gateways": [{"id": 1, "name": "gw1"}, {"id": 2, "name": "gw2"}]}


def test_the_responder_asks_the_interface_index_through_the_named_seam(tmp_path: Any, caplog: Any) -> None:
    """Цена ошибки: названный сборке шов индекса интерфейса потерян — ответчик не замечает пересозданный интерфейс."""
    b, asked = make(tmp_path, start=False), []

    def index(name: Any) -> int:
        asked.append(str(name))
        return INDEX
    rebuilt(b, ifindex=index)
    b.enable().confirm()
    assert b.probe("a1") is not None
    assert asked, "индекс интерфейса ответчика спрошен у шва сборки"


def test_the_section_carries_the_epoch_of_the_journal(tmp_path: Any, caplog: Any) -> None:
    """Цена ошибки: документ шлюза несёт нулевую эпоху — шлюз отвергает пробы действующего лидера как прежние."""
    b = make(tmp_path).enable().confirm()
    b.round()
    section = b.q.sections(1)
    assert section is not None and section.body.e == b.rig.jrn.epoch and section.body.e > 0


def test_the_card_reads_the_gateway_views_of_the_build(tmp_path: Any, caplog: Any) -> None:
    """Цена ошибки: карточка собрана над своей памятью взглядов — снимки шлюзов в неё не попадают."""
    b = make(tmp_path).enable().confirm()
    b.q.snapshot_in(1, b.snapshot(b.quo("uns")))
    mine = b.q.mine()
    assert mine is not None and {m.node: m.view for m in mine.members}["a1"] == "uns"


def test_the_card_asks_the_named_addresses_on_the_clock_of_the_build(tmp_path: Any, caplog: Any) -> None:
    """Цена ошибки: общие сети считаются не по адресам серверов сборки либо один раз за жизнь процесса."""
    b = make(tmp_path).enable().confirm()

    def asked() -> int:
        return len(b.record.calls_of("peer_ip"))
    before = asked()
    assert b.q.mine() is not None and asked() == before + 1
    assert b.q.mine() is not None and asked() == before + 1, "повторное чтение — из памяти карточки"
    b.rig.shift(3600)
    assert b.q.mine() is not None and asked() == before + 2, "срок памяти вышел по часам сборки"


def test_the_own_voter_runs_on_the_clock_of_the_build_and_the_probe_side_reads_its_view(tmp_path: Any, caplog: Any) -> None:
    """Цена ошибки: сторона зондов не знает, что свой голосующий слеп, и держит зонд на прежнем адресе второго
    сервера; либо голосующий стоит на чужих часах и слепым не становится никогда."""
    b = make(tmp_path).enable().confirm()
    b.rig.session.reset("you").answer("you", FRESH)
    said = f"{ROW_HOST}:443"
    params: Any = dict(addr=qaddrs.node_addr("b", "a"), priv=key(1), opts=(AwgOpt("Jc", "4"),), peer_pub=key(2),
                       psk=key(3), allowed=qaddrs.responder_addr("b"), endpoint=said)
    probe = ProbeParams(**params)
    b.q.word_in(QProbe(l="b", g=1, probe=probe))
    b.q.probe_tick()
    name = list(b.built.probes.wanted())[0]
    seen: list[tuple[Any, str]] = []
    for _ in range(200):
        b.turn()                                         # пустое ожидание ответчика двигает часы стенда
        b.q.probe_tick()
        seen.append((b.built.socks.voters.view(name), str(b.built.probes.wanted()[name].probe.endpoint)))
        if seen[-1][1] != said:
            break
    assert "uns" in [view for view, _ in seen], "зонд без ответов слеп: срок голосующего идёт по часам сборки"
    assert seen[-1] == ("uns", f"{FRESH}:443"), "слепому зонду — адрес, каким второй сервер виден сессии"
    assert all(view == "uns" for view, endpoint in seen if endpoint != said), "зрячему зонду адрес не меняют"
    sent = sum(len(seam.dgram.calls_of("send")) for seam in b.seams if seam.purpose == "quo_probe")
    assert sent >= 2, "голосующий шлёт пробы по сроку, а не один раз"
