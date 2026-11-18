"""Уход устройства и профиля: исполнения портов `devices.Lifecycle` и `users.Dependents` модулем routing.

Цена ошибки: удаление профиля или устройства с разрешением, переключателем или личным списком отказывает
(«остались данные») или падает внешним ключом базы — администратор не может удалить человека; строки ушедшего
устройства остаются, и его адрес, выданный новому устройству, размечается чужим решением; держатель, ставший
владельцем, теряет свой список.
"""
from __future__ import annotations

import pytest

from awgbot.agent.routing.model import DeviceSwitch
from awgbot.proto.errors import ApiError

from ._make import ON


def test_removing_a_device_with_a_switch_passes_and_its_row_goes(make):
    w = make(settings=dict(ON))
    w.admin(1)
    p = w.user(700)
    d = w.dev(p, as_=700)
    w.allow(p)
    with w.as_(700):
        w.rt.subject_put(p, [DeviceSwitch(device=d, on=False)])
    w.tick("routing.sync")
    with w.as_(700):
        w.devices.remove(d)
    with pytest.raises(ApiError) as e:
        w.rt.device(d)
    assert e.value.data.get("why") == "no_device"
    assert d not in [s.device for s in w.rt.subject(p).devices]


@pytest.mark.parametrize("archive", [True, False])
def test_device_leaving_takes_the_row_with_and_without_archive(w, archive):
    """`archive=True` — снятие устройства (`devices.remove`), `False` — откат составного действия
    (`devices.discard`): строка переключателя уходит в той же транзакции, снятие не отказывает."""
    w.admin(1)
    p = w.user(700)
    d = w.dev(p, as_=700)
    w.allow(p)
    with w.as_(700):
        w.rt.subject_put(p, [DeviceSwitch(device=d, on=False)])
    w.tick("routing.sync")
    if archive:
        with w.as_(700):
            w.devices.remove(d)
    else:
        assert w.devices.discard(d) is True, "откат записи с переключателем routing не прошёл"
    with pytest.raises(ApiError) as e:
        w.rt.device(d)
    assert e.value.data.get("why") == "no_device"


def test_born_and_moved_devices_ask_nothing_of_routing(w):
    """Строку нового устройства заводит сверка, а не рождение: порты рождения и перевода ничего не пишут."""
    w.admin(1)
    p, q = w.user(700), w.user(800, "Bob")
    d = w.dev(p, as_=700)
    life = w.serves("Lifecycle")
    life.device_born(d, p)
    life.device_moved(d, q, "moved")
    assert w.rt.device(d).on is False


def test_a_device_moved_to_an_allowed_profile_follows_the_new_owner(w):
    w.admin(1)
    p, q = w.user(700), w.user(800, "Bob")
    d = w.dev(p, as_=700)
    w.allow(q)
    with w.as_(1):
        w.devices.move(d, q)
    sw = w.rt.device(d)
    assert (sw.owner, sw.allowed) == (q, True), "разрешение не по новому владельцу"


def test_removing_a_profile_with_a_grant_and_a_list_passes_and_its_rows_go(w):
    w.admin(1)
    p = w.user(700)
    w.allow(p)
    with w.as_(700):
        w.rt.domains_add(p, ["news.example.org"])
    assert w.users.remove(p) is True, "удаление профиля с данными routing отказало"
    assert p not in [g.profile for g in w.rt.grants()]


def test_an_heir_takes_the_list_and_the_grant_without_doubles(w):
    w.admin(1)
    p, heir = w.user(700), w.user(800, "Bob")
    w.allow(p, heir)
    with w.as_(700):
        w.rt.domains_add(p, ["a.example.org", "both.example.org"])
    with w.as_(800):
        w.rt.domains_add(heir, ["both.example.org"])
    with w.kernel.tx(immediate=True):
        w.serves("Dependents").profile_leaving(p, "upgraded", heir)
    assert sorted(w.rt.domains(heir)) == ["a.example.org", "both.example.org"], "список не перешёл или задвоился"
    assert w.rt.grant(heir).allowed is True


def test_an_heir_without_a_grant_gets_the_grant_of_the_leaver(w):
    w.admin(1)
    p, heir = w.user(700), w.user(800, "Bob")
    w.allow(p)
    with w.as_(700):
        w.rt.domains_add(p, ["a.example.org"])
    with w.kernel.tx(immediate=True):
        w.serves("Dependents").profile_leaving(p, "upgraded", heir)
    assert w.rt.grant(heir).allowed is True and w.rt.domains(heir) == ["a.example.org"]
