"""Машина кандидата (`agent/quorum`, `candidate()`): эпизод, круги опроса, годность голосов, окна «нет» по узлам.

Цена ошибки: голос, годный дольше срока от выдачи круга, — «нет» узла, который лидеру уже снова говорит «да»: два
писателя одной линии; окно, считаемое от выдачи круга, а не от получения ответа, или общее на всех — решение раньше,
чем лидер огорожен; окно, не сброшенное истёкшим голосом, — «непрерывное нет» с дырой; опрос вне эпизода или
быстрые круги при одном не видящем шлюзе — фон в сети сутками; молчащий узел, держащий быстрые круги без срока, —
то же; круг только не видящим — счёту и ничьей не хватает «вижу».
"""
from __future__ import annotations

import pytest

from awgbot.agent.quorum import api
from awgbot.agent.quorum import model as qm
from tests5.reserve.quorum import _make as M
from tests5.reserve.quorum._make import T, T0

V, UP = T.vote_s, T.up_s


def _of(ev, kind):
    return [(t, s) for t, s in ev if isinstance(s, kind)]


def _asks(ev):
    return [t - T0 for t, s in ev if isinstance(s, qm.Ask)]


def _ask(c, now):
    """Такт, в котором ждём ровно один круг."""
    asks = [s for s in c.tick(now) if isinstance(s, qm.Ask)]
    assert len(asks) == 1, f"круга нет в {now - T0}"
    return asks[0]


def _unseen(v=3):
    """Кандидат не видит лидера с T0 − 5; первый круг (номер 1) выдан в T0 всем шлюзам."""
    c = M.candidate(v)
    c.set_own("uns", T0 - 5)
    assert _ask(c, T0) == qm.Ask(M.voters(v)[1:], 1)
    return c


# ── эпизод ───────────────────────────────────────────────────────────────────
def test_before_the_first_members_the_machine_hears_nothing_and_waits_for_nothing():
    c = api.candidate("a", "b", T, M.one, 0.0)
    c.channel("a1", True, T0)
    c.set_own("uns", T0)
    c.view_in("a1", "uns", T0)
    assert c.tick(T0 + 100) == () and c.deadline(T0 + 100) is None and not c.episode()
    c.set_members(M.ens(M.voters(3)), None, T0 + 100)
    assert c.episode() and _ask(c, T0 + 100).nodes == ("a1",), "канал, открытый до ансамблей, не запомнен"


def test_outside_the_episode_there_are_no_rounds_and_no_deadline():
    c = M.candidate(3)
    assert not c.episode() and c.deadline(T0) is None
    assert M.run(c, T0, T0 + 1000) == []


def test_a_gateway_word_without_a_round_opens_the_episode_and_asks_at_once():
    c = M.candidate(3)
    c.view_in("a1", "uns", T0)
    assert c.episode() and c.deadline(T0) <= T0
    assert c.tick(T0) == (qm.Ask(("a1", "a2"), 1),), "круг — всем с живым каналом, и видящим"


def test_own_miss_opens_the_episode():
    c = M.candidate(3)
    c.set_own("sus", T0)
    assert c.episode() and c.tick(T0) == (qm.Ask(("a1", "a2"), 1),)


def test_own_held_reads_as_see():
    c = M.candidate(3)
    c.set_own("held", T0)
    assert not c.episode() and c.tick(T0) == ()


def test_the_episode_closes_when_the_last_word_is_not_unseen():
    c = M.candidate(3)
    c.view_in("a1", "uns", T0)
    c.view_in("a1", "see", T0 + 1)
    assert not c.episode() and M.run(c, T0 + 1, T0 + 100) == []


def test_an_answer_that_is_not_a_vote_still_is_the_last_word():
    c = M.candidate(3)
    c.view_in("a1", "uns", T0, n=999)
    assert c.episode()
    c.view_in("a1", "see", T0 + 1, n=999)
    assert not c.episode()


def test_a_gateway_with_a_closed_channel_does_not_hold_the_episode():
    c = M.candidate(3)
    c.view_in("a1", "uns", T0)
    c.channel("a1", False, T0 + 1)
    assert not c.episode() and M.run(c, T0 + 1, T0 + 100) == []
    c.channel("a1", True, T0 + 200)
    assert not c.episode(), "слово закрытого канала пережило закрытие"


def test_a_word_of_a_node_outside_the_ensembles_is_not_heard():
    c = M.candidate(3)
    c.view_in("a7", "uns", T0)
    assert not c.episode() and c.tick(T0) == ()


# ── круги ────────────────────────────────────────────────────────────────────
def test_the_round_goes_to_every_live_gateway_and_only_to_them():
    c = M.candidate(4)
    c.channel("a3", False, T0 - 1)
    c.view_in("a2", "see", T0 - 1)
    c.view_in("a1", "uns", T0)
    assert c.tick(T0) == (qm.Ask(("a1", "a2"), 1),)


def test_no_live_channel_no_round_and_no_deadline():
    c = M.candidate(3, live=False)
    c.set_own("uns", T0)
    assert c.episode() and c.tick(T0) == () and c.deadline(T0) is None
    c.channel("a2", True, T0 + 50)
    assert c.deadline(T0 + 50) <= T0 + 50 and c.tick(T0 + 50) == (qm.Ask(("a2",), 1),)


def test_round_numbers_start_from_the_spread_and_go_by_one():
    calls = []

    def spread(lo, hi):
        calls.append((lo, hi))
        return 700.9 if hi > 2 else 1.0

    c = M.candidate(3, spread)
    assert calls == [(0, 2 ** 30)], "начало нумерации — один раз, в конструкторе"
    c.set_own("uns", T0)
    assert [s.n for _, s in M.run(c, T0, T0 + 9)] == [700, 701, 702]
    assert calls[1:] == [(0.6, 1.4)] * 6, "при выдаче круга — два интервала"


def test_the_fast_interval_is_the_first_draw_and_the_slow_one_the_second():
    def spread_of():
        draws = iter([5.0] + [0.75, 1.25] * 50)
        return lambda lo, hi: next(draws)

    fast = M.candidate(3, spread_of())
    fast.set_own("uns", T0)
    assert _asks(M.run(fast, T0, T0 + 7, {"a1": "uns", "a2": "uns"})) == [0, 3, 6]
    slow = M.candidate(3, spread_of())
    slow.view_in("a1", "uns", T0)
    assert _asks(M.run(slow, T0, T0 + 80, {"a1": "uns", "a2": "see"})) == [0, 37.5, 75]


def test_one_unseeing_gateway_among_seeing_ones_keeps_the_rounds_slow():
    c = M.candidate(3)
    c.view_in("a1", "uns", T0)
    assert _asks(M.run(c, T0, T0 + 100, {"a1": "uns", "a2": "see"}, lag=0.5)) == [0, 30, 60, 90]


def test_answers_slower_than_the_fast_interval_do_not_keep_the_rounds_fast():
    """Ответ идёт 5 с при быстром интервале 4 с: видящий шлюз с годным голосом не «ждётся» — круги редкие; после
    истечения голосов один быстрый круг на каждый редкий, не больше."""
    c = M.candidate(3)
    c.view_in("a1", "uns", T0)
    asks = _asks(M.run(c, T0, T0 + 120, {"a1": "uns", "a2": "see"}, lag=5.0))
    assert asks == [0, 4, 34, 38, 68, 72, 102, 106]


def test_an_answer_that_makes_the_decision_possible_turns_the_rounds_fast():
    c = M.candidate(3)
    c.view_in("a1", "uns", T0)
    ev = M.run(c, T0, T0 + 40, {"a1": "uns", "a2": lambda t: "uns" if t >= T0 + 30 else "see"}, lag=0.5)
    assert _asks(ev) == [0, 30, 34, 38]


def test_a_change_of_the_own_view_asks_at_once_and_a_repeat_of_it_does_not():
    c = M.candidate(3)
    c.view_in("a1", "uns", T0)
    c.tick(T0)
    c.view_in("a1", "uns", T0 + 0.5, n=1)
    c.view_in("a2", "see", T0 + 0.5, n=1)
    assert c.deadline(T0 + 1) == T0 + V, "ближайшее — истечение голоса, круг — редкий"
    c.set_own("uns", T0 + 10)
    assert c.deadline(T0 + 10) <= T0 + 10 and _ask(c, T0 + 10).n == 2
    c.set_own("uns", T0 + 11)
    assert c.tick(T0 + 11) == () and c.deadline(T0 + 11) == T0 + 14, "своё «нет» и «нет» шлюза — круги быстрые"


def test_a_gateway_word_without_a_round_asks_at_once_every_time():
    c = _unseen()
    c.view_in("a2", "see", T0 + 1)
    assert _ask(c, T0 + 1).n == 2
    c.view_in("a2", "uns", T0 + 2)
    assert _ask(c, T0 + 2).n == 3


def test_a_silent_gateway_with_a_live_channel_keeps_the_rounds_fast_for_the_vote_time_only():
    c = M.candidate(3)
    c.channel("a2", False, T0 - 1)
    c.set_own("uns", T0)
    assert _asks(M.run(c, T0, T0 + 80)) == [0, 4, 8, 12, 42, 72], "ответ ждём не дольше срока голоса от первого круга"


def test_a_late_answer_after_the_fast_interval_has_passed_asks_at_the_next_tick():
    c = M.candidate(3)
    c.channel("a2", False, T0 - 1)
    c.set_own("uns", T0)
    assert _asks(M.run(c, T0, T0 + 19)) == [0, 4, 8, 12]
    c.view_in("a1", "uns", T0 + 20, n=4)            # круг 4 выдан в T0 + 12: голос ещё годен
    assert c.deadline(T0 + 20) <= T0 + 20 and _ask(c, T0 + 20).n == 5


# ── годность голоса ──────────────────────────────────────────────────────────
def test_a_vote_is_good_for_the_vote_time_from_the_issue_of_the_round():
    c = _unseen()
    c.view_in("a1", "uns", T0 + 3, n=1)
    assert c.no_since(T0 + 3) == T0 + 3
    assert c.no_since(T0 + V - 0.01) == T0 + 3, "за миг до срока от выдачи голос годен"
    assert c.no_since(T0 + V) is None, "срок идёт от выдачи круга, а не от получения ответа"


def test_an_answer_just_before_the_round_expires_is_a_vote_and_at_the_expiry_is_not():
    c = _unseen()
    c.view_in("a1", "uns", T0 + V - 0.01, n=1)
    assert c.no_since(T0 + V - 0.01) == T0 + V - 0.01
    late = _unseen()
    late.view_in("a1", "uns", T0 + V, n=1)
    assert late.no_since(T0 + V) is None and "a1" in late.tally(T0 + V).silent


def test_an_answer_to_an_unknown_round_is_not_a_vote():
    c = _unseen()
    c.view_in("a1", "uns", T0 + 1, n=999)
    assert c.no_since(T0 + 1) is None and "a1" in c.tally(T0 + 1).silent


def test_an_answer_to_a_round_not_issued_to_this_node_is_not_a_vote():
    c = M.candidate(3)
    c.channel("a2", False, T0 - 1)
    c.set_own("uns", T0 - 5)
    assert _ask(c, T0) == qm.Ask(("a1",), 1)
    c.channel("a2", True, T0 + 1)
    c.view_in("a2", "uns", T0 + 2, n=1)
    assert c.no_since(T0 + 2) is None and "a2" in c.tally(T0 + 2).silent


def test_a_word_without_a_round_is_not_a_vote():
    c = _unseen()
    c.view_in("a1", "uns", T0 + 1)
    assert c.no_since(T0 + 1) is None and "a1" in c.tally(T0 + 1).silent


def test_an_answer_to_a_round_older_than_the_accepted_one_is_not_a_vote():
    c = _unseen()
    assert _ask(c, T0 + 4).n == 2
    c.view_in("a1", "see", T0 + 5, n=2)
    c.view_in("a1", "uns", T0 + 6, n=1)
    assert c.no_since(T0 + 6) is None and "a1" in c.tally(T0 + 6).yes


def test_an_expired_vote_starts_the_window_anew():
    c = _unseen()
    c.view_in("a1", "uns", T0 + 1, n=1)
    for at in (4, 8, 12):
        _ask(c, T0 + at)                              # круги без ответа: голос на первый истекает в T0 + 15
    assert _ask(c, T0 + 16).n == 5
    c.view_in("a1", "uns", T0 + 17, n=5)
    assert c.no_since(T0 + 17) == T0 + 17, "окно пережило истечение голоса"


def test_a_word_without_a_round_drops_the_vote_and_the_window_unless_it_is_unseen():
    c = _unseen()
    c.view_in("a1", "uns", T0 + 1, n=1)
    c.view_in("a1", "uns", T0 + 2)
    assert c.no_since(T0 + 2) == T0 + 1, "повтор «нет» без круга сбросил окно"
    c.view_in("a1", "see", T0 + 3)
    assert c.no_since(T0 + 3) is None and "a1" in c.tally(T0 + 3).silent
    c.view_in("a1", "uns", T0 + 3.5, n=_ask(c, T0 + 3).n)
    assert c.no_since(T0 + 3.5) == T0 + 3.5


def test_a_vote_with_another_view_starts_the_window_anew():
    c = _unseen()
    c.view_in("a1", "uns", T0 + 1, n=1)
    c.view_in("a1", "sus", T0 + 5, n=_ask(c, T0 + 4).n)
    assert c.no_since(T0 + 5) is None
    c.view_in("a1", "uns", T0 + 9, n=_ask(c, T0 + 8).n)
    assert c.no_since(T0 + 9) == T0 + 9


def test_one_lost_round_does_not_break_the_window():
    c = M.candidate(3, lambda lo, hi: hi if hi < 2 else 1.0)     # самый длинный быстрый интервал: 5,6 с
    c.set_own("uns", T0 - 5)
    first = _ask(c, T0)
    c.view_in("a1", "uns", T0 + 0.25, n=first.n)
    second_at = T0 + 5.6
    _ask(c, second_at)                                            # потерян
    third = _ask(c, second_at + 5.6)                              # 11,2 с: до истечения первого голоса
    c.view_in("a1", "uns", T0 + 11.5, n=third.n)
    assert c.no_since(T0 + 20) == T0 + 0.25


def test_a_closed_channel_drops_the_vote_and_the_window():
    c = _unseen()
    c.view_in("a1", "uns", T0 + 1, n=1)
    c.channel("a1", False, T0 + 2)
    assert c.no_since(T0 + 2) is None and "a1" in c.tally(T0 + 2).silent
    c.channel("a1", True, T0 + 3)
    c.view_in("a1", "uns", T0 + 3, n=1)
    assert c.no_since(T0 + 3) is None, "ответ из новой сессии на круг, выданный в закрытую"


# ── окна ─────────────────────────────────────────────────────────────────────
def test_the_window_of_a_gateway_starts_when_the_answer_is_received():
    c = M.candidate(3)
    c.set_own("uns", T0 - 5)
    M.run(c, T0, T0 + 20, {"a1": "uns"}, lag=1.5)
    assert c.no_since(T0 + 20) == T0 + 1.5


def test_the_own_window_starts_when_the_own_view_turns_unseen():
    c = M.candidate(1)
    c.set_own("sus", T0)
    assert c.no_since(T0 + 1) is None
    c.set_own("uns", T0 + 7)
    c.set_own("uns", T0 + 9)
    assert c.no_since(T0 + 10) == T0 + 7
    c.set_own("see", T0 + 11)
    c.set_own("uns", T0 + 12)
    assert c.no_since(T0 + 12) == T0 + 12


@pytest.mark.parametrize("lag", [1.0, 1.5])
def test_the_first_confirm_comes_exactly_when_the_windows_ripen(lag):
    """v = 3: своё «нет» с T0, шлюзы — с T0 + lag: большинство зрелых окон замыкает шлюз. При lag = 1 момент
    совпадает с плановым кругом, при 1,5 — круг внеочередной."""
    c = M.candidate(3)
    c.set_own("uns", T0)
    ev = M.run(c, T0, T0 + 60, {"a1": "uns", "a2": "uns"}, lag=lag)
    at, step = _of(ev, qm.Confirm)[0]
    assert at == T0 + lag + UP and step.nodes == ("a1", "a2")
    assert ev[ev.index((at, step)) - 1] == (at, qm.Ask(("a1", "a2"), step.n)), "подтверждение — следом за своим кругом"


def test_a_new_node_in_the_majority_must_ripen_its_own_window():
    """Число «нет» постоянно, состав большинства сменился: a1 не видит с 1 до 50, a2 — с 49. Общий счётчик решил
    бы на 56-й секунде — когда a2 секунду назад говорил лидеру «да»."""
    c = M.candidate(3)
    c.set_own("uns", T0)
    says = {"a1": lambda t: "uns" if t < T0 + 50 else "see", "a2": lambda t: "uns" if t >= T0 + 48 else "see"}
    ev = M.run(c, T0, T0 + 110, says, lag=1.0)
    at, step = _of(ev, qm.Confirm)[0]
    assert at == T0 + 49 + UP and step.nodes == ("a2",)
