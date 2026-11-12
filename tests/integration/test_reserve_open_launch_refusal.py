"""Отказ запуска процесса открытия на резерве — одинаково на всех путях приёма.

По ключу основы (`go_req`: кнопка или просьба кворума) и по точкам или коду: зона и хранилище гостя
сняты, приём — в покое, автоматический переезд после отказа ждёт короткую паузу (`fail_at`,
FAIL_DAMPER_S), а не интервал между автоматическими переездами: переезда не было. Вход открытия по
точкам или коду (память процесса) не переживает пару.

Цена ошибки: основа по кворуму просит принять её пользователей, служба хоста не запустила процесс, а
через минуты основа умирает совсем — кандидат резерва полчаса отказывает в аварийном открытии,
пользователи без VPN; расшифрованное хранилище гостя остаётся смонтированным после отказа.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.opening import opening
from awgbot.util import timeutil

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration.test_reserve_hosting import host
from tests.integration.test_reserve_record_unknown import POINTS

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["host"]


def _ago(seconds: float) -> str:
    return timeutil.to_iso(timeutil.shift(timeutil.now(), -seconds))


def _refused_go(h, kind: str) -> str:
    h.spawn.popen_error = "DUMMY-refusal"
    why = h.svc.reserve_go_req_in(7, kind)
    assert why and h.svc.reserve_in() == "idle", why
    return why


def _refused_points(h, monkeypatch) -> None:
    svc = h.svc
    monkeypatch.setattr(svc, "_code_block", lambda: "")
    monkeypatch.setattr(svc, "reserve_zone_shell_ensure", lambda: None)
    real = svc.reserve_auto_block
    monkeypatch.setattr(svc, "reserve_auto_block", lambda: "")
    h.spawn.popen_error = "DUMMY-refusal"
    svc.reserve_open_by_points(dict(POINTS), "dead", "q")
    monkeypatch.setattr(svc, "reserve_auto_block", real)
    assert svc.reserve_in() == "idle"


@pytest.mark.parametrize("kind", ["dead", "rf", "button"])
def test_a_refused_launch_by_the_primary_key_leaves_only_the_short_pause(host, monkeypatch, kind):
    svc = host.svc
    _refused_go(host, kind)
    monkeypatch.setattr(svc, "reserve_open_block", lambda **kw: "")
    inn = svc.rsv_get("rsv_in")
    assert inn.get("ended_auto") is False, f"{kind}: несостоявшийся приём записан автоматическим переездом: {inn}"
    assert inn.get("fail_at"), f"{kind}: момента отказа нет — паузы после отказа не будет: {inn}"
    assert svc.reserve_auto_block(), "сразу после отказа — пауза"
    svc.rsv_update("rsv_in", fail_at=_ago(opening.FAIL_DAMPER_S + 5))
    assert svc.reserve_auto_block() == "", f"{kind}: после паузы автоматический переезд всё ещё запрещён"


def test_the_pause_after_a_refused_launch_is_the_same_on_both_paths(host, monkeypatch):
    """Пауза после отказа по ключу основы — та же, что после отказа по точкам."""
    svc = host.svc
    monkeypatch.setattr(svc, "reserve_open_block", lambda **kw: "")
    _refused_points(host, monkeypatch)
    by_points = svc.reserve_auto_block()
    svc.rsv_update("rsv_in", fail_at=None, ended_auto=False)
    _refused_go(host, "dead")
    assert by_points and svc.reserve_auto_block() == by_points


@pytest.mark.parametrize("how", ["go", "points"])
def test_a_refused_launch_takes_the_guest_storage_down(host, monkeypatch, how):
    if how == "go":
        _refused_go(host, "button")
    else:
        _refused_points(host, monkeypatch)
    assert "store" in host.zone.events, "подготовка: хранилище не монтировалось"
    assert "wipe" in host.zone.names(), f"{how}: хранилище гостя смонтировано и не снято: {host.zone.calls}"


def test_the_opening_input_does_not_outlive_the_pair(host):
    """Вход открытия по точкам — в памяти процесса только пока приём; пары нет — такт его снимает."""
    svc = host.svc
    svc.__dict__["_rsvopen_payload"] = {"qpoints": [[1, "ab" * 16]]}
    svc.reserve_set_in("taking")
    svc.db.reserve_peer_delete()
    assert not svc.reserve_paired()
    svc.reserve_in_tick()
    assert "_rsvopen_payload" not in svc.__dict__, "точки ключа кворума пережили удаление пары"
