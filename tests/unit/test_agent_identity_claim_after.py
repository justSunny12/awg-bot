"""Предъявление кода: подпись новой привязки, сведение после коммита и отказ записи при следовании.

- подпись (`label`) ложится на привязку, которую заводит предъявление; прежняя привязка её не меняет;
- то, что достройщик отдал сводить вне базы, зовётся один раз и уже после коммита: другое соединение
  к той же базе видит код погашенным; отказ сведения предъявление не отменяет — строка журнала;
  отказ достройщика — сводить нечего;
- код администратора: достройщик `admin` (если он есть в сборке) зовётся с ответом кода, его сведение
  — после коммита;
- отказ записи, который сборка называет «решения пишет второй сервер пары», — `failed{reserve_away,
  peer}`, код жив; иной отказ — как был.

Цена ошибки: служба хоста, которую позвали под замком записи (или до коммита, который потом
откатился), меняет хост под записью, которой нет; сбой сведения отнимает у человека принятый код;
код, предъявленный при следовании, отвечает «внутренней ошибкой» вместо слов.
"""
from __future__ import annotations

import logging
import sqlite3

import pytest

from awgbot.agent.identity.model import AWAY, Claimed
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel.clock import Clock
from awgbot.proto.errors import ApiError
from tests.identstand import Stand, sha

pytestmark = pytest.mark.unit

JRN = "jrn: DUMMY epoch is not ours"


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "ident.db")
    yield stand
    stand.close()


def _rebuild(st: Stand, completes, refused=None) -> None:
    st.ident = Identity(st.kernel, clock=Clock(now=lambda: st.at), actor=lambda: st.actor, completes=completes,
                        refused=refused)


def _spent_elsewhere(path: str, code: str) -> bool:
    """Код погашен — глазами другого соединения: видно только закоммиченное."""
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT COUNT(*) FROM claims WHERE code_sha256 = ?", (sha(code),)).fetchone()[0] == 0
    finally:
        con.close()


def test_the_label_lands_on_the_binding_the_claim_creates_and_only_there(st):
    first = st.ident.code_issue("profile", 50).code
    st.as_actor("telegram:700").ident.claim(first, "Артём")
    assert st.rows("SELECT label FROM identities WHERE subject = '700'") == [("Артём",)]
    second = st.ident.code_issue("holder", 60).code
    st.ident.claim(second, "Иной")
    assert st.rows("SELECT label FROM identities WHERE subject = '700'") == [("Артём",)], "прежняя привязка сменила подпись"


def test_what_the_completer_hands_over_runs_once_after_the_commit(st):
    code = st.ident.code_issue("holder", 60).code
    seen: list[bool] = []

    def complete(claimed: Claimed):
        return lambda: seen.append(_spent_elsewhere(st.kernel.path, code))
    _rebuild(st, {"holder": complete})
    got = st.as_actor("telegram:700").ident.claim(code)
    assert got.purpose == "holder" and seen == [True], "сведение позвано не один раз или до коммита"


def test_a_failed_settling_leaves_the_claim_in_place(st, caplog):
    code = st.ident.code_issue("holder", 60).code

    def boom() -> None:
        raise RuntimeError("DUMMY host down")
    _rebuild(st, {"holder": lambda claimed: boom})
    with caplog.at_level(logging.WARNING, logger="awgbot.agent"):
        got = st.as_actor("telegram:700").ident.claim(code)
    assert got.target == 60 and _spent_elsewhere(st.kernel.path, code)
    assert any("DUMMY host down" in r.getMessage() for r in caplog.records), "отказ сведения без строки журнала"


def test_a_refusing_completer_settles_nothing(st):
    code = st.ident.code_issue("holder", 60).code
    called: list[int] = []

    def complete(claimed: Claimed):
        raise ApiError("failed", {"why": "own_device"})
    _rebuild(st, {"holder": complete})
    with pytest.raises(ApiError):
        st.as_actor("telegram:700").ident.claim(code)
    assert called == [] and st.ident.code_live("holder", 60)


def test_the_admin_completer_gets_the_admin_answer_and_settles_after_the_commit(st):
    st.plant_admin_code("ADUMMYCODE01", "first")
    seen: list[tuple[str, bool]] = []

    def complete(claimed: Claimed):
        return lambda: seen.append((claimed.purpose, _spent_elsewhere(st.kernel.path, "ADUMMYCODE01")))
    _rebuild(st, {"admin": complete})
    st.as_actor("telegram:700").ident.claim("ADUMMYCODE01")
    assert seen == [("admin", True)]


def test_a_refused_write_while_following_is_a_code_and_the_code_stays_alive(st):
    code = st.ident.code_issue("holder", 60).code

    def complete(claimed: Claimed):
        raise sqlite3.IntegrityError(JRN)
    _rebuild(st, {"holder": complete}, refused=lambda e: "Beta" if str(e).startswith("jrn:") else None)
    with pytest.raises(ApiError) as e:
        st.as_actor("telegram:700").ident.claim(code)
    assert (e.value.name, dict(e.value.data)) == ("failed", {"why": AWAY, "peer": "Beta"})
    assert st.ident.code_live("holder", 60) and st.rows("SELECT * FROM identities") == []


def test_another_refused_write_stays_what_it_was(st):
    code = st.ident.code_issue("holder", 60).code

    def complete(claimed: Claimed):
        raise sqlite3.IntegrityError("UNIQUE constraint failed: DUMMY")
    _rebuild(st, {"holder": complete}, refused=lambda e: None)
    with pytest.raises(sqlite3.IntegrityError):
        st.as_actor("telegram:700").ident.claim(code)
    assert st.ident.code_live("holder", 60)
