"""Прежний основной после финала переезда живёт в `peers.former`, а не в перечне интерфейсов: повтор финала у
резолвера находит его там и снимает адрес его подсети; адрес администратора в его подсети, пока строка стоит,
не годится.

Цена ошибки: адрес резолвера на погашенном интерфейсе не снимается никогда — переезд не доводится; резолвер
администратора встаёт на адрес в подсети, где ещё есть записи устройств.
"""
from __future__ import annotations

import pytest

from awgbot.agent.peers.model import Iface
from awgbot.agent.resolver import model as resolver_model
from awgbot.core.model import Ran
from tests5.kit import FakeHost

from . import _make
from ._make import MAIN, MOVING, OWN, TWIN

NEW = Iface(name=MOVING, role="main", subnet="10.8.2.0/24", port=51821, declared=None)
OLD = Iface(name=MAIN, role="old", subnet="10.8.1.0/24", port=None, declared=None)
ROW = pytest.mark.parametrize("listed", [True, False], ids=["row_stands", "row_dropped"])


def _after_final(tmp_path, *, former: list[Iface], settings: dict[str, object] | None = None):
    host = FakeHost().answer("dns.users_state", _make.users_dns(listen=(OWN, TWIN)))
    host.answer("dns.admin_state", _make.admin_dns())
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    _make.started(host, "dns.users_listen_drop")
    _make.job_done(host, "removed")
    st = _make.resolver_stand(tmp_path, host=host, settings=settings)
    st.peers.reset("ifaces").answer("ifaces", [NEW])
    st.peers.reset("former").answer("former", former)
    return st, host


@ROW
def test_a_repeated_promote_finds_the_former_main_only_in_former(tmp_path, listed):
    st, host = _after_final(tmp_path, former=[OLD] if listed else [])
    assert st.api.moving_promote(MAIN) is None
    dropped = host.calls_of("dns.users_listen_drop")
    assert dropped == ([{"addr": OWN}] if listed else []), dropped


@ROW
def test_the_admin_address_in_the_subnet_of_the_former_main_is_refused_while_its_row_stands(tmp_path, listed):
    st, _ = _after_final(tmp_path, former=[OLD] if listed else [],
                         settings={resolver_model.ADMIN_DNS.key: "10.8.1.53"})
    want = resolver_model.ADMIN_DEFAULT if listed else "10.8.1.53"
    assert st.api.admin_addr() == want
