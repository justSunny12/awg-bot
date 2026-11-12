"""Идентичность: слово второго сервера не расширяет прав здесь, и код администратора
с аккаунта, который здесь только администратор второго сервера, принимается.

Слово пары об администраторе второго сервера:
- участнику со своим профилем или с ролью администратора этого сервера никогда не
  дописывает привязку — и названный рядом с его аккаунтом новый аккаунт здесь не
  заводится вовсе (дописанный — получил бы все права этого человека здесь);
- участнику, у которого здесь только эта роль, привязки — ровно названные: новый
  заводится, переставший называться снимается, участник без привязок, профиля и
  ролей убирается;
- тот же человек держит роль, пока назван хоть один его аккаунт; не назван ни один —
  роль снимается, его привязки и роль администратора остаются.

Код администратора с аккаунта участника, у которого здесь одна роль администратора
второго сервера и нет профиля, — не «аккаунт занят»: аккаунт переходит администратору,
роль второго сервера — ему же, прежний участник уходит со всеми привязками от пары.
Аккаунт с профилем, держателя или участника, о профиле которого ничего не известно, —
по-прежнему отказ.

Цена ошибки: аккаунт, названный парой рядом с аккаунтом администратора, — полноправный
администратор этого сервера без кода; снятый второй стороной аккаунт остаётся
администратором здесь навсегда; пользователь, которого пара перестала называть, держит
экран роли вместо своего меню; код «тот же человек на двух серверах» упирается в
«аккаунт занят».
"""
from __future__ import annotations

import pytest

from awgbot.agent.identity.model import TELEGRAM_MAX, BindingRef
from awgbot.proto.errors import ApiError
from tests.identstand import Stand, tg

pytestmark = pytest.mark.unit

CODE = "A" + "w" * 11


class _World:
    def __init__(self, tmp_path, *, known: bool = True) -> None:
        self.profiles: set[int] = set()
        self.named: list[BindingRef] = []
        self.s = Stand(tmp_path / "w.db", profiled=(lambda pid: pid in self.profiles) if known else None,
                       peer_named=lambda: list(self.named))

    def user(self, subject: int, target: int = 50) -> int:
        pid = self.s.user(subject, target=target)
        self.profiles.add(pid)
        return pid

    def subjects(self, pid: int) -> list[str]:
        return [b.subject for b in self.s.ident.get(pid).bindings if b.provider == "telegram"]

    def owner(self, subject: int) -> int | None:
        got = self.s.ident.of_binding("telegram", str(subject))
        return None if got is None else got.id

    def peer(self) -> int | None:
        got = self.s.ident.peer_admin()
        return None if got is None else got.id

    def word(self, *subjects: int) -> int | None:
        """Слово пары: описатель администратора второго сервера."""
        self.named = [tg(x) for x in subjects]
        got = self.s.ident.peer_admin_put(list(self.named))
        return None if got is None else got.id

    def code(self, mode: str, subject: int):
        self.s.plant_admin_code(CODE, mode)
        self.s.actor = f"telegram:{subject}"
        try:
            return self.s.ident.claim(CODE)
        finally:
            self.s.actor = "cli:root"


@pytest.fixture
def w(tmp_path):
    world = _World(tmp_path)
    yield world
    world.s.close()


# ── слово пары: кому можно — можно, кому нельзя — нет ───────────────────────

@pytest.mark.parametrize("who", ["admin", "user"])
def test_the_word_never_adds_an_account_to_a_person_here(w, who):
    mine = w.s.ident.admin_put([tg(1)]).id if who == "admin" else w.user(700)
    own = 1 if who == "admin" else 700
    assert w.word(own, 801, 802) == mine
    assert w.subjects(mine) == [str(own)], "слово пары дописало аккаунт человеку здесь"
    assert w.owner(801) is None and w.owner(802) is None, "аккаунт от пары заведён рядом с человеком"
    if who == "admin":
        assert [b.subject for b in w.s.ident.admin().bindings if b.provider == "telegram"] == ["1"]


def test_a_participant_who_is_only_the_peer_admin_gets_the_named_accounts(w):
    pid = w.word(900)
    assert w.word(900, 901) == pid and w.subjects(pid) == ["900", "901"]
    assert w.s.ident.get(pid).roles == ["peer_admin"]


def test_an_account_no_longer_named_goes_and_an_empty_participant_is_removed(w):
    pid = w.word(900, 901)
    assert w.word(901) == pid and w.subjects(pid) == ["901"] and w.owner(900) is None
    fresh = w.word(910)
    assert fresh != pid and w.subjects(fresh) == ["910"]
    assert w.s.rows("SELECT id FROM participants WHERE id = ?", (pid,)) == [], "участник без всего остался"


@pytest.mark.parametrize("who", ["admin", "user"])
def test_the_same_person_keeps_the_role_while_one_of_his_accounts_is_named(w, who):
    mine = w.s.ident.admin_put([tg(1), tg(2)]).id if who == "admin" else w.user(700)
    own = 2 if who == "admin" else 700
    assert w.word(own) == mine and w.word(803, own) == mine and w.peer() == mine
    other = w.word(803)                                                              # его аккаунтов больше нет
    assert other != mine and w.peer() == other and w.subjects(other) == ["803"]
    roles = w.s.ident.get(mine).roles
    assert "peer_admin" not in roles, "роль держится за человеком, которого пара не называет"
    assert roles == (["admin"] if who == "admin" else [])
    assert w.subjects(mine) == (["1", "2"] if who == "admin" else ["700"]), "слово пары сняло его привязку"


def test_an_empty_word_takes_the_role_from_the_same_person_and_nothing_else(w):
    user = w.user(700)
    w.word(700)
    assert w.word() is None and w.peer() is None
    assert w.s.ident.get(user).roles == [] and w.subjects(user) == ["700"]


def test_more_named_accounts_than_the_limit_change_nothing_at_a_person_here(w):
    w.user(700)
    w.word(700)
    before = w.s.dump()
    with pytest.raises(ApiError) as e:
        w.word(700, *range(800, 800 + TELEGRAM_MAX))
    assert e.value.data.get("why") == "bindings_full" and w.s.dump() == before


def test_with_the_profile_unknown_the_word_adds_nothing_either(tmp_path):
    world = _World(tmp_path, known=False)
    try:
        pid = world.word(900)
        assert world.word(900, 901) == pid and world.subjects(pid) == ["900"] and world.owner(901) is None
    finally:
        world.s.close()


# ── код администратора с аккаунта администратора второго сервера ───────────

@pytest.mark.parametrize("mode", ["add", "replace"])
def test_a_code_from_the_peer_admins_account_makes_him_the_admin_and_keeps_the_role(w, mode):
    admin = w.s.ident.admin_put([tg(1)]).id
    peer = w.word(900, 901)
    got = w.code(mode, 900)
    assert got.participant == admin and not got.fresh
    assert w.subjects(admin) == (["1", "900"] if mode == "add" else ["900"])
    assert set(w.s.ident.get(admin).roles) == {"admin", "peer_admin"} and w.peer() == admin
    assert w.s.rows("SELECT id FROM participants WHERE id = ?", (peer,)) == [], "прежний участник остался"
    assert w.owner(901) is None, "аккаунт от пары дописан администратору"
    assert w.word(900, 901) == admin and w.subjects(admin) == (["1", "900"] if mode == "add" else ["900"])


def test_a_first_code_from_the_peer_admins_account_makes_the_first_admin(w):
    peer = w.word(900)
    got = w.code("first", 900)
    assert got.fresh and got.participant != peer
    assert set(w.s.ident.get(got.participant).roles) == {"admin", "peer_admin"}
    assert w.subjects(got.participant) == ["900"] and w.s.ident.admin().id == got.participant
    assert w.s.rows("SELECT id FROM participants WHERE id = ?", (peer,)) == []


@pytest.mark.parametrize("mode", ["add", "replace"])
def test_a_code_from_an_account_with_a_profile_is_still_refused(w, mode):
    w.s.ident.admin_put([tg(1)])
    user = w.user(700)
    w.word(700)                                                                      # пользователь — он же на втором
    before = w.s.dump()
    with pytest.raises(ApiError) as e:
        w.code(mode, 700)
    assert (e.value.data.get("why"), e.value.data.get("participant")) == ("bound_elsewhere", user)
    after = w.s.dump()
    assert {k: v for k, v in after.items() if k != "claims"} == {k: v for k, v in before.items() if k != "claims"}


def test_a_code_from_the_peer_admins_account_with_the_profile_unknown_is_refused(tmp_path):
    world = _World(tmp_path, known=False)
    try:
        world.s.ident.admin_put([tg(1)])
        peer = world.word(900)
        with pytest.raises(ApiError) as e:
            world.code("add", 900)
        assert (e.value.data.get("why"), e.value.data.get("participant")) == ("bound_elsewhere", peer)
    finally:
        world.s.close()


def test_a_code_from_the_peer_admins_account_respects_the_limit(w):
    admin = w.s.ident.admin_put([tg(1 + i) for i in range(TELEGRAM_MAX)]).id
    peer = w.word(900)
    with pytest.raises(ApiError) as e:
        w.code("add", 900)
    assert e.value.data.get("why") == "bindings_full"
    assert w.peer() == peer and w.subjects(peer) == ["900"] and w.s.ident.get(admin).roles == ["admin"]
