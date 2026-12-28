"""Приём команды обновления (`upd`): ответ «принято», повтор той же команды, другая посреди, ожидание занятого шлюза
(смена ключей линка, установщик, занятость не прочитана) и чем оно кончается, условия цели — только вперёд и в своей
линии.

Цена ошибки: повтор той же команды ставит вторую установку поверх идущей; команда понижает шлюз (в 5.x назад —
только откатом набора); смена ключей линка рвётся установкой — шлюз без связи; сервер не узнаёт, почему шлюз
отказал, и ждёт до срока; неузнанная занятость принята за «свободен» — установка вслепую, или названа «занят» —
сбой службы хоста никто не увидит.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.upd.store import Store
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates.model import Gate
from awgbot.agent.wire.gwchan import kinds, reasons
from awgbot.proto.errors import HostRefusal

from ._make import STAND, TARGET, TARGET_V, UPD_ID, UPD_ID2, bare, upd_word


def _why(w, uid: str = UPD_ID) -> reasons.Reason:
    body = [b for b in w.scene.ack_bodies() if b["id"] == uid][-1]
    return reasons.parse_reason("upd", body["why"])


def _rekey(w, busy_at) -> None:
    """Ответ `gw.rekey.busy()` по номеру опроса (с нуля): `busy_at(i)`."""
    calls = [0]

    def busy() -> bool:
        i, calls[0] = calls[0], calls[0] + 1
        return bool(busy_at(i))
    w.scene.rekey.answer_with("busy", busy)


def test_without_a_command_the_state_is_idle(w):
    assert w.p.api.state().state == "idle"


def test_a_fresh_command_is_accepted_with_its_target_and_the_previous_version(w):
    """«Принято» — после проверок цели долгой задачей (как в 4.2.0), до паузы и установки."""
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: bool(w.scene.acks())), "сервер не узнал, что команда принята"
    assert w.scene.acks() == [(UPD_ID, "accepted", "")], "сервер не узнал, что команда принята"
    got = w.p.api.state()
    assert got.state in ("checking", "accepted", "applying")
    assert (bare(got.target), bare(got.prev), got.why) == (TARGET_V, STAND, "")


@pytest.mark.parametrize("why", kinds.UPD_WHY)
def test_every_command_of_the_dictionary_is_a_step_of_the_run(w, why):
    """Чем бы сервер ни назвал команду, шлюз ведёт её одинаково — как шаг хода набора."""
    w.p.word("upd", upd_word(why=why))
    assert w.p.until(lambda: bool(w.scene.applies()))
    assert w.scene.acks() == [(UPD_ID, "accepted", "")]
    assert Store(w.st.kernel, clock=w.st.base.clock).cmd()["why"] == "fleet"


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
    assert _why(w, UPD_ID2).k == TARGET, "отказ «занят» другой команде не называет цель идущей"
    assert bare(w.p.api.state().target) == TARGET_V and w.p.api.state().state != "refused"
    assert w.p.until(lambda: bool(w.scene.applies()))
    assert len(w.scene.applies()) == 1


def test_a_change_of_link_keys_in_flight_refuses_the_command(w):
    w.scene.rk_busy = True
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: bool(w.scene.acks())), "занятый сменой ключей шлюз ждали без конца"
    assert w.scene.acks() == [(UPD_ID, "refused", "rekey")]
    assert w.scene.applies() == []
    assert w.st.events.kinds() == [], "смена ключей — сервер повторит команду, человеку сказать нечего"


def test_a_busy_installer_for_the_whole_term_refuses_busy_without_a_target(w):
    w.scene.busy = [True] * 1000
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: any(a[1] != "accepted" for a in w.scene.acks())), "занятый установщик ждали без конца"
    assert w.scene.acks() == [(UPD_ID, "refused", "busy")]
    assert _why(w).k == "", "у занятого установщика цели нет"
    assert (w.p.api.state().state, w.p.api.state().why) == ("refused", "busy")
    assert w.scene.applies() == [] and w.st.events.kinds() == []


def test_an_unreadable_busy_state_for_the_whole_term_is_a_failure_of_the_host_service(w):
    """«Не узнать» ждём как занятость, но по сроку называем правду: служба хоста отказала — с её текстом в ответе серверу."""
    w.scene.busy = [HostRefused(HostRefusal(op="update.state", code="unavailable", why="connect",
                                            detail="DUMMY"))] * 1000                          # type: ignore[arg-type]
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: any(a[1] != "accepted" for a in w.scene.acks())), "неузнанную занятость ждали без конца"
    assert w.scene.acks() == [(UPD_ID, "failed", "host")]
    got = _why(w)
    assert (got.k, got.d) == ("connect", "DUMMY")
    st = w.p.api.state()
    assert (st.state, st.why, st.detail) == ("failed", "host", "DUMMY")
    assert w.st.events.kinds() == []
    assert w.scene.applies() == []


def test_the_refusal_names_the_reason_of_the_last_poll_installer_after_keys(w):
    """Опрос — сначала смена ключей, затем установщик; отказ по сроку — причина последнего опроса."""
    _rekey(w, lambda i: i < 3)
    w.scene.busy = [True] * 1000
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: any(a[1] != "accepted" for a in w.scene.acks()))
    assert w.scene.acks() == [(UPD_ID, "refused", "busy")]


def test_the_refusal_names_the_reason_of_the_last_poll_keys_after_installer(w):
    _rekey(w, lambda i: i >= 3)
    w.scene.busy = [True] * 1000
    w.p.word("upd", upd_word())
    assert w.p.until(lambda: any(a[1] != "accepted" for a in w.scene.acks()))
    assert w.scene.acks() == [(UPD_ID, "refused", "rekey")]
    assert w.scene.updates.calls_of("install"), "установщик не опрошен"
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
