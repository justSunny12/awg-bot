"""Лидер кворума гостя: снимки сборщика фактов, цифры слова в сроках, вооружение машины клона напрямую."""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.quorum.model import Members, Timing
from awgbot.agent.reserve.quorum.guest_facts import GuestReader, GuestSet
from awgbot.agent.reserve.quorum.lead_machine import LeadMachine
from awgbot.agent.wire.quorum.members import MembersForm

from ._make import FENCED, MEMBERS, T, make

OWN = replace(T.digits(), down_seconds=40)


def _clone(rig) -> tuple[LeadMachine, GuestReader]:
    reader = GuestReader(rig.engine)
    reader.put(GuestSet("a", MEMBERS, Timing()))
    return LeadMachine(clone=True), reader


def test_the_snapshot_without_a_set_names_no_line(tmp_path):
    """Цена ошибки: гость без состава выглядит для машины и правил как сторона с линией."""
    rig = make(tmp_path)
    reader = GuestReader(rig.engine)
    core, facts = reader.core(), reader.facts()
    assert (core.paired, core.side, core.members, core.timing) == (False, None, None, Timing())
    assert (facts.paired, facts.side, facts.members, facts.acked) == (False, None, None, False)
    assert facts.guest and facts.waiting and (facts.me, facts.peer) == ("", "")


def test_the_snapshot_with_a_set_carries_it_to_the_machine_and_to_the_rules(tmp_path):
    """Цена ошибки: состав и цифры хозяина до машины лидера либо до правил таблицы не доходят."""
    rig = make(tmp_path)
    own = Timing.of(OWN, 8791)
    reader = GuestReader(rig.engine)
    reader.put(GuestSet("a", MEMBERS, own))
    core, facts = reader.core(), reader.facts()
    form = MembersForm("a", 1, MEMBERS)
    assert core.paired and core.side == "a" and core.d.active == form and core.d.mine is None
    assert core.members == Members(form) and core.timing == own and core.leader and not core.q2
    assert (facts.paired, facts.side, facts.members, facts.acked) == (False, "a", Members(form), True)
    assert facts.guest and not facts.waiting and facts.timing == own and facts.leader and not facts.q2
    assert (facts.me, facts.peer) == ("a", "b"), "швы имён не названы — буквы линий"


def test_the_loss_term_is_counted_by_the_digits_of_the_word(tmp_path):
    """Цена ошибки: гость лишается записи по своим цифрам, а линия ждёт по цифрам хозяина."""
    rig = make(tmp_path, epoch=0).word(timing=OWN)
    rig.see("a", "a1")
    rig.side.tick()
    rig.shift(T.yes_window_s)
    rig.side.due()
    assert rig.side.wait_s() == 40
    rig.shift(39)
    rig.side.due()
    assert rig.state() == "leading"
    rig.shift(1)
    rig.side.due()
    assert rig.state() == "fenced"


def test_the_start_fence_is_told_by_the_digits_of_the_word(tmp_path):
    """Цена ошибки: о затянувшемся ограждении старта сказано по цифрам умолчания, а не по цифрам линии."""
    rig = make(tmp_path, epoch=0).word(timing=OWN)
    rig.see("a", "a1", w="uns")
    rig.shift(39)
    rig.side.tick()
    assert "T27" not in rig.rules()
    rig.shift(1)
    rig.side.tick()
    assert rig.rules()[-1] == "T27"


def test_a_silent_name_seam_gives_the_line_letter(tmp_path):
    """Цена ошибки: шов имени ответил пусто — событие уходит без обязательного имени сервера."""
    rig = make(tmp_path, epoch=0).word()
    rig.me = ""
    rig.see("a", "a1", w="uns")
    rig.shift(max(T.down_s, T.yes_window_s))
    rig.side.tick()
    (said,) = rig.told(FENCED)
    assert said.fields["server"] == "a"


def test_arming_keeps_the_start_fence_of_a_new_machine(tmp_path):
    """Цена ошибки: вооружённый гость с новой машиной называет себя пишущим лидером без единого голоса."""
    rig = make(tmp_path, start=False)
    machine, reader = _clone(rig)
    now = rig.clock.monotonic()
    machine.sync(reader.core(), now)
    machine.arm(True, now)
    body = machine.body(reader.core(), now, None)
    assert machine.role() == "fenced"
    assert body is not None and body.fresh and body.fenced and body.starting


def test_disarming_opens_the_machine_and_ends_its_start(tmp_path):
    """Цена ошибки: гостю, державшему эпоху по решению, первым тактом ставится ограждение старта."""
    rig = make(tmp_path, start=False)
    machine, reader = _clone(rig)
    now = rig.clock.monotonic()
    machine.sync(reader.core(), now)
    machine.arm(False, now)
    body = machine.body(reader.core(), now, None)
    assert machine.role() == "lead" and machine.deadline(now) is None
    assert body is not None and not body.fresh and not body.fenced and not body.starting


def test_no_loss_term_runs_from_the_unarmed_time(tmp_path):
    """Цена ошибки: срок лишения, заведённый пока гость был без вооружения, отнимает запись в момент вооружения."""
    rig = make(tmp_path, start=False)
    machine, reader = _clone(rig)
    now = rig.clock.monotonic()
    machine.sync(reader.core(), now)
    machine.arm(False, now)
    later = now + T.down_s
    machine.arm(True, later)
    body = machine.body(reader.core(), later, None)
    assert body is not None and body.step == "hold" and not body.fenced
    assert machine.deadline(later) == later + T.down_s, "срок лишения идёт от вооружения"


def test_disarming_under_a_journal_without_the_write_right_keeps_the_fence(tmp_path):
    """Цена ошибки: гость, у которого журнал права записи не даёт, отвечает линии как пишущий лидер."""
    rig = make(tmp_path, holder="peer", role="following", start=False)
    machine, reader = _clone(rig)
    now = rig.clock.monotonic()
    machine.sync(reader.core(), now)
    machine.arm(False, now)
    assert machine.role() == "fenced"
