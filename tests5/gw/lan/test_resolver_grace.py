"""Льгота после запуска своего резолвера шлюза: юнит простого типа systemd считает запущенным раньше, чем dnsmasq
займёт адреса, — первые `RESOLVER_GRACE_S` секунд адрес, который не держит никто, — ожидание, а не отказ.

Цена ошибки: после каждого перезапуска резолвера панель красная до следующего такта без слова в уведомлении; льгота
без срока или при «не узнать» прячет живую беду; льгота, гасящая чужого держателя, прячет занятый порт 53.
"""
from __future__ import annotations

import pytest

from types import SimpleNamespace

from awgbot.agent.gw.lan import status
from awgbot.agent.gw.mon import rule
from awgbot.bot.handlers.gateway import panel
from awgbot.core.dns.model import RESOLVER_GRACE_S
from awgbot.core.lan.model import Listener, ResolverBind

from ._make import LAN_ADDR, check, lan_stand, probe


def _resolver(tmp_path, up_s, own=(), foreign=()):
    st, scene, _ = lan_stand(tmp_path)
    scene.resolver_own, scene.foreign, scene.resolver_up_s = own, foreign, up_s
    _, checks = st.api.observe(probe())
    return check(checks, "resolver")


def test_the_grace_is_thirty_seconds():
    assert RESOLVER_GRACE_S == 30


@pytest.mark.parametrize("own", [(), ("127.0.0.1",)])
def test_a_fresh_unit_holding_nothing_yet_is_waiting_not_a_problem(tmp_path, own):
    got = _resolver(tmp_path, 5, own)
    assert got.ok is None and got.note is not None and got.note.code == "pending", got
    assert rule.problems([got]) == 0 and not panel._problem(got), got


@pytest.mark.parametrize("up_s", [RESOLVER_GRACE_S, 31, None])
def test_after_the_grace_or_unknown_time_a_free_address_is_missing(tmp_path, up_s):
    got = _resolver(tmp_path, up_s)
    assert got.ok is False and got.note is not None and got.note.code == "missing", got


def test_after_the_grace_a_free_gateway_address_is_missing(tmp_path):
    got = _resolver(tmp_path, 31, ("127.0.0.1",))
    assert got.ok is False and got.note.code == "missing" and got.note.names == (LAN_ADDR,), got


@pytest.mark.parametrize("own, at", [((), LAN_ADDR), (("127.0.0.1",), LAN_ADDR), ((), "127.0.0.1"),
                                     ((), "0.0.0.0")])
def test_a_foreign_holder_inside_the_grace_fails_at_once(tmp_path, own, at):
    got = _resolver(tmp_path, 5, own, (Listener(addr=at, proc="pihole-FTL"),))  # type: ignore[arg-type]
    assert got.ok is False and got.note.code == "failed" and "pihole-FTL" in got.note.names, got


def test_a_stopped_unit_has_no_grace(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.resolver, scene.resolver_up_s = "inactive", 5
    _, checks = st.api.observe(probe())
    got = check(checks, "resolver")
    assert got.ok is False and got.note.code == "down", got


def test_inside_the_grace_a_free_loopback_waits_though_the_gateway_address_is_held(tmp_path):
    got = _resolver(tmp_path, 5, (LAN_ADDR,))
    assert got.ok is None and got.note.code == "pending" and got.note.names == ("127.0.0.1",), got


def test_inside_the_grace_a_free_loopback_waits_with_nothing_named():
    """Локальная сеть ничем не названа — держать нечего, кроме 127.0.0.1; он ещё свободен — ожидание, не «работает»."""
    bind = ResolverBind(active=True, own=(), foreign=(), up_s=5)                    # type: ignore[arg-type]
    ctx = SimpleNamespace(host=SimpleNamespace(resolver=lambda: bind))
    ok, note, running = status._resolver(ctx, (), None, None, False)                 # type: ignore[arg-type]
    assert (ok, note.code, note.names, running) == (None, "pending", ("127.0.0.1",), True), note
