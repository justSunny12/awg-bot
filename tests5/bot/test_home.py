"""`/start`, `/code` и главная роли (`bot/handlers/home.py`) над подставным агентом: знакомому без строки главной —
тишина, как до главных; незнакомцу — приветствие, подсказка `/code` и одни слова на любой отказ кода; принятый
код приглашения в профиль или передачи устройства — приветствие с выбором устройства (у держателя «Настрою сам»
ведёт на его главную), код администратора — главная по новому ответу агента; главная выбирается по слову маршрута, у установки шлюза — панель шлюза; «⬅️ В меню» — главная правкой
сообщения под кнопкой, у слова без главной — устаревшая кнопка; диспетчер обеих ролей держит вход в меню между
«Скрыть» и устаревшей кнопкой.

Цена ошибки: `/start` знакомого стирает меню и ничего не показывает взамен; неверный и просроченный код
различимы для незнакомца; после активации человек остаётся без меню до следующего сообщения; «⬅️ В меню»
уходит в «кнопка устарела».
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.fsm.storage.memory import MemoryStorage

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.identity.model import Claimed
from awgbot.bot import routers
from awgbot.bot.callbacks import FriendCB, HelpCB, Menu
from awgbot.bot.handlers import home
from awgbot.bot.roles import GATEWAY, MAIN
from awgbot.render import chat as chat_words
from awgbot.render.panel import holder as holder_words
from awgbot.render.panel import start as words
from tests5.bot._agent import Agent, sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import BOT_ID, entry, stranger, who
from tests5.kit.tg import ok

UID = 7
DEVICE = Device(id=5, profile=2, holder=3, name="Телефон", address="192.0.2.5", iface="awg0", keyed=True, gateway=False,
                foreign=False, handover=False, pair=None, twin_of=None, visible=True,
                created_at="2026-09-15T12:00:00+05:00")


def _menu(name: str) -> Any:
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=name, callback_data=f"x:{name}")]])


@pytest.fixture
def mains(monkeypatch) -> dict[str, list[dict[str, Any]]]:
    """Строки главной трёх слов и шлюза; каждая помнит, с какими данными её звали."""
    seen: dict[str, list[dict[str, Any]]] = {}
    table = {}
    for word in ("admin", "client", "invited", "gateway"):
        async def main(_word: str = word, **ctx: Any) -> tuple[str, Any]:
            seen.setdefault(_word, []).append(ctx)
            return f"main {_word}", _menu(_word)
        table[word] = main
    monkeypatch.setattr(home, "MAINS", table)
    return seen


def _dp(s, word: str = "server"):
    # ответ Telegram на отправку — с датой числом: запись подставной сессии идёт через JSON
    sent = {"message_id": 900, "date": 1793534400, "chat": {"id": UID, "type": "private"},
            "from": {"id": BOT_ID, "is_bot": True, "first_name": "Alpha"}, "text": "m"}
    s.tg.reset("sendMessage").on("sendMessage", ok(sent))
    return routers.make_dispatcher(word, link=s.link, port=s.port, db=s.db, gate=s.gate)


def _texts(s) -> list[str]:
    return [m.text for m in s.tg.sent if m.__api_method__ == "sendMessage"]


async def test_start_of_a_known_person_without_a_main_is_silent(sockdir, monkeypatch):
    monkeypatch.setattr(home, "MAINS", {})
    async with entry(sockdir) as s:
        await _dp(s).feed_update(s.bot, s.says(UID, "/start"))
        await _dp(s).feed_update(s.bot, s.says(UID, "/start refresh"))
        assert s.tg.sent == []


async def test_start_of_a_known_person_shows_the_main_of_his_word_anew(sockdir, mains):
    async with entry(sockdir, who(UID, "user")) as s:
        await _dp(s).feed_update(s.bot, s.says(UID, "/start whatever-link"))
        assert _texts(s) == ["main client"] and list(mains) == ["client"]
        ctx = mains["client"][0]
        assert ctx["chat_id"] == UID and ctx["role"] == "client" and "bot" not in ctx and ctx["db"] is s.db


@pytest.mark.parametrize("why", ["code_unknown", "code_expired", "target_gone"])
async def test_a_refused_code_is_one_and_the_same_words(sockdir, mains, why):
    async with entry(sockdir, stranger(UID)) as s:
        s.identity.refuse("claim", "failed", {"why": why})
        await _dp(s).feed_update(s.bot, s.says(UID, "/code BADCODE1"))
        await _dp(s).feed_update(s.bot, s.says(UID, "/start BADCODE2"))
        assert _texts(s) == [words.CODE_INVALID, words.CODE_INVALID] and not mains
        claims = s.identity.calls_of("claim")
        assert [c["code"] for c in claims] == ["BADCODE1", "BADCODE2"]
        assert claims[0]["label"] == "Ann" and claims[0]["handle"] == "ann"
        assert claims[0]["adapter"] == f"telegram:{BOT_ID}"


async def test_a_stranger_without_a_code_gets_the_hint(sockdir, mains):
    async with entry(sockdir, stranger(UID)) as s:
        for said in ("/start", "/code", "/start list-gwnets-2"):
            await _dp(s).feed_update(s.bot, s.says(UID, said))
        await _dp(s).feed_update(s.bot, s.says(UID, "/code SHORT"))
        assert _texts(s) == [words.COLD_START, words.CODE_NO_ARG, words.COLD_START, words.CODE_INVALID]
        assert s.identity.calls_of("claim") == [], "код не по форме ушёл агенту"


async def test_an_accepted_code_shows_the_main_by_the_new_answer_of_the_agent(sockdir, mains):
    async with entry(sockdir, stranger(UID)) as s:
        s.access.answer("whoami", who(UID, "admin"))
        s.identity.answer("claim", Claimed(purpose="admin", participant=3, fresh=True, target=None, change="first",
                                           dropped=[]))
        await _dp(s).feed_update(s.bot, s.says(UID, "/code GOODCODE1"))
        assert _texts(s) == ["main admin"]
        assert mains["admin"][0]["who"].roles == ["admin"]


async def test_an_accepted_handover_greets_with_the_device_and_the_way_to_his_main(sockdir, mains, monkeypatch):
    devices: list[Any] = []
    started = Agent.start

    async def start(self: Agent) -> None:          # подставной `devices` — до подъёма, как модули стенда
        devices.append(self.module("devices", devices_api.Api).answer("get", DEVICE))
        await started(self)

    monkeypatch.setattr(Agent, "start", start)
    async with entry(sockdir, stranger(UID)) as s:
        s.identity.answer("claim", Claimed(purpose="holder", participant=3, fresh=True, target=5, change=None,
                                           dropped=[]))
        await _dp(s).feed_update(s.bot, s.says(UID, "/code GOODCODE1"))
        (sent,) = [m for m in s.tg.sent if m.__api_method__ == "sendMessage"]
        assert sent.text == holder_words.greeting("Телефон") and not mains
        assert [c["device"] for c in devices[0].calls_of("get")] == [5]
        pressed = [b.callback_data for row in sent.reply_markup.inline_keyboard for b in row]
        assert pressed == [HelpCB(platform=p).pack() for p in ("apple", "android", "windows", "mac")] + \
            [FriendCB(action="refresh").pack()]


async def test_back_to_his_main_of_a_holder_edits_the_message_under_the_button(sockdir, mains):
    async with entry(sockdir, who(UID, "holder")) as s:
        await _dp(s).feed_update(s.bot, s.presses(UID, FriendCB(action="refresh").pack(), mid=612))
        (edited,) = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert edited.message_id == 612 and edited.text == "main invited" and list(mains) == ["invited"]
        names = [m.__api_method__ for m in s.tg.sent]
        assert names.index("editMessageText") < names.index("answerCallbackQuery"), "нажатие погасло до правки"


async def test_an_accepted_invitation_greets_with_the_choice_of_a_device_instead_of_the_main(sockdir, mains):
    async with entry(sockdir, stranger(UID)) as s:
        s.access.answer("whoami", who(UID, "user"))
        s.identity.answer("claim", Claimed(purpose="profile", participant=3, fresh=True, target=5, change=None,
                                           dropped=[]))
        await _dp(s).feed_update(s.bot, s.says(UID, "/start GOODCODE1"))
        (sent,) = [m for m in s.tg.sent if m.__api_method__ == "sendMessage"]
        assert sent.text == words.ACTIVATION_OK_HELP and not mains
        pressed = [b.callback_data for row in sent.reply_markup.inline_keyboard for b in row]
        assert pressed == [HelpCB(platform=p).pack() for p in ("apple", "android", "windows", "mac", "skip")]


async def test_to_menu_edits_the_message_under_the_button_into_the_main(sockdir, mains):
    async with entry(sockdir, who(UID, "user")) as s:
        dp = _dp(s)
        key = dp.fsm.resolve_context(s.bot, UID, UID)
        await key.set_state("asking")
        await dp.feed_update(s.bot, s.presses(UID, Menu(action="main").pack(), mid=610))
        (edited,) = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert edited.message_id == 610 and edited.text == "main client"
        assert "answerCallbackQuery" in s.tg.names() and _texts(s) == []
        assert await key.get_state() is None
        assert mains["client"][0]["chat_id"] == UID and "bot" not in mains["client"][0]


async def test_to_menu_of_a_word_without_a_main_is_the_stale_button(sockdir, monkeypatch):
    monkeypatch.setattr(home, "MAINS", {})
    async with entry(sockdir, who(UID, "user")) as s:
        await _dp(s).feed_update(s.bot, s.presses(UID, Menu(action="main").pack(), mid=611))
        toasts = [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]
        assert toasts == [chat_words.STALE_MENU] and not [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]


async def test_the_gateway_has_no_activation(sockdir, mains):
    async with entry(sockdir, stranger(UID)) as s:
        await _dp(s, "gateway").feed_update(s.bot, s.says(UID, "/start CODE1"))
        assert s.tg.sent == [] and s.identity.calls_of("claim") == []


async def test_show_main_picks_the_row_by_the_word_of_the_route(sockdir, mains):
    async with entry(sockdir) as s:
        _dp(s)
        state = MemoryStorage()
        await home.show_main(s.bot, UID, role="invited", br=MAIN, db=s.db, state=state)
        await home.show_main(s.bot, UID, role="admin", br=GATEWAY, db=s.db)
        await home.show_main(s.bot, UID, role="activation", br=MAIN, db=s.db)
        assert _texts(s) == ["main invited", "main gateway"]
        assert home.main_of({"role": "admin", "br": MAIN}) is home.MAINS["admin"]


async def test_the_main_is_the_screen_main_of_the_registry(mains):
    from awgbot.bot import screens
    got = await screens.render("main", chat_id=UID, role="client", br=MAIN, note="done")
    assert got is not None and got[0] == "main client" and mains["client"][0]["note"] == "done"


@pytest.mark.parametrize("word", ["server", "gateway"])
def test_home_stands_between_hide_and_stale(word):
    names = [r.name for r in routers.routers_for(word)]
    assert names[:4] == ["paging", "lists", "hide", "home"] and names[-1] == "stale", names
