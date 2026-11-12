"""Роль администратора второго сервера в боте — по любой его привязке Telegram.

Вторая сторона новой формы называет своего администратора описателем (до четырёх
аккаунтов): шаг AccessMiddleware узнаёт роль по каждому из них, а не по основному;
снятый парой аккаунт роль теряет сразу.

Цена ошибки: второй аккаунт администратора второго сервера получает молчание — он не
может ввести аварийный код в аварию; снятый аккаунт держит роль — посторонний читает
экран резерва.
"""
from __future__ import annotations

import pytest
from aiogram.types import Chat, Message, User

from awgbot.agent import access_cache
from awgbot.bot.middleware import AccessMiddleware
from awgbot.util import pairproto
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_common import PEER_ADMIN

pytestmark = pytest.mark.e2e
rsv = rc.rsv


async def _role(db, uid: int):
    seen = {}

    async def handler(event, data):
        seen.update(data)
        return "HANDLED"
    user = User.model_construct(id=uid, is_bot=False, first_name="U")
    msg = Message.model_construct(message_id=1, text="привет", chat=Chat.model_construct(id=uid, type="private"))
    out = await AccessMiddleware(db)(handler, msg, {"event_from_user": user})
    return seen.get("role") if out == "HANDLED" else None


@pytest.fixture(autouse=True)
def _fresh_cache():
    access_cache.invalidate_all()
    yield
    access_cache.invalidate_all()


def _st(services, **over) -> None:
    services.reserve_st_in(pairproto.check(pairproto.PAIR_PROTO, "st", rm.peer_st(**over), pairproto.INVITER))


async def test_every_binding_of_the_peer_admin_gets_the_role(services, rsv):
    rc.pair_as_inviter(services, rsv)
    _st(services, admin=rc.desc(PEER_ADMIN, 7901))
    assert await _role(services.db, PEER_ADMIN) == "peer_admin"
    assert await _role(services.db, 7901) == "peer_admin", "второй аккаунт не узнан"
    assert await _role(services.db, 7902) is None


async def test_a_binding_the_pair_dropped_loses_the_role_at_once(services, rsv):
    rc.pair_as_inviter(services, rsv)
    _st(services, admin=rc.desc(PEER_ADMIN, 7911))
    assert await _role(services.db, 7911) == "peer_admin"
    _st(services, admin=rc.desc(7911))
    assert await _role(services.db, PEER_ADMIN) is None, "снятый аккаунт держит роль до конца кэша"
    assert await _role(services.db, 7911) == "peer_admin"
