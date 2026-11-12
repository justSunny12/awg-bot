"""Слово второго сервера о своём администраторе не расширяет прав здесь — сервер целиком:
слово `st`, роль в охране на входе, свой описатель второй стороне.

- аккаунт, названный рядом с аккаунтом администратора этого сервера, администратором
  здесь не становится (ни ролью в боте, ни аккаунтом идентичности) и не уходит второй
  стороне в своём описателе;
- аккаунт, который вторая сторона перестала называть, роли здесь не держит;
- пользователь здесь, которого пара называла, а потом перестала, видит своё меню
  пользователя, а не экран роли;
- контроль: администратор второго сервера, который здесь никто, получает ровно названные
  аккаунты и экран роли.

Цена ошибки: один человек на двух серверах добавил второй аккаунт там — он полноправный
администратор здесь без кода и без слова администратору; угнанный и снятый там аккаунт —
администратор здесь навсегда и по эху возвращается туда.
"""
from __future__ import annotations

import pytest
from aiogram.types import Message, User

from awgbot.agent import access_cache
from awgbot.bot.middleware import AccessMiddleware
from awgbot.util import pairproto
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_common import ADMIN, PEER_ADMIN

pytestmark = pytest.mark.integration
rsv = rc.rsv
EXTRA = 7801
USER, USER_EXTRA = 7401, 7402


@pytest.fixture()
def paired(services, rsv):
    rc.pair_as_inviter(services, rsv)
    rc.own_admin(services)
    access_cache.invalidate_all()
    return rsv


def _st(services, *subjects: int) -> None:
    body = pairproto.check(pairproto.PAIR_PROTO, "st", rm.peer_st(admin=rc.desc(*subjects)), pairproto.INVITER)
    services.reserve_st_in(body)
    access_cache.invalidate_all()


async def _role(services, uid: int) -> str | None:
    """Роль, которую охрана на входе даёт аккаунту (None — молчание)."""
    mw = AccessMiddleware(services.db, admins=services.admin_accounts, admin_code=services.admin_code_shaped)
    seen: dict = {}

    async def handler(event, data):
        seen.update(data)
        return "HANDLED"
    user = User.model_construct(id=uid, is_bot=False, first_name="U", username="")
    got = await mw(handler, Message.model_construct(message_id=1, date=0, chat=None, text="DUMMY"),
                   {"event_from_user": user})
    return seen.get("role") if got == "HANDLED" else None


async def test_an_account_named_next_to_the_admin_here_is_no_admin_here(services, paired):
    _st(services, int(ADMIN), EXTRA)
    assert EXTRA not in services.admin_accounts(), "аккаунт от второй стороны стал администратором здесь"
    assert services.agent.identity.of_binding("telegram", str(EXTRA)) is None
    assert await _role(services, EXTRA) is None
    assert await _role(services, int(ADMIN)) == "admin"
    assert [e["s"] for e in services.reserve_own_admin_descriptor()] == [str(ADMIN)], "эхо второй стороне"


async def test_an_account_the_pair_no_longer_names_has_no_role(services, paired):
    _st(services, int(ADMIN), EXTRA)
    _st(services, int(ADMIN))
    assert EXTRA not in services.admin_accounts() and EXTRA not in services.reserve_peer_admin_ids()
    assert await _role(services, EXTRA) is None


async def test_a_user_here_the_pair_stopped_naming_sees_his_own_menu(services, paired, make_active_client):
    make_active_client(name="DUMMY", tg_id=USER)
    _st(services, USER, USER_EXTRA)
    assert services.reserve_peer_admin_ids() == {USER}, "аккаунт от пары дописан пользователю"
    assert await _role(services, USER) == "peer_admin"
    assert await _role(services, USER_EXTRA) is None
    _st(services, PEER_ADMIN)
    assert USER not in services.reserve_peer_admin_ids()
    assert await _role(services, USER) == "client", "пользователь, которого пара не называет, — на экране роли"


async def test_the_peer_admin_who_is_nobody_here_gets_exactly_the_named_accounts(services, paired):
    _st(services, PEER_ADMIN, EXTRA)
    assert services.reserve_peer_admin_ids() == {PEER_ADMIN, EXTRA}
    assert await _role(services, EXTRA) == "peer_admin" and EXTRA not in services.admin_accounts()
    _st(services, PEER_ADMIN)
    assert services.reserve_peer_admin_ids() == {PEER_ADMIN} and await _role(services, EXTRA) is None
