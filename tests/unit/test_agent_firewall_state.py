"""Модуль файервола агента отдаёт всё, что печатает команда терминала: подсети
туннеля, порты AWG, прочие открытые порты, устройства администратора и при
выключенном фильтре, их набор в ядре, срок кончившейся пробы; прочие порты
пишет своей операцией.

Цена ошибки: устройства администратора, пропавшие из ответа при выключенном
фильтре, — человек не видит, кому из туннеля откроется вход, когда он фильтр
включит; набор в ядре, прочитанный при отказе службы хоста как «пусто», —
ложное «расхождение»; срок пробы не тот — подтверждение после давней пробы
отказывает (или после недавней — молча проходит); прочие порты, записанные
через постановку таблицы, — оборванная идущая проба.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.access.policy import ADMINS, POLICY
from awgbot.agent.firewall import model as m
from awgbot.agent.firewall.ops import Refused
from awgbot.core.fw.model import SetLive
from awgbot.proto.errors import ApiError
from tests.fwstand import T0, Stand

pytestmark = pytest.mark.unit

A = "203.0.113.7"


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "fw.db")
    yield stand
    stand.close()


def _on(st: Stand, *allow: str) -> None:
    st.settings.list, st.settings.on = list(allow), True
    assert st.fw.sync() == "applied"


# ── state ────────────────────────────────────────────────────────────────────

def test_state_tells_the_tunnel_nets_the_awg_ports_and_the_other_ports(st):
    st.src.awg_ports = [51820, 51821]
    st.src.zone_link_ports = [51900]
    st.settings.tcp, st.settings.udp = [8443], [53, 5353]
    got = st.fw.state()
    assert got.tunnel_nets4 == ["10.8.1.0/24"]
    assert got.udp_ports == [51820, 51821, 51900], "порты линков шлюзов основы — тоже входящие порты AWG"
    assert (got.open_tcp, got.open_udp) == ([8443], [53, 5353])


@pytest.mark.parametrize("on", [False, True], ids=["filter-off", "filter-on"])
def test_the_admin_devices_are_told_with_the_filter_off_too(st, on):
    st.src.admin = ["10.8.1.3", "10.8.1.2", "10.8.1.2", "fd00::2"]
    if on:
        _on(st, A)
    got = st.fw.state()
    assert got.admins == ["10.8.1.2", "10.8.1.3"], "как их берёт таблица: IPv4, без повторов, по порядку адресов"
    assert got.admin_addrs == (got.admins if on else []), "в таблице — только с фильтром"


def test_the_admin_set_in_the_kernel_is_read_only_when_the_table_stands(st):
    got = st.fw.state()
    assert got.present is False and got.admins_live is None
    assert "host_set" not in st.core.calls, "таблицы нет — набор не спрашивают"
    _on(st, A)
    st.src.admin = ["10.8.1.9", "10.8.1.2"]
    assert st.fw.state().admins_live == ["10.8.1.2"], "в ядре — то, что стоит, а не то, что встанет"


def test_a_missing_admin_set_is_none_not_empty(st, monkeypatch):
    _on(st, A)
    monkeypatch.setattr(st.core, "host_set", lambda name: SetLive(present=False))
    assert st.fw.state().admins_live is None


def test_a_refused_admin_set_is_a_refusal_not_an_empty_set(st):
    _on(st, A)
    st.core.refuse["host_set"] = Refused("unavailable", "", "", "host_set")
    with pytest.raises(ApiError) as e:
        st.fw.state()
    assert e.value.name == "unavailable"
    assert (e.value.data["via"], e.value.data["op"]) == ("core", "host_set")


def test_the_admin_set_is_asked_by_its_name(st, monkeypatch):
    _on(st, A)
    asked: list[str] = []
    real = st.core.host_set
    monkeypatch.setattr(st.core, "host_set", lambda name: asked.append(name) or real(name))
    st.fw.state()
    assert asked == [m.ADMIN_SET]


def test_the_admin_set_name_is_the_host_services():
    from awgbot.core.fw.host import parts
    assert m.ADMIN_SET == parts.SET_TUNNEL_ADMIN


# ── preview ──────────────────────────────────────────────────────────────────

def test_preview_tells_the_port_the_admin_devices_the_nets_and_the_awg_ports(st):
    st.src.zone_link_ports = [51900]
    on = st.fw.preview([A], True)
    assert (on.ssh_port, on.admin_addrs, on.tunnel_nets4, on.udp_ports) == (2222, ["10.8.1.2"], ["10.8.1.0/24"],
                                                                             [51820, 51900])
    assert st.fw.preview([A], False).admin_addrs == [], "без фильтра устройства в таблицу не идут"


# ── срок кончившейся пробы ───────────────────────────────────────────────────

def test_an_ended_trial_carries_its_term(st):
    trial = st.fw.trial_start([A], 60)
    st.tick(10)
    rb = st.fw.rollback(trial.id)
    assert rb.end.until == trial.until == st.clock.moment(T0 + timedelta(seconds=60)), \
        "снятая раньше срока несёт свой срок"
    assert st.fw.last().until == trial.until


def test_an_expired_trial_carries_its_term(st):
    trial = st.fw.trial_start([A], 60)
    st.tick(61)
    ends = st.fw.tick()
    assert [e.until for e in ends] == [trial.until]


# ── прочие порты ─────────────────────────────────────────────────────────────

def test_the_other_ports_are_written_as_named(st):
    st.fw.open_ports_put([8443, 8443, 0, 70000], [])
    assert st.settings.puts[-1] == {"allow": None, "enabled": None, "open_tcp": [8443, 8443, 0, 70000],
                                    "open_udp": []}, "что из них порт, решает сборка таблицы"


def test_writing_the_other_ports_puts_no_table_and_leaves_a_trial_running(st):
    _on(st, A)
    trial = st.fw.trial_start([A, "198.51.100.9"], 60)
    calls = list(st.core.calls)
    st.fw.open_ports_put([8443], [53])
    assert st.core.calls == calls, "таблицу по ним ставит наблюдатель настроек, а не модуль"
    assert st.fw.trial() is not None and st.fw.trial().id == trial.id


def test_the_other_ports_are_for_the_administrator_and_the_terminal():
    from awgbot.agent import serve
    rule = POLICY["firewall.open_ports_put"]
    assert rule.roles == ADMINS and not rule.via and not rule.anyone and not rule.unclaimed
    assert "firewall.open_ports_put" in serve.TERMINAL_ACTS["firewall"]
