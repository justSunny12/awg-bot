"""Чтения агента под главную администратора и экраны за её счётчиками — против прежнего слоя на той же
базе: записи на связи (`traffic.online`), месяц профилей (`traffic.months`), здоровье для шапки
(`health.shown`), найденная версия (`updates.available`).

- на связи — на момент последнего опроса; опрос старше порога — на «сейчас»; записи пары переезда и
  шлюзы — своими записями: тот же состав, что у прежнего списка «📶 Онлайн»;
- месяц профилей — профиль администратора первым, затем по имени без учёта регистра латиницы;
  держатели и служебный не в счёт, шлюзы — тоже: те же числа и тот же порядок при равных суммах,
  что у прежнего «📊 Трафик»;
- здоровье для шапки — те же ключи статуса, что прежний снимок: живость показа (и «не мерили»),
  проценты, память, носители, возраст замера;
- найденная версия — та же, что прежняя строка «⬆️ Доступна».

Цена ошибки: счётчик на главной и список по ссылке расходятся; профиль администратора уезжает из
головы списка трафика; носитель или память пропадают из шапки, а «не мерили» становится «AWG не
отвечает».
"""
from __future__ import annotations

import json

import pytest

from awgbot.bot.screens import panel as pn
from awgbot.render import timeutil

pytestmark = pytest.mark.integration

GB = 1 << 30


def _seed(services, make_active_client):
    services.ensure_admin_client()
    bob = make_active_client(name="bob", tg_id=7001)
    ann = make_active_client(name="Ann", tg_id=7002)
    devs = {"bob1": services.add_device(bob.id, "Phone").device_id,
            "bob2": services.add_device(bob.id, "Laptop").device_id,
            "ann1": services.add_device(ann.id, "Tab").device_id}
    return bob, ann, devs


def _hs(services, device: int, ago: int) -> None:
    services.db.update_device_fields(device, last_handshake=int(timeutil.now().timestamp()) - ago)


def _polled(services, ago: int) -> None:
    services.db.set_state("online_polled_at", str(int(timeutil.now().timestamp()) - ago))


def _old_online(services) -> list[tuple[int, int]]:
    return sorted((int(d.id), int(c.id)) for d, c in services.online_devices())


def _new_online(services) -> list[tuple[int, int]]:
    return sorted((int(r.device), int(r.profile)) for r in services.agent.traffic.online())


def test_online_is_counted_at_the_last_poll_like_the_old_list(services, make_active_client):
    _bob, _ann, devs = _seed(services, make_active_client)
    _polled(services, 200)
    _hs(services, devs["bob1"], 450)          # от опроса — 250 с: на связи, хоть от «сейчас» и дальше порога
    _hs(services, devs["bob2"], 900)          # дальше порога и от опроса
    _hs(services, devs["ann1"], 10)           # свежее опроса — не на связи на его момент
    assert _new_online(services) == _old_online(services) == [(devs["bob1"], _bob.id)]


def test_a_stale_poll_counts_online_against_now(services, make_active_client):
    _bob, ann, devs = _seed(services, make_active_client)
    _polled(services, 3600)                   # опросчик встал
    _hs(services, devs["ann1"], 10)
    _hs(services, devs["bob1"], 3590)
    assert _new_online(services) == _old_online(services) == [(devs["ann1"], ann.id)]


def test_every_record_is_its_own_row_with_its_own_handshake(services, make_active_client):
    _bob, _ann, devs = _seed(services, make_active_client)
    _polled(services, 1)
    for d in devs.values():
        _hs(services, d, 30)
    got = services.agent.traffic.online()
    assert _new_online(services) == _old_online(services)
    assert len(got) == 3 and all(r.last_handshake for r in got)


def test_the_profile_month_order_and_sums_are_the_old_traffic_list(services, make_active_client):
    bob, ann, devs = _seed(services, make_active_client)
    admin = services.admin_client()
    mine = services.add_device(admin.id, "Mac").device_id
    services.db.add_traffic_bulk([(devs["bob1"], GB, GB), (devs["ann1"], GB, GB), (mine, GB, GB)])
    old = [(c.id, rx, tx) for c, rx, tx, _rf in services.traffic_by_profile()]
    months = services.agent.traffic.months()
    assert [int(m.profile) for m in months][:1] == [admin.id], "профиль администратора не первым"
    new = sorted([(int(m.profile), int(m.month.rx), int(m.month.tx)) for m in months], key=lambda r: -(r[1] + r[2]))
    assert new == old
    assert [p for p, *_ in new] == [admin.id, ann.id, bob.id], "при равных суммах — не порядок списка"


def test_the_header_health_gives_the_old_status_keys(services):
    services.db.set_state("server_ok_view", "1")
    services.db.set_state("service_started_at", "2026-09-03T03:00:00Z")
    services.db.set_state("host_metrics", json.dumps({
        "cpu": 12.6, "ram": 40.4, "disk": 70.5, "ram_free_mb": 100, "ram_used_mb": 548, "ram_total_mb": 7812,
        "disks": [[10.3, 200.0, "/"], [1500.5, 1720.1, "/srv"], [None, 5.0, "/x"]],
        "ts": services.agent.health._clock.moment()}))
    old = services.server_status_cached()
    st = pn.status(services.agent.health.shown(), 0, 0, (0, 0))
    for key in ("ok", "uptime", "cpu", "ram", "disk", "ram_used_mb", "ram_total_mb"):
        if key in ("cpu", "ram", "disk"):
            assert st[key] == int(f"{old[key]:.0f}"), key
        else:
            assert st[key] == old[key], key
    assert st["disks"] == [[d[0], d[1]] for d in old["disks"] if d[0] is not None and d[1] is not None]
    assert abs(st["age_seconds"] - old["age_seconds"]) < 2


def test_never_measured_stays_unknown(services):
    shown = services.agent.health.shown()
    assert shown.ok is services.server_status_cached()["ok"] is None
    st = pn.status(shown, 0, 0, (0, 0))
    assert st["age_seconds"] is None and st["cpu"] is st["ram"] is st["disk"] is None and st["disks"] == []


def test_the_found_version_is_the_old_one(services):
    services.db.set_state("update_available_tag", "v99.0.0")
    assert services.agent.updates.available() == "v99.0.0"
    assert services.agent.updates.available() == services.update_available_tag()
