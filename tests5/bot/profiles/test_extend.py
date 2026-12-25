"""Период и продление над подставным агентом, слоями: сроки продления — ровно те, что даёт `subscription.extend_kinds`,
в порядке установки (`subscription.kinds`); «∞» у продления нет, у нового профиля — только если «бессрочно» среди видов
установки; даты уходят моментом пояса показа; остаток — из кнопки, «уведомить» — из тумблера. Продление — слой над
экраном, где нажали: карточкой, «🟡» списка или главной; «Отмена» и итог — на нём же, а «🟡», где больше никто не
истекает, уступает карточке. Отказы продления: `debt`, `unlimited` — окно и свежий слой, слой жив; `forever` — слова
таблицы раздела. Кнопки периода без открытого слоя или от другого профиля — «кнопка устарела» без записи. Каждое
действие — от администратора чата, ключ на нажатие.

Цена ошибки: администратор продлевает сроком короче долга отсрочки или бессрочную; дата, введённая по местному
времени, записывается со сдвигом пояса; продление сжигает остаток вопреки тумблеру; старая кнопка меняет период не
того профиля; после продления из списка или с главной администратор оказывается на чужом экране.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.subscription.model import (DEBT, FOREVER, KIND, UNLIMITED, Credit, DatesSet, Extended, KindLabel,
                                             Pause, Sub)
from awgbot.agent.users import api as users_api
from awgbot.bot import dialog, routers
from awgbot.bot.callbacks import CancelCB, ClientCB, PeriodCB
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.profiles import expiring, notify
from awgbot.bot.keyboards.profiles import create as create_kb
from awgbot.bot.keyboards.profiles import extend as kb
from awgbot.bot.keyboards.profiles.roster import EXPIRING
from awgbot.bot.keyboards.profiles.terms import CARD
from awgbot.bot.place import Place
from awgbot.bot.states import EditPeriod
from awgbot.bot.store import meta, nav
from awgbot.proto.types import Moment
from awgbot.render import chat
from awgbot.render.profiles import extend as words
from awgbot.render.profiles import kinds as kinds_words
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.profiles import _card
from tests5.kit.tg import ok

UID, MID, P = 7, 500, _card.P
ME = f"telegram:{UID}"
YEKT = timezone(timedelta(hours=5))
START, END = _card.START, _card.END
KINDS = [KindLabel("year", ""), KindLabel("day", ""), KindLabel("month", "Месяц"), KindLabel("never", ""),
         KindLabel("week", "")]
SUB = _card.SUB
# заблокирован с открытой приостановкой: записанного конца нет, настоящий — отложен
PAUSED = replace(SUB, end=None, pause=Pause(mode="admin_open", since=START, reserved_days=0, until=None, frozen_s=0))
DONE = Extended(end=Moment("2027-10-15T12:00:00+05:00"),
                credit=Credit(kind="month", before=2, after=4, cap=24, reason="credited"))
PROFILE = _card.PROFILE


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


@pytest.fixture(autouse=True)
def cards(monkeypatch) -> _card.Cards:
    return _card.install(monkeypatch)


async def _section(s, offered: list[str], got: Sub = SUB, *, cards: _card.Cards | None = None) -> Any:
    """Подставной агент периода и продления; карточка-хозяин — заглушкой с той же подпиской; пояс показа — UTC+5."""
    if cards is not None:
        cards.seen = replace(cards.seen, sub=got)
    s.agent.module("users", _narrow(users_api.Api, "get")).answer("get", PROFILE)
    sub = s.agent.module("subscription", _narrow(subscription_api.Api, "get", "extend_kinds", "kinds", "extend",
                                                  "dates_put"))
    sub.answer("get", got).answer("extend_kinds", offered).answer("kinds", KINDS).answer("extend", DONE)
    sub.answer_with("dates_put", lambda profile, start, end, notify: DatesSet(start=start, end=end, status="active"))
    s.tg.on("editMessageText", ok(True))
    await s.db.run(meta.set_zone, "Asia/Yekaterinburg")
    await s.db.run(nav.touch, Place(UID), MID)          # нажатое — живое меню: слой ложится на его место
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return sub


@pytest.fixture(autouse=True)
def mains(monkeypatch) -> None:
    """Главная администратора — заглушкой: после продления карточка из подставного агента не собирается."""
    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        return "main", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="m", callback_data="x:m")]])
    monkeypatch.setattr(home, "MAINS", {"admin": main})


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


async def _press(s, dp, data: Any) -> None:
    await dp.feed_update(s.bot, s.presses(UID, data.pack(), mid=MID))


def _terms(html: str) -> list[str]:
    """Виды сроков на кнопках слоя по порядку (без тумблера остатка)."""
    kinds = [PeriodCB.unpack(d).kind for d in _card.datas(html) if d.startswith("p:")]
    return [k for k in kinds if k != kb.KEEP_TOGGLE]


def _layer(s) -> str:
    return _card.bodies(s)[-1]


async def test_the_terms_are_what_the_agent_offers_in_the_install_order(sockdir):
    async with entry(sockdir) as s:
        await _section(s, ["month", "year", "day"])
        await _press(s, _dp(s), ClientCB(action="extend", client_id=P))
        assert _terms(_layer(s)) == ["year", "day", "month"]


def _labels(pairs: list[tuple[str, str]]) -> dict[str, str]:
    return {PeriodCB.unpack(d).kind: t for d, t in pairs if d.startswith("p:") and PeriodCB.unpack(d).kind != kb.KEEP_TOGGLE}


@pytest.mark.parametrize("host,ref", [(CARD, P), (EXPIRING, 0), (kb.MAIN, 0)])
def test_a_kind_has_one_label_on_the_wizard_and_the_extension_and_infinite_is_the_wizard_s_only(host, ref):
    pairs = [(k.kind, k.label) for k in KINDS]
    wizard = create_kb.period_kb(pairs)
    on_wizard = {PeriodCB.unpack(b.callback_data).kind: b.text for row in wizard.inline_keyboard for b in row
                 if b.callback_data and b.callback_data.startswith("p:")}
    assert list(on_wizard) == ["year", "day", "month", "week", "never"]
    assert "never" not in _labels([(b.callback_data or "", b.text) for row in create_kb.period_kb(
        [p for p in pairs if p[0] != "never"]).inline_keyboard for b in row])
    extension = _card.labels(kb.rows(P, host, pairs, keep=True, has_remainder=True, notify=True))
    assert _labels(extension) == {k: v for k, v in on_wizard.items() if k != "never"}
    assert extension[-1][0] == CancelCB(kind=host, ref=ref).pack(), "«Отмена» — не на экран, где нажали"


async def test_dates_go_as_moments_of_the_display_zone(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, [])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="edit_period", client_id=P))
        await dp.feed_update(s.bot, s.says(UID, "01.09.2027 08:30"))
        await dp.feed_update(s.bot, s.says(UID, "15.10.2027"))
        (call,) = sub.calls_of("dates_put")
        assert datetime.fromisoformat(call["start"]) == datetime(2027, 9, 1, 8, 30, tzinfo=YEKT)
        assert datetime.fromisoformat(call["end"]) == datetime(2027, 10, 15, tzinfo=YEKT)
        assert call["notify"] is True
        assert [a for op, a in s.agent.actors if op == "subscription.dates_put"] == [ME]


async def test_keep_and_infinite_buttons_write_the_current_start_and_no_end_with_the_toggle(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, [])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="edit_period", client_id=P))
        await _press(s, dp, ClientCB(action="ntf_period", client_id=P))
        await _press(s, dp, ClientCB(action="period_keep_start", client_id=P))
        await _press(s, dp, ClientCB(action="period_never_end", client_id=P))
        assert [(c["start"], c["end"], c["notify"]) for c in sub.calls_of("dates_put")] == [(START, None, False)]


def _service(s) -> list[int]:
    """Служебные сообщения чата на учёте, не трогая учёт."""
    with s.db.read() as cur:
        return [int(r[0]) for r in cur.execute("SELECT message_id FROM ui_content WHERE chat_id = ?", (UID,))]


@pytest.mark.parametrize("button", ["period_keep_end", "period_never_end"])
async def test_a_period_finished_by_a_button_leaves_the_live_menu_off_the_service_record(sockdir, button):
    """Шаги периода — ввод: живое меню на время шагов служебное. Кончили кнопкой, а не вводом, — карточка на его месте
    снова экран: иначе уборка следующего показа удалила бы живое меню."""
    async with entry(sockdir) as s:
        sub = await _section(s, [])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="edit_period", client_id=P))
        await _press(s, dp, ClientCB(action="period_keep_start", client_id=P))
        assert MID in _service(s), "шаг периода — не ввод: проверять нечего"
        await _press(s, dp, ClientCB(action=button, client_id=P))
        assert len(sub.calls_of("dates_put")) == 1
        assert await s.db.run(nav.live, Place(UID)) == MID
        assert MID not in _service(s), "живое меню осталось служебным"


async def test_a_period_button_without_the_dialog_or_of_another_profile_is_stale_and_writes_nothing(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, [])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="period_keep_start", client_id=P))
        await _press(s, dp, ClientCB(action="edit_period", client_id=P))
        s.tg.sent.clear()
        await _press(s, dp, ClientCB(action="period_never_end", client_id=P + 1))
        assert sub.calls_of("dates_put") == []
        # ответ устаревшей кнопки каркаса: всплывашка и главная новым сообщением — на оба нажатия
        assert [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"] == [chat.STALE_MENU]
        assert [p.chat for p, _ in s.main] == [UID, UID]


async def test_the_extension_takes_the_remainder_from_the_button_and_notify_from_the_toggle(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="extend", client_id=P))
        await _press(s, dp, ClientCB(action="ntf_extend", client_id=P))
        await _press(s, dp, PeriodCB(kind="month", ctx="extend", ref=P, keep=0))
        assert sub.calls_of("extend") == [{"profile": P, "kind": "month", "keep_remainder": False, "notify": False}]
        assert [a for op, a in s.agent.actors if op == "subscription.extend"] == [ME]
        assert len(s.agent.keys) == 1


@pytest.mark.parametrize("code,said", [(DEBT, Toast.stale), (UNLIMITED, words.EXTEND_FOREVER_TOAST),
                                       (FOREVER, Toast.stale)])
async def test_a_refused_extension_is_the_words_of_the_section(sockdir, code, said):
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        sub.reset("extend").refuse("extend", "failed", {"why": code})
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="extend", client_id=P))
        s.tg.sent.clear()
        await _press(s, dp, PeriodCB(kind="month", ctx="extend", ref=P, keep=1))
        # подписка изменилась, пока слой висел (долг отсрочки, бессрочная) — после окна свежий слой
        fresh = [("editMessageText", None)] if code in (DEBT, UNLIMITED) else []
        assert [(m.__api_method__, m.text if m.__api_method__ == "answerCallbackQuery" else None)
                for m in s.tg.sent] == [("answerCallbackQuery", toast_cap(said)), *fresh]
        assert s.tg.sent[0].show_alert
        if fresh:
            assert "month" in _terms(_layer(s)), "после окна — не слой продления"
        data = await dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID).get_data()
        assert data.get(dialog.KEY) == f"{kb.EXTEND}:{P}", "отказ закрыл слой"


@pytest.mark.parametrize("how", ["button", "text"])
async def test_keep_at_the_end_of_a_paused_profile_writes_the_deferred_end(sockdir, cards, how):
    """«Не менять» окончание у открытой приостановки — конец, каким его показывает карточка, а не бессрочная."""
    async with entry(sockdir) as s:
        sub = await _section(s, [], PAUSED, cards=cards)
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="edit_period", client_id=P))
        await _press(s, dp, ClientCB(action="period_keep_start", client_id=P))
        if how == "button":
            await _press(s, dp, ClientCB(action="period_keep_end", client_id=P))
        else:
            await dp.feed_update(s.bot, s.says(UID, "-"))
        assert [c["end"] for c in sub.calls_of("dates_put")] == [END]


async def test_an_unknown_kind_of_the_extension_is_the_section_s_toast_and_another_code_goes_to_the_entry(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        sub.reset("extend").refuse("extend", "failed", {"why": KIND}).refuse("extend", "failed", {"why": "other"})
        dp = _dp(s)
        mine = toast_cap(kinds_words.unknown("month"))
        await _press(s, dp, ClientCB(action="extend", client_id=P))
        s.tg.sent.clear()
        await _press(s, dp, PeriodCB(kind="month", ctx="extend", ref=P, keep=1))
        assert [(m.__api_method__, m.text, m.show_alert) for m in s.tg.sent] == [("answerCallbackQuery", mine, True)]
        s.tg.sent.clear()
        await _press(s, dp, PeriodCB(kind="month", ctx="extend", ref=P, keep=1))
        assert [m.__api_method__ for m in s.tg.sent] == ["answerCallbackQuery"] and s.tg.sent[0].text != mine


async def test_extend_from_the_card_over_an_open_input_closes_it_and_sets_the_defaults(sockdir):
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        dp = _dp(s)
        ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        await ctx.set_state(EditPeriod.end)
        await ctx.set_data({"client_id": P, notify.KEY: False, "keep": False})
        await _press(s, dp, ClientCB(action="extend", client_id=P))
        assert await ctx.get_state() is None
        data = await ctx.get_data()
        # прежние данные ввода стёрты: «уведомить» — снова включён, остаток — умолчание слоя (сохранить)
        assert (data.get(notify.KEY), data.get(kb.KEEP, True), data.get("client_id")) == (True, True, None)
        assert f'data="{PeriodCB(kind=kb.KEEP_TOGGLE, ctx=kb.EXTEND, ref=P, keep=0).pack()}"' in _layer(s), "остаток сожжён"
        await _press(s, dp, PeriodCB(kind="month", ctx="extend", ref=P, keep=1))
        assert [c["notify"] for c in sub.calls_of("extend")] == [True]


class _Hosts:
    """Экраны под слоем продления, кроме карточки, — заглушками: что собрали по порядку; «🟡» пуст — `None`."""

    def __init__(self, monkeypatch) -> None:
        self.built: list[str] = []
        self.empty = False
        hosts = self

        async def listed(link: Any, place: Any, *, empty: bool = True) -> Any:
            if hosts.empty and not empty:
                return None
            hosts.built.append(EXPIRING)
            return _card.TEXT, None

        async def main(**_: Any) -> Any:
            hosts.built.append(kb.MAIN)
            return _card.TEXT, None
        monkeypatch.setattr(expiring, "parts", listed)
        monkeypatch.setattr(home, "MAINS", {"admin": main})


@pytest.mark.parametrize("action,host", [("extend", CARD), ("extend_exp", EXPIRING), ("extend_main", kb.MAIN)])
async def test_the_extension_is_a_layer_over_where_it_was_pressed_and_comes_back_there(sockdir, monkeypatch, cards,
                                                                                       action, host):
    """Хозяин слоя — экран, где нажали «продлить»: слой над ним, «Отмена» — на него, итог — на нём же, всплывашкой."""
    hosts = _Hosts(monkeypatch)
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action=action, client_id=P))
        layer = _layer(s)
        assert layer.startswith(_card.TEXT) and "month" in _terms(layer), "слой не над экраном"
        assert CancelCB(kind=host, ref=kb.host_ref(host, P)).pack() in _card.datas(layer)
        assert (cards.shown, hosts.built) == (([P], []) if host == CARD else ([], [host])), "хозяин — не тот экран"
        s.tg.sent.clear()
        await _press(s, dp, PeriodCB(kind="month", ctx=kb.EXTEND, ref=P, keep=1))
        assert len(sub.calls_of("extend")) == 1
        after = (cards.shown[-1:] if host == CARD else hosts.built[-1:])
        assert after == ([P] if host == CARD else [host]) and len(cards.shown) + len(hosts.built) == 2
        assert _card.bodies(s) == [_card.TEXT] and not [m for m in s.tg.sent if m.__api_method__.startswith("send")]
        answers = [m for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]
        assert len(answers) == 1 and answers[0].text


async def test_an_extension_from_an_emptied_expiring_list_comes_back_to_the_card(sockdir, monkeypatch, cards):
    """Продлили последнего истекающего — «🟡» пуст и уступает карточке продлённого профиля."""
    hosts = _Hosts(monkeypatch)
    async with entry(sockdir) as s:
        await _section(s, ["month"])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="extend_exp", client_id=P))
        hosts.empty = True
        await _press(s, dp, PeriodCB(kind="month", ctx=kb.EXTEND, ref=P, keep=1))
        assert hosts.built == [EXPIRING] and cards.shown == [P]


async def test_the_toggles_keep_the_host_of_the_layer(sockdir, monkeypatch, cards):
    """Тумблеры перерисовывают слой над тем же хозяином: хозяин — в данных диалога, а не в кнопке."""
    hosts = _Hosts(monkeypatch)
    async with entry(sockdir) as s:
        sub = await _section(s, ["month"])
        dp = _dp(s)
        await _press(s, dp, ClientCB(action="extend_main", client_id=P))
        await _press(s, dp, ClientCB(action=kb.TOGGLE, client_id=P))
        await _press(s, dp, PeriodCB(kind=kb.KEEP_TOGGLE, ctx=kb.EXTEND, ref=P, keep=0))
        assert CancelCB(kind=kb.MAIN, ref=0).pack() in _card.datas(_layer(s))
        await _press(s, dp, PeriodCB(kind="month", ctx=kb.EXTEND, ref=P, keep=0))
        assert [(c["keep_remainder"], c["notify"]) for c in sub.calls_of("extend")] == [(False, False)]
        assert hosts.built == [kb.MAIN] * 4 and cards.shown == []
