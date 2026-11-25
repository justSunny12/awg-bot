"""Сторона зондов без пары: уборка записи, пиров-зондов, адресов блока и пространства зондов; вход `unpaired`."""
from __future__ import annotations

from pathlib import Path
from typing import Iterator

import pytest

from awgbot.agent.reserve.quorum.model import PEERS_SYNC_S
from awgbot.agent.wire.quorum import addrs as qaddrs
from tests5.reserve.qprobe._make import PEER_IP, SEEN, USER_CIDR, Rig, codes, key, make, watched

DEVICE = key(0xD2)
READS = ["ifaces", "addrs", "show"]


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    yield from watched(caplog)


def _left_alone(tmp_path: Path, ns: bool = True) -> Rig:
    """Пара была и пропала мимо входа `unpaired`: запись, три пира-зонда, адрес ответчика и пространство зондов."""
    rig = make(tmp_path)
    rig.side.tick()
    rig.live[DEVICE] = ("10.8.1.5/32",)
    if ns:
        rig.ns = True
        rig.up["awgqbh"] = None
    rig.unpair()
    rig.mark()
    return rig


def test_tick_without_pair_clears_record_peers_addresses_and_space(tmp_path: Path) -> None:
    """Цена ошибки: зонды прежней пары остаются пирами интерфейса пользователей и ходят в него чужими ключами."""
    rig = _left_alone(tmp_path)
    rig.side.tick()
    assert rig.raw() is None
    assert rig.pops() == [*READS, "drop", "drop", "drop", "addr_drop"]
    assert rig.pargs("addr_drop")[0]["cidr"] == qaddrs.responder_cidr("a")
    assert rig.hops() == ["quo_state", "quo_wipe"]
    assert list(rig.live) == [DEVICE] and rig.if_addrs == [USER_CIDR] and not rig.ns and not rig.up


def test_clean_host_space_is_not_wiped(tmp_path: Path) -> None:
    rig = _left_alone(tmp_path, ns=False)
    rig.side.tick()
    assert rig.hops() == ["quo_state"]


def test_second_tick_calls_no_neighbour(tmp_path: Path) -> None:
    rig = _left_alone(tmp_path)
    rig.side.tick()
    rig.mark()
    rig.shift(PEERS_SYNC_S * 3)
    rig.side.tick()
    assert rig.pops() == [] and rig.hops() == []


def test_failed_drop_keeps_addresses_and_repeats_after_the_period(tmp_path: Path,
                                                                  caplog: pytest.LogCaptureFixture) -> None:
    """Адрес ответчика снимается после пиров: с оставшимся пиром-зондом он ещё нужен интерфейсу."""
    rig = _left_alone(tmp_path)
    rig.breaks("peers.drop")
    rig.side.tick()
    assert rig.pops("addr_drop") == [] and codes(caplog).count("probe_peer_drop") == 3
    rig.mends("peers.drop")
    rig.mark()
    rig.side.tick()
    rig.shift(PEERS_SYNC_S - 1)
    rig.side.tick()
    assert rig.pops() == [] and rig.hops() == []
    rig.shift(1)
    rig.side.tick()
    assert rig.pops() == [*READS, "drop", "drop", "drop", "addr_drop"]


def test_unknown_space_state_is_not_wiped_and_repeats(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = _left_alone(tmp_path)
    rig.breaks("host.quo_state")
    rig.side.tick()
    assert rig.hops() == ["quo_state"] and codes(caplog).count("probe_state") == 1
    rig.mends("host.quo_state")
    rig.mark()
    rig.shift(PEERS_SYNC_S)
    rig.side.tick()
    assert rig.hops() == ["quo_state", "quo_wipe"]


def test_unknown_interface_state_still_cleans_the_space(tmp_path: Path) -> None:
    rig = _left_alone(tmp_path)
    rig.breaks("peers.show")
    rig.side.tick()
    assert rig.pops("drop", "addr_drop") == [] and rig.hops() == ["quo_state", "quo_wipe"]


def test_server_that_never_had_a_pair_only_reads_once(tmp_path: Path) -> None:
    rig = make(tmp_path, paired=False)
    rig.side.tick()
    rig.side.tick()
    assert rig.pops() == READS and rig.hops() == ["quo_state"] and rig.state.writes == 0


@pytest.mark.parametrize("what, code", [("peers.addr_drop", "probe_addr_drop"), ("host.quo_state", "probe_state"),
                                        ("host.quo_wipe", "probe_wipe")])
def test_neighbour_failure_never_leaves_the_tick(tmp_path: Path, caplog: pytest.LogCaptureFixture, what: str,
                                                 code: str) -> None:
    rig = _left_alone(tmp_path)
    rig.breaks(what)
    rig.side.tick()
    assert code in codes(caplog) and rig.raw() is None


# ── вход `unpaired` ──────────────────────────────────────────────────────────
def test_unpaired_drops_the_record_with_the_callers_commit_and_calls_no_neighbour(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.side.tick()
    rig.mark()
    rig.unpaired()
    assert rig.raw() is None and rig.pops() == [] and rig.hops() == []


def test_unpaired_rolled_back_leaves_the_record_as_it_was(tmp_path: Path) -> None:
    """Цена ошибки: событие `unpair` откатилось, а ключи зондов живой пары уже стёрты."""
    rig = make(tmp_path)
    rig.side.tick()
    before = rig.raw()
    with pytest.raises(LookupError):
        with rig.kernel.tx(immediate=True, owner="reserve"):
            rig.side.unpaired()
            raise LookupError("DUMMY")
    assert rig.raw() == before and before is not None


def test_unpaired_without_record_writes_nothing(tmp_path: Path) -> None:
    rig = make(tmp_path)
    rig.unpaired()
    assert rig.state.writes == 0


def test_tick_after_unpaired_cleans_again_even_after_a_good_pass(tmp_path: Path) -> None:
    rig = make(tmp_path, paired=False)
    rig.side.tick()
    rig.mark()
    rig.unpaired()
    rig.side.tick()
    rig.side.tick()
    assert rig.pops() == READS and rig.hops() == ["quo_state"]


def test_new_pair_after_unpaired_starts_from_scratch(tmp_path: Path) -> None:
    """Цена ошибки: новая пара живёт ключами и подстановкой адреса прежней."""
    rig = make(tmp_path)
    rig.side.tick()
    rig.side.qprobe_in(rig.word())
    rig.you(SEEN)
    rig.sees("uns")
    assert rig.side.wanted()["awgqbh"].probe.endpoint == f"{SEEN}:51820"
    old = {n.pub for n in rig.rec().nodes}
    rig.unpaired()
    rig.unpair()
    rig.side.tick()
    rig.pair("a")
    rig.sees(None)
    rig.mark()
    rig.side.tick()
    rig.side.tick()
    assert len(rig.words()) == 1 and not old & {n.pub for n in rig.rec().nodes}
    rig.side.qprobe_in(rig.word())
    assert rig.side.wanted()["awgqbh"].probe.endpoint == f"{PEER_IP}:51820"
