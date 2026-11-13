"""Общие разделы настроек и «🔧 Сервис» на подставном агенте: диспетчер общих разделов роли, макет
Bot API, хранилище бота во временном каталоге — без базы агента и службы хоста.

- «🔔 Уведомления», «🩺 Мониторинг», «👥 События» читают значения одной операцией модуля настроек
  агента от нажавшего — и текст, и клавиатура показывают ответ агента, а не файлы настроек;
- тумблер, ввод числа — запись `settings.set` от нажавшего под ключом события;
- аварии на e-mail: агент отказал «ящик не подключён» — тот же вопрос с «✉️ Подключить ящик»,
  что при проверке заранее, тумблер не переключён;
- «🔧 Сервис» сервера — строка переезда одной пачкой модуля переезда; «переезд идёт» и «настроен»
  выводятся из стадии; перезапуск бота — сначала обещание `updates.restart_wait_put` (сообщение
  на месте меню), затем `updates.restart`, оба от нажавшего, разными ключами одного события;
- у шлюза модуля обновлений нет: перезапуск бота — прежним слоем, к агенту не ходит.

Цена ошибки: раздел, нарисованный по файлам мимо агента, показывает не то, что агент запишет; запись
мимо агента — без прав и журнала; перезапуск раньше обещания — новый процесс не найдёт сообщения и
меню останется висеть «перезапускается».
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.access.model import Who
from awgbot.agent.migration import model as mm
from awgbot.agent.settings import model as sm
from awgbot.bot import sections, store, texts
from awgbot.bot.agent import AgentClient
from awgbot.bot.roles import GATEWAY, MAIN
from awgbot.bot.sections import mon, ncl, notify
from awgbot.common import settings
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples import ADMIN, ADMIN_TG

pytestmark = pytest.mark.e2e

ACTOR = f"telegram:{ADMIN_TG}"


class Legacy:
    """Прежний слой — то, что разделам ещё нужно мостом: «несёт ли трафик», ящик почты для проверки
    заранее, перезапуск бота у шлюза; слоты аварийных смен шлюзов — у сборки без модуля слотов.
    Каждый вызов записывается."""

    def __init__(self, base: Path, *, gateway: bool = False, mailbox: bool = True) -> None:
        self.db = type("Db", (), {"path": str(base)})()
        self.mailbox, self.seen = mailbox, []
        if gateway:
            self.carries_traffic = lambda: False

    def gateway_rekey_slots(self):
        return []

    def gateway_token_slots(self):
        return []

    def email_configured(self) -> bool:
        return self.mailbox

    def set_restart_wait(self, chat: int, message: int) -> None:
        self.seen.append(("set_restart_wait", chat, message))

    def restart_bot(self) -> None:
        self.seen.append(("restart_bot",))


def _world(fake: FakeAgent, br, tmp_path: Path, **legacy):
    fake.answer("access.whoami", Who(actor=ACTOR, participant=ADMIN, roles=["admin"], profile=None, holder=None,
                                     held=[], name="A"))
    if br is not GATEWAY:                                # аварийных смен шлюзов некому — их кнопок нет
        fake.answer("slots.rekey_slots", [])
        fake.answer("slots.token_slots", [])
    old = Legacy(tmp_path / "bot.db", gateway=br is GATEWAY, **legacy)
    dp = dispatcher(AgentClient.connect(fake), sections.make_router(br), role="admin", store=store.of(old))
    dp["services"] = old
    return Chat(dp, ADMIN_TG), old


def _values(**held):
    """Ответ `settings.get`: названные ключи — значения, прочие — нет в файле."""
    def get(keys):
        return [sm.Value(key=k, kind=type(held[k]).__name__, text=str(held[k]).lower()
                         if isinstance(held[k], bool) else str(held[k])) if k in held
                else sm.Value(key=k, kind="absent", text="") for k in keys]
    return get


def _ops(fake: FakeAgent) -> list[tuple[str, str | None]]:
    return [(s.op, s.actor) for s in fake.calls if s.op != "access.whoami"]


def _last(chat: Chat):
    return [c for c in chat.calls if c.head.startswith(("+ send", "= edit"))][-1]


def _labels(chat: Chat) -> list[str]:
    markup = [c.markup for c in chat.calls if c.markup is not None][-1]
    return [b.text for row in markup.inline_keyboard for b in row]


@pytest.fixture()
def fake():
    return FakeAgent("client")


# ── чтение разделов ──────────────────────────────────────────────────────────

async def test_notify_shows_what_the_agent_read_in_one_operation_of_the_presser(fake, tmp_path):
    fake.answer("settings.get", _values(**{"quiet_hours.quiet_hours_enabled": False,
                                           "resource_alerts.thresholds_percent.cpu": 91}))
    settings.set_value("quiet_hours.quiet_hours_enabled", True)       # файлы говорят другое — экран им не верит
    chat, _ = _world(fake, MAIN, tmp_path)
    await chat.press(MAIN.cb.pack("notify"))
    assert _ops(fake) == [("settings.get", ACTOR)]
    assert list(fake.calls[-1].args["keys"]) == list(notify.KEYS)
    held = (await _held(fake, notify.KEYS))
    assert _last(chat).body == notify.text(MAIN, held)
    assert "CPU 91%" in _labels(chat) and not any("Тихие часы" in t and "✅" in t for t in _labels(chat))


async def _held(fake: FakeAgent, keys):
    from awgbot.bot.sections import conf
    got = fake.samples["settings.get"](list(keys))
    return conf.Conf({v.key: conf.decode(v) for v in got})


async def test_monitoring_reads_the_four_keys_of_the_role_at_once(fake, tmp_path):
    fake.answer("settings.get", _values(**{"app.monitoring.alert_streak": 9,
                                           "app.monitoring.service_failure_alert_minutes": 12}))
    chat, _ = _world(fake, MAIN, tmp_path)
    await chat.press(MAIN.cb.pack("mon"))
    assert _ops(fake) == [("settings.get", ACTOR)]
    assert list(fake.calls[-1].args["keys"]) == mon.keys_of(MAIN)
    assert "🔢 Замеров: 9" in _labels(chat)
    assert any(t.endswith(": 12 мин") and t.startswith(MAIN.mon_outage_button) for t in _labels(chat))


async def test_client_events_read_their_four_switches_at_once(fake, tmp_path):
    fake.answer("settings.get", _values(**{"notifications.client_events.grace": False}))
    chat, _ = _world(fake, MAIN, tmp_path)
    await chat.press(MAIN.cb.pack("ncl"))
    assert _ops(fake) == [("settings.get", ACTOR)]
    assert list(fake.calls[-1].args["keys"]) == list(ncl.KEYS)
    assert _last(chat).markup == ncl.keyboard(MAIN, await _held(fake, ncl.KEYS))


async def test_the_gateway_reads_its_sections_from_its_agent(tmp_path):
    fake = FakeAgent("gateway")
    fake.answer("settings.get", _values(**{"app.gateway.handshake_max_age": 90}))
    chat, _ = _world(fake, GATEWAY, tmp_path)
    await chat.press(GATEWAY.cb.pack("mon"))
    assert _ops(fake) == [("settings.get", ACTOR)]
    assert any(t.endswith(": 2 мин") for t in _labels(chat))           # 90 с — вверх до 2 мин, как прежде


# ── запись ───────────────────────────────────────────────────────────────────

async def test_a_toggle_is_written_by_the_agent_for_the_presser(fake, tmp_path):
    chat, _ = _world(fake, MAIN, tmp_path)
    await chat.press(MAIN.cb.pack("notify", "toggle", "quiet_hours.quiet_hours_enabled"))
    acts = [(d.op, d.actor, d.args, d.outcome) for d in fake.acts]
    # ключа нет в файле — умолчание раздела «включено», нажатие выключает
    assert acts == [("settings.set", ACTOR, {"key": "quiet_hours.quiet_hours_enabled", "value": "false"}, "ok")]
    assert fake.acts[0].idem and fake.acts[0].idem.endswith(".1")


async def test_mail_alarms_refused_for_no_mailbox_ask_to_connect_one(fake, tmp_path):
    fake.refuse("settings.set", "failed", {"why": sm.NO_MAILBOX})
    chat, _ = _world(fake, MAIN, tmp_path, mailbox=True)        # проверка заранее пропустила: ящик отключили
    await chat.press(MAIN.cb.pack("notify", "toggle", "notifications.email_fallback"))
    assert [(d.op, d.outcome) for d in fake.acts] == [("settings.set", "failed")]
    last = _last(chat)
    assert last.body == texts.email_not_configured("notify")
    assert last.markup == sections.email.offer_kb(MAIN, "notify")


async def test_mail_alarms_without_a_mailbox_are_stopped_before_the_agent(fake, tmp_path):
    chat, _ = _world(fake, MAIN, tmp_path, mailbox=False)
    await chat.press(MAIN.cb.pack("notify", "toggle", "notifications.email_fallback"))
    assert fake.acts == [] and _last(chat).body == texts.email_not_configured("notify")


# ── «🔧 Сервис» ──────────────────────────────────────────────────────────────

async def test_the_service_screen_reads_the_migration_in_one_batch(fake, tmp_path):
    fake.answer("migration.state", mm.MigrationState(stage="running", blocked="running"))
    fake.answer("migration.progress", mm.Progress(profiles_done=1, profiles_total=2, devices_done=3,
                                                  devices_total=4, complete=False))
    chat, _ = _world(fake, MAIN, tmp_path)
    await chat.press(MAIN.cb.pack("svc"))
    assert _ops(fake) == [("migration.state", ACTOR), ("migration.progress", ACTOR), ("migration.orphans", ACTOR),
                          ("slots.rekey_slots", ACTOR), ("slots.token_slots", ACTOR)]
    body = _last(chat).body or ""
    assert "🚚 Переезд идёт: переехали 1 из 2 профилей · 3 из 4 устройств" in body
    assert "👥 Кто не переехал" in _labels(chat)


@pytest.mark.parametrize("stage, orphans, shown", [
    ("off", [5], []),                                      # не настроен — ни «начать», ни переехавших
    ("prepared", [5, 6], ["🚚 Начать переезд", "⚠️ Переехали до отмены: 2"]),
    ("prepared", [], ["🚚 Начать переезд"]),
])
async def test_the_migration_buttons_follow_the_stage(fake, tmp_path, stage, orphans, shown):
    fake.answer("migration.state", mm.MigrationState(stage=stage, blocked=None))
    fake.answer("migration.orphans", orphans)
    chat, _ = _world(fake, MAIN, tmp_path)
    await chat.press(MAIN.cb.pack("svc"))
    labels = _labels(chat)
    assert [t for t in labels if t.startswith(("🚚", "⚠️ Переехали", "👥"))] == shown
    assert "🚚 Переезд идёт" not in (_last(chat).body or "")


async def test_restarting_the_bot_promises_first_and_restarts_after(fake, tmp_path):
    chat, old = _world(fake, MAIN, tmp_path)
    await chat.press(MAIN.cb.pack("svc", "do", "bot!"))
    acts = [(d.op, d.actor, d.outcome) for d in fake.acts]
    assert acts == [("updates.restart_wait_put", ACTOR, "ok"), ("updates.restart", ACTOR, "ok")]
    promise = fake.acts[0]
    assert promise.args["chat"] == ADMIN_TG and promise.args["message"] >= 1
    assert promise.idem and promise.idem.endswith(".1") and fake.acts[1].idem == promise.idem[:-1] + "2"
    assert _last(chat).body == sections.svc.BOT_RESTARTING
    assert old.seen == []                                  # прежним слоем — ничего


async def test_the_gateway_restarts_its_bot_by_the_former_layer(tmp_path):
    fake = FakeAgent("gateway")
    chat, old = _world(fake, GATEWAY, tmp_path)
    await chat.press(GATEWAY.cb.pack("svc", "do", "bot!"))
    # обещание «бот перезапускается» — отметка интерфейса в хранилище бота; перезапуск — прежним слоем
    assert [s[0] for s in old.seen] == ["restart_bot"]
    assert store.of(old).restart_wait_take() is not None
    assert fake.acts == []

