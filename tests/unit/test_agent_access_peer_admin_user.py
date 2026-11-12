"""Модуль прав агента: роль администратора второго сервера не снимает проверки владения.

Освобождение от «докажи, что цель твоя» даёт роль, только если операцию актору открыла
она сама. Администратор второго сервера, который здесь ещё и пользователь, проходит
операции пользователя как пользователь — и цель доказывает как пользователь: чужое
устройство и чужой профиль ему закрыты, свои — открыты. Администратор этого сервера
по-прежнему цель не доказывает; запись, которая открывает операцию самой роли второго
сервера, — тоже.

Цена ошибки: пользователь, который ведёт второй сервер, получает конфиг с ключами чужого
устройства, удаляет и передаёт чужие устройства, читает чужой профиль и добавляет в него
устройства.
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.model import OWNER, ROLE
from awgbot.agent.access.policy import POLICY, Rule
from awgbot.proto.errors import ApiError
from tests.accessstand import (FOREIGN_DEVICE, FOREIGN_PROFILE, OWN_DEVICE, SESSION, USER_PROFILE, AccessStand,
                               op)
from tests.identstand import tg

pytestmark = pytest.mark.unit

USER = "telegram:500"
PEER_ONLY = "telegram:900"

FOREIGN = [("devices.get", {"device": FOREIGN_DEVICE}), ("configs.of_device", {"device": FOREIGN_DEVICE}),
           ("devices.remove", {"device": FOREIGN_DEVICE}), ("devices.handover", {"device": FOREIGN_DEVICE}),
           ("blocks.device_block", {"device": FOREIGN_DEVICE}), ("users.get", {"profile": FOREIGN_PROFILE}),
           ("devices.add", {"profile": FOREIGN_PROFILE})]
MINE = [("devices.get", {"device": OWN_DEVICE}), ("configs.of_device", {"device": OWN_DEVICE}),
        ("devices.remove", {"device": OWN_DEVICE}), ("devices.handover", {"device": OWN_DEVICE}),
        ("blocks.device_block", {"device": OWN_DEVICE}), ("users.get", {"profile": USER_PROFILE}),
        ("devices.add", {"profile": USER_PROFILE})]


def _stand(tmp_path, policy=POLICY, *, peer_user: bool = True) -> AccessStand:
    s = AccessStand(tmp_path / "a.db", policy=policy)
    if peer_user:
        s.ids.ident.peer_admin_put([tg(500)])            # пользователь «Вера» — администратор второго сервера
    return s


def _check(stand: AccessStand, actor: str, name: str, kwargs: dict) -> str | None:
    try:
        stand.access.authorize(SESSION, actor, op(name))
        stand.access.authorize_args(SESSION, actor, op(name), kwargs)
    except ApiError as e:
        return str(e.data.get("why"))
    return None


@pytest.fixture()
def acc(tmp_path):
    s = _stand(tmp_path)
    yield s
    s.close()


def test_the_user_here_really_carries_both_roles(acc):
    acc.actor = USER
    assert set(acc.access.whoami().roles) == {"peer_admin", "user"}


@pytest.mark.parametrize("name, kwargs", FOREIGN, ids=[c[0] for c in FOREIGN])
def test_a_user_who_is_the_peer_admin_gets_no_foreign_target(acc, name, kwargs):
    assert _check(acc, USER, name, kwargs) == OWNER, f"{name}: чужая цель пропущена"


@pytest.mark.parametrize("name, kwargs", MINE, ids=[c[0] for c in MINE])
def test_a_user_who_is_the_peer_admin_keeps_his_own_targets(acc, name, kwargs):
    assert _check(acc, USER, name, kwargs) is None


@pytest.mark.parametrize("name, kwargs", FOREIGN, ids=[c[0] for c in FOREIGN])
def test_the_admin_of_this_server_still_needs_no_proof(acc, name, kwargs):
    assert _check(acc, "telegram:1", name, kwargs) is None


@pytest.mark.parametrize("name, kwargs", FOREIGN, ids=[c[0] for c in FOREIGN])
def test_the_peer_admin_alone_has_none_of_these_operations(tmp_path, name, kwargs):
    s = _stand(tmp_path, peer_user=False)
    try:
        s.actor = PEER_ONLY
        assert s.access.whoami().roles == ["peer_admin"]
        assert _check(s, PEER_ONLY, name, kwargs) == ROLE
    finally:
        s.close()


@pytest.mark.parametrize("peer_user", [False, True], ids=["peer-admin-only", "peer-admin-user"])
def test_a_rule_that_opens_the_operation_to_the_peer_admin_role_needs_no_proof(tmp_path, peer_user):
    policy = {"t.device": Rule(roles=frozenset({"peer_admin"}), owning="device", arg="device"),
              "t.user_device": Rule(roles=frozenset({"user"}), owning="device", arg="device")}
    s = _stand(tmp_path, policy, peer_user=peer_user)
    actor = USER if peer_user else PEER_ONLY
    try:
        assert _check(s, actor, "t.device", {"device": FOREIGN_DEVICE}) is None
        if peer_user:
            assert _check(s, actor, "t.user_device", {"device": FOREIGN_DEVICE}) == OWNER
            assert _check(s, actor, "t.user_device", {"device": OWN_DEVICE}) is None
    finally:
        s.close()
