"""Кандидат линии второй стороны через объект протокола: сквозной путь до запуска открытия, перезапуск посреди
решения, хозяин гостя, удаление пары."""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.fsm.views import CandView
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, M_LEN
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import AwgOpt, ProbeParams, QMem, QMemOk, QProbe, QShare, QTakeOk, QView
from tests5.reserve.qbuild._make import PKEYS_KEY, Bench, lines, make, watched
from tests5.reserve.qcand._facts import qf
from tests5.reserve.qcand._facts import word as qkeys_word
from tests5.reserve.qprobe._make import ROW_HOST, key

T = Timing()
GEN = 3


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def ready(b: Bench) -> Bench:
    """Её состав принят словом `qmem` и вступил в силу её словом о кворуме; гостевые каналы её шлюзов живы."""
    form = b.her_form()
    b.live.update({1, 2})
    b.q.word_in(QMem(form.l, form.g, form.members))
    b.she_says(b.her_quo())
    b.q.tick()
    return b


def voting(b: Bench) -> Bench:
    """Свой голосующий о её сервере стоит (её зонд принят), её ключи у меня, её лидер по линку не отвечает."""
    probe = ProbeParams(addr=qaddrs.node_addr("b", "a"), priv=key(1), opts=(AwgOpt("Jc", "4"),), peer_pub=key(2),
                        psk=key(3), allowed=qaddrs.responder_addr("b"), endpoint=f"{ROW_HOST}:443")
    b.q.word_in(QProbe(l="b", g=1, probe=probe))
    b.q.probe_tick()
    b.q.word_in(qkeys_word(poly=GEN, l="b"))
    b.rig.session.reset("alive").answer("alive", False)
    return b


def decided(tmp_path: Any) -> Bench:
    """Решение записано, шлюзам её основы ушло «забираю»."""
    b = voting(ready(make(tmp_path)))
    limit = 4 * (T.down_s + T.up_s + T.hold_s)
    assert b.drive(limit, until=lambda: bool(b.gw("qtake"))), (b.stage(), b.q.peer())
    return b


def confirm(b: Bench) -> None:
    taking = b.rig.engine.view(CandView).taking
    for slot in (1, 2):
        if b.stage() == "confirm":
            b.q.guest_word_in(slot, QTakeOk(l="b", e=taking.e, n=taking.n))


def share(slot: int) -> QShare:
    return QShare(l="b", q_gen=GEN, x=slot + GATEWAY_X0, y=(bytes([0xE0 + slot]) * M_LEN).hex(), qf=qf(GEN))


# ── сквозной путь ────────────────────────────────────────────────────────────
def test_her_composition_is_acknowledged_once_it_is_on_disk(tmp_path, caplog):
    """Цена ошибки: её лидер не получает `qmem_ok` и не включает кворум своей линии."""
    b = ready(make(tmp_path))
    assert b.words(QMemOk) == [QMemOk("b", 1)]
    peer = b.q.peer()
    assert peer is not None and peer.active and peer.voters == 3 and peer.candidate is not None


def test_the_decision_is_on_disk_and_the_own_voter_is_raised_before_the_take_word(tmp_path, caplog):
    """Цена ошибки: «забираю» обгоняет диск — после перезапуска шлюзы держат эпоху решения, о котором сервер не
    помнит."""
    b = decided(tmp_path)
    taking = b.rig.engine.view(CandView).taking
    assert taking is not None and taking.stage == "confirm"
    first = next(i for i, x in enumerate(b.log) if x[0] == "gw" and x[2].KIND == "qtake")
    assert b.at("disk", "confirm") < first, "строка решения на диске раньше первого слова"
    assert b.log[first][4] == taking.e + 1, "свой голосующий поднят до слова"
    assert {slot for slot, _ in b.gw("qtake")} == {1, 2}


def test_confirmed_decision_with_points_opens_the_reception_once(tmp_path, caplog):
    """Цена ошибки: решение собрано, а процесс открытия не запущен — пользователи основы остаются без сервера."""
    b = decided(tmp_path)
    confirm(b)
    assert b.stage() == "points", b.stage()
    for slot in (1, 2):
        b.q.guest_word_in(slot, share(slot))
    assert b.stage() == "opened"
    assert len(b.inputs) == 1 and b.inputs[0][1] == "share" and b.drops == []
    assert len(b.opens) == 1, "событие открытия ушло автомату приёма один раз"
    assert lines(caplog, "guestword_unrouted") == []


def test_a_restart_while_confirming_keeps_the_row(tmp_path, caplog):
    """Цена ошибки: после перезапуска решение забыто, а шлюзы основы уже подняли эпоху по его слову."""
    b = decided(tmp_path)
    before, said = b.rig.engine.view(CandView).taking, len(b.gw("qtake"))
    b.restart()
    assert b.rig.engine.view(CandView).taking == before, "строка решения пережила перезапуск"
    b.q.tick()
    assert len(b.gw("qtake")) - said <= 2, "после перезапуска — не больше одного повтора на шлюз"


def test_a_restart_after_the_launch_does_not_launch_again(tmp_path, caplog):
    """Цена ошибки: перезапуск посреди открытия кладёт второй вход процесса — открытие идёт дважды."""
    b = decided(tmp_path)
    confirm(b)
    for slot in (1, 2):
        b.q.guest_word_in(slot, share(slot))
    assert b.stage() == "opened"
    b.rig.put("in", state="opening")                     # автомат приёма взял событие открытия и ушёл из покоя
    b.restart()
    b.q.tick()
    b.round()
    assert b.stage() == "opened" and len(b.inputs) == 1 and len(b.opens) == 1


# ── хозяин гостя ─────────────────────────────────────────────────────────────
def hosting(b: Bench) -> Bench:
    b.she_says(b.her_quo())
    b.rig.put("in", state="serving")
    return b


def test_the_tick_tells_the_guest_her_composition_and_again_after_its_hello(tmp_path, caplog):
    """Цена ошибки: гостевой экземпляр не знает состава линии основы — её лидер у меня не отвечает голосующим."""
    b = hosting(make(tmp_path))
    b.q.tick()
    b.q.tick()
    assert [(w.l, w.members, w.active) for w in b.guest.words] == [("b", b.her_form().members, True)]
    b.q.guest_hello()
    b.q.tick()
    assert len(b.guest.words) == 2, "после hello гостя состав сказан заново"
    assert b.guest.broken == []


def test_the_guest_count_lives_while_the_reception_runs(tmp_path, caplog):
    """Цена ошибки: экран показывает счёт голосов гостя, которого уже нет."""
    b = hosting(make(tmp_path))
    assert b.q.guest_count() is None
    b.q.tick()
    b.q.guest_qcount(1, 3, 2)
    assert b.q.guest_count() == (1, 3, 2)
    b.rig.put("in", state="idle")
    b.q.tick()
    assert b.q.guest_count() is None


def test_a_failing_guest_seam_is_a_line_and_the_later_steps_still_run(tmp_path, caplog):
    """Цена ошибки: сбой локального канала гостя останавливает такт — кандидат своей линии в отъезде не считает."""
    b = hosting(make(tmp_path))
    b.guest.fail = RuntimeError("DUMMY")
    ran: list[int] = []
    real = b.built.qback.tick

    def tick() -> None:
        ran.append(1)
        real()
    b.built.qback.tick = tick
    b.q.tick()
    assert [x[1] for x in lines(caplog, "tick_failed")] == ["host"] and ran == [1]
    assert "DUMMY" not in caplog.text and b.guest.broken == []


# ── удаление пары ────────────────────────────────────────────────────────────
def test_the_removal_drops_her_keys_in_the_callers_transaction_and_the_memory(tmp_path, caplog):
    """Цена ошибки: новая пара получает ключи линии прежней второй стороны и взгляды её шлюзов."""
    b = ready(make(tmp_path))
    b.q.word_in(qkeys_word(poly=GEN, l="b"))
    b.q.guest_word_in(1, QView(l="b", g=1, w="see", since="", e=1))
    assert b.raw(PKEYS_KEY) is not None
    assert [g.silent for g in b.q.peer().gateways] == [False, True]
    b.base.rolled_back(b.q.unpaired)
    assert b.raw(PKEYS_KEY) is not None, "откат транзакции вызывающего ключ вернул"
    assert [g.silent for g in b.q.peer().gateways] == [True, True], "память забыта и при откате — это безвредно"
    b.base.committed(b.q.unpaired)
    assert b.raw(PKEYS_KEY) is None


def test_after_the_removal_nobody_takes_gateway_words_and_nothing_raises(tmp_path, caplog):
    """Цена ошибки: слово шлюза после удаления пары роняет сессию его канала."""
    b = ready(make(tmp_path))
    b.base.committed(b.q.unpaired)
    b.rig.unpair()
    kind: Any = "qview"
    body: Any = words.encode(QView(l="a", g=1, w="see", since="", e=1, t="r"))
    assert b.q.gw_word(1, Message(kind, body)) == ()
    b.q.guest_word_in(1, QView(l="b", g=1, w="uns", since="", e=1))
    b.q.tick()
    assert lines(caplog, "gwword_unrouted") == [("gwword_unrouted", 1, "qview")]
    assert lines(caplog, "guestword_unrouted") == [("guestword_unrouted", 1, "qview")]
    assert lines(caplog, "gw_port_failed") == [] and lines(caplog, "tick_failed") == []
    assert b.q.peer() is None and b.q.back_seen() is None and b.q.guest_count() is None
