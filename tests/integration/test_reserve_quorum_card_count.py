"""Карточка резерва, блок голосов за этот сервер: «видят N из M» — из того же снимка взглядов, что
перечень голосующих под ним (awgbot/agent/reserve/quorum/screen.py `reserve_quorum_card`).

Счёт правила лидера (`reserve_quorum_count()["y"]`) не засчитывает «вижу» под обязательством, пробу
на границе окна «да» и берёт пробы отдельным проходом; перечень называет такие взгляды «видит».
Карточка считает свой счёт из строк перечня — тем словом, которое скажет строка (`_sees` слоя бота).

Цена ошибки: «видят 1 из 2» над двумя «видит» — администратор не понимает, кому верить, в самый
момент, когда решается переезд; счёт карточки, ставший счётом решений, — переезд по словам экрана.
"""
from __future__ import annotations

import itertools

import pytest

from awgbot.bot.texts.reserve.section import votes
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_quorum_common as qc
from tests.integration import test_reserve_quorum_votes as _votes

pytestmark = pytest.mark.integration
rsv = rc.rsv
quo = qc.quo
lead = _votes.lead
_ask = _votes._ask

NODES = ("b", "a1", "a2")
WORDS = (None, "see", "held", "sus", "uns", "new")


def _send(svc, views: dict[str, tuple[str | None, float]]) -> None:
    """Пробы по возрасту: сначала старшие, часы — вперёд до следующей пачки, последняя — «сейчас»."""
    ages = sorted({a for w, a in views.values() if w is not None}, reverse=True)
    for i, age in enumerate(ages):
        for node, (w, a) in views.items():
            if w is not None and a == age:
                _ask(svc, node, w=w)
        svc.clock.t += age - (ages[i + 1] if i + 1 < len(ages) else 0.0)


def _rows_see(mine: dict) -> int:
    return sum(1 for vt in mine["voters"] if votes._sees(vt))


def _cases():
    yield from (dict(zip(NODES, ((w, 0.0) for w in ws))) for ws in itertools.product(WORDS, repeat=3))


@pytest.mark.parametrize("views", list(_cases()), ids=lambda v: "-".join(str(w) for w, _a in v.values()))
def test_the_count_is_the_number_of_seeing_rows_for_any_set_of_views(lead, views):
    _send(lead, views)
    mine = lead.reserve_quorum_card()["mine"]
    assert mine["leader_here"], mine
    assert mine.get("y", 0) == _rows_see(mine), mine         # проб не было — счёта нет, «видит» тоже


@pytest.mark.parametrize("extra", [0.5, 1.0, 40.0], ids=["half-a-second-past", "a-second-past", "long-past"])
def test_a_probe_at_the_edge_of_the_yes_window_counts_the_way_its_row_reads(lead, extra):
    window = lead.reserve_quorum_timing().yes_window_s
    _send(lead, {"b": ("see", window + extra), "a1": ("see", 0.0), "a2": ("held", window - 1)})
    mine = lead.reserve_quorum_card()["mine"]
    assert mine["y"] == _rows_see(mine), mine


def test_a_pledged_voter_seen_as_seeing_is_in_the_count_and_the_leader_keeps_its_own(lead):
    """Обязательство («вижу» под ним) строка называет «видит» — счёт карточки тоже; правило лидера
    такой голос в «да» не берёт, и это его счёт, а не экрана."""
    _send(lead, {"b": ("see", 0.0), "a1": ("held", 0.0), "a2": (None, 0.0)})
    mine = lead.reserve_quorum_card()["mine"]
    assert (mine["y"], _rows_see(mine)) == (2, 2), mine
    assert lead.reserve_quorum_count()["y"] == 1, "счёт решений лидера сдвинулся вместе с экраном"
