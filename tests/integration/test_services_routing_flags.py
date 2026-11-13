"""Условная маршрутизация: трёхслойный флаг, наборы и цепочка, держатель
устройства как субъект маршрутизации.

Инфраструктура подменена фейком (fixture fake_routing) — проверяем, ЧТО именно
проецируется наружу, а не как выглядит таблица в ядре.

Раскладка наборов: устройства всех включённых профилей — в одном общем наборе
`rt_src` (по нему метится общий список), свой набор устройств — только у
профиля с личным списком (по нему метится его личный список).
"""
import pytest

from awgbot.common import config
from awgbot.agent.blocks import DeviceBlock

from awgbot.infra import routing
from tests.integration._services_routing_common import _device, _routing_all, _srcset
from awgbot.proto import events as ev
from tests import eventkit, eventto

pytestmark = pytest.mark.integration


def _marked(fake_routing):
    """Адреса устройств, чей трафик метится по общему списку."""
    return sorted(fake_routing.sets.get(routing.src_all()) or [])


# ── Трёхслойный флаг ─────────────────────────────────────────────────────────

def test_both_layers_required(services, db, make_active_client, fake_routing):
    """Адрес попадает в набор только когда подняты ОБА слоя: разрешение админа и
    флаг на самом устройстве."""
    c = make_active_client()
    dc = _device(services, c)

    _routing_all(services, c.id, True, [dc.device_id])    # только пользователь
    assert _marked(fake_routing) == []

    services.set_routing_allowed(c.id, True)                 # + разрешение админа
    assert _marked(fake_routing) == [dc.address]


def test_revoking_permission_kills_effect_but_keeps_flags(
        services, db, make_active_client, fake_routing):
    """Отзыв разрешения гасит эффект, но НЕ разрушает настройку пользователя:
    вернули разрешение — всё как было, перенастраивать нечего."""
    c = make_active_client()
    dc = _device(services, c)
    services.set_routing_allowed(c.id, True)
    _routing_all(services, c.id, True)
    assert _marked(fake_routing) == [dc.address]

    services.set_routing_allowed(c.id, False)
    assert _marked(fake_routing) == []
    assert db.get_device(dc.device_id).routing_on == 1        # выбор пользователя цел

    services.set_routing_allowed(c.id, True)
    assert _marked(fake_routing) == [dc.address]


def test_bulk_toggle_switches_all_devices_at_once(
        services, make_active_client, fake_routing):
    """Массовое действие с экрана устройств — под него попадают ВСЕ сразу."""
    c = make_active_client()
    d1, d2 = _device(services, c, "A"), _device(services, c, "B")
    services.set_routing_allowed(c.id, True)
    _routing_all(services, c.id, True)
    assert _marked(fake_routing) == sorted([d1.address, d2.address])

    _routing_all(services, c.id, False)
    assert _marked(fake_routing) == []


def test_blocked_device_stays_in_set(services, make_active_client, fake_routing):
    """Заблокированное устройство из набора НЕ убираем: DROP по его адресу стоит
    раньше стадии маркировки. Дублировать инвариант блокировок вторым механизмом
    значило бы завести источник расхождения."""
    c = make_active_client()
    dc = _device(services, c)
    services.set_routing_allowed(c.id, True)
    _routing_all(services, c.id, True)

    services._device_set_block(dc.device_id, DeviceBlock.USER)
    services.reconcile_routing()
    assert _marked(fake_routing) == [dc.address]


# ── Наборы и цепочка ─────────────────────────────────────────────────────────

def test_orphan_sets_of_deleted_client_are_destroyed(
        services, db, make_active_client, fake_routing):
    """Осиротевший набор однажды совпал бы по имени с новым client_id — и чужие
    домены достались бы другому человеку."""
    c = make_active_client()
    services.routing_add_domains(c.id, "bank.com")
    user_set = f"{config.ROUTING_SET_USER_PREFIX}{c.id}"
    assert user_set in fake_routing.sets

    assert _srcset(c.id) in fake_routing.sets

    db.delete_client(c.id)
    services.reconcile_routing()
    assert user_set not in fake_routing.sets
    assert _srcset(c.id) not in fake_routing.sets, "набор устройств удалённого профиля остался"


def test_chain_lists_only_live_clients(services, make_active_client, fake_routing):
    """Правила: одно общее (`rt_src` × `vpn_base`) на всех включённых и по одному
    на профиль с личным списком. Профиль без личного списка своего правила не
    получает — его трафик метится общим."""
    c = make_active_client()
    other = make_active_client(tg_id=7701)
    services.set_routing_allowed(other.id, True)
    services.routing_add_domains(c.id, "bank.com")
    assert fake_routing.chain == [(routing.src_all(), routing.base_set()),
                                  (routing.src_set(c.id), routing.user_set(c.id))], fake_routing.chain


# ── субъект маршрутизации — держатель ──────────────────

def _lend(services, owner, tg, name):
    dc = services.add_device(owner.id, name)
    res = services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=tg)
    assert res.ok, res.reason
    return dc, res.holder


def test_lent_device_goes_to_the_holders_set_with_owner_permission(
        services, make_active_client, fake_routing):
    """Переданное устройство — в наборе ДЕРЖАТЕЛЯ, но только пока владелец
    разрешён: отзыв у владельца гасит и его."""
    owner = make_active_client(tg_id=700, device_limit=3)
    services.set_routing_allowed(owner.id, True)
    services.routing_add_domains(owner.id, "owner.ru")       # личные списки: наборы устройств у каждого свои
    own = _device(services, owner, "своё")
    lent, guest = _lend(services, owner, 9700, "другу")
    services.routing_add_domains(guest.id, "guest.ru")
    assert fake_routing.sets[_srcset(owner.id)] == [own.address], "переданное осталось у владельца"
    assert fake_routing.sets[_srcset(guest.id)] == [lent.address]
    assert _marked(fake_routing) == sorted([own.address, lent.address]), "общий список не метит одного из них"
    assert services.routing_device_counts(owner.id) == (1, 1)
    assert services.routing_device_counts(guest.id) == (1, 1)
    assert [d.id for d in services.routing_lent_out(owner.id)] == [lent.device_id]
    assert [d.id for d in services.routing_devices(guest.id)] == [lent.device_id]

    services.set_routing_allowed(owner.id, False)
    assert not fake_routing.sets.get(_srcset(guest.id)), "отзыв у владельца не погасил держателя"
    assert _marked(fake_routing) == [], "отзыв у владельца не погасил общий список"
    assert services.routing_device_counts(guest.id) == (0, 0)
    assert services.routing_allowed_for(guest) is False


def test_holder_has_own_domains_and_toggles(services, make_active_client, fake_routing):
    """Список адресов и тумблеры — у держателя свои, от владельца не наследуются."""
    owner = make_active_client(tg_id=701, device_limit=3)
    services.set_routing_allowed(owner.id, True)
    services.routing_add_domains(owner.id, "owner.ru")
    lent, guest = _lend(services, owner, 9701, "другу")
    assert services.routing_domains(guest.id) == []
    services.routing_add_domains(guest.id, "guest.ru")
    assert services.routing_domains(owner.id) == ["owner.ru"]
    assert services.routing_allowed_for(guest) is True
    assert services.routing_client_visible(guest) is True
    # гость выключил — владелец не тронут
    _routing_all(services, guest.id, False)
    assert not fake_routing.sets.get(_srcset(guest.id))
    assert services.routing_profile_on(guest.id) is False
    # владелец «включить все» не трогает переданное — управляет держатель
    assert _routing_all(services, owner.id, True) == 0
    assert services.db.get_device(lent.device_id).routing_on == 0


def test_client_holder_mixes_own_and_held_under_owner_permissions(
        services, make_active_client, fake_routing):
    """Обычный пользователь без разрешения держит устройство разрешённого владельца:
    раздел виден, в режиме — только удерживаемое; свои — вне режима."""
    owner = make_active_client(tg_id=702, device_limit=3)
    services.set_routing_allowed(owner.id, True)
    holder = make_active_client(tg_id=703, device_limit=2)
    own = _device(services, holder, "моё")
    lent, _ = _lend(services, owner, 703, "чужое")
    services.routing_add_domains(holder.id, "holder.ru")
    assert services.routing_allowed_for(holder) is True
    assert [d.id for d in services.routing_devices(holder.id)] == [lent.device_id]
    assert fake_routing.sets[_srcset(holder.id)] == [lent.address]
    assert _marked(fake_routing) == [lent.address]
    _routing_all(services, holder.id, True, [own.device_id, lent.device_id])
    assert fake_routing.sets[_srcset(holder.id)] == [lent.address], "своё без разрешения — не в режиме"
    assert _marked(fake_routing) == [lent.address], "своё без разрешения метится общим списком"
    assert services.db.get_device(own.device_id).routing_on == 1, "флаг стоит, ждёт разрешения"


def test_grant_and_revoke_notify_holders_too(services, make_active_client, fake_routing):
    owner = make_active_client(tg_id=704, name="Вася", device_limit=3)
    _lend(services, owner, 9704, "A")
    _lend(services, owner, 9704, "B")
    for allowed, kind in ((True, ev.evt_regionalRouting_access_granted), (False, ev.evt_regionalRouting_access_revoked)):
        said = eventto.heard(services, lambda: services.set_routing_allowed(owner.id, allowed))
        assert said == [(kind, 704), (kind, 9704)], "владельцу и держателю — по разу, держателю двух устройств — одно"
        user, holder = eventkit.take(services)[-2:]
        assert (user.kind, user.role, holder.role) == (kind, "user", "holder")
        assert holder.fields["profile"] == {"id": owner.id, "name": "Вася"}
        assert '<a href="tg://user?id=704">Вася</a>' in eventto.shown(services, holder), "держателю — ссылка на владельца"


def test_single_grant_is_the_bulk_path_and_a_repeat_changes_nothing(
        services, db, make_active_client, fake_routing, monkeypatch):
    """Разрешение одному профилю идёт той же дорогой, что «Выбрать все»
    (set_routing_allowed_many): выдача — флаг, все устройства, одна
    реконсиляция, уведомление; повтор с тем же флагом — ничего: устройство,
    которое человек выключил после выдачи, само не включается, реконсиляции
    (рестарта dnsmasq) и уведомления нет. Прежняя одиночная копия на повторе
    включала устройства обратно и реконсилировала каждый раз."""
    calls = []
    real = services.reconcile_routing
    monkeypatch.setattr(services, "reconcile_routing", lambda *a, **kw: (calls.append(1), real(*a, **kw))[1])
    c = make_active_client(tg_id=705)
    d1, d2 = _device(services, c, "A"), _device(services, c, "B")
    said = eventto.heard(services, lambda: services.set_routing_allowed(c.id, True))
    assert said == [(ev.evt_regionalRouting_access_granted, 705)] and len(calls) == 1
    assert _marked(fake_routing) == sorted([d1.address, d2.address]), "выдача — все устройства"
    services.set_routing_device(d2.device_id, False)                 # человек выключил одно
    calls.clear()
    assert eventto.heard(services, lambda: services.set_routing_allowed(c.id, True)) == [] and calls == [], \
        "повтор выдачи — молча и без реконсиляции"
    assert db.get_device(d2.device_id).routing_on == 0, "повтор выдачи включил выключенное человеком"
    assert eventto.heard(services, lambda: services.set_routing_allowed(c.id, False)) == [
        (ev.evt_regionalRouting_access_revoked, 705)]
    assert eventto.heard(services, lambda: services.set_routing_allowed_many([c.id], False)) == [], "повтор отзыва — молча"
    assert db.get_client(c.id).routing_allowed == 0 and db.get_device(d1.device_id).routing_on == 1, \
        "отзыв гасит эффект, флаги устройств целы"
