"""Чтение выжимки обхода `conf_seen()`: то же, что будит сторожа канала, — штамп и отпечаток стоящего конфига линка и
порт канала из строк юнита последнего обхода, который их прочитал.

Цена ошибки: «не узнать» порта, прочитанное как «порт не назван», — сторож видит смену порта там, где строк юнита не
читали, и идёт к службе хоста; порт, потерянный обходом без строк юнита, — та же лишняя смена; штамп или отпечаток не
те, что в фактах такта, — сторож гасит живого клиента или не поднимает вернувшегося.
"""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.gw.host.model import ConfSeen, Env, Probe

from ._make import CHANNEL_PORT, host_stand, make_probe

PRINT = "a" * 16


def _env(port: int | None) -> Env:
    return Env(client_subnet=None, link_if=None, admin_ips=(), lan_mode=False, lan_subnets=(), peer_lan_nets=(),
               resolver=None, channel_port=port)  # type: ignore[arg-type]


def _observed(st, *, contract: str | None = "1", link_print: str | None = PRINT, port: int | None = CHANNEL_PORT,
              env: bool = True) -> None:
    """Такт так, как его ведёт монитор: живой обход (отметка замка применения на его начало), затем запись."""
    p: Probe = make_probe(st.clock)
    st.clock.shift(minutes=1)
    st.api.probe()
    st.api.observed(replace(p, plumbing=replace(p.plumbing, contract=contract, link_print=link_print),
                            env=_env(port) if env else None))


def test_before_the_first_tick_everything_is_unknown(tmp_path):
    st, _ = host_stand(tmp_path)
    assert st.api.conf_seen() == ConfSeen(contract=None, link_print=None, channel_port=None, port_read=False)


def test_a_tick_gives_the_stamp_the_print_and_the_port_of_the_walk(tmp_path):
    st, _ = host_stand(tmp_path)
    _observed(st)
    got = st.api.conf_seen()
    assert got == ConfSeen(contract="1", link_print=PRINT, channel_port=CHANNEL_PORT, port_read=True)
    plumbing = st.api.plumbing()
    assert (got.contract, got.link_print) == (plumbing.contract, plumbing.link_print)


def test_an_unnamed_port_is_read_and_not_unknown(tmp_path):
    st, _ = host_stand(tmp_path)
    _observed(st, port=None)
    got = st.api.conf_seen()
    assert got.port_read is True and got.channel_port is None


def test_a_walk_without_the_unit_lines_keeps_the_port_of_the_last_one(tmp_path):
    st, _ = host_stand(tmp_path)
    _observed(st)
    _observed(st, link_print="b" * 16, env=False)
    got = st.api.conf_seen()
    assert got.link_print == "b" * 16
    assert (got.channel_port, got.port_read) == (CHANNEL_PORT, True)


def test_a_walk_that_never_read_the_unit_lines_leaves_the_port_unknown(tmp_path):
    st, _ = host_stand(tmp_path)
    _observed(st, env=False)
    got = st.api.conf_seen()
    assert (got.contract, got.channel_port, got.port_read) == ("1", None, False)


def test_a_gone_link_config_reads_as_empty_and_not_unknown(tmp_path):
    st, _ = host_stand(tmp_path)
    _observed(st, contract="", link_print="")
    got = st.api.conf_seen()
    assert (got.contract, got.link_print) == ("", "")
