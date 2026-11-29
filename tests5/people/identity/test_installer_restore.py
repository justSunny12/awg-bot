"""Восстановление из резервной копии глазами терминала до администратора: настоящий страж доступа над
правилами договора копий и привязками identity.

Цена ошибки: на новом сервере администратора ещё нет, и терминал хоста не может восстановить сервер из
копии — главный аварийный путь закрыт; или, наоборот, до администратора терминалу открывается то, что
шло только из чата (фраза, снятие копии), а чат без администратора получает восстановление.
"""
from __future__ import annotations

import functools

import pytest

from awgbot.agent.access import needs as access_needs
from awgbot.agent.backups import api as backups_api
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.errors import ApiError
from tests5.kit import fake

from ._make import with_access

RESTORE = ("backups.inspect", "backups.restore_ready", "backups.restore", "backups.restore_drop")
CHAT_ONLY = ("backups.phrase_set", "backups.make", "backups.state")


@pytest.fixture
def both(w):
    owners = fake(access_needs.Owners)
    owners.answer("profile_of", (None, None, ""))
    owners.answer("held", [])
    access, guard = with_access(w.st, w.ports, owners=owners, apis={"backups": backups_api.Api})
    return w, access, guard


class _Impl(backups_api.Api):
    """Исполнитель договора копий — диспетчеру, чтобы собрать `Op` (тела не зовутся)."""


@functools.lru_cache(maxsize=1)
def _ops():
    disp = Dispatcher(classes=frozenset({"cli", "bot"}), primary=frozenset({"cli", "bot"}))
    disp.add("backups", backups_api.Api, _Impl())
    return disp.ops


def _allowed(guard, client: str, actor: str, name: str) -> tuple[str, object] | None:
    """`None` — проверка прав пропустила; иначе код и причина отказа."""
    try:
        guard.authorize(Session(client), actor, _ops()[name])
    except ApiError as e:
        return e.name, e.data.get("why")
    return None


@pytest.mark.parametrize("name", RESTORE)
def test_before_the_admin_the_terminal_restores(both, name):
    _w, _access, guard = both
    assert _allowed(guard, "cli", "cli:root", name) is None, f"{name}: терминал до администратора не прошёл"


@pytest.mark.parametrize("name", CHAT_ONLY)
def test_before_the_admin_the_terminal_gets_nothing_else_of_the_copies(both, name):
    _w, _access, guard = both
    assert _allowed(guard, "cli", "cli:root", name) is not None, f"{name}: открыто терминалу до администратора"


@pytest.mark.parametrize("name", RESTORE)
def test_before_the_admin_the_chat_does_not_restore(both, name):
    _w, _access, guard = both
    assert _allowed(guard, "bot", "telegram:100200300", name) is not None, f"{name}: чату открыто без администратора"


@pytest.mark.parametrize("name", RESTORE)
def test_after_the_installer_participant_the_terminal_still_restores(both, name):
    w, _access, guard = both
    w.api.admin_ensure()
    assert _allowed(guard, "cli", "cli:root", name) is None, f"{name}: терминал участника установки не прошёл"
