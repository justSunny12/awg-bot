"""Администратор второго сервера описателем, пока решения этой базы пишет гость на резерве.

Роль и привязки — строки участника, решения держателя эпохи; основа в следовании их не
пишет (и приём `st` не падает). Вернулась эпоха — тот же `st` меняет привязки, «сменился»
— один раз.

Цена ошибки: запись мимо журнала под номером, который гость отдаст новому человеку, —
этот человек становится администратором второго сервера; отказ записи посреди приёма
`st` — сессия пары рвётся на каждом слове.
"""
from __future__ import annotations

import pytest

from awgbot.common import idwire
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration import test_reserve_jrn_follow_pair as fp

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
duo = fp.duo


def _subjects(svc) -> list[str]:
    got = svc.agent.identity.peer_admin()
    return [] if got is None else [b.subject for b in got.bindings if b.provider == "telegram"]


def _changed(svc) -> list:
    """«Сменился администратор», выпущенное с прошлого вызова (очередь забирается целиком)."""
    return [e for e in eventkit.take(svc) if e.kind == ev.evt_reservePair_admin_changed]


def test_a_changed_descriptor_waits_for_the_epoch_and_then_rebinds_once(duo):
    fp._ivan(duo)
    fp._away(duo)
    assert duo.a.reserve_following(), "условие теста: основа следует"
    new = rc.desc(7801, 7802)
    eventkit.take(duo.a)
    duo.st_b(admin=new)
    assert _subjects(duo.a) == [str(rc.PEER_ADMIN)] and not _changed(duo.a)
    assert duo.a.rsv_get("rsv_peer_admin").get("print") != idwire.descriptor_print(new)
    duo.a.db.jrn_pass(holder="self", role="holder", why="тест: эпоха вернулась")
    duo.st_b(admin=new)
    assert _subjects(duo.a) == ["7801", "7802"] and duo.a.reserve_is_peer_admin(7802)
    told = _changed(duo.a)
    assert len(told) == 1, told
    duo.st_b(admin=new)
    assert not _changed(duo.a)
