"""Разбор вывода `ss` и `systemctl show` для порта sshd: какой слушатель принимает IPv4 и какие
порты держит ssh.socket.

Цена ошибки: слушатель только на IPv6, принятый за IPv4, — смена порта «удалась», а вход по
IPv4 закрыт (человек теряет SSH-доступ); слушатель IPv4, принятый за только IPv6, — годная
смена откатывается; порт сокета с суффиксом интерфейса не узнан — порт «не узнать».
"""
from __future__ import annotations

import pytest

from awgbot.core.host.sshdtext import ipv4_of, listening_of, socket_ports_of, socket_up_of


def _ss(local: str) -> str:
    return f"LISTEN 0 4096 {local} 0.0.0.0:*\n"


@pytest.mark.parametrize("local, v4", [
    ("203.0.113.5:2222", True), ("0.0.0.0:2222", True), ("*:2222", True), ("127.0.0.53%lo:2222", True),
    ("[::]:2222", False), ("[2001:db8::1]:2222", False), ("[::ffff:192.0.2.1]:2222", False),
])
def test_an_ipv4_listener_is_told_from_an_ipv6_only_one(local, v4):
    assert ipv4_of(_ss(local)) is v4


def test_no_listener_is_not_ipv4():
    assert ipv4_of("") is False


def test_one_ipv4_listener_among_ipv6_ones_is_enough():
    assert ipv4_of(_ss("[::]:2222") + _ss("0.0.0.0:2222")) is True


def test_socket_ports_take_the_interface_suffix_off_the_port():
    held = 'LISTEN 0 4096 0.0.0.0:2222 0.0.0.0:* users:(("systemd",pid=1,fd=50))\n'
    assert socket_ports_of("Listen=0.0.0.0:2222%eth0 (Stream)\n", held) == [2222]


def test_a_real_sshd_among_several_holders_counts_even_when_the_first_is_not_real():
    line = 'LISTEN 0 128 0.0.0.0:2222 0.0.0.0:* users:(("sshd",pid=999,fd=3),("sshd",pid=812,fd=3))\n'
    assert listening_of(line, lambda pid: pid == 812) == [2222]
    assert listening_of(line, lambda pid: False) == []


@pytest.mark.parametrize("show, up", [
    ("ActiveState=active\nUnitFileState=disabled\n", True),
    ("ActiveState=inactive\nUnitFileState=enabled\n", True),
    ("ActiveState=inactive\nUnitFileState=static\n", True),
    ("ActiveState=inactive\nUnitFileState=disabled\n", False),
    ("ActiveState=failed\nUnitFileState=masked\n", False),
    ("", False),
])
def test_the_socket_is_up_when_running_or_enabled(show, up):
    assert socket_up_of(show) is up
