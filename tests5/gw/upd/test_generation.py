"""Отказ цели по поколению AmneziaWG: серверу — код `generation` с поколением выпуска в `n` (как его называет провод),
в состоянии команды — оба поколения, выпуска и шлюза; у прочих кодов поколений нет.

Цена ошибки: сервер получает поколение шлюза там, где провод обещает поколение выпуска; панель не может назвать, какое поколение несёт выпуск и какое у шлюза, — эти числа позже не собрать.
"""
from __future__ import annotations

import dataclasses

from awgbot.agent.updates.model import Gate
from awgbot.agent.wire.gwchan import reasons

from ._make import STAND, TARGET_V, UPD_ID, upd_word

RELEASE_GEN = 2                                  # ниже своего — единственный отказ по поколению
OWN_GEN = 3


def _with_target_generation(w, gen: int) -> None:
    w.scene.releases = [dataclasses.replace(r, generation=gen) if r.tag == "v" + TARGET_V else r
                        for r in w.scene.releases]


def _done(w) -> bool:
    return w.p.until(lambda: any(a[1] != "accepted" for a in w.scene.acks()))


def test_the_server_gets_the_generation_of_the_release_and_the_state_both(w):
    _with_target_generation(w, RELEASE_GEN)
    w.scene.gate = Gate(why="generation", need=str(OWN_GEN))
    w.p.word("upd", upd_word())
    assert _done(w)
    assert w.scene.acks() == [(UPD_ID, "refused", "generation")]
    why = reasons.parse_reason("upd", w.scene.ack_bodies()[-1]["why"])
    assert why.n == RELEASE_GEN, "в `n` провода — поколение шлюза, а не выпуска"
    got = w.p.api.state()
    assert (got.state, got.why, got.release_generation, got.generation) == ("refused", "generation", RELEASE_GEN,
                                                                           OWN_GEN)
    assert w.st.events.kinds() == []
    assert w.scene.applies() == []


def test_other_codes_carry_no_generations(w):
    w.scene.gate = Gate(why="older", need=STAND)
    w.p.word("upd", upd_word(target="v5.0.0"))
    assert _done(w)
    got = w.p.api.state()
    assert got.why == "older" and (got.release_generation, got.generation) == (0, 0)
    assert w.st.events.kinds() == []


def test_an_unknown_generation_of_the_gateway_gives_no_numbers(w):
    """Поколение шлюза не прочитано — чисел нет вовсе, а не «поколения 0»."""
    _with_target_generation(w, RELEASE_GEN)
    w.scene.gate = Gate(why="generation", need="")
    w.p.word("upd", upd_word())
    assert _done(w)
    got = w.p.api.state()
    assert (got.why, got.release_generation, got.generation) == ("generation", 0, 0)
    assert w.st.events.kinds() == []
