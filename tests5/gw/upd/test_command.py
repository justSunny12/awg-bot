"""Приём команды обновления (`upd`): ответ «принято», повтор той же команды, другая посреди, смена ключей линка,
условия цели — только вперёд и в своей линии.

Цена ошибки: повтор той же команды ставит вторую установку поверх идущей; команда понижает шлюз (в 5.x назад —
только откатом набора); смена ключей линка рвётся установкой — шлюз без связи; сервер не узнаёт, почему шлюз
отказал, и ждёт до срока.
"""
from __future__ import annotations

from awgbot.agent.updates.model import Gate

from ._make import STAND, TARGET_V, UPD_ID, UPD_ID2, bare, upd_word


def test_without_a_command_the_state_is_idle(w):
    assert w.p.api.state().state == "idle"


def test_a_fresh_command_is_accepted_with_its_target_and_the_previous_version(w):
    """«Принято» — после проверок цели долгой задачей (как в 4.2.0), до паузы и установки."""
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: bool(w.scene.acks())), "сервер не узнал, что команда принята"
    assert w.scene.acks() == [(UPD_ID, "accepted", "")], "сервер не узнал, что команда принята"
    got = w.p.api.state()
    assert got.state in ("checking", "accepted", "applying")
    assert (bare(got.target), bare(got.prev), got.cause, got.why) == (TARGET_V, STAND, "fleet", "")


def test_the_ack_names_the_installed_version(w):
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: bool(w.scene.ack_bodies()))
    assert w.scene.ack_bodies()[-1]["version"] == STAND


def test_the_same_command_again_gets_the_current_answer_and_no_second_install(w):
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: bool(w.scene.applies()))
    w.p.word("upd", upd_word())
    acks = w.scene.acks(UPD_ID)
    assert [a[1] for a in acks] == ["accepted", "accepted"], f"повтор той же команды без текущего ответа: {acks}"
    w.p.halt()
    assert len(w.scene.applies()) == 1, "повтор той же команды поставил вторую установку"


def test_another_command_in_the_middle_is_refused_busy_and_the_first_goes_on(w):
    w.p.word("upd", upd_word())
    w.p.word("upd", upd_word(UPD_ID2, "v" + TARGET_V))
    assert w.scene.acks(UPD_ID2) == [(UPD_ID2, "refused", "busy")]
    assert bare(w.p.api.state().target) == TARGET_V and w.p.api.state().state != "refused"
    assert w.p.until(lambda: bool(w.scene.applies()))
    assert len(w.scene.applies()) == 1


def test_a_change_of_link_keys_in_flight_refuses_the_command(w):
    w.scene.rk_busy = True
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: bool(w.scene.acks())), "занятый сменой ключей шлюз ждали без конца"
    assert w.scene.acks() == [(UPD_ID, "refused", "busy")]
    assert w.scene.applies() == []


def test_an_older_target_is_refused_and_nothing_is_touched(w):
    """В 5.x понижения командой обновления нет: назад — откат набора или `awg-bot rollback` на шлюзе."""
    w.scene.gate = Gate(why="older", need=STAND)
    w.p.word("upd", upd_word(target="v5.0.0"))
    assert w.p.until(lambda: bool(w.scene.acks()))
    assert w.scene.acks() == [(UPD_ID, "refused", "older")]
    got = w.p.api.state()
    assert (got.state, got.why) == ("refused", "older")
    w.p.run()
    w.p.halt()
    assert w.scene.applies() == [], "команда понизила шлюз"


def test_a_target_of_another_line_is_refused(w):
    w.scene.gate = Gate(why="line", need="6.0.0")
    w.p.word("upd", upd_word(target="v6.0.0"))
    assert w.p.until(lambda: bool(w.scene.acks()))
    assert w.scene.acks() == [(UPD_ID, "refused", "line")]
    w.p.run()
    w.p.halt()
    assert w.scene.applies() == []


def test_the_gate_is_asked_about_the_target_of_the_command(w):
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: bool(w.scene.acks()))
    asked = [bare(str(c["target"])) for c in w.scene.updates.calls_of("gate")]
    assert asked and set(asked) == {TARGET_V}, f"условия цели сверены не для цели команды: {asked}"
