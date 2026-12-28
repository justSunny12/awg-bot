"""Действия обновления парка над подставным агентом: начать ход к показанному выпуску, повторить ход (кнопкой итога и прежней
кнопкой раздела), повторить один шлюз, не уведомлять, «В меню» с итога, «Отмена» прежнего вопроса.

Начало отвечено сразу, ход — сообщением «запускаю» под меню, оно становится живым сообщением хода; строка хода раньше
ответа ложится в него же; отказ — словами в нём; исход неизвестен — ожидание остаётся. Удалось — экран обновлений: на
месте живого меню или новым меню под нажатым сообщением. Второе касание второго хода и второго сообщения не заводит. Повтор
без хода — окно на экране, сообщения «запускаю» не остаётся. Кнопки уведомлений уходят только нажатые.

Цена ошибки: два хода от двойного касания или выпуск, которого человек не видел; строка хода вторым сообщением, а
«запускаю» — навсегда; «не вышло» при неизвестном исходе, и человек повторяет вслепую; отказ не сказан ничем; «В меню»
живы у всех итогов чата; уведомление теряет «Скрыть».
"""
from __future__ import annotations

import asyncio
import dataclasses
import threading

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Update

from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import api as updates_api
from awgbot.bot import errors, live, screens
from awgbot.bot.callbacks import HideCB, Menu, SetCB, UpdateCB
from awgbot.bot.events.compose import Note
from awgbot.bot.fleet import running
from awgbot.bot.handlers.admin.settings.updates_acts import SCREEN
from awgbot.bot.keyboards.settings import fleet
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import live as records
from awgbot.bot.store import nav
from awgbot.bot.store import report as windows
from awgbot.bot.tg import pace as tg_pace
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.render import chat
from awgbot.render import hosts as host_words
from awgbot.render.settings import updates_acts as words
from awgbot.render.textfmt.atoms import fail, toast_cap
from tests5.bot._agent import until
from tests5.bot._entry import _bot_message
from tests5.bot.events._kit import event
from tests5.bot.settings._stand import GATEWAYS, MID, UID, stand

TAG, RUN = "v1.3.0", "r1"
SERVED = {"updates": (updates_api.Api, ("fleet_start", "fleet_retry", "fleet_gw_retry", "mute"))}
ANSWERS = {"updates": {"fleet_start": RUN, "fleet_retry": RUN, "fleet_gw_retry": None, "mute": None}}
SHOWN = "updates-screen"                       # подставной экран раздела: его рисует другой модуль
MAIN = "main-screen"                           # подставная главная: её чтений стенд раздела не отвечает
BEGIN = UpdateCB(action=fleet.BEGIN, tag=TAG)
RETRY = UpdateCB(action=fleet.RETRY)
OLD_RETRY = SetCB(sec="upd", act="do", key="retry")
HIDE = HideCB().pack()
NOTICE = 777                                   # сообщение-уведомление или итог: не живое меню
STALE = (chat.STALE_MENU, False)
HOST_SILENT = {"via": "core", "op": "update.state", "code": "failed", "why": "", "detail": ""}


@pytest.fixture(autouse=True)
def screen(monkeypatch):
    def of(text):
        async def build(ref, **_):
            return text, InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="x", callback_data="set:upd")]])
        return build
    monkeypatch.setitem(screens._BUILDERS, (SCREEN[0], ADMIN), of(SHOWN))
    monkeypatch.setitem(screens._BUILDERS, ("main", ADMIN), of(MAIN))
    monkeypatch.delitem(live._builders, running.PREFIX, raising=False)   # строка хода — из шаблона, как без построителя


def _on(sockdir):
    return stand(sockdir, served=SERVED, answers=ANSWERS)


def _upd(h):
    return h.modules["updates"]


def _slow(answer):
    entered, release = threading.Event(), threading.Event()

    def run(**_):
        entered.set()
        assert release.wait(10)
        return answer
    return entered, release, run


def _sent(h) -> list[str]:
    return [m.text for m in h.s.tg.sent if m.__api_method__ == "sendMessage"]


def _edits(h, mid: int | None = None) -> list[str]:
    return [m.text for m in h.s.tg.sent if m.__api_method__ == "editMessageText"
            and (mid is None or m.message_id == mid)]


def _marks(h) -> list[tuple[int, list[str]]]:
    """Правки кнопок: (сообщение, данные оставшихся кнопок)."""
    return [(m.message_id, [b.callback_data for row in (m.reply_markup.inline_keyboard if m.reply_markup else [])
                            for b in row])
            for m in h.s.tg.sent if m.__api_method__ == "editMessageReplyMarkup"]


def _deleted(h) -> set[int]:
    out: set[int] = set()
    for m in h.s.tg.sent:
        if m.__api_method__ == "deleteMessage":
            out.add(m.message_id)
        elif m.__api_method__ == "deleteMessages":
            out |= set(m.message_ids)
    return out


async def _note(h, run: str = RUN) -> int | None:
    return await h.s.db.run(records.of, running.key(run), UID)


async def _line(h, run: str = RUN, variant: str = "started") -> None:
    """Строка хода с ключом живого сообщения — как её доставляет показ событий."""
    one = dataclasses.replace(event(ev.evt_softwareUpdate_fleet_progress, variant, fields={}), live=running.key(run))
    await live.deliver(h.s.link, h.s.bot, h.s.db, Place(UID), one, Note(f"tpl-{variant}", None, True),
                       pace=tg_pace.of(h.s.bot))


async def _press_with(h, data: str, *buttons: str, mid: int = NOTICE) -> None:
    """Нажатие под сообщением с кнопками `buttons` (данные), среди них — нажатая и «Скрыть»."""
    msg = _bot_message(UID, mid)
    msg["reply_markup"] = {"inline_keyboard": [[{"text": b, "callback_data": b}] for b in buttons]}
    cb = {"id": f"q{mid}", "from": {"id": UID, "is_bot": False, "first_name": "A"}, "chat_instance": "ci", "data": data,
          "message": msg}
    await h.dp.feed_update(h.s.bot, Update.model_validate({"update_id": 9000 + mid, "callback_query": cb},
                                                           context={"bot": h.s.bot}))


# ── начать ───────────────────────────────────────────────────────────────────
async def test_the_start_is_answered_at_once_and_its_message_becomes_the_live_one(sockdir):
    entered, release, slow = _slow(RUN)
    async with _on(sockdir) as h:
        _upd(h).reset("fleet_start").answer_with("fleet_start", slow)
        pressed = asyncio.create_task(h.press(BEGIN))
        await until(entered.is_set)
        assert h.answers == [("", False)] and _sent(h) == [words.STARTING]
        release.set()
        await pressed
        assert _upd(h).calls_of("fleet_start") == [{"tag": TAG}], "ставится тот выпуск, что на кнопке"
        note = await _note(h)
        assert note is not None and note != MID
        assert MID in _deleted(h) and SHOWN not in _sent(h) + _edits(h), "меню повторяет сообщение хода"
        assert await h.s.db.run(nav.live, Place(UID)) is None
        await _line(h, variant="step")
        assert _edits(h, note)[-1] == "tpl-step" and _sent(h) == [words.STARTING]


async def test_a_line_before_the_answer_lands_in_the_same_message(sockdir):
    entered, release, slow = _slow(RUN)
    async with _on(sockdir) as h:
        _upd(h).reset("fleet_start").answer_with("fleet_start", slow)
        pressed = asyncio.create_task(h.press(BEGIN))
        await until(entered.is_set)
        await _line(h)
        release.set()
        await pressed
        note = await _note(h)
        assert _edits(h, note) == ["tpl-started"] and _sent(h) == [words.STARTING]


@pytest.mark.parametrize("press, op", [(BEGIN, "fleet_start"), (RETRY, "fleet_retry")])
async def test_a_refusal_does_not_overwrite_the_run_another_admin_has_begun(sockdir, press, op):
    """Строка чужого хода легла в «запускаю» раньше отказа: ход остаётся в нём, отказ — отдельным сообщением."""
    entered, release = threading.Event(), threading.Event()

    def refused(tag: str = "") -> str:
        entered.set()
        release.wait(5)
        raise ApiError("busy", {"why": "running"})
    async with _on(sockdir) as h:
        _upd(h).reset(op).answer_with(op, refused)
        pressed = asyncio.create_task(h.press(press))
        await until(entered.is_set)
        await _line(h)
        release.set()
        await pressed
        note = await _note(h)
        assert note is not None and _edits(h, note) == ["tpl-started"]
        assert any(words.RUNNING in text for text in _sent(h)[1:])


async def test_a_second_tap_while_the_first_runs_brings_no_second_run_and_no_second_message(sockdir):
    entered, release, slow = _slow(RUN)
    async with _on(sockdir) as h:
        _upd(h).reset("fleet_start").answer_with("fleet_start", slow)
        first = asyncio.create_task(h.press(BEGIN))
        await until(entered.is_set)
        await h.press(BEGIN)
        assert h.answers[-1] == (toast_cap(words.RUNNING), True)
        release.set()
        await first
        assert len(_upd(h).calls_of("fleet_start")) == 1 and _sent(h) == [words.STARTING]


@pytest.mark.parametrize("refusal, said", [
    (("busy", {"why": "running"}), fail(words.RUNNING)),
    (("busy", {"why": "links"}), fail(words.LINKS)),
    (("busy", {"why": "installing"}), fail(words.INSTALLING)),
    (("failed", {"why": "nothing"}), fail(words.NOTHING)),
    (("failed", {"why": "changed"}), fail(words.CHANGED)),
    (("failed", {"why": "line"}), fail(words.LINE)),
    (("failed", {"why": "older"}), fail(words.OLDER)),
    (("failed", {"why": "not_ready"}), fail(words.NOT_READY)),
    (("unavailable", {"why": "check"}), fail(words.CHECK)),
    (("unavailable", HOST_SILENT), errors.line("host")),
], ids=["running", "links", "installing", "nothing", "changed", "line", "older", "not_ready", "check", "host"])
async def test_every_refusal_of_the_start_is_said_in_its_message(sockdir, refusal, said):
    async with _on(sockdir) as h:
        _upd(h).reset("fleet_start").refuse("fleet_start", *refusal)
        await h.press(BEGIN)
        assert h.answers == [("", False)] and _edits(h) == [said]
        assert SHOWN not in _sent(h) + _edits(h), "меню не тронуто"
        await _line(h)
        assert await _note(h) is not None and _sent(h) == [words.STARTING, "tpl-started"], "ожидание снято"


@pytest.mark.parametrize("names", ["read", "refused"])
async def test_a_fleet_out_of_order_is_refused_by_the_name_of_the_gateway(sockdir, names):
    bad = [{"slot": 1, "why": "offline", "version": "5.0.0"}, {"slot": 99, "why": "build", "version": ""}]
    slots = {"list": GATEWAYS}
    async with stand(sockdir, served={**SERVED, "slots": (slots_api.Api, ("list",))}, answers={**ANSWERS, "slots": slots}) as h:
        _upd(h).reset("fleet_start").refuse("fleet_start", "failed", {"why": "not_ready", "gateways": bad})
        if names == "refused":
            h.modules["slots"].reset("list").refuse("list", "timeout", {})
        await h.press(BEGIN)
        who = host_words.obstacle(GATEWAYS[0].name, "offline", "5.0.0")
        want = "\n".join(host_words.not_ready(TAG, [who])) if names == "read" else fail(words.NOT_READY)
        assert _edits(h) == [want]


@pytest.mark.parametrize("refusal, kind", [(("timeout", {}), "timeout"), (("failed", {"why": "interrupted"}), "interrupted"),
                                           (("unavailable", {"why": "closed"}), "timeout")])
async def test_an_unknown_outcome_keeps_waiting_and_a_late_line_lands_there(sockdir, refusal, kind):
    async with _on(sockdir) as h:
        _upd(h).reset("fleet_start").refuse("fleet_start", *refusal)
        await h.press(BEGIN)
        assert _edits(h) == [errors.line(kind)]
        await _line(h)
        assert _edits(h)[-1] == "tpl-started" and _sent(h) == [words.STARTING]


@pytest.mark.parametrize("data", [UpdateCB(action=fleet.BEGIN).pack(), "upd:go", UpdateCB(action=fleet.SHUT).pack()],
                         ids=["no-tag", "old", "cancel"])
async def test_a_start_without_its_release_and_the_old_cancel_are_stale(sockdir, data):
    async with _on(sockdir) as h:
        await h.press(data)
        assert h.answers == [STALE] and _upd(h).calls_of("fleet_start") == [] and words.STARTING not in _sent(h)


async def test_a_start_from_a_message_dims_its_buttons_and_takes_the_menu_away(sockdir):
    async with _on(sockdir) as h:
        hide = HIDE
        await _press_with(h, BEGIN.pack(), BEGIN.pack(), hide)
        assert _sent(h) == [words.STARTING] and MID in _deleted(h) and NOTICE not in _deleted(h)
        assert (NOTICE, [hide]) in _marks(h), "у нажатого остаётся «Скрыть»"


async def test_a_person_who_moved_on_during_the_start_keeps_the_menu(sockdir):
    entered, release, slow = _slow(RUN)
    async with _on(sockdir) as h:
        _upd(h).reset("fleet_start").answer_with("fleet_start", slow)
        pressed = asyncio.create_task(h.press(BEGIN))
        await until(entered.is_set)
        await h.press(Menu(action="main"))
        release.set()
        await pressed
        assert await _note(h) is not None and MID not in _deleted(h)


# ── повторить ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("press", [RETRY, OLD_RETRY], ids=["retry", "old-section"])
async def test_a_retry_with_a_run_goes_as_the_start(sockdir, press):
    async with _on(sockdir) as h:
        await h.press(press)
        assert len(_upd(h).calls_of("fleet_retry")) == 1 and _upd(h).calls_of("fleet_start") == []
        assert await _note(h) is not None and MID in _deleted(h) and h.answers == [("", False)]


@pytest.mark.parametrize("press", [RETRY, OLD_RETRY], ids=["retry", "old-section"])
async def test_a_retry_without_a_run_leaves_no_message_and_says_so_on_the_screen(sockdir, press):
    async with _on(sockdir) as h:
        _upd(h).reset("fleet_retry").answer("fleet_retry", None)
        await h.press(press)
        deleted = [m for m in h.s.tg.sent if m.__api_method__ in ("deleteMessage", "deleteMessages")]
        assert deleted, "сообщение «запускаю» ушло"
        assert h.shown == SHOWN and h.answers == [(words.AGAIN, False)]
        await _line(h)
        assert _sent(h) == [words.STARTING, "tpl-started"], "ожидания нет"


async def test_a_retry_from_the_report_brings_the_screen_as_a_new_menu_with_the_words(sockdir):
    async with _on(sockdir) as h:
        _upd(h).reset("fleet_retry").answer("fleet_retry", None)
        await _press_with(h, RETRY.pack(), RETRY.pack())
        assert _sent(h)[-1] == SHOWN and h.answers == [(words.AGAIN, False)] and (NOTICE, []) in _marks(h)


@pytest.mark.parametrize("refusal, said", [(("busy", {"why": "links"}), fail(words.LINKS)),
                                           (("failed", {"why": "changed"}), fail(words.CHANGED))])
async def test_a_refused_retry_is_said_in_its_message(sockdir, refusal, said):
    async with _on(sockdir) as h:
        _upd(h).reset("fleet_retry").refuse("fleet_retry", *refusal)
        await h.press(RETRY)
        assert _edits(h) == [said] and h.answers == [("", False)]


# ── повторить шлюз, не уведомлять ────────────────────────────────────────────
async def test_a_gateway_retry_drops_only_its_button_and_says_so(sockdir):
    async with _on(sockdir) as h:
        press, hide = fleet.gateway(3).pack(), HIDE
        await _press_with(h, press, press, hide)
        assert _upd(h).calls_of("fleet_gw_retry") == [{"slot": 3}]
        assert _marks(h) == [(NOTICE, [hide])] and h.answers == [(words.GW_AGAIN, False)]


@pytest.mark.parametrize("refusal, said", [(("busy", {"why": "running"}), words.RUNNING),
                                           (("busy", {"why": "installing"}), words.INSTALLING),
                                           (("failed", {"why": "nothing"}), words.GW_NOTHING)])
async def test_a_refused_gateway_retry_is_a_window_and_keeps_the_button(sockdir, refusal, said):
    async with _on(sockdir) as h:
        _upd(h).reset("fleet_gw_retry").refuse("fleet_gw_retry", *refusal)
        await _press_with(h, fleet.gateway(3).pack(), fleet.gateway(3).pack())
        assert h.answers == [(toast_cap(said), True)] and _marks(h) == []


async def test_a_silent_host_on_the_gateway_retry_goes_to_the_entry(sockdir):
    async with _on(sockdir) as h:
        _upd(h).reset("fleet_gw_retry").refuse("fleet_gw_retry", "unavailable", HOST_SILENT)
        await _press_with(h, fleet.gateway(3).pack(), fleet.gateway(3).pack())
        assert h.answers == [(errors.toast("host"), True)]


async def test_mute_drops_its_button_and_keeps_the_update_and_hide(sockdir):
    async with _on(sockdir) as h:
        mute, update, hide = UpdateCB(action=fleet.MUTE).pack(), UpdateCB(action=fleet.OPEN, tag=TAG).pack(), HIDE
        await _press_with(h, mute, update, mute, hide)
        assert _upd(h).calls_of("mute") == [{"on": True}]
        assert _marks(h) == [(NOTICE, [update, hide])] and h.answers == [(words.MUTED, False)]


# ── «В меню» ─────────────────────────────────────────────────────────────────
async def test_menu_brings_the_main_anew_and_takes_the_menu_button_off_the_other_reports(sockdir):
    async with _on(sockdir) as h:
        await h.s.db.run(windows.turn, UID, 600, "2026-11-01T11:00:00+00:00")
        menu = UpdateCB(action=fleet.MENU).pack()
        await _press_with(h, menu, menu)
        assert (600, []) in _marks(h) and NOTICE in _deleted(h) and 600 not in _deleted(h), "итог прочитан — уходит он один"
        assert _sent(h) == [MAIN], "главная новым меню"
        assert await h.s.db.run(windows.turn, UID, None, "") == [], "окон чата больше не помнится"
