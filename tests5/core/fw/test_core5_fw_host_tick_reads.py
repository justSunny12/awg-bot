"""Чтения такта у таблицы файервола хоста: в покое — одно чтение таблицы вместо двух чтений наборов. Оно только
подтверждает «принятая стоит»; отказ, неполный ответ и расхождение решают чтения самих наборов — прямо перед
постановкой.

Цена ошибки: отказ чтения, принятый за «таблицы нет», — такт раз в минуту ставит таблицу заново поверх стоящей;
неполный ответ, принятый за «всё на месте», — вход по SSH из туннеля закрыт или открыт не тем, и никто не возвращает;
решение по старому чтению — возврат поверх того, что уже поправила команда или администратор.
"""
from __future__ import annotations

import json

import pytest

from awgbot.core.fw.model import HostPut
from awgbot.proto.errors import ApiError

from tests5.core.fw import _make
from tests5.core.fw._make import GUARD, SPEC

WHOLE = ["-j", "list", "table", *GUARD.split()]
SETS = [["-j", "list", "set", *GUARD.split(), name] for name in ("tunnel_nets4", "tunnel_admin4")]


@pytest.fixture()
def nft(core_system, core_as):
    kernel = _make.host(core_system)
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(True)
    return kernel


@pytest.fixture()
def reads(core_system, core_tick):
    """Такт — и какие чтения `nft` он запустил, по порядку."""
    def tick():
        before = len(core_system.calls("nft"))
        core_tick()
        return [list(c.args) for c in core_system.calls("nft")[before:] if "list" in c.args]
    return tick


def _answer(system, *items):
    """Ответ на чтение таблицы целиком: программа удалась, а названо в нём только `items`."""
    system.program("nft", out=json.dumps({"nftables": [{"metainfo": {"json_schema_version": 1}}, *items]}), args=WHOLE)


def _set(name, *elem):
    family, table = GUARD.split()
    body = {"family": family, "table": table, "name": name, "type": "ipv4_addr", "handle": 1}
    return {"set": {**body, "elem": list(elem)} if elem else body}


def test_at_rest_one_read_of_the_table_is_enough(nft, reads):
    changes = nft.changes()
    assert reads() == [WHOLE]
    assert nft.changes() == changes


def test_a_refused_read_of_the_table_falls_back_to_the_sets_and_places_nothing(nft, reads):
    nft.fail("list", match=f"list table {GUARD}")
    changes = nft.changes()
    assert reads() == [WHOLE, *SETS]
    assert nft.changes() == changes, "отказ общего чтения принят за «таблицы нет»"


def test_a_refused_read_of_the_table_does_not_hide_a_foreign_edit(nft, reads):
    nft.fail("list", match=f"list table {GUARD}")
    nft.edit_set(GUARD, "tunnel_admin4", ["10.8.1.9"])
    reads()
    assert nft.set_elems(GUARD, "tunnel_admin4") == ["10.8.1.2"]


def test_a_kernel_that_refuses_every_read_is_a_failed_tick_and_not_an_absent_table(nft, reads, caplog):
    nft.fail("list")
    changes = nft.changes()
    assert reads() == [WHOLE, SETS[0]]
    refused = [r.exc_info[1] for r in caplog.records if r.exc_info]
    assert [type(e) for e in refused] == [ApiError] and refused[0].name == "failed", refused
    assert nft.changes() == changes, "«не прочитать» принято за «нет»"


@pytest.mark.parametrize("items", [
    (),
    (_set("tunnel_nets4", "10.8.1.0/24"),),
    (_set("tunnel_admin4", "10.8.1.2"),),
    (_set("tunnel_nets4", "10.8.1.0/24"), _set("tunnel_admin4")),
], ids=["ничего", "без устройств", "без подсетей", "набор без элементов"])
def test_an_incomplete_answer_is_checked_by_the_sets_and_places_nothing(core_system, nft, reads, items):
    _answer(core_system, *items)
    changes = nft.changes()
    assert reads() == [WHOLE, *SETS]
    assert nft.changes() == changes, "неполный ответ принят за расхождение"


def test_an_answer_that_is_not_json_is_checked_by_the_sets(core_system, nft, reads):
    core_system.program("nft", out="table inet", args=WHOLE)
    changes = nft.changes()
    assert reads() == [WHOLE, *SETS]
    assert nft.changes() == changes


def test_an_edit_undone_between_the_two_reads_is_not_placed_over(core_system, nft, reads):
    """Общее чтение застало чужой набор, а к чтению набора он уже принятый: ставить нечего."""
    _answer(core_system, _set("tunnel_nets4", "10.8.1.0/24"), _set("tunnel_admin4", "10.8.1.9"))
    changes = nft.changes()
    reads()
    assert nft.changes() == changes, "поставлено по чтению, которое уже устарело"


@pytest.mark.parametrize("name", ["tunnel_nets4", "tunnel_admin4"])
def test_a_set_taken_out_of_the_standing_table_is_put_back(nft, reads, name):
    with nft.world() as world:
        world["tables"][GUARD]["sets"].pop(name)
    reads()
    assert nft.set_elems(GUARD, name), "набора в ядре нет, а такт счёл таблицу стоящей"


def test_the_command_with_the_same_table_keeps_its_two_reads(core_system, core_as, nft):
    """Команде третье чтение не помещается в её класс времени: она сверяет наборы сразу."""
    before = len(core_system.calls("nft"))
    assert core_as("agent").call("fw.host_put", spec=SPEC) == HostPut(False)
    assert [list(c.args) for c in core_system.calls("nft")[before:]] == SETS
