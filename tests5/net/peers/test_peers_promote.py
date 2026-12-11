"""Финал переезда у владельца интерфейсов: роли и имена у записей — одной транзакцией базы, настройки основного —
после коммита (имя последним), шаг старта дописывает оборванное; гашение интерфейса без конфига.

Цена ошибки: прежний основной остаётся «окном» — следующий переезд рождает на нём двойников; запись устройства
молча меняет интерфейс; обрыв записи настроек оставляет хост с основным, которого настройка не знает, а строка,
снятая стартом, отдаёт основной прежнему; копия, положенная на другой хост, повторяет гашение без конца.
"""
from __future__ import annotations

import pytest

from awgbot.agent.peers import model as peers_model
from awgbot.agent.peers.store import Store
from awgbot.core.iface.model import Defined
from awgbot.core.job.model import Job, Started
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError

from . import _make
from ._make import MAIN, MOVING

KEYS = (peers_model.SUBNET_PREFIX.key, peers_model.SUBNET_CIDR.key, peers_model.SERVER_PORT.key,
        peers_model.AWG_INTERFACE.key)


def _window(tmp_path, **kw):
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), _make.moving_box(), **kw)
    host = ports.scene.host
    host.answer("iface.define", Started(job="0123456789abcdef"))
    host.answer("job.wait", Job(id="0123456789abcdef", kind="ifdefine", ran=Ran(end="ok", how="created")))
    host.answer("iface.define_result", Defined(created=True, port=51821))
    st.api.iface_define(MOVING, "10.8.2", 51821)
    return st, ports


def _roles(api) -> list[tuple[str, str]]:
    return [(str(i.name), i.role) for i in api.ifaces() + api.former()]


def _rows(st) -> list[tuple[str, str]]:
    with st.kernel.snapshot():
        return [(r.name, r.role) for r in Store(st.kernel).rows()]


def _puts(st) -> list[str]:
    return [k for k, _ in st.conf.puts if k in KEYS]


def _failing_name(st, monkeypatch):
    real = st.conf.put

    def put(decl, value):
        if decl.key == peers_model.AWG_INTERFACE.key:
            raise OSError("DUMMY")
        real(decl, value)
    monkeypatch.setattr(st.conf, "put", put)
    return real


def _restart(st, ports):
    for step in _make.rebuild(st, ports).starts:
        step.run()


def test_after_the_promotion_the_roles_are_main_and_old_and_no_window(tmp_path):
    st, ports = _window(tmp_path)
    st.api.iface_promote(MOVING)
    assert _roles(st.api) == [(MOVING, "main"), (MAIN, "old")], "прежний основной остался окном переезда"
    assert ports.scene.calls("devices.iface_promoted") == [{"old": MAIN, "new": MOVING}]


def test_the_records_are_renamed_in_the_same_transaction_and_before_the_settings(tmp_path):
    st, ports = _window(tmp_path)
    seen: list[object] = []

    def promoted(old, new):
        seen.append((_rows(st), list(_puts(st))))
        return 2
    ports.devices.reset("iface_promoted").answer_with("iface_promoted", promoted)
    st.api.iface_promote(MOVING)
    assert [(sorted(r), p) for r, p in seen] == [([(MAIN, "old"), (MOVING, "main")], [])], "имена у записей правлены не в транзакции ролей " \
        "или после записи настроек"
    assert _puts(st) == list(KEYS), "настройки основного записаны не тем порядком (имя — последним)"


def test_a_refused_rename_leaves_the_roles_and_the_settings_as_they_were(tmp_path):
    st, ports = _window(tmp_path)

    def promoted(old, new):
        raise RuntimeError("DUMMY")
    ports.devices.reset("iface_promoted").answer_with("iface_promoted", promoted)
    with pytest.raises(RuntimeError):
        st.api.iface_promote(MOVING)
    assert _roles(st.api) == [(MAIN, "main"), (MOVING, "moving")], "роли сменились без имён у записей"
    assert _puts(st) == [] and st.conf.get(peers_model.AWG_INTERFACE) == MAIN


def test_a_refused_settings_write_does_not_undo_the_promotion(tmp_path, monkeypatch):
    st, ports = _window(tmp_path)
    _failing_name(st, monkeypatch)
    st.api.iface_promote(MOVING)
    assert _roles(st.api) == [(MOVING, "main"), (MAIN, "old")]
    assert st.conf.get(peers_model.AWG_INTERFACE) == MAIN


def test_settle_keeps_the_row_until_the_name_setting_has_caught_up(tmp_path, monkeypatch):
    st, ports = _window(tmp_path)
    real = _failing_name(st, monkeypatch)
    st.api.iface_promote(MOVING)
    monkeypatch.setattr(st.conf, "put", real)
    st.conf.puts.clear()
    _restart(st, ports)
    assert _puts(st) == list(KEYS), "старт не дописал настройки основного"
    assert st.conf.get(peers_model.AWG_INTERFACE) == MOVING and st.conf.get(peers_model.SERVER_PORT) == 51821
    assert (MOVING, "main") in _rows(st), "старт снял строку, которую настройка ещё не догнала"
    _restart(st, ports)
    assert _rows(st) == [(MAIN, "old")], "строка, которую настройка догнала, не снята"
    assert _roles(rebuilt := _make.rebuild(st, ports).api) == [(MOVING, "main"), (MAIN, "old")], rebuilt


def test_settle_drops_a_row_the_settings_have_caught_up_with(tmp_path):
    st, ports = _window(tmp_path)
    st.api.iface_promote(MOVING)
    st.conf.puts.clear()
    _restart(st, ports)
    assert _rows(st) == [(MAIN, "old")] and _puts(st) == []


def test_settle_with_the_port_unread_writes_nothing_and_keeps_the_row(tmp_path, monkeypatch):
    st, ports = _window(tmp_path)
    real = _failing_name(st, monkeypatch)
    st.api.iface_promote(MOVING)
    monkeypatch.setattr(st.conf, "put", real)
    st.conf.puts.clear()
    ports.scene.refuse("iface.params", "failed", "read")
    _restart(st, ports)
    assert _puts(st) == [] and (MOVING, "main") in _rows(st)


def test_the_main_named_by_its_row_does_not_take_the_subnet_of_the_former(tmp_path, monkeypatch):
    """Настройки не догнали строку, а адреса нового не прочитаны: подсеть — по префиксу строки, а не из
    настройки подсети прежнего основного."""
    st, ports = _window(tmp_path, settings={peers_model.SUBNET_CIDR.key: "10.8.1.0/24",
                                            peers_model.SUBNET_PREFIX.key: "10.8.1"})

    def put(decl, value):
        raise OSError("DUMMY")
    monkeypatch.setattr(st.conf, "put", put)
    st.api.iface_promote(MOVING)
    ports.scene.refuse("iface.addrs", "failed", "read")
    got = {str(i.name): str(i.subnet) for i in st.api.ifaces() + st.api.former()}
    assert got == {MOVING: "10.8.2.0/24", MAIN: "10.8.1.0/24"}, got


def test_retire_of_an_interface_without_its_config_drops_the_row(tmp_path):
    st, ports = _window(tmp_path)
    ports.scene.host.refuse("iface.retire", "invalid", why="unknown")
    assert st.api.iface_retire(MOVING) is False
    assert _rows(st) == [] and [str(i.name) for i in st.api.ifaces()] == [MAIN]


def test_retire_refused_otherwise_keeps_the_row(tmp_path):
    st, ports = _window(tmp_path)
    ports.scene.host.refuse("iface.retire", "failed", why="exit")
    with pytest.raises(Exception) as e:
        st.api.iface_retire(MOVING)
    assert not isinstance(e.value, ApiError) or e.value.name != "failed" or e.value.data.get("why") != "main"
    assert _rows(st) == [(MOVING, "moving")], "строка снята при отказе гашения"


def test_retire_takes_the_former_main_after_the_promotion(tmp_path):
    st, ports = _window(tmp_path)
    st.api.iface_promote(MOVING)
    _restart(st, ports)
    ports.scene.host.answer("iface.retire", True)
    assert st.api.iface_retire(MAIN) is True
    assert st.api.iface_drop(MAIN) is True
    assert _rows(st) == [] and _roles(st.api) == [(MOVING, "main")]


def test_retire_of_the_former_main_keeps_its_row_until_drop(tmp_path):
    st, ports = _window(tmp_path)
    st.api.iface_promote(MOVING)
    _restart(st, ports)
    ports.scene.host.answer("iface.retire", True)
    assert st.api.iface_retire(MAIN) is True
    assert _rows(st) == [(MAIN, "old")], "строка прежнего снята до снятия записей на нём"
    assert st.api.iface_drop(MAIN) is True and _rows(st) == [] and st.api.iface_drop(MAIN) is False


def test_retire_refused_invalid_for_another_reason_keeps_the_row(tmp_path):
    st, ports = _window(tmp_path)
    ports.scene.host.refuse("iface.retire", "invalid", why="name")
    with pytest.raises(Exception):
        st.api.iface_retire(MOVING)
    assert _rows(st) == [(MOVING, "moving")]


def test_the_settings_network_covering_the_prefix_is_kept_as_the_main_subnet(tmp_path):
    st, ports = _make.peers_stand(tmp_path, settings={peers_model.SUBNET_CIDR.key: "10.8.0.0/16",
                                                      peers_model.SUBNET_PREFIX.key: "10.8.1"})
    ports.scene.refuse("iface.addrs", "failed", "read")
    assert [str(i.subnet) for i in st.api.ifaces()] == ["10.8.0.0/16"]
