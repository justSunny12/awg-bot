"""Непереданный хвост из открытия — в итоге возврата у основы (journal/guestj.py: `guest_jrn_release`;
journal/handover.py: `reserve_guest_released_jrn`, `reserve_released_jrn_in`, `_jrn_back_take`).

Гость, уступивший эпоху основе до переноса своего хвоста из открытия, при возврате его не переносит,
и основе этот хвост не уходит. Сколько в нём записей — необязательным полем `unmoved` слова
`released`: гость → бот резерва (локальный канал) → основа (канал пары); основа называет эти правки в
итоге возврата той же строкой, что неприменённые правки гостевого экземпляра. Стороне без новой формы
канала поле не кладётся; число не по форме — как без поля, у резерва и у основы.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: правки гостя пропадают вместе с зоной, а администратор основы о них не узнаёт; поле,
которого прежний выпуск не знает, уходит ему; мусор в поле рвёт сессию пары посреди возврата.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.journal.handover import UNMOVED_MAX, unmoved_count
from awgbot.common import pairid1
from awgbot.domain.notices import reserve_tail as rt
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import JCAPS, checked
from tests.integration._reserve_open_layouts import duo
from tests.integration.test_reserve_guest_open_tail_yield import _opened_with_tail, _yield

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]

PRIOR = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR)    # сервер прежнего выпуска: без id1
BAD = ["3", 3.0, True, False, 0, -2, None, [3], {"n": 3}, UNMOVED_MAX, 2 ** 70]


def _returning(duo, caps) -> None:
    """Основа ведёт возврат и ждёт `released`; резерв отдаёт пользователей; возможности основы у резерва."""
    duo.a.reserve_set_out("returning", kind="dead", gen=7)
    duo.a._out_step("back_req", 300)
    duo.a.reserve_epoch_sync()
    duo.b.rsv_update("rsv_in", state="releasing")
    duo.b.rsv_update("rsv_peer_state", caps=list(caps))


def _unmoved_guest(duo) -> int:
    """Гость уступил эпоху основе, не перенеся хвост из открытия; число его записей."""
    opened = _opened_with_tail(duo, "Гостевая", "Гостевая2")
    _yield(duo, "jstale", opened)
    with duo.as_guest():
        n = len(duo.gdb.jrn_tail_rows(("open",)))
    assert n, "условие: хвост из открытия ждёт"
    return n


def _release(duo) -> dict:
    with duo.as_guest():
        assert duo.g.guest_jrn_drained(), "условие: возврат не ждёт"
        return duo.g.guest_jrn_release()


def _to_primary(duo, rel: dict) -> dict:
    """Бот резерва отдаёт слово гостя основе: тело `released` канала пары."""
    (kind, body), = [(a[0], a[1]) for a in duo.b.reserve_guest_released_jrn(rel)]
    assert kind == "send_released", kind
    return body


def _wire(body: dict) -> dict:
    """Слово `released` так, как его разберёт основа (одна пустая часть — журнал без реплики)."""
    return checked("released", {"gen": int(body["gen"]), "i": 0, "n": 1, "blob": "",
                                **{k: body[k] for k in ("epoch", "last", "unmoved") if k in body}})


def _summary(duo, wire: dict) -> tuple[list, str]:
    """Основа берёт эпоху и заканчивает возврат: строки итога (`lost`) и текст уведомления о возврате."""
    acts = duo.a.reserve_released_jrn_in(wire["epoch"], wire["last"], wire.get("unmoved"))
    assert ("take_tg",) in acts, acts
    lost = list(duo.a.rsv_get("rsv_out")["merge_report"]["lost"])
    eventkit.take(duo.a)
    assert not rm.notices(duo.a.reserve_wiped_in())
    notes = [x for x in rm.said_notes(duo.a) if x.kind == ev.evt_reserveSwitch_returned]
    assert len(notes) == 1 and notes[0].fields["lost"] == lost, notes
    return lost, notes[0].text


def test_the_unmoved_open_tail_goes_to_the_primary_and_into_the_return_summary(duo):
    n = _unmoved_guest(duo)
    _returning(duo, JCAPS)
    rel = _release(duo)
    assert rel.get("unmoved") == n, rel
    body = _to_primary(duo, rel)
    assert body.get("unmoved") == n, body
    wire = _wire(body)
    assert wire["unmoved"] == n, wire
    lost, text = _summary(duo, wire)
    line = rt.jrn_lost(duo.a.reserve_peer_name(), 1, n)
    assert lost.count(line) == 1, lost
    assert line in text
    assert duo.a.rsv_get("rsv_out").get("jrn_unmoved") is None, "число прошлого возврата осталось следующему"


def test_a_repeated_back_req_gets_the_same_number(duo):
    n = _unmoved_guest(duo)
    _returning(duo, JCAPS)
    first = _to_primary(duo, _release(duo))
    again = [a[1] for a in duo.b.reserve_back_req_in() if a[0] == "send_released"]
    assert again == [first] and first.get("unmoved") == n, (first, again)


def test_without_an_unmoved_tail_there_is_no_field_and_the_summary_is_as_before(duo):
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    rm.go_away(duo.a)
    _returning(duo, JCAPS)
    rel = _release(duo)
    assert "unmoved" not in rel, rel
    body = _to_primary(duo, rel)
    assert "unmoved" not in body and "unmoved" not in _wire(body), body
    lost, _text = _summary(duo, _wire(body))
    assert lost == [], lost
    assert "jrn_unmoved" not in duo.a.rsv_get("rsv_out")


def test_a_number_left_by_a_broken_return_does_not_reach_the_next_summary(duo):
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    rm.go_away(duo.a)
    _returning(duo, JCAPS)
    duo.a.rsv_update("rsv_out", jrn_unmoved=5)                     # от прежнего возврата, сорвавшегося до эпохи
    lost, _text = _summary(duo, _wire(_to_primary(duo, _release(duo))))
    assert lost == [], lost


@pytest.mark.parametrize("caps", [PRIOR, []], ids=["prior", "not_named"])
def test_a_side_not_speaking_the_new_form_gets_no_field(duo, caps):
    n = _unmoved_guest(duo)
    _returning(duo, caps)
    rel = _release(duo)
    assert rel.get("unmoved") == n, "условие: гость назвал число"
    body = _to_primary(duo, rel)
    assert "unmoved" not in body, body
    again = [a[1] for a in duo.b.reserve_back_req_in() if a[0] == "send_released"]
    assert again and all("unmoved" not in b for b in again), again


@pytest.mark.parametrize("value", BAD, ids=repr)
def test_a_number_not_in_form_from_the_guest_is_as_if_absent(duo, value):
    _unmoved_guest(duo)
    _returning(duo, JCAPS)
    rel = _release(duo)
    body = _to_primary(duo, {**rel, "unmoved": value})
    assert "unmoved" not in body, body


@pytest.mark.parametrize("value", BAD, ids=repr)
def test_a_number_not_in_form_at_the_primary_is_as_if_absent(duo, value):
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=False)
    rm.go_away(duo.a)
    _returning(duo, JCAPS)
    body = _to_primary(duo, _release(duo))
    wire = checked("released", {"gen": int(body["gen"]), "i": 0, "n": 1, "blob": "", "epoch": body["epoch"],
                                "last": body["last"], "unmoved": value})
    assert wire["unmoved"] is value, "словарь канала пропускает поле любым — форму судит приём"
    lost, _text = _summary(duo, wire)
    assert lost == [], lost
    assert "jrn_unmoved" not in duo.a.rsv_get("rsv_out")


@pytest.mark.parametrize("value,want", [(1, 1), (7, 7), (UNMOVED_MAX - 1, UNMOVED_MAX - 1)] + [(v, 0) for v in BAD],
                         ids=repr)
def test_the_form_of_the_number(value, want):
    assert unmoved_count(value) == want
