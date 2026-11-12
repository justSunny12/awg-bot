"""Второй переезд и второй возврат на той же паре не читают поля прошлого эпизода
(agent/reserve/move/outbound_episode.py — перечни сброса; переходы — move/outbound*.py,
journal/epoch.py, journal/handover.py).

Состояние «мои пользователи» — одна запись на все эпизоды, и переход состояния сливает поля с
прежними. Поле, записанное в одном переезде или возврате и не сброшенное, следующий читал как своё.

Цена ошибки: после «вернуть без резерва» основа навсегда остаётся дома, когда резерв позже принял
её пользователей заново (кнопки возврата нет, право записи у обоих); во втором отъезде основа уходит
домой «остатком вебхука» первого, хотя запись и вебхук — у перезагрузившегося резерва (пользователи
без VPN, бот молчит); автовозврат второго отъезда заблокирован ошибкой слияния первого; кнопка
возврата — до срока здоровья; администратор не узнаёт, что запись на себя не сменена.
"""
from __future__ import annotations

import pytest

from awgbot.common import settings
from awgbot.domain.services.reserve import outbound
from awgbot.domain.services.reserve.journal import handover
from awgbot.proto import events as ev
from awgbot.util import timeutil

from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_move import notices, sent
from tests.integration.test_reserve_force_home import _forced_home, gone
from tests.integration.test_reserve_own_address import _forget_last, _resolver_gone
from tests.integration.test_reserve_return import away

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["gone", "away"]

OWN_UNKNOWN = ev.name(ev.evt_reserveSwitch_dns_record_change_failed, "own_address_unknown")


def _ago(minutes: float) -> str:
    return timeutil.to_iso(timeutil.shift(timeutil.now(), -minutes * 60))


def _before_next_st(svc) -> None:
    """Переход автомата — раньше следующего `st` резерва: «строго после» сверяется по долям секунды,
    а переход и приём `st` в тесте идут подряд."""
    out = svc.rsv_get("rsv_out")
    svc.rsv_update("rsv_out", at_ts=float(out.get("at_ts") or 0) - 1, since=_ago(1))


def _healthy_for(w, seconds: float) -> list:
    acts: list = []
    end = w.clock.t + seconds
    while w.clock.t < end:
        acts += w.svc.reserve_out_tick()
        w.clock.advance(3)
    return acts


def _move_by_button(svc, gen: int = 8) -> None:
    """Переезд кнопкой до away (передача бота → `taken`)."""
    rm.to_step(svc, "released", gen=gen)
    svc.reserve_taken_in()
    assert svc.reserve_out() == "away"


def _return_by_relay(svc) -> None:
    """Возврат прошёл до конца: шаг relay → дома."""
    svc._out_step("relay", 1)
    svc._return_done([])
    assert svc.reserve_out() == "home"


def _following(svc) -> bool:
    return svc.db.jrn_meta()["holder"] == "peer"


# ── причина возврата `force` после «вернуть без резерва» ─────────────────────

def test_after_a_return_without_the_reserve_its_new_hosting_of_my_users_is_seen(gone):
    """Эпизод 1 — возврат без резерва, резерв вернулся пустым. Эпизод 2 — основа лежала, резерв
    принял её пользователей по коду: живое `serving` уводит основу в отъезд, как любой сервер дома."""
    svc = gone.svc
    _forced_home(gone)
    rm.st_in(svc, **{"in": "serving"})
    svc._lv.state = "ok"
    svc.reserve_out_tick()
    assert svc.reserve_out() == "returning" and svc.rsv_get("rsv_out")["return_why"] == "force"
    rm.st_in(svc, **{"in": "idle"})                       # гостя у резерва уже нет — возврат без слияния
    svc.reserve_out_tick()
    assert svc.reserve_out() == "home" and not svc.rsv_get("rsv_out").get("await_merge")
    _before_next_st(svc)
    rm.st_in(svc, **{"in": "serving", "in_by": "code"})
    acts = svc.reserve_out_tick()
    assert svc.reserve_out() == "away", f"резерв несёт моих пользователей, а основа дома: {acts}"
    assert _following(svc), "право записи не ушло гостю — пишут оба"


# ── признак «отъезд по вебхуку» и момент дома ────────────────────────────────

def test_a_reserve_rebooted_in_the_second_away_is_not_a_webhook_remainder_of_the_first(mv):
    """Эпизод 1 — отъезд по слову Telegram (409 раньше живого st), обычный возврат. Эпизод 2 —
    переезд кнопкой, резерв перезагрузился (зоны нет): основа остаётся в отъезде — запись и вебхук у
    резерва, домой ведёт только возврат."""
    svc = mv.svc
    svc.rsv_update("rsv_peer_state", session=False)       # резерв молчит, а поллинг — 409
    svc.reserve_set_poll("away", why="webhook")
    svc.reserve_out_tick()
    assert svc.reserve_out() == "away" and svc.rsv_get("rsv_out").get("by") == "webhook"
    rm.st_in(svc, **{"in": "serving"})
    svc._lv.state = "ok"
    svc.reserve_return_start("button")
    _return_by_relay(svc)
    svc.db.set_state("last_server_ok", "0")               # основа нездорова — сама не вернётся
    _move_by_button(svc)
    _before_next_st(svc)
    mv.dns.auth = [rm.PEER_IP]                            # запись — у резерва
    rm.st_in(svc, **{"in": "idle"})                       # резерв перезагрузился: зоны нет
    acts = svc.reserve_out_tick()
    assert svc.reserve_out() == "away", f"второй отъезд ушёл домой остатком вебхука первого: {acts}"


# ── ошибка слияния прошлого отъезда ──────────────────────────────────────────

def test_a_blocked_merge_of_the_first_away_does_not_block_the_return_of_the_second(away):
    svc = away.svc
    why = "DUMMY-merge-refusal"
    # эпизод 1: слияние дважды упало с одной причиной — away и «сам больше не начинается»
    svc.reserve_set_out("away", kind="button", step="", merge_error=why, merge_blocked=why, last_switch=_ago(60))
    svc.rsv_update("rsv_peer_state", session=False, down_since=_ago(11))
    svc.db.set_state("last_server_ok", "0")
    _forced_home(away)                                    # резерв лёг — рычаг; он вернулся пустым
    rm.st_in(svc, **{"in": "idle"})
    svc._lv.state = "ok"
    svc.reserve_out_tick()
    assert svc.reserve_out() == "home" and not svc.rsv_get("rsv_out").get("await_merge")
    svc.db.set_state("last_server_ok", "1")
    _move_by_button(svc)                                  # эпизод 2
    rm.st_in(svc, **{"in": "serving"})
    svc.rsv_update("rsv_out", last_switch=_ago(31))
    _healthy_for(away, outbound.HEALTHY_S + 30)
    assert svc.reserve_out() == "returning", "автовозврат второго отъезда заблокирован ошибкой слияния первого"


# ── срок пересылки хвоста прошлого возврата ──────────────────────────────────

def _relay_step(w) -> None:
    """Возврат на шаге relay: запись на мне, `back` ушёл (как шаг записи возврата)."""
    w.svc.reserve_set_out("returning", kind="button", gen=7, return_started_at=timeutil.now_iso())
    w.svc._out_step("relay", outbound.RELAY_WAIT_S, record_fact_at=timeutil.now_iso(), back_at=timeutil.now_iso(),
                    back_resent=w.clock.t)


def test_a_lost_back_of_the_second_return_is_resent(away):
    svc = away.svc
    svc.reserve_return_start("button")
    _relay_step(away)
    svc.reserve_relay_in(_ago(-10))                       # резерв ответил relay{until} — возврат 1
    svc._return_done([])
    rm.go_away(svc)
    rm.st_in(svc, **{"in": "serving"})
    svc.reserve_return_start("button")                    # возврат 2: back ушёл и потерялся, relay нет
    _relay_step(away)
    away.clock.advance(61)
    assert sent(svc.reserve_out_tick()) == ["back"], "back второго возврата не повторён"


def _card(svc) -> str:
    from awgbot.bot.texts.reserve.section.card import card_text
    return card_text(svc.reserve_card_data())


def _card_without_relay(svc) -> str:
    from awgbot.bot.texts.reserve.section.card import card_text
    return card_text({**svc.reserve_card_data(), "out_relay_until": ""})


def test_the_home_card_does_not_name_a_relay_that_is_over(away):
    svc = away.svc
    _relay_step(away)
    svc.reserve_relay_in(_ago(60 * 24 * 3))               # пересылка кончилась трое суток назад
    svc._return_done([])
    assert svc.reserve_out() == "home"
    assert _card(svc) == _card_without_relay(svc), "карточка дома называет давно кончившуюся пересылку"


def test_the_home_card_names_a_relay_that_still_goes(away):
    svc = away.svc
    _relay_step(away)
    svc.reserve_relay_in(_ago(-60))
    svc._return_done([])
    assert _card(svc) != _card_without_relay(svc), "идущая пересылка из карточки пропала"


# ── «свой адрес не определён» прошлого возврата ──────────────────────────────

def _return_without_own_address(w) -> list[str]:
    """Возврат на шаге записи, свой адрес не определился весь шаг: события администратору."""
    w.svc.reserve_return_start("button")
    w.svc._out_step("record_back", outbound.RECORD_WAIT_S, record_set_at="", record_probe=0)
    told = notices(w.svc.reserve_out_tick())
    # шаг идёт дольше порога: отметка «без адреса с …» — на порог раньше (часы ISO в тесте настоящие)
    if w.svc.rsv_get("rsv_out").get("record_noip_at") and not w.svc.rsv_get("rsv_out").get("record_noip_told"):
        w.svc.rsv_update("rsv_out", record_noip_at=_ago(outbound.RECORD_NOIP_TELL_S / 60 + 0.1))
    told += notices(w.svc.reserve_out_tick())
    w.clock.advance(outbound.RECORD_WAIT_S + 1)
    acts = w.svc.reserve_out_tick()
    assert sent(acts) == ["back"], acts
    told += notices(acts)
    w.svc._return_done([])
    return eventkit.names(told) + [e.name for e in rm.told(w.svc)]


def test_the_second_return_without_own_address_tells_the_admin(away):
    rm.automatic(away.svc)
    away.dns.auth = [rm.PEER_IP]
    _resolver_gone(away)
    _forget_last(away)
    assert _return_without_own_address(away).count(OWN_UNKNOWN) == 1
    rm.go_away(away.svc)
    rm.st_in(away.svc, **{"in": "serving"})
    _resolver_gone(away)
    assert _return_without_own_address(away).count(OWN_UNKNOWN) == 1, "второй возврат без своего адреса — ни слова"


# ── здоровье основы прошлого отъезда ─────────────────────────────────────────

def test_the_return_button_of_the_second_away_waits_for_its_own_health(away):
    svc = away.svc
    svc.rsv_update("rsv_out", last_switch=_ago(10))
    _healthy_for(away, outbound.HEALTHY_S + 30)
    assert svc.reserve_can_return() is True
    svc.reserve_return_start("button")
    _return_by_relay(svc)                                 # возврат с журналом — без перезапуска процесса
    _move_by_button(svc)
    assert svc.reserve_can_return() is False, "кнопка возврата второго отъезда — до его срока здоровья"
    assert svc.reserve_st_body()["can_return"] is False


def test_an_immediate_return_of_the_second_away_waits_for_its_own_health(away):
    svc = away.svc
    settings.set_value("reserve.min_interval_minutes", 0)
    _healthy_for(away, outbound.HEALTHY_S + 30)
    assert svc.reserve_out() == "returning"
    _return_by_relay(svc)
    _move_by_button(svc)
    rm.st_in(svc, **{"in": "serving"})
    _healthy_for(away, 9)
    assert svc.reserve_out() == "away", "возврат второго отъезда начат без его срока здоровья"


# ── потеря своих решений при начале следования ───────────────────────────────

def test_the_second_return_report_has_no_lost_decisions_of_the_first(mv):
    svc = mv.svc
    rm.go_away(svc)
    rm.st_in(svc, **{"in": "serving"})
    svc._lv.state = "ok"
    svc.rsv_update("rsv_out", jrn_lost_mine=[3, 5])       # гость эпизода 1 открылся с разрывом
    svc.reserve_return_start("button")
    svc._return_without_replica()                         # резерв потерял гостя — возврат без реплики
    svc.reserve_tg_taken_mark()
    _return_by_relay(svc)
    _move_by_button(svc)                                  # эпизод 2 без разрыва
    rm.st_in(svc, **{"in": "serving"})
    svc.reserve_return_start("button")
    meta = svc.db.jrn_meta()
    svc.reserve_released_jrn_in(int(meta["epoch"]), int(meta["applied"]))
    assert not (svc.rsv_get("rsv_out").get("merge_report") or {}).get("lost"), "сводка второго возврата — о первом"


def test_a_follow_start_without_a_gap_drops_the_mark_of_a_previous_episode(mv):
    """Отметка прошлого эпизода дома (его путь домой её не снял): начало следования без разрыва —
    отметки нет, сводка его возврата о ней не скажет."""
    svc = mv.svc
    svc.rsv_update("rsv_out", jrn_lost_mine=[3, 5])
    assert not _following(svc)
    rm.go_away(svc)
    assert _following(svc) and svc.rsv_get("rsv_out").get("jrn_lost_mine") is None


# ── отметки возврата с журналом после перезагрузки основы ────────────────────

@pytest.fixture()
def boot(monkeypatch):
    """Признак загрузки хоста — подменяемый: `boot["id"]`."""
    from awgbot.infra import bootid
    cur = {"id": "boot-a"}
    monkeypatch.setattr(bootid, "read_boot_id", lambda path=bootid.BOOT_ID_PATH: cur["id"])
    return cur


def _catching_up(w, monkeypatch) -> int:
    """Возврат с журналом ждёт догона правок бота на резерве (передал право по `last`, применено меньше)."""
    import types
    monkeypatch.setattr(handover, "time", types.SimpleNamespace(monotonic=w.clock.monotonic))
    rm.go_away(w.svc)
    rm.st_in(w.svc, **{"in": "serving"})
    w.svc._lv.state = "ok"
    w.svc.reserve_return_start("button")
    applied = int(w.svc.db.jrn_meta()["applied"])
    acts = w.svc.reserve_released_jrn_in(9, applied + 5)
    assert sent(acts) == ["jneed"] and w.svc.rsv_get("rsv_out").get("jrn_back"), acts
    return applied


def _reboot(mv, boot, uptime: str, after: float) -> None:
    """Перезагрузка хоста посреди догона: признак загрузки другой, часы monotonic — заново
    (долгий аптайм до неё — отметка впереди нынешних часов, короткий — по часам не отличить)."""
    boot["id"] = "boot-b"
    mv.clock.t = 50.0 if uptime == "long" else 1000.0 + after + 1


@pytest.mark.parametrize("after", [1, 5])
@pytest.mark.parametrize("uptime", ["long", "short"])
def test_a_return_waiting_for_the_catch_up_asks_at_once_after_a_host_reboot(mv, monkeypatch, boot, uptime, after):
    """Хост перезагрузился посреди догона: отметки шага — прежней загрузки. Шаг не берёт эпоху «без
    недостающего», ни разу не попросив: правки гостя резерв отдаёт по первой просьбе, а эпоха без них
    их теряет. Срок — заново на этой загрузке, просьба досылки — сразу, отметки — этой загрузки."""
    svc = mv.svc
    mv.clock.t = 86400.0 if uptime == "long" else 1000.0
    _catching_up(mv, monkeypatch)
    mv.clock.advance(after)
    _reboot(mv, boot, uptime, after)
    acts = svc.reserve_out_tick()
    out = svc.rsv_get("rsv_out")
    assert out.get("step") == "back_req" and sent(acts) == ["jneed"], \
        f"после перезагрузки правки гостя сняты без просьбы: {out.get('step')} {acts}"
    assert not out.get("jrn_lost"), out.get("jrn_lost")
    jb = out["jrn_back"]
    assert jb.get("boot") == "boot-b" and jb.get("mono") == mv.clock.t and jb.get("need") == mv.clock.t, jb


@pytest.mark.parametrize("uptime", ["long", "short"])
def test_after_a_host_reboot_the_return_takes_the_epoch_without_the_edits_only_on_this_boots_term(
        mv, monkeypatch, boot, uptime):
    """После перезагрузки шаг не висит: правки так и не пришли — эпоха здесь без недостающего
    (строкой в сводке) по сроку, вышедшему уже на этой загрузке; до него — просьбы раз в срок."""
    svc = mv.svc
    mv.clock.t = 86400.0 if uptime == "long" else 1000.0
    _catching_up(mv, monkeypatch)
    _reboot(mv, boot, uptime, 0)
    assert sent(svc.reserve_out_tick()) == ["jneed"]
    mv.clock.advance(handover.JRN_NEED_S + 1)
    assert sent(svc.reserve_out_tick()) == ["jneed"] and svc.rsv_get("rsv_out").get("step") == "back_req"
    mv.clock.advance(outbound.RELEASED_WAIT_S)
    acts = svc.reserve_out_tick()
    assert svc.rsv_get("rsv_out").get("step") == "take_tg" and ("take_tg",) in acts, \
        f"после перезагрузки возврат ждёт догона без срока: {acts}"
    assert (svc.rsv_get("rsv_out").get("merge_report") or {}).get("lost"), "правки без строки в сводке"


def test_a_return_waiting_for_the_catch_up_takes_the_epoch_by_the_term_on_the_same_boot(mv, monkeypatch, boot):
    """Контроль: та же загрузка — срок шага не заводится заново, по нему эпоха здесь без недостающего."""
    svc = mv.svc
    _catching_up(mv, monkeypatch)
    mv.clock.advance(outbound.RELEASED_WAIT_S + 1)
    acts = svc.reserve_out_tick()
    assert svc.rsv_get("rsv_out").get("step") == "take_tg" and ("take_tg",) in acts, acts


def test_a_return_waiting_for_the_catch_up_asks_again_on_the_same_boot(mv, monkeypatch, boot):
    """Контроль: та же загрузка — просьба досылки раз в срок, шаг ждёт."""
    svc = mv.svc
    _catching_up(mv, monkeypatch)
    mv.clock.advance(handover.JRN_NEED_S + 1)
    assert sent(svc.reserve_out_tick()) == ["jneed"] and svc.rsv_get("rsv_out").get("step") == "back_req"


# ── момент факта записи прошлого эпизода ─────────────────────────────────────

def test_the_user_notice_of_a_return_without_a_record_fact_waits_from_its_own_end(away):
    """Шаг записи второго возврата вышел по сроку (факта нет): Т-РК2 считает от конца этого возврата,
    а не от факта записи прошлого эпизода."""
    svc = away.svc
    old = _ago(60 * 24)
    svc.rsv_update("rsv_out", record_fact_at=old)
    svc.reserve_return_start("button")
    svc._out_step("record_back", outbound.RECORD_WAIT_S, record_set_at="", record_probe=0)
    away.dns.auth = [rm.PEER_IP]                          # запись так и не вернулась
    away.clock.advance(outbound.RECORD_WAIT_S + 1)
    assert sent(svc.reserve_out_tick()) == ["back"]
    svc._return_done([])
    assert svc.rsv_get("rsv_out").get("back_fact_at") != old, "момент факта записи — прошлого эпизода"
    assert svc.reserve_return_notify_tick() == [], "Т-РК2 ушло сразу — по факту записи прошлого эпизода"
