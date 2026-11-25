"""Лидер кворума гостя «без вооружения»: эпоха по решению до первого большинства «да»; машина клона."""
from __future__ import annotations

from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.quorum.guest_facts import GuestReader, GuestSet
from awgbot.agent.reserve.quorum.lead_machine import LeadMachine
from awgbot.agent.reserve.quorum.model import Armed
from awgbot.agent.wire.quorum.probe import Probe

from ._make import MEMBERS, T, make

LOSS = T.yes_window_s + T.down_s


def _roles(replies) -> list[str]:
    return [r.r for r in replies if r is not None]


def test_a_set_does_not_fence_the_unarmed_guest(tmp_path):
    """Цена ошибки: состав от хозяина отнимает право записи у гостя, которому его дал переезд."""
    rig = make(tmp_path).word()
    rig.side.tick()
    assert rig.rules() == [] and rig.roles == [] and rig.data().fenced is None and rig.state() == "off"


def test_silence_does_not_fence_the_unarmed_guest(tmp_path):
    """Цена ошибки: гость сразу после аварийного переезда лишается записи, потому что линия ещё не дошла до него."""
    rig = make(tmp_path).word()
    rig.side.tick()
    rig.shift(LOSS + 1)
    rig.side.due()
    rig.side.tick()
    assert "T28" not in rig.rules() and rig.roles == [] and rig.data().fenced is None


def test_the_first_majority_arms_the_guest(tmp_path):
    """Цена ошибки: гость остаётся вне правила лидера навсегда и пишет рядом с вернувшейся основой."""
    rig = make(tmp_path).word()
    assert _roles(rig.see("a", "a1")) == ["lead", "lead"]
    at = rig.clock.moment()
    rig.side.tick()
    assert rig.rules() == ["T20"] and rig.data().armed == Armed(e=1, at=at) and rig.roles == []


def test_after_the_mark_silence_fences(tmp_path):
    """Цена ошибки: отметка стоит, а лишение кворума так и не действует."""
    rig = make(tmp_path).lead()
    assert rig.data().armed is not None
    rig.lose()
    assert rig.rules()[-1] == "T28" and rig.roles == [("fenced", "fence_quorum")]


def test_a_majority_gone_before_the_tick_leaves_no_mark(tmp_path):
    """Цена ошибки: гость вооружается по голосам, которых к такту уже нет, и тут же лишается записи."""
    rig = make(tmp_path).word()
    rig.see("a", "a1")
    rig.shift(T.yes_window_s + 1)
    rig.side.tick()
    assert rig.data().armed is None and rig.rules() == []


def test_a_new_epoch_by_decision_drops_the_old_mark(tmp_path):
    """Цена ошибки: отметка прежней эпохи вооружает новую, и гость лишается записи без единого голоса под ней."""
    rig = make(tmp_path).lead()
    rig.shift(T.yes_window_s)
    rig.journal(epoch=2)
    rig.side.tick()
    assert rig.rules()[-1] == "T13" and rig.data().armed is None
    rig.shift(LOSS + 1)
    rig.side.due()
    rig.side.tick()
    assert "T28" not in rig.rules() and rig.roles == []


def test_a_new_epoch_with_its_own_majority_is_marked_at_once(tmp_path):
    """Цена ошибки: большинство под новой эпохой теряется за снятием прежней отметки."""
    rig = make(tmp_path).lead()
    rig.journal(epoch=2)
    rig.word()
    assert _roles(rig.see("a", "a1")) == ["lead", "lead"]
    at = rig.clock.moment()
    rig.side.tick()
    assert rig.data().armed == Armed(e=2, at=at) and "T13" not in rig.rules()


def test_a_journal_handed_to_the_guest_opens_the_machine(tmp_path):
    """Цена ошибки: гость, получивший журнал, отвечает голосующим «огорожен», и линия считает его потерянным."""
    rig = make(tmp_path, holder="peer", role="following").word()
    assert _roles(rig.see("a", "a1")) == ["fenced", "fenced"]
    rig.journal(holder="self", role="holder", epoch=2)
    rig.side.tick()
    assert _roles(rig.see("a", "a1")) == ["lead", "lead"]
    rig.shift(LOSS + 1)
    rig.side.tick()
    assert "T26" not in rig.rules() and "T28" not in rig.rules() and rig.roles == []


def test_a_journal_taken_from_the_unarmed_guest_fences_the_machine(tmp_path):
    """Цена ошибки: гость без права записи отвечает голосующим как лидер."""
    rig = make(tmp_path).word()
    assert _roles(rig.see("a")) == ["lead"]
    rig.journal(holder="peer", role="following")
    rig.side.tick()
    assert _roles(rig.see("a", "a1")) == ["fenced", "fenced"]


def test_a_fenced_journal_keeps_the_unarmed_machine_fenced(tmp_path):
    """Цена ошибки: при ограждённом журнале гость называет себя пишущим лидером."""
    rig = make(tmp_path, role="fenced", start=False).word()
    assert _roles(rig.see("a", "a1")) == ["fenced", "fenced"]


def test_the_clone_machine_counts_the_line_server_and_not_its_host(tmp_path):
    """Цена ошибки: о клоне голосует узел, у которого он живёт, а сервер линии из счёта выпадает."""
    rig = make(tmp_path)
    reader = GuestReader(rig.engine)
    reader.put(GuestSet("a", MEMBERS, Timing()))
    core, now = reader.core(), rig.clock.monotonic()
    host, line = Probe("a", 1, "b", 1, "see", 1), Probe("a", 1, "a", 1, "see", 1)
    clone = LeadMachine(clone=True)
    clone.sync(core, now)
    assert clone.probe_in(host, now) == "ignore" and clone.probe_in(line, now) == "count"
    server = LeadMachine()
    server.sync(core, now)
    assert server.probe_in(host, now) == "count" and server.probe_in(line, now) == "ignore"


def test_arming_without_a_machine_does_nothing(tmp_path):
    """Цена ошибки: сверка гостя без состава падает на машине, которой нет."""
    rig = make(tmp_path)
    machine = LeadMachine(clone=True)
    machine.arm(False, 0.0)
    machine.sync(GuestReader(rig.engine).core(), rig.clock.monotonic())
    machine.arm(False, rig.clock.monotonic())
    machine.arm(True, rig.clock.monotonic())
    assert not machine.has() and machine.role() is None
