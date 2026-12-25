"""Правка условий профиля слоями над карточкой, над подставным агентом: тумблер «уведомить» уходит аргументом действия
(по умолчанию — уведомить, после тумблера — нет, новый слой лимита — снова уведомить); пресет пишет сразу, итог — «было →
стало» всплывашкой по значению, которое слой запомнил при открытии, а не по чтению после; ввод вне границ договора — тот
же слой с причиной, без вызова агента и без отдельного сообщения-переспроса; повтор доставки того же ввода — тот же ключ
действия, второй записи нет. Каждый вызов — от администратора чата, одно действие на обработку. Отказы: занятая запись
лимита оставляет ввод живым — следующий ввод доходит до второй записи; профиль пропал к вводу — отказ самой записи,
диалог пуст, главная с причиной; ко входу в слой — одна всплывашка; у вида карточки — главная вместо упавшего сборщика.

Цена ошибки: владелец узнаёт о правке, которую администратор просил провести молча (или не узнаёт о той, о
которой просил сказать); всплывашка называет не то прежнее значение; число не по форме договора превращается во
«внутреннюю ошибку» вместо переспроса; повтор доставки Telegram записывает предел дважды; администратор застревает в
диалоге пропавшего профиля или теряет ввод после занятой записи.
"""
from __future__ import annotations

from dataclasses import replace
from html import escape
from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import LimitSet
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import dialog, routers
from awgbot.bot.agent import acting
from awgbot.bot.callbacks import ClientCB, PresetCB
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.profiles import card
from awgbot.bot.inputs import DEVICES_MAX, GB, NAME_MAX, TRAFFIC_GB_MAX
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Bytes
from awgbot.render import chat as chat_words
from awgbot.render.profiles import edit as words
from awgbot.render.profiles import terms
from awgbot.render.textfmt.atoms import Toast
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.bot.profiles import _card
from tests5.kit.tg import ok

UID, MID, P = 7, 500, _card.P
ME = f"telegram:{UID}"
GONE = {"why": NO_PROFILE}
BUSY = {"why": "busy"}


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


def _profile(limit: int = 3) -> Profile:
    return replace(_card.PROFILE, device_limit=limit)


@pytest.fixture(autouse=True)
def cards(monkeypatch) -> _card.Cards:
    """Карточка — заглушкой: лимит устройств 3 из 2 занятых, трафик без лимита."""
    return _card.install(monkeypatch)


async def _section(s) -> tuple[Any, Any]:
    """Подставной агент правки: действия отвечают по договору."""
    users = s.agent.module("users", _narrow(users_api.Api, "name_put", "limit_put"))
    users.answer_with("limit_put", lambda profile, device_limit, notify: _profile(device_limit)).answer(
        "name_put", _profile())
    traffic = s.agent.module("traffic", _narrow(traffic_api.Api, "limit_profile_put"))
    traffic.answer("limit_profile_put", LimitSet(limit=Bytes(0), opened=False))
    s.tg.on("editMessageText", ok(True))
    await s.db.run(nav.touch, Place(UID), MID)          # нажатое — живое меню: слой ложится на его место
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    # первое обновление — по новому соединению: окно ожидания вызова короче переподключения под нагрузкой
    await until(lambda: s.link.held() not in (None, old))
    return users, traffic


def _dp(s) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


async def _press(s, dp, data: Any) -> None:
    await dp.feed_update(s.bot, s.presses(UID, data.pack(), mid=MID))


def _cb(action: str) -> ClientCB:
    return ClientCB(action=action, client_id=P)


async def test_notify_goes_as_the_argument_and_a_new_limit_screen_resets_it(sockdir):
    async with entry(sockdir) as s:
        users, traffic = await _section(s)
        dp = _dp(s)
        five = PresetCB(kind="cli_devs", ref=P, val=5)
        await _press(s, dp, _cb("edit_limit"))
        await _press(s, dp, five)
        await _press(s, dp, _cb("edit_limit"))      # пресет закрыл экран лимита: тумблер — на новом
        await _press(s, dp, _cb("ntf_cli_devs"))
        await _press(s, dp, five)
        await _press(s, dp, _cb("edit_limit"))
        await _press(s, dp, five)
        assert [c["notify"] for c in users.calls_of("limit_put")] == [True, False, True]
        await _press(s, dp, _cb("edit_traffic"))
        await _press(s, dp, _cb("ntf_cli_traffic"))
        await _press(s, dp, PresetCB(kind="cli_traffic", ref=P, val=100))
        assert [(c["limit"], c["notify"]) for c in traffic.calls_of("limit_profile_put")] == [(100 * 2 ** 30, False)]
        acts = {"users.limit_put", "traffic.limit_profile_put"}
        assert [a for op, a in s.agent.actors if op in acts] == [ME] * 4
        assert len(s.agent.keys) == len(set(s.agent.keys)) == 4          # по ключу на нажатие с действием


async def test_typed_notify_comes_from_the_dialog_of_the_toggle(sockdir):
    async with entry(sockdir) as s:
        users, _ = await _section(s)
        dp = _dp(s)
        await _press(s, dp, _cb("edit_limit"))
        await _press(s, dp, _cb("ntf_cli_devs"))
        await _press(s, dp, PresetCB(kind="cli_devs", ref=P, val=-1))
        await dp.feed_update(s.bot, s.says(UID, "7"))
        assert [(c["device_limit"], c["notify"]) for c in users.calls_of("limit_put")] == [(7, False)]


async def test_input_beyond_the_contract_is_the_same_layer_with_the_reason_and_no_call(sockdir):
    """Негодный ввод — один показ: тот же слой с причиной на месте живого меню, без отдельного сообщения; ввод жив."""
    async with entry(sockdir) as s:
        users, traffic = await _section(s)
        dp = _dp(s)
        ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        why_devices, why_traffic = escape(terms.BAD_DEVICES, quote=False), escape(terms.BAD_TRAFFIC, quote=False)
        bad = [(("edit_limit", -1, "cli_devs"), str(DEVICES_MAX + 1), why_devices), (None, "много", why_devices),
               (None, "-1", why_devices), (None, "５", why_devices),
               (("edit_traffic", -1, "cli_traffic"), str(TRAFFIC_GB_MAX + 1), why_traffic),
               (("edit_name", None, None), "Я" * (NAME_MAX + 1), escape(chat_words.name_long(NAME_MAX), quote=False)),
               (None, "   ", escape(chat_words.NAME_EMPTY, quote=False))]
        for opener, said, why in bad:
            if opener is not None:
                action, val, kind = opener
                await _press(s, dp, _cb(action))
                if kind is not None:
                    await _press(s, dp, PresetCB(kind=kind, ref=P, val=val))
            s.tg.sent.clear()
            await dp.feed_update(s.bot, s.says(UID, said))
            shown = _card.bodies(s)
            assert len(shown) == 1 and why in shown[0], (said, shown)
            assert not [m for m in s.tg.sent if m.__api_method__ in ("sendMessage", "sendRichMessage")], "переспрос сообщением"
            assert await ctx.get_state() is not None, "негодный ввод закрыл ввод"
        assert users.calls_of("limit_put") == [] and users.calls_of("name_put") == []
        assert traffic.calls_of("limit_profile_put") == []
        assert s.agent.keys == []
        await dp.feed_update(s.bot, s.says(UID, "Я" * NAME_MAX))         # ввод жив: граница сама проходит
        assert [c["name"] for c in users.calls_of("name_put")] == ["Я" * NAME_MAX]


@pytest.mark.parametrize("kind,val,said", [("cli_devs", 5, words.devices_toast(3, 5)),
                                           ("cli_traffic", 50, words.traffic_toast(0, 50 * GB))])
async def test_a_preset_says_before_and_after_by_the_value_the_layer_remembered(sockdir, cards, kind, val, said):
    """«Было» — значение, которое видел человек, открывая слой: карточка к нажатию уже показывает другое, а итог всё равно
    говорит прежнее. Итог — всплывашкой на свежей карточке."""
    async with entry(sockdir) as s:
        await _section(s)
        dp = _dp(s)
        await _press(s, dp, _cb("edit_limit" if kind == "cli_devs" else "edit_traffic"))
        cards.seen = replace(cards.seen, p=_profile(9), usage=replace(cards.seen.usage, limit=Bytes(7 * GB)))
        s.tg.sent.clear()
        await _press(s, dp, PresetCB(kind=kind, ref=P, val=val))
        answers = [(m.text, bool(m.show_alert)) for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]
        assert answers == [(said, False)]
        assert cards.shown[-1] == P and _card.bodies(s) == [_card.TEXT]


async def test_a_repeated_delivery_of_the_same_input_is_the_same_key_and_no_second_write(sockdir):
    async with entry(sockdir) as s:
        users, _ = await _section(s)
        dp = _dp(s)
        await _press(s, dp, _cb("edit_limit"))
        await _press(s, dp, PresetCB(kind="cli_devs", ref=P, val=-1))
        ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
        state, data = await ctx.get_state(), await ctx.get_data()
        typed = s.says(UID, "7")
        await dp.feed_update(s.bot, typed)
        await ctx.set_state(state)                  # повтор пришёл, пока диалог ещё числился открытым
        await ctx.set_data(data)
        await dp.feed_update(s.bot, typed)
        assert len(s.agent.keys) == 2 and s.agent.keys[0] == s.agent.keys[1]
        assert len(users.calls_of("limit_put")) == 1


PRESSES = (_cb("edit_name"), _cb("edit_limit"), _cb("edit_traffic"), _cb("ntf_cli_devs"), _cb("ntf_cli_traffic"),
           PresetCB(kind="cli_devs", ref=P, val=-1), PresetCB(kind="cli_traffic", ref=P, val=-1))



@pytest.fixture
def mains(monkeypatch) -> list[int]:
    """Главная администратора — заглушкой: чаты, где её собирали."""
    shown: list[int] = []

    async def main(**ctx: Any) -> tuple[str, InlineKeyboardMarkup]:
        shown.append(ctx["place"].chat)
        return "main", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="m", callback_data="x:m")]])
    monkeypatch.setattr(home, "MAINS", {"admin": main})
    return shown


async def _dialog(s, dp) -> tuple[Any, Any]:
    ctx = dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)
    return await ctx.get_state(), await ctx.get_data()


@pytest.mark.parametrize("kind", ["cli_devs", "cli_traffic"])
async def test_a_busy_write_keeps_the_dialog_open_and_the_next_input_writes(sockdir, mains, kind):
    async with entry(sockdir) as s:
        users, traffic = await _section(s)
        if kind == "cli_devs":
            fake, op, arg = users, "limit_put", "device_limit"
            users.reset(op).refuse(op, "failed", BUSY).answer_with(
                op, lambda profile, device_limit, notify: _profile(device_limit))
        else:
            fake, op, arg = traffic, "limit_profile_put", "limit"
            traffic.reset(op).refuse(op, "failed", BUSY).answer(op, LimitSet(limit=Bytes(0), opened=False))
        dp = _dp(s)
        await _press(s, dp, _cb("edit_limit" if kind == "cli_devs" else "edit_traffic"))
        await _press(s, dp, PresetCB(kind=kind, ref=P, val=-1))
        await dp.feed_update(s.bot, s.says(UID, "7"))
        assert (await _dialog(s, dp))[0] is not None                     # отказ записи — диалог открыт
        await dp.feed_update(s.bot, s.says(UID, "8"))
        unit = 1 if kind == "cli_devs" else 2 ** 30
        assert [c[arg] for c in fake.calls_of(op)] == [7 * unit, 8 * unit]
        assert await _dialog(s, dp) == (None, {})
        assert mains == []


WRITES = {"name": ("users", "name_put"), "cli_devs": ("users", "limit_put"), "cli_traffic": ("traffic", "limit_profile_put")}


@pytest.mark.parametrize("kind", ["name", "cli_devs", "cli_traffic"])
async def test_a_profile_gone_by_the_input_is_the_refusal_of_the_write_an_empty_dialog_and_the_main(sockdir, mains,
                                                                                                     kind):
    """Ввод профиль заранее не читает: пропажу видит сама запись — одна, ввод закрыт, на главной причина."""
    async with entry(sockdir) as s:
        users, traffic = await _section(s)
        dp = _dp(s)
        if kind != "name":
            await _press(s, dp, _cb("edit_limit" if kind == "cli_devs" else "edit_traffic"))
        await _press(s, dp, _cb("edit_name") if kind == "name" else PresetCB(kind=kind, ref=P, val=-1))
        fake = users if WRITES[kind][0] == "users" else traffic
        op = WRITES[kind][1]
        fake.reset(op).refuse(op, "failed", GONE)
        s.tg.sent.clear()
        await dp.feed_update(s.bot, s.says(UID, "Ксения" if kind == "name" else "7"))
        assert len(fake.calls_of(op)) == 1
        assert await _dialog(s, dp) == (None, {})
        assert mains == [UID]
        assert any(escape(Toast.no_profile, quote=False) in b for b in _card.bodies(s)), "причина не сказана"


@pytest.mark.parametrize("data", PRESSES, ids=[d.pack() for d in PRESSES])
async def test_an_entry_of_a_layer_on_a_gone_profile_is_one_toast(sockdir, cards, data):
    async with entry(sockdir) as s:
        await _section(s)
        cards.always = _card.GONE
        dp = _dp(s)
        for kind in ("cli_devs", "cli_traffic"):               # слой «✏️ Другое» и тумблер — из открытого слоя
            if kind in data.pack():
                await dialog.opened(dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID), kind, P)
        await _press(s, dp, data)
        assert [m.__api_method__ for m in s.tg.sent] == ["answerCallbackQuery"]
        assert s.tg.sent[0].show_alert and s.tg.sent[0].text == Toast.no_profile


async def test_the_card_view_of_a_gone_profile_is_the_main_and_another_refusal_goes_out(sockdir, cards, mains):
    """Вид `cl` (возврат после слоя, ссылка): профиля нет — экраном служит главная, а не упавший сборщик; иной отказ
    чтения — наружу, как был."""
    async with entry(sockdir) as s:
        await _section(s)
        cards.always = _card.GONE
        with acting(ME):
            got = await card._screen(P, link=s.link, clock=None, role="admin", place=Place(UID))
            assert got is not None and got[0] == "main" and mains == [UID]
            cards.always = RemoteError("failed", BUSY)
            with pytest.raises(RemoteError):
                await card._screen(P, link=s.link, clock=None, role="admin", place=Place(UID))
