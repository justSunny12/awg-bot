"""Администратор второго сервера в боте — человек, а не основной аккаунт.

- общий администратор обоих серверов, у которого основной аккаунт на втором сервере —
  другой, проходит администратором своим аккаунтом здесь, а кнопки раздела второго сервера
  и ввод аварийного кода (`PeerAdminFilter` с ролью admin) ему открыты; его аккаунт того
  сервера здесь не администратор — слово пары аккаунтов администратору не дописывает;
- признак «тот же человек» читается с коротким кэшем ролей и сбрасывается вместе с ним;
- /start в роли помечает открывшим бот именно нажавший аккаунт.

Цена ошибки: общий администратор не видит раздела «🛰 Для …» и не может ввести аварийный
код, когда второй сервер лежит; отметка «открыл» на чужом аккаунте — запрос кода уходит
аккаунту, которому бот писать не может.
"""
from __future__ import annotations

import pytest
from aiogram.types import Chat, Message, User

from awgbot.agent import access_cache
from awgbot.bot.filters import PeerAdminFilter
from tests.botagent import Thin, access_of, client_of
from awgbot.util import pairproto
from tests.conftest import FakeMessage
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_common import ADMIN, PEER_ADMIN

pytestmark = pytest.mark.e2e
rsv = rc.rsv
THERE = 7801
SECOND = 7902


@pytest.fixture(autouse=True)
def _fresh_cache():
    access_cache.invalidate_all()
    yield
    access_cache.invalidate_all()


def _st(services, **over) -> None:
    services.reserve_st_in(pairproto.check(pairproto.PAIR_PROTO, "st", rm.peer_st(**over), pairproto.INVITER))


class _Filter:
    """Фильтр кнопок роли — как его зовёт диспетчер: в области актора администратора, с клиентом
    агента над агентом `services` в данных события."""

    def __init__(self) -> None:
        self.flt = PeerAdminFilter()

    async def __call__(self, event, *, role: str, services) -> bool:
        from awgbot.bot.agent import scope
        with scope(f"telegram:{int(ADMIN)}", None):
            return await self.flt(event, role=role, agent=client_of(services))


async def _role(services, uid: int):
    seen = {}

    async def handler(event, data):
        seen.update(data)
        return "HANDLED"
    user = User.model_construct(id=uid, is_bot=False, first_name="U")
    msg = Message.model_construct(message_id=1, text="привет", chat=Chat.model_construct(id=uid, type="private"))
    out = await access_of(services)(handler, msg, {"event_from_user": user})
    return seen.get("role") if out == "HANDLED" else None


async def test_one_person_with_another_main_account_gets_the_section_and_the_code_entry(services, rsv):
    services.ensure_admin_client()                       # администратор, которого знает агент
    rc.pair_as_inviter(services, rsv)
    rc.own_admin(services, int(ADMIN))
    _st(services, admin=rc.desc(THERE, ADMIN))
    assert await _role(services, ADMIN) == "admin"
    assert await _role(services, THERE) is None, "аккаунт, названный второй стороной, стал администратором здесь"
    flt = _Filter()
    assert await flt(object(), role="admin", services=services) is True, "кнопки раздела второго сервера закрыты"


async def test_another_person_keeps_the_admin_out_of_the_role_buttons(services, rsv):
    services.ensure_admin_client()                       # администратор, которого знает агент
    rc.pair_as_inviter(services, rsv)
    _st(services, admin=rc.desc(PEER_ADMIN, SECOND))
    assert await _Filter()(object(), role="admin", services=services) is False
    assert await _role(services, SECOND) == "peer_admin"


async def test_the_same_person_mark_lives_with_the_role_cache(services, rsv, monkeypatch):
    services.ensure_admin_client()                       # администратор, которого знает агент
    rc.pair_as_inviter(services, rsv)
    asked: list[int] = []
    real = services.reserve_self_peer_admin
    monkeypatch.setattr(services, "reserve_self_peer_admin", lambda: asked.append(1) or real())
    flt = _Filter()
    assert await flt(object(), role="admin", services=services) is False
    assert await flt(object(), role="admin", services=services) is False
    assert len(asked) == 1, "признак читается на каждое сообщение администратора"
    rc.own_admin(services, int(ADMIN))
    _st(services, admin=rc.desc(THERE, ADMIN))           # роль сменилась — кэш ролей сброшен
    assert await flt(object(), role="admin", services=services) is True and len(asked) == 2


async def test_start_in_the_role_marks_the_account_that_pressed_it(services, rsv, fake_bot, monkeypatch):
    from awgbot.bot.handlers import peeradmin
    rc.pair_as_inviter(services, rsv)
    _st(services, admin=rc.desc(PEER_ADMIN, SECOND))
    monkeypatch.setattr(services, "server_ok", lambda: True)
    await Thin(services, SECOND, role="peer_admin")(peeradmin.start,
                                                    FakeMessage(text="/start", chat_id=SECOND, user_id=SECOND, bot=fake_bot))
    assert services.rsv_get("rsv_peer_admin")["opened_by"] == [SECOND]
    assert services.reserve_peer_admin_targets() == [SECOND]
