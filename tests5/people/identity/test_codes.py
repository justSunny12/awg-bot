"""Коды с целью — приглашение профиля и передача устройства: выпуск, гашение, перенос, предъявление.

Цена ошибки: старая ссылка-приглашение продолжает открывать профиль после перевыпуска; одной ссылкой
пользуются двое; отказ владельца цели (профиль уже занят, устройство удалено) оставляет за человеком
нового участника без доступа и гасит его ссылку; код предъявляет не аккаунт Telegram.
"""
from __future__ import annotations

import pytest

from awgbot.agent.identity.model import Claimed, purpose_of
from awgbot.proto.errors import ApiError

from ._make import subjects, why


def test_a_target_code_is_shown_once_and_has_no_term(w):
    issued = w.api.code_issue("profile", 7)
    assert purpose_of(issued.code) == "profile" and issued.expires_at is None
    assert purpose_of(w.api.code_issue("holder", 40).code) == "holder"
    assert w.api.code_live("profile", 7) and w.api.code_live("holder", 40)
    assert not w.api.code_live("profile", 8)


def test_a_reissued_code_kills_the_previous_one(w):
    old = w.api.code_issue("profile", 7).code
    new = w.api.code_issue("profile", 7).code
    assert old != new
    with pytest.raises(ApiError) as e:
        w.claim(old, 500)
    assert why(e) == ("failed", "code_unknown"), "прежний код после перевыпуска открывает профиль"
    assert w.claim(new, 500).target == 7


def test_codes_of_different_targets_live_side_by_side(w):
    a = w.api.code_issue("profile", 7).code
    w.api.code_issue("profile", 8)
    w.api.code_issue("holder", 7)
    assert w.claim(a, 500).target == 7
    assert w.api.code_live("profile", 8) and w.api.code_live("holder", 7)


def test_drop_kills_the_live_code_and_says_whether_there_was_one(w):
    code = w.api.code_issue("holder", 40).code
    assert w.api.code_drop("holder", 40) is True
    assert w.api.code_drop("holder", 40) is False
    assert not w.api.code_live("holder", 40)
    with pytest.raises(ApiError) as e:
        w.claim(code, 500)
    assert why(e) == ("failed", "code_unknown")


def test_retarget_moves_the_live_code_and_kills_the_code_of_the_new_target(w):
    """Двойник переезда: ссылка у человека прежняя, открывает уже новую цель."""
    moved = w.api.code_issue("profile", 7).code
    killed = w.api.code_issue("profile", 8).code
    assert w.api.code_retarget("profile", 7, 8) is True
    assert not w.api.code_live("profile", 7) and w.api.code_live("profile", 8)
    with pytest.raises(ApiError):
        w.claim(killed, 501)
    assert w.claim(moved, 500).target == 8


def test_retarget_without_a_code_changes_nothing(w):
    w.api.code_issue("profile", 8)
    assert w.api.code_retarget("profile", 7, 8) is False
    assert w.api.code_live("profile", 8), "перенос несуществующего кода погасил код цели"


def test_a_code_opens_once_and_makes_the_participant_of_the_account(w):
    code = w.api.code_issue("profile", 7).code
    got = w.claim(code, 500, "Проба", "proba")
    assert got == Claimed(purpose="profile", participant=got.participant, fresh=True, target=7, change=None, dropped=[])
    who = w.api.of_binding("telegram", "500")
    assert who is not None and who.id == got.participant and who.roles == []
    assert [(b.label, b.handle) for b in who.bindings] == [("Проба", "proba")]
    assert w.ports.profile.calls == [(got,)], "достройщик профиля не получил то, что открыл код"
    assert not w.api.code_live("profile", 7)
    with pytest.raises(ApiError) as e:
        w.claim(code, 501)
    assert why(e) == ("failed", "code_unknown"), "одной ссылкой воспользовались двое"


def test_a_known_account_keeps_its_participant(w):
    first = w.claim(w.api.code_issue("profile", 7).code, 500)
    second = w.claim(w.api.code_issue("holder", 40).code, 500)
    assert (second.participant, second.fresh, second.purpose, second.target) == (first.participant, False, "holder", 40)
    assert w.ports.holder.calls == [(second,)]


@pytest.mark.parametrize("why_name", ["has_access", "target_gone"])
def test_a_refusing_completer_undoes_everything_and_the_code_stays(w, why_name):
    """Отказ владельца цели откатывает и привязку, и нового участника; ссылка у человека жива."""
    code = w.api.code_issue("profile", 7).code
    w.ports.profile.reset().refuse("failed", {"why": why_name})
    with pytest.raises(ApiError) as e:
        w.claim(code, 500)
    assert why(e) == ("failed", why_name), "отказ достройщика дошёл до человека не своим кодом"
    assert w.api.of_binding("telegram", "500") is None, "участник остался после отката"
    assert w.api.code_live("profile", 7), "код погас, хотя ничего не открыл"
    assert w.st.events.emitted == [], "событие ушло из откатанного предъявления"
    w.ports.profile.reset().answer(None)
    assert w.claim(code, 500).target == 7


def test_a_completer_refusal_keeps_a_known_participant_as_it_was(w):
    pid = w.user(500, "было")
    code = w.api.code_issue("holder", 40).code
    w.ports.holder.reset().refuse("failed", {"why": "target_gone"})
    with pytest.raises(ApiError):
        w.claim(code, 500, "стало")
    who = w.api.get(pid)
    assert subjects(who) == [("telegram", "500")] and [b.label for b in who.bindings] == ["было"]


@pytest.mark.parametrize("actor", ["cli:root", "adapter:telegram"])
def test_only_a_telegram_account_presents_a_code(w, actor):
    code = w.api.code_issue("profile", 7).code
    with pytest.raises(ApiError) as e:
        w.claim(code, actor)
    assert why(e) == ("denied", "not_telegram")
    assert w.api.code_live("profile", 7)


def test_an_unknown_code_is_refused(w):
    with pytest.raises(ApiError) as e:
        w.claim("C" + "q" * 11, 500)
    assert why(e) == ("failed", "code_unknown")
    assert w.api.of_binding("telegram", "500") is None


def test_on_the_gateway_a_target_code_finds_no_completer(tmp_path):
    """Кодов с целью шлюз не выпускает; предъявленный всё же — «цели нет», участник не заводится."""
    from .conftest import World
    gw = World(tmp_path, role="gateway")
    code = gw.api.code_issue("profile", 7).code
    with pytest.raises(ApiError) as e:
        gw.claim(code, 500)
    assert why(e) == ("failed", "target_gone")
    assert gw.api.of_binding("telegram", "500") is None
