"""Запись DNS аварийным путём: «вручную» не пропускается, явный отказ провайдера — сразу, исход не известен — чтение
авторитетного ответа до срока провайдера, факт записи — не дольше `TARGET_WAIT_S`; отказ после смены записи несёт
`record_changed`. Время идёт подставными часами через шов паузы."""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.reserve.record.model import DnsApiError, DnsProbed
from awgbot.agent.reserve.take.proc.model import FACT_POLL_S, TARGET_WAIT_S

from ._make import DNS_MANUAL, OTHER, TARGET, before, code_data, make, shares_data


def _no_mark(rig) -> None:
    assert all(c["name"] != "tg_take" for c in rig.host.calls_of("guest_put")), \
        "отметка вебхука поставлена без факта записи"


@pytest.mark.parametrize("data", [code_data, shares_data], ids=["code", "quorum"])
def test_a_manual_record_on_the_emergency_path_is_dns_manual(tmp_path: Path, data) -> None:
    """Цена ошибки: при «вручную» процесс доходит до done — пользователи остаются на мёртвой основе (запись никто не
    сменил), а гость забирает её бота: VPN не работает, бот отвечает с резерва."""
    rig = make(tmp_path, dns_in_pkg=DNS_MANUAL)
    assert rig.run(data()) == 1
    fail = rig.fail()
    assert fail.fail == "dns_manual" and fail.record_changed is False, f"«вручную»: {fail!r}"
    assert rig.dns.calls_of("put") == [], "провайдер «вручную» всё-таки спрошен"
    _no_mark(rig)


@pytest.mark.parametrize(("fault", "code"), [("refused", "dns_provider"), ("token", "dns_provider"),
                                           ("no_zone", "dns_provider"), ("not_supported", "dns_manual")])
def test_an_explicit_provider_refusal_fails_at_once_without_waiting(tmp_path: Path, fault: str, code: str) -> None:
    """Цена ошибки: явный отказ провайдера ждёт факта до срока — открытие висит до 30 минут, хотя исход известен;
    либо срыв без кода `dns_provider` — администратор не знает, что менять токен; ответ «вручную» выдаётся за ошибку
    провайдера — администратор ищет беду в токене, когда автоматическая смена невозможна."""
    rig = make(tmp_path)
    rig.dns.reset("put").raises("put", DnsApiError(fault, "DUMMY provider said no"))  # type: ignore[arg-type]
    assert rig.run(code_data()) == 1
    fail = rig.fail()
    assert fail.fail == code and fail.record_changed is False, f"явный отказ провайдера: {fail!r}"
    assert rig.dns.calls_of("probe") == [], "явный отказ ждал факта записи"
    assert rig.slept == [], f"явный отказ ждал: {rig.slept}"
    _no_mark(rig)


def test_the_intent_is_said_before_the_provider_is_asked(tmp_path: Path) -> None:
    """Цена ошибки: процесс умирает внутри запроса к провайдеру, а агент не знает, что запись могла смениться, —
    снимает зону, и пользователи, уже идущие на резерв, теряют VPN."""
    rig = make(tmp_path)
    assert rig.run(code_data()) == 0
    assert before(rig.order(), "step:record_try", "dns:put"), f"намерение после запроса: {rig.order()}"


def test_an_unknown_outcome_waits_for_the_fact_and_a_found_record_is_record_set(tmp_path: Path) -> None:
    """Цена ошибки: провайдер не ответил (запись могла смениться) — процесс сразу срывается и агент снимает зону,
    хотя запись уже ведёт пользователей сюда; либо считает запись сменённой, не проверив."""
    rig = make(tmp_path, probe_addrs=(OTHER,))
    rig.dns.reset("put").raises("put", DnsApiError("silent"))
    seen = iter([(OTHER,), (OTHER,), (TARGET,)])
    rig.dns.reset("probe").answer_with("probe", lambda name, want: (
        rig.timeline.append(("dns", "probe")),
        DnsProbed(name=name, addrs=next(seen, (TARGET,)), ttl=60, at=rig.clock.moment()))[1])
    assert rig.run(code_data()) == 0, f"исход не известен, факт появился — не done: {rig.kinds()}"
    kinds = rig.kinds()
    assert "record_wait" in kinds, f"не сказано, что исход не известен: {kinds}"
    assert kinds.index("record_wait") < kinds.index("record_set"), f"запись сменена раньше ожидания: {kinds}"
    assert all(FACT_POLL_S[0] <= s <= FACT_POLL_S[1] for s in rig.slept[:2]), \
        f"чтение факта не в пределах сдвига {FACT_POLL_S}: {rig.slept}"


def test_an_unknown_outcome_without_the_record_until_the_provider_limit_is_record_timeout(tmp_path: Path) -> None:
    """Цена ошибки: процесс ждёт факта вечно или дольше срока провайдера — агент не получает итога, удержание не
    начинается; либо по сроку пишет «запись сменена», хотя её нет."""
    rig = make(tmp_path, probe_addrs=(OTHER,))
    rig.dns.reset("put").raises("put", DnsApiError("server_error"))
    rig.dns.reset("apply_s").answer("apply_s", 120)
    t0 = rig.clock.monotonic()
    assert rig.run(code_data()) == 1
    fail = rig.fail()
    assert fail.fail == "record_timeout", f"исход так и не известен: {fail!r}"
    assert fail.record_changed is False, "запись не подтвердилась, а сказано «сменена»"
    waited = rig.clock.monotonic() - t0
    assert 120 <= waited <= 120 + FACT_POLL_S[1], f"ждал не до срока провайдера: {waited} с"
    _no_mark(rig)


def test_a_probe_that_cannot_read_is_not_taken_for_an_absent_record(tmp_path: Path) -> None:
    """Цена ошибки: чтение авторитетного сервера не удалось («не узнать») и считается «записи нет» — но и не «есть»:
    процесс не вправе сказать `record_set` по непрочитанному ответу."""
    rig = make(tmp_path)
    rig.dns.reset("put").raises("put", DnsApiError("silent"))
    rig.dns.reset("apply_s").answer("apply_s", 60)
    rig.dns.reset("probe").answer_with("probe", lambda name, want: DnsProbed(
        name=name, addrs=(), ttl=0, at=rig.clock.moment(), fault="silent"))
    assert rig.run(code_data()) == 1
    assert "record_set" not in rig.kinds(), f"запись «сменена» по непрочитанному ответу: {rig.kinds()}"
    assert rig.fail().fail == "record_timeout"


def test_a_record_set_that_never_shows_at_the_authority_is_record_fact_with_the_record_changed(tmp_path: Path) -> None:
    """Цена ошибки: запись сменена провайдером, но не видна у авторитетного сервера за 30 минут — процесс не говорит
    `record_changed`, агент снимает зону, а часть пользователей уже идёт на резерв и теряет VPN."""
    rig = make(tmp_path, probe_addrs=(OTHER,))
    t0 = rig.clock.monotonic()
    assert rig.run(code_data()) == 1
    fail = rig.fail()
    assert fail.fail == "record_fact", f"факт так и не появился: {fail!r}"
    assert fail.record_changed is True, "после смены записи отказ без record_changed — агент снимет зону"
    waited = rig.clock.monotonic() - t0
    assert TARGET_WAIT_S <= waited <= TARGET_WAIT_S + FACT_POLL_S[1], f"ждал факта не до срока: {waited} с"
    _no_mark(rig)


def test_the_fact_is_read_for_this_record_and_this_server(tmp_path: Path) -> None:
    """Цена ошибки: факт читается не той записи или не того адреса — процесс принимает чужую запись за свою."""
    rig = make(tmp_path)
    assert rig.run(code_data()) == 0
    probes = rig.dns.calls_of("probe")
    assert probes and all(p["want"] == TARGET for p in probes), f"факт читается не этого сервера: {probes}"
    assert all(p["name"] == "vpn.example.org" for p in probes), f"факт читается не той записи: {probes}"
