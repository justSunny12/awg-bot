"""Стороны пары глазами матрицы (`Compat.peer`, `Compat.mine`) и нехватка гостевой зоны (`Compat.zone_lack`).

Цена ошибки: нехватка зоны второй стороны, потерянная по дороге из `st` (`zone`, `zone_need`, `zone_free`), —
направление «готово», а резерв гостя не поднимет; сторона без `st`, сочтённая готовой, — переезд к серверу, о котором
ничего не известно; «не узнать» памяти, прочитанное как «не хватает», — направление гаснет на ровном месте; чтение
плана зоны на каждом `st` — причина мигает у порога памяти, а служба хоста получает лишнюю работу.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.zone.model import Shortage
from awgbot.proto.release import LINE, VERSION
from tests5.reserve.pair_compat import _make as M
from tests5.reserve.pair_compat._make import st


@pytest.fixture
def rig() -> M.Rig:
    return M.make()


# ── сторона второго сервера из её `st` ───────────────────────────────────────

def test_the_peer_side_comes_from_its_st_and_first_word(rig):
    side = rig.compat.peer(st(ports=(443, 8443), gen=2), "5.0.1", LINE)
    assert side.me is False, "сторона второго сервера помечена своей"
    assert (side.name, side.version, side.line, side.ready, side.gw, side.gen, side.ports) == (
        "Beta", "5.0.1", LINE, True, True, 2, (443, 8443)), f"сторона не из st и первого слова: {side}"
    assert side.zone is None


def test_the_release_comes_from_the_first_word_not_from_st(rig):
    side = rig.compat.peer(st(version="9.9.9"), "5.0.1", LINE)
    assert (side.version, side.line) == ("5.0.1", LINE), "выпуск стороны взят не из первого слова сессии"


def test_the_peer_zone_lack_comes_from_zone_need_and_zone_free(rig):
    side = rig.compat.peer(st(zone="memory", zone_need=900, zone_free=300), "5.0.0", LINE)
    assert side.zone == Shortage(why="memory", need_mb=900, free_mb=300), f"нехватка зоны потеряна: {side.zone}"


@pytest.mark.parametrize("why", ["plan", "dnsmasq", "python", "webhook_port"])
def test_every_peer_zone_reason_is_kept(rig, why):
    side = rig.compat.peer(st(zone=why), "5.0.0", LINE)
    assert side.zone is not None and side.zone.why == why


def test_without_st_the_peer_is_not_ready_and_has_no_gateway(rig):
    side = rig.compat.peer(None, "5.0.0", LINE)
    assert (side.me, side.ready, side.gw) == (False, False, False), f"сторона без st сочтена готовой: {side}"
    assert (side.version, side.line) == ("5.0.0", LINE)


def test_an_unnamed_release_stays_empty(rig):
    side = rig.compat.peer(st(), "", "")
    assert (side.version, side.line) == ("", "")


# ── своя сторона ─────────────────────────────────────────────────────────────

def _slot(usable: bool):
    from awgbot.agent.slots.model import Slot
    return Slot(id=1, device=7, name="gw1", label="", link="awg-gw1", preferred=True, lan_mode=False,  # type: ignore[arg-type]
                lan_subnets=[], replacing=False, usable=usable, created_at="2026-01-15T12:00:00+03:00")


def test_my_side_is_mine_with_the_own_release_and_line(tmp_path):
    rig = M.make({"reserve.ready": True})
    rig.slots.answer("list", [_slot(True)])
    rig.zone.answer("lack", None)
    rig.health.answer("memory", 8 * 1024 ** 3)
    side = rig.compat.mine(0)
    assert side.me is True and (side.version, side.line) == (VERSION, LINE), f"своя сторона: {side}"
    assert side.ready is True and side.gw is True and side.zone is None


def test_my_side_without_a_usable_gateway_and_not_ready(tmp_path):
    rig = M.make({"reserve.ready": False})
    rig.slots.answer("list", [_slot(False)])
    rig.zone.answer("lack", None)
    rig.health.answer("memory", 8 * 1024 ** 3)
    side = rig.compat.mine(0)
    assert (side.ready, side.gw) == (False, False), "шлюз чужой линии сочтён своим или готовность не та"


def test_my_side_with_a_guest_here_does_not_check_the_zone(rig):
    """`db_bytes = None` — здесь уже гость второй стороны, его память занята: зону не проверять."""
    rig.slots.answer("list", [_slot(True)])
    rig.zone.answer("lack", Shortage(why="memory", need_mb=900, free_mb=300))
    rig.health.answer("memory", 0)
    assert rig.compat.mine(None).zone is None, "зона проверена, хотя здесь уже гость"


# ── нехватка зоны ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("short", [None, Shortage(why="plan"), Shortage(why="dnsmasq"),
                                   Shortage(why="memory", need_mb=900, free_mb=300)],
                         ids=["enough", "plan_unread", "no_dnsmasq", "memory"])
def test_zone_lack_says_what_the_zone_says(rig, short):
    rig.zone.answer("lack", short)
    rig.health.answer("memory", 8 * 1024 ** 3)
    assert rig.compat.zone_lack(400 * 1024 ** 2) == short


def test_zone_lack_without_the_database_size_does_not_judge_memory(rig):
    rig.zone.answer("lack", Shortage(why="memory", need_mb=900, free_mb=300))
    rig.health.answer("memory", 0)
    assert rig.compat.zone_lack(None) is None, "без размера базы отказано памятью"


def test_zone_lack_without_the_database_size_still_names_a_missing_package(rig):
    rig.zone.answer("lack", Shortage(why="dnsmasq"))
    rig.health.answer("memory", 0)
    assert rig.compat.zone_lack(None) == Shortage(why="dnsmasq")


def test_zone_lack_is_read_no_more_often_than_the_cache_term(rig):
    from awgbot.agent.reserve.pair.compat.model import ZONE_CACHE_S
    rig.zone.answer("lack", Shortage(why="dnsmasq"))
    rig.health.answer("memory", 8 * 1024 ** 3)
    rig.compat.zone_lack(1000)
    rig.compat.zone_lack(1000)
    rig.clock.shift(seconds=ZONE_CACHE_S - 1)
    rig.compat.zone_lack(1000)
    assert len(rig.zone.calls_of("lack")) == 1, "план зоны читается чаще срока кэша"
    rig.zone.reset("lack").answer("lack", None)
    rig.clock.shift(seconds=2)
    assert rig.compat.zone_lack(1000) is None, "после срока кэша нехватка не перечитана"
    assert len(rig.zone.calls_of("lack")) == 2
