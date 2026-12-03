"""Активация профиля участником, профиль-держатель, профиль администратора и шаг старта.

Цена ошибки: у человека два своих профиля; приглашение снятого или чужого уже активного профиля
переписывает владельца; держатель переданных устройств не может принять своё приглашение; после
установки администратор остаётся без профиля (нет первого устройства) или получает второй профиль при
каждом перезапуске.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from awgbot.agent.identity.serves import NoAdminProfile

from ._make import People, why


def _bare(w) -> int:
    """Участник без профиля: его профиль снят с `upgraded` — участник остался, ни своего профиля, ни
    держателя у него нет (участник установки получает профиль администратора вместе с ролью)."""
    first = w.user(690)
    part = int(w.participant_of(first))
    w.users.remove(first, "upgraded")
    return part


def test_activate_gives_the_pending_profile_its_participant(w):
    p = w.users.create("Ann", 0).id
    part = _bare(w)
    got = w.users.activate(p, part)
    assert (got.state, got.participant) == ("active", part)
    assert w.users.of_participant(part).own == p
    assert w.signals(), "активация не сказана интерфейсам (access.changed)"


def test_a_participant_with_an_own_profile_cannot_take_a_second(w):
    first = w.user(700)
    other = w.users.create("Bob", 0).id
    with pytest.raises(ApiError) as e:
        w.users.activate(other, w.participant_of(first))
    assert why(e) == ("failed", "has_access")
    assert w.users.get(other).state == "pending", "отказ оставил след на профиле"


@pytest.mark.parametrize("target", ["missing", "service", "active"])
def test_activate_of_a_gone_service_or_active_profile_is_target_gone(w, target):
    part = _bare(w)
    profile = {"missing": lambda: 4242, "service": w.users.service, "active": lambda: w.user(700)}[target]()
    with pytest.raises(ApiError) as e:
        w.users.activate(profile, part)
    assert why(e) == ("failed", "target_gone")


def test_a_holder_profile_does_not_stop_the_participant_from_activating(w):
    """Держатель — не «свой профиль»: отказа `has_access` нет; профиль-держатель снимает сценарий до
    активации (`remove` с `upgraded` — участник остаётся и активирует наследника)."""
    first = w.user(700)                                   # участник не администратор: его профиль снят,
    part = w.participant_of(first)                        # сам он остался (`upgraded`)
    w.users.remove(first, "upgraded")
    holder = w.users.holder_ensure(part, "").id
    p = w.users.create("Ann", 0).id
    assert w.users.remove(holder, "upgraded", p) is True
    assert w.users.activate(p, part).participant == part
    owned = w.users.of_participant(part)
    assert (owned.own, owned.guest) == (p, None)


def test_holder_ensure_makes_one_active_holder_and_repeats_it(w):
    part = _bare(w)
    h = w.users.holder_ensure(part, "Друг Ани")
    assert (h.kind, h.state, h.participant, h.name) == ("guest", "active", part, "Друг Ани")
    assert w.users.holder_ensure(part, "Другое").id == h.id, "второй профиль-держатель тому же участнику"
    assert w.users.of_participant(part).guest == h.id


def test_holder_ensure_without_a_label_leaves_the_name_empty(w):
    """Слово «Друг» подставляет показ: русских имён в данных агента нет."""
    part = _bare(w)
    assert w.users.holder_ensure(part, "").name == ""


def test_holder_ensure_for_a_participant_with_an_own_profile_gives_that_profile(w):
    p = w.user(700)
    got = w.users.holder_ensure(w.participant_of(p), "X")
    assert got.id == p and got.kind == "owner", "владельцу заведён лишний профиль-держатель"


def test_holder_profiles_are_listed_for_the_admin(w):
    part = _bare(w)
    h = w.users.holder_ensure(part, "Друг").id
    assert h in [p.id for p in w.users.list().items]
    assert h not in [p.id for p in w.users.owners()], "держатель среди владельцев"


# ── профиль администратора ───────────────────────────────────────────────────

def test_admin_ensure_needs_an_admin_participant(w):
    with pytest.raises(ApiError) as e:
        w.users.admin_ensure()
    assert why(e) == ("failed", "no_admin")
    assert w.users.admin() is None


def test_admin_ensure_makes_an_unlimited_active_unnamed_profile_once(w):
    adm = w.admin()
    p = w.users.get(adm)
    assert (p.admin, p.state, p.device_limit, p.name, p.kind) == (True, "active", 0, "", "owner")
    assert p.participant == w.identity.admin().id
    signals = len(w.signals())
    again = w.users.admin_ensure()
    assert again == p, "повтор admin_ensure изменил профиль администратора"
    assert len(w.signals()) == signals, "повтор admin_ensure сказал о смене доступа"


def test_admin_ensure_works_for_the_installer_participant(w):
    """Ветка установщика «конфигурация в терминале»: администратор ещё не назначен кодом."""
    with w.as_("cli:root"):
        part = w.identity.admin_ensure().id
    p = w.users.admin_ensure()
    assert p.participant == part and p.admin is True


def test_the_start_step_makes_the_missing_admin_profile_and_is_not_fatal(tmp_path):
    """База прошлой версии: роль администратора без профиля (порт профиля в этой сборке ничего не делает)."""
    w = People(tmp_path, upto="users", admin_profile=NoAdminProfile())
    steps = {s.name: s for s in w.layers["users"].built.starts}
    assert "users.admin_profile" in steps, "нет шага старта профиля администратора"
    assert steps["users.admin_profile"].fatal is False
    with w.as_("cli:root"):
        code = w.identity.admin_code("first").code
    with w.as_(1):
        w.identity.claim(code, "", "")
    assert w.users.admin() is None
    w.start("users")
    first = w.users.admin()
    assert first is not None
    w.start("users")
    assert w.users.admin() == first, "повтор шага старта изменил профиль администратора"


def test_the_start_step_without_an_admin_changes_nothing(w):
    step = next(s for s in w.layers["users"].built.starts if s.name == "users.admin_profile")
    try:
        step.run()
    except ApiError:
        pass                                              # шаг не роковой: отказ — строка журнала ядра
    assert w.users.admin() is None
