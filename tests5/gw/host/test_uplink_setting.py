"""Явный аплинк — настройка `app.gateway.uplink_interface`: задан — сильнее всех правил определения аплинка.

Цена ошибки: шлюз, где аплинк задан явно, итог прогона скрипта его не назвал, а интерфейсов AWG несколько, остаётся
«без аплинка» — бот шлюза без пути к Telegram и транзакция аплинка «интерфейс не найден»; имя не по форме, принятое в
файл, уходит аргументом команд службы хоста.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.host.model import UPLINK_INTERFACE
from awgbot.proto.errors import ApiError

from ._make import UPLINK_IF, Scene, host_stand, uplink_conf

NAMED = "awg9"
KEY = UPLINK_INTERFACE.key


def _named(tmp_path, scene: Scene | None = None):
    return host_stand(tmp_path, scene, settings={KEY: NAMED})


def test_the_setting_beats_the_uplink_named_by_the_script(tmp_path):
    st, _ = _named(tmp_path)
    assert st.api.probe().uplink.iface == NAMED


def test_without_the_setting_the_script_decides_as_before(tmp_path):
    st, _ = host_stand(tmp_path)
    assert st.api.probe().uplink.iface == UPLINK_IF


def test_the_setting_finds_the_uplink_when_nothing_else_can(tmp_path):
    """Итог прогона без имени аплинка, интерфейс аплинка не найти перебором — а настройка его называет."""
    scene = Scene()
    scene.uplink = None                                   # итог прогона без имени, в ядре аплинка нет
    st, _ = _named(tmp_path, scene)
    assert st.api.probe().uplink.iface == NAMED


def test_the_uplink_transaction_goes_on_the_named_interface(tmp_path):
    st, scene = _named(tmp_path)
    st.api.uplink_put(uplink_conf())
    assert scene.calls("link.gw_uplink_begin")[0]["uplink_if"] == NAMED


def test_the_live_uplink_peer_takes_the_setting_without_reading_the_interfaces(tmp_path):
    st, scene = _named(tmp_path)
    got = st.api.uplink_peer()
    assert got is not None and got.iface == NAMED
    assert "iface.names" not in scene.ops() and "link.gw_state" not in scene.ops()


def test_the_owner_check_takes_an_interface_name_or_nothing(tmp_path):
    st, _ = host_stand(tmp_path)
    check = st.built.setting_checks[KEY]
    assert check("awg0") == "awg0" and check(" wg-up.1 ") == "wg-up.1" and check("") == ""


@pytest.mark.parametrize("word", ["bad name", "-awg0", "awg0;reboot", "a" * 16])
def test_the_owner_check_refuses_a_name_not_of_the_interface_form(tmp_path, word):
    st, _ = host_stand(tmp_path)
    with pytest.raises(ApiError) as e:
        st.built.setting_checks[KEY](word)
    assert (e.value.name, e.value.data.get("why")) == ("invalid", "uplink_interface")
