"""Сторона лидера кворума: состав и два ансамбля счёта, запись на диск раньше слова, слова канала пары, раздел `st`,
ничья, чтения мимо замка входов."""
from __future__ import annotations

import threading

from awgbot.agent.traffic.model import Live
from awgbot.agent.wire.quorum.words import QMemOk

from ._make import ME, PEER, T, TIE, make

TIE_OVER = "evt_reserveQuorum_tie_over"


def test_a_proposal_is_on_disk_before_the_word_about_it(tmp_path):
    """Цена ошибки: вторая сторона подтвердила состав, которого у лидера после пропажи питания нет."""
    rig = make(tmp_path).lead()
    assert rig.disk == [tuple(rig.rules()[:rig.rules().index("T01") + 1])], "первое предложение"
    assert rig.rules().index("T53") > rig.rules().index("T01")
    rig.gateways(1, 2, 3)
    said = len(rig.session.calls_of("st_changed"))
    rig.side.tick()
    rules = rig.rules()
    assert len(rig.disk) == 2 and rig.disk[1][-1] == "T02" and rig.disk[1].count("T53") == 1
    assert rules.count("T53") == 2 and rules.index("T02") < len(rules) - 1 - rules[::-1].index("T53")
    assert len(rig.session.calls_of("st_changed")) == said + 1


def test_a_proposal_above_the_peers_number_is_on_disk_before_its_word(tmp_path):
    rig = make(tmp_path).lead()
    said = len(rig.session.calls_of("st_changed"))
    assert rig.side.word_in(QMemOk("a", 7))
    assert rig.rules()[-1] == "T04b" and rig.disk[-1][-1] == "T04b" and len(rig.disk) == 2
    assert rig.data().mine.g == 8 and rig.side.pending()
    assert len(rig.session.calls_of("st_changed")) == said + 1
    rig.side.tick()
    assert "T53" in rig.rules()[rig.rules().index("T04b"):]


def test_the_word_waits_until_the_proposal_is_on_disk(tmp_path):
    """Цена ошибки: диск отказал, а слово о предложении ушло следующим тактом — уже без записи."""
    rig = make(tmp_path).lead()
    rig.gateways(1, 2, 3)
    rig.disk_fail = True
    rig.side.tick()
    rig.side.tick()
    assert rig.rules().count("T02") == 1 and rig.rules().count("T53") == 1 and len(rig.disk) == 1
    rig.disk_fail = False
    rig.side.tick()
    assert rig.rules().count("T53") == 2 and len(rig.disk) == 2 and rig.disk[1].count("T53") == 1


def test_two_ensembles_count_from_the_proposal_to_its_confirmation(tmp_path):
    """Цена ошибки: новый состав решает судьбу лидера до того, как вторая сторона о нём узнала, — либо не решает."""
    rig = make(tmp_path).lead()
    assert rig.see("a3") == [None], "узла нет ни в одном ансамбле"
    rig.gateways(1, 2, 3, 4, 5, 6)
    rig.side.tick()
    assert rig.side.pending() and rig.side.st_part().g == 1
    reply = rig.see("a3")[0]
    assert reply is not None and (reply.g, reply.v) == (1, 3), "счёт ответа — действующего ансамбля"
    for _ in range(8):
        if rig.state() == "fenced":
            break
        rig.see("b", "a1", "a2")                     # все три «да» действующего — и только три из семи предложенного
        rig.side.tick()
        rig.shift(10)
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_quorum")]
    assert rig.side.word_in(QMemOk("a", 2))
    assert not rig.side.pending() and rig.side.st_part().g == 2
    reply = rig.see("b")[0]
    assert (reply.g, reply.v) == (2, 7), "после подтверждения ансамбль один"


def test_a_word_about_the_other_line_is_not_taken(tmp_path):
    rig = make(tmp_path)
    rig.side.tick()
    rules, said = rig.rules(), len(rig.session.calls_of("st_changed"))
    assert rig.side.word_in(QMemOk("b", 1)) is False
    assert rig.rules() == rules and rig.side.st_part().g == 0
    assert len(rig.session.calls_of("st_changed")) == said


def test_confirmation_of_my_generation_puts_the_members_into_the_status(tmp_path):
    rig = make(tmp_path)
    rig.poly()
    rig.side.tick()
    part = rig.side.st_part()
    assert (part.l, part.g, part.members, part.active) == ("a", 0, (), False) and part.why == ("not_acked",)
    assert rig.side.word_in(QMemOk("a", 9)) is True, "слово о моей линии принято, хоть и не того поколения"
    assert rig.side.word_in(QMemOk("a", rig.data().mine.g)) is True
    part = rig.side.st_part()
    assert (part.g, part.members, part.active, part.why) == (rig.data().mine.g, ("a", "b", "a1", "a2"), True, ())
    assert (part.port, part.tm) == (T.port, T.digits())


def test_status_part_is_none_without_a_pair_and_reasons_go_by_code(tmp_path):
    rig = make(tmp_path, paired=False)
    assert rig.side.st_part() is None and rig.side.tally() is None and rig.side.views() == {}
    assert rig.side.wait_s() is None and not rig.side.pending()
    rig.pair()
    rig.gateways(1, 60)
    rig.poly(ok=False)
    rig.side.tick()
    part = rig.side.st_part()
    assert part.why == ("not_acked", "keys", "slot:60") and not part.active
    assert [o.code for o in rig.side.off()] == ["not_acked", "keys", "slot"]


def test_a_tie_is_told_with_both_camps_and_the_responder_note(tmp_path):
    """Цена ошибки: администратор узнаёт о ничьей без того, кто видит сервер и идёт ли через него трафик."""
    rig = make(tmp_path, gateways=(1,)).lead()
    at = rig.clock.moment()
    for _ in range(T.tie_s // 10 + 2):
        rig.see("b")
        rig.see("a1", w="uns")
        rig.side.tick()
        rig.shift(10)
    said = rig.told(TIE)
    assert len(said) == 1 and said[0].variant == "leader"
    f = said[0].fields
    assert (f["see"], f["no"], f["me"], f["peer"], f["since"]) == (["b"], ["a1"], ME, PEER, at)
    assert (f["online"], f["flow"]) == (2, True) and f["info_at"]
    assert rig.state() == "tie" and not rig.roles
    tally = rig.side.tally()
    assert (tally.yes, tally.no, tally.silent) == (("b",), ("a1",), ())
    assert rig.side.views() == {"b": "see", "a1": "uns"}


def test_a_told_tie_ended_by_the_move_is_closed_by_the_first_tick_away(tmp_path):
    """Цена ошибки: ничья, кончившаяся переездом, висит сказанной — события отъезда без машины лидера нет."""
    rig = make(tmp_path, gateways=(1,)).lead()
    for _ in range(T.tie_s // 10 + 2):
        rig.see("b")
        rig.see("a1", w="uns")
        rig.side.tick()
        rig.shift(10)
    assert rig.state() == "tie"
    rig.put("out", state="away")
    rig.nets = ("192.0.2.0/24",)                     # кворум выключен: машины лидера нет
    rig.side.tick()
    assert rig.side.tally() is None
    over = rig.told(TIE_OVER)
    assert len(over) == 1 and over[0].variant == "moved"
    assert (over[0].fields["yes"], over[0].fields["voters"]) == (1, 2)
    rig.side.tick()
    assert len(rig.told(TIE_OVER)) == 1


def test_a_refused_responder_note_keeps_the_previous_one(tmp_path):
    rig = make(tmp_path).lead()
    first = rig.see("b")[0].i
    assert (first.hs, first.flow) == (2, True)
    rig.traffic.reset("live").raises("live", RuntimeError("DUMMY"))
    rig.shift(31)
    assert rig.see("b")[0].i == first
    rig.traffic.reset("live").answer("live", Live(online=5, flowing=False))
    rig.shift(5)
    assert rig.see("b")[0].i == first, "свежая справка — не чаще срока"
    rig.shift(30)
    assert rig.see("b")[0].i.hs == 5


def test_reads_do_not_wait_for_the_input_lock(tmp_path):
    """Цена ошибки: чтение из чужой транзакции ждёт вход, а вход ждёт замка записи базы — оба стоят."""
    rig = make(tmp_path).lead()
    entered, gate = threading.Event(), threading.Event()

    def slow() -> Live:
        entered.set()
        gate.wait(20)
        return Live(online=1, flowing=False)

    rig.traffic.reset("live").answer_with("live", slow)
    rig.shift(31)
    ticking = threading.Thread(target=rig.side.tick)
    ticking.start()
    try:
        assert entered.wait(10), "вход не дошёл до справки ответчика"
        got: list[object] = []

        def read() -> None:
            got.extend([rig.side.st_part(), rig.side.off(), rig.side.pending(), rig.side.tally(), rig.side.views(),
                        rig.side.wait_s()])

        reading = threading.Thread(target=read)
        reading.start()
        reading.join(10)
        assert not reading.is_alive() and len(got) == 6, "чтение ждёт замка входов"
        assert ticking.is_alive()
    finally:
        gate.set()
        ticking.join(10)
    assert not ticking.is_alive()


def test_status_names_no_more_than_eight_reasons(tmp_path):
    rig = make(tmp_path).up()
    rig.nets = tuple(f"192.0.{n}.0/24" for n in range(12))
    assert len(rig.side.off()) == 12 and len(rig.side.st_part().why) == 8


def test_a_told_tie_is_not_closed_on_the_way_out(tmp_path):
    """Цена ошибки: ничья закрывается исходом «остались» посреди переезда, который её и кончает."""
    rig = make(tmp_path, gateways=(1,)).lead()
    for _ in range(T.tie_s // 10 + 2):
        rig.see("b")
        rig.see("a1", w="uns")
        rig.side.tick()
        rig.shift(10)
    assert rig.state() == "tie"
    for step in ("pointing", "handing", "confirming"):
        rig.put("out", state=step)
        rig.shift(T.tie_clear_s + 10)
        rig.side.tick()
    assert rig.state() == "tie" and rig.data().tie.over is None and not rig.told(TIE_OVER)
