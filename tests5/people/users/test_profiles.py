"""Строка профиля: заведение, приглашение, чтения, порядок списка, кому сказать.

Цена ошибки: приглашение старого кода открывает профиль после перевыпуска; профиль открывается вторым
профилем того же человека; служебный профиль («устройства без пользователя») попадает в список
администратора или в рассылку; уведомление о снятом профиле некуда отправить, потому что чтение отказало.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import why


def test_create_makes_a_pending_owner_profile_and_only_invite_issues_its_code(w):
    p = w.users.create("Ann", 3)
    assert (p.name, p.kind, p.state, p.participant, p.device_limit, p.service, p.admin) == \
        ("Ann", "owner", "pending", None, 3, False, False)
    assert w.users.get(p.id) == p, "чтение не отдаёт заведённый профиль"
    assert not w.identity.code_live("profile", p.id), "заведение выпустило код приглашения"
    assert w.users.invite(p.id).code, "код приглашения не показан"
    assert w.identity.code_live("profile", p.id), "у приглашённого профиля нет живого кода"


def test_a_missing_profile_is_refused_by_get(w):
    with pytest.raises(ApiError) as e:
        w.users.get(4242)
    assert why(e) == ("failed", "no_profile")


def test_the_claimed_invite_makes_the_profile_active_for_the_participant(w):
    p = w.user(700, "Ann")
    got = w.users.get(p)
    assert got.state == "active" and got.participant is not None
    owned = w.users.of_participant(got.participant)
    assert (owned.own, owned.guest) == (p, None), "участник не видит свой профиль"
    assert w.signals(), "смена доступа после активации не сказана интерфейсам"


def test_invite_again_kills_the_previous_code(w):
    created = w.users.create("Ann", 0)
    old = w.users.invite(created.id).code
    new = w.users.invite(created.id).code
    assert new != old
    with w.as_(700), pytest.raises(ApiError) as e:
        w.identity.claim(old, "", "")
    assert why(e) == ("failed", "code_unknown"), "прежний код приглашения ещё открывает профиль"
    with w.as_(700):
        w.identity.claim(new, "", "")
    assert w.users.get(created.id).state == "active"


def test_invite_of_an_active_profile_is_refused(w):
    p = w.user(700)
    with pytest.raises(ApiError) as e:
        w.users.invite(p)
    assert why(e) == ("failed", "active")


def test_the_service_profile_is_always_there_and_not_listed(w):
    s = w.users.service()
    assert s == w.users.service(), "служебный профиль не один"
    sp = w.users.get(s)
    assert sp.service is True
    w.user(700)
    assert s not in [p.id for p in w.users.list().items], "служебный профиль в списке администратора"
    assert s not in [p.id for p in w.users.owners()], "служебный профиль среди владельцев"


def test_list_by_name_puts_the_admin_first_then_names_without_case_then_numbers(w):
    b2 = w.users.create("bob", 0).id
    a = w.users.create("Alice", 0).id
    b1 = w.users.create("Bob", 0).id
    adm = w.admin()
    got = [p.id for p in w.users.list(order="name").items]
    assert got == [adm, a, b2, b1], "порядок списка администратора не «свой первым, имя без регистра, номер»"


def test_list_by_created_goes_by_number(w):
    ids = [w.users.create(n, 0).id for n in ("c", "a", "b")]
    assert [p.id for p in w.users.list(order="created").items] == sorted(ids)


def test_list_pages_with_an_opaque_cursor(w):
    ids = [w.users.create(f"p{i}", 0).id for i in range(5)]
    first = w.users.list(order="created", limit=2)
    assert [p.id for p in first.items] == ids[:2] and first.next is not None
    second = w.users.list(order="created", after=first.next, limit=2)
    third = w.users.list(order="created", after=second.next, limit=2)
    assert [p.id for p in second.items + third.items] == ids[2:]
    assert third.next is None, "у последней страницы есть курсор"


def test_owners_are_owner_profiles_by_name(w):
    z = w.users.create("Zed", 0).id
    a = w.users.create("amy", 0).id
    assert [p.id for p in w.users.owners()] == [a, z]


def test_person_names_the_profile_and_says_whether_it_is_reachable(w):
    p = w.user(700, "Ann")
    who = w.users.person(p)
    assert (who.profile, who.name, who.participant, who.reachable, who.admin, who.service) == \
        (p, "Ann", w.participant_of(p), True, False, False)


def test_person_of_a_gone_profile_is_an_empty_answer_not_a_refusal(w):
    """О снятом профиле говорят тем, кто остался: чтение не отказывает."""
    who = w.users.person(4242)
    assert (who.participant, who.name, who.reachable) == (None, "", False)


def test_person_of_a_pending_profile_has_nobody_to_tell(w):
    p = w.users.create("Ann", 0).id
    who = w.users.person(p)
    assert who.participant is None and who.reachable is False


def test_members_give_each_participant_once_by_number_and_skip_the_rest(w):
    a = w.user(701, "A")
    b = w.user(702, "B")
    pending = w.users.create("C", 0).id
    got = w.users.members([b, a, pending, w.users.service(), 4242, a])
    assert [r.participant for r in got] == sorted([w.participant_of(a), w.participant_of(b)])
    for r in got:
        assert len(r.profiles) == 1 and r.bindings, "у получателя нет профиля набора или привязки"
        assert [x.subject for x in r.bindings] == [str(701 if r.profiles == [a] else 702)]


def test_admin_is_none_until_the_admin_profile_is_made(w):
    assert w.users.admin() is None
    adm = w.admin()
    got = w.users.admin()
    assert got is not None and got.id == adm and got.admin is True


def test_name_put_renames_and_a_missing_profile_is_refused(w):
    p = w.user(700, "Ann")
    assert w.users.name_put(p, "Anna").name == "Anna"
    assert w.users.get(p).name == "Anna"
    with pytest.raises(ApiError) as e:
        w.users.name_put(4242, "X")
    assert why(e) == ("failed", "no_profile")


def test_a_name_typed_in_two_lines_is_kept_as_one(w):
    p = w.users.create("Ann\nSmith", 1)
    assert p.name == "Ann Smith"
    assert w.users.name_put(p.id, "Ann\n\nBrown").name == "Ann Brown"
