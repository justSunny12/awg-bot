"""Переезд профилей у администратора на подставном агенте: обработчики раздела настроек, макет Bot API,
хранилище бота во временном каталоге — без базы агента и службы хоста (гостевой экземпляр — диспетчером
гостя над настоящим агентом).

- экран рычага — одна пачка чтений: состояние рычага и то, что экран показывает; от нажавшего;
- кнопка со старого сообщения (рычаг не в том состоянии) — всплывашка, ни одного действия;
- включение, отмена, завершение — действия агента от `telegram:<номер>` под ключом нажатия; итог —
  записью в чате, раздел «🔧 Сервис» следом;
- отказ со словами — словами реестра отказов в записи итога; без слов — действия на экране нет,
  отказ уходит наверх;
- итог завершения — до перезапуска: перезапуск назначается после записи и только когда интерфейс
  стал основным (имя — действием агента, один раз);
- на гостевом экземпляре рычаг, как прежде, отвечает загородкой гостя и до переезда не доходит.

Цена ошибки: экран, собранный не одной пачкой, показывает подтверждение для переезда, который уже
кончился; действие мимо агента или не от нажавшего — без прав и журнала; перезапуск раньше итога —
администратор не узнаёт, кто потерял связь.
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.model import Who
from awgbot.agent.migration import model as mm
from awgbot.agent.resolver.model import ResolverInfo
from awgbot.bot import texts
from awgbot.bot.agent import AgentClient
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.settings import _router, migbridge
from awgbot.bot.store import Store
from awgbot.bot.texts.refusals import migration as words
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent, fill
from tests.fakeagent_samples import ADMIN, ADMIN_TG

pytestmark = pytest.mark.e2e

ACTOR = f"telegram:{ADMIN_TG}"
RUNNING = mm.MigrationState(stage="running", blocked="running")
PREPARED = mm.MigrationState(stage="prepared", blocked="prepared")
SVC = "DUMMY-svc"


class Counting:
    """Транспорт клиента, который считает обходы агента: вызов и пачка — по одному."""

    def __init__(self, inner: FakeAgent) -> None:
        self.inner, self.trips = inner, []

    @property
    def via(self) -> str:
        return self.inner.via

    def call(self, method, params=None, **kw):
        self.trips.append(method)
        return self.inner.call(method, params, **kw)

    def call_batch(self, calls, **kw):
        self.trips.append(tuple(op for op, _p in calls))
        return self.inner.call_batch(calls, **kw)

    def hello(self, **kw):
        return self.inner.hello(**kw)


@pytest.fixture()
def fake():
    agent = FakeAgent("client")
    agent.answer("access.whoami", Who(actor=ACTOR, participant=ADMIN, roles=["admin"], profile=None, holder=None,
                                      held=[], name="Admin"))
    agent.answer("migration.state", PREPARED)
    return agent


@pytest.fixture()
def bridged(monkeypatch):
    """Мост к прежнему слою — заглушками: раздел «🔧 Сервис», имя бота, шлюзы, поколение, перезапуск."""
    from aiogram.types import InlineKeyboardMarkup
    events: list[str] = []

    async def svc_screen():
        events.append("svc")
        return SVC, InlineKeyboardMarkup(inline_keyboard=[])

    async def old_uplink():
        return [], frozenset()

    monkeypatch.setattr(migbridge, "svc_screen", svc_screen)
    monkeypatch.setattr(migbridge, "bot_username", lambda: "")
    monkeypatch.setattr(migbridge, "old_uplink", old_uplink)
    monkeypatch.setattr(migbridge, "generation_pending", lambda: False)
    monkeypatch.setattr(migbridge, "restart_later", lambda bot, chat_id: events.append("restart"))
    return events


@pytest.fixture()
def world(fake, bridged, tmp_path):
    counting = Counting(fake)
    router = _router.router
    router._parent_router = None                     # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(counting), router, role="admin", store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, ADMIN_TG), counting


def _press(key: str) -> str:
    return SetCB(sec="mig", act="do", key=key).pack()


def _trips(counting: Counting) -> list:
    return [t for t in counting.trips if t != "access.whoami"]


def _sent(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


# ── экраны ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key, read, state", [
    ("start", "migration.start_preview", PREPARED), ("pending", "migration.pending", RUNNING),
    ("orphans", "migration.orphan_names", PREPARED), ("finish", "migration.finish_preview", RUNNING),
    ("cancel", "migration.moved_devices", RUNNING)])
async def test_each_lever_screen_is_one_batch_from_the_presser(fake, world, key, read, state):
    fake.answer("migration.state", state)
    chat, counting = world
    await chat.press(_press(key))
    assert _trips(counting) == [("migration.state", read)]
    assert {c.actor for c in fake.calls if c.op != "access.whoami"} == {ACTOR} and fake.acts == []
    assert _sent(chat), "экран не показан"


async def test_the_orphans_list_the_names_the_agent_gives(fake, world):
    fake.answer("migration.orphan_names", [mm.DeviceName(profile="Vera", device="Phone")])
    chat, _ = world
    await chat.press(_press("orphans"))
    assert "• Vera — Phone" in _sent(chat)[-1]


@pytest.mark.parametrize("key, state, toast", [
    ("finish!", PREPARED, "Переезд сейчас не идёт — экран устарел"),
    ("cancel!", PREPARED, "Переезд сейчас не идёт — экран устарел"),
    ("start!", RUNNING, "Переезд уже идёт — экран устарел"),
    ("start!", mm.MigrationState(stage="off", blocked=None), "Переезд не настроен: пустые ключи в app.yaml")])
async def test_a_button_from_an_old_message_does_nothing(fake, world, key, state, toast):
    fake.answer("migration.state", state)
    chat, _ = world
    await chat.press(_press(key))
    assert _toasts(chat) == [toast] and fake.acts == [] and _sent(chat) == []


# ── действия ─────────────────────────────────────────────────────────────────

async def test_start_is_an_action_of_the_presser_and_leaves_a_record(fake, world, bridged):
    fake.answer("migration.start", fill(mm.Started, started=True, born=2, devices=2, profiles=1))
    chat, _ = world
    await chat.press(_press("start!"))
    assert [(a.op, a.actor) for a in fake.acts] == [("migration.start", ACTOR)]
    assert fake.acts[0].idem and fake.acts[0].idem.startswith(f"{ADMIN_TG}:"), "действие не под ключом нажатия"
    record = [b for b in _sent(chat) if b.startswith("🚚 Переезд начат")]
    assert record and "Новых конфигураций создано: 2" in record[0]
    assert bridged == ["svc"] and _sent(chat)[-1] == SVC


async def test_a_refusal_in_words_goes_into_the_record(fake, world):
    fake.refuse("migration.start", "failed", {"why": "reserve_away", "peer": "Beta"})
    chat, _ = world
    await chat.press(_press("start!"))
    expected = texts.migration.migration_start_refused(words.AWAY.format(name="Beta"))
    assert expected in _sent(chat)


async def test_a_refusal_without_words_is_not_a_record(fake, world):
    fake.answer("migration.state", RUNNING)
    fake.refuse("migration.cancel", "failed", {"why": "conflict"})
    chat, _ = world
    with pytest.raises(Exception):
        await chat.press(_press("cancel!"))
    assert not any(b.startswith("⚠️ <b>Не удалось отменить") for b in _sent(chat))


async def test_cancel_records_how_many_moved(fake, world):
    fake.answer("migration.state", RUNNING)
    fake.answer("migration.cancel", 1)
    chat, _ = world
    await chat.press(_press("cancel!"))
    assert [a.op for a in fake.acts] == ["migration.cancel"]
    assert texts.migration_cancelled(1) in _sent(chat)


async def test_finish_records_the_result_before_the_restart_is_set(fake, world, bridged):
    fake.answer("migration.state", RUNNING)
    fake.answer("migration.finish", mm.Finished(pairs=1, dropped=[mm.DeviceName(profile="Vera", device="Phone")],
                                                failed=[]))
    fake.answer("migration.promoted_pop", "awg1")
    fake.answer("resolver.info", fill(ResolverInfo, dns1="10.9.1.1", mode="private"))
    chat, _ = world
    await chat.press(_press("finish!"))
    assert [a.op for a in fake.acts] == ["migration.finish", "migration.promoted_pop"]
    bodies = _sent(chat)
    finished = next(i for i, b in enumerate(bodies) if b.startswith("✅ Переезд завершён"))
    assert "Vera — Phone" in bodies[finished]
    promoted = next(i for i, b in enumerate(bodies) if "Основным интерфейсом назначен" in b)
    assert finished < promoted and "10.9.1.1" in bodies[promoted]
    assert bridged == ["svc", "restart"], "перезапуск — после записи итога и раздела"


async def test_finish_without_a_promoted_interface_sets_no_restart(fake, world, bridged):
    fake.answer("migration.state", RUNNING)
    fake.answer("migration.finish", mm.Finished(pairs=0, dropped=[], failed=[mm.DeviceName(profile="V", device="P")]))
    chat, _ = world
    await chat.press(_press("finish!"))
    assert "restart" not in bridged
    assert any(b.startswith("⚠️ Завершено не до конца") for b in _sent(chat))


# ── гостевой экземпляр ───────────────────────────────────────────────────────

@pytest.mark.parametrize("key", ["start", "start!", "finish", "finish!", "cancel", "cancel!", "pending", "orphans"])
async def test_on_the_guest_the_lever_gets_the_former_toast_and_reaches_no_operation(services, monkeypatch, key):
    """Гостевой экземпляр видит на рычаге то же, что прежде: загородку гостя (всплывашка «на резерве
    недоступно») — до обработчика; ни чтения, ни действия переезда (отказ `guest` у договора отмены
    гость не слышит, как не видел и прежнюю отмену)."""
    from tests.e2e.test_reserve_guest_mode import _Run           # диспетчер гостя с его загородкой, как в бою
    from awgbot.agent.reserve.guest import guest as guest_svc
    from awgbot.common import config
    monkeypatch.setattr(config, "GUEST", True)
    hits: list[str] = []
    for op in ("state", "start", "cancel", "finish"):
        monkeypatch.setattr(services.agent.migration, op, lambda *a, _op=op, **k: hits.append(_op))
    calls = await _Run(services).press(_press(key))
    assert [type(c).__name__ for c in calls] == ["AnswerCallbackQuery"]
    assert calls[0].text == guest_svc.GUEST_REFUSED and calls[0].show_alert is True
    assert hits == []
