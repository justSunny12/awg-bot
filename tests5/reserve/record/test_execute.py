"""Исполнитель действий автомата `record`: смена записи, проба у авторитетного сервера, резолв своего адреса.

Цена ошибки: явный отказ провайдера принят за «исход не известен» — переезд ждёт факта до срока провайдера впустую;
неизвестный исход принят за отказ — шаг срывается при уже сменённой записи; повтор действия по тому же ключу после
перезапуска меняет запись второй раз (у DigitalPlat — новый ключ идемпотентности: вторая правка поверх); проба,
решившая «записи нет» при молчащем сервере, — ложная тревога надзора; токен в теле исхода — утечка в журнал
переходов.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.record.model import (EV_OWN_IP, EV_PROBE, EV_PUT, DnsProbe, DnsProbed, DnsPut, DnsPutDone,
                                               OwnIp, OwnIpGot)
from awgbot.proto.types import SYS_TEXT_MAX
from tests5.reserve.record import _make as M
from tests5.reserve.record._make import FOREIGN, NAME, NEW, OWN, PEER, TOKEN


def _put(rig, to: str = PEER, why: str = "out", key: str = "record:ep1:1:0") -> Event:
    return rig.record.execute(DnsPut(to=to, why=why), key)       # type: ignore[arg-type]


def _done(ev: Event) -> DnsPutDone:
    assert ev.kind == EV_PUT, ev
    assert isinstance(ev.body, DnsPutDone), ev
    return ev.body


# ── DnsPut ───────────────────────────────────────────────────────────────────
def test_an_accepted_change_is_ok_with_the_target_and_the_step(rig):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    done = _done(_put(rig, PEER, "back"))
    assert (done.to, done.why, done.outcome, done.fault) == (PEER, "back", "ok", None), done
    (write,) = [c for c in rig.http.calls if c.method != "GET"]
    assert write.json().get("content") == PEER


@pytest.mark.parametrize("resp, fault", [
    (M.cf_error(401, "Invalid API Token"), "refused"),
    (M.cf_error(403, "Authentication error"), "refused"),
], ids=["401", "403"])
def test_an_explicit_refusal_is_refused_with_its_code(rig, resp, fault):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http).route(None, "/zones/Z1/dns_records/R1", resp)
    done = _done(_put(rig))
    assert (done.outcome, done.fault) == ("refused", fault), done


@pytest.mark.parametrize("resp, faults", [
    (M.cf_error(408, "Request Timeout"), {"server_error"}),
    (M.cf_error(500, "Internal error"), {"server_error"}),
    ((502, "<html>Bad gateway</html>"), {"server_error", "garbled"}),
    ((200, "<html>maintenance</html>"), {"garbled"}),
    (M.silent(), {"silent"}),
], ids=["408", "500", "502-html", "200-html", "silent"])
def test_an_unclear_answer_is_unknown_with_the_provider_deadline(rig, resp, faults):
    """Провайдер мог правку принять: факт ждут у авторитетного сервера до его срока."""
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http).route(None, "/zones/Z1/dns_records/R1", resp)
    done = _done(_put(rig))
    assert done.outcome == "unknown" and done.fault in faults, done
    assert done.apply_s > 0, "исход не известен без срока ожидания факта"


def test_the_manual_provider_refuses_without_a_request(rig):
    done = _done(_put(rig))
    assert (done.outcome, done.fault) == ("refused", "not_supported"), done
    assert rig.http.calls == []


def test_without_a_token_the_change_is_refused_without_a_request(rig):
    rig.configure("cloudflare")
    done = _done(_put(rig))
    assert (done.outcome, done.fault) == ("refused", "token"), done
    assert rig.http.calls == []


def test_the_same_key_changes_the_record_once(rig):
    """Повтор действия по ключу (перезапуск посреди исполнения) — тот же исход без второй правки."""
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    first = _put(rig, key="record:ep1:3:0")
    second = _put(rig, key="record:ep1:3:0")
    assert first == second
    assert len([c for c in rig.http.calls if c.method != "GET"]) == 1, "запись сменена дважды по одному ключу"


def test_another_key_changes_the_record_again(rig):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    _put(rig, PEER, key="record:ep1:3:0")
    _put(rig, OWN, "rollback", key="record:ep1:4:0")
    contents = [c.json().get("content") for c in rig.http.calls if c.method != "GET"]
    assert contents == [PEER, OWN]


def test_the_outcome_carries_no_secret(rig):
    """Ответ провайдера повторил токен: ни в исходе, ни в тексте системы его нет."""
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http).route(None, "/zones/Z1/dns_records/R1", M.cf_error(403, f"bad token {TOKEN}"))
    ev = _put(rig)
    assert TOKEN not in repr(ev), "токен в исходе действия"


def test_a_long_provider_answer_is_cut_in_the_outcome(rig):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http).route(None, "/zones/Z1/dns_records/R1", M.cf_error(403, "DUMMY" * 400))
    done = _done(_put(rig))
    assert len(done.detail) <= SYS_TEXT_MAX, f"текст системы не обрезан: {len(done.detail)} знаков"


# ── DnsProbe ─────────────────────────────────────────────────────────────────
def test_a_probe_reads_the_authoritative_server(rig):
    rig.net.a[NAME] = [(PEER, 300), (FOREIGN, 120)]
    ev = rig.record.execute(DnsProbe(want=PEER), "record:ep1:5:0")
    assert ev.kind == EV_PROBE and isinstance(ev.body, DnsProbed), ev
    body = ev.body
    assert (body.name, body.addrs, body.ttl, body.fault) == (NAME, tuple(sorted((PEER, FOREIGN))), 120, None), body
    assert body.at, "у пробы нет момента"
    assert rig.http.calls == [], "проба ходила к провайдеру"
    assert rig.net.a_reads >= 1


def test_a_probe_without_records_is_an_empty_answer_not_a_fault(rig):
    rig.net.a.pop(NAME)
    body = rig.record.execute(DnsProbe(want=PEER), "k1").body
    assert (body.addrs, body.ttl, body.fault) == ((), 0, None), body


def test_an_unreadable_probe_is_a_fault_not_an_absent_record(rig):
    """«Не узнать» — код, а не пустая запись: иначе надзор говорит «записи нет»."""
    rig.net.silent = True
    body = rig.record.execute(DnsProbe(), "k1").body
    assert isinstance(body, DnsProbed)
    assert (body.addrs, body.fault) == ((), "server_silent"), body


def test_probes_by_different_keys_read_again(rig):
    rig.record.execute(DnsProbe(want=PEER), "k1")
    reads = rig.net.a_reads
    rig.net.a[NAME] = [(PEER, 60)]
    body = rig.record.execute(DnsProbe(want=PEER), "k2").body
    assert rig.net.a_reads > reads and body.addrs == (PEER,), "вторая проба не читала сервер заново"


# ── OwnIp ────────────────────────────────────────────────────────────────────
def test_own_ip_resolves_the_own_host(rig):
    rig.system[NAME] = [NEW]
    ev = rig.record.execute(OwnIp(), "k1")
    assert ev == Event(EV_OWN_IP, OwnIpGot(host=NAME, ip=NEW)), ev       # type: ignore[arg-type]


def test_own_ip_of_an_address_is_the_address(rig):
    rig.address_host(NEW)
    ev = rig.record.execute(OwnIp(), "k1")
    assert ev == Event(EV_OWN_IP, OwnIpGot(host=NEW, ip=NEW)), ev        # type: ignore[arg-type]
    assert rig.resolve.calls == []


def test_an_unresolved_own_ip_is_none_not_absent(rig):
    rig.system.pop(NAME)
    ev = rig.record.execute(OwnIp(), "k1")
    assert ev == Event(EV_OWN_IP, OwnIpGot(host=NAME, ip=None)), ev      # type: ignore[arg-type]
