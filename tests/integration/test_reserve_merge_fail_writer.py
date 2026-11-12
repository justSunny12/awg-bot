"""Срыв слияния не оставляет двух писателей.

Возврат прежним путём: реплика пришла (гость остановлен), а слияние отказало — пользователи остаются
у резерва, основа снова в отъезде, резерв поднимает гостя снова (по `resume` сразу, у прежнего
выпуска — сам по `away` основы через срок). Признак «гость остановлен» снимается вместе с переходом:
пишет гость, основа следует.

Цена ошибки: до следующего возврата решения пишут обе стороны — задания сроков, напоминаний и
блокировок идут у обоих, правки администратора основы ложатся в её базу, а следующее слияние
накладывает реплику поверх.
"""
from __future__ import annotations

import pytest

from awgbot.domain.services.reserve import compat
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_move import sent
from tests.integration.test_reserve_return import away, merge_world

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["away", "merge_world"]

_START, _FUTURE = "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00"


def _writes(svc) -> bool:
    try:
        svc.db.create_client("Решение основы", 1, _START, _FUTURE, "INV-DUMMY-X")
    except Exception:                                     # noqa: BLE001 — отказ базы при следовании
        return False
    return True


@pytest.mark.parametrize("ret1", [True, False])
def test_after_a_failed_merge_the_resumed_guest_writes_and_the_primary_follows(merge_world, ret1):
    svc = merge_world.svc
    caps = [c for c in compat.CAPS if ret1 or c != "ret1"]   # без ret1 — резерв прежнего выпуска: гостя поднимет сам
    rm.st_in(svc, **{"in": "serving", "caps": caps})
    acts = svc.reserve_released_in(rm.snapshot_blob(svc, k=b"\x02" * 32))   # не тот K — слияние откажет
    out = svc.rsv_get("rsv_out")
    assert svc.reserve_out() == "away" and out.get("merge_error"), acts
    assert ("resume" in sent(acts)) is ret1
    assert not out.get("guest_stopped"), f"отказ слияния оставил «гость остановлен»: {out}"
    rm.st_in(svc, **{"in": "serving", "caps": caps})      # резерв поднял гостя снова
    svc._lv.state = "ok"
    svc.reserve_out_tick()
    svc.reserve_epoch_sync()
    assert svc.reserve_following(), f"гость снова пишет, а основа — держатель: {dict(svc.db.jrn_meta())}"
    assert not _writes(svc), "после срыва слияния решения пишут обе стороны"
