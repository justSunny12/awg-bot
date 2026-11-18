"""Участники, привязки и роли без профиля: администратор, участник установки, администратор второго сервера.

Цена ошибки: сопряжение шлюза оставляет у администратора чужие аккаунты или снимает терминал; второй
участник с ролью `admin`; слово пары отдаёт роль администратора второго сервера здешнему root или
переписывает аккаунты пользователя этого сервера; участник, снятый с ролью, исчезает вместе с доступом;
бот не узнаёт, что ответ «кто я» устарел.
"""
from __future__ import annotations

import pytest

from awgbot.agent.identity.model import TELEGRAM_MAX, BindingRef
from awgbot.proto.errors import ApiError

from ._make import subjects, tg, why


# ── чтения ───────────────────────────────────────────────────────────────────

def test_nobody_is_known_on_a_fresh_install(w):
    assert w.api.admin() is None and w.api.peer_admin() is None
    assert w.api.of_binding("telegram", "500") is None
    with pytest.raises(ApiError) as e:
        w.api.get(1)
    assert why(e) == ("failed", "no_participant")


def test_get_and_of_binding_name_the_same_participant(w):
    pid = w.user(500, "Проба")
    by_id, by_binding = w.api.get(pid), w.api.of_binding("telegram", "500")
    assert by_id == by_binding and by_id.id == pid
    assert by_id.chat is not None and by_id.chat.subject == "500"


# ── участник установки ───────────────────────────────────────────────────────

def test_admin_ensure_makes_the_installer_participant_once(w):
    """Роль `admin`, привязка терминала, привязки чата нет — администратор есть, но не назначен."""
    made = w.api.admin_ensure()
    assert made.roles == ["admin"] and subjects(made) == [("cli", "root")] and made.chat is None
    assert w.api.admin() == made
    assert w.ports.changed() == [{"actor": None}], "о новом участнике установки не сказано модулю прав"
    again = w.api.admin_ensure()
    assert again == made, "второй вызов завёл другого участника или что-то изменил"
    assert len(w.ports.changed()) == 1, "повтор без изменений сказал о смене доступа"


def test_admin_ensure_with_an_appointed_admin_returns_him(w):
    admin = w.appoint([tg(1)])
    calls = len(w.ports.changed())
    assert w.api.admin_ensure().id == admin
    assert len(w.ports.changed()) == calls


def test_admin_ensure_after_the_first_code_returns_the_participant_of_the_code(w):
    """Код активировали раньше первой конфигурации в терминале — участника завёл код, второго нет."""
    got = w.claim(w.api.admin_code("first").code, 500)
    assert w.api.admin_ensure().id == got.participant


# ── назвать администратора без кода (сопряжение шлюза) ───────────────────────

def test_admin_put_makes_the_admin_with_the_named_bindings_and_tells_no_one(w):
    w.st.events.clear()
    made = w.api.admin_put([tg(1, "Проба", "proba"), tg(2)])
    assert made.roles == ["admin"] and w.api.admin() == made
    assert [s for p, s in subjects(made) if p == "telegram"] == ["1", "2"]
    assert made.chat is not None and made.chat.subject == "1"
    assert w.st.events.emitted == [], "назначение без кода выпустило событие"
    assert w.ports.changed(), "смена администратора не сказана модулю прав"


def test_admin_put_on_a_fresh_install_gives_the_admin_the_terminal(w):
    """Заведённый без кода администратор — тот же участник установки: терминал хоста его."""
    made = w.api.admin_put([tg(1)])
    assert set(subjects(made)) == {("cli", "root"), ("telegram", "1")}


def test_admin_put_over_the_limit_of_telegram_accounts_changes_nothing(w):
    admin = w.appoint([tg(1)])
    before = w.api.admin()
    with pytest.raises(ApiError) as e:
        w.api.admin_put([tg(i) for i in range(1, TELEGRAM_MAX + 2)])
    assert why(e) == ("failed", "bindings_full") and e.value.data.get("limit") == TELEGRAM_MAX
    assert w.api.admin() == before and w.api.admin().id == admin


def test_admin_put_again_drops_other_telegram_and_keeps_the_terminal(w):
    w.api.admin_ensure()
    first = w.api.admin_put([tg(1), tg(2)]).id
    again = w.api.admin_put([tg(2), tg(3)])
    assert again.id == first, "второй участник с ролью администратора"
    assert set(subjects(again)) == {("cli", "root"), ("telegram", "2"), ("telegram", "3")}
    assert w.api.of_binding("telegram", "1") is None


def test_admin_put_with_a_binding_of_another_participant_changes_nothing(w):
    other = w.user(700)
    admin = w.appoint([tg(1)])
    before = (w.api.admin(), w.api.get(other))
    with pytest.raises(ApiError) as e:
        w.api.admin_put([tg(1), tg(700)])
    assert why(e) == ("failed", "bound_elsewhere") and e.value.data.get("participant") == other
    assert (w.api.admin(), w.api.get(other)) == before and w.api.admin().id == admin


# ── администратор второго сервера ────────────────────────────────────────────

def test_peer_admin_put_makes_a_participant_for_unknown_bindings(w):
    got = w.api.peer_admin_put([tg(900, "Проба"), tg(901)])
    assert got is not None and got.roles == ["peer_admin"]
    assert [s for p, s in subjects(got) if p == "telegram"] == ["900", "901"]
    assert w.api.peer_admin() == got
    assert w.ports.changed()


def test_the_role_goes_to_a_user_of_this_server_whose_bindings_stay_as_they_are(w):
    """Тот же человек — пользователь здесь: роль ему, его аккаунтов слово пары не трогает, прочих не заводит."""
    pid = w.user(700)
    before = subjects(w.api.get(pid))
    got = w.api.peer_admin_put([tg(700), tg(901)])
    assert got is not None and got.id == pid and "peer_admin" in got.roles
    assert subjects(w.api.get(pid)) == before
    assert w.api.of_binding("telegram", "901") is None, "слово пары завело аккаунт рядом с пользователем"


def test_the_role_goes_to_the_admin_of_this_server_too(w):
    admin = w.appoint([tg(1)])
    got = w.api.peer_admin_put([tg(1)])
    assert got is not None and got.id == admin and sorted(got.roles) == ["admin", "peer_admin"]
    assert w.api.admin().id == admin


def test_the_peer_only_participant_gets_exactly_the_named_bindings(w):
    first = w.api.peer_admin_put([tg(900), tg(901)])
    again = w.api.peer_admin_put([tg(901), tg(902)])
    assert again is not None and again.id == first.id
    assert [s for p, s in subjects(again) if p == "telegram"] == ["901", "902"]


def test_an_empty_word_leaves_nobody_with_the_role_and_removes_the_peer_only_participant(w):
    first = w.api.peer_admin_put([tg(900)])
    assert w.api.peer_admin_put([]) is None
    assert w.api.peer_admin() is None
    with pytest.raises(ApiError) as e:
        w.api.get(first.id)
    assert why(e) == ("failed", "no_participant"), "участник без ролей и профиля остался"


def test_a_former_peer_admin_with_a_profile_keeps_the_participant(w):
    pid = w.user(700)
    w.api.peer_admin_put([tg(700)])
    w.api.peer_admin_put([])
    assert w.api.get(pid).roles == [], "роль не снята с прежнего носителя"


def test_a_former_peer_admin_who_is_the_admin_keeps_the_admin_role(w):
    admin = w.appoint([tg(1)])
    w.api.peer_admin_put([tg(1)])
    w.api.peer_admin_put([tg(900)])
    assert w.api.admin().id == admin and w.api.admin().roles == ["admin"]
    assert w.api.peer_admin().id != admin


@pytest.mark.parametrize("provider, subject", [("cli", "root")])
def test_the_peer_admin_is_named_by_telegram_accounts_only(w, provider, subject):
    """Названный `cli:root` отдал бы роль администратора второго сервера здешнему root."""
    w.api.admin_ensure()
    before = w.api.admin()
    with pytest.raises(ApiError) as e:
        w.api.peer_admin_put([BindingRef(provider=provider, subject=subject, label="", handle="")])
    assert e.value.name == "invalid"
    assert w.api.admin() == before and w.api.peer_admin() is None


def test_bindings_of_two_participants_or_over_the_limit_are_refused(w):
    a = w.user(700)
    b = w.user(701)
    with pytest.raises(ApiError) as e:
        w.api.peer_admin_put([tg(700), tg(701)])
    assert why(e) == ("failed", "bound_elsewhere") and e.value.data.get("participant") in (a, b)
    assert w.api.peer_admin() is None
    with pytest.raises(ApiError) as e:
        w.api.peer_admin_put([tg(900 + i) for i in range(TELEGRAM_MAX + 1)])
    assert why(e) == ("failed", "bindings_full")
    assert w.api.peer_admin() is None and w.api.of_binding("telegram", "900") is None


# ── участник, которому больше нечего держать ─────────────────────────────────

def test_participant_drop_removes_a_participant_without_roles_with_his_bindings(w):
    pid = w.user(700)
    calls = len(w.ports.changed())
    assert w.api.participant_drop(pid) is True
    assert w.api.of_binding("telegram", "700") is None
    with pytest.raises(ApiError):
        w.api.get(pid)
    assert len(w.ports.changed()) > calls


def test_participant_drop_keeps_a_participant_with_a_role(w):
    admin = w.appoint([tg(1)])
    assert w.api.participant_drop(admin) is False
    assert w.api.admin().id == admin


def test_participant_drop_of_nobody_is_false(w):
    assert w.api.participant_drop(4242) is False


# ── шлюз ─────────────────────────────────────────────────────────────────────

def test_the_gateway_names_its_admin_by_the_descriptor_and_by_the_code(tmp_path):
    """У шлюза тот же договор: описатель сервера называет администратора, код с терминала тоже работает."""
    from .conftest import World
    gw = World(tmp_path, role="gateway")
    made = gw.api.admin_put([tg(1)])
    assert made.roles == ["admin"] and gw.api.peer_admin() is None
    got = gw.claim(gw.api.admin_code("add").code, 2)
    assert (got.participant, got.change) == (made.id, "added")
