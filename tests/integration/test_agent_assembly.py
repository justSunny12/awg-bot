"""Сборка агента над базой прежнего слоя: модули прав и идентичности видят тех же
людей, что и прежний слой, — по той же базе и в той же транзакции.

Цена ошибки: права, собранные над другой базой или с портом владения, который
путает своё и переданное, — пользователь, принятый за постороннего, или держатель
одного устройства, принятый за хозяина профиля.
"""
from __future__ import annotations

import pytest

from awgbot.common import config

pytestmark = pytest.mark.integration


def _who(services, actor: str):
    from awgbot.agent.access.ops import binding_of
    seen = services.agent.access._look(actor)
    assert binding_of(actor) is not None
    return seen


def test_the_agent_is_built_over_the_same_base(services):
    assert services.agent.kernel is services.db._kernel
    assert services.agent.identity.admin() is None or services.agent.identity.admin().roles == ["admin"]


def test_the_administrator_of_the_installation_has_the_role(services):
    services.ensure_admin_client()
    seen = _who(services, f"telegram:{config.ADMIN_ID}")
    assert "admin" in seen.roles and "user" in seen.roles
    assert seen.profile == services.admin_client().id


def test_a_user_owns_the_profile_and_a_stranger_owns_nothing(services, make_active_client):
    ivan = make_active_client(name="Иван", tg_id=7301)
    seen = _who(services, "telegram:7301")
    assert (seen.profile, seen.holder) == (ivan.id, None) and seen.roles == frozenset({"user"})
    nobody = _who(services, "telegram:7399")
    assert nobody.participant is None and not nobody.roles


def test_a_holder_of_a_handed_over_device_is_a_holder_only(services, make_active_client):
    ivan = make_active_client(name="Иван", tg_id=7302)
    dev = services.add_device(ivan.id, "Телефон")
    code = services.make_device_friendly(dev.device_id)
    got = services.activate_friend(code, 7303, "Пётр")
    assert got.ok
    seen = _who(services, "telegram:7303")
    assert seen.profile is None and seen.holder == got.holder.id and seen.roles == frozenset({"holder"})
    owners = services.agent.access._owners
    assert owners.held(got.holder.id) == [dev.device_id]
    assert owners.device_owners(dev.device_id) == (ivan.id, got.holder.id)
    assert owners.device_owners(10 ** 6) == (None, None)


def test_a_user_who_holds_a_device_of_another_is_both(services, make_active_client):
    ivan = make_active_client(name="Иван", tg_id=7304)
    anna = make_active_client(name="Анна", tg_id=7305)
    dev = services.add_device(ivan.id, "Планшет")
    assert services.activate_friend(services.make_device_friendly(dev.device_id), 7305, "Анна").ok
    seen = _who(services, "telegram:7305")
    assert (seen.profile, seen.holder) == (anna.id, anna.id) and seen.roles == frozenset({"user", "holder"})
    plain = _who(services, "telegram:7304")
    assert (plain.profile, plain.holder) == (ivan.id, None)
