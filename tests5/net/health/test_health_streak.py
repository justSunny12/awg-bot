"""Правило серий `health.model.Streak.step` — одно для ресурсов хоста и для серий монитора шлюза.

Цена ошибки: тревога приходит с первого всплеска (серия не копится) или не приходит никогда (счётчик без
потолка уходит в рост и «норма» его не догоняет); замер без данных обнуляет серию и тревога, уже почти
набранная, откладывается на новый круг; «восстановлено» приходит, хотя тревоги не было.
"""
from __future__ import annotations

from awgbot.agent.health.model import Streak


def test_the_word_high_comes_when_the_streak_of_bad_readings_reaches_need():
    s = Streak()
    words = []
    for _ in range(3):
        s, w = s.step(True, armed=False, need=3)
        words.append(w)
    assert words == [None, None, "high"], "тревога не на третьем превышении подряд"


def test_counters_are_capped_at_need_and_high_repeats_while_not_armed():
    """Слово повторяется, пока тревогу не взвели (не доставили): счётчик стоит на потолке."""
    s = Streak()
    for _ in range(10):
        s, w = s.step(True, armed=False, need=2)
    assert s == Streak(hi=2, lo=0), "счётчик превышений вышел за потолок"
    assert w == "high", "невзведённая тревога замолчала на потолке серии"


def test_an_armed_alarm_says_nothing_more_on_bad_readings():
    s = Streak(hi=2)
    s, w = s.step(True, armed=True, need=2)
    assert w is None, "взведённая тревога повторилась"


def test_recovered_comes_only_when_armed_and_after_the_streak_of_norm():
    s = Streak(hi=2)
    s, w1 = s.step(False, armed=True, need=2)
    s, w2 = s.step(False, armed=True, need=2)
    assert (w1, w2) == (None, "recovered"), "отбой не на второй норме подряд"
    _, w3 = Streak(lo=1).step(False, armed=False, need=2)
    assert w3 == "stale", "отбой без взведённой тревоги (на краю нормы — только снять ждущее)"


def test_a_bad_reading_resets_the_norm_series_and_vice_versa():
    assert Streak(hi=0, lo=4).step(True, armed=True, need=5)[0] == Streak(hi=1, lo=0)
    assert Streak(hi=4, lo=0).step(False, armed=False, need=5)[0] == Streak(hi=0, lo=1)


def test_no_reading_moves_nothing():
    s = Streak(hi=3, lo=0)
    assert s.step(None, armed=False, need=3) == (s, None), "замер без данных сдвинул серию или сказал слово"
