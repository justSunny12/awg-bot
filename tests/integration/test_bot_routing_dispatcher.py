"""«🇷🇺 РФ-доступ», «📋 Свои сайты» и «👥 Кому доступен» через диспетчер роли над настоящим агентом (как в
сборке процесса): экраны собираются над агентом, а не прежним слоем; применение — действие агента,
в журнале — `telegram:<номер>` нажавшего; страницу списка помнит чат смотрящего — второй аккаунт
администратора листает свою.

Цена ошибки: экран, тихо собранный прежним слоем, байт в байт тот же — снимки этого не видят, а
обработчик держит прежний слой живым; общая на два аккаунта страница — второй аккаунт листает чужую.
"""
from __future__ import annotations

import pytest

from awgbot.bot import paging
from awgbot.bot.callbacks import PageCB, RoutingCB, SetCB
from awgbot.common import config
from awgbot.domain.services import agentwire
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

UID, SECOND = 5271, 5272


def _boom(*_a, **_k):
    raise AssertionError("экран собран прежним слоем")


def _journal(services) -> list[tuple[str, str]]:
    """Действия раздела в журнале (имя аккаунта на входе бот пишет сам — не о нём)."""
    with services.agent.kernel.tx() as cur:
        return [(r[0], r[1]) for r in cur.execute("SELECT actor, op FROM action_log ORDER BY id")
                if str(r[1]).startswith("routing.")]


def _labels(chat: Chat) -> list[str]:
    markup = [c.markup for c in chat.calls if c.markup is not None][-1]
    return [b.text for row in markup.inline_keyboard for b in row]


@pytest.fixture()
def user(services, make_active_client):
    c = make_active_client(name="Вера", tg_id=UID)
    services.set_routing_allowed(c.id, True)
    services.add_device(c.id, "Телефон")
    services.add_device(c.id, "Ноут")
    return services.db.get_client(c.id)


async def test_the_section_is_built_over_the_agent_and_apply_is_journaled(services, user, monkeypatch):
    for old in ("routing_devices", "routing_device_counts", "routing_lent_out", "routing_domains",
                "routing_client_visible", "set_routing_devices"):
        monkeypatch.setattr(services, old, _boom)
    chat = Chat(dispatcher_of("client", services), UID)
    await chat.press(RoutingCB(action="panel", ref=user.id).pack())
    await chat.press(RoutingCB(action="all", ref=user.id).pack())
    await chat.press(RoutingCB(action="apply", ref=user.id).pack())
    assert _journal(services) == [(f"telegram:{UID}", "routing.subject_put")]
    assert services.agent.routing.routing_device_counts(user.id) == (0, 2)
    assert not any("Применить" in label for label in _labels(chat))


async def test_the_section_after_the_site_input_is_drawn_over_the_agent(services, user, monkeypatch):
    """Итог «➕ Сайт» — на разделе, откуда пришли: реестр экранов рисует его над агентом."""
    for old in ("routing_devices", "routing_add_domains", "routing_client_visible"):
        monkeypatch.setattr(services, old, _boom)
    chat = Chat(dispatcher_of("client", services), UID)
    await chat.press(RoutingCB(action="add", ref=user.id, tag="panel").pack())
    await chat.say("ozon.ru")
    assert services.agent.routing.routing_domains(user.id) == ["ozon.ru"]
    assert any(label.startswith("✅ Телефон") for label in _labels(chat)), _labels(chat)
    assert _journal(services) == [(f"telegram:{UID}", "routing.domains_add")]


async def test_the_second_admin_account_pages_the_grant_list_and_the_section_by_its_chat(services, user,
                                                                                        make_active_client,
                                                                                        monkeypatch):
    from awgbot.common import settings
    real_get = settings.get
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    # выключатель функции — значением файла: его читает модуль настроек агента
    monkeypatch.setattr(settings, "get", lambda k, d=None: True if k == "app.routing.enabled" else real_get(k, d))
    monkeypatch.setattr(paging, "_pages", {})
    services.ensure_admin_client()
    code = services.agent.identity.admin_code("add").code
    with agentwire.acting(f"telegram:{SECOND}"):
        services.agent.identity.claim(code)
    for i in range(12):
        make_active_client(name=f"P{i:02d}", tg_id=5300 + i)
    dp = dispatcher_of("client", services)
    first, second = Chat(dp, int(config.ADMIN_ID)), Chat(dp, SECOND)
    await first.press(SetCB(sec="rt_users", act="open").pack())
    await first.press(PageCB(screen="rtusers", page=1, back=SetCB(sec="rt_users", act="page").pack()).pack())
    assert paging.page_of(int(config.ADMIN_ID), "rtusers") == 1
    await second.press(SetCB(sec="rt_users", act="open").pack())
    assert paging.page_of(SECOND, "rtusers") == 0
    assert _labels(second) != _labels(first), "второй аккаунт получил страницу первого"
    paging.remember(SECOND, "rtpanel", user.id, 0)
    await second.press(RoutingCB(action="panel", ref=user.id).pack())
    assert any(label.startswith("✅ Телефон") for label in _labels(second)), _labels(second)
