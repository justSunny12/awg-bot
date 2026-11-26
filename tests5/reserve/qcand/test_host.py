"""Сторона хозяина гостя (`cand_host.CandHost`): слово гостю о составе линии второй стороны и счёт гостя. Номера
`H01`…`H10` — входы из шапки тела."""
from __future__ import annotations

import logging
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Iterator, get_args

import pytest

from awgbot.agent.quorum.model import Off
from awgbot.agent.reserve.fsm.views import InState
from awgbot.agent.reserve.quorum.cand_facts import off_of
from awgbot.agent.reserve.quorum.cand_host import LOG_COUNT_BAD, LOG_NO_MEMBERS, LOG_SAID, LOG_SAY_FAILED
from awgbot.agent.reserve.quorum.cand_win import ZONE_FREE
from tests5.reserve.qcand._facts import INVITER
from tests5.reserve.qcand._host import Said, Stand, lines, up
from tests5.reserve.qcand._make import FORM, inn
from tests5.reserve.qcand._side import LOGGER, Rig

PORT = 47113                                             # порт её ответчика — не свой
HERS = ("a", "b", "a1", "a2", "a3")                      # её действующий состав — не тот, что в строке автомата
BUSY = tuple(s for s in get_args(InState) if s not in ZONE_FREE)
Make = Callable[..., Stand]


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)


@pytest.fixture
def mk(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> Iterator[Make]:
    """Стенд по слову теста; в конце — свойство для всех тестов: гость ни разу не слышал слова без линии либо с
    пустым составом, и из транзакции его не звали."""
    made: list[Stand] = []

    def go(**kw: Any) -> Stand:
        made.append(up(tmp_path, caplog, **kw))
        return made[-1]
    yield go
    for stand in made:
        assert not stand.guest.broken, stand.guest.broken


def other_digits(rig: Rig, **kw: int) -> Any:
    """Её цифры, не равные своим."""
    own = rig.own().digits()
    return replace(own, **(kw or {"pause_seconds": own.pause_seconds + 1}))


def spoil(rig: Rig, how: str) -> None:
    """Слово не собрать: в её `st` нет раздела кворума, состав в нём пуст либо линия в нём не её."""
    if how == "none":
        rig.said(None)
    elif how == "empty":
        rig.said(rig.quo(members=()))
    else:
        rig.said(rig.quo(l="b"))


CAUSES = ("none", "empty", "line")


# ── слово ───────────────────────────────────────────────────────────────────
def test_word_is_five_fields_of_her_st(mk: Make) -> None:
    """H04: слово — ровно её `st.quo`; порт и цифры её при своих других, состав — не из строки автомата."""
    s = mk()
    rig = s.rig
    tm = other_digits(rig)
    rig.said(rig.quo(members=HERS, port=PORT, tm=tm, g=5))
    s.tick()
    assert s.guest.words == [Said("a", HERS, tm, PORT, True)]
    core = s.core()
    assert rig.own().port != PORT and Off("timing") in off_of(core)      # расхождение цифр слову не помеха
    assert core.members is not None and core.members.form.members == FORM.members != HERS
    assert s.logged(LOG_SAID) == 1


@pytest.mark.parametrize("state", BUSY)
def test_word_goes_in_every_busy_state(mk: Make, state: str) -> None:
    """H04: приём идёт в любом состоянии, кроме свободных."""
    s = mk(state=state)
    s.tick()
    assert len(s.guest.words) == 1 and s.guest.words[0].members == FORM.members


def test_second_tick_is_silent(mk: Make) -> None:
    """H03: слово равно сказанному — второго нет; перемена того, что в слово не идёт, — тоже не повод."""
    s = mk()
    s.tick(3)
    assert s.guest.tries == 1
    s.rig.said(s.rig.quo(g=9, why=("health",)))
    s.rig.shift(600)
    s.tick(2)
    assert s.guest.tries == 1
    assert s.logged(LOG_SAID) == 1


def change(rig: Rig, name: str) -> object:
    """Меняет в её слове одно поле; ответ — его новое значение."""
    if name == "l":
        rig.pair(INVITER)                                # теперь её линия — `b`
        rig.said(rig.quo(l="b"))
        return "b"
    if name == "members":
        rig.said(rig.quo(members=HERS))
        return HERS
    if name == "timing":
        tm = other_digits(rig)
        rig.said(rig.quo(tm=tm))
        return tm
    if name == "port":
        rig.said(rig.quo(port=PORT))
        return PORT
    rig.said(rig.quo(active=False))
    return False


@pytest.mark.parametrize("name", Said._fields)
def test_each_field_change_says_again(mk: Make, name: str) -> None:
    """H04: перемена любого из пяти полей по отдельности — слово снова, и один раз."""
    s = mk()
    s.tick()
    first = s.guest.words[0]
    new = change(s.rig, name)
    s.tick(2)
    assert s.guest.words == [first, first._replace(**{name: new})]
    assert s.guest.tries == 2


@pytest.mark.parametrize("free", ZONE_FREE)
def test_free_zone_is_silent_and_forgets(mk: Make, free: str) -> None:
    """H01: приём в свободном состоянии — слова нет; начался снова с тем же словом — оно идёт снова."""
    s = mk(state=free)
    s.tick(2)
    assert s.guest.tries == 0
    s.rig.inn = inn("serving")
    s.tick(2)
    assert s.guest.tries == 1
    s.rig.inn = inn(free)
    s.tick(2)
    assert s.guest.tries == 1
    s.rig.inn = inn("serving")
    s.tick(2)
    assert s.guest.words == [s.guest.words[0]] * 2 and s.guest.tries == 2


def test_no_pair_is_silent(mk: Make) -> None:
    """H01, H08: пары нет — слова нет и счёт не берётся, хотя приём по строке идёт и её слово есть."""
    s = mk(paired=False)
    s.tick(2)
    s.host.qcount(1, 3, 2)
    assert s.guest.tries == 0 and s.host.count() is None


# ── перезапуск хозяина ──────────────────────────────────────────────────────
def test_host_restarted_with_base_down_says_whole_word_from_disk(mk: Make) -> None:
    """Хозяин перезапущен при лежащей основе — слова без состава гостю нет: её `st` в строке сессии есть — первое
    же слово нового процесса полное."""
    s = mk()
    rig = s.rig
    rig.said(rig.quo(members=HERS, port=PORT))
    s.tick()
    rig.ses = replace(rig.ses, up=False, since=None)
    s.restart()
    s.tick(2)
    assert s.guest.words == [Said("a", HERS, rig.own().digits(), PORT, True)] * 2 and s.guest.tries == 2


def test_host_restarted_with_base_down_and_no_st_is_silent(mk: Make) -> None:
    """Хозяин перезапущен при лежащей основе — слова без состава гостю нет: её `st` в строке сессии нет — тишина,
    гость держит прежний состав."""
    s = mk()
    rig = s.rig
    s.tick()
    rig.ses = replace(rig.ses, up=False, since=None, peer_st=None, peer_st_at=None)
    s.restart()
    s.tick(3)
    assert s.guest.tries == 1
    assert s.logged(LOG_NO_MEMBERS) == 1


# ── слово не собрать ────────────────────────────────────────────────────────
@pytest.mark.parametrize("how", CAUSES)
def test_unbuildable_word_is_silent_and_keeps_said(mk: Make, how: str) -> None:
    """H02: слова нет, сказанное цело — вернулось прежнее слово, повтора нет; пришло иное — оно идёт. Строка
    журнала — одна на эпизод, новая — после собранного слова."""
    s = mk()
    rig = s.rig
    s.tick()
    spoil(rig, how)
    s.tick(3)
    assert s.guest.tries == 1 and s.logged(LOG_NO_MEMBERS) == 1
    rig.said(rig.quo())
    s.tick()
    assert s.guest.tries == 1                            # прежнее слово гость уже слышал
    spoil(rig, how)
    s.tick(2)
    assert s.guest.tries == 1 and s.logged(LOG_NO_MEMBERS) == 2
    rig.said(rig.quo(port=PORT))
    s.tick()
    assert s.guest.tries == 2 and s.guest.words[-1].port == PORT


@pytest.mark.parametrize("how", CAUSES)
def test_unbuildable_word_episode_ends_with_hosting(mk: Make, how: str) -> None:
    """H02, H01: эпизод «слово не собрать» кончается и концом приёма; счёт гостя при нём берётся — приём идёт."""
    s = mk()
    rig = s.rig
    spoil(rig, how)
    s.tick(2)
    s.host.qcount(1, 3, 2)
    assert s.host.count() == (1, 3, 2)
    rig.inn = inn("idle")
    s.tick()
    rig.inn = inn("serving")
    s.tick(2)
    assert s.guest.tries == 0 and s.logged(LOG_NO_MEMBERS) == 2


# ── признак «включён» ───────────────────────────────────────────────────────
def test_active_is_false_while_session_closed_by_release(mk: Make) -> None:
    """H04: сессия закрыта словом `need_release` — признак ложен при её истинном; открылась на одной линии — слово
    с истинным."""
    s = mk()
    rig = s.rig
    rig.ses = replace(rig.ses, line_peer="b")
    s.tick()
    assert s.core().quo is not None and s.core().quo.active
    assert [w.active for w in s.guest.words] == [False]
    rig.ses = replace(rig.ses, line_peer="")
    s.tick(2)
    assert [w.active for w in s.guest.words] == [False, True]
    assert s.guest.words[1] == s.guest.words[0]._replace(active=True)


# ── отказы шва ──────────────────────────────────────────────────────────────
def test_no_link_is_not_said_and_repeats(mk: Make) -> None:
    """H05: нет связи — исключения нет, слово не сказано, следующий такт повторяет; строка журнала одна на череду
    отказов и снова одна после удачи и нового отказа; сказанное прежде отказом не тронуто."""
    s = mk()
    rig = s.rig
    s.guest.fail = ConnectionError("DUMMY")
    s.tick(3)
    assert s.guest.tries == 3 and s.guest.words == []
    assert s.logged(LOG_SAY_FAILED) == 1 and s.logged(LOG_SAID) == 0
    s.guest.fail = None
    s.tick(2)
    assert s.guest.tries == 4 and len(s.guest.words) == 1
    rig.said(rig.quo(port=PORT))
    s.guest.fail = BrokenPipeError("DUMMY")
    s.tick(2)
    assert s.guest.tries == 6 and s.logged(LOG_SAY_FAILED) == 2
    rig.said(rig.quo())                                  # вернулось слово, которое гость слышал
    s.guest.fail = None
    s.tick()
    assert s.guest.tries == 6


def test_other_seam_failure_goes_out_and_repeats(mk: Make) -> None:
    """H04: иное исключение шва — вызывающему; слово не сказано, следующий такт повторяет."""
    s = mk()
    s.guest.fail = RuntimeError("DUMMY")
    with pytest.raises(RuntimeError):
        s.host.tick()
    assert s.guest.words == [] and s.logged(LOG_SAY_FAILED) == 0
    s.guest.fail = None
    s.tick(2)
    assert s.guest.tries == 2 and len(s.guest.words) == 1


# ── поколение канала ────────────────────────────────────────────────────────
def test_hello_says_again_and_drops_count(mk: Make) -> None:
    """H06: `hello` без перемен — слово снова; счёт гостя снят, новый берётся сразу."""
    s = mk()
    s.tick()
    s.host.qcount(1, 3, 2)
    s.host.hello()
    assert s.host.count() is None
    s.host.qcount(2, 3, 2)
    assert s.host.count() == (2, 3, 2)
    s.tick(2)
    assert s.guest.words == [s.guest.words[0]] * 2 and s.guest.tries == 2
    assert s.host.count() == (2, 3, 2)


@pytest.mark.parametrize("call", ["hello", "forget"])
def test_channel_renewed_inside_the_call_is_not_said(mk: Make, call: str) -> None:
    """H04, H06, H10: канал поднят заново (либо пара удалена), пока слово шло, — оно сказанным не отмечено: следующий
    такт говорит снова, и тогда уже один раз."""
    s = mk()
    s.guest.inside = getattr(s.host, call)
    s.tick()
    assert s.guest.tries == 1 and s.logged(LOG_SAID) == 0
    s.tick(3)
    assert s.guest.tries == 2 and s.logged(LOG_SAID) == 1


def test_forget_empties_memory(mk: Make) -> None:
    """H10: счёт снят и до ближайшего такта не берётся; слово после него идёт снова."""
    s = mk()
    s.tick()
    s.host.qcount(1, 3, 2)
    s.host.forget()
    assert s.host.count() is None
    s.host.qcount(2, 3, 2)
    assert s.host.count() is None
    s.tick(2)
    assert s.guest.tries == 2
    s.host.qcount(2, 3, 2)
    assert s.host.count() == (2, 3, 2)


def test_forget_resets_journal_marks(mk: Make) -> None:
    """H10: отметки журнала сняты — после удаления пары обе строки пишутся заново."""
    s = mk()
    s.guest.fail = ConnectionError("DUMMY")
    s.tick(2)
    s.host.forget()
    s.tick(2)
    assert s.logged(LOG_SAY_FAILED) == 2
    spoil(s.rig, "empty")
    s.tick(2)
    s.host.forget()
    s.tick(2)
    assert s.logged(LOG_NO_MEMBERS) == 2


# ── счёт гостя ──────────────────────────────────────────────────────────────
def test_count_is_taken_only_while_hosting(mk: Make) -> None:
    """H07, H08, H09, H01: до первого такта приёма счёт не берётся; при приёме берётся и переживает новое слово;
    конец приёма снимает, после него не берётся."""
    s = mk()
    rig = s.rig
    assert s.host.count() is None
    s.host.qcount(1, 3, 2)
    assert s.host.count() is None
    s.tick()
    s.host.qcount(1, 3, 2)
    assert s.host.count() == (1, 3, 2)
    rig.said(rig.quo(port=PORT))
    s.tick(2)
    assert s.host.count() == (1, 3, 2)
    for good in ((0, 0, 0), (3, 3, 2)):
        s.host.qcount(*good)
        assert s.host.count() == good
    rig.inn = inn("relaying")
    s.tick()
    assert s.host.count() is None
    s.host.qcount(1, 3, 2)
    assert s.host.count() is None
    assert s.logged(LOG_COUNT_BAD) == 0


@pytest.mark.parametrize("bad", [
    ("1", 3, 2), (1, 3.0, 2), (1, 3, None),              # не целое
    (True, 3, 2), (1, True, 2), (1, 3, False),           # `bool`
    (-1, 3, 2), (1, 3, -1), (-2, -1, 2),                 # отрицательное
    (4, 3, 2),                                           # «да» больше голосующих
])
def test_count_out_of_form_keeps_previous(mk: Make, bad: tuple[Any, Any, Any]) -> None:
    """H08: числа не по форме — прежний счёт цел, строка журнала."""
    s = mk()
    s.tick()
    s.host.qcount(2, 3, 2)
    s.host.qcount(*bad)
    assert s.host.count() == (2, 3, 2)
    assert s.logged(LOG_COUNT_BAD) == 1


# ── замок и журнал ──────────────────────────────────────────────────────────
def test_seam_is_called_outside_the_memory_lock(mk: Make) -> None:
    """H04: пока слово идёт гостю, поток канала читает и пишет память без ожидания."""
    s = mk()
    s.tick()
    s.host.qcount(1, 3, 2)
    s.rig.said(s.rig.quo(port=PORT))
    seen: list[object] = []

    def channel() -> None:
        seen.append(s.host.count())
        s.host.qcount(2, 3, 2)
        seen.append(s.host.count())
        s.host.hello()
        seen.append("done")

    def inside() -> None:
        t = threading.Thread(target=channel, daemon=True)
        t.start()
        t.join(2)
        seen.append(t.is_alive())
    s.guest.inside = inside
    s.tick()
    assert seen == [(1, 3, 2), (2, 3, 2), "done", False]
    assert s.host.count() is None


def test_journal_lines_carry_no_nodes_digits_or_port(mk: Make, caplog: pytest.LogCaptureFixture) -> None:
    """Строки журнала несут код, линию, число узлов и признак — без имён узлов, цифр и порта."""
    s = mk()
    rig = s.rig
    rig.said(rig.quo(members=HERS, port=PORT, tm=other_digits(rig, pause_seconds=7919)))
    s.guest.fail = ConnectionError("DUMMY")
    s.tick()
    s.guest.fail = None
    s.tick()
    spoil(rig, "empty")
    s.tick()
    s.host.qcount(7919, 3, PORT)
    found = lines(caplog)
    assert {r.args[0] for r in found if isinstance(r.args, tuple)} == {LOG_SAID, LOG_SAY_FAILED, LOG_NO_MEMBERS,
                                                                      LOG_COUNT_BAD}
    for r in found:
        text = r.getMessage()
        assert not any(x in text for x in ("a1", "a2", "a3", str(PORT), "7919")), text
