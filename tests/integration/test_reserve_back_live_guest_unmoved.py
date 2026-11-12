"""`back` основы при живом госте, не перенёсшем хвост из открытия (inbound_back `_back_after_released`;
journal/handover `reserve_guest_released_jrn`).

Гость, остановленный `back` основы дома, говорит `released{unmoved: N}`. Снятие зоны идёт тем же путём, что
обычный back, а `released` основе, которая дома, по-прежнему не идёт — кроме несущего число: стороне новой
формы канала он уходит первым, до `relay` и `wiped` (основа кладёт число в отметку С9). Стороне прежнего
выпуска и без числа — как прежде.

Окружение — `host` из test_reserve_hosting (зона и процессы подставные).

Цена ошибки: число непереданных правок гостя пропадает на резерве, и администратор основы о них не узнаёт;
или основа прежнего выпуска получает слово, которого не ждёт.
"""
from __future__ import annotations

import pytest

from awgbot.common import pairid1
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import JCAPS
from tests.integration.test_reserve_hosting import PEER_IP, _serving, host, sent

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
host = host

PRIOR = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR)


def _stopped(host, caps) -> None:
    """Резерв обслуживает основу, гость назвал эпоху; `back` основы — гостю `stop`."""
    _serving(host)
    host.svc.rsv_update("rsv_peer_state", caps=list(caps))
    host.svc.reserve_guest_jrn_seen({"e": 1, "fork": 0, "last": 3})
    assert host.svc.reserve_back_in() == [("guest", "stop", {})]


def _released(host, **extra) -> list[tuple]:
    return host.svc.reserve_guest_released_jrn({"line": host.svc.reserve_keep_line(), "epoch": 1, "last": 3, **extra})


def test_the_number_goes_to_the_primary_first_and_the_zone_comes_down_as_before(host):
    _stopped(host, JCAPS)
    acts = _released(host, unmoved=8)
    assert acts[0][0] == "send_released" and acts[0][1].get("unmoved") == 8, acts
    assert [a for a in acts if a[0] == "send_released"] == [acts[0]], acts
    assert sent(acts) == ["relay", "wiped"], acts
    assert host.zone.calls == [("relay", f"{PEER_IP}:45871"), ("wipe",)]
    assert host.svc.reserve_in() == "relay" and not host.svc.rsv_get("rsv_in").get("back_pending")


def test_a_primary_of_the_prior_release_gets_no_released_as_before(host):
    _stopped(host, PRIOR)
    acts = _released(host, unmoved=8)
    assert not [a for a in acts if a[0] == "send_released"], acts
    assert sent(acts) == ["relay", "wiped"], acts


@pytest.mark.parametrize("value", [0, "8", True, None], ids=repr)
def test_without_a_number_in_form_there_is_no_released(host, value):
    _stopped(host, JCAPS)
    acts = _released(host, unmoved=value)
    assert not [a for a in acts if a[0] == "send_released"], acts
    assert sent(acts) == ["relay", "wiped"], acts
