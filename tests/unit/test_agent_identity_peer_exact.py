"""Идентичность: администратор второго сервера по описателю пары — правило привязок.

Привязки участника, который здесь только администратор второго сервера, — ровно
те, что назвала пара: добавленный аккаунт появляется, убранный снимается. Человеку
со своим профилем или с ролью администратора этого сервера слово пары даёт только
роль — пока называет хоть один его аккаунт; его привязок не дописывает и не снимает,
а прочих названных аккаунтов рядом с ним не заводит. Описатель с аккаунтами разных
здешних участников не меняет ничего. Замена аккаунтов администратора этого сервера
(код «заменить», назначение без кода) не меняет того, кого сервер считает
администратором второго.

Цена ошибки: снятый пару назад аккаунт держит роль — посторонний читает экран
резерва; аккаунт, дописанный словом пары человеку, — все его права здесь (у
администратора — весь сервер) без кода и без слова администратору; снятая привязка
пользователя — он теряет вход в свой профиль; описатель склеил двух людей — роль у
чужого; «заменить» у общего администратора — роль второго сервера уехала на новый
аккаунт этого, до следующего слова пары.
"""
from __future__ import annotations

import pytest

from awgbot.agent.identity.model import TELEGRAM_MAX, BindingRef
from awgbot.proto.errors import ApiError
from tests.identstand import Stand, tg

pytestmark = pytest.mark.unit

CODE = "A" + "r" * 11


class _World:
    """Стенд с известным модулю профилей ответом «есть ли профиль» и тем, что назвала пара."""

    def __init__(self, tmp_path) -> None:
        self.profiles: set[int] = set()
        self.named: list[BindingRef] = []
        self.s = Stand(tmp_path / "k.db", profiled=lambda pid: pid in self.profiles,
                       peer_named=lambda: list(self.named))

    def user(self, subject: int, target: int = 50) -> int:
        pid = self.s.user(subject, target=target)
        self.profiles.add(pid)
        return pid

    def subjects(self, pid: int) -> list[str]:
        return [b.subject for b in self.s.ident.get(pid).bindings if b.provider == "telegram"]

    def peer(self) -> int:
        got = self.s.ident.peer_admin()
        assert got is not None, "роли администратора второго сервера нет ни у кого"
        return got.id

    def owner(self, subject: int) -> int | None:
        got = self.s.ident.of_binding("telegram", str(subject))
        return None if got is None else got.id


@pytest.fixture
def w(tmp_path):
    world = _World(tmp_path)
    yield world
    world.s.close()


# ── участник — только администратор второго сервера ─────────────────────────

def test_the_peer_admin_gets_exactly_the_named_bindings(w):
    pid = w.s.ident.peer_admin_put([tg(900), tg(901)]).id
    assert w.subjects(pid) == ["900", "901"]
    assert w.s.ident.peer_admin_put([tg(900), tg(901), tg(902)]).id == pid          # добавлен
    assert w.subjects(pid) == ["900", "901", "902"]
    assert w.s.ident.peer_admin_put([tg(901), tg(903)]).id == pid                    # заменён и снят
    assert w.subjects(pid) == ["901", "903"]
    assert w.owner(900) is None and w.owner(902) is None, "убранный парой аккаунт остался привязан"
    assert w.s.ident.peer_admin_put([tg(903)]).id == pid                             # снят
    assert w.subjects(pid) == ["903"] and w.peer() == pid


def test_up_to_four_named_bindings_fit_and_the_old_ones_do_not_count_against_the_limit(w):
    pid = w.s.ident.peer_admin_put([tg(900 + i) for i in range(TELEGRAM_MAX)]).id
    again = w.s.ident.peer_admin_put([tg(900)] + [tg(950 + i) for i in range(TELEGRAM_MAX - 1)])
    assert again.id == pid and w.subjects(pid) == ["900"] + [str(950 + i) for i in range(TELEGRAM_MAX - 1)]


def test_bindings_all_unknown_make_a_new_participant_and_the_former_one_goes(w):
    prev = w.s.ident.peer_admin_put([tg(900)]).id
    pid = w.s.ident.peer_admin_put([tg(910)]).id
    assert pid != prev and w.subjects(pid) == ["910"] and w.owner(900) is None


# ── человек со своим профилем или администратор этого сервера ───────────────

def test_a_binding_of_a_user_gives_him_the_role_and_no_binding_is_added_or_taken(w):
    user = w.user(700)
    pid = w.s.ident.peer_admin_put([tg(700), tg(701)]).id
    assert pid == user and w.subjects(user) == ["700"], "слово пары дописало аккаунт пользователю"
    assert w.owner(701) is None, "названный аккаунт заведён рядом с человеком, у которого роль"
    assert w.s.ident.peer_admin_put([tg(700)]).id == user and w.subjects(user) == ["700"]
    peer = w.s.ident.peer_admin_put([tg(701)]).id                                    # его аккаунт больше не назван
    assert peer != user and w.subjects(peer) == ["701"]
    assert w.subjects(user) == ["700"], "у пользователя снята привязка его профиля"
    assert w.s.ident.get(user).roles == [], "роль держится за пользователем, которого пара не называет"


def test_the_admin_of_both_servers_gets_no_account_from_the_pair_and_keeps_his_own(w):
    admin = w.s.ident.admin_put([tg(1), tg(2)]).id
    assert w.s.ident.peer_admin_put([tg(2), tg(3)]).id == admin
    assert w.subjects(admin) == ["1", "2"] and w.owner(3) is None, "аккаунт от пары стал администратором здесь"
    assert set(w.s.ident.get(admin).roles) == {"admin", "peer_admin"}
    peer = w.s.ident.peer_admin_put([tg(3)]).id
    assert peer != admin and w.subjects(peer) == ["3"]
    assert w.subjects(admin) == ["1", "2"] and w.s.ident.get(admin).roles == ["admin"]


def test_over_the_limit_at_a_user_nothing_changes(w):
    user = w.user(700)
    w.s.ident.peer_admin_put([tg(700)])
    before = w.s.dump()
    with pytest.raises(ApiError) as e:
        w.s.ident.peer_admin_put([tg(700)] + [tg(800 + i) for i in range(TELEGRAM_MAX)][:3] + [tg(799)])
    assert (e.value.name, e.value.data.get("why")) == ("failed", "bindings_full")
    assert w.s.dump() == before and w.peer() == user


def test_bindings_of_two_participants_change_nothing(w):
    a, b = w.user(700), w.user(701, target=51)
    prev = w.s.ident.peer_admin_put([tg(900)]).id
    before = w.s.dump()
    with pytest.raises(ApiError) as e:
        w.s.ident.peer_admin_put([tg(700), tg(701)])
    assert (e.value.data.get("why"), e.value.data.get("participant")) == ("bound_elsewhere", b)
    with pytest.raises(ApiError):
        w.s.ident.peer_admin_put([tg(900), tg(700)])                                 # нынешний и пользователь
    assert w.s.dump() == before and w.peer() == prev and a != b


# ── один человек — администратор обоих серверов: замена аккаунтов ────────────

def test_a_replace_code_does_not_move_the_role_of_the_other_servers_admin(w):
    admin = w.s.ident.admin_put([tg(1)]).id
    w.named = [tg(1)]
    w.s.ident.peer_admin_put([tg(1)])
    w.s.plant_admin_code(CODE, "replace")
    w.s.actor = "telegram:5"
    got = w.s.ident.claim(CODE)
    assert [b.subject for b in got.dropped] == ["1"]
    assert w.subjects(admin) == ["5"] and w.s.ident.admin().id == admin
    peer = w.peer()
    assert peer != admin and w.subjects(peer) == ["1"], "роль второго сервера уехала на новый аккаунт этого"
    assert w.s.ident.get(admin).roles == ["admin"]


def test_a_replace_code_from_the_same_account_keeps_the_named_one_too(w):
    admin = w.s.ident.admin_put([tg(1), tg(2)]).id
    w.named = [tg(2)]
    w.s.ident.peer_admin_put([tg(2)])
    w.s.plant_admin_code(CODE, "replace")
    w.s.actor = "telegram:1"
    w.s.ident.claim(CODE)
    assert w.subjects(admin) == ["1"] and w.subjects(w.peer()) == ["2"]


def test_naming_the_admin_without_a_code_does_not_move_the_role_either(w):
    admin = w.s.ident.admin_put([tg(1), tg(2)]).id
    w.named = [tg(2)]
    w.s.ident.peer_admin_put([tg(2)])
    named = w.s.ident.admin_put([tg(1)])
    assert named.id == admin and named.roles == ["admin"], "ответ назначения — не нынешнее состояние участника"
    assert w.subjects(admin) == ["1"] and w.subjects(w.peer()) == ["2"]


def test_without_the_pair_port_a_replace_code_works_as_before(tmp_path):
    s = Stand(tmp_path / "k.db", profiled=lambda pid: False)
    try:
        admin = s.ident.admin_put([tg(1)]).id
        s.ident.peer_admin_put([tg(1)])
        s.plant_admin_code(CODE, "replace")
        s.actor = "telegram:5"
        s.ident.claim(CODE)
        assert s.ident.peer_admin().id == admin and [b.subject for b in s.ident.peer_admin().bindings
                                                     if b.provider == "telegram"] == ["5"]
    finally:
        s.close()


def test_an_add_code_does_not_touch_the_role(w):
    admin = w.s.ident.admin_put([tg(1)]).id
    w.named = [tg(9)]                                                                   # не применится: не зовётся
    w.s.ident.peer_admin_put([tg(1)])
    w.s.plant_admin_code(CODE, "add")
    w.s.actor = "telegram:5"
    w.s.ident.claim(CODE)
    assert w.peer() == admin and w.owner(9) is None


def test_a_refused_reapply_keeps_the_replacement(w):
    admin = w.s.ident.admin_put([tg(1)]).id
    w.user(700)
    w.user(701, target=51)
    w.named = [tg(700), tg(701)]                                                       # разные участники
    w.s.plant_admin_code(CODE, "replace")
    w.s.actor = "telegram:5"
    w.s.ident.claim(CODE)
    assert w.subjects(admin) == ["5"], "отказ повторного применения откатил замену администратора"
