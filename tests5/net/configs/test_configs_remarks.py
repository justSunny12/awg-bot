"""Замечание при запуске `no_server_host`: адрес сервера для пользователей не задан.

Цена ошибки: сервер стартует молча и выдаёт конфиги устройств с пустым адресом — ни одно новое устройство
не подключается, а администратор узнаёт об этом от пользователей; или, наоборот, замечание висит при заданном
адресе и приучает его не читать.
"""
from __future__ import annotations

import pytest

from awgbot.agent.configs import build as configs_build

from . import _make


@pytest.mark.parametrize("host", [None, ""], ids=["absent", "empty"])
def test_an_unset_server_host_is_a_remark_and_the_module_keeps_working(tmp_path, host):
    st, _ = _make.configs_stand(tmp_path, host=host)
    got = [(r.code, r.rank, dict(r.data)) for r in st.remarks()]
    assert got == [(configs_build.NO_SERVER_HOST, configs_build.NO_SERVER_HOST_RANK, {})]
    assert st.api.server_host() == "", "модуль без адреса не отвечает — замечание стало отказом запуска"


def test_a_set_server_host_is_no_remark(tmp_path):
    st, _ = _make.configs_stand(tmp_path)
    assert st.api.server_host() == _make.HOST
    assert list(st.remarks()) == []


def test_the_remark_comes_before_the_other_modules_remarks():
    """Место строки — первым: без адреса не подключается ни одно устройство с новым конфигом."""
    from awgbot.agent.peers import remarks as peers_remarks
    assert configs_build.NO_SERVER_HOST_RANK < peers_remarks.AUTOSTART_OFF_RANK
