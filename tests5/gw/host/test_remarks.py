"""Замечания при запуске шлюза о линке и обвязке (`gw.host`): нет конфига линка, юнит обвязки не на автозапуске,
подсеть пользователей неизвестна, таблицы обвязки нет.

Цена ошибки: шлюз открыт пользователям туннеля (таблицы нет), а администратор не узнаёт, пока не заглянет в журнал;
после перезагрузки обвязка не встаёт; или наоборот — жалоба «обвязки нет» приходит после каждой перезагрузки, пока
юнит ещё выставляет таблицу, и на непрочитанном состоянии юнита, которое ничего не говорит.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.gw.host.remarks import RANKS
from awgbot.core.unit.model import UnitState

from ._make import Scene, host_stand


def _codes(tmp_path, scene: Scene) -> list[str]:
    st, _ = host_stand(tmp_path, scene)
    return [r.code for r in st.remarks()]


def _no_table(scene: Scene) -> Scene:
    scene.table = replace(scene.table, present=False)
    return scene


def _unit(scene: Scene, state: UnitState) -> Scene:
    scene.host.reset("unit.state").answer_with("unit.state", lambda name: state)
    return scene


def test_a_healthy_gateway_has_no_remarks(tmp_path):
    assert _codes(tmp_path, Scene()) == []


def test_a_gateway_never_connected_has_none(tmp_path):
    """До подключения нет ни линка, ни обвязки — так и должно быть; замечание дождалось бы подключения и пришло первым."""
    scene = Scene(link_text=None)
    assert _codes(tmp_path / "a", scene) != []
    scene.connected = False
    assert _codes(tmp_path / "b", scene) == []


def test_a_missing_link_conf_is_a_remark_with_the_link_interface(tmp_path):
    scene = Scene(link_text=None)
    scene.env = replace(scene.env, link_if="awglnk7")         # type: ignore[arg-type]
    st, _ = host_stand(tmp_path, scene)
    (got,) = st.remarks()
    assert (got.code, got.data) == ("no_link_conf", {"iface": "awglnk7"})


def test_an_unreadable_link_conf_is_not_a_missing_one(tmp_path):
    scene = Scene()
    scene.fail("link.gw_link_get", times=5)
    assert _codes(tmp_path, scene) == []


def test_without_the_unit_lines_the_link_interface_is_the_default(tmp_path):
    scene = Scene(link_text=None)
    scene.fail("link.gw_env", times=5)
    st, _ = host_stand(tmp_path, scene)
    (got,) = st.remarks()
    assert got.data == {"iface": "awglink"}


@pytest.mark.parametrize("state", [UnitState("active", "disabled", "success"),
                                   UnitState("active", "masked", "success"),
                                   UnitState("inactive", "", "success")], ids=["disabled", "masked", "no_unit"])
def test_a_guard_unit_off_autostart_is_a_remark(tmp_path, state):
    """Юнита нет — systemd отвечает `inactive` без слова о файле: как в прежнем выпуске, это «не включён»."""
    assert _codes(tmp_path, _unit(Scene(), state)) == ["guard_unit_off"]


@pytest.mark.parametrize("file_state", ["enabled", "static", "indirect", "enabled-runtime"])
def test_a_guard_unit_on_autostart_in_any_form_is_no_remark(tmp_path, file_state):
    assert _codes(tmp_path, Scene(unit_file=file_state)) == []


def test_an_unread_guard_unit_is_not_an_unit_off(tmp_path):
    """systemd промолчал — поля пусты: это «не узнать», не «выключен»."""
    assert _codes(tmp_path, _no_table(Scene(unit=""))) == []
    for i, state in enumerate([UnitState("", "disabled", "success"), UnitState("", "enabled", "exit-code")]):
        assert _codes(tmp_path / f"half{i}", _unit(_no_table(Scene()), state)) == [], state
    scene = _no_table(Scene())
    scene.fail("unit.state", times=5)
    assert _codes(tmp_path / "refused", scene) == []


def test_an_unknown_client_subnet_is_a_remark_and_unread_lines_are_not(tmp_path):
    scene = Scene()
    scene.env = replace(scene.env, client_subnet=None)
    assert _codes(tmp_path, scene) == ["no_client_subnet"]
    silent = Scene()
    silent.fail("link.gw_env", times=5)
    assert _codes(tmp_path / "refused", silent) == []


@pytest.mark.parametrize("state", [UnitState("failed", "enabled", "exit-code"),
                                   UnitState("inactive", "enabled", "exit-code"),
                                   UnitState("active", "enabled", "timeout"),
                                   UnitState("activating", "enabled", "exit-code")])
def test_no_table_after_a_failed_run_is_guard_failed(tmp_path, state):
    """`activating` без задания с итогом отказа — упавший прогон ждёт своего перезапуска (`Restart=on-failure`)."""
    assert _codes(tmp_path, _unit(_no_table(Scene()), state)) == ["guard_failed"]


@pytest.mark.parametrize("state", [UnitState("inactive", "enabled", "success"),
                                   UnitState("active", "masked", "success")])
def test_no_table_with_the_unit_not_running_is_guard_not_started(tmp_path, state):
    got = _codes(tmp_path, _unit(_no_table(Scene()), state))
    assert "guard_not_started" in got and "guard_failed" not in got


@pytest.mark.parametrize("state", [UnitState("activating", "enabled", "success"),
                                   UnitState("reloading", "enabled", "success"),
                                   UnitState("deactivating", "enabled", "exit-code"),
                                   UnitState("inactive", "enabled", "success", job=True),
                                   UnitState("activating", "enabled", "exit-code", job=True),
                                   UnitState("failed", "enabled", "exit-code", job=True)])
def test_no_table_while_the_unit_is_starting_is_silent(tmp_path, state):
    """После перезагрузки юнит ждёт аплинк и только потом ставит таблицу — жалоба была бы на каждой загрузке."""
    assert _codes(tmp_path, _unit(_no_table(Scene()), state)) == []


def test_no_table_with_the_unit_done_and_on_is_no_remark(tmp_path):
    assert _codes(tmp_path, _unit(_no_table(Scene()), UnitState("active", "enabled", "success"))) == []


def test_an_unread_table_is_not_an_absent_one(tmp_path):
    scene = _unit(Scene(), UnitState("failed", "enabled", "exit-code"))
    scene.fail("fw.gw_table", times=5)
    assert _codes(tmp_path, scene) == []


def test_all_remarks_go_in_the_order_of_the_release_before(tmp_path):
    scene = _unit(_no_table(Scene(link_text=None)), UnitState("inactive", "disabled", "success"))
    scene.env = replace(scene.env, client_subnet=None)
    st, _ = host_stand(tmp_path, scene)
    got = st.remarks()
    assert [r.code for r in got] == ["no_link_conf", "guard_unit_off", "no_client_subnet", "guard_not_started"]
    assert [r.rank for r in got] == sorted(r.rank for r in got) and len({r.rank for r in got}) == 4
    assert RANKS["guard_failed"] == RANKS["guard_not_started"]


@pytest.mark.parametrize("state", [UnitState("failed", "enabled", "exit-code"),
                                   UnitState("inactive", "enabled", "exit-code"),
                                   UnitState("active", "enabled", "timeout"),
                                   UnitState("activating", "enabled", "exit-code")])
def test_a_standing_table_after_a_failed_run_is_a_script_remark_without_a_missing_table(tmp_path, state):
    """Таблица при старте системы стоит из файла прошлого прогона — упавшая обвязка всё равно названа."""
    got = _codes(tmp_path, _unit(Scene(), state))
    assert got == ["guard_script_failed"], got
    assert RANKS["guard_script_failed"] == RANKS["guard_failed"]


@pytest.mark.parametrize("state", [UnitState("activating", "enabled", "success"),
                                   UnitState("activating", "enabled", "exit-code", job=True),
                                   UnitState("failed", "enabled", "exit-code", job=True)])
def test_a_standing_table_while_the_unit_starts_again_is_silent(tmp_path, state):
    assert _codes(tmp_path, _unit(Scene(), state)) == []
