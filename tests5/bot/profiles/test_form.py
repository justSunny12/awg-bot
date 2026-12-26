"""Форма раздела «👥 Профили» над подставным агентом: каждый обработчик раздела зовёт операции от
`telegram:<администратор>`, не больше одного действия на обработку и вне пачки; предметный отказ с кодом из таблицы
раздела — слова раздела, без кода в таблице — отказ уходит входу. Карточка профиля читает профиль и всё о нём одной
пачкой, второй заход — только по её ответам; у профиля без карточки (администратор, служебный) — главная.

Цена ошибки: раздел действует от имени цикла бота или зовёт два действия под одним ключом (второе получит исход
первого), список ходит к агенту лишними запросами, показывает администратора и держателей, теряет вторую страницу,
или отказ агента превращается в чужие слова; карточка ходит к агенту по чтению на строку, а профиль администратора
вместо главной показывает отказ чужого чтения.
"""
from __future__ import annotations

import dataclasses
import re
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.devices import api as devices_api
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import MigrationState, Progress
from awgbot.agent.people import api as people_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.slots import api as slots_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import routers
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.handlers import home
from awgbot.bot.profiles import card
from awgbot.proto.types import Page
from awgbot.render.textfmt.atoms import Toast
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot._entry import entry
from tests5.kit.tg import ok

UID, MID = 7, 500
READS = {"users.list", "traffic.online", "blocks.profiles", "subscription.list", "subscription.expiring", "devices.all",
         "slots.list"}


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
    s.agent.module("subscription", _narrow(subscription_api.Api, "list", "expiring")).answer("list", []).answer(
        "expiring", [])
    s.agent.module("devices", _narrow(devices_api.Api, "all")).answer("all", [])
    s.agent.module("slots", _narrow(slots_api.Api, "list")).answer("list", [])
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
        assert [n for n in s.agent.batches if n > 1] == [len(READS)]     # всё, кроме второй страницы, — одной пачкой
        edit = [m for m in s.tg.sent if m.__api_method__ == "editMessageText"][-1]
        # ни администратора, ни держателя
        assert re.findall(r'data="c:open:(\d+)', edit.rich_message.html) == ["3", "5"]


# чтения карточки — одной пачкой вместе с профилем (модуль → операции)
CARD = {"users": ("get",), "people": ("recipients",), "devices": ("list", "lent", "seats"), "subscription": ("get",),
        "traffic": ("month", "of_devices"), "blocks": ("profile", "devices"), "routing": ("subject", "grant"),
        "slots": ("list",), "migration": ("state",)}
_APIS = {"users": users_api.Api, "people": people_api.Api, "devices": devices_api.Api, "subscription": subscription_api.Api,
         "traffic": traffic_api.Api, "blocks": blocks_api.Api, "routing": routing_api.Api, "slots": slots_api.Api,
         "migration": migration_api.Api}
CARD_OPS = {f"{m}.{op}" for m, ops in CARD.items() for op in ops}


async def _card(s, profile: Profile, refuse: dict[str, tuple[str, dict]] | None = None,
                asked: list[tuple[list[int], bool]] | None = None) -> None:
    """Подставной агент карточки: профиль отдаётся, прочие чтения отказывают (`refuse` — свой отказ операции,
    иначе «недоступен»): тест смотрит на состав вызовов, а не на экран. `asked` — копит аргументы
    `people.recipients` (набор, только ли владельцы) вместо отказа."""
    def recipients(profiles: list[int], owners_only: bool = False) -> list:
        assert asked is not None
        asked.append((list(profiles), owners_only))
        return []
    for module, ops in CARD.items():
        fake = s.agent.module(module, _narrow(_APIS[module], *ops))
        for op in ops:
            if module == "people" and asked is not None:
                fake.answer_with(op, recipients)
            elif module == "users":
                fake.answer(op, profile)
            else:
                name, data = (refuse or {}).get(f"{module}.{op}", ("unavailable", {}))
                fake.refuse(op, name, data)
    s.tg.on("editMessageText", ok(True))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))


async def _press_open(s) -> None:
    dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)
    await dp.feed_update(s.bot, s.presses(UID, ClientCB(action="open", client_id=3).pack(), mid=MID))


async def test_the_card_reads_in_one_batch_with_the_profile_as_the_admin_and_acts_nothing(sockdir):
    """Профиль и всё, что о нём говорит карточка, — одна пачка: второй заход только по ответам первой (вид подписки,
    идущий переезд), а их здесь нет."""
    asked: list[tuple[list[int], bool]] = []
    async with entry(sockdir) as s:
        await _card(s, _profile(3, "A"), asked=asked)
        await _press_open(s)
        # имя карточки — ссылкой на владельца: держатели устройств профиля в ответ не входят
        assert asked == [([3], True)]
        mine = [(op, actor) for op, actor in s.agent.actors if op in CARD_OPS]
        assert {op for op, _ in mine} == CARD_OPS and {a for _, a in mine} == {f"telegram:{UID}"}
        assert len(mine) == len(CARD_OPS), "чтение карточки ходит к агенту дважды"
        assert [n for n in s.agent.batches if n > 1] == [len(CARD_OPS)] and len(CARD_OPS) <= 64
        assert s.agent.keys == []


@pytest.mark.parametrize("who", ["admin", "service"])
async def test_a_profile_without_a_card_is_the_main_even_when_the_rest_of_the_batch_refuses(sockdir, monkeypatch, who):
    """У профиля администратора и служебного карточки нет: главная на месте нажатого, а отказы прочих чтений той же
    пачки им не мешают — до второго захода дело не доходит."""
    called: list[dict[str, Any]] = []

    async def main(**ctx: Any) -> tuple[str, Any]:
        called.append(ctx)
        return "main", InlineKeyboardMarkup(inline_keyboard=[])
    monkeypatch.setitem(home.MAINS, "admin", main)
    async with entry(sockdir) as s:
        p = dataclasses.replace(_profile(3, ""), admin=who == "admin", service=who == "service")
        await _card(s, p)
        await _press_open(s)
        assert len(called) == 1, "нет главной на месте карточки"
        assert [n for n in s.agent.batches if n > 1] == [len(CARD_OPS)], "лишний заход за профилем без карточки"
        answers = [m for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]
        assert [(a.text, bool(a.show_alert)) for a in answers] == [(None, False)], "отказ чтения дошёл до человека"
        assert any(m.__api_method__ == "editMessageText" for m in s.tg.sent)


async def test_a_profile_gone_between_the_reads_is_the_toast_of_no_profile(sockdir):
    async with entry(sockdir) as s:
        await _card(s, _profile(3, "A"), {"subscription.get": ("failed", {"why": "no_profile"})})
        await _press_open(s)
        answers = [m for m in s.tg.sent if m.__api_method__ == "answerCallbackQuery"]
        assert [(a.text, a.show_alert) for a in answers] == [(Toast.no_profile, True)]
        assert not any(m.__api_method__ == "editMessageText" for m in s.tg.sent)


# ── второй заход и строка переезда карточки ───────────────────────────────────

class _Ops:
    def __init__(self, module: str) -> None:
        self.module = module

    def __getattr__(self, op: str) -> Any:
        return SimpleNamespace(call=lambda *a, _op=f"{self.module}.{op}": (_op, a))


class _Link:
    """Связь карточки глазами теста: вызов — (операция, аргументы); пачка отвечает по таблице и копит вызовы."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers: dict[str, Any] = answers
        self.batches: list[list[tuple[str, tuple]]] = []

    def of(self, api: type, module: str) -> _Ops:
        return _Ops(module)

    async def batch(self, *calls: tuple[str, tuple]) -> list[Any]:
        self.batches.append(list(calls))
        return [self.answers[op] for op, _ in calls]


# числа людей отличны от чисел профилей и шлюзов: строка из чужих полей не совпала бы
_PROG = Progress(profiles_done=5, profiles_total=6, devices_done=1, devices_total=2, gateways_done=3, gateways_total=4,
                 moved=7, complete=False)
_CAP = SimpleNamespace(cap=24)


def _answers(stage: str, progress: Any, kind: str | None) -> dict[str, Any]:
    zero = SimpleNamespace(rx=0, tx=0)
    return {
        "users.get": _profile(3, "A"), "people.recipients": [], "devices.list": None, "devices.lent": [],
        "devices.seats": SimpleNamespace(used=0, limit=3), "traffic.of_devices": [],
        "subscription.get": SimpleNamespace(kind=kind, start=None, end=None, end_shown=None, status="active", left_s=0,
                                            warned=False, pause=None, pause_balance=0),
        "traffic.month": SimpleNamespace(rf_month=zero, month=zero, limit=0, bonus=0),
        "blocks.profile": SimpleNamespace(reasons=[]), "blocks.devices": [], "slots.list": [],
        "routing.subject": SimpleNamespace(state="off", on=0, total=0),
        "routing.grant": SimpleNamespace(allowed=False, implied=False),
        "migration.state": MigrationState(stage=stage), "migration.progress": progress,
        "subscription.credit_for": _CAP}


async def _no_devices(*a: Any) -> list:
    return []


@pytest.mark.parametrize("kind", [None, "month"])
@pytest.mark.parametrize("stage", ["running", "prepared"])
async def test_the_second_read_is_only_the_cap_of_the_kind_and_the_progress_of_a_running_migration(monkeypatch, kind,
                                                                                                  stage):
    """Второй заход — одной пачкой и только по ответам первой: потолок счёта паузы — когда у подписки есть вид, ход
    переезда своего профиля — когда переезд идёт; ни того, ни другого — второго захода нет."""
    monkeypatch.setattr(card.reads, "devices_all", _no_devices)
    link = _Link(_answers(stage, _PROG, kind))
    s = await card.seen(link, 3)  # type: ignore[arg-type]
    assert s is not None
    want = ([("subscription.credit_for", (3, kind))] if kind else []) + (
        [("migration.progress", (3,))] if stage == "running" else [])
    assert link.batches[1:] == ([want] if want else []), "второй заход не по ответам первой"
    assert s.credit is (_CAP if kind else None) and s.progress is (_PROG if stage == "running" else None)


@pytest.mark.parametrize("stage, progress, line", [
    ("running", _PROG, (1, 2)),
    ("running", dataclasses.replace(_PROG, devices_done=0, devices_total=0), None),
    ("prepared", _PROG, None),
], ids=["running", "no-own-devices", "not-running"])
async def test_the_card_line_of_a_migration_is_the_progress_of_its_profile(monkeypatch, stage, progress, line):
    """Идёт переезд — строка из устройств людей своего профиля; не идёт — строки нет; устройств людей в составе нет —
    строки нет."""
    words = MagicMock()
    monkeypatch.setattr(card, "words", words)
    monkeypatch.setattr(card, "kb", MagicMock())
    monkeypatch.setattr(card, "_name", lambda s: "A")
    monkeypatch.setattr(card, "rows", lambda *a: [])
    monkeypatch.setattr(card.reads, "devices_all", _no_devices)
    link = _Link(_answers(stage, progress, None))
    s = await card.seen(link, 3)  # type: ignore[arg-type]
    assert s is not None
    card.parts(None, s, arrows=False)  # type: ignore[arg-type]
    assert [c.args for c in words.migration_value.call_args_list] == ([line] if line else []), "строка не своего хода"
    assert (words.terms.call_args.kwargs["migration"] == "") is (line is None)
