"""Итог обвязки шлюза: кто держит порт 53 при отказе `lan_port53` (`link.gw_state.status_of`).

Цена ошибки: администратор видит «порт занят» без имени и адреса — не знает, что освобождать; или имя из файла итога
(строка `ss`, процесс назвал себя как угодно) уходит в текст без проверки формы.
"""
from __future__ import annotations

import pytest

from awgbot.core.link.gw_state import status_of

pytestmark = pytest.mark.unit

BASE = "GW_STATUS=confirmed\nLAN=1\nLAN_IF=eth0\nLAN_ADDR=192.0.2.2\n"


def test_the_holder_of_port_53_comes_with_its_name_and_address():
    st = status_of(BASE + "LAN_ERROR=lan_port53\nLAN_HOLDER=pihole-FTL\nLAN_HOLDER_ADDR=192.0.2.2\n", True)
    assert (st.lan_fail, st.lan_holder, st.lan_holder_addr) == ("lan_port53", "pihole-FTL", "192.0.2.2"), st


@pytest.mark.parametrize("name, addr, want", [("?", "192.0.2.2", ("", "192.0.2.2")),
                                              ("bad name<b>", "*", ("", "0.0.0.0")),
                                              ("x" * 33, "0.0.0.0", ("", "0.0.0.0")),
                                              ("named", "", ("named", None))])
def test_a_name_or_address_out_of_form_is_unknown(name, addr, want):
    st = status_of(BASE + f"LAN_ERROR=lan_port53\nLAN_HOLDER={name}\nLAN_HOLDER_ADDR={addr}\n", True)
    assert (st.lan_holder, st.lan_holder_addr) == want, st


def test_another_cause_or_no_lines_leave_the_holder_empty():
    st = status_of(BASE + "LAN_ERROR=dnsmasq_down\nLAN_HOLDER=named\nLAN_HOLDER_ADDR=192.0.2.2\n", True)
    assert (st.lan_holder, st.lan_holder_addr) == ("", None), st
    st = status_of(BASE + "LAN_ERROR=lan_port53\n", True)
    assert (st.lan_fail, st.lan_holder, st.lan_holder_addr) == ("lan_port53", "", None), st
