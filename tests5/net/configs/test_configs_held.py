"""Конфиг переданного держателю устройства профиля администратора — без резолвера администратора и сетей шлюзов.

Цена ошибки: друг, которому администратор передал устройство, получает резолвер администратора и пространство
локальных сетей шлюзов.
"""
from __future__ import annotations

from . import _make
from ._make import ADMIN_DNS

SPLIT = {"app.client_config.allowed_ips": "10.8.1.0/24, 192.168.1.0/24"}


def test_a_held_device_of_the_admin_gets_what_everyone_gets(tmp_path):
    ports = _make.Ports().device(_make.secret(holder=7))
    st, _ = _make.configs_stand(tmp_path, ports=ports, admin_profile=2, settings=SPLIT)
    c = st.api.of_device(5).conf
    assert _make.lines(c, "DNS") == ["1.1.1.1, 1.0.0.1"], "держателю выдан резолвер администратора"
    assert _make.lines(c, "AllowedIPs") == ["10.8.1.0/24, 192.168.1.0/24"], "держателю выдано пространство шлюзов"
    assert ADMIN_DNS not in c
