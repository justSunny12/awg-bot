"""«🧪 Проверить»: запись у авторитетного сервера зоны, затем права у провайдера; итог сохраняется.

Цена ошибки: проверка, прошедшая по кэшу резолвера, — администратор верит, что запись правится, а она другая; отказ
провайдера показан как «запись не прочитана» (или наоборот) — человек чинит не то; «не прочиталось» показано как
«записи нет»; проверка без имени ходит в сеть с пустым именем; проверка посреди шага записи у DuckDNS и DynDNS2 —
это запись прежнего адреса, она уводит пользователей назад посреди переезда; токен в тексте итога — утечка.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.acts.model import DnsCheck
from awgbot.agent.reserve.record.model import TTL_WARN_S, RecordRefused
from tests5.reserve.record import _make as M
from tests5.reserve.record._make import FOREIGN, NAME, OWN, TOKEN


def _no_network(rig) -> None:
    assert rig.http.calls == [], "проверка ходила к провайдеру"
    assert rig.net.asked == [], "проверка ходила к серверам имён"


def test_without_a_name_the_check_fails_without_the_network(rig):
    rig.configure("cloudflare", TOKEN).address_host(OWN)
    got = rig.record.check()
    assert isinstance(got, DnsCheck) and got.ok is False
    _no_network(rig)
    assert rig.resolve.calls == [], "проверка без имени звала резолвер"


def test_manual_reads_the_authoritative_server_only(rig):
    got = rig.record.check()
    assert got == DnsCheck(ok=True, at="", fault=None, detail=got.detail), got
    assert rig.net.a_reads >= 1, "запись читана не у авторитетного сервера"
    assert rig.http.calls == [], "«вручную» ходила к провайдеру"


def test_the_check_result_with_addresses_and_ttl_is_kept(rig):
    rig.net.a[NAME] = [(OWN, 240)]
    rig.record.check()
    checked = rig.record.facts().checked
    assert checked is not None, "итог проверки не сохранён"
    assert (checked.ok, checked.where, checked.fault, checked.addrs, checked.ttl) == (True, "", None, (OWN,), 240)
    assert checked.at, "у итога нет момента"


def test_the_kept_check_survives_a_restart(rig):
    rig.record.check()
    rig.rebuilt()
    checked = rig.record.facts().checked
    assert checked is not None and checked.ok is True and checked.addrs == (OWN,)


@pytest.mark.parametrize("break_it, fault", [
    (lambda net: setattr(net, "silent", True), "server_silent"),
    (lambda net: net.cname.add(NAME), "cname"),
    (lambda net: net.zones.clear(), "no_ns"),
    (lambda net: setattr(net, "no_resolvers", True), "no_resolver"),
], ids=["silent", "cname", "no-zone", "no-resolver"])
def test_an_unreadable_record_fails_at_the_authoritative_server_with_its_code(rig, break_it, fault):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    break_it(rig.net)
    got = rig.record.check()
    assert (got.ok, got.at, got.fault) == (False, "authoritative", fault), got
    checked = rig.record.facts().checked
    assert checked is not None and (checked.ok, checked.where, checked.fault) == (False, "authoritative", fault)
    assert checked.addrs == (), "не прочитанная запись показана адресами"


def test_after_the_authoritative_server_the_provider_checks_the_token(rig):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    got = rig.record.check()
    assert (got.ok, got.at, got.fault) == (True, "", None), got
    assert rig.net.a_reads >= 1 and rig.http.calls, "проверка не прошла обе стороны"
    assert all(c.headers.get("Authorization") == f"Bearer {TOKEN}" for c in rig.http.calls)


def test_a_provider_refusal_fails_at_the_provider_and_keeps_the_record_addresses(rig):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    for needle in ("/user/tokens/verify", "/zones?name=", "/zones/Z1/dns_records"):
        rig.http.route("GET", needle, M.cf_error(403, "Authentication error"))
    got = rig.record.check()
    assert (got.ok, got.at, got.fault) == (False, "provider", "refused"), got
    checked = rig.record.facts().checked
    assert checked is not None and (checked.where, checked.addrs) == ("provider", (OWN,)), checked


def test_a_silent_provider_is_not_a_refusal(rig):
    rig.configure("cloudflare", TOKEN)
    rig.http.route("GET", "/", M.silent())
    got = rig.record.check()
    assert (got.ok, got.at, got.fault) == (False, "provider", "silent"), got


def test_without_a_token_the_provider_check_fails_on_the_token_without_a_request(rig):
    rig.configure("cloudflare")
    got = rig.record.check()
    assert (got.ok, got.at, got.fault) == (False, "provider", "token"), got
    assert rig.http.calls == [], "проверка без токена ходила к провайдеру"


def test_a_provider_record_that_is_not_ipv4_is_named(rig):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http, content="2001:db8::5")
    got = rig.record.check()
    assert (got.ok, got.fault) == (False, "not_ipv4"), got


def test_the_check_text_carries_no_token(rig):
    """Ответ провайдера повторил токен: в тексте итога и сохранённом итоге его нет."""
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    for needle in ("/user/tokens/verify", "/zones?name=", "/zones/Z1/dns_records"):
        rig.http.route("GET", needle, M.cf_error(403, f"Invalid token {TOKEN}"))
    got = rig.record.check()
    assert got.ok is False
    assert TOKEN not in repr(got) and TOKEN not in repr(rig.record.facts()), "токен в тексте итога"


def test_the_check_is_refused_in_the_middle_of_a_record_step_and_touches_nothing(rig):
    rig.configure("duckdns", TOKEN)
    rig.host[0] = M.DUCK_NAME
    rig.net.a[M.DUCK_NAME] = [(OWN, 60)]
    rig.http.route("GET", "duckdns.org/update", (200, "OK"))
    rig.enter_step()
    with pytest.raises(RecordRefused) as e:
        rig.record.check()
    assert e.value.why == "busy"
    _no_network(rig)
    assert rig.record.facts().checked is None


def test_a_second_check_replaces_the_first(rig):
    rig.record.check()
    rig.net.a[NAME] = [(FOREIGN, 60)]
    rig.advance(60)
    rig.record.check()
    checked = rig.record.facts().checked
    assert checked is not None and checked.addrs == (FOREIGN,), "показан итог прежней проверки"


# ── запись у авторитетного сервера не в порядке — кодом ──────────────────────
def _kept(rig):
    checked = rig.record.facts().checked
    assert checked is not None, "итог проверки не сохранён"
    return checked


def test_no_record_at_the_authoritative_server_is_named(rig):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    rig.net.a.pop(NAME)
    got = rig.record.check()
    assert (got.ok, got.at, got.fault) == (False, "authoritative", "no_record"), got
    assert (_kept(rig).ok, _kept(rig).where, _kept(rig).fault) == (False, "authoritative", "no_record")
    assert rig.http.calls == [], "записи нет, а проверка пошла к провайдеру"


def test_several_a_records_are_named_with_their_addresses_kept(rig):
    """Вторая A-запись уводит часть пользователей мимо: проверка не зеленеет, адреса — в итоге для экрана."""
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    rig.net.a[NAME] = [(OWN, 60), (FOREIGN, 60)]
    got = rig.record.check()
    assert (got.ok, got.at, got.fault) == (False, "authoritative", "many_records"), got
    kept = _kept(rig)
    assert (kept.ok, kept.fault, kept.addrs) == (False, "many_records", tuple(sorted((OWN, FOREIGN)))), kept


@pytest.mark.parametrize("ttl, fault", [(TTL_WARN_S, None), (TTL_WARN_S + 1, "ttl_high")], ids=["at-limit", "above"])
def test_a_ttl_above_the_limit_is_named(rig, ttl, fault):
    rig.net.a[NAME] = [(OWN, ttl)]
    got = rig.record.check()
    assert (got.ok, got.fault) == (fault is None, fault), got
    assert (_kept(rig).fault, _kept(rig).ttl) == (fault, ttl)


def test_several_records_are_said_before_a_high_ttl(rig):
    rig.net.a[NAME] = [(OWN, TTL_WARN_S + 60), (FOREIGN, TTL_WARN_S + 60)]
    assert rig.record.check().fault == "many_records"


def test_a_provider_refusal_is_said_before_several_records(rig):
    """Токен не правит запись — это чинить первым: с двумя записями бот всё равно ничего не сменит."""
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    for needle in ("/user/tokens/verify", "/zones?name=", "/zones/Z1/dns_records"):
        rig.http.route("GET", needle, M.cf_error(403, "Authentication error"))
    rig.net.a[NAME] = [(OWN, 60), (FOREIGN, 60)]
    got = rig.record.check()
    assert (got.at, got.fault) == ("provider", "refused"), got


# ── итог не ложится поверх новой настройки ───────────────────────────────────
def test_a_check_result_is_not_kept_when_the_setting_changed_meanwhile(rig):
    """Токен сменили, пока проверка шла к провайдеру: итог прежнего токена не показывается как итог нового."""
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    zone = rig.http.routes[[r[1] for r in rig.http.routes].index("/zones?name=example.org")][2]

    def meanwhile(url: str, body: bytes | None) -> tuple[int, str]:
        rig.record.token_put("DUMMY-other-token")
        return zone                                      # type: ignore[return-value]
    rig.http.route("GET", "/zones?name=example.org", meanwhile)
    rig.record.check()
    assert rig.record.facts().checked is None, "итог проверки прежнего токена записан поверх нового"
    env = rig.record.envelope()
    assert env is not None and env.token == "DUMMY-other-token"
