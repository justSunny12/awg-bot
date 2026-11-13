"""Кнопки набора обновлений через диспетчер роли над настоящим агентом (как в сборке процесса).

- набор открыт боту: проверка выпусков, начало и повтор хода, повтор догона шлюза, заглушка
  уведомлений и номер живого сообщения хода — действия; повтор под тем же ключом начала хода второй
  раз не начинает; пользователю — `denied{role}`, хода нет;
- диалог «⬆️ Обновить до vX?» читает план у агента (шпион) — и это те же байты, что прежний план;
- «⬆️ Обновить» из чата: в журнале действий — `telegram:<номер>` нажавшего, ход идёт, живое
  сообщение хода записано у агента и первый такт ушёл (ступень сервера);
- «Не уведомлять» — заглушка у агента, в журнале; «🔁 Повторить» под уведомлением о неудачном
  догоне — действие в журнале;
- без роли администратора в идентичности агент отказывает: диалога нет, хода нет.

Цена ошибки: ход набора из чата мимо журнала — кто обновил все хосты, не найти; двойное касание —
второй ход; пользователь, начавший ход, — обновление всех хостов по его нажатию.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.callbacks import UpdateCB
from awgbot.bot.texts import fleet as ft
from awgbot.common import config
from awgbot.domain.releases import github as ghub
from tests.botagent import dispatcher_of
from tests.botkit import Chat
from tests.unit import _fleet_common as _fc
from tests.unit._fleet_common import rel

fleet = _fc.fleet
pytestmark = pytest.mark.integration

RELEASES = [rel("v3.4.0", both=True), rel("v3.5.0", both=True)]
USER = 7351
OPENED = {"updates.check", "updates.mute", "updates.fleet_start", "updates.fleet_retry", "updates.fleet_gw_retry",
          "updates.fleet_message_put"}


def _journal(services) -> list[tuple[str, str, str]]:
    """Действия журнала, кроме записи имени аккаунта на входе (её пишет охрана входа)."""
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


@pytest.fixture()
def world(fleet, monkeypatch):
    fleet.releases(*RELEASES)
    fleet.slot(1)
    monkeypatch.setattr(ghub, "list_releases", lambda **_: list(RELEASES))
    return fleet


def _chat(services) -> Chat:
    return Chat(dispatcher_of("client", services), config.ADMIN_ID)


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


def test_the_fleet_actions_are_open_to_the_bot_and_closed_to_the_terminal():
    assert OPENED <= serve.BOT_ACTS
    assert not OPENED & serve.ACTS
    assert not {"updates.fleet_tick", "updates.apply", "updates.reports_pop"} & serve.BOT_ACTS


async def test_a_replayed_start_does_not_start_twice_and_a_user_is_refused(world, make_active_client):
    services = world.s
    services.ensure_admin_client()
    make_active_client(name="Вера", tg_id=USER)
    agent = _client(services)
    with scope(f"telegram:{USER}", "1:9:u"):
        with pytest.raises(ApiError) as e:
            await agent.updates.fleet_start("v3.5.0")
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role") and world.run() == {}
    with scope(f"telegram:{config.ADMIN_ID}", "1:10:a"):
        await agent.updates.fleet_start("v3.5.0")
    first = world.run()
    with scope(f"telegram:{config.ADMIN_ID}", "1:10:a"):
        await agent.updates.fleet_start("v3.5.0")             # тот же ключ — прежний исход, не «ход уже идёт»
    assert world.run() == first and first["state"] == "running"
    assert _journal(services) == [(f"telegram:{config.ADMIN_ID}", "updates.fleet_start", "ok")]


async def test_the_dialog_reads_the_plan_at_the_agent_and_matches_the_former_plan(world, monkeypatch):
    services = world.s
    services.ensure_admin_client()
    asked: list[str] = []
    real = services.agent.updates.fleet_plan

    def spy(target=""):
        asked.append(target)
        return real(target)
    monkeypatch.setattr(services.agent.updates, "fleet_plan", spy)
    chat = _chat(services)
    await chat.press(UpdateCB(action="install", tag="v3.5.0"))
    assert asked == ["v3.5.0"]
    edits = [c for c in chat.calls if c.head.startswith("= edit")]
    assert edits and edits[-1].body == ft.fleet_confirm(services.fleet_plan(services.fleet_target()))
    assert world.run() == {} and _journal(services) == []


async def test_go_from_the_chat_is_journaled_and_starts_the_run(world):
    services = world.s
    services.ensure_admin_client()
    chat = _chat(services)
    await chat.press(UpdateCB(action="go", tag="v3.5.0"))
    actor = f"telegram:{config.ADMIN_ID}"
    assert _journal(services) == [(actor, "updates.check", "ok"), (actor, "updates.fleet_start", "ok"),
                                  (actor, "updates.fleet_message_put", "ok")]
    run = world.run()
    assert run["state"] == "running" and run["msg"][0] == config.ADMIN_ID
    sent = [c for c in chat.calls if c.head.startswith("+ send")]
    assert len(sent) == 1 and f"#{run['msg'][1]}" in sent[0].head
    assert world.applied == [("v3.5.0", True)], "первый такт после кнопки не ушёл"


async def test_without_the_admin_role_there_is_no_dialog_and_no_run(world):
    services = world.s                                     # роль — по окружению, у агента её нет
    chat = _chat(services)
    await chat.press(UpdateCB(action="install", tag="v3.5.0"))
    await chat.press(UpdateCB(action="go", tag="v3.5.0"))
    assert not [c for c in chat.calls if c.head.startswith(("= edit", "+ send"))]
    assert world.run() == {} and _journal(services) == []


async def test_mute_from_the_notification_is_journaled_and_kept_at_the_agent(world):
    services = world.s
    services.ensure_admin_client()
    assert not services.updates_muted()
    await _chat(services).press(UpdateCB(action="mute"))
    assert services.updates_muted()
    assert _journal(services) == [(f"telegram:{config.ADMIN_ID}", "updates.mute", "ok")]
