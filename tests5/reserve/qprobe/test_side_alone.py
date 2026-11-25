"""Сторона зондов без пары на стыках: повтор сорвавшегося шага уборки, пара мимо входа `unpaired`, `unpaired` посреди
прохода и в откатившейся транзакции."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

import pytest

from awgbot.agent.reserve.quorum.model import PEERS_SYNC_S
from tests5.reserve.qprobe._make import PEER_IP, SEEN, Rig, key, make, watched

READS = ["ifaces", "addrs", "show"]
DEVICE = key(0xD2)


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    yield from watched(caplog)


def _with_mine(tmp_path: Path) -> Rig:
    rig = make(tmp_path)
    rig.side.tick()
    assert rig.side.qprobe_in(rig.word())
    return rig


def _left_alone(tmp_path: Path) -> Rig:
    """Пара была и пропала мимо входа `unpaired`: запись, три пира-зонда, адрес ответчика и пространство зондов."""
    rig = make(tmp_path)
    rig.side.tick()
    rig.live[DEVICE] = ("10.8.1.5/32",)
    rig.ns = True
    rig.up["awgqbh"] = None
    rig.unpair()
    rig.mark()
    return rig


@pytest.mark.parametrize("what, back", [("peers.show", "drop"), ("peers.addr_drop", "addr_drop"),
                                        ("host.quo_wipe", "quo_wipe")])
def test_failed_cleaning_step_is_repeated_after_the_period_and_not_sooner(tmp_path: Path, what: str,
                                                                          back: str) -> None:
    """Цена ошибки: сорвавшийся шаг сочтён удачным — зонды прежней пары остаются на хосте до перезапуска."""
    rig = _left_alone(tmp_path)
    rig.breaks(what)
    rig.side.tick()
    rig.mends(what)
    rig.mark()
    rig.shift(PEERS_SYNC_S - 1)
    rig.side.tick()
    assert rig.pops() == [] and rig.hops() == []
    rig.shift(1)
    rig.side.tick()
    assert back in rig.pops() + rig.hops()


def test_clean_host_is_read_once_however_long_the_server_stays_alone(tmp_path: Path) -> None:
    rig = make(tmp_path, paired=False)
    rig.side.tick()
    rig.mark()
    rig.shift(PEERS_SYNC_S * 3)
    rig.side.tick()
    assert rig.pops() == [] and rig.hops() == []


@pytest.mark.parametrize("ns, standing", [(True, False), (False, True)])
def test_space_or_any_interface_is_enough_to_wipe(tmp_path: Path, ns: bool, standing: bool) -> None:
    rig = make(tmp_path, paired=False)
    rig.ns = ns
    if standing:
        rig.up["awgqbh"] = None
    rig.side.tick()
    assert rig.hops() == ["quo_state", "quo_wipe"]


def test_pair_that_came_and_went_past_the_unpaired_call_is_cleaned_after(tmp_path: Path) -> None:
    """Цена ошибки: удачная уборка до пары засчитана и после неё — зонды пропавшей пары остаются пирами."""
    rig = make(tmp_path, paired=False)
    rig.side.tick()
    rig.pair("a")
    rig.side.tick()
    rig.unpair()
    rig.mark()
    rig.side.tick()
    assert rig.pops("drop") == ["drop"] * 3 and rig.pops("addr_drop") == ["addr_drop"] and rig.raw() is None


def test_pair_lost_past_the_unpaired_call_takes_the_address_substitution_with_it(tmp_path: Path) -> None:
    rig = _with_mine(tmp_path)
    rig.you(SEEN)
    rig.sees("uns")
    assert rig.side.wanted()["awgqbh"].probe.endpoint == f"{SEEN}:51820"
    rig.unpair()
    rig.side.tick()
    rig.pair("a")
    rig.sees(None)
    rig.side.tick()
    rig.side.qprobe_in(rig.word())
    assert rig.side.wanted()["awgqbh"].probe.endpoint == f"{PEER_IP}:51820"


def test_unpaired_in_the_middle_of_a_pass_asks_for_one_more(tmp_path: Path) -> None:
    """Цена ошибки: проход, начатый до `unpaired`, засчитан — то, что встало между ними, не убрано."""
    rig = make(tmp_path, paired=False)
    fired: list[int] = []

    def state() -> Any:
        if not fired:
            fired.append(1)
            rig.unpaired()
        return rig._quo_state()
    rig.host.reset("quo_state").answer_with("quo_state", state)
    rig.side.tick()
    rig.mark()
    rig.side.tick()
    rig.side.tick()
    assert rig.pops() == READS and rig.hops() == ["quo_state"]


def test_unpaired_after_a_failed_pass_does_not_wait_for_the_period(tmp_path: Path) -> None:
    rig = _left_alone(tmp_path)
    rig.breaks("peers.drop")
    rig.side.tick()
    rig.mends("peers.drop")
    rig.unpaired()
    rig.mark()
    rig.side.tick()
    assert rig.pops("drop") == ["drop"] * 3


def test_rolled_back_unpaired_loses_only_the_memory(tmp_path: Path) -> None:
    """Событие `unpair` откатилось: запись цела, а слово, сверка и применение идут заново — потеря памяти безвредна."""
    rig = _with_mine(tmp_path)
    rig.side.apply()
    before = rig.raw()
    rig.mark()
    with pytest.raises(LookupError):
        with rig.kernel.tx(immediate=True, owner="reserve"):
            rig.side.unpaired()
            raise LookupError("DUMMY")
    rig.side.tick()
    assert rig.raw() == before and len(rig.words()) == 1 and rig.pops("show") == ["show"]
    rig.side.apply()
    assert rig.hops("quo_up") == ["quo_up"]
