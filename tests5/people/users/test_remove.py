"""Снятие профиля: строки соседей портом `Dependents` в той же транзакции, код, участник.

Цена ошибки: после удаления профиля остаются его сроки, пределы, причины и доступ через шлюзы — новый
профиль с тем же номером их унаследует; удаление отказывает «остались данные» (в 4.2.0 оно проходило
всегда); ссылка-приглашение удалённого профиля продолжает работать; аккаунт удалённого пользователя
остаётся участником и узнаётся ботом; отказ одного соседа оставляет полуудалённый профиль.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import why

LAYERS = ["devices.Dependents", "blocks.Dependents", "traffic.Dependents", "subscription.Dependents",
          "routing.Dependents"]


def test_remove_tells_every_dependent_in_layer_order_and_takes_the_profile(w):
    p = w.users.create("Ann", 0).id
    assert w.users.remove(p) is True
    assert w.leaving.of("profile_leaving") == [(n, (p, "deleted", None)) for n in LAYERS], \
        "не все строки соседей узнали об уходе профиля или не в порядке слоёв"
    with pytest.raises(ApiError) as e:
        w.users.get(p)
    assert why(e) == ("failed", "no_profile")


def test_remove_kills_the_invite_code(w):
    created = w.users.create("Ann", 0)
    code = w.users.invite(created.id).code
    w.users.remove(created.id)
    assert not w.identity.code_live("profile", created.id), "код приглашения удалённого профиля жив"
    with w.as_(700), pytest.raises(ApiError) as e:
        w.identity.claim(code, "", "")
    assert why(e)[0] == "failed", "ссылка удалённого профиля что-то открыла"


def test_remove_drops_a_participant_without_roles(w):
    p = w.user(700)
    part = w.participant_of(p)
    w.users.remove(p)
    with pytest.raises(ApiError) as e:
        w.identity.get(part)
    assert why(e) == ("failed", "no_participant"), "участник удалённого профиля остался"
    assert w.identity.of_binding("telegram", "700") is None, "аккаунт удалённого пользователя узнаётся"


def test_a_holder_that_became_the_owner_keeps_the_participant(w):
    """`upgraded`: держатель стал владельцем — его участник активирует наследника."""
    p = w.user(700)
    heir = w.users.create("Heir", 0).id
    part = w.participant_of(p)
    w.users.remove(p, why="upgraded", heir=heir)
    assert w.identity.get(part).id == part, "участник ушёл вместе с профилем-держателем"
    assert w.leaving.of("profile_leaving")[0] == ("devices.Dependents", (p, "upgraded", heir)), \
        "наследник не передан строкам соседей"


def test_remove_is_signalled_to_the_interfaces(w):
    p = w.user(700)
    before = len(w.signals())
    w.users.remove(p)
    assert len(w.signals()) > before, "удаление профиля не сказано интерфейсам (access.changed)"


def test_a_second_remove_is_false_and_tells_nobody(w):
    p = w.users.create("Ann", 0).id
    w.users.remove(p)
    calls = len(w.leaving.calls)
    assert w.users.remove(p) is False
    assert len(w.leaving.calls) == calls, "повтор удаления снова позвал соседей"


@pytest.mark.parametrize("which", ["service", "admin"])
def test_the_service_and_the_admin_profile_are_not_removed(w, which):
    target = w.users.service() if which == "service" else w.admin()
    with pytest.raises(ApiError) as e:
        w.users.remove(target)
    assert why(e) == ("failed", "service")
    assert w.users.get(target).id == target
    assert w.leaving.calls == [], "соседи узнали об уходе профиля, который не ушёл"


def test_a_failing_dependent_rolls_the_whole_remove_back(w):
    """Сбой исполнения откатывает снятие целиком: профиль, код и участник на месте."""
    p = w.user(700)
    pending = w.users.create("Bob", 0).id
    w.users.invite(pending)
    part = w.participant_of(p)
    boom = RuntimeError("DUMMY: сбой соседа")
    fakes = {name: f for name, f in zip(LAYERS, w.binds["users.dependents"].get())}
    fakes["traffic.Dependents"].reset("profile_leaving").raises("profile_leaving", boom)
    with pytest.raises(RuntimeError):
        w.users.remove(p)
    assert w.users.get(p).state == "active", "профиль снят наполовину"
    assert w.identity.get(part).id == part, "участник ушёл при откате"
    with pytest.raises(RuntimeError):
        w.users.remove(pending)
    assert w.identity.code_live("profile", pending), "код приглашения погас при откате"
