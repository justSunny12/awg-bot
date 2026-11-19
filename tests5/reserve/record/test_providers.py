"""Провайдеры записи через шов `Http`: Cloudflare, DigitalPlat, DuckDNS, DynDNS2 — запись, проверка прав, отказы
кодами, сроки наружу.

Цена ошибки: успех, принятый при отказе (DuckDNS и DynDNS2 отвечают 200 с текстом), — бот уверен, что пользователи
переехали, а запись прежняя; прокси Cloudflare, включённый правкой, — UDP пользователей не пройдёт, VPN ляжет у всех
при «успешной» смене; правка без `If-Match` у DigitalPlat садится поверх чужой, с повторяющимся ключом идемпотентности
— второй переезд провайдер считает повтором первого; зона короткого суффикса — бот меняет чужую запись; закодированные
логин и пароль DynDNS2 — badauth; вызов провайдера дольше бюджета — шаг переезда висит на сетевом таймауте; запрос
дольше своего срока — то же поштучно.
"""
from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import pytest

from awgbot.agent.reserve.record.model import PROVIDER_BUDGET_S, PROVIDER_TIMEOUT_S, DnsPut, DnsPutDone
from awgbot.common import dnsauth
from tests5.reserve.record import _make as M
from tests5.reserve.record._make import (DEEP, DP_NAME, DUCK_NAME, DYN_PASS, DYN_URL, DYN_USER, NAME, OWN, PEER,
                                         TOKEN)


def _put(rig, to: str = PEER, key: str = "k1") -> DnsPutDone:
    ev = rig.record.execute(DnsPut(to=to, why="out"), key)      # type: ignore[arg-type]
    assert isinstance(ev.body, DnsPutDone), ev
    return ev.body


def _q(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query)


def _all_requests_within_the_timeout(rig) -> None:
    assert rig.http.calls, "к провайдеру не ходили"
    for c in rig.http.calls:
        assert 0 < c.timeout <= PROVIDER_TIMEOUT_S, f"запрос {c.method} {c.url} со сроком {c.timeout} с"


# ── Cloudflare ───────────────────────────────────────────────────────────────
@pytest.fixture
def cf(rig):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    return rig


def test_cloudflare_changes_the_a_record_without_proxy_and_keeps_its_ttl(cf):
    assert _put(cf).outcome == "ok"
    (write,) = [c for c in cf.http.calls if c.method != "GET"]
    assert write.url.endswith("/zones/Z1/dns_records/R1")
    body = write.json()
    assert body["content"] == PEER
    assert body.get("proxied") is False, "прокси Cloudflare не выключен: UDP пользователей не пройдёт"
    assert body.get("ttl", 120) == 120, "TTL записи тронут правкой"
    assert all(c.headers.get("Authorization") == f"Bearer {TOKEN}" for c in cf.http.calls)
    _all_requests_within_the_timeout(cf)


def test_cloudflare_finds_the_zone_by_shortening_the_name(cf):
    _put(cf)
    zones = [c.url for c in cf.http.calls if "/zones?name=" in c.url]
    assert any("name=example.org" in u for u in zones), zones


@pytest.mark.parametrize("route, fault", [
    (("GET", "/zones?name=example.org", (200, json.dumps({"success": True, "result": []}))), "no_zone"),
    (("GET", "/zones/Z1/dns_records", (200, json.dumps({"success": True, "result": []}))), "no_record"),
    (("GET", "/zones/Z1/dns_records", (200, json.dumps({"success": True, "result": [
        {"id": "R1", "type": "A", "name": NAME, "content": OWN, "ttl": 120},
        {"id": "R2", "type": "A", "name": NAME, "content": M.FOREIGN, "ttl": 120}]}))), "many_records"),
], ids=["no-zone", "no-record", "many-records"])
def test_cloudflare_names_what_is_missing(cf, route, fault):
    cf.http.route(*route)
    done = _put(cf)
    assert (done.outcome, done.fault) == ("refused", fault), done
    assert not [c for c in cf.http.calls if c.method != "GET"], "правка ушла при неполной зоне"


@pytest.mark.parametrize("resp", [(200, json.dumps(["ok"])), (500, "null"), (200, json.dumps({"success": False}))],
                         ids=["json-list", "json-null", "success-false-200"])
def test_cloudflare_answers_out_of_shape_are_not_success(cf, resp):
    cf.http.route(None, "/zones/Z1/dns_records/R1", resp)
    assert _put(cf).outcome != "ok", "ответ не по форме принят за успех"


def test_cloudflare_check_reads_with_the_token(cf):
    got = cf.record.check()
    assert got.ok is True, got
    assert not [c for c in cf.http.calls if c.method != "GET"], "проверка Cloudflare правила запись"


# ── DigitalPlat ──────────────────────────────────────────────────────────────
@pytest.fixture
def dp(rig):
    rig.host[0] = DP_NAME
    rig.net.a[DP_NAME] = [(OWN, 60)]
    rig.configure("digitalplat", TOKEN)
    M.dp_routes(rig.http)
    return rig


def test_digitalplat_changes_the_record_of_the_longest_domain_with_etag_and_a_fresh_key(dp):
    assert _put(dp, PEER, key="k1").outcome == "ok"
    assert _put(dp, OWN, key="k2").outcome == "ok"
    writes = [c for c in dp.http.calls if c.method != "GET"]
    assert len(writes) == 2 and all(c.url.endswith("/domains/example.dpdns.org/dns/records/R7") for c in writes)
    assert [c.json()["value"] for c in writes] == [PEER, OWN]
    assert not any("/domains/dpdns.org/" in c.url for c in dp.http.calls), "читана зона короткого суффикса"
    assert all(c.headers.get("If-Match") == "W/\"e1\"" for c in writes), "правка без If-Match садится поверх чужой"
    keys = [c.headers.get("Idempotency-Key") for c in writes]
    assert all(keys) and keys[0] != keys[1], f"ключ идемпотентности пуст или повторяется: {keys}"
    _all_requests_within_the_timeout(dp)


@pytest.mark.parametrize("route, outcome, fault", [
    (("GET", "/domains", M.dp_error(401, "Invalid API key")), "refused", "refused"),
    ((None, "/domains/example.dpdns.org/dns/records/R7", M.dp_error(409, "Record was modified")), "refused",
     "refused"),
    (("GET", "/domains/example.dpdns.org/dns/records", M.dp_records()), "refused", "no_record"),
    (("GET", "/domains/example.dpdns.org/dns/records", M.dp_records(M.DP_A, dict(M.DP_A, id="R8", value=M.FOREIGN))),
     "refused", "many_records"),
    (("GET", "/domains", (200, json.dumps({"success": True, "data": [{"domain": "other.dpdns.org"}]}))), "refused",
     "no_zone"),
    ((None, "/domains/example.dpdns.org/dns/records/R7", M.dp_error(503, "busy")), "unknown", "server_error"),
    ((None, "/domains/example.dpdns.org/dns/records/R7", (200, "<html>maintenance</html>")), "unknown", "garbled"),
], ids=["401", "409-etag", "no-record", "many-records", "no-domain", "503", "html"])
def test_digitalplat_outcomes_by_code(dp, route, outcome, fault):
    dp.http.route(*route)
    done = _put(dp)
    assert (done.outcome, done.fault) == (outcome, fault), done


def test_digitalplat_ignores_other_record_types_of_the_name(dp):
    txt = {"id": "T1", "type": "TXT", "name": "vpn", "value": "DUMMY"}
    dp.http.route("GET", "/domains/example.dpdns.org/dns/records", M.dp_records(txt, M.DP_A))
    assert _put(dp).outcome == "ok", "запись другого типа с тем же именем сочтена второй A"


def test_digitalplat_check_reads_through_the_api(dp):
    got = dp.record.check()
    assert got.ok is True, got
    assert not [c for c in dp.http.calls if c.method != "GET"]


# ── DuckDNS ──────────────────────────────────────────────────────────────────
@pytest.fixture
def duck(rig):
    rig.host[0] = DUCK_NAME
    rig.net.a[DUCK_NAME] = [(OWN, 60)]
    rig.configure("duckdns", TOKEN)
    rig.http.route("GET", "duckdns.org/update", (200, "OK"))
    return rig


def test_duckdns_ok_is_success(duck):
    assert _put(duck).outcome == "ok"
    (call,) = duck.http.calls
    q = _q(call.url)
    assert (q.get("domains"), q.get("ip"), q.get("token")) == (["myvpn"], [PEER], [TOKEN]), call.url
    _all_requests_within_the_timeout(duck)


@pytest.mark.parametrize("resp, outcome", [((200, "KO"), "refused"), ((401, "KO"), "refused"),
                                           ((500, ""), "unknown"), ((200, ""), "unknown")],
                         ids=["KO", "401", "500", "empty"])
def test_duckdns_anything_but_ok_is_not_success(duck, resp, outcome):
    duck.http.route("GET", "duckdns.org/update", resp)
    assert _put(duck).outcome == outcome


def test_duckdns_refuses_a_name_outside_its_zone_without_a_request(duck):
    duck.host[0] = NAME
    done = _put(duck)
    assert done.outcome == "refused", done
    assert duck.http.calls == []


def test_duckdns_check_writes_the_current_value(duck):
    """Проверка DuckDNS — запись того же значения: адрес из авторитетного сервера, не чей-то ещё."""
    got = duck.record.check()
    assert got.ok is True, got
    (call,) = duck.http.calls
    assert _q(call.url).get("ip") == [OWN], call.url


def test_duckdns_check_refusal_is_at_the_provider(duck):
    duck.http.route("GET", "duckdns.org/update", (200, "KO"))
    got = duck.record.check()
    assert (got.ok, got.at, got.fault) == (False, "provider", "refused"), got


# ── DynDNS2 ──────────────────────────────────────────────────────────────────
@pytest.fixture
def dyn(rig):
    rig.configure("dyndns2", DYN_URL)
    rig.http.route("GET", "/nic/update", (200, f"good {PEER}"))
    return rig


@pytest.mark.parametrize("answer", [f"good {PEER}", f"nochg {PEER}", "good"])
def test_dyndns2_good_and_nochg_are_success_with_basic_auth(dyn, answer):
    dyn.http.route("GET", "/nic/update", (200, answer))
    assert _put(dyn).outcome == "ok"
    (call,) = dyn.http.calls
    parts = urlsplit(call.url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "dyn.example.org:8443", "/nic/update"), call.url
    assert (_q(call.url).get("hostname"), _q(call.url).get("myip")) == ([NAME], [PEER]), call.url
    assert call.auth == (DYN_USER, DYN_PASS), "DynDNS2 — логин и пароль запросом basic auth"
    assert DYN_PASS not in call.url, "пароль в адресе запроса"
    _all_requests_within_the_timeout(dyn)


def test_dyndns2_sends_the_decoded_login_and_password(rig):
    rig.configure("dyndns2", "https://user%40mail.example.org:DUMMY%40p%2Fw%23rd@dyn.example.org/nic/update")
    rig.http.route("GET", "/nic/update", (200, f"good {PEER}"))
    assert _put(rig).outcome == "ok"
    (call,) = rig.http.calls
    assert call.auth == ("user@mail.example.org", "DUMMY@p/w#rd"), "провайдеру ушли закодированные логин и пароль"
    assert call.url.startswith("https://dyn.example.org/nic/update?"), call.url


@pytest.mark.parametrize("resp, outcome, fault", [
    ((200, "badauth"), "refused", "refused"), ((200, "nohost"), "refused", "refused"),
    ((200, "abuse"), "refused", "refused"), ((200, "notfqdn"), "refused", "refused"),
    ((401, ""), "refused", "refused"),
    ((200, "911"), "unknown", "server_error"), ((200, "dnserr"), "unknown", "server_error"),
    ((502, ""), "unknown", "server_error"), ((200, "goodbye"), "unknown", "garbled"),
], ids=["badauth", "nohost", "abuse", "notfqdn", "401", "911", "dnserr", "502", "garbled"])
def test_dyndns2_answers_by_code(dyn, resp, outcome, fault):
    dyn.http.route("GET", "/nic/update", resp)
    done = _put(dyn)
    assert (done.outcome, done.fault) == (outcome, fault), done


def test_dyndns2_check_writes_the_current_value(dyn):
    dyn.http.route("GET", "/nic/update", (200, f"nochg {OWN}"))
    got = dyn.record.check()
    assert got.ok is True, got
    (call,) = dyn.http.calls
    assert _q(call.url).get("myip") == [OWN], call.url


def test_dyndns2_outcome_carries_no_password(dyn):
    dyn.http.route("GET", "/nic/update", (200, f"badauth {DYN_USER}:{DYN_PASS}"))
    ev = dyn.record.execute(DnsPut(to=PEER, why="out"), "k1")   # type: ignore[arg-type]
    got = dyn.record.check()
    assert DYN_PASS not in repr(ev) and DYN_PASS not in repr(got) and DYN_PASS not in repr(dyn.record.facts()), \
        "пароль DynDNS2 в исходе или итоге проверки"


# ── сроки наружу ─────────────────────────────────────────────────────────────
def test_a_slow_provider_call_ends_within_the_budget(rig):
    """Каждый запрос отвечает за весь свой срок: вызов Cloudflare (поиск зоны, запись, правка) не дольше бюджета."""
    rig.host[0] = DEEP
    rig.net.a[DEEP] = [(OWN, 60)]
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http, DEEP)
    rig.http.cost = "timeout"
    start = rig.clock.monotonic()
    done = _put(rig)
    spent = rig.clock.monotonic() - start
    assert spent <= PROVIDER_BUDGET_S, f"вызов провайдера шёл {spent} с при бюджете {PROVIDER_BUDGET_S} с"
    assert done.outcome in ("ok", "unknown"), "срок вышел — исход не известен, а не явный отказ"
    _all_requests_within_the_timeout(rig)


def test_requests_carry_the_request_timeout(rig):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    _put(rig)
    rig.record.check()
    _all_requests_within_the_timeout(rig)


def test_duckdns_a_name_outside_its_zone_is_no_zone(duck):
    duck.host[0] = NAME
    assert (_put(duck).outcome, _put(duck, key="k2").fault) == ("refused", "no_zone")


@pytest.mark.parametrize("provider", ["duckdns", "dyndns2"])
def test_a_check_reading_the_zone_server_fits_the_call_budget_with_its_write(rig, provider):
    """DuckDNS и DynDNS2 проверяют записью нынешнего значения: чтение у авторитетного сервера и запись — один вызов
    провайдера, и запись получает только остаток его срока."""
    if provider == "duckdns":
        rig.host[0] = DUCK_NAME
        rig.net.a[DUCK_NAME] = [(OWN, 60)]
        rig.configure("duckdns", TOKEN)
        rig.http.route("GET", "duckdns.org/update", (200, "OK"))
    else:
        rig.configure("dyndns2", DYN_URL)
        rig.http.route("GET", "/nic/update", (200, f"nochg {OWN}"))
    real_ask = rig.net.ask

    def slow(server: str, packet: bytes, timeout: float) -> bytes:
        rig.advance(timeout)                             # каждый запрос DNS съедает свой срок целиком
        return real_ask(server, packet, timeout)
    rig.net.ask = slow                                   # type: ignore[method-assign]
    rig.http.cost = "timeout"
    start = rig.clock.monotonic()
    rig.record.check()
    spent = rig.clock.monotonic() - start
    # своё чтение проверки у авторитетного сервера — не дольше общего срока похода, вызов провайдера — бюджета
    assert spent <= dnsauth.BUDGET_S + PROVIDER_BUDGET_S, f"проверка шла {spent} с"
    (write,) = rig.http.calls
    assert write.timeout < PROVIDER_TIMEOUT_S, "запись после чтения получила полный срок запроса сверх бюджета вызова"
