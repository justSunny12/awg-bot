"""`route.lanmap_put`, `route.lanmap_present` — таблица адресов локальных сетей шлюзов в туннеле
`inet awg_lan_map`: образ целиком, проверка `nft -c`, атомарная замена.

Цена ошибки: двойник вне префикса своего слота — две локальные сети шлюзов отвечают на один
адрес в туннеле, и пакеты одного уходят другому; префикс вне пространства — адреса в туннеле
пересекаются с подсетями пользователей; таблица, ставшая полуготовой при отказе ядра, —
соседи теряют связь до следующей правки; та же таблица, переставленная на каждом такте, —
сброс счётчиков и журнал nft.
"""
from __future__ import annotations

import pytest

from awgbot.core.route.model import LanEntry, LanPrefix

from tests5.core.route import _make
from tests5.core.route._make import LANMAP

SPACE = "10.240.0.0/12"
P1, P2 = LanPrefix(1, "10.241.0.0/16"), LanPrefix(2, "10.242.0.0/16")
E1 = LanEntry(1, "awggw1", "192.168.68.0/24", "10.241.68.0/24")
E2 = LanEntry(2, "awggw2", "192.168.68.0/24", "10.242.68.0/24")


@pytest.fixture()
def k(core_system):
    nft, _ip = _make.host(core_system)
    return nft


def _put(core_as, entries=(E1, E2), prefixes=(P1, P2), space=SPACE):
    return core_as("agent").call("route.lanmap_put", entries=entries, space=space, prefixes=prefixes)


def test_the_map_is_checked_then_placed_and_reads_as_present(core_system, core_as, k):
    assert core_as("agent").call("route.lanmap_present") is False
    assert _put(core_as) is True
    assert LANMAP in k.tables()
    texts = [e["text"] for e in k.loads() if f"table {LANMAP}" in (e["text"] or "")]
    assert texts and k.loads()[0]["check"] is True, "в ядро без nft -c"
    assert core_as("agent").call("route.lanmap_present") is True


def test_the_same_map_touches_nothing(core_system, core_as, k):
    _put(core_as)
    before = k.changes()
    assert _put(core_as, entries=(E2, E1), prefixes=(P2, P1)) is False
    assert k.changes() == before


def test_a_lost_map_comes_back_by_the_tick_and_the_same_image_touches_nothing(core_system, core_as, core_tick, k):
    """Тот же образ — хост не трогается (ответ «образ не менялся»); снятую таблицу возвращает такт."""
    _put(core_as)
    k.drop_table(LANMAP)
    assert core_as("agent").call("route.lanmap_present") is False
    before = k.changes()
    assert _put(core_as) is False
    assert k.changes() == before
    core_tick()
    assert core_as("agent").call("route.lanmap_present") is True, "такт не вернул снятую таблицу"


def test_no_entries_take_the_table_off(core_system, core_as, k):
    _put(core_as)
    assert _put(core_as, entries=(), prefixes=()) is True
    assert LANMAP not in k.tables()
    assert _put(core_as, entries=(), prefixes=()) is False


@pytest.mark.parametrize("entries, prefixes, space", [
    ((LanEntry(1, "awggw1", "192.168.68.0/24", "10.242.68.0/24"),), (P1, P2), SPACE),
    ((E1,), (LanPrefix(1, "10.50.0.0/16"),), SPACE),
    ((E1, LanEntry(1, "awggw2", "192.168.69.0/24", "10.241.69.0/24")), (P1,), SPACE),
], ids=["twin-outside-prefix", "prefix-outside-space", "two-links-one-slot"])
def test_a_map_that_would_collide_is_invalid_and_the_kernel_untouched(core_system, core_as, k, entries, prefixes,
                                                                      space):
    _put(core_as)
    before = k.changes()
    err = core_as("agent").refused("route.lanmap_put", entries=entries, space=space, prefixes=prefixes)
    assert err.name == "invalid", err
    assert k.changes() == before


def test_a_check_refusal_is_failed_and_the_standing_map_stays(core_system, core_as, k):
    _put(core_as, entries=(E1,), prefixes=(P1,))
    before = k.table(LANMAP)
    k.fail("check", match=LANMAP)
    assert core_as("agent").refused("route.lanmap_put", entries=(E1, E2), space=SPACE, prefixes=(P1, P2)).name == \
        "failed"
    assert k.table(LANMAP) == before
