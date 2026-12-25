"""Действия раздела дважды и без ответа: два одновременных нажатия кнопки действия — один вызов агента (диалог берётся
до вызова), два одновременных ввода имени, лимитов и даты окончания — одна запись; подтверждение без открытого
экрана (кнопка старого сообщения) — ни одного; продление и заведение профиля без ответа агента — диалог не
возвращается, на месте нажатого — цель, прочитанная заново, с итогом «⚠️ …»; «🔁 Новое приглашение» — одно нажатое
сообщение — один код; «⏱ Продлить» уведомления — экран продления новым живым меню, «Отмена» — в «Истекают»; профиля
нет — всплывашка и главная.

Цена ошибки: двойной тап или двойная отправка ввода продлевает или пишет дважды, удаляет или блокирует повторно;
кнопка из старого сообщения удаляет профиль без подтверждения; потерянный ответ и повтор срока заводят второй
профиль или продлевают второй раз; второй код гасит уже показанный; кнопка уведомления отвечает «устарела».
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from aiogram.dispatcher.event.bases import SkipHandler

from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot import dialog, errors, routers
from awgbot.bot.callbacks import ClientCB, Menu, NoteCB, PeriodCB, PresetCB
from awgbot.bot.handlers.admin.profiles import create as create_handler
from awgbot.bot.handlers.admin.profiles import edit as edit_handler
from awgbot.bot.keyboards.profiles import extend as extend_kb
from awgbot.bot.keyboards.profiles import period as period_kb
from awgbot.proto.errors import ApiError
from awgbot.render import chat
from awgbot.render.profiles import create as create_words
from awgbot.render.profiles import period as period_words
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.profiles import test_after as after
from tests5.bot.profiles import test_create as made
from tests5.bot.profiles import test_edit as edit_t
from tests5.bot.profiles import test_extend as ext
from tests5.bot.profiles.test_after import ANEW, HERE, OPENED, P, UID, screens  # noqa: F401 — фикстура
from tests5.bot.profiles.test_edit import mains  # noqa: F401 — фикстура

# кнопка действия → вызов агента
ACTS = {HERE["block"]: "people.block", HERE["unblock"]: "people.unblock", HERE["devs"]: "users.limit_put",
        HERE["traffic"]: "traffic.limit_profile_put", ANEW["extend"]: "subscription.extend",
        ANEW["resume"]: "subscription.resume", ANEW["delete"]: "people.remove"}
CONFIRMS = (HERE["block"], HERE["unblock"], ANEW["delete"])
UNSURE = [(ApiError("timeout", {}), "timeout"), (ApiError("failed", {"why": "interrupted"}), "interrupted"),
          (ApiError("unavailable", {"why": "closed"}), "timeout")]


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


def _ctx(s, dp) -> Any:
    return dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)


def _ops(s, op: str) -> int:
    return sum(1 for o, _ in s.agent.actors if o == op)


def _answers(s) -> list[Any]:
    return [m for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]


@pytest.mark.parametrize("data", list(ACTS), ids=list(ACTS.values()))
async def test_two_presses_at_once_are_one_call(sockdir, screens, data):
    async with entry(sockdir) as s:
        await after._section(s)
        dp = _dp(s)
        await dialog.opened(_ctx(s, dp), OPENED[data], P)
        await asyncio.gather(dp.feed_update(s.bot, s.presses(UID, data, mid=after.MID)),
                             dp.feed_update(s.bot, s.presses(UID, data, mid=after.MID)))
        assert _ops(s, ACTS[data]) == 1


# ввод → (кнопки до приглашения, вызов агента)
INPUTS = {"name": ([ClientCB(action="edit_name", client_id=P)], "users.name_put"),
          "cli_devs": ([ClientCB(action="edit_limit", client_id=P), PresetCB(kind="cli_devs", ref=P, val=-1)],
                       "users.limit_put"),
          "cli_traffic": ([ClientCB(action="edit_traffic", client_id=P), PresetCB(kind="cli_traffic", ref=P, val=-1)],
                          "traffic.limit_profile_put")}


def _sends(s) -> list[str]:
    return [m.text for m in s.tg.sent if m.__api_method__ == "sendMessage"]


@pytest.mark.parametrize("kind", list(INPUTS))
async def test_two_inputs_at_once_are_one_write_and_one_outcome(sockdir, mains, kind):
    async with entry(sockdir) as s:
        await edit_t._section(s)
        dp = _dp(s)
        presses, op = INPUTS[kind]
        for data in presses:
            await edit_t._press(s, dp, data)
        said = "Ксения" if kind == "name" else "7"
        s.tg.sent.clear()
        await asyncio.gather(dp.feed_update(s.bot, s.says(UID, said)), dp.feed_update(s.bot, s.says(UID, said)))
        assert _ops(s, op) == 1
        # второе сообщение диалога уже не находит и молчит: ни главной поверх итога, ни второго экрана правки
        assert len(_sends(s)) == 1 and not mains, _sends(s)


@pytest.mark.parametrize("handler", [edit_handler.on_limit_input, edit_handler.on_traffic_input])
async def test_an_input_let_in_before_the_first_one_closed_the_dialog_draws_no_main(sockdir, mains, handler):
    """Маршрут видел диалог открытым, а к обработчику первое сообщение его уже закрыло, экран свой ещё не показав."""
    async with entry(sockdir) as s:
        await edit_t._section(s)
        dp = _dp(s)
        typed = s.says(UID, "7").message.as_(s.bot)
        with pytest.raises(SkipHandler):
            await handler(typed, _ctx(s, dp), s.db, s.link)
        assert _sends(s) == [] and not mains


async def test_two_end_dates_at_once_are_one_write_and_no_second_outcome(sockdir, made_mains):
    async with entry(sockdir) as s:
        sub = await ext._section(s, [])
        dp = _dp(s)
        await ext._press(s, dp, ClientCB(action="edit_period", client_id=P))
        await dp.feed_update(s.bot, s.says(UID, "01.09.2027 08:30"))
        s.tg.sent.clear()
        await asyncio.gather(dp.feed_update(s.bot, s.says(UID, "15.10.2027")),
                             dp.feed_update(s.bot, s.says(UID, "15.10.2027")))
        assert len(sub.calls_of("dates_put")) == 1
        texts = _sends(s)
        assert len(texts) == 1 and made.SCREEN[0] not in texts, texts
        assert not [t for t in texts if period_words.PERIOD_NO_START in t]


async def test_two_end_buttons_at_once_are_one_write_and_no_second_outcome(sockdir, made_mains):
    async with entry(sockdir) as s:
        sub = await ext._section(s, [])
        dp = _dp(s)
        await ext._press(s, dp, ClientCB(action="edit_period", client_id=P))
        await dp.feed_update(s.bot, s.says(UID, "01.09.2027 08:30"))
        never = ClientCB(action=period_kb.action(period_kb.NEVER, period_kb.END), client_id=P)
        await asyncio.gather(ext._press(s, dp, never), ext._press(s, dp, never))
        assert len(sub.calls_of("dates_put")) == 1
        # второе нажатие диалога уже не находит и молчит: ни главной вместо итога, ни слов «начало не задано»
        texts = [getattr(m, "text", None) or "" for m in s.tg.sent]
        assert made.SCREEN[0] not in texts and not [t for t in texts if period_words.PERIOD_NO_START in t]


@pytest.mark.parametrize("data", CONFIRMS, ids=[ACTS[d] for d in CONFIRMS])
async def test_a_confirmation_without_its_open_screen_does_nothing(sockdir, screens, data):
    async with entry(sockdir) as s:
        await after._section(s)
        await _dp(s).feed_update(s.bot, s.presses(UID, data, mid=after.MID))
        assert _ops(s, ACTS[data]) == 0 and len(_answers(s)) == 1


async def test_a_partial_delete_leaves_the_retry_alive(sockdir, screens):
    from awgbot.agent.people.model import Kept, Removed
    async with entry(sockdir) as s:
        await after._section(s)
        fakes = {name: found for name, _, found in s.agent._modules}
        fakes["people"].reset("remove").answer("remove", Removed(done=False, kept=[Kept(device=1, name="x")], gone=[]))
        dp = _dp(s)
        await dialog.opened(_ctx(s, dp), OPENED[ANEW["delete"]], P)
        for _ in range(2):
            await dp.feed_update(s.bot, s.presses(UID, ANEW["delete"], mid=after.MID))
        assert _ops(s, "people.remove") == 2


@pytest.mark.parametrize("refusal,kind", UNSURE, ids=["timeout", "interrupted", "closed"])
async def test_an_extension_without_an_answer_is_the_target_with_the_line_and_no_dialog(sockdir, refusal, kind):
    async with entry(sockdir) as s:
        sub = await ext._section(s, ["month"])
        sub.reset("extend").raises("extend", refusal)
        dp = _dp(s)
        await ext._press(s, dp, ClientCB(action="extend", client_id=P))
        s.tg.sent.clear()
        term = PeriodCB(kind="month", ctx=extend_kb.EXTEND, ref=P, keep=1)
        await ext._press(s, dp, term)
        edits = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert edits and edits[0].text.split("\n")[0] == errors.line(kind)
        assert _answers(s)[0].text == toast_cap(errors.toast(kind)) and _answers(s)[0].show_alert
        await ext._press(s, dp, term)                    # повтор срока — кнопка устарела, второго продления нет
        assert len(sub.calls_of("extend")) == 1 and chat.STALE_MENU in [m.text for m in _answers(s)]


@pytest.mark.parametrize("refusal,kind", UNSURE, ids=["timeout", "interrupted", "closed"])
async def test_a_creation_without_an_answer_is_the_list_with_the_line_and_no_wizard(sockdir, monkeypatch, made_mains,
                                                                                    refusal, kind):
    async with entry(sockdir) as s:
        people, _ = await made._section(s, monkeypatch)
        dp = _dp(s)
        await made._wizard(s, dp)
        people.reset("create").raises("create", refusal)
        term = PeriodCB(kind="year", ctx="create", ref=0, keep=1)
        s.tg.sent.clear()
        await made._press(s, dp, term)
        edits = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert edits and edits[0].text == made.SCREEN[0]
        assert _answers(s)[0].text == errors.toast(kind) and _answers(s)[0].show_alert
        assert await _ctx(s, dp).get_state() is None
        await made._press(s, dp, term)                   # мастера нет — второго профиля нет
        assert len(people.calls_of("create")) == 1
        assert toast_cap(create_words.STALE_DIALOG) in [m.text for m in _answers(s)]


@pytest.fixture
def made_mains(monkeypatch) -> None:
    from awgbot.bot.handlers import home

    async def main(**_: Any) -> Any:
        return made.SCREEN
    monkeypatch.setattr(home, "MAINS", {"admin": main})


async def test_two_terms_at_once_create_one_profile(sockdir, monkeypatch, made_mains):
    async with entry(sockdir) as s:
        people, _ = await made._section(s, monkeypatch)
        dp = _dp(s)
        await made._wizard(s, dp)
        term = PeriodCB(kind="year", ctx="create", ref=0, keep=1)
        await asyncio.gather(made._press(s, dp, term), made._press(s, dp, term))
        assert len(people.calls_of("create")) == 1


async def test_two_reissues_of_one_message_at_once_are_one_code(sockdir, monkeypatch, made_mains):
    async with entry(sockdir) as s:
        _, users = await made._section(s, monkeypatch)
        dp = _dp(s)
        regen = ClientCB(action="regen_invite", client_id=P)
        await asyncio.gather(made._press(s, dp, regen), made._press(s, dp, regen))
        assert len(users.calls_of("invite")) == 1
        # второе касание молчит: меню не открывалось, «кнопка устарела» было бы неправдой
        assert chat.STALE_MENU not in [m.text for m in _answers(s)]


@pytest.mark.parametrize("refusal,kind", UNSURE, ids=["timeout", "interrupted", "closed"])
async def test_a_reissue_without_an_answer_is_the_card_with_the_line(sockdir, monkeypatch, made_mains, refusal,
                                                                     kind):
    async with entry(sockdir) as s:
        _, users = await made._section(s, monkeypatch)
        users.reset("invite").raises("invite", refusal)
        await made._press(s, _dp(s), ClientCB(action="regen_invite", client_id=P))
        edits = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert [m.text for m in edits] == [errors.line(kind) + "\n\n" + made.SCREEN[0]]
        assert [m.__api_method__ for m in s.tg.sent if m.__api_method__ in ("sendMessage", "deleteMessage")] == []


async def test_the_extend_button_of_a_notice_opens_the_extension_anew_with_the_way_back_to_expiring(sockdir):
    async with entry(sockdir) as s:
        sub = await ext._section(s, ["month"])
        dp = _dp(s)
        await ext._press(s, dp, NoteCB(kind="extend", ref=P))
        names = [m.__api_method__ for m in s.tg.sent]
        assert names[:3] == ["editMessageReplyMarkup", "answerCallbackQuery", "sendMessage"]
        assert s.tg.sent[0].reply_markup is None and not s.tg.sent[1].text
        rows = s.tg.sent[2].reply_markup.inline_keyboard
        assert rows[-1][0].callback_data == Menu(action="expiring").pack()
        await ext._press(s, dp, PeriodCB(kind="month", ctx=extend_kb.EXTEND, ref=P, keep=1))
        assert len(sub.calls_of("extend")) == 1


async def test_the_extend_button_of_a_notice_without_the_profile_is_the_words_and_the_main(sockdir, made_mains):
    async with entry(sockdir) as s:
        await ext._section(s, ["month"])
        users = {name: found for name, _, found in s.agent._modules}["users"]
        users.reset("get").refuse("get", "failed", {"why": NO_PROFILE})
        await ext._press(s, _dp(s), NoteCB(kind="extend", ref=P))
        assert [(m.__api_method__, getattr(m, "text", None)) for m in s.tg.sent] == [
            ("editMessageReplyMarkup", None), ("answerCallbackQuery", Toast.no_profile), ("sendMessage", made.SCREEN[0])]
        assert s.tg.sent[1].show_alert


def test_the_registry_views_of_the_section_are_the_admins_only():
    from awgbot.bot import screens as registry
    from awgbot.bot.middleware import ADMIN
    for kind in ("cl", "edit", "extend", "expiring"):
        assert (kind, ADMIN) in registry._BUILDERS and (kind, None) not in registry._BUILDERS, kind
    assert create_handler.MADE                  # модуль мастера загружен: его виды не мешают
