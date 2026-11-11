"""«Вернуть без резерва» при записи «вручную»: итог «↩️ Пользователи и бот снова
здесь» говорит о записи по факту последней проверки после переезда (надзор
вебхука читает её у авторитетного сервера). Указывает сюда — «запись на этом
сервере»; указывает не сюда или после переезда не проверена — просьба сменить её
тем же сообщением (с адресом этого сервера). Автоматическая запись — как прежде.

Цена ошибки: «запись на этом сервере», когда она смотрит на второй сервер, —
администратор ничего не меняет, а устройства пользователей идут на резерв, где
их больше никто не обслуживает: VPN не работает, пока через две минуты не придёт
отдельная тревога о записи.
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


def _home_text(w) -> str:
    w.svc.reserve_force_home()
    told = notices(w.svc.reserve_stuck_home())
    assert eventkit.names(told) == [ev.name(ev.evt_reserveSwitch_forced_home, "replica")], eventkit.names(told)
    return told[0].text


def test_a_manual_record_seen_on_the_reserve_is_asked_to_be_changed_in_the_same_message(gone):
    gone.dns.auth = [PEER_IP]
    assert gone.svc.reserve_dns_points_to(OWN_IP) is False      # проверка после переезда — надзор в отъезде
    text = _home_text(gone)
    assert "запись на этом сервере" not in text, text
    assert (f"управление Telegram принято, а запись <code>{rc.HOST_A}</code> меняется вручную, сейчас она указывает на "
            f"<code>{PEER_IP}</code> — смени её у провайдера на <code>{OWN_IP}</code>.") in text, text
    assert "«Beta» не отвечает" in text and not text.endswith(".")


def test_a_manual_record_not_checked_since_the_move_is_asked_to_be_changed(gone):
    """Последняя проверка — до переезда (тогда запись смотрела сюда): о нынешней она не говорит."""
    gone.svc.rsv_update("rsv_dns", current=OWN_IP, addrs=[OWN_IP], checked_at=_ago(60))
    text = _home_text(gone)
    assert "запись на этом сервере" not in text and "сейчас она указывает" not in text, text
    assert f"меняется вручную — смени её у провайдера на <code>{OWN_IP}</code>." in text, text


def test_a_manual_record_already_here_keeps_the_old_wording(gone):
    gone.dns.auth = [OWN_IP]
    assert gone.svc.reserve_dns_points_to(OWN_IP) is True
    text = _home_text(gone)
    assert text.startswith("↩️ Пользователи и бот снова здесь: запись на этом сервере, управление Telegram принято."), text


def test_an_automatic_record_keeps_the_old_wording(gone):
    rm.automatic(gone.svc)
    gone.dns.auth = [PEER_IP]
    gone.svc.reserve_dns_points_to(OWN_IP)
    text = _home_text(gone)
    assert gone.dns.sets == [OWN_IP]
    assert text.startswith("↩️ Пользователи и бот снова здесь: запись на этом сервере"), text


def test_the_record_alarm_after_the_message_is_not_repeated_once_the_record_is_fixed(gone):
    """Запись исправили за две минуты до надзора дома — отдельной тревоги о записи нет."""
    gone.dns.auth = [PEER_IP]
    gone.svc.reserve_dns_points_to(OWN_IP)
    _home_text(gone)
    gone.dns.auth = [OWN_IP]
    gone.svc.rsv_update("rsv_out", await_merge=False)            # надзор дома — без ожидания реплики
    gone.clock.advance(300)
    assert gone.svc.reserve_record_watch_tick() == []
