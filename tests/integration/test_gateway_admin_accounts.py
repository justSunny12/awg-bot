"""Бот шлюза узнаёт администратора по всем аккаунтам, которые шлюз принял от сервера, а не по
одному основному: охрана на входе даёт им роль администратора, резервная копия сервера,
присланная в чат бота шлюза со второго аккаунта, уходит серверу. Аккаунт вне привязок
администратора шлюза — по-прежнему посторонний.

Цена ошибки: на вопрос «новый администратор шлюза» нажали «принять», а второй аккаунт в чате
бота шлюза — посторонний: молчание на всё, резервная копия молча не передаётся.
"""
from __future__ import annotations

import pytest
from aiogram.types import Message, User

from awgbot.agent import access_cache
from awgbot.agent.identity.model import BindingRef
from awgbot.common import config
from awgbot.runtime import linkclient
from tests.conftest import FakeBot, FakeMessage

pytestmark = pytest.mark.integration

SECOND, STRANGER = 7702, 7799


def _tg(subject: int) -> BindingRef:
    return BindingRef(provider="telegram", subject=str(subject), label="", handle="")


@pytest.fixture()
def gw(tmp_path):
    from awgbot.domain.gateway import GatewayServices
    from awgbot.infra.db import Database
    d = Database(str(tmp_path / "gw.db"))
    d.init_schema()
    svc = GatewayServices(d)
    # описатель с сервера принят: основной аккаунт и второй, терминал — за администратором
    svc.agent.identity.admin_put([_tg(int(config.ADMIN_ID)), _tg(SECOND),
                                  BindingRef(provider="cli", subject="root", label="", handle="")])
    access_cache.invalidate_all()
    yield svc
    access_cache.invalidate_all()
    d.close()


def _middleware(svc):
    from awgbot.bot.routers import make_dispatcher
    dp = make_dispatcher("gateway", svc, svc.db, reattach=True)
    return list(dp.message.outer_middleware)[-1]


async def _role(mw, uid: int) -> str | None:
    seen: dict = {}

    async def handler(event, data):
        seen.update(data)
        return "HANDLED"
    user = User.model_construct(id=uid, is_bot=False, first_name="U", username="")
    got = await mw(handler, Message.model_construct(message_id=1, date=0, chat=None, text="DUMMY"),
                   {"event_from_user": user})
    return seen.get("role") if got == "HANDLED" else None


async def test_every_admin_account_the_gateway_took_is_the_admin_in_its_bot(gw):
    assert gw.admin_accounts() == {int(config.ADMIN_ID), SECOND}
    mw = _middleware(gw)
    assert await _role(mw, int(config.ADMIN_ID)) == "admin"
    assert await _role(mw, SECOND) == "admin", "второй аккаунт администратора — посторонний в боте шлюза"
    assert await _role(mw, STRANGER) is None


async def test_an_account_the_server_took_away_is_no_admin_of_the_gateway_bot(gw):
    gw.agent.identity.admin_put([_tg(int(config.ADMIN_ID))])
    access_cache.invalidate_all()
    assert await _role(_middleware(gw), SECOND) is None


@pytest.mark.parametrize("uid, relayed", [(SECOND, True), (STRANGER, False)], ids=["second-account", "stranger"])
async def test_a_server_backup_from_the_second_account_goes_to_the_server(gw, monkeypatch, uid, relayed):
    from awgbot.bot.handlers.gateway import bundle as gb
    sent: list = []

    async def fake_relay(blob, name):
        sent.append(name)
        return {"ok": True, "why": "", "error": ""}
    monkeypatch.setattr(linkclient, "relay_backup", fake_relay)
    gw.set_link_role(True, caps=["restore1"], bot="DUMMY_bot")
    msg = FakeMessage(chat_id=uid, user_id=uid, bot=FakeBot())
    await gb._relay(msg, gw, b"AWGBK1DUMMY", "b.tgz.enc")
    assert (sent == ["b.tgz.enc"]) is relayed
    assert msg.deleted is relayed
