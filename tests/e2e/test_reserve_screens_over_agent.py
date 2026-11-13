"""Экраны резерва в бою идут через агента, а не прежней сборкой: настоящий диспетчер роли над настоящим
агентом в процессе (снимки экранов этого не ловят — обе сборки дают одни байты).

- «🛟 Резерв» с парой: прежний сборщик карточки целиком не зовётся — карточку собирает чтение агента,
  а строку DNS-записи и блок голосов экран берёт прежним путём;
- /start администратора второго сервера: отметка «открыл бот» — в журнале действий от его
  `telegram:`, экран роли — без прежней сборки.

Цена ошибки: экран «переведён», а в бою рисуется прежним слоем — последняя порция снимает прежний
слой с диспетчера, и раздел резерва падает у людей на первом нажатии.
"""
from __future__ import annotations

import datetime

import pytest
from aiogram.types import Chat, Message, Update, User

from awgbot.bot.callbacks import SetCB
from awgbot.common import config
from tests.e2e.test_reserve_move_ui import _Run, _edits
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_common import PEER_ADMIN

pytestmark = pytest.mark.e2e
rsv = rc.rsv
mv = rm.mv


def _former(*a, **k):
    raise AssertionError("экран нарисован прежней сборкой")


async def test_the_reserve_card_in_the_dispatcher_is_read_from_the_agent(mv, make_active_client, monkeypatch):
    make_active_client(name="Админ", tg_id=config.ADMIN_ID, device_limit=0)
    mv.svc.ensure_admin_client()
    blocks: list[str] = []
    real_dns, real_votes = mv.svc.reserve_dns_screen_data, mv.svc._quorum_card_safe
    monkeypatch.setattr(mv.svc, "reserve_card_data", _former)
    monkeypatch.setattr(mv.svc, "reserve_dns_screen_data", lambda: blocks.append("dns") or real_dns())
    monkeypatch.setattr(mv.svc, "_quorum_card_safe", lambda: blocks.append("votes") or real_votes())
    run = _Run(mv.svc)
    e = _edits(await run.press(SetCB(sec="rsv")))
    assert e and "Beta" in e[0].text, "карточка не показана"
    assert sorted(blocks) == ["dns", "votes"], blocks


async def test_start_of_the_peer_admin_goes_through_the_agent_journal(mv, monkeypatch):
    from awgbot.bot.handlers import peeradmin
    monkeypatch.setattr(mv.svc, "server_ok", lambda *a, **k: True)
    monkeypatch.setattr(peeradmin, "_screen", _former)
    run = _Run(mv.svc)
    upd = Update(update_id=1, message=Message(message_id=7, date=datetime.datetime.now(),
                                              chat=Chat(id=PEER_ADMIN, type="private"), text="/start",
                                              from_user=User(id=PEER_ADMIN, is_bot=False, first_name="P")))
    await run.dp.feed_update(run.bot, upd)
    sends = [c for c in run.session.calls if type(c).__name__ == "SendMessage"]
    assert sends and int(sends[-1].chat_id) == PEER_ADMIN, "экран роли не показан"
    assert mv.svc.rsv_get("rsv_peer_admin")["opened_by"] == [PEER_ADMIN]
    with mv.svc.agent.kernel.tx() as cur:
        rows = [tuple(r) for r in cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]
    assert (f"telegram:{PEER_ADMIN}", "reserve.peer_admin_opened", "ok") in rows, rows
