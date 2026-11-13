"""Хвост из открытия не затирается уступкой эпохи и под чужим ограждением (infra/db/jrntail.py — хвост из
открытия под своим состоянием и своими ключами строк; journal/guestj_yield.py, quorum — принятие эпохи
по пробе).

Гость огорожен не ожиданием уступки (кворум без большинства, «вебхук не здесь»), хвост из открытия не
перенесён, а его новое решение заняло номера записей этого хвоста. Уступка по пробе кворума откладывает
свои события в ту же таблицу — записи хвоста из открытия при этом целы: у них своё состояние и свои
ключи строк. Потом каждый хвост переносится своим путём, и все правки доходят по одному разу.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах (tests/integration/_reserve_jrn_duo.py).

Цена ошибки: правки людей на резерве из хвоста из открытия молча заменены записями уступки.
"""
from __future__ import annotations

import pytest

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_open_layouts import duo, names, orphans
from tests.integration.test_reserve_guest_open_tail import _back
from tests.integration.test_reserve_guest_open_tail_clash import _clash
from tests.integration.test_reserve_guest_rearm_numbers import _rearm

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["duo"]


def _rows(duo, state: str) -> list[tuple]:
    with duo.as_guest():
        return [(x.i, x.e, x.t, x.op, x.k, x.c) for x in duo.gdb.jrn_tail_rows((state,))]


@pytest.mark.parametrize("fence", ["quorum", "hook"])
def test_a_yield_under_a_foreign_fence_keeps_both_tails_and_each_lands_once(duo, monkeypatch, fence):
    opened = _clash(duo, monkeypatch)
    with duo.as_guest():
        mine = [(x.i, x.t) for x in duo.gdb.jrn_events_after(int(duo.gdb.jrn_meta()["acked"]), 1000, epoch=opened)]
        if fence == "quorum":
            duo.gdb.jrn_fence(why="DUMMY: кворум без большинства")   # база уже огорожена своим — поверх
            duo.g.__dict__["_quo_fenced"] = True
        else:
            duo.g.guest_webhook_foreign()
        assert duo.gdb.jrn_meta()["role"] == "follower", "условие: гость огорожен"
    before = _rows(duo, "open")
    assert set(i for i, _t in mine) & {r[0] for r in before}, "условие: номера решения совпали с хвостом"
    duo.a.db.jrn_pass(holder="self", role="holder", why="DUMMY: основа взяла эпоху", epoch=opened + 1)
    with duo.as_guest():
        duo.g.reserve_quorum_adopt(opened + 1, "DUMMY-voter")
        assert duo.gdb.jrn_meta()["holder"] == "peer", "условие: гость уступил"
    assert _rows(duo, "open") == before, "запись уступки вытеснила записи хвоста из открытия"
    assert [(r[0], r[2]) for r in _rows(duo, "hold")] == mine, "хвост уступки — не свои события"
    with duo.as_guest():
        duo.g.__dict__.pop("_quo_fenced", None)
        duo.g.guest_webhook_ours()
        duo.b.reserve_guest_ro_in(duo.g.guest_jrn_ro())
    _rearm(duo)
    with duo.as_guest():
        assert duo.gdb.jrn_tail_rows(("wait", "hold", "open")) == [] and duo.g.rsv_get("rsv_tail") == {}
    _back(duo)
    for db in (duo.a.db, duo.gdb):
        got = names(db)
        assert all(got.count(n) == 1 for n in ("Гостевая", "Гостевая2", "Поздняя", "Пётр")), got
        assert orphans(db) == []
