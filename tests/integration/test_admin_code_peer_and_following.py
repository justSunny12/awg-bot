"""Код администратора в чате: аккаунт администратора второго сервера и база, чьи решения пишет
второй сервер.

- код «добавить» и «заменить» с аккаунта, который здесь только администратор второго сервера,
  принимается: участник становится администратором этого сервера, роль второго сервера остаётся
  за ним же (он — тот же человек на обоих серверах); с аккаунта пользователя — по-прежнему отказ;
- код, предъявленный, пока решения этой базы пишет второй сервер, — отказ словами отказа
  действий при следовании, а не внутренняя ошибка; код жив: после возврата эпохи тот же код
  принимается; такой отказ не считается неверным кодом.

Цена ошибки: человек, ведущий оба сервера разными аккаунтами, не может свести их к одному;
«внутренняя ошибка» на живом коде без слова, что делать; неверные попытки на живом коде
приводят к молчанию на настоящий.
"""
from __future__ import annotations

import html

import pytest
from aiogram.types import User

from awgbot.agent import access_cache
from awgbot.agent.identity.model import ADMIN_MISS_MAX
from awgbot.agent.identity.store import MISSES
from awgbot.agent.reserve.move.away import AWAY_REFUSED
from awgbot.bot.handlers import admincode
from awgbot.common import config
from awgbot.domain import adminid
from tests.botagent import Thin
from tests.integration import _reserve_common as rc
from tests.integration._reserve_common import PEER_ADMIN

pytestmark = pytest.mark.integration
rsv = rc.rsv

FIRST, SECOND, THIRD = 7101, 7102, 7103


@pytest.fixture()
def world(services, monkeypatch, tmp_path):
    monkeypatch.delitem(vars(config), "ADMIN_ID", raising=False)
    monkeypatch.setattr(config, "_ENV_ADMIN_ID", 0)
    monkeypatch.setattr(config, "_admin_source", None)
    env = tmp_path / "env"
    env.write_text("BOT_TOKEN=DUMMY\n", encoding="utf-8")
    monkeypatch.setattr(config, "ENV_PATH", env)
    access_cache.invalidate_all()
    _ = services.agent
    config.admin_source_set(adminid.source(services))
    yield services
    adminid.stop()
    monkeypatch.setenv("ADMIN_ID", "1")


def _code(services, mode: str) -> str:
    return services.agent.identity.admin_code(mode).code


def _misses(services) -> dict[int, list[str]]:
    """Счёт неверных кодов администратора, как его держит агент: аккаунт → моменты."""
    found = services.db.get_state_json(MISSES, {})
    return {int(actor.partition(":")[2]): seen for actor, seen in found.items()}


class _Chat:
    def __init__(self, uid: int, text: str) -> None:
        self.from_user = User.model_construct(id=uid, is_bot=False, first_name="U", username="")
        self.text, self.bot = text, None
        self.deleted, self.answers = 0, []

    async def delete(self):
        self.deleted += 1

    async def answer(self, text, **_):
        self.answers.append(text)


# ── аккаунт администратора второго сервера ──────────────────────────────────

@pytest.mark.parametrize("mode", ["add", "replace"])
def test_a_code_from_the_peer_admins_account_makes_him_the_admin_of_both(world, rsv, mode):
    services = world
    assert services.admin_code_claim(FIRST, _code(services, "first"))["ok"]
    rc.pair_as_inviter(services, rsv)
    assert services.reserve_is_peer_admin(PEER_ADMIN)
    got = services.admin_code_claim(PEER_ADMIN, _code(services, mode))
    assert got["ok"] and got["variant"] == ("added" if mode == "add" else "replaced"), got
    assert PEER_ADMIN in services.admin_accounts()
    assert services.reserve_self_peer_admin(), "роль второго сервера не осталась за тем же человеком"
    assert services.reserve_code_sender_ok(PEER_ADMIN)
    assert services.reserve_peer_admin_id() == PEER_ADMIN


def test_a_code_from_a_users_account_is_still_refused(world, make_active_client):
    services = world
    assert services.admin_code_claim(FIRST, _code(services, "first"))["ok"]
    make_active_client(name="DUMMY", tg_id=THIRD)
    got = services.admin_code_claim(THIRD, _code(services, "add"))
    assert not got["ok"] and got["why"] == "bound_elsewhere" and THIRD not in services.admin_accounts()


# ── решения базы пишет второй сервер ───────────────────────────────────────

@pytest.mark.parametrize("mode, who", [("replace", SECOND), ("add", THIRD)])
def test_a_code_while_the_base_follows_is_refused_in_words_and_stays_alive(world, mode, who):
    services = world
    assert services.admin_code_claim(FIRST, _code(services, "first"))["ok"]
    assert services.admin_code_claim(SECOND, _code(services, "add"))["ok"]
    code = _code(services, mode)
    services.db.jrn_pass(holder="peer", role="follower", why="DUMMY")
    got = services.admin_code_claim(who, code)
    assert not got["ok"] and got["why"] == "following" and got["notes"] == []
    assert html.escape(AWAY_REFUSED.format(name=services.reserve_peer_name()), quote=False) in got["text"]
    assert services.admin_accounts() == {FIRST, SECOND}
    services.db.jrn_pass(holder="self", role="holder", why="DUMMY")
    again = services.admin_code_claim(who, code)
    assert again["ok"], "код не пережил отказ следования"


async def test_a_refusal_while_following_is_not_a_wrong_code(world, monkeypatch):
    services = world
    assert services.admin_code_claim(FIRST, _code(services, "first"))["ok"]
    code = _code(services, "add")
    services.db.jrn_pass(holder="peer", role="follower", why="DUMMY")

    async def send(bot, notes):
        raise AssertionError("уведомления при отказе")
    monkeypatch.setattr(admincode, "send_notifications", send)
    for _ in range(ADMIN_MISS_MAX + 1):
        chat = _Chat(SECOND, code)
        await Thin(services, chat.from_user.id)(admincode.admin_code, chat, services)
        assert chat.deleted == 1 and len(chat.answers) == 1, "на живой код при следовании — молчание"
    assert not _misses(services).get(SECOND), "отказ следования посчитан неверным кодом"


async def test_a_wrong_code_while_following_is_still_counted(world):
    services = world
    assert services.admin_code_claim(FIRST, _code(services, "first"))["ok"]
    services.db.jrn_pass(holder="peer", role="follower", why="DUMMY")
    chat = _Chat(SECOND, "A" + "z" * 11)
    await Thin(services, chat.from_user.id)(admincode.admin_code, chat, services)
    assert len(_misses(services).get(SECOND, [])) == 1
