"""Число «заменено более поздними решениями» и слова спора своего хвоста (journal/tail_notes —
`replaced`; render/reserve/tail — `tail_replaced`, `tail_line`).

- заменено — только правки хвоста, проигравшие более позднему решению держателя (спор по колонке и
  удаление, `won` не хвост); выигравшая хвостом — в «перенесено»; строки уже нет, значение занято,
  отказ базы — своей строкой, без счёта; записи, которых нет в обрезанном при передаче списке, —
  как прежде, заменёнными;
- заголовок: нули не выводятся; «и ещё N» — по всем строкам, а не по числу заменённых;
- свой хвост после переезда (self): ни одна строка не говорит о втором сервере — обе стороны спора
  этот сервер до переезда и после него.

Цена ошибки: администратор видит в сводке больше заменённого, чем во всплывашке, и правку,
легшую поверх, считает пропавшей; строка своего хвоста посылает его искать второй сервер.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent.reserve.journal import tail_notes as tn
from awgbot.domain.notices import reserve_tail as rn
from awgbot.proto import events as ev
from awgbot.render import events as rev
from awgbot.util import timeutil
from tests import eventkit


def rec(kind: str, won: str | None = "holder", **kw) -> dict:
    d = {"kind": kind, "table": "clients", "col": "name", "tail": "A", "kept": "B", **kw}
    if won is not None:
        d["won"] = won
    return d


# ── сколько заменено ────────────────────────────────────────────────────────

@pytest.mark.parametrize("d, n", [
    (rec("column"), 1), (rec("column", won=None), 1), (rec("column", won="tail"), 0),
    (rec("delete"), 1), (rec("delete", won="tail"), 0), (rec(""), 1), (rec("", won="tail"), 0),
    (rec("gone"), 0), (rec("gone", orphan=True), 0), (rec("unique", col="address"), 0), (rec("failed"), 0),
])
def test_only_edits_lost_to_a_later_holder_decision_are_replaced(d, n):
    assert tn.replaced([d]) == n, d


def test_a_cut_list_counts_the_records_it_does_not_carry_as_before():
    rows = [rec("column", won="tail"), rec("gone")]
    assert tn.replaced(rows, total=5) == 3
    assert tn.replaced(rows, total=1) == 0, "число записей меньше списка — остатка нет"


# ── заголовок ───────────────────────────────────────────────────────────────

def _head(text: str) -> str:
    return text.split("\n")[0]


def test_no_replaced_means_no_zero_and_the_head_only_grows_with_a_number():
    zero = _head(rn.tail_replaced("crash", "Beta", 3, ["x"], 1, replaced=0))
    two = _head(rn.tail_replaced("crash", "Beta", 3, ["x"], 1, replaced=2))
    assert two.startswith(zero + ", ") and two.endswith(" 2"), (zero, two)
    assert " 0" not in zero, zero
    bare = _head(rn.tail_replaced("crash", "Beta", 0, ["x"], 1, replaced=0))
    assert bare == "ℹ️ " + rn._tail_subject("crash", "Beta"), bare


def test_without_a_count_the_head_counts_every_record_as_before():
    assert rn.tail_replaced("c9", "Beta", 4, ["x", "y"], 2) == rn.tail_replaced("c9", "Beta", 4, ["x", "y"], 2,
                                                                                 replaced=2)


def test_the_more_line_is_by_the_lines_not_shown_not_by_the_replaced_number():
    lines = [f"строка {n}" for n in range(12)]
    text = rn.tail_replaced("crash", "Beta", 0, lines, 12, replaced=1)
    assert text.count("\n• ") == rn.TAIL_LINES_MAX
    assert text.split("\n")[-1].endswith(f" {12 - rn.TAIL_LINES_MAX}"), text


class _Self:
    bot_username = ""
    guest = False

    def __init__(self, events=None):
        self.agent = SimpleNamespace(events=events)

    def reserve_peer_name(self):
        return "Beta"

    def _tail_names(self):
        return tn._tail_names(self)

    def _tail_line(self, d, variant):
        return f"{d['kind']}-{d.get('won')}"


@pytest.fixture()
def admin(monkeypatch):
    import awgbot.domain.services.reserve.journal.tail_notes  # noqa: F401  — сборка соседей модуля
    from awgbot.common import config
    monkeypatch.setattr(config, "ADMIN_ID", 1, raising=False)


@pytest.mark.parametrize("rows, want", [
    ([rec("column", won="tail")] * 3, 0),
    ([rec("column", won="tail"), rec("column"), rec("gone")], 1),
    ([rec("column"), rec("delete")], 2),
])
def test_the_summary_head_counts_what_replaced_counts(admin, rows, want, tmp_path):
    """Общая таблица случаев: все правки выиграли, смешанно, все проиграли — заголовок сводки
    называет то же число, что отдаётся всплывашке (`replaced`)."""
    assert tn.replaced(rows) == want
    me = _Self(eventkit.queue_at(tmp_path / "ev.db"))
    assert tn._tail_notes(me, "rearm", 1, rows, len(rows)) == []
    (note,) = eventkit.take(me.agent.events)
    assert (note.kind, note.variant, note.fields["replaced"]) == (ev.evt_reserveJournal_tail_replaced, "rearm", want)
    text = rev.find(note.kind, note.variant, note.role).marked(note.fields, timeutil.TZ)
    assert _head(text) == _head(rn.tail_replaced("rearm", "Beta", 1, [], len(rows), replaced=want))


# ── свой хвост после переезда ───────────────────────────────────────────────

_KINDS = [
    {"kind": "column", "table": "clients", "col": "name", "tail": "A", "kept": "B"},
    {"kind": "column", "table": "clients", "col": "name", "tail": "A", "kept": "B", "won": "tail"},
    {"kind": "column", "table": "clients", "col": "kind", "tail": 1, "kept": 2},
    {"kind": "column", "table": "clients", "col": "block_reason", "tail": 1, "kept": 2},
    {"kind": "column", "table": "devices", "col": "private_key", "secret": True},
    {"kind": "column", "table": "claims", "col": "expires_at", "secret": True},
    {"kind": "column", "table": "clients", "col": "participant_id", "tail": 7, "kept": 8},
    {"kind": "unique", "table": "claims", "col": "target_id", "secret": True},
    {"kind": "unique", "table": "devices", "col": "address"},
    {"kind": "unique", "table": "identities", "col": "subject"},
    {"kind": "delete", "table": "devices", "col": "name"},
    {"kind": "delete", "table": "devices", "col": "name", "won": "tail"},
    {"kind": "gone", "table": "clients"},
    {"kind": "failed", "table": "clients"},
]


@pytest.mark.parametrize("d", _KINDS, ids=lambda d: f"{d['kind']}-{d['table']}-{d['col'] if 'col' in d else ''}")
def test_own_tail_lines_do_not_speak_of_a_second_server(d):
    device = "iPad" if d["table"] == "devices" else ""
    line = rn.tail_line(d, "Иван", device, "«Pixel»", "Beta", "self")
    there, here = rn.tail_sides("crash", "Beta")
    assert "Beta" not in line and here not in line and there not in line, line


def test_the_code_line_of_the_own_tail_names_both_sides_of_the_move():
    d = {"kind": "unique", "table": "claims", "col": "target_id", "secret": True}
    line = rn.tail_line(d, "Иван", "", "", "Beta", "self")
    after, _before = rn.tail_sides("self", "Beta")
    assert after in line and line != rn.tail_line(d, "Иван", "", "", "Beta", "crash"), line
