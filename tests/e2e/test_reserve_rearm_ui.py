"""«✍️ Вернуть запись гостю» в карточке резерва — что нажатия показывают и меняют: кнопка по
условиям (приём идёт, гостевой экземпляр только читает, второй сервер недоступен), диалог с
«Отменой» первой, «да» — одно слово `takeover{rearm}` гостю по локальному каналу и правка карточки,
устаревшая кнопка и повторное нажатие — всплывашка без слова, канала нет — факт на месте; кнопку не
нажмёт администратор второго сервера.

Нажатия идут через настоящий диспетчер роли (AccessMiddleware, порядок роутеров, разбор упакованных
колбэков) на заглушке сессии Bot API; локальный канал к гостю — подставной слушатель с записью слов.

Цена ошибки: два слова гостю от двух нажатий; слово при живой основе, ставшей видной между диалогом
и «да», — второй писатель; слово, ушедшее в никуда при снятом факте, — администратор думает, что
гость пишет; кнопка, которую нажал администратор второго сервера, — чужое решение о данных, лежащих
на этой машине.
"""
from __future__ import annotations

import datetime

import pytest
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from awgbot.bot.callbacks import RsvCB, SetCB
from awgbot.bot.texts.reserve import section as st_t
from awgbot.common import config
from awgbot.runtime.pairlink import guestctl
from tests.e2e.test_reserve_move_ui import _Run, _edits, _toast
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm

pytestmark = pytest.mark.e2e
rsv = rc.rsv
mv = rm.mv

AT = "2026-10-21T03:12:00+05:00"
REARM, YES = RsvCB(action="rearm"), RsvCB(action="rearm_yes")


class _Srv:
    """Слушатель локального канала у бота резерва: слова гостю — в список."""

    def __init__(self, ok: bool = True):
        self.ok = ok
        self.sent: list[tuple] = []

    def connected(self) -> bool:
        return True

    async def send(self, kind, body=None) -> bool:
        self.sent.append((kind, body))
        return self.ok


@pytest.fixture()
def ui(mv, make_active_client, monkeypatch):
    make_active_client(name="Админ", tg_id=int(config.ADMIN_ID), device_limit=0)
    mv.run = _Run(mv.svc)
    mv.svc.reserve_set_in("serving", taken_at=AT)
    mv.svc.reserve_guest_ro_in({"e": 7, "at": AT})
    mv.svc._lv.state = "down"
    mv.srv = _Srv()
    monkeypatch.setattr(guestctl, "_server", mv.srv)
    return mv


def _datas(call) -> list[str]:
    mk = getattr(call, "reply_markup", None)
    return [b.callback_data for row in mk.inline_keyboard for b in row] if mk else []


async def _card_datas(ui) -> list[str]:
    e = _edits(await ui.run.press(SetCB(sec="rsv")))
    assert e, "карточка не показана"
    return _datas(e[0])


def _ro(ui) -> dict:
    return dict(ui.svc.rsv_get("rsv_in").get("guest_ro") or {})


# ── кнопка ──────────────────────────────────────────────────────────────────

async def test_the_card_offers_the_button_only_while_the_peer_is_down(ui):
    assert REARM.pack() in await _card_datas(ui)
    ui.svc._lv.state = "suspect"
    assert REARM.pack() not in await _card_datas(ui), "кнопка при втором сервере, который не недоступен"
    ui.svc._lv.state = "down"
    ui.svc.reserve_guest_ro_in({"e": 0})
    assert REARM.pack() not in await _card_datas(ui), "кнопка, когда гость пишет"


# ── диалог ──────────────────────────────────────────────────────────────────

async def test_the_dialog_puts_cancel_first_and_changes_nothing(ui):
    e = _edits(await ui.run.press(REARM))
    assert e and e[0].text == st_t.rearm_dialog("Beta", AT)
    assert _datas(e[0]) == [SetCB(sec="rsv").pack(), YES.pack()], "«Отмена» первой: риск двух писателей"
    assert ui.srv.sent == [] and _ro(ui) == {"e": 7, "at": AT}


async def test_the_dialog_of_a_stale_button_is_a_toast(ui):
    ui.svc._lv.state = "ok"
    calls = await ui.run.press(REARM)
    t = _toast(calls)
    assert t.show_alert is True and t.text == st_t.REARM_STALE
    assert not any(e.text == st_t.rearm_dialog("Beta", AT) for e in _edits(calls))


# ── «да» ────────────────────────────────────────────────────────────────────

async def test_yes_sends_one_rearm_word_and_the_card_loses_the_fact(ui):
    calls = await ui.run.press(YES)
    assert ui.srv.sent == [("takeover", {"rearm": True})], ui.srv.sent
    assert _toast(calls).text == st_t.REARM_DONE
    e = _edits(calls)
    assert e and REARM.pack() not in _datas(e[-1]), "карточка после нажатия всё ещё с кнопкой"
    assert _ro(ui) == {}
    t = _toast(await ui.run.press(YES))
    assert t.show_alert is True and t.text == st_t.REARM_STALE
    assert len(ui.srv.sent) == 1, "повторное нажатие дало второе слово гостю"


async def test_yes_after_the_peer_came_back_sends_nothing(ui):
    ui.svc._lv.state = "ok"
    t = _toast(await ui.run.press(YES))
    assert t.show_alert is True and t.text == st_t.REARM_STALE
    assert ui.srv.sent == [] and _ro(ui) == {"e": 7, "at": AT}


async def test_yes_without_the_local_channel_keeps_the_fact(ui, monkeypatch):
    monkeypatch.setattr(guestctl, "_server", None)
    t = _toast(await ui.run.press(YES))
    assert t.show_alert is True and t.text == st_t.REARM_NO_LINK and _ro(ui) == {"e": 7, "at": AT}
    srv = _Srv(ok=False)
    monkeypatch.setattr(guestctl, "_server", srv)
    t = _toast(await ui.run.press(YES))
    assert t.text == st_t.REARM_NO_LINK and len(srv.sent) == 1
    assert _ro(ui) == {"e": 7, "at": AT}, "слово не ушло — а факт снят"


# ── права ───────────────────────────────────────────────────────────────────

async def test_the_admin_of_the_second_server_cannot_press_it(ui):
    run = ui.run
    upd = Update(update_id=900, callback_query=CallbackQuery(
        id="qpeer", chat_instance="ci", **{"from": User(id=rc.PEER_ADMIN, is_bot=False, first_name="P")},
        message=Message(message_id=901, date=datetime.datetime.now(), chat=Chat(id=rc.PEER_ADMIN, type="private"),
                        text="меню"), data=YES.pack()))
    await run.dp.feed_update(run.bot, upd)
    assert ui.srv.sent == [] and _ro(ui) == {"e": 7, "at": AT}, "кнопку нажал администратор второго сервера"
