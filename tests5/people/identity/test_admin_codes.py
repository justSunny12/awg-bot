"""Код администратора: три вида, сроки, три состояния администратора и аккаунт, который его предъявил.

Цена ошибки: код «первый» назначает второго администратора поверх назначенного; чужой аккаунт с профилем
пользователя становится администратором; «заменить» снимает терминал хоста; код, выданный установщиком,
умирает раньше суток или код «добавить» живёт дольше десяти минут; администраторы не узнают, что к
доступу добавился аккаунт, — или узнают о том, чего не было.
"""
from __future__ import annotations

import pytest

from awgbot.agent.identity.model import ADMIN_CODE_S, ADMIN_FIRST_CODE_S, TELEGRAM_MAX, Binding, purpose_of
from awgbot.proto.errors import ApiError

from ._make import subjects, tg, why

EVT = "evt_service_admin_access_changed"


def _tele(participant) -> list[str]:
    return [s for p, s in subjects(participant) if p == "telegram"]


def _said(w, since: int) -> list[object]:
    """Акторы вызовов `access.changed` после первых `since`."""
    return [c["actor"] for c in w.ports.changed()[since:]]


# ── выпуск ───────────────────────────────────────────────────────────────────

def test_the_first_code_lives_a_day(w):
    issued = w.api.admin_code("first")
    assert purpose_of(issued.code) == "admin"
    assert issued.expires_at == w.st.clock.clock.after(ADMIN_FIRST_CODE_S), "срок кода «первый» — не сутки"


@pytest.mark.parametrize("mode", ["add", "replace"])
def test_add_and_replace_codes_live_ten_minutes(w, mode):
    w.appoint()
    issued = w.api.admin_code(mode)
    assert purpose_of(issued.code) == "admin"
    assert issued.expires_at == w.st.clock.clock.after(ADMIN_CODE_S)


def test_the_first_code_is_refused_once_the_admin_is_appointed(w):
    w.appoint()
    with pytest.raises(ApiError) as e:
        w.api.admin_code("first")
    assert why(e) == ("failed", "admin_exists")


@pytest.mark.parametrize("installer", [False, True], ids=["nobody", "installer"])
@pytest.mark.parametrize("mode", ["add", "replace"])
def test_add_and_replace_need_an_appointed_admin(w, mode, installer):
    """Участник установки — администратор не назначенный: «добавить» и «заменить» ему ещё не к чему."""
    if installer:
        w.api.admin_ensure()
    with pytest.raises(ApiError) as e:
        w.api.admin_code(mode)
    assert why(e) == ("failed", "no_admin")


def test_the_first_code_is_issued_to_the_installer_participant(w):
    w.api.admin_ensure()
    assert w.api.admin_code("first").expires_at == w.st.clock.clock.after(ADMIN_FIRST_CODE_S)


def test_a_new_admin_code_kills_the_previous_one(w):
    old = w.api.admin_code("first").code
    new = w.api.admin_code("first").code
    with pytest.raises(ApiError) as e:
        w.claim(old, 500)
    assert why(e) == ("failed", "code_unknown")
    assert w.claim(new, 500).change == "first"


def test_a_new_code_of_another_mode_kills_the_previous_one_too(w):
    w.appoint()
    add = w.api.admin_code("add").code
    w.api.admin_code("replace")
    with pytest.raises(ApiError) as e:
        w.claim(add, 500)
    assert why(e) == ("failed", "code_unknown")


# ── сроки предъявления ───────────────────────────────────────────────────────

@pytest.mark.parametrize("mode, term", [("first", ADMIN_FIRST_CODE_S), ("add", ADMIN_CODE_S)])
def test_the_code_works_a_second_before_its_term(w, mode, term):
    if mode == "add":
        w.appoint()
    code = w.api.admin_code(mode).code
    w.st.clock.shift(seconds=term - 1)
    assert w.claim(code, 500).purpose == "admin"


@pytest.mark.parametrize("mode, term", [("first", ADMIN_FIRST_CODE_S), ("add", ADMIN_CODE_S)])
def test_an_expired_code_is_refused_and_removed(w, mode, term):
    """Срок вышел — «просрочен» один раз, дальше кода нет: гашение коммитится, а не откатывается с отказом."""
    if mode == "add":
        w.appoint()
    code = w.api.admin_code(mode).code
    w.st.clock.shift(seconds=term + 1)
    with pytest.raises(ApiError) as e:
        w.claim(code, 500)
    assert why(e) == ("failed", "code_expired")
    with pytest.raises(ApiError) as e:
        w.claim(code, 500)
    assert why(e) == ("failed", "code_unknown")
    assert w.api.of_binding("telegram", "500") is None


# ── «первый» ─────────────────────────────────────────────────────────────────

def test_the_first_code_with_nobody_makes_the_admin_with_the_terminal(w):
    code = w.api.admin_code("first").code
    got = w.claim(code, 500, "Проба", "proba")
    assert (got.purpose, got.fresh, got.target, got.change, got.dropped) == ("admin", True, None, "first", [])
    admin = w.api.admin()
    assert admin is not None and admin.id == got.participant and admin.roles == ["admin"]
    assert set(subjects(admin)) == {("cli", "root"), ("telegram", "500")}
    assert admin.chat is not None and admin.chat.subject == "500", "основная привязка чата не та"
    assert {"actor": "telegram:500"} in w.ports.changed(), "смена доступа не сказана модулю прав"
    assert w.st.events.of(EVT) == [], "код «первый» выпустил событие: писать ещё некому, предъявивший знает из ответа"
    with pytest.raises(ApiError) as e:
        w.claim(code, 501)
    assert why(e) == ("failed", "code_unknown"), "код администратора принят дважды"


def test_the_first_code_binds_the_account_to_the_installer_participant(w):
    """Принятый после первой конфигурации в терминале — аккаунт Telegram у того же участника: его профиль
    администратора и первое устройство становятся профилем и устройством этого аккаунта."""
    installer = w.api.admin_ensure()
    code = w.api.admin_code("first").code
    got = w.claim(code, 500)
    assert (got.participant, got.fresh, got.change) == (installer.id, False, "first")
    admin = w.api.admin()
    assert admin.id == installer.id and set(subjects(admin)) == {("cli", "root"), ("telegram", "500")}
    assert admin.chat is not None and admin.chat.subject == "500"
    assert w.st.events.of(EVT) == [], "код «первый» у участника установки выпустил событие"


@pytest.mark.parametrize("installer", [False, True], ids=["nobody", "installer"])
def test_the_first_code_from_an_account_of_another_profile_is_refused(w, installer):
    if installer:
        w.api.admin_ensure()
    other = w.user(700)
    code = w.api.admin_code("first").code
    before = (w.api.admin(), w.api.get(other))
    with pytest.raises(ApiError) as e:
        w.claim(code, 700)
    assert why(e) == ("failed", "bound_elsewhere") and e.value.data.get("participant") == other
    assert (w.api.admin(), w.api.get(other)) == before, "отказ что-то изменил"


@pytest.mark.parametrize("account", [500, 1, 700], ids=["free", "admin", "other"])
def test_the_first_code_when_the_admin_is_appointed_is_refused(w, account):
    """Код «первый», выданный до назначения, после назначения ничего не назначает."""
    code = w.api.admin_code("first").code
    w.user(700)
    w.appoint([tg(1)])
    before = w.api.admin()
    with pytest.raises(ApiError) as e:
        w.claim(code, account)
    assert why(e) == ("failed", "admin_exists")
    assert w.api.admin() == before


# ── «добавить» и «заменить» ──────────────────────────────────────────────────

def test_add_adds_the_account_and_tells_the_admin(w):
    admin = w.appoint([tg(1)])
    w.st.events.clear()
    got = w.claim(w.api.admin_code("add").code, 500, "Проба", "proba")
    assert (got.participant, got.fresh, got.change, got.dropped) == (admin, False, "added", [])
    assert _tele(w.api.admin()) == ["1", "500"]
    assert w.api.admin().chat.subject == "1", "основная привязка чата — не первая по появлению"
    events = w.st.events.of(EVT)
    assert [e.variant for e in events] == ["added"]
    account = events[0].fields["account"]
    assert (account["provider"], account["subject"]) == ("telegram", "500"), "событие не о предъявившем аккаунте"
    assert (account["name"], account.get("handle")) == ("Проба", "proba"), "имя предъявившего не в событии"
    assert [(t.role, t.participant) for t in events[0].to] == [("admin", admin)], \
        "событие не администратору целиком (предъявившего бот пропускает по account)"
    assert {"actor": "telegram:500"} in w.ports.changed()


def test_add_from_an_account_the_admin_has_changes_nothing_and_tells_nobody(w):
    w.appoint([tg(1), tg(2)])
    before = w.api.admin()
    w.st.events.clear()
    calls = len(w.ports.changed())
    got = w.claim(w.api.admin_code("add").code, 2)
    assert (got.change, got.dropped) == ("same", [])
    assert w.api.admin() == before
    assert w.st.events.of(EVT) == [], "о том, что ничего не изменилось, сказано администраторам"
    assert len(w.ports.changed()) == calls, "модулю прав сказано о смене доступа, которой не было"


def test_replace_drops_the_other_telegram_accounts_and_keeps_the_terminal(w):
    installer = w.api.admin_ensure().id
    w.claim(w.api.admin_code("first").code, 1, "Один", "one")
    w.claim(w.api.admin_code("add").code, 2)
    w.st.events.clear()
    got = w.claim(w.api.admin_code("replace").code, 500)
    assert (got.participant, got.change) == (installer, "replaced")
    assert [(b.provider, b.subject, b.label, b.handle) for b in got.dropped] == [
        ("telegram", "1", "Один", "one"), ("telegram", "2", "", "")]
    assert all(isinstance(b, Binding) for b in got.dropped)
    admin = w.api.admin()
    assert set(subjects(admin)) == {("cli", "root"), ("telegram", "500")}, "«заменить» тронуло терминал"
    assert admin.chat.subject == "500"
    assert w.api.of_binding("telegram", "1") is None and w.api.of_binding("telegram", "2") is None
    events = w.st.events.of(EVT)
    assert [e.variant for e in events] == ["replaced"], "снятым аккаунтам — событием, а адресовать их нечем"
    assert [t.participant for t in events[0].to] == [installer] and all(t.role == "admin" for t in events[0].to)
    assert events[0].fields["account"]["subject"] == "500"


def test_replace_tells_access_about_the_claimer_and_every_dropped_account_but_not_the_terminal(w):
    """Снятый аккаунт держал бы меню администратора до первого отказа: «кто я» сбрасывается и у него."""
    w.api.admin_ensure()
    w.claim(w.api.admin_code("first").code, 1)
    w.claim(w.api.admin_code("add").code, 2)
    calls = len(w.ports.changed())
    w.claim(w.api.admin_code("replace").code, 500)
    assert _said(w, calls) == ["telegram:500", "telegram:1", "telegram:2"], \
        "смена доступа не сказана предъявившему и каждому снятому (или сказана терминалу)"


def test_replace_from_an_account_the_admin_has_tells_it_once_and_every_dropped_one(w):
    w.appoint([tg(1), tg(2), tg(3)])
    calls = len(w.ports.changed())
    w.claim(w.api.admin_code("replace").code, 2)
    assert _said(w, calls) == ["telegram:2", "telegram:1", "telegram:3"]


def test_add_tells_access_only_about_the_claimer(w):
    w.appoint([tg(1)])
    calls = len(w.ports.changed())
    w.claim(w.api.admin_code("add").code, 500)
    assert _said(w, calls) == ["telegram:500"], "«добавить» сказало о смене доступа не только предъявившему"


def test_replace_from_an_account_the_admin_has_leaves_only_that_account(w):
    admin = w.appoint([tg(1), tg(2)])
    got = w.claim(w.api.admin_code("replace").code, 2)
    assert (got.participant, got.change) == (admin, "replaced")
    assert [b.subject for b in got.dropped] == ["1"]
    assert _tele(w.api.admin()) == ["2"]


def test_replace_from_the_only_account_is_the_same(w):
    w.appoint([tg(1)])
    w.st.events.clear()
    calls = len(w.ports.changed())
    got = w.claim(w.api.admin_code("replace").code, 1)
    assert (got.change, got.dropped) == ("same", [])
    assert w.st.events.of(EVT) == []
    assert _said(w, calls) == [], "модулю прав сказано о смене доступа, которой не было"


@pytest.mark.parametrize("mode", ["add", "replace"])
def test_add_or_replace_from_an_account_of_another_profile_is_refused(w, mode):
    other = w.user(700)
    w.appoint([tg(1)])
    before = (w.api.admin(), w.api.get(other))
    code = w.api.admin_code(mode).code
    calls = len(w.ports.changed())
    with pytest.raises(ApiError) as e:
        w.claim(code, 700)
    assert why(e) == ("failed", "bound_elsewhere") and e.value.data.get("participant") == other
    assert (w.api.admin(), w.api.get(other)) == before
    assert _said(w, calls) == [], "отказ сказал модулю прав о смене доступа"


def test_add_beyond_the_limit_of_telegram_accounts_is_refused_and_replace_is_not(w):
    w.appoint([tg(i) for i in range(1, TELEGRAM_MAX + 1)])
    before = w.api.admin()
    with pytest.raises(ApiError) as e:
        w.claim(w.api.admin_code("add").code, 500)
    assert why(e) == ("failed", "bindings_full") and e.value.data.get("limit") == TELEGRAM_MAX
    assert w.api.admin() == before
    got = w.claim(w.api.admin_code("replace").code, 500)
    assert len(got.dropped) == TELEGRAM_MAX and _tele(w.api.admin()) == ["500"]


# ── отказ кода администратора: код жив ───────────────────────────────────────

def test_a_code_refused_as_bound_elsewhere_stays_alive(w):
    """Аккаунт с чужим профилем код не берёт, а сам код не гаснет: его предъявит настоящий администратор."""
    w.user(700)
    code = w.api.admin_code("first").code
    with pytest.raises(ApiError) as e:
        w.claim(code, 700)
    assert why(e) == ("failed", "bound_elsewhere")
    assert w.claim(code, 500).change == "first", "код погас от отказа «аккаунт у другого»"


def test_a_code_refused_as_admin_exists_stays_alive(w):
    code = w.api.admin_code("first").code
    w.appoint([tg(1)])
    for _ in range(2):
        with pytest.raises(ApiError) as e:
            w.claim(code, 500)
        assert why(e) == ("failed", "admin_exists"), "код «первый» погас от отказа «администратор есть»"


def test_a_code_refused_as_full_or_no_admin_stays_alive_until_the_refusal_goes(w):
    """Отказ откатывает предъявление целиком, гашение кода тоже: устранил причину — тот же код работает."""
    w.appoint([tg(i) for i in range(1, TELEGRAM_MAX + 1)])
    code = w.api.admin_code("add").code
    with pytest.raises(ApiError) as e:
        w.claim(code, 500)
    assert why(e) == ("failed", "bindings_full")
    w.api.admin_put([tg(1)])
    assert w.claim(code, 500).change == "added", "код погас от отказа «привязок больше нельзя»"
    code = w.api.admin_code("add").code
    w.api.admin_put([])                                    # привязок чата нет — администратор не назначен
    with pytest.raises(ApiError) as e:
        w.claim(code, 600)
    assert why(e) == ("failed", "no_admin")
    w.api.admin_put([tg(1)])
    assert w.claim(code, 600).change == "added", "код погас от отказа «администратора нет»"
