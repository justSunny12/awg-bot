"""Лидер кворума гостя: такт машины — возврат и лишение права записи, один голосующий, ничья, сбои."""
from __future__ import annotations

import logging

from ._make import FENCED, KEY, LOGGER, ME, PEER, T, TIE, TL, UNFENCED, codes, make

QUIET = max(T.down_s, T.yes_window_s)


def test_the_first_majority_returns_the_write_right_silently(tmp_path):
    """Цена ошибки: после каждого запуска гостя человек получает пару «огорожен — вернулся»."""
    rig = make(tmp_path, epoch=0).word()
    rig.see("a", "a1")
    rig.side.tick()
    assert rig.rules()[-1] == "T29b" and rig.roles[-1] == ("holder", "unfence_start")
    assert rig.state() == "leading" and rig.told(UNFENCED) == [] and rig.told(FENCED) == []


def test_a_long_start_fence_is_told_with_the_server_name(tmp_path):
    """Цена ошибки: гость без голосов молчит о том, что не пишет, либо говорит об этом раньше срока."""
    rig = make(tmp_path, epoch=0)
    at = rig.clock.moment()
    rig.word()
    rig.shift(QUIET)
    rig.side.tick()
    assert "T27" not in rig.rules(), "молчавшие ещё могут дать большинство — срок длиннее"
    rig.shift(T.start_quiet_s - QUIET)
    rig.side.tick()
    assert rig.rules()[-1] == "T27"
    (said,) = rig.told(FENCED)
    assert dict(said.fields) == {"server": ME, "since": at, "yes": 0, "voters": 3}


def test_a_start_fence_without_hope_is_told_by_the_short_term(tmp_path):
    """Цена ошибки: при голосующих, сказавших «не вижу», гость молчит о своём ограждении пять минут."""
    rig = make(tmp_path, epoch=0).word()
    rig.see("a", "a1", w="uns")
    rig.shift(QUIET - 1)
    rig.side.tick()
    assert "T27" not in rig.rules()
    rig.shift(1)
    rig.side.tick()
    assert rig.rules()[-1] == "T27" and len(rig.told(FENCED)) == 1


def test_without_the_name_seam_the_event_carries_the_line_letter(tmp_path):
    """Цена ошибки: событие об ограждении гостя уходит без имени сервера."""
    rig = make(tmp_path, epoch=0)
    rig.named = False
    rig.restart().word()
    rig.see("a", "a1", w="uns")
    rig.shift(QUIET)
    rig.side.tick()
    (said,) = rig.told(FENCED)
    assert said.fields["server"] == "a"


def test_a_failing_name_seam_does_not_break_the_transition(tmp_path):
    """Цена ошибки: из-за имени для события срывается сам переход, и ограждение не названо никогда."""
    rig = make(tmp_path, epoch=0).word()
    rig.name_fail = True
    rig.see("a", "a1", w="uns")
    rig.shift(QUIET)
    rig.side.tick()
    (said,) = rig.told(FENCED)
    assert rig.rules()[-1] == "T27" and said.fields["server"] == "a"


def test_silence_after_a_majority_takes_the_write_right(tmp_path):
    """Цена ошибки: гость, которого не видит линия, продолжает писать рядом с вернувшимся сервером."""
    rig = make(tmp_path, epoch=0).lead()
    rig.shift(T.yes_window_s + T.down_s)
    at = rig.clock.moment()
    rig.side.tick()
    assert rig.rules()[-1] == "T28" and rig.roles[-1] == ("fenced", "fence_quorum") and rig.state() == "fenced"
    (said,) = rig.told(FENCED)
    assert dict(said.fields) == {"server": ME, "since": at, "yes": 0, "voters": 3}


def test_a_majority_held_for_the_term_returns_the_write_right_aloud(tmp_path):
    """Цена ошибки: сказанное ограждение снимается молча либо первой же пробой."""
    rig = make(tmp_path, epoch=0).lead().lose()
    rig.see("a", "a1")
    rig.side.tick()
    assert rig.rules()[-1] == "T28", "кворум ещё не держится срок возврата"
    for _ in range(T.unfence_s // 15):
        rig.shift(15)
        rig.see("a", "a1")
        rig.side.tick()
    assert rig.rules()[-1] == "T29a" and rig.roles[-1][0] == "holder" and rig.state() == "leading"
    (said,) = rig.told(UNFENCED)
    assert dict(said.fields) == {"server": ME, "yes": 2, "voters": 3}


def test_a_single_voter_does_not_keep_the_start_fence(tmp_path):
    """Цена ошибки: линия без шлюзов держит гостя без права записи до ручного вмешательства."""
    rig = make(tmp_path, epoch=0).word(members=("a", "b"))
    rig.side.tick()
    assert rig.rules()[-1] == "T23" and rig.data().fenced is None
    assert rig.roles[-1] == ("holder", "unfence_start")


def test_a_foreign_webhook_is_not_unfenced_by_a_majority(tmp_path):
    """Цена ошибки: гость, чей адрес приёма у основы, получает право записи по голосам."""
    rig = make(tmp_path, hook_foreign=True).word()
    rig.see("a", "a1")
    rig.side.tick()
    rig.shift(15)
    rig.see("a", "a1")
    rig.side.tick()
    assert rig.data().fenced is not None and not any(role == "holder" for role, _ in rig.roles)
    assert "T29a" not in rig.rules() and "T29b" not in rig.rules()


def test_a_foreign_webhook_with_a_single_voter_drops_the_mark_without_a_role(tmp_path):
    """Цена ошибки: кворум снимает с журнала гостя ограждение, поставленное не кворумом."""
    rig = make(tmp_path, hook_foreign=True).word(members=("a", "b"))
    rig.side.tick()
    assert rig.rules()[-1] == "T23" and rig.data().fenced is None
    assert rig.roles == [("fenced", "fence_start")]


def _tie(rig) -> None:
    rig.word(members=("a", "b", "a1"))
    rig.see("a", "a1")
    rig.side.tick()
    assert rig.state() == "leading"
    for _ in range(T.tie_s // 15 + 2):
        rig.shift(15)
        rig.see("a")
        rig.see("a1", w="uns")
        rig.side.tick()


def test_a_long_tie_is_told_with_both_names(tmp_path):
    """Цена ошибки: о ничьей вокруг гостя человек не узнаёт либо не видит, о каких серверах речь."""
    rig = make(tmp_path, epoch=0)
    _tie(rig)
    assert rig.events.kinds().count((TIE, "leader")) == 1
    (said,) = rig.told(TIE)
    assert said.fields["me"] == ME and said.fields["peer"] == PEER
    assert said.fields["see"] == ["a"] and said.fields["no"] == ["a1"]


def test_a_tie_without_the_name_seams_carries_the_line_letters(tmp_path):
    """Цена ошибки: событие ничьей без швов имён падает на обязательном поле."""
    rig = make(tmp_path, epoch=0)
    rig.named = False
    rig.restart()
    _tie(rig)
    (said,) = rig.told(TIE)
    assert said.fields["me"] == "a" and said.fields["peer"] == "b"


def test_a_failing_role_writer_does_not_break_the_tick(tmp_path, caplog):
    """Цена ошибки: отказ журнала роняет такт гостя либо заливает журнал строкой на каждый такт."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).lead()
    rig.shift(T.yes_window_s + T.down_s)
    rig.role_fail = True
    for _ in range(3):
        rig.side.tick()
        rig.shift(T.down_s)
    assert rig.state() == "leading" and codes(caplog).count("guest_lead_failed") == 1
    rig.role_fail = False
    rig.side.tick()
    assert rig.state() == "fenced" and rig.roles[-1] == ("fenced", "fence_quorum")


def test_the_side_sends_no_quorum_steps(tmp_path):
    """Цена ошибки: шаг такта сервера по нулевому составу строки снимает ограждение гостя."""
    rig = make(tmp_path, epoch=0).lead()
    for _ in range(3):
        rig.shift(5)
        rig.side.tick()
    kinds = rig.kinds(KEY)
    assert "tick:quorum" not in kinds and kinds.count(TL) >= 4
