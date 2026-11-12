"""Уведомления переезда и возврата — событиями очереди: имя, вариант, кому и с какими полями.

Места выпуска переезда и возврата не возвращают уведомлений — событие лежит в очереди сборки
и ждёт интерфейс. Здесь — то, чего не видно в тестах самих шагов автомата: вариант события
там, где прежнее уведомление его не называло (запись «вручную» при срыве переезда, вид сбоя
резерва не из перечня); люди — участниками (владелец устройства — пользователь, только
держатель — держатель, каждый человек один раз); доставка интерфейсом — тем же текстом, что
давала прежняя функция слов.

Цена ошибки: событие без варианта каталога — администратор получает запасной шаблон вместо
слов о записи; держатель устройства не узнаёт, что VPN надо переподключить; человек с двумя
ролями получает «переподключи VPN» дважды.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.domain.notices import reserve as rn
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration import test_reserve_notify as tn
from tests.integration.test_reserve_notify import _fresh_now, world

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["_fresh_now", "world"]


# ── основа: срыв переезда ───────────────────────────────────────────────────

def test_a_failed_move_with_a_manual_record_names_the_manual_variant(mv):
    """Запись «вручную» успела смениться: вернуть её — дело человека; событие об этом — вариантом
    «вручную» с записью и своим адресом, а не без варианта."""
    svc = mv.svc
    rm.to_step(svc, "release")
    svc.rsv_update("rsv_out", record_set_at="2026-11-01T10:00:00+03:00")
    assert not svc.reserve_dns_automatic()
    eventkit.take(svc)
    acts = svc._move_fail("DUMMY-reason", released=True)
    assert ("live",) in acts and not rm.notices(acts)
    told = rm.told(svc)
    assert [e.name for e in told] == [ev.name(ev.evt_reserveSwitch_move_failed, "released"),
                                      ev.name(ev.evt_reserveSwitch_dns_record_change_failed, "manual")], told
    assert told[0].fields == {"peer": "Beta", "reason": "DUMMY-reason"} and told[0].role == "admin"
    assert told[1].fields == {"record": rc.HOST_A, "address": rm.OWN_IP} and told[1].urgency == "critical"


async def test_the_delivered_failure_reads_as_the_former_notice(mv, fake_bot):
    """Сквозной путь: событие срыва доходит до чата администратора словами прежней функции."""
    svc = mv.svc
    rm.to_step(svc, "pkg")
    eventkit.take(svc)
    svc._move_fail("DUMMY-reason")
    await eventkit.deliver(svc, fake_bot)
    sent = [(r[1], r[2]) for r in fake_bot.records if r[0] == "send_message"]
    assert sent == [(int(config.ADMIN_ID), rn.move_failed("Beta", "DUMMY-reason", released=False))], sent
    assert eventkit.queued(svc) == [], "событие не подтверждено доставкой"


def test_a_kind_of_kept_hosting_outside_the_list_is_told_by_the_general_variant(mv):
    """Резерв назвал вид сбоя, которого основа не знает (новый выпуск): событие — вариантом
    «прочее» (общие слова), с причиной резерва; тот же эпизод второй раз — молча."""
    keep = {"k": "DUMMY-kind", "why": "DUMMY-why", "at": "2026-11-01T10:00:00+03:00"}
    rm.st_in(mv.svc, **{"in": "serving", "in_keep": keep})
    told = rm.told(mv.svc)
    assert [(e.name, e.fields, e.urgency) for e in told] == \
        [(ev.name(ev.evt_reserveSwitch_peer_kept, "other"), {"peer": "Beta", "reason": "DUMMY-why"}, "critical")], told
    rm.st_in(mv.svc, **{"in": "serving", "in_keep": keep})
    assert rm.told(mv.svc) == []


# ── гость: «переподключи VPN» — участникам, каждому один раз ────────────────

def _moved_to(svc) -> list[tuple[str, int]]:
    assert svc.guest_move_notify() == []
    return sorted((e.role, e.pid) for e in rm.told(svc) if e.kind == ev.evt_reserveSwitch_user_moved)


def _pid(svc, client_id: int) -> int:
    return int(svc.agent.users.get(client_id).participant)


def test_the_holder_of_a_device_is_told_as_the_holder_and_its_owner_as_the_user(world, make_active_client):
    svc = world.svc
    dev, _ = world.device("Владелец", 7001, hs=tn.NOW - 10)
    owner = svc.db.get_device(dev).client_id
    holder = make_active_client(name="Держатель", tg_id=7002)
    svc.db.update_device_fields(dev, holder_client_id=holder.id)
    assert _moved_to(svc) == sorted([("user", _pid(svc, owner)), ("holder", _pid(svc, holder.id))])


def test_a_holder_with_a_device_of_its_own_is_told_once_as_the_user(world):
    svc = world.svc
    dev, _ = world.device("Владелец", 7001, hs=tn.NOW - 10)
    own, _ = world.device("Держатель", 7002, hs=tn.NOW - 10)
    holder = svc.db.get_device(own).client_id
    svc.db.update_device_fields(dev, holder_client_id=holder)
    owner = svc.db.get_device(dev).client_id
    assert _moved_to(svc) == sorted([("user", _pid(svc, owner)), ("user", _pid(svc, holder))]), \
        "один человек — одно сообщение, как прежде по аккаунту"


def test_the_admin_as_a_holder_gets_nothing(world, make_active_client):
    svc = world.svc
    dev, _ = world.device("Владелец", 7001, hs=tn.NOW - 10)
    admin = make_active_client(name="Админ", tg_id=int(config.ADMIN_ID))
    svc.db.update_device_fields(dev, holder_client_id=admin.id)
    owner = svc.db.get_device(dev).client_id
    assert _moved_to(svc) == [("user", _pid(svc, owner))]
