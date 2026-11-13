"""Карточка слота и её действия на подставном агенте: роутер настроек, макет Bot API, хранилище бота
во временном каталоге; прежний слой — только имя бота для ссылок.

- карточка — чтение агента `slots.card` (в пачку оно не идёт) и строка набора `updates.fleet_card`,
  экран — тот же текст, что из её вида; слота нет — всплывашка «такого шлюза нет», экрана нет;
- пинг при открытии меряется мостом, только когда замера нет в памяти и недавний не отказал;
- «⭐ По умолчанию» — действие агента `slots.prefer` от нажавшего под ключом события, один раз; на
  месте — «✏️ Изменить»;
- ввод подписи уходит агенту `slots.label` уже в форме записи (пробелы схлопнуты, не длиннее 20) и
  возвращает «✏️ Изменить» через реестр экранов — тоже над агентом;
- «SMB в туннеле», который не включить, — всплывашка со словами причины по коду чтения, без диалога
  и без действия;
- «🔑 Ключи линка»: слоты смены — чтением агента; один слот — сразу диалог по его карточке; ни одного
  — всплывашка без диалога.

Цена ошибки: карточка, собранная мимо агента, — без прав и с другим снимком; пинг при каждом
открытии — секунды спиннера у лежащего шлюза; подпись длиннее поля договора — отказ провода вместо
прежней обрезки; действие без ключа — двойное нажатие переставит ⭐ дважды.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.access.model import Who
from awgbot.agent.slots import model as sm
from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.agent import AgentClient
from awgbot.bot.callbacks import GwSlotCB, SetCB
from awgbot.bot.handlers import settings as settings_h
from awgbot.bot.handlers.settings.slotcards import label_of
from awgbot.bot.screens import slots as sc
from awgbot.bot.store import Store
from awgbot.bot.texts.refusals.slots import SMB_BLOCKED
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent

pytestmark = pytest.mark.e2e

UID = 4343
ACTOR = f"telegram:{UID}"
CARD_BTN = GwSlotCB(action="card", slot=1).pack()


class Counting:
    """Транспорт клиента, который считает обходы агента: вызов и пачка — по одному."""

    def __init__(self, inner: FakeAgent) -> None:
        self.inner, self.trips = inner, []

    @property
    def via(self) -> str:
        return self.inner.via

    def call(self, method, params=None, **kw):
        if method != "access.whoami":                # «кто я» на входе каждого события — не экран
            self.trips.append(method)
        return self.inner.call(method, params, **kw)

    def call_batch(self, calls, **kw):
        self.trips.append(tuple(op for op, _p in calls))
        return self.inner.call_batch(calls, **kw)

    def hello(self, **kw):
        return self.inner.hello(**kw)


class Former:
    """Прежний слой моста: имя бота для ссылок."""

    bot_username = "test_bot"


def _pings(fake: FakeAgent) -> list[int]:
    """Замеры пинга — действия агента по слоту."""
    return [int(a.args["slot"]) for a in fake.acts if a.op == "slots.ping"]


def _card(fake: FakeAgent, *, ping: sm.Ping | None = None, failed: bool = False, rows: int = 1) -> sm.Card:
    card = fake.samples["slots.card"]
    row = replace(card.rows[0], ping=ping)
    more = [replace(row, gateway=replace(row.gateway, id=n + 1, preferred=False), active=False, display=f"Pi{n + 1}",
                    device=replace(row.device, id=20 + n, name=f"Pi{n + 1}")) for n in range(1, rows)]
    return replace(card, rows=[row, *more], ping_failed=failed)


@pytest.fixture()
def fake():
    agent = FakeAgent("client")
    agent.answer("access.whoami", Who(actor=ACTOR, participant=1, roles=["admin"], profile=None, holder=None,
                                      held=[], name="Admin"))
    agent.answer("slots.card", _card(agent, ping=sm.Ping(ms=43, at="2026-01-01T00:00:00+00:00")))
    agent.answer("updates.fleet_card", None)         # шлюза в наборе нет — строки набора в карточке нет
    return agent


@pytest.fixture()
def world(fake, tmp_path):
    counting = Counting(fake)
    router = settings_h.router
    router._parent_router = None                     # роутер модульный: отцепить от диспетчера соседнего теста
    former = Former()
    dp = dispatcher(AgentClient.connect(counting), router, role="admin", store=Store(str(tmp_path / "ui.db")))
    dp["services"] = former
    return Chat(dp, UID), counting, former


def _bodies(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _screen(chat: Chat):
    return next(c for c in reversed(chat.calls) if c.head.startswith(("+ send", "= edit")))


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _acts(fake: FakeAgent) -> list[tuple[str, str | None, dict]]:
    return [(a.op, a.actor, dict(a.args)) for a in fake.acts]


def _card_text(card: sm.Card, ping_ms: int | None = None) -> str:
    st = sc.card_state(card, bot="test_bot", ping_ms=ping_ms)
    return texts.gateway_card_text(st, st["states"])


async def test_the_card_is_one_agent_read_and_its_screen(world, fake):
    chat, counting, _former = world
    await chat.press(CARD_BTN)
    assert counting.trips == ["slots.card", "updates.fleet_card"]
    assert _bodies(chat)[-1] == _card_text(fake.samples["slots.card"])
    assert _pings(fake) == [], "пинг в памяти есть — замер не нужен"


async def test_a_missing_slot_is_the_former_alert(world, fake):
    chat, _counting, _former = world
    fake.refuse("slots.card", "failed", {"why": "no_slot"})
    await chat.press(CARD_BTN)
    assert _toasts(chat) == [texts.GATEWAY_GONE] and _bodies(chat) == []


async def test_the_ping_is_measured_on_open_only_without_a_memory_and_a_recent_failure(world, fake):
    chat, _counting, _former = world
    fake.answer("slots.card", _card(fake))
    fake.answer("slots.ping", 42)
    await chat.press(CARD_BTN)
    assert _pings(fake) == [1]
    assert _bodies(chat)[-1] == _card_text(_card(fake), ping_ms=42)
    fake.answer("slots.card", _card(fake, failed=True))
    await chat.press(CARD_BTN)
    assert _pings(fake) == [1], "недавний отказ пинга — повторного замера при открытии нет"


async def test_the_default_toggle_is_one_agent_act_and_shows_the_edit_screen(world, fake):
    chat, _counting, _former = world
    fake.answer("slots.card", _card(fake, ping=sm.Ping(ms=43, at=""), rows=2))
    await chat.press(GwSlotCB(action="pref", slot=1).pack())
    assert _acts(fake) == [("slots.prefer", ACTOR, {"slot": None})], "у ✅ — снять вовсе"
    st = sc.card_state(_card(fake, ping=sm.Ping(ms=43, at=""), rows=2), bot="test_bot")
    assert _bodies(chat)[-1] == texts.gateway_edit_text(st)
    assert _screen(chat).markup is not None


async def test_the_label_goes_in_its_written_form_and_returns_to_the_edit_screen(world, fake):
    chat, _counting, _former = world
    await chat.press(GwSlotCB(action="label", slot=1).pack())
    raw = "  дача    у самой   реки за лесом  "
    await chat.say(raw)
    assert label_of(raw) == "дача у самой реки за"
    assert _acts(fake) == [("slots.label", ACTOR, {"slot": 1, "label": label_of(raw)})]
    st = sc.card_state(fake.samples["slots.card"], bot="test_bot")
    assert _bodies(chat)[-1].endswith(texts.gateway_edit_text(st))


@pytest.mark.parametrize("code", sorted(SMB_BLOCKED))
async def test_a_blocked_smb_toggle_is_a_toast_with_the_reason(world, fake, code):
    chat, _counting, _former = world
    fake.answer("slots.smb_tunnel", sm.SmbTunnel(on=False, blocked=code))
    await chat.press(GwSlotCB(action="smb_ask").pack())
    assert _toasts(chat) == [SMB_BLOCKED[code]] and _bodies(chat) == [] and fake.acts == []


async def test_turning_smb_off_asks_first(world, fake):
    chat, _counting, _former = world
    fake.answer("slots.smb_tunnel", sm.SmbTunnel(on=True, blocked="resolver"))
    await chat.press(GwSlotCB(action="smb_ask").pack())
    assert _bodies(chat)[-1] == texts.gateway_smb_ask(False) and fake.acts == []


async def test_link_keys_with_one_gateway_open_its_dialog(world, fake):
    chat, counting, _former = world
    await chat.press(SetCB(sec="lk", act="do", key="pick").pack())
    assert counting.trips == ["slots.rekey_slots", "slots.card", "updates.fleet_card"]
    st = sc.card_state(fake.samples["slots.card"], bot="test_bot")
    assert _bodies(chat)[-1] == texts.gateway_keys_ask(st, False)
    want = kb.gateway_keys_confirm(1)
    assert [[b.callback_data for b in r] for r in _screen(chat).markup.inline_keyboard] == \
        [[b.callback_data for b in r] for r in want.inline_keyboard]


async def test_link_keys_without_a_capable_gateway_is_a_toast_without_a_dialog(world, fake):
    chat, counting, _former = world
    fake.answer("slots.rekey_slots", [])
    await chat.press(SetCB(sec="lk", act="do", key="pick").pack())
    assert len(_toasts(chat)) == 1 and _bodies(chat) == [] and counting.trips == ["slots.rekey_slots"]
