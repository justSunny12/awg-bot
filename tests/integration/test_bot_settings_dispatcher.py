"""Общие разделы настроек и «🔧 Сервис» через диспетчер роли над настоящим агентом (как в сборке процесса).

- раздел читает значения модулем настроек агента по проводу, от нажавшего: без роли администратора в
  идентичности агент отказывает, и человек слышит «кнопка устарела», а не экран по файлам;
- тумблер из чата — действие агента в журнале от `telegram:<номер>`, значение в файле перевёрнуто;
- экран, собранный через агента, — те же байты, что прежняя сборка того же раздела вне события;
- «🔧 Сервис»: перезапуск бота — обещание и перезапуск действиями модуля обновлений агента в журнале,
  обещание лежит у агента для нового процесса; строка переезда — пачкой модуля переезда;
- аварии на e-mail без ящика агент не включает ни у сервера, ни у шлюза — правило у агента, не только
  у бота.

Цена ошибки: раздел, который молча идёт мимо агента, показывает экран, когда агент отказал бы; правило
«без ящика не включать» только в боте — запись с другого входа включит аварии, которым некуда уйти.
"""
from __future__ import annotations

import pytest

from awgbot.agent.settings import model as sm
from awgbot.bot import sections, ui
from awgbot.bot.agent import ApiError, scope
from awgbot.bot.roles import MAIN
from awgbot.bot.sections import notify
from awgbot.common import config, settings
from tests.botagent import client_of, dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

FALLBACK = "notifications.email_fallback"


def _journal(services) -> list[tuple[str, str, str]]:
    """Действия журнала, кроме записи имени аккаунта на входе (её пишет охрана входа)."""
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


def _chat(services) -> Chat:
    return Chat(dispatcher_of("client", services), config.ADMIN_ID)


def _edits(chat: Chat):
    return [c for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _mailbox(services) -> None:
    services.email_save("admin@example.org", "DUMMY", "imap.example.org", 993, "smtp.example.org", 587)


# ── чтение ───────────────────────────────────────────────────────────────────

async def test_the_section_is_read_through_the_agent_and_matches_the_former_build(services, monkeypatch):
    services.ensure_admin_client()
    settings.set_value("quiet_hours.quiet_hours_enabled", False)
    asked: list[list[str]] = []
    real = services.agent.settings.get

    def spy(keys):
        asked.append(list(keys))
        return real(keys)
    monkeypatch.setattr(services.agent.settings, "get", spy)
    former = await sections.screen("notify", MAIN, services)          # вне события — прежний путь
    assert asked == [list(notify.KEYS)]
    chat = _chat(services)
    await chat.press(MAIN.cb.pack("notify"))
    assert asked == [list(notify.KEYS)] * 2
    last = _edits(chat)[-1]
    assert (last.body, last.markup) == former


async def test_without_the_admin_role_the_agent_refuses_and_no_screen_is_drawn(services):
    chat = _chat(services)                                     # роль — по окружению, у агента её нет
    await chat.press(MAIN.cb.pack("notify"))
    assert [c.toast for c in chat.calls if c.toast] == [ui.Toast.stale]
    assert _edits(chat) == []


# ── запись ───────────────────────────────────────────────────────────────────

async def test_a_toggle_from_the_chat_is_journaled_and_written(services):
    services.ensure_admin_client()
    settings.set_value("resource_alerts.enabled", True)
    chat = _chat(services)
    await chat.press(MAIN.cb.pack("notify", "toggle", "resource_alerts.enabled"))
    assert settings.get_bool("resource_alerts.enabled", True) is False
    assert _journal(services) == [(f"telegram:{config.ADMIN_ID}", "settings.set", "ok")]


async def test_mail_alarms_need_a_mailbox_at_the_agent_of_the_server(services):
    services.ensure_admin_client()
    agent = client_of(services)
    with scope(f"telegram:{config.ADMIN_ID}", "1:2:x"):
        with pytest.raises(ApiError) as e:
            await agent.settings.set(FALLBACK, "true")
        assert (e.value.name, e.value.data.get("why")) == ("failed", sm.NO_MAILBOX)
        assert settings.get_bool(FALLBACK, False) is False
        await agent.settings.set(FALLBACK, "false")             # выключить можно и без ящика
    _mailbox(services)
    with scope(f"telegram:{config.ADMIN_ID}", "1:3:x"):
        await agent.settings.set(FALLBACK, "true")
    assert settings.get_bool(FALLBACK, False) is True


def test_mail_alarms_need_a_mailbox_at_the_agent_of_the_gateway(tmp_path, monkeypatch):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    from awgbot.proto.errors import ApiError as Refusal
    from awgbot.runtime import linkclient
    monkeypatch.setattr(linkclient, "enabled", lambda: False)
    d = Database(str(tmp_path / "gw.db"))
    d.init_schema()
    try:
        gw = GatewayServices(d)
        with pytest.raises(Refusal) as e:
            gw.agent.settings.set(FALLBACK, "true")
        assert e.value.data.get("why") == sm.NO_MAILBOX
        _mailbox(gw)
        assert gw.agent.settings.set(FALLBACK, "true").text == "true"
    finally:
        d.close()


# ── «🔧 Сервис» ──────────────────────────────────────────────────────────────

async def test_restarting_the_bot_goes_through_the_agent_and_leaves_the_promise_there(services, monkeypatch):
    services.ensure_admin_client()
    restarted: list[bool] = []
    monkeypatch.setattr(services.agent.updates, "restart", lambda: restarted.append(True))
    chat = _chat(services)
    await chat.press(MAIN.cb.pack("svc", "do", "bot!"))
    actor = f"telegram:{config.ADMIN_ID}"
    assert _journal(services) == [(actor, "updates.restart_wait_put", "ok"), (actor, "updates.restart", "ok")]
    assert restarted == [True]
    promise = services.agent.updates.restart_wait_pop()
    assert promise is not None and promise.chat == config.ADMIN_ID
    assert _edits(chat)[-1].body == sections.svc.BOT_RESTARTING


async def test_the_service_screen_through_the_agent_is_the_former_screen(services, monkeypatch):
    services.ensure_admin_client()
    batches: list[tuple[str, ...]] = []
    from awgbot.bot.screens import service
    real = service.migration

    async def spy(agent):
        batches.append(("migration",))
        return await real(agent)
    monkeypatch.setattr(service, "migration", spy)
    former = await sections.screen("svc", MAIN, services)             # вне события — прежний слой
    assert batches == []
    chat = _chat(services)
    await chat.press(MAIN.cb.pack("svc"))
    assert batches == [("migration",)]
    last = _edits(chat)[-1]
    assert (last.body, last.markup) == former
