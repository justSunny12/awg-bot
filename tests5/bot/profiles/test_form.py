"""Форма раздела «👥 Профили» над подставным агентом: каждый обработчик раздела зовёт операции от
`telegram:<администратор>`, не больше одного действия на обработку и вне пачки; предметный отказ с кодом из таблицы
раздела — слова раздела, без кода в таблице — отказ уходит входу.

Цена ошибки: раздел действует от имени цикла бота или зовёт два действия под одним ключом (второе получит исход
первого), список ходит к агенту лишними запросами, показывает администратора и держателей, теряет вторую страницу,
или отказ агента превращается в чужие слова.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.migration import api as migration_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import routers
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.handlers import home
from awgbot.bot.handlers.admin.profiles import common
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Page
from awgbot.render.textfmt.atoms import Toast, fail
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import ok

UID, MID = 7, 500
READS = {"users.list", "traffic.online", "blocks.profiles", "subscription.list"}
WORDS = {"active": "already", "kind": "unknown"}


def _narrow(api: type, *names: str) -> type:
    """Договор, суженный до нужных операций: подставной агент не обязан передавать прочие."""
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


def _profile(n: int, name: str, *, kind: str = "owner", admin: bool = False) -> Profile:
    return Profile(id=n, name=name, kind=kind, service=False, admin=admin, state="active", participant=n,
                   device_limit=3, created_at="2026-09-01T12:00:00+05:00")


async def _section(s, pages: list[Page[Profile]]) -> list[int]:
    asked: list[int] = []

    def listed(order: str, after: int, limit: int) -> Page[Profile]:
        asked.append(after)
        return pages[len(asked) - 1]
    s.agent.module("users", _narrow(users_api.Api, "list")).answer_with("list", listed)
    s.agent.module("traffic", _narrow(traffic_api.Api, "online")).answer("online", [])
    s.agent.module("blocks", _narrow(blocks_api.Api, "profiles")).answer("profiles", [])
    s.agent.module("subscription", _narrow(subscription_api.Api, "list")).answer("list", [])
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()                              # модули подставного агента — с нового подъёма
    await s.agent.start()
    # подъём агента ещё не значит, что бот к нему переподключился: без нового соединения первый вызов раздела
    # уходит в оборванное
    await until(lambda: s.link.held() not in (None, old))
    return asked


async def test_the_list_reads_as_the_admin_pages_one_by_one_and_acts_nothing(sockdir):
    pages = [Page(items=(_profile(2, "", admin=True), _profile(3, "A"), _profile(4, "B", kind="guest")), next=4),
             Page(items=(_profile(5, "C"),), next=None)]
    async with entry(sockdir) as s:
        asked = await _section(s, pages)
        dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main,
                                     gate=s.gate)
        await dp.feed_update(s.bot, s.presses(UID, Menu(action="clients").pack(), mid=MID))
        assert asked == [0, 4]
        mine = [(op, actor) for op, actor in s.agent.actors if op in READS]
        assert {op for op, _ in mine} == READS and {a for _, a in mine} == {f"telegram:{UID}"}
        assert s.agent.keys == []                     # ни одного действия
        assert 3 in s.agent.batches                   # три чтения после страниц — одной пачкой
        edit = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"][-1]
        assert isinstance(edit.reply_markup, InlineKeyboardMarkup)
        pressed = [b.callback_data for row in edit.reply_markup.inline_keyboard for b in row]
        opened = [ClientCB(action="open", client_id=n).pack() for n in (2, 3, 4, 5)]
        assert [d for d in pressed if d in opened] == opened[1::2]


def test_why_is_the_code_of_a_subject_refusal_only():
    assert common.why(RemoteError("failed", {"why": "active"})) == "active"
    assert common.why(RemoteError("failed", {})) is None
    assert common.why(RemoteError("denied", {"why": "owner"})) is None
    assert common.why(ValueError("x")) is None


async def test_a_refusal_with_a_code_of_the_table_is_words_and_others_go_to_the_entry(sockdir):
    async with entry(sockdir) as s:
        cb: Any = s.presses(UID, "x", mid=MID).callback_query
        msg: Any = s.says(UID, "x").message
        assert await common.refused(msg, RemoteError("failed", {"why": "kind"}), WORDS) == fail(WORDS["kind"])
        assert await common.refused(cb, RemoteError("failed", {"why": "active"}), WORDS) == WORDS["active"]
        answer = [m for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"][-1]
        assert answer.show_alert is True
        for e in (RemoteError("failed", {"why": "other"}), RemoteError("denied", {}), RemoteError("busy", {})):
            with pytest.raises(RemoteError) as got:
                await common.refused(cb, e, WORDS)
            assert got.value is e


def test_the_bot_name_is_the_one_the_port_knows():
    class Port:
        def identity(self) -> Any:
            return type("I", (), {"username": None})()
    assert common.bot_name(Port()) == ""


# чтения карточки после профиля — одной пачкой (модуль → операции)
CARD = {"users": ("recipients",), "devices": ("list", "lent"), "subscription": ("get",),
        "traffic": ("month", "of_devices", "rf_shown"), "blocks": ("profile", "devices"),
        "routing": ("subject", "grant"), "migration": ("state",)}
_APIS = {"users": users_api.Api, "devices": devices_api.Api, "subscription": subscription_api.Api,
         "traffic": traffic_api.Api, "blocks": blocks_api.Api, "routing": routing_api.Api, "migration": migration_api.Api}
CARD_OPS = {f"{m}.{op}" for m, ops in CARD.items() for op in ops}


async def _card(s, profile: Profile, refuse: dict[str, tuple[str, dict]] | None = None) -> None:
    """Подставной агент карточки: профиль отдаётся, прочие чтения отказывают (`refuse` — свой отказ операции,
    иначе «недоступен»): тест смотрит на состав вызовов, а не на экран."""
    for module, ops in CARD.items():
        names = ops + (("get",) if module == "users" else ())
        fake = s.agent.module(module, _narrow(_APIS[module], *names))
        for op in ops:
            name, data = (refuse or {}).get(f"{module}.{op}", ("unavailable", {}))
            fake.refuse(op, name, data)
        if module == "users":
            fake.answer("get", profile)
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))


async def _press_open(s) -> None:
    dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)
    await dp.feed_update(s.bot, s.presses(UID, ClientCB(action="open", client_id=3).pack(), mid=MID))


async def test_the_card_reads_in_one_batch_as_the_admin_and_acts_nothing(sockdir):
    async with entry(sockdir) as s:
        await _card(s, _profile(3, "A"))
        await _press_open(s)
        mine = [(op, actor) for op, actor in s.agent.actors if op in CARD_OPS | {"users.get"}]
        assert {op for op, _ in mine} == CARD_OPS | {"users.get"} and {a for _, a in mine} == {f"telegram:{UID}"}
        assert [n for n in s.agent.batches if n > 1] == [len(CARD_OPS)] and len(CARD_OPS) <= 64
        assert s.agent.keys == []


async def test_the_admin_profile_is_the_main_without_reads_of_the_card(sockdir, monkeypatch):
    called: list[dict[str, Any]] = []

    async def main(**ctx: Any) -> tuple[str, Any]:
        called.append(ctx)
        return "main", InlineKeyboardMarkup(inline_keyboard=[])
    monkeypatch.setitem(home.MAINS, "admin", main)
    async with entry(sockdir) as s:
        await _card(s, _profile(3, "", admin=True))
        await _press_open(s)
        assert len(called) == 1
        assert {op for op, _ in s.agent.actors} & CARD_OPS == set()
        assert any(m.__api_method__ == "editMessageText" for m in s.tg.sent)


async def test_a_profile_gone_between_the_reads_is_the_toast_of_no_profile(sockdir):
    async with entry(sockdir) as s:
        await _card(s, _profile(3, "A"), {"subscription.get": ("failed", {"why": "no_profile"})})
        await _press_open(s)
        answers = [m for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]
        assert [(a.text, a.show_alert) for a in answers] == [(Toast.no_profile, True)]
        assert not any(m.__api_method__ == "editMessageText" for m in s.tg.sent)
