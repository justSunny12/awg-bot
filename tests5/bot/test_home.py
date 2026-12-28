"""`/start`, `/code` и главная роли (`bot/handlers/home.py`) над подставным агентом: знакомому без строки главной —
тишина, как до главных; незнакомцу — приветствие, подсказка `/code` и одни слова на любой отказ кода; принятый
код приглашения в профиль или передачи устройства — приветствие с выбором устройства (у держателя «Настрою сам»
ведёт на его главную), код администратора — главная по новому ответу агента; главная выбирается по слову маршрута, у установки шлюза — панель шлюза; «⬅️ В меню» — главная правкой
сообщения под кнопкой, у слова без главной — устаревшая кнопка; диспетчер обеих ролей держит вход в меню между
«Скрыть» и устаревшей кнопкой. «🔄 Обновить» прежних сообщений администратора и `/start refresh` — замер хоста
и живости AWG, затем главная (правкой под кнопкой; на месте живого меню — команда убрана); `/start list-…` — экран
вида на месте живого меню, вида у роли нет — главная.

Цена ошибки: `/start` знакомого стирает меню и ничего не показывает взамен; неверный и просроченный код
различимы для незнакомца; после активации человек остаётся без меню до следующего сообщения; «⬅️ В меню»
уходит в «кнопка устарела».
"""
from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import PhotoSize

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Resources
from awgbot.agent.identity.model import Claimed
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Alive
from awgbot.bot import routers, screens, tidy
from awgbot.bot.callbacks import FriendCB, HelpCB, Menu
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin import panel as admin_panel
from awgbot.bot.lists import snapshot
from awgbot.bot.middleware import ADMIN
from awgbot.bot.place import Place
from awgbot.bot.store import expiry
from awgbot.bot.roles import MAIN
from awgbot.render import chat as chat_words
from awgbot.render.panel import admin as admin_words
from awgbot.render.panel import holder as holder_words
from awgbot.render.panel import start as words
from tests5.bot._agent import Agent, sockdir  # noqa: F401 — фикстура
from tests5.bot._entry import BOT_ID, WHEN, entry, stranger, who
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
        await _dp(s).feed_update(s.bot, s.says(UID, "/start"))
        assert _texts(s) == ["main client"] and list(mains) == ["client"]
        ctx = mains["client"][0]
        assert ctx["place"] == Place(UID) and ctx["role"] == "client" and "bot" not in ctx and ctx["db"] is s.db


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


@pytest.mark.parametrize("why, said", [("blocked", words.TAKE_BLOCKED), ("withheld", words.TAKE_WITHHELD)])
async def test_a_live_code_of_a_closed_device_is_not_called_unknown(sockdir, mains, why, said):
    async with entry(sockdir, stranger(UID)) as s:
        s.identity.refuse("claim", "failed", {"why": why})
        await _dp(s).feed_update(s.bot, s.says(UID, "/start GOODCODE1"))
        assert _texts(s) == [said] and not mains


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
        s.tg.on("editMessageText", ok({"message_id": 610, "date": 1793534400, "chat": {"id": UID, "type": "private"},
                                       "from": {"id": BOT_ID, "is_bot": True, "first_name": "Alpha"}, "text": "m"}))
        await dp.feed_update(s.bot, s.presses(UID, Menu(action="main").pack(), mid=610))
        (edited,) = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert edited.message_id == 610 and edited.text == "main client"
        assert "answerCallbackQuery" in s.tg.names() and _texts(s) == []
        assert await key.get_state() is None
        assert mains["client"][0]["place"] == Place(UID) and "bot" not in mains["client"][0]


async def test_to_menu_under_a_picture_brings_the_main_and_the_picture_is_gone(sockdir, mains):
    async with entry(sockdir, who(UID, "user")) as s:
        s.tg.on("deleteMessage", ok(True))
        update = s.presses(UID, Menu(action="main").pack(), mid=613)
        photo = [PhotoSize(file_id="f", file_unique_id="u", width=1, height=1)]
        message = update.callback_query.message.model_copy(update={"text": None, "photo": photo})
        pressed = update.callback_query.model_copy(update={"message": message})
        await _dp(s).feed_update(s.bot, update.model_copy(update={"callback_query": pressed}))
        assert _texts(s) == ["main client"] and _gone(s) == [613]
        assert "editMessageText" not in s.tg.names() and "editMessageReplyMarkup" not in s.tg.names()


async def test_to_menu_of_a_word_without_a_main_is_the_stale_button(sockdir, monkeypatch):
    monkeypatch.setattr(home, "MAINS", {})
    async with entry(sockdir, who(UID, "user")) as s:
        await _dp(s).feed_update(s.bot, s.presses(UID, Menu(action="main").pack(), mid=611))
        toasts = [m.text for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]
        assert toasts == [chat_words.STALE_MENU] and not [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]




async def test_the_main_has_sound_unless_asked_to_be_silent(sockdir, mains):
    async with entry(sockdir) as s:
        await home.show_main(s.bot, Place(UID), role="admin", br=MAIN, db=s.db)
        await home.show_main(s.bot, Place(UID), role="admin", br=MAIN, db=s.db, silent=True)
        assert [m.disable_notification for m in s.tg.sent if m.__api_method__ == "sendMessage"] == [False, True]


async def test_show_main_picks_the_row_by_the_word_of_the_route(sockdir, mains):
    async with entry(sockdir) as s:
        _dp(s)
        state = MemoryStorage()
        await home.show_main(s.bot, Place(UID), role="invited", br=MAIN, db=s.db, state=state)
        await home.show_main(s.bot, Place(UID), role="admin", br=MAIN, db=s.db)
        await home.show_main(s.bot, Place(UID), role="activation", br=MAIN, db=s.db)
        assert _texts(s) == ["main invited", "main admin"]
        assert home.main_of({"role": "admin", "br": MAIN}) is home.MAINS["admin"]


async def test_the_main_is_the_screen_main_of_the_registry(mains):
    from awgbot.bot import screens
    got = await screens.render("main", place=Place(UID), role="client", br=MAIN)
    assert got is not None and got[0] == "main client" and mains["client"][0]["place"] == Place(UID)


@pytest.mark.parametrize("word", ["server"])
def test_home_stands_between_hide_and_stale(word):
    names = [r.name for r in routers.routers_for(word)]
    assert names[:7] == ["paging", "lists", "hide", "cancel", "door", "join_code", "home"] and names[-1] == "stale", names


@pytest.fixture
def measured(monkeypatch) -> dict[str, Any]:
    """Подставные `health` и `peers` (до подъёма, как модули стенда); `seen` — сколько замеров прошло к моменту
    сборки главной: порядок «замер, затем главная» виден без часов."""
    got: dict[str, Any] = {"seen": []}
    started = Agent.start

    async def start(self: Agent) -> None:
        got["health"] = self.module("health", health_api.Api).answer("measure", Resources(
            cpu=None, ram=None, disk=None, disk_avail=None, ram_total=None, ram_available=None, disks=[], uptime=None,
            hostname=None, at="2026-11-01T15:00:00+03:00", fresh=True))
        got["peers"] = self.module("peers", peers_api.Service).answer(
            "alive_refresh", Alive(ok=True, at="2026-11-01T15:00:00+03:00", down_since=None))
        await started(self)

    monkeypatch.setattr(Agent, "start", start)
    return got


def _done(got: dict[str, Any]) -> tuple[int, int]:
    return len(got["health"].calls_of("measure")), len(got["peers"].calls_of("alive_refresh"))


async def test_start_refresh_measures_then_shows_the_main_in_place_and_the_command_is_gone(sockdir, mains,
                                                                                          measured, monkeypatch):
    async def main(**ctx: Any) -> tuple[str, Any]:
        measured["seen"].append(_done(measured))
        return "main admin", _menu("admin")
    monkeypatch.setitem(home.MAINS, "admin", main)
    async with entry(sockdir, who(UID, "admin")) as s:
        s.tg.on("deleteMessage", ok(True))
        cmd = s.says(UID, "/start refresh")
        await _dp(s).feed_update(s.bot, cmd)
        assert measured["seen"] == [(1, 1)], "главная собрана до замера"
        assert _texts(s) == ["main admin"]
        gone = [m.message_id for m in s.tg.sent if m.__api_method__ == "deleteMessage"]
        assert cmd.message.message_id in gone, "команда /start refresh осталась в чате"


async def test_refresh_button_answers_at_once_measures_and_edits_the_message_under_it(sockdir, measured, monkeypatch):
    async def render(**ctx: Any) -> tuple[str, Any]:
        measured["seen"].append(_done(measured))
        return "main admin", _menu("admin")
    monkeypatch.setattr(admin_panel, "render", render)
    async with entry(sockdir, who(UID, "admin")) as s:
        dp = _dp(s)
        s.tg.on("editMessageText", ok({"message_id": 613, "date": 1793534400, "chat": {"id": UID, "type": "private"},
                                       "from": {"id": BOT_ID, "is_bot": True, "first_name": "Alpha"}, "text": "m"}))
        await dp.feed_update(s.bot, s.presses(UID, Menu(action="refresh").pack(), mid=613))
        assert measured["seen"] == [(1, 1)]
        names = [m.__api_method__ for m in s.tg.sent]
        assert names.index("answerCallbackQuery") < names.index("editMessageText"), "всплывашка после замера"
        (toast,) = [m for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]
        (edited,) = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"]
        assert toast.text == admin_words.REFRESHING and edited.message_id == 613 and edited.text == "main admin"


async def test_refresh_link_of_a_person_who_is_not_the_admin_is_the_main_anew(sockdir, mains, measured):
    async with entry(sockdir, who(UID, "user")) as s:
        await _dp(s).feed_update(s.bot, s.says(UID, "/start refresh"))
        assert _texts(s) == ["main client"] and _done(measured) == (0, 0)


def _rich(s) -> list[str]:
    """Тела показанных снимков: снимок — богатый экран, новым сообщением — своим методом."""
    return [m.rich_message.html for m in s.tg.sent if m.__api_method__ in ("sendRichMessage", "editMessageText")]


def _snap(s, now: dt.datetime) -> str:
    return snapshot.keep(s.db, "test_bot", UID, "Addresses", ["<code>192.0.2.1</code>", "<code>192.0.2.2</code>"],
                         now=now, tz=dt.timezone.utc)


async def test_a_list_link_opens_the_kept_snapshot_in_place_of_the_live_menu(sockdir, mains):
    async with entry(sockdir, who(UID, "admin")) as s:
        s.tg.on("deleteMessage", ok(True))
        cmd = s.says(UID, f"/start {_snap(s, WHEN)}")
        await _dp(s).feed_update(s.bot, cmd)
        (shown,) = _rich(s)
        assert "192.0.2.1" in shown and "192.0.2.2" in shown and not mains
        assert cmd.message.message_id in [m.message_id for m in s.tg.sent if m.__api_method__ == "deleteMessage"]


async def test_an_expired_snapshot_is_its_own_screen_not_the_main(sockdir, mains):
    old = WHEN - dt.timedelta(seconds=expiry.TTL_S + 86400)
    async with entry(sockdir, who(UID, "admin")) as s:
        s.tg.on("deleteMessage", ok(True))
        await _dp(s).feed_update(s.bot, s.says(UID, f"/start {_snap(s, old)}"))
        (shown,) = _rich(s)
        assert "192.0.2.1" not in shown and not mains


async def test_a_list_link_of_a_kind_nobody_has_is_the_main(sockdir, mains):
    async with entry(sockdir, who(UID, "admin")) as s:
        s.tg.on("deleteMessage", ok(True))
        await _dp(s).feed_update(s.bot, s.says(UID, "/start list-nokind"))
        assert _texts(s) == ["main admin"]


@pytest.fixture
def card(monkeypatch) -> list[int]:
    """Вид `cl` реестра подменён: экран есть у профиля 5, у прочих — нет; запоминает, кого спрашивали."""
    asked: list[int] = []

    async def build(ref: int, **ctx: Any) -> tuple[str, Any] | None:
        asked.append(ref)
        return ("card", _menu("card")) if ref == 5 else None
    monkeypatch.setitem(screens._BUILDERS, ("cl", ADMIN), build)
    return asked


@pytest.fixture
def purged(monkeypatch) -> list[int]:
    calls: list[int] = []
    real = tidy.start_over

    async def spy(bot: Any, db: Any, place: Place) -> None:
        calls.append(place.chat)
        await real(bot, db, place)
    monkeypatch.setattr(tidy, "start_over", spy)
    return calls


def _gone(s) -> list[int]:
    return [m.message_id for m in s.tg.sent if m.__api_method__ == "deleteMessage"]


async def test_an_admin_link_with_a_screen_shows_it_and_the_command_is_gone(sockdir, mains, card, purged):
    async with entry(sockdir) as s:
        s.tg.on("deleteMessage", ok(True))
        cmd = s.says(UID, "/start cl-5")
        await _dp(s).feed_update(s.bot, cmd)
        assert card == [5] and _texts(s) == ["card"] and not mains and purged == []
        assert cmd.message.message_id in _gone(s)


async def test_an_admin_link_without_a_screen_is_the_main_anew_and_the_menus_stay(sockdir, mains, card, purged):
    async with entry(sockdir) as s:
        s.tg.on("deleteMessage", ok(True))
        cmd = s.says(UID, "/start cl-7")
        await _dp(s).feed_update(s.bot, cmd)
        assert card == [7] and _texts(s) == ["main admin"] and purged == []
        assert cmd.message.message_id in _gone(s)


async def test_an_admin_link_of_a_person_who_is_not_the_admin_is_the_main_anew(sockdir, mains, card, purged):
    async with entry(sockdir, who(UID, "user")) as s:
        await _dp(s).feed_update(s.bot, s.says(UID, "/start cl-5"))
        assert card == [] and _texts(s) == ["main client"] and purged == [UID]


async def test_a_link_of_a_guest_opens_his_screen_and_the_subscription_is_his_main(sockdir, mains, monkeypatch):
    async def build(ref: int, **ctx: Any) -> tuple[str, Any]:
        return f"dev {ref}", _menu("dev")
    monkeypatch.setitem(screens._BUILDERS, ("dev", "invited"), build)
    async with entry(sockdir, who(UID, "holder")) as s:
        s.tg.on("deleteMessage", ok(True), ok(True))
        for param in ("dev-5", "sub"):
            await _dp(s).feed_update(s.bot, s.says(UID, f"/start {param}"))
        assert _texts(s) == ["dev 5", "main invited"]


async def test_an_unknown_parameter_of_the_admin_is_not_opened_and_the_command_stays(sockdir, mains, card):
    async with entry(sockdir) as s:
        said = s.says(UID, "/start zz-5").message
        got = await home._open(said, "zz-5", s.db, {"role": "admin", "link": s.link})
        assert got is False and card == [] and _gone(s) == []


async def test_refresh_of_the_admin_is_not_a_screen_link(sockdir, mains, card, measured):
    async with entry(sockdir) as s:
        s.tg.on("deleteMessage", ok(True))
        await _dp(s).feed_update(s.bot, s.says(UID, "/start refresh"))
        assert card == [] and _texts(s) == ["main admin"]
