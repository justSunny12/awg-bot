"""Бот резерва по ответу гостя «пишу» на `takeover{rearm}` (journal/handover.py: reserve_guest_rearm_done)
возвращает ему и Telegram, если основа его забирала за время короткого возврата, — тем же путём, что
отдача пульта: отметки «вебхук не здесь» и `taken` сняты, пульт основы считается отданным, гостю —
`tg_retake`, явное `tg{foreign}` держится, пока гость не скажет, что вебхук снова его; не забирала —
ничего сверх снятия факта «только читает». Ответ после срока ожидания кнопки и возврат факта кнопкой
(`undo`) не перекрывают друг друга ни в каком порядке.

Мир — сервер «Alpha» в паре с «Beta» (tests/integration/_reserve_move.py), который несёт
пользователей «Beta» (`rsv_in` serving, бот основы передан).

Цена ошибки: гость с правом записи и чужим вебхуком — надзор ограждает его снова, кнопка ничего не
дала; Telegram, отнятый у основы, которая его не забирала, — лишнее движение бота; «не здесь» гостя
в окне до его вебхука, вернувшее запрет, — гость так и не поставит вебхук; факт «только читает»,
вернувшийся после ответа гостя, — кнопка по уже пишущему гостю.
"""
from __future__ import annotations

import pytest

from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

AT = "2026-10-21T03:12:00+05:00"
PULT = "2026-10-21T03:30:00+05:00"
DONE = {"e": 0, "rearm": True}


@pytest.fixture()
def svc(mv):
    s = mv.svc
    s.reserve_set_in("serving", tg_taken=True)
    s.reserve_guest_ro_in({"e": 7, "at": AT})
    s._lv.state = "down"
    return s


def _inn(svc) -> dict:
    return dict(svc.rsv_get("rsv_in"))


def _foreign_by_guest(svc) -> None:
    svc.reserve_guest_webhook_in({"foreign": True})
    assert svc.reserve_guest_tg_view()["go"] is False, "подготовка: запрет вебхука не встал"


def _taken_by_primary(svc) -> None:
    svc.reserve_peer_tg_taken_in()
    assert svc.reserve_guest_tg_view()["go"] is False


def _pult_at_primary(svc) -> None:
    rm.st_in(svc, out="away", tg_pult=PULT, **{"in": "serving"})
    svc._lv.state = "down"
    assert svc.reserve_guest_tg_view()["go"] is False


@pytest.mark.parametrize("took", [_foreign_by_guest, _taken_by_primary, _pult_at_primary])
def test_the_answer_returns_telegram_the_primary_took_and_holds_foreign_until_the_guest_confirms(svc, took):
    took(svc)
    assert svc.reserve_guest_rearm_tg_view() is True, "диалог не назовёт цену Telegram"
    svc.reserve_guest_rearm_take()
    acts = svc.reserve_guest_rearm_done(DONE)
    assert acts == [("guest", "tg_retake", {})], acts
    inn = _inn(svc)
    assert not inn.get("guest_ro") and not inn.get("rearm_ask")
    assert not inn.get("webhook_foreign") and not inn.get("peer_tg_taken")
    assert svc.reserve_guest_webhook_hold_why() == ""
    assert svc.reserve_guest_tg_view() == {"go": True, "foreign": True}, "гость с отметкой «не здесь» не поставит"
    assert svc.reserve_guest_rearm_tg_pending() is True
    svc.reserve_guest_webhook_in({"ours": True})
    assert svc.reserve_guest_tg_view() == {"go": True, "foreign": False}, "явное «чужой» пережило подтверждение"
    assert svc.reserve_guest_rearm_tg_pending() is False


def test_the_pult_of_the_primary_counts_as_given_back(svc):
    _pult_at_primary(svc)
    svc.reserve_guest_rearm_done(DONE)
    inn = _inn(svc)
    assert inn.get("pult_back") == PULT and not inn.get("pult_retaken")
    assert svc.reserve_pult_hold_why() == ""
    eventkit.take(svc)
    assert svc.reserve_pult_seen_notes() == [] and not eventkit.take(svc), "отданный пульт — снова уведомление"
    rm.st_in(svc, out="away", tg_pult="2026-10-21T04:00:00+05:00", **{"in": "serving"})
    assert svc.reserve_guest_tg_view()["go"] is False, "новый пульт основы не держит вебхук"


def test_a_foreign_word_before_the_guest_webhook_does_not_bring_the_hold_back(svc):
    _foreign_by_guest(svc)
    svc.reserve_guest_rearm_done(DONE)
    eventkit.take(svc)                                    # сказанное подготовкой — не этот шаг
    assert svc.reserve_guest_webhook_in({"foreign": True}) == []
    assert eventkit.taken(svc) == [], "админу — «не здесь» про прежний вебхук"
    assert svc.reserve_guest_tg_view()["go"] is True, "«не здесь» до вебхука гостя вернуло запрет"
    svc.reserve_guest_webhook_in({"ours": True})
    acts = svc.reserve_guest_webhook_in({"foreign": True})
    assert rm.notices(acts) == [] and eventkit.taken(svc) == [(ev.evt_channel_foreign_owner, "", "admin", 0)], \
        "после подтверждения «не здесь» — снова правда о Telegram у основы"
    assert svc.reserve_guest_tg_view()["go"] is False


def test_without_telegram_taken_the_answer_only_drops_the_fact(svc):
    assert svc.reserve_guest_rearm_tg_view() is False
    before = _inn(svc)
    svc.reserve_guest_rearm_take()
    assert svc.reserve_guest_rearm_done(DONE) == []
    inn = _inn(svc)
    assert not inn.get("guest_ro") and "rearm_tg" not in inn
    for k in ("webhook_foreign", "peer_tg_taken", "pult_back", "pult_retaken"):
        assert inn.get(k) == before.get(k), k
    assert svc.reserve_guest_tg_view() == {"go": True, "foreign": False}


def test_on_return_the_answer_drops_the_fact_but_gives_no_telegram(svc):
    _foreign_by_guest(svc)
    svc.reserve_set_in("releasing")
    assert svc.reserve_guest_rearm_tg_view() is False
    assert svc.reserve_guest_rearm_done(DONE) == []
    assert not _inn(svc).get("guest_ro") and _inn(svc).get("webhook_foreign")


def test_outside_of_hosting_the_answer_changes_nothing(svc):
    svc.reserve_set_in("idle")
    before = _inn(svc)
    assert svc.reserve_guest_rearm_done(DONE) == []
    assert _inn(svc) == before


@pytest.mark.parametrize("state", ["idle", "relay", "taking"])
def test_the_end_of_hosting_drops_the_rearm_marks(svc, state):
    _foreign_by_guest(svc)
    svc.reserve_guest_rearm_take()
    svc.reserve_guest_rearm_done(DONE)
    svc.rsv_update("rsv_in", rearm_ask="DUMMY")
    svc.reserve_set_in(state)
    inn = _inn(svc)
    assert not inn.get("rearm_tg") and not inn.get("rearm_ask"), inn
    assert svc.reserve_guest_rearm_tg_pending() is False


def test_a_late_answer_after_undo_drops_the_fact_again(svc):
    took = svc.reserve_guest_rearm_take()
    svc.reserve_guest_rearm_undo(took["ro"])                  # срок кнопки вышел — факт обратно
    assert _inn(svc).get("guest_ro") == {"e": 7, "at": AT}
    svc.reserve_guest_rearm_done(DONE)                        # ответ гостя — позже
    assert not _inn(svc).get("guest_ro"), "гость пишет, а карточка говорит «только читает»"


def test_undo_after_the_answer_does_not_put_the_fact_back(svc):
    took = svc.reserve_guest_rearm_take()
    svc.reserve_guest_rearm_done(DONE)                        # ответ успел раньше возврата факта
    svc.reserve_guest_rearm_undo(took["ro"])
    assert not _inn(svc).get("guest_ro"), "возврат факта перекрыл ответ гостя"
