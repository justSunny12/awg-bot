"""«⏸️ Пауза» пользователя над подставным агентом.

Пресет: одно действие `subscription.pause` от человека чата, профиль — из ответа входа (номер в кнопке не в счёт), дни —
из кнопки; удача закрывает диалог выбора — второе нажатие пресета — ответ устаревшей кнопки без второго действия, а
пришедшее, пока первое ждёт агента, — молча, без главной рядом с итогом первого; отказ агента (`busy`, `timeout`) оставляет диалог живым — повтор проходит.
Пресет и «✏️ Другое» без открытого выбора дней — устаревшая кнопка. Отказ `no_pause`: слова — по подписке,
прочитанной после отказа (истекла; дней нет; иначе кнопка устарела), окном, затем экран подписки на месте; у ввода
числом — отказ слоем на экране подписки, с числами правил. «взять паузу», когда поставить нельзя, — отказ окном, экран
и диалог прежние. Ввод: не число, 0, больше счёта — тот же ввод с причиной, без действия, диалог жив; верное число — одно действие, диалог закрыт. Аварийный код: выход письмом выключен — код не
выпускается; включён — после паузы, отдельным сообщением с адресом, кодом и одной «Скрыть»; не выпустился — об этом
сообщение (при любом отказе), пауза и экран остаются; выключили, пока человек выбирал дни, — то же сообщение; Telegram
недоступен — сообщение с кодом повторяется, код второй раз не выпускается; отказ чтения выхода письмом до паузы — паузы нет. Ответ о паузе
потерялся (`no_pause`, а подписка после отказа — со своей паузой, `can_resume`): при включённом выходе письмом вместе с
отказом выпускается код; без своей паузы — кода нет. Ввод числа берёт диалог: два числа подряд, в том числе
параллельно, — одна пауза; отказ агента (`busy`, `timeout`) оставляет ввод живым. Пропавший профиль при чтении после
`no_pause` — всплывашка «профиля нет».

Цена ошибки: двойной тап ставит паузу дважды; пауза ставится чужому профилю по старой кнопке; пользователь, у кого
Telegram идёт только через VPN, ставит паузу без кода выхода и не узнаёт об этом — бот для него пропадает до конца
паузы; «пауза недоступна» говорит не то, почему.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import replace
from typing import Any

import pytest

from awgbot.agent.subscription.model import NO_PAUSE, Sub
from awgbot.agent.users.model import NO_PROFILE
from awgbot.bot.handlers.client.subscriptions import common
from awgbot.proto.errors import ApiError
from awgbot.bot import dialog
from awgbot.bot.callbacks import PauseCB
from awgbot.bot.handlers.client.subscriptions import pause
from awgbot.bot.keyboards.common import hide_only
from awgbot.bot.states import PauseDays
from awgbot.bot.tg import pace
from awgbot.render.subscriptions import pause as words
from awgbot.render.subscriptions import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._agent import LIMIT_S, until
from tests5.bot._entry import entry
from tests5.bot.subscriptions._stand import (BOX, CODE, DONE, ME, OPEN, P, PAUSED_SUB, RULES, WHERE_OFF, WHERE_ON,
                                             WHO, answers, calls, card_now, dispatcher, edits, fsm,
                                             ops, press, refused, say, section, stale_said)
from tests5.kit.tg import net, ok

ASK = PauseCB(action="ask", ref=P)
OTHER = PauseCB(action="other", ref=P)
EXPIRED = replace(OPEN, status="expired", left_s=0, can_pause=False)
SPENT_YEAR = replace(OPEN, kind="year", pause_balance=0, can_pause=False)
SPENT_MONTH = replace(OPEN, pause_balance=0, can_pause=False)
FOREVER = replace(OPEN, kind="never", end=None, end_shown=None, left_s=0, can_pause=False)
# подписка после отказа и слова окна
WHY: dict[str, tuple[Sub, str]] = {
    "expired": (EXPIRED, words.EXPIRED),
    "no_days_year": (SPENT_YEAR, words.NO_DAYS_YEAR),
    "no_days_month": (SPENT_MONTH, words.NO_DAYS),
    "running": (PAUSED_SUB, Toast.stale),
    "forever": (FOREVER, Toast.stale),
}
# подписка после отказа и отказ ввода
WHY_TYPED: dict[str, tuple[Sub, str]] = {
    "expired": (EXPIRED, words.EXPIRED),
    "no_days_year": (SPENT_YEAR, words.no_days(RULES.pause_month_days, RULES.pause_total_days)),
    "no_days_month": (SPENT_MONTH, words.no_days(RULES.pause_month_days, RULES.pause_total_days)),
    "running": (PAUSED_SUB, words.UNAVAILABLE),
}


def pick(days: int = 7, ref: int = P) -> PauseCB:
    return PauseCB(action="pick", ref=ref, days=days)


def _after_pause(fakes: Any, after: Sub) -> None:
    """До паузы подписка открыта, после первого вызова паузы — `after`."""
    fakes.current = lambda: after if fakes.sub.calls_of("pause") else OPEN


# ── пресет ──────────────────────────────────────────────────────────────────
async def test_a_preset_pauses_once_the_own_profile_for_the_days_of_the_button(sockdir):
    """Кнопки несут номер чужого профиля (переслано, сменился): действие — по своему, из ответа входа."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        _after_pause(fakes, PAUSED_SUB)
        dp = dispatcher(s)
        await press(s, dp, PauseCB(action="ask", ref=99))
        s.tg.sent.clear()
        await press(s, dp, pick(14, ref=99))
        assert fakes.sub.calls_of("pause") == [{"profile": P, "days": 14}]
        assert [a for op, a in s.agent.actors if op == "subscription.pause"] == [ME]
        assert len(s.agent.keys) == 1, "выход письмом выключен — второго действия (кода) нет"
        shown, said = edits(s), answers(s)
        assert said == [(words.paused(DONE.reserved_days), False)], "итог паузы — всплывашкой, не окном"
        assert shown == [await card_now(s, dp)], "экран подписки на месте, слоя нет"
        assert await fsm(s, dp).get_data() == {}, "диалог выбора закрыт"


async def test_a_second_press_of_the_preset_after_the_pause_is_a_stale_button(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        _after_pause(fakes, PAUSED_SUB)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        await press(s, dp, pick())
        s.tg.sent.clear()
        await press(s, dp, pick())
        assert len(fakes.sub.calls_of("pause")) == 1, "двойной тап — одна пауза"
        assert stale_said(s)


async def test_a_second_press_while_the_first_waits_for_the_agent_acts_nothing(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        entered, go = threading.Event(), threading.Event()

        def held(**_: Any) -> Any:
            entered.set()
            go.wait(LIMIT_S)
            return DONE
        fakes.sub.reset("pause").answer_with("pause", held)
        first = asyncio.ensure_future(press(s, dp, pick()))
        try:
            await until(entered.is_set)
            s.tg.sent.clear()
            await press(s, dp, pick())
            assert answers(s) == [(None, None)] and s.main == [], "второе живое меню рядом с итогом первого"
        finally:
            go.set()
            await first
        assert len(fakes.sub.calls_of("pause")) == 1


@pytest.mark.parametrize("refusal", ["busy", "timeout"])
async def test_a_refused_pause_keeps_the_dialog_and_the_repeat_goes(sockdir, refusal):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("pause").refuse("pause", refusal, {}).answer("pause", DONE)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        await press(s, dp, pick())
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{pause.PAUSE}:{P}", "отказ оставил диалог живым"
        await press(s, dp, pick())
        assert [c["days"] for c in fakes.sub.calls_of("pause")] == [7, 7]
        assert s.main == [], "ни одно нажатие не ушло в устаревшие"
        assert await fsm(s, dp).get_data() == {}


@pytest.mark.parametrize("data", [pick(), OTHER], ids=["pick", "other"])
async def test_a_preset_or_other_without_the_open_choice_is_stale_and_acts_nothing(sockdir, data):
    """Выбор дней не открыт (перезапуск бота, кнопка старого сообщения): ни паузы, ни приглашения к вводу."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, data)
        assert stale_said(s)
        assert fakes.sub.calls_of("pause") == [] and s.agent.keys == []
        assert await fsm(s, dp).get_state() is None


async def test_the_choice_and_the_input_are_layers_over_the_card_read_once(sockdir):
    """Слой и экран под ним — по одним и тем же чтениям; «Отмена» возвращает экран и закрывает диалог."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        host = await card_now(s, dp)
        reads = len(fakes.sub.calls_of("get"))
        await press(s, dp, ASK)
        await press(s, dp, OTHER)
        assert len(fakes.sub.calls_of("get")) == reads + 2, "по одному чтению подписки на слой"
        assert [e.partition(rich.HR)[0] for e in edits(s)] == [host, host], "под слоем — экран подписки как есть"
        s.tg.sent.clear()
        await press(s, dp, common.CANCEL)
        assert edits(s) == [host] and await fsm(s, dp).get_state() is None
        assert await fsm(s, dp).get_data() == {}, "после «Отмены» пресет прежнего слоя — устаревшая кнопка"


# ── нельзя поставить ───────────────────────────────────────────────────────
@pytest.mark.parametrize("case", sorted(WHY))
async def test_no_pause_from_the_agent_is_said_by_the_subscription_read_after_it(sockdir, case):
    after, said = WHY[case]
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("pause").refuse("pause", "failed", {"why": NO_PAUSE})
        _after_pause(fakes, after)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        s.tg.sent.clear()
        await press(s, dp, pick())
        got, shown = answers(s), edits(s)
        assert got == [(toast_cap(said), True)], f"{case}: слова — по подписке после отказа, окном"
        assert shown == [await card_now(s, dp)], "на месте выбора — нынешний экран подписки"
        assert len(fakes.sub.calls_of("pause")) == 1 and await fsm(s, dp).get_data() == {}


@pytest.mark.parametrize("case", ["expired", "no_days_year", "no_days_month", "running"])
async def test_the_pause_word_when_it_cannot_pause_is_a_refusal_and_nothing_changes(sockdir, case):
    """Слово с прежнего экрана: окном почему, экран и открытый диалог другого экрана — прежние."""
    now, said = WHY[case]
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.current = lambda: now
        dp = dispatcher(s)
        await dialog.opened(fsm(s, dp), "other", 5)
        before = await fsm(s, dp).get_data()
        await press(s, dp, ASK)
        assert answers(s) == [(toast_cap(said), True)]
        assert edits(s) == [] and calls(s, "sendMessage") == []
        assert await fsm(s, dp).get_data() == before, "диалог другого экрана не погашен"


# ── ввод числом ─────────────────────────────────────────────────────────────
async def _to_input(s: Any, dp: Any) -> None:
    await press(s, dp, ASK)
    await press(s, dp, OTHER)
    assert await fsm(s, dp).get_state() == PauseDays.value.state
    s.tg.sent.clear()


@pytest.mark.parametrize("typed", ["abc", "0", str(OPEN.pause_balance + 1), "-3", "2.5"])
async def test_a_bad_number_asks_again_and_acts_nothing(sockdir, typed):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await _to_input(s, dp)
        await say(s, dp, typed)
        most = OPEN.pause_balance
        got = edits(s)
        assert got == [refused(await card_now(s, dp), words.bad_days(most), *words.number(most))], "тот же ввод с причиной"
        assert fakes.sub.calls_of("pause") == [] and s.agent.keys == []
        assert await fsm(s, dp).get_state() == PauseDays.value.state, "ввод ждёт дальше"
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{pause.PAUSE}:{P}", "переспрос оставил диалог живым"
        s.tg.sent.clear()
        await say(s, dp, str(OPEN.pause_balance))
        assert fakes.sub.calls_of("pause") == [{"profile": P, "days": OPEN.pause_balance}], "весь счёт — можно"
        assert await fsm(s, dp).get_data() == {} and await fsm(s, dp).get_state() is None


async def test_a_good_number_pauses_once_and_the_card_comes_with_the_outcome(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        _after_pause(fakes, PAUSED_SUB)
        dp = dispatcher(s)
        await _to_input(s, dp)
        await say(s, dp, "3")
        shown = edits(s)
        assert fakes.sub.calls_of("pause") == [{"profile": P, "days": 3}] and len(s.agent.keys) == 1
        host = await card_now(s, dp)
        assert shown == [rich.marked(host, terms.STATE)] != [host], "новое состояние подсвечено"
        assert await fsm(s, dp).get_state() is None and await fsm(s, dp).get_data() == {}, "ввод закрыт"
        await say(s, dp, "3")
        assert len(fakes.sub.calls_of("pause")) == 1, "диалог закрыт: второе число паузу не ставит"


@pytest.mark.parametrize("case", sorted(WHY_TYPED))
async def test_no_pause_on_input_is_a_refusal_over_the_card(sockdir, case):
    after, said = WHY_TYPED[case]
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("pause").refuse("pause", "failed", {"why": NO_PAUSE})
        _after_pause(fakes, after)
        dp = dispatcher(s)
        await _to_input(s, dp)
        await say(s, dp, "3")
        shown = edits(s)
        assert shown == [refused(await card_now(s, dp), said)], f"{case}: отказ — по подписке после него"
        assert await fsm(s, dp).get_state() is None


async def test_no_pause_already_at_the_input_read_says_why_without_an_action(sockdir):
    """Пока шёл ввод, подписка истекла: действия нет, слоем — почему."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await _to_input(s, dp)
        fakes.current = lambda: EXPIRED
        await say(s, dp, "3")
        assert fakes.sub.calls_of("pause") == []
        shown = edits(s)
        assert shown == [refused(await card_now(s, dp), words.EXPIRED)]


async def test_no_days_on_input_takes_the_numbers_from_the_rules(sockdir):
    """Числа правил — из ответа агента: правила иные — и слова иные."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("rules").answer("rules", replace(RULES, pause_month_days=5, pause_total_days=40))
        dp = dispatcher(s)
        await _to_input(s, dp)
        fakes.current = lambda: SPENT_MONTH
        await say(s, dp, "3")
        shown = edits(s)
        assert shown == [refused(await card_now(s, dp), words.no_days(5, 40))]


# ── аварийный код ───────────────────────────────────────────────────────────
async def test_without_the_mail_exit_no_code_is_issued(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        await press(s, dp, pick())
        assert fakes.sub.calls_of("resume_code") == [] and calls(s, "sendMessage") == []


async def test_with_the_mail_exit_the_code_comes_after_the_pause_with_one_hide(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s, where=WHERE_ON)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        await press(s, dp, pick())
        assert ops(s, "subscription.pause", "subscription.resume_code") == ["subscription.pause",
                                                                            "subscription.resume_code"]
        assert fakes.sub.calls_of("resume_code") == [{"profile": P}]
        sent = calls(s, "sendMessage")
        assert [(m.text, m.reply_markup) for m in sent] == [(words.emergency_code(BOX, CODE), hide_only())]


async def test_with_the_mail_exit_the_code_follows_a_typed_number_too(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s, where=WHERE_ON)
        dp = dispatcher(s)
        await _to_input(s, dp)
        await say(s, dp, "3")
        assert fakes.sub.calls_of("resume_code") == [{"profile": P}]
        assert calls(s, "sendMessage")[-1].text == words.emergency_code(BOX, CODE)


@pytest.mark.parametrize("name, data", [("busy", {}), ("failed", {"why": "shown_once"}), ("timeout", {})],
                         ids=["busy", "shown_once", "timeout"])
async def test_a_code_not_issued_is_said_and_the_pause_and_the_card_stay(sockdir, name, data):
    """Любой отказ выпуска кода — сообщение, что письмом паузу не снять: молчание оставило бы человека без выхода."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s, where=WHERE_ON)
        fakes.sub.reset("resume_code").refuse("resume_code", name, data)
        _after_pause(fakes, PAUSED_SUB)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        s.tg.sent.clear()
        await press(s, dp, pick())
        sent, shown = calls(s, "sendMessage"), edits(s)
        assert [(m.text, m.reply_markup) for m in sent] == [(words.CODE_FAILED, hide_only())]
        assert shown == [await card_now(s, dp)], "экран с идущей паузой"
        assert len(fakes.sub.calls_of("pause")) == 1 and fakes.sub.calls_of("resume") == []


@pytest.mark.parametrize("typed", [False, True], ids=["preset", "typed"])
async def test_the_mail_exit_turned_off_after_the_choice_was_shown_is_said(sockdir, typed):
    """Слой выбора обещал выход письмом и о Telegram не предупреждал — молчать о его пропаже нельзя."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s, where=WHERE_ON)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        if typed:
            await press(s, dp, OTHER)
        fakes.mail.reset("resume_where").answer("resume_where", WHERE_OFF)
        await (say(s, dp, "3") if typed else press(s, dp, pick()))
        assert len(fakes.sub.calls_of("pause")) == 1 and fakes.sub.calls_of("resume_code") == []
        last = calls(s, "sendMessage")[-1]
        assert (last.text, last.reply_markup) == (words.CODE_FAILED, hide_only())


async def test_the_message_with_the_code_is_repeated_and_the_code_is_issued_once(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s, where=WHERE_ON)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        slept: list[float] = []

        async def sleep(seconds: float) -> None:
            slept.append(seconds)
        pace.of(s.bot).sleep = sleep
        s.tg.reset("sendMessage").on("sendMessage", net(connect=False), net(connect=False), ok(True))
        await press(s, dp, pick())
        assert [m.text for m in calls(s, "sendMessage")] == [words.emergency_code(BOX, CODE)] * 3
        assert len(fakes.sub.calls_of("resume_code")) == 1 and len([x for x in slept if x >= pace.NET_LOW_S]) == 2


async def test_a_refused_mail_exit_read_before_the_pause_sets_no_pause(sockdir):
    """Выход письмом не прочитан — паузы нет: иначе код молча не выпустился бы; диалог жив — повтор проходит."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s, where=WHERE_ON)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        fakes.mail.reset("resume_where").refuse("resume_where", "busy", {}).answer("resume_where", WHERE_ON)
        await press(s, dp, pick())
        assert fakes.sub.calls_of("pause") == [] and fakes.sub.calls_of("resume_code") == []
        await press(s, dp, pick())
        assert len(fakes.sub.calls_of("pause")) == 1 and len(fakes.sub.calls_of("resume_code")) == 1


# ── ответ о паузе потерялся ─────────────────────────────────────────────────
@pytest.mark.parametrize("after, issued", [(PAUSED_SUB, True), (EXPIRED, False)], ids=["own_pause", "no_own_pause"])
async def test_a_lost_pause_answer_issues_the_code_with_the_refusal(sockdir, after, issued):
    """Агент записал паузу, ответ не дошёл, человек нажал снова — `no_pause`; своя пауза уже идёт: код выпускается
    вместе с отказом и экраном, иначе выйти письмом было бы нечем. Своей паузы нет — кода нет."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s, where=WHERE_ON)
        fakes.sub.reset("pause").refuse("pause", "failed", {"why": NO_PAUSE})
        _after_pause(fakes, after)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        s.tg.sent.clear()
        await press(s, dp, pick())
        shown, sent = edits(s), [(m.text, m.reply_markup) for m in calls(s, "sendMessage")]
        assert shown == [await card_now(s, dp)], "экран подписки на месте"
        assert fakes.sub.calls_of("resume_code") == ([{"profile": P}] if issued else [])
        assert sent == ([(words.emergency_code(BOX, CODE), hide_only())] if issued else [])


@pytest.mark.parametrize("after, issued", [(PAUSED_SUB, True), (EXPIRED, False)], ids=["own_pause", "no_own_pause"])
async def test_a_lost_pause_answer_on_input_issues_the_code_too(sockdir, after, issued):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s, where=WHERE_ON)
        fakes.sub.reset("pause").refuse("pause", "failed", {"why": NO_PAUSE})
        _after_pause(fakes, after)
        dp = dispatcher(s)
        await _to_input(s, dp)
        await say(s, dp, "3")
        sent, shown = [m.text for m in calls(s, "sendMessage")], edits(s)
        why = words.UNAVAILABLE if issued else words.EXPIRED
        assert shown == [refused(await card_now(s, dp), why)]
        assert (words.emergency_code(BOX, CODE) in sent) is issued
        assert len(fakes.sub.calls_of("resume_code")) == int(issued)


async def test_a_lost_pause_answer_without_the_mail_exit_issues_no_code(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("pause").refuse("pause", "failed", {"why": NO_PAUSE})
        _after_pause(fakes, PAUSED_SUB)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        await press(s, dp, pick())
        assert fakes.sub.calls_of("resume_code") == [] and calls(s, "sendMessage") == []


async def test_a_vanished_profile_after_no_pause_is_the_no_profile_toast(sockdir):
    """Подписка после отказа не читается — профиля нет: та же всплывашка раздела, а не внутренняя ошибка."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("pause").refuse("pause", "failed", {"why": NO_PAUSE})

        def get(profile: int) -> Any:
            if fakes.sub.calls_of("pause"):
                raise ApiError("failed", {"why": NO_PROFILE})
            return OPEN
        fakes.sub.reset("get").answer_with("get", get)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        s.tg.sent.clear()
        await press(s, dp, pick())
        assert answers(s) == [(toast_cap(common.GONE[NO_PROFILE]), True)]
        assert edits(s) == [] and calls(s, "sendMessage") == []


# ── ввод берёт диалог ───────────────────────────────────────────────────────
async def test_two_numbers_in_a_row_pause_once(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await _to_input(s, dp)
        entered, go = threading.Event(), threading.Event()

        def held(**_: Any) -> Any:
            entered.set()
            go.wait(LIMIT_S)
            return DONE
        fakes.sub.reset("pause").answer_with("pause", held)
        first = asyncio.ensure_future(say(s, dp, "3"))
        try:
            await until(entered.is_set)
            await say(s, dp, "4")
        finally:
            go.set()
            await first
        assert fakes.sub.calls_of("pause") == [{"profile": P, "days": 3}], "второе число — не вторая пауза"


@pytest.mark.parametrize("refusal", ["busy", "timeout"])
async def test_a_refused_typed_pause_keeps_the_input_and_the_repeat_goes(sockdir, refusal):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        fakes.sub.reset("pause").refuse("pause", refusal, {}).answer("pause", DONE)
        dp = dispatcher(s)
        await _to_input(s, dp)
        await say(s, dp, "3")
        assert await fsm(s, dp).get_state() == PauseDays.value.state
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{pause.PAUSE}:{P}", "отказ оставил ввод живым"
        await say(s, dp, "3")
        assert [c["days"] for c in fakes.sub.calls_of("pause")] == [3, 3]
        assert await fsm(s, dp).get_state() is None


@pytest.mark.parametrize("typed", [False, True], ids=["button", "number"])
async def test_a_failed_show_of_the_outcome_does_not_leave_the_pause_without_its_code(sockdir, typed):
    """Пауза уже идёт, а экран не встал (Telegram не ответил): код выхода всё равно выпущен и отправлен."""
    async with entry(sockdir, WHO) as s:
        fakes = await section(s, where=WHERE_ON)
        dp = dispatcher(s)
        await press(s, dp, ASK)
        if typed:
            await press(s, dp, OTHER)

        def paused(**_: Any) -> Any:
            for method in ("editMessageText", "sendRichMessage"):
                s.tg.reset(method).on(method, net(connect=True))
            return DONE
        fakes.sub.reset("pause").answer_with("pause", paused)
        await (say(s, dp, "3") if typed else press(s, dp, pick()))
        assert len(fakes.sub.calls_of("resume_code")) == 1
        assert words.emergency_code(BOX, CODE) in [m.text for m in calls(s, "sendMessage")]
