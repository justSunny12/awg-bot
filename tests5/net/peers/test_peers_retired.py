"""Прежний основной с финала переезда — не интерфейс сервера, а хвост к уборке: служба хоста о нём по имени не
спрашивается ни до гашения, ни после — ни перечнями, ни параметрами, ни сверкой, ни наблюдением конфигов, ни правкой
пиров. Его называет чтение `former`, пока строка стоит, — подсетью по префиксу строки, без порта; запись пира и занятые
адреса — отказ «не интерфейс сервера», снятие пира — «не было». Коммит финала — запись `peers`: по нему таблица
файервола пересобирается без прежнего.

Цена ошибки: чтение или правка по имени после гашения заводит у службы хоста модель погашенного интерфейса из
оставшегося конфига заново (и копию конфига с закрытым ключом), а старт службы хоста пересобирает по ней конфиг;
удаление устройства на прежнем отказывает администратору; без строки и подсети повтор снятия адреса резолвера не
нашёл бы прежний интерфейс; без коммита финала таблица держала бы прежнего до следующего такта.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, WgKey, WgPriv

from . import _make
from ._make import MAIN, MOVING, SERVER_PSK, key
from .test_peers_promote import _restart, _window

_BY_NAME = ("iface.params", "iface.addrs", "iface.conf_peers", "iface.allowed", "iface.show", "iface.conf_wait",
            "iface.peer_put", "iface.peer_del", "iface.rebuild")

STAGES = pytest.mark.parametrize("retired", [False, True], ids=["before_retire", "after_retire"])


def _promoted(tmp_path, retired: bool):
    st, ports = _window(tmp_path)
    st.api.iface_promote(MOVING)
    _restart(st, ports)
    if retired:
        ports.scene.host.answer("iface.retire", True)
        assert st.api.iface_retire(MAIN) is True
    ports.scene.journal.clear()
    return st, ports


def _asked(ports) -> list[str]:
    return [op for op, args in ports.scene.journal if op in _BY_NAME and args.get("iface") == MAIN]


@STAGES
def test_the_lists_name_the_former_main_without_asking_the_host(tmp_path, retired):
    st, ports = _promoted(tmp_path, retired)
    got = {str(i.name): i for i in st.api.former()}
    old = got[MAIN]
    assert (old.role, old.port, old.declared, str(old.subnet)) == ("old", None, None, "10.8.1.0/24"), old
    assert st.api.iface(MAIN) == old
    assert [str(i.name) for i in st.api.ifaces()] == [str(i.name) for i in st.api.ifaces_strict()] == [MOVING]
    assert ports.scene.calls("iface.params"), "стенд: основной не читался"
    assert _asked(ports) == [], f"служба хоста спрошена по имени прежнего: {_asked(ports)}"


@STAGES
def test_params_occupied_and_put_refuse_the_former_main_without_asking_the_host(tmp_path, retired):
    st, ports = _promoted(tmp_path, retired)
    calls = {"params": lambda: st.api.params(MAIN),
             "occupied": lambda: st.api.occupied(MAIN),
             "put": lambda: st.api.put(MAIN, WgKey(key(9)), WgPriv(SERVER_PSK), Addr4("10.8.1.9"))}
    for what, call in calls.items():
        with pytest.raises(ApiError) as e:
            call()
        assert (e.value.name, e.value.data.get("why")) == ("failed", "no_iface"), what
    assert _asked(ports) == [], f"служба хоста спрошена по имени прежнего: {_asked(ports)}"


@STAGES
def test_drop_on_the_former_main_is_nothing_without_asking_the_host(tmp_path, retired):
    st, ports = _promoted(tmp_path, retired)
    assert st.api.drop(MAIN, WgKey(key(9))) is False
    assert _asked(ports) == [], f"снятие пира дошло до службы хоста: {_asked(ports)}"


@STAGES
def test_the_sweep_the_watch_and_the_names_skip_the_former_main(tmp_path, retired):
    st, ports = _promoted(tmp_path, retired)
    assert st.api.iface_names() == [MOVING]
    st.api.sweep()
    _make.watch(st, ports)
    assert [a["iface"] for a in ports.scene.calls("iface.conf_peers")] == [MOVING], "стенд: сверки не было"
    assert {a["iface"] for a in ports.scene.calls("iface.conf_wait")} == {MOVING}, "стенд: наблюдения не было"
    assert _asked(ports) == [], f"сверка или наблюдение спросили о прежнем: {_asked(ports)}"


def test_a_repeated_retire_without_the_config_passes_and_nothing_asks_the_host_by_name(tmp_path):
    """Удачное гашение уносит конфиг (`.conf.old`): повтор после перезапуска получает «конфига нет» — шаг пройден,
    строка стоит до снятия записей."""
    st, ports = _promoted(tmp_path, True)
    api = _make.rebuild(st, ports).api
    ports.scene.host.reset("iface.retire").refuse("iface.retire", "invalid", why="unknown")
    assert api.iface_retire(MAIN) is False
    assert {str(i.name): i.role for i in api.former()}[MAIN] == "old"
    assert api.iface_drop(MAIN) is True
    assert api.former() == [] and [str(i.name) for i in api.ifaces()] == [MOVING]
    assert _asked(ports) == [], f"служба хоста спрошена по имени прежнего: {_asked(ports)}"


def test_the_promotion_is_a_data_commit_of_peers(tmp_path):
    st, ports = _window(tmp_path)
    seen = []
    st.kernel.on_commit(seen.append)
    st.api.iface_promote(MOVING)
    assert [c for c in seen if c.kind == "data" and "peers" in c.owners], f"коммита финала у peers нет: {seen}"
