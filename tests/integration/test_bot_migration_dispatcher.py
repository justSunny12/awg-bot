"""Переезд профилей через диспетчер роли над настоящим агентом (как в сборке процесса): охрана входа,
мост к прежнему слою и действие из чата в журнале агента.

- экран рычага собирается над агентом (одна пачка состояния и чтения экрана), а не прежним слоем;
- включение из чата — действие агента от `telegram:<номер>` администратора, в журнале действий;
  запись итога и раздел «🔧 Сервис» следом (раздел строит прежний слой через мост) — живое меню одно;
- список «🚚 Потеряют связь при завершении» по ссылке читает агента.

Цена ошибки: экран, собранный прежним слоем мимо агента, держит прежний слой живым там, где его
уже не ищут; действие мимо журнала — кто начал переезд, не найти.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import SetCB
from awgbot.bot.screens import migration as mg
from awgbot.common import config
from tests.botagent import dispatcher_of
from tests.botkit import Chat
from tests.integration._migration_common import _seen

pytestmark = pytest.mark.integration


def _journal(services) -> list[tuple[str, str, str]]:
    """Действия журнала, кроме записи имени аккаунта на входе (её пишет охрана входа)."""
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


@pytest.fixture()
def chat(services, mig, make_active_client, monkeypatch):
    services.ensure_admin_client()
    c = make_active_client(name="Вера", tg_id=7311)
    _seen(services, services.add_device(c.id, "Телефон").device_id, ago_days=0)
    reads: list[tuple[str, ...]] = []
    real = mg.with_state

    async def spy(agent, *calls):
        reads.append(tuple(call.op for call in calls))
        return await real(agent, *calls)
    monkeypatch.setattr(mg, "with_state", spy)
    return Chat(dispatcher_of("client", services), config.ADMIN_ID), reads


async def test_the_lever_screen_and_the_start_go_through_the_agent(services, chat):
    chat, reads = chat
    await chat.press(SetCB(sec="mig", act="do", key="start").pack())
    assert reads == [("migration.start_preview",)], "экран рычага собрал прежний слой"
    await chat.press(SetCB(sec="mig", act="do", key="start!").pack())
    assert services.migration_running()
    assert _journal(services) == [(f"telegram:{config.ADMIN_ID}", "migration.start", "ok")]
    bodies = [c.body or "" for c in chat.calls]
    assert any(b.startswith("🚚 Переезд начат") for b in bodies), "записи итога нет"
    assert services.db.get_nav_message_id(config.ADMIN_ID) is not None, "раздел «🔧 Сервис» не стал живым меню"


async def test_the_dropped_list_reads_the_agent(services, chat):
    chat, reads = chat
    services.migration_start()
    await chat.say("/start list-migdrop")
    assert ("migration.finish_preview",) in reads
    assert any("Потеряют связь при завершении" in (c.body or "") for c in chat.calls)
