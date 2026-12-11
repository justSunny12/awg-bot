"""Перечень интерфейсов сервера (`ifaces`) — только обслуживаемые: основной и окно переезда. Прежний основной после
финала — отдельным чтением `former`, пока его строка стоит, и до гашения, и после; перезапуск агента этого не меняет.

Цена ошибки: обвязка, таблица файервола, маршруты и самопроверки строятся по `ifaces` и видели бы погашенный
интерфейс — ложная тревога на каждом завершении переезда; без `former` уборка прежнего (гашение, снятие адреса
резолвера его подсети) его не нашла бы, а его подсеть считалась бы свободной.
"""
from __future__ import annotations

from . import _make
from ._make import MAIN, MOVING
from .test_peers_promote import _window
from .test_peers_retired import STAGES, _promoted


def _names(rows) -> list[str]:
    return [str(i.name) for i in rows]


def test_before_the_promotion_there_is_no_former_main(tmp_path):
    st, _ = _window(tmp_path)
    assert [(str(i.name), i.role) for i in st.api.ifaces()] == [(MAIN, "main"), (MOVING, "moving")]
    assert st.api.former() == []


@STAGES
def test_after_the_promotion_ifaces_serve_only_the_new_main_and_former_names_the_old(tmp_path, retired):
    st, _ = _promoted(tmp_path, retired)
    assert [(str(i.name), i.role) for i in st.api.ifaces()] == [(MOVING, "main")], "прежний основной в перечне"
    assert _names(st.api.ifaces_strict()) == [MOVING], "прежний основной в строгом перечне"
    got = [(str(i.name), i.role, i.port, str(i.subnet)) for i in st.api.former()]
    assert got == [(MAIN, "old", None, "10.8.1.0/24")], got


def test_former_lives_through_a_restart_and_leaves_with_its_row(tmp_path):
    st, ports = _promoted(tmp_path, True)
    api = _make.rebuild(st, ports).api
    assert _names(api.former()) == [MAIN] and _names(api.ifaces()) == [MOVING]
    assert api.iface_drop(MAIN) is True
    assert api.former() == [] and _names(api.ifaces()) == [MOVING]
