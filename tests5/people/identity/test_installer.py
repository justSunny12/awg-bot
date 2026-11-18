"""Три состояния администратора глазами терминала и чата: модули identity и access вместе.

Цена ошибки: установщик не может выпустить первый код или первую конфигурацию в терминале, пока
администратора нет; после первой конфигурации терминал теряет то, что ему открыто; код «первый»,
введённый позже первой конфигурации, заводит второго администратора вместо того, чтобы привязать аккаунт
к участнику установки; назначенный администратор получает второй «первый» код.
"""
from __future__ import annotations

import functools

import pytest

from awgbot.agent.access import api as access_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import ADMIN_FIRST_CODE_S
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from tests5.kit import fake

from ._make import with_access, why


@pytest.fixture
def both(w):
    owners = fake(access_api.Owners)
    owners.answer("profile_of", (None, None, ""))
    owners.answer("held", [])
    access, guard = with_access(w.st, w.ports, owners=owners)
    return w, access, guard


class _Impl(identity_api.Api):
    """Исполнитель договора identity — диспетчеру, чтобы собрать `Op` (тела не зовутся)."""


@functools.lru_cache(maxsize=1)
def _ops():
    disp = Dispatcher(classes=frozenset({"cli", "bot"}), primary=frozenset({"cli", "bot"}))
    disp.add("identity", identity_api.Api, _Impl())
    return disp.ops


def _op(name: str):
    return _ops()[name]


def _allowed(guard, client: str, actor: str, name: str) -> tuple[str, object] | None:
    """`None` — проверка прав пропустила; иначе код и причина отказа."""
    try:
        guard.authorize(Session(client), actor, _op(name))
    except ApiError as e:
        return e.name, e.data.get("why")
    return None


def _whoami(w, access, actor: str):
    w.st.act_as(actor)
    try:
        return access.api.whoami()
    finally:
        w.st.act_as(None)


def test_before_the_admin_the_terminal_gets_only_what_appointing_needs(both):
    w, access, guard = both
    assert _allowed(guard, "cli", "cli:root", "identity.admin") is None
    assert _allowed(guard, "cli", "cli:root", "identity.admin_code") is None
    assert _allowed(guard, "cli", "cli:root", "identity.get") == ("denied", "role")
    assert _allowed(guard, "cli", "cli:root", "identity.peer_admin") == ("denied", "role")
    assert _whoami(w, access, "cli:root").roles == [], "терминал без администратора назван администратором"


def test_the_installer_participant_lets_the_terminal_pass_by_role(both):
    """После первой конфигурации в терминале терминал проходит ролью `admin`: открытое ему остаётся."""
    w, access, guard = both
    installer = w.api.admin_ensure()
    who = _whoami(w, access, "cli:root")
    assert (who.participant, who.roles) == (installer.id, ["admin"])
    for name in ("identity.admin", "identity.admin_code", "identity.get", "identity.stale"):
        assert _allowed(guard, "cli", "cli:root", name) is None, f"{name}: терминал участника установки не прошёл"
    assert _allowed(guard, "cli", "cli:root", "identity.claim") == ("denied", "via"), "код предъявляют из чата"


def test_the_first_code_after_the_installer_binds_the_account_to_him(both):
    w, access, guard = both
    installer = w.api.admin_ensure()
    issued = w.api.admin_code("first")
    assert issued.expires_at == w.st.clock.clock.after(ADMIN_FIRST_CODE_S)
    w.st.clock.shift(hours=23)                                            # установщик выдал, администратор ввёл назавтра
    assert _allowed(guard, "bot", "telegram:500", "identity.claim") is None
    got = w.claim(issued.code, 500)
    assert (got.participant, got.fresh, got.change) == (installer.id, False, "first")
    assert _whoami(w, access, "telegram:500").participant == installer.id
    assert _whoami(w, access, "cli:root").participant == installer.id, "терминал и аккаунт — разные участники"
    with pytest.raises(ApiError) as e:
        w.api.admin_code("first")
    assert why(e) == ("failed", "admin_exists"), "назначенному выдан второй «первый» код"


def test_the_first_code_before_the_installer_makes_the_admin_of_the_terminal_too(both):
    w, access, _ = both
    got = w.claim(w.api.admin_code("first").code, 500)
    assert got.fresh is True
    assert w.api.admin_ensure().id == got.participant, "первая конфигурация завела второго администратора"
    assert _whoami(w, access, "cli:root").participant == got.participant


def test_a_stranger_in_the_chat_gets_nothing_but_presenting_a_code(both):
    w, access, guard = both
    w.api.admin_ensure()
    assert _allowed(guard, "bot", "telegram:666", "identity.claim") is None
    assert _allowed(guard, "bot", "telegram:666", "identity.admin") == ("denied", "role")
    assert _whoami(w, access, "telegram:666").roles == []
