"""«Вернуть без резерва» при записи «вручную»: итог «↩️ Пользователи и бот снова
здесь» говорит о записи по факту последней проверки после переезда (надзор
вебхука читает её у авторитетного сервера). Указывает сюда — «запись на этом
сервере»; указывает не сюда или после переезда не проверена — итог о записи
молчит, а просьба сменить её (с адресом этого сервера) идёт отдельным
уведомлением со звуком. Автоматическая запись — как прежде.

Цена ошибки: «запись на этом сервере», когда она смотрит на второй сервер, —
администратор ничего не меняет, а устройства пользователей идут на резерв, где
их больше никто не обслуживает: VPN не работает, пока через две минуты не придёт
отдельная тревога о записи; просьба без звука внутри итога — её не замечают.
"""
from __future__ import annotations

import pytest

from awgbot.util import timeutil

from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_move import OWN_IP, PEER_IP, notices

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv


def _ago(minutes: float) -> str:
    return timeutil.to_iso(timeutil.shift(timeutil.now(), -minutes * 60))


@pytest.fixture()
def gone(mv):
    """Мои пользователи у резерва, резерв не на связи 11 минут, запись «вручную»."""
    svc = mv.svc
    rm.go_away(svc, kind="dead")
    svc.reserve_dns_set_provider("manual")
    svc.db.set_state("last_server_ok", "0")
    svc.rsv_update("rsv_peer_state", session=False, down_since=_ago(11))
    return mv


HOME = ev.name(ev.evt_reserveSwitch_forced_home, "replica")
ASK = ev.name(ev.evt_reserveSwitch_dns_record_manual_needed, "forced")


def _home(w) -> list:
    """Рычаг и снятие вебхука: что сказано очередью на шаге take (итог и просьба о записи)."""
    w.svc.reserve_force_home()
    eventkit.take(w.svc)
    assert not notices(w.svc.reserve_stuck_home())
    return rm.told(w.svc)


def _home_here(w) -> bool:
    """Итог возврата без резерва — один, без отдельной просьбы; «запись на этом сервере» ли."""
    told = _home(w)
    assert [e.name for e in told] == [HOME], [e.name for e in told]
    return told[0].fields["record_here"]


def test_a_manual_record_seen_on_the_reserve_is_asked_to_be_changed_by_a_loud_notification_of_its_own(gone):
    gone.dns.auth = [PEER_IP]
    assert gone.svc.reserve_dns_points_to(OWN_IP) is False      # проверка после переезда — надзор в отъезде
    told = _home(gone)
    assert [e.name for e in told] == [HOME, ASK], [e.name for e in told]
    home, ask = told
    assert home.fields == {"peer": "Beta", "record_here": False} and home.urgency == "normal", home.fields
    assert ask.urgency == "critical"
    assert ask.fields == {"record": rc.HOST_A, "own": OWN_IP, "current": PEER_IP}, ask.fields


def test_a_manual_record_not_checked_since_the_move_is_asked_to_be_changed(gone):
    """Последняя проверка — до переезда (тогда запись смотрела сюда): о нынешней она не говорит."""
    gone.svc.rsv_update("rsv_dns", current=OWN_IP, addrs=[OWN_IP], checked_at=_ago(60))
    told = _home(gone)
    assert [e.name for e in told] == [HOME, ASK], [e.name for e in told]
    assert told[0].fields["record_here"] is False and told[1].fields == {"record": rc.HOST_A, "own": OWN_IP}, \
        [e.fields for e in told]


def test_a_manual_record_already_here_keeps_the_old_wording(gone):
    gone.dns.auth = [OWN_IP]
    assert gone.svc.reserve_dns_points_to(OWN_IP) is True
    assert _home_here(gone) is True


def test_an_automatic_record_keeps_the_old_wording(gone):
    rm.automatic(gone.svc)
    gone.dns.auth = [PEER_IP]
    gone.svc.reserve_dns_points_to(OWN_IP)
    assert _home_here(gone) is True
    assert gone.dns.sets == [OWN_IP]


def test_the_record_alarm_after_the_message_is_not_repeated_once_the_record_is_fixed(gone):
    """Запись исправили за две минуты до надзора дома — отдельной тревоги о записи нет."""
    gone.dns.auth = [PEER_IP]
    gone.svc.reserve_dns_points_to(OWN_IP)
    _home(gone)
    gone.dns.auth = [OWN_IP]
    gone.svc.rsv_update("rsv_out", await_merge=False)            # надзор дома — без ожидания реплики
    gone.clock.advance(300)
    assert gone.svc.reserve_record_watch_tick() == [] and rm.told(gone.svc) == []
