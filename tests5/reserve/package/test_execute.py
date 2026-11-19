"""Исполнитель `Call(PkgBuild)` автомата `out` (`Package.execute`): свежий пакет вне очереди и сразу второму серверу,
исход-событие тому же автомату, идемпотентность по ключу (в том числе после перезапуска), секреты вне исходов.

Цена ошибки: повтор действия после перезапуска (движок исполняет «не меньше одного раза»), собравший второй пакет, —
поколение у второго сервера не то, которого ждёт шаг `pkg` переезда, и ход ждёт подтверждения, которого не будет;
исход без кода — автомат не знает, ждать `pkg:ok` или срываться; при журнале — лишний снимок базы, которую и так
везут события; ключ или токен в теле исхода — секрет в журнале переходов.
"""
from __future__ import annotations

import os

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.package.model import DONE, MAX_SIZE, PKG_BAD, PkgBadBody, PkgBuild, PkgGone
from awgbot.agent.wire.pair.words import CHUNK_BYTES, PkgOk
from tests5.reserve.package import _make as M
from tests5.reserve.package._make import DNS, EPISODE

KEY1 = "out:0123456789abcdef:3:0"
KEY2 = "out:0123456789abcdef:5:0"


def gone(rig: M.Rig, ev: Event) -> PkgGone:
    assert isinstance(ev, Event) and ev.kind == DONE, f"исход не `{DONE}`: {ev!r}"
    assert isinstance(ev.body, PkgGone), f"тело исхода не PkgGone: {ev.body!r}"
    return ev.body


def bad(ev: Event) -> PkgBadBody:
    assert isinstance(ev, Event) and ev.kind == PKG_BAD, f"исход не `{PKG_BAD}`: {ev!r}"
    assert isinstance(ev.body, PkgBadBody) and ev.body.local is True, f"тело исхода не местный отказ: {ev.body!r}"
    return ev.body


def no_secret(rig: M.Rig, ev: Event) -> None:
    for s in M.secret_texts():
        assert s not in repr(ev), "в исходе действия — секрет"


def test_the_action_builds_sends_and_names_the_generation_that_left(a):
    a.dns = DNS
    ev = a.package.execute(PkgBuild(episode=EPISODE), KEY1)
    body = gone(a, ev)
    words = a.pkg_words()
    assert words, "исход «ушёл», а частей в сессии нет"
    assert (body.gen, body.fp, body.unchanged) == (words[0].gen, words[0].fp, False), "исход назвал не тот пакет"
    no_secret(a, ev)


def test_a_repeat_of_the_same_key_gives_the_same_outcome_and_builds_nothing(a):
    first = a.package.execute(PkgBuild(episode=EPISODE), KEY1)
    said = len(a.said)
    assert a.package.execute(PkgBuild(episode=EPISODE), KEY1) == first, "повтор ключа дал другой исход"
    assert len(a.said) == said, "повтор ключа отправил пакет второй раз"


def test_a_repeat_of_the_same_key_after_a_restart_gives_the_same_outcome(a):
    first = a.package.execute(PkgBuild(episode=EPISODE), KEY1)
    said = len(a.said)
    a.rebuild()
    assert a.package.execute(PkgBuild(episode=EPISODE), KEY1) == first, "после перезапуска повтор ключа — новый пакет"
    assert len(a.said) == said


def test_a_new_key_with_force_builds_a_new_generation_even_when_nothing_changed(a):
    one = gone(a, a.package.execute(PkgBuild(episode=EPISODE), KEY1))
    a.package.word_in(PkgOk(gen=one.gen, fp=one.fp))
    two = gone(a, a.package.execute(PkgBuild(episode=EPISODE, force=True), KEY2))
    assert two.gen > one.gen and two.unchanged is False, "без журнала `force` не собрал свежий пакет"


def test_with_a_package_in_flight_the_action_names_it_and_builds_nothing(a):
    """Шаг `pkg` ждёт ответа на пакет в пути, а не собирает второй: два пакета подряд — поколение, которого ждёт шаг,
    не совпало бы с подтверждённым."""
    one = gone(a, a.package.execute(PkgBuild(episode=EPISODE), KEY1))
    said = len(a.said)
    two = gone(a, a.package.execute(PkgBuild(episode=EPISODE, force=True), KEY2))
    assert (two.gen, two.fp, two.unchanged) == (one.gen, one.fp, False), "при пакете в пути собран новый"
    assert len(a.said) == said, "при пакете в пути что-то ушло второй стороне"


def test_with_the_journal_and_nothing_changed_outside_the_base_the_confirmed_one_stays(aj):
    one = gone(aj, aj.package.execute(PkgBuild(episode=EPISODE), KEY1))
    aj.package.word_in(PkgOk(gen=one.gen, fp=one.fp))
    aj.write("INSERT INTO toy_dec(name) VALUES ('Alpha')")       # база едет журналом
    said = len(aj.said)
    two = gone(aj, aj.package.execute(PkgBuild(episode=EPISODE, force=True), KEY2))
    assert two == PkgGone(gen=one.gen, fp=one.fp, unchanged=True), \
        "при журнале снимок собран, хотя вне базы ничего не менялось"
    assert len(aj.said) == said, "«снимок не нужен», а пакет ушёл"


def test_without_a_session_the_outcome_is_a_local_failure_and_a_repeat_keeps_it(a):
    a.up = False
    first = a.package.execute(PkgBuild(episode=EPISODE), KEY1)
    assert bad(first).fault == "other", "пакет не ушёл без сессии, а код не `other`"
    assert a.pkg_words() == []
    a.up = True
    assert a.package.execute(PkgBuild(episode=EPISODE), KEY1) == first, "повтор ключа дал другой исход"
    assert a.pkg_words() == [], "повтор ключа отправил пакет"


def test_without_keys_the_outcome_is_a_local_failure(tmp_path):
    rig = M.make(tmp_path, keys=False)
    assert bad(rig.package.execute(PkgBuild(episode=EPISODE), KEY1)).fault == "seal", \
        "ключей пары нет, а код не `seal`"
    assert rig.pkg_words() == []


def test_a_replica_over_the_limit_is_a_local_size_failure_without_secrets(a):
    a.dns = DNS
    a.write("INSERT INTO toy_dec(name, data) VALUES ('big', ?)", (os.urandom(MAX_SIZE + CHUNK_BYTES),))
    ev = a.package.execute(PkgBuild(episode=EPISODE), KEY1)
    assert bad(ev).fault == "size", "реплика больше предела не названа кодом size"
    no_secret(a, ev)
