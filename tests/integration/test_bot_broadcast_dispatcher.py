"""Объявление через диспетчер роли над настоящим агентом (как в сборке процесса): охрана входа, чтения
агента от администратора, рассылка бота, главная мостом.

- выбор, приглашение, превью и отправка читают профили и адресатов у агента от `telegram:<номер
  администратора>` (экран пошёл через агента, а не прежней выборкой);
- рассылка уходит владельцам и держателю переданного устройства — каждому один раз, не
  администратору; действий в журнале агента нет (объявление без продления ничего не пишет);
- после отправки и после отмены — главная администратора (её строит прежний слой) одним живым меню;
- объявление с продлением продлевает подписку прежним слоем и даёт шапку адресату.

Цена ошибки: экран снова держит прежнюю выборку живой там, где её уже не ищут; главная после
рассылки не приходит — в чате нет меню.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import BroadcastCB, PresetCB
from awgbot.bot.handlers.admin import broadcast as bc
from awgbot.bot.screens import broadcast as bcv
from awgbot.common import config
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

OWNER, HOLDER = 6201, 6202


def _journal(services) -> list[str]:
    with services.agent.kernel.tx() as cur:
        return [r[0] for r in cur.execute("SELECT op FROM action_log ORDER BY id") if r[0] != "identity.label_put"]


@pytest.fixture()
def world(services, make_active_client, monkeypatch):
    services.ensure_admin_client()
    vera = make_active_client(name="Вера", tg_id=OWNER)
    laptop = services.add_device(vera.id, "Ноут").device_id
    assert services.activate_friend(services.make_device_friendly(laptop), tg_id=HOLDER, tg_name="Артём").ok
    sent: list[tuple[list[int], dict]] = []

    async def broadcast(bot, tg_ids, text, photos=(), by_tg=None):
        sent.append((list(tg_ids), dict(by_tg or {})))
        return len(tg_ids), []
    monkeypatch.setattr(bc, "broadcast", broadcast)
    looked: list[str] = []
    real = bcv.look

    async def spy(agent, *args, **kw):
        from awgbot.bot.agent import ids
        looked.append(str(ids.actor()))
        return await real(agent, *args, **kw)
    monkeypatch.setattr(bcv, "look", spy)
    bc._last_broadcast_at.clear()
    return Chat(dispatcher_of("client", services), config.ADMIN_ID, name="Админ"), vera.id, sent, looked


def _sent(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


async def test_a_plain_announcement_reads_the_agent_and_reaches_owner_and_holder_once(services, world):
    chat, _vera, sent, looked = world
    for press in (BroadcastCB(action="pick"), BroadcastCB(action="all"), BroadcastCB(action="next")):
        await chat.press(press.pack())
    await chat.say("Плановые работы")
    await chat.press(BroadcastCB(action="send").pack())
    assert sent and sent[0][0] == [OWNER, HOLDER]
    assert looked and set(looked) == {f"telegram:{config.ADMIN_ID}"}, "экран прочитал профили мимо агента"
    assert _journal(services) == []
    bodies = _sent(chat)
    assert any(b.startswith("✅ Отправлено владельцу профиля") for b in bodies), bodies[-3:]
    assert services.db.get_nav_message_id(config.ADMIN_ID) is not None, "главная после рассылки — не живое меню"


async def test_cancel_leads_to_the_admin_main_screen_through_the_bridge(services, world):
    from awgbot.bot.handlers.admin import panel
    chat, _vera, _sent_, _looked = world
    await chat.press(BroadcastCB(action="pick").pack())
    await chat.press(BroadcastCB(action="cancel").pack())
    main_text, _markup = await panel._panel_parts(services)
    assert _sent(chat)[-1] == main_text


async def test_an_announcement_with_days_extends_through_the_old_layer_with_a_personal_header(services, world):
    from awgbot.util import timeutil
    chat, vera, sent, _looked = world
    before = timeutil.parse_iso(services.db.get_client(vera).period_end)
    for press in (BroadcastCB(action="pick"), BroadcastCB(action="ext"), BroadcastCB(action="all"),
                  BroadcastCB(action="next"), PresetCB(kind="bc_days", val=7)):
        await chat.press(press.pack())
    await chat.say("Неделя в подарок")
    await chat.press(BroadcastCB(action="send").pack())
    assert sent and sent[0][0] == [OWNER], "держатель получил объявление с продлением"
    assert "Подписка продлена" in sent[0][1][OWNER]
    after = timeutil.parse_iso(services.db.get_client(vera).period_end)
    assert (after - before).days == 7
