"""Несостоявшийся переезд по отказу приёмника — обе стороны возвращаются к «пользователи
дома, резерв свободен» без рук, и отказ виден на самом приёмнике.

Основа (outbound_move.reserve_down_in): `down` резерва на передаче бота — поллинг
остановлен (`release`, rsv_poll = away), будить его сразу; резерв (inbound_go):
процесс открытия не запустился, а хранилище гостя уже смонтировано — снять;
отказ `go_req` — строка журнала и уведомление администратору резерва без звука
теми же словами, что ушли основе, не чаще раза в час на ту же причину.

Цена ошибки: основа дома, а бот молчит до перепроверки поллинга (минуты) —
пользователи без бота после неудачной попытки; на резерве остаётся смонтированное
хранилище гостя; администратор резерва не знает, что второй сервер пытался
перевести к нему пользователей и почему ему отказано; поток одинаковых отказов
по кворуму засыпает чат.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.domain.services.reserve import compat
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_move import notices, sent
from tests.integration import test_reserve_hosting as _hosting

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
host = _hosting.host                      # резерв: пакет основы принят, зона и процессы подставные
REAL_ZONE_WHY = compat.zone_why                # настоящая — до подмены общей фикстурой (conftest)


# ── основа: down резерва ─────────────────────────────────────────────────────
@pytest.mark.parametrize("step", ["release", "released"])
def test_down_while_the_bot_is_handed_over_wakes_the_poll(mv, step):
    svc = mv.svc
    rm.to_step(svc, step)
    if step == "released":
        svc.reserve_set_poll("away", why="released")
    acts = svc.reserve_down_in("реплика не положена боту основы")
    assert svc.reserve_out() == "home", acts
    assert ("wake_poll",) in acts, "дома, а поллинг стоит — бот молчит до перепроверки"
    assert "back" not in sent(acts), "резерв зону снял сам — back ему не нужен"
    failed = [e for e in rm.told(svc) if e.kind == ev.evt_reserveSwitch_move_failed]
    assert any("реплика не положена боту основы" in e.fields["reason"] for e in failed), [e.name for e in failed]


@pytest.mark.parametrize("step", ["eph", "up", "record"])
def test_down_before_the_bot_is_handed_over_leaves_the_poll_alone(mv, step):
    svc = mv.svc
    rm.to_step(svc, step)
    acts = svc.reserve_down_in("порт занят")
    assert svc.reserve_out() == "home" and ("wake_poll",) not in acts, acts


def test_a_late_down_after_the_move_failed_is_noise(mv):
    svc = mv.svc
    rm.to_step(svc, "released")
    svc.reserve_down_in("x")
    assert svc.reserve_down_in("x") == []


# ── резерв: отказ запуска ────────────────────────────────────────────────────
def test_a_failed_launch_unmounts_the_store_it_mounted(host):
    host.spawn.popen_error = OSError("нет python")
    why = host.svc.reserve_go_req_in(7, "button")
    assert "нет python" in why
    assert host.zone.events[:1] == ["store"] and "wipe" in host.zone.names(), host.zone.calls
    assert host.svc.reserve_in() == "idle"


def test_a_failed_launch_that_cannot_unmount_still_frees_the_zone(host, caplog):
    host.spawn.popen_error = OSError("нет python")
    host.zone.fail_on["wipe"] = "занято"
    with caplog.at_level(logging.WARNING):
        assert "нет python" in host.svc.reserve_go_req_in(7, "button")
    assert host.svc.reserve_in() == "idle"
    assert any("хранилище гостя после отказа запуска не снято: занято" in r.getMessage() for r in caplog.records)


def test_a_refusal_before_the_launch_touches_no_zone(host):
    assert "а не 99" in host.svc.reserve_go_req_in(99, "button")
    assert host.zone.events == [] and host.zone.calls == [] and host.svc.reserve_in() == "idle"


def test_the_reserve_is_free_again_and_a_new_attempt_launches(host):
    host.spawn.popen_error = OSError("нет python")
    assert host.svc.reserve_go_req_in(7, "button")
    host.spawn.popen_error = None
    assert host.svc.reserve_go_req_in(7, "button") == "" and host.svc.reserve_in() == "taking"


# ── резерв: отказ виден на нём самом ─────────────────────────────────────────
def _refused(svc, acts) -> list:
    """Отказ приёма — событием очереди (забирается этим взглядом); прежним путём его нет."""
    assert notices(acts) == [], eventkit.names(notices(acts))
    return [e for e in eventkit.take(svc) if e.kind == ev.evt_reserveSwitch_hosting_refused]


def test_a_refusal_is_told_to_the_reserve_admin_silently_in_the_same_words(mv, caplog):
    svc = mv.svc
    with caplog.at_level(logging.WARNING):
        acts = svc.reserve_refused_here("у серверов разные линии совместимости")
    (told,) = _refused(svc, acts)
    assert (told.role, told.urgency) == ("admin", "silent"), (told.role, told.urgency)
    assert told.fields == {"peer": "Beta", "reason": "у серверов разные линии совместимости"}, told.fields
    assert rm.shown(told) == \
        "Сервер «Beta» пытался перевести сюда своих пользователей — отказано: у серверов разные линии совместимости"
    assert any("пытался перевести сюда своих пользователей — отказано: у серверов разные линии совместимости"
               in r.getMessage() for r in caplog.records)


def test_the_same_reason_within_an_hour_is_only_a_journal_line(mv, caplog):
    svc = mv.svc
    assert _refused(svc, svc.reserve_refused_here("зона занята"))
    mv.clock.advance(3599)
    with caplog.at_level(logging.WARNING):
        assert not _refused(svc, svc.reserve_refused_here("зона занята")), \
            "повтор той же причины в течение часа — без уведомления"
    assert any("отказано: зона занята" in r.getMessage() for r in caplog.records), "строка журнала — каждый раз"
    assert _refused(svc, svc.reserve_refused_here("готовность выключена")), "другая причина — уведомление"
    mv.clock.advance(2)
    assert _refused(svc, svc.reserve_refused_here("зона занята")), "через час — снова"


def test_the_reason_is_escaped_in_the_notice(mv):
    (told,) = _refused(mv.svc, mv.svc.reserve_refused_here("<b>x</b> & y"))
    assert rm.shown(told).endswith("отказано: &lt;b&gt;x&lt;/b&gt; &amp; y")


async def test_a_refused_go_req_sends_down_and_tells_the_admin_here(mv, monkeypatch):
    """`go_req`, которому этот сервер отказал: второму — `down` с причиной, своему
    администратору — уведомление с той же причиной."""
    from awgbot.runtime.pairlink import inbound
    from tests.integration.test_reserve_actions import _Handler, _sess
    lines, ran = [], []

    async def send_line(sess, kind, body=None):
        lines.append((kind, body))

    async def actions(self, acts):
        ran.extend(acts)
    monkeypatch.setattr(inbound, "send_line", send_line)
    monkeypatch.setattr(_Handler, "_actions", actions)
    await _Handler(mv.svc)._in_go_req(_sess(), {"gen": 99, "kind": "button"})
    (kind, body), = lines
    assert kind == "down" and "99" in body["reason"]
    assert notices(ran) == [], eventkit.names(notices(ran))
    (told,) = eventkit.take(mv.svc)
    assert told.kind == ev.evt_reserveSwitch_hosting_refused and told.urgency == "silent"
    assert told.fields["reason"] == body["reason"], (told.fields, body)
    lines.clear(), ran.clear()
    monkeypatch.setattr(mv.svc, "reserve_go_req_in", lambda *a: "")
    await _Handler(mv.svc)._in_go_req(_sess(), {"gen": 7, "kind": "button"})
    assert lines == [] and ran == [] and eventkit.queued(mv.svc) == [], "принятый go_req — ни down, ни уведомления"


# ── резерв: памяти на гостя не хватает ───────────────────────────────────────
@pytest.fixture()
def low_memory(monkeypatch):
    monkeypatch.setattr(compat, "zone_why", REAL_ZONE_WHY)
    monkeypatch.setattr(compat, "mem_available_mb", lambda: 100)
    REAL_ZONE_WHY.__dict__.clear()
    yield
    REAL_ZONE_WHY.__dict__.clear()


def test_a_reserve_short_of_memory_refuses_the_move_with_the_numbers(host, low_memory):
    from awgbot.infra import rsvzone
    host.svc.rsv_update("rsv_pkg_in", db_size=50 * 1024 * 1024)
    why = host.svc.reserve_go_req_in(7, "button")
    need = rsvzone.guest_need_mb(50 * 1024 * 1024)
    assert why == f"здесь: на сервере не хватает памяти для гостевого экземпляра: нужно {need} МБ, доступно 100 МБ"
    assert not host.spawn.popen and host.zone.events == [], "процесс открытия запущен на заведомое замирание гостя"
    assert host.svc.reserve_st_body()["zone"] == why.removeprefix("здесь: ")


def test_a_reserve_already_hosting_does_not_report_its_own_guest_as_missing_memory(host, low_memory):
    host.svc.reserve_set_in("serving", kind="button", gen=7)
    assert host.svc.reserve_st_body()["zone"] == ""
