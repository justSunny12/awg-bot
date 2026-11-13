"""
Пределы трафика из прежнего слоя (`set_device_traffic_limit`,
`set_client_traffic_limit`) — прежнее правило после перевода на модуль трафика.

Что стережём — то, что прежние сеттеры делали сами, а теперь делает модуль:
предел устройства ложится на обе записи пары переезда; смена предела
снимает в историю прежнее значение, и только когда значение меняется; причина
снимается строго ниже нового предела (ровно на пределе — остаётся), с добавкой
у профиля и без счёта устройств в слотах шлюзов; отметки уведомлений
сбрасываются так, чтобы предупреждение могло прийти снова; устройства или
профиля нет и профиль администратора — молча, без отказа.

Цена ошибки: разъехавшиеся пределы пары — человек получает двойной предел;
снятие на равенстве — доступ открывается и следующий такт закрывает его снова
(дребезг доступа и уведомлений); несброшенная отметка — о повторном исчерпании
после поднятия предела человек не узнаёт; отказ на пропавшем устройстве —
падает экран администратора, который просто опоздал.
"""
from __future__ import annotations

import pytest

from awgbot.agent.blocks import ClientBlock, DeviceBlock
from awgbot.common import config
from tests import eventto
from tests.integration._migration_common import _twin

pytestmark = pytest.mark.integration


def _used(services, device_id: int, amount: int) -> None:
    """Расход месяца устройства — ровно `amount` байт (вся сумма — приём)."""
    with services.db._tx() as c:
        c.execute("UPDATE device_traffic SET traffic_rx_month = ?, traffic_tx_month = 0 WHERE device_id = ?",
                  (amount, device_id))


def _dev_history(services, device_id: int) -> list[tuple]:
    with services.db._tx() as c:
        return [tuple(r) for r in c.execute(
            "SELECT device_id, client_id, traffic_limit, close_reason FROM device_quota_histories "
            "WHERE device_id = ? ORDER BY id", (device_id,)).fetchall()]


def _cli_history(services, client_id: int) -> list[tuple]:
    with services.db._tx() as c:
        return [tuple(r) for r in c.execute(
            "SELECT client_id, traffic_limit, close_reason FROM client_quota_histories "
            "WHERE client_id = ? ORDER BY id", (client_id,)).fetchall()]


def _dbits(services, device_id: int) -> int:
    return int(services.db.get_device(device_id).block_reason)


def _cbits(services, client_id: int) -> int:
    return int(services.db.get_client(client_id).block_reason)


# ── предел устройства ────────────────────────────────────────────────────────

def test_device_limit_lands_on_both_rows_of_the_migration_pair(services, mig, make_active_client):
    """Такт судит сумму пары против предела пары: предел, записанный на одну
    строку, дал бы человеку второй предел на второй строке."""
    c = make_active_client(name="p", tg_id=7301)
    d = services.add_device(c.id, "phone")
    services.migration_start()
    twin = _twin(services, d.device_id).id
    services.set_device_traffic_limit(d.device_id, 500)
    assert [services.db.get_device(i).traffic_limit for i in (d.device_id, twin)] == [500, 500], \
        "предел с исходной строки не лёг на двойника"
    services.set_device_traffic_limit(twin, 700)
    assert [services.db.get_device(i).traffic_limit for i in (d.device_id, twin)] == [700, 700], \
        "предел с двойника не лёг на исходную строку"


def test_device_limit_change_is_archived_with_the_previous_value_only_when_it_changes(services, make_active_client):
    """История пределов — аудит для администратора: повтор того же значения не
    плодит строк, смена — одна строка с прежним значением и владельцем."""
    c = make_active_client(name="a", tg_id=7302)
    did = services.add_device(c.id, "phone").device_id
    services.set_device_traffic_limit(did, 100)
    assert _dev_history(services, did) == [(did, c.id, 0, "limit_changed")]
    services.set_device_traffic_limit(did, 100)
    assert len(_dev_history(services, did)) == 1, "повтор того же предела записан в историю"
    services.set_device_traffic_limit(did, 250)
    assert _dev_history(services, did) == [(did, c.id, 0, "limit_changed"), (did, c.id, 100, "limit_changed")]


def test_device_limit_on_a_missing_device_is_silent(services):
    """Администратор правит предел устройства, которое уже удалили: прежде —
    ничего и без отказа; отказ уронил бы его экран."""
    assert services.set_device_traffic_limit(987654, 100) is None
    with services.db._tx() as c:
        assert c.execute("SELECT COUNT(*) FROM device_quota_histories").fetchone()[0] == 0


def test_device_block_lifts_only_strictly_below_the_new_limit(services, fake_awg, make_active_client):
    """Ровно на пределе устройство исчерпало его — такт закрыл бы снова. Ниже
    предела и при снятом пределе — открывается и в ядре."""
    c = make_active_client(name="b", tg_id=7303)
    dc = services.add_device(c.id, "phone")
    did = dc.device_id
    services.set_device_traffic_limit(did, 50)
    _used(services, did, 100)
    services.check_traffic_limits()
    assert _dbits(services, did) & int(DeviceBlock.TRAFFIC_USER) and dc.address in fake_awg.blocked
    services.set_device_traffic_limit(did, 100)
    assert _dbits(services, did) & int(DeviceBlock.TRAFFIC_USER), "снято ровно на пределе"
    assert dc.address in fake_awg.blocked
    services.set_device_traffic_limit(did, 101)
    assert not _dbits(services, did) & int(DeviceBlock.TRAFFIC_USER)
    assert dc.address not in fake_awg.blocked, "причина снята, а доступ в ядре закрыт"
    services.set_device_traffic_limit(did, 50)
    services.check_traffic_limits()
    assert _dbits(services, did) & int(DeviceBlock.TRAFFIC_USER)
    services.set_device_traffic_limit(did, 0)
    assert not _dbits(services, did) & int(DeviceBlock.TRAFFIC_USER), "безлимит не снял причину"
    assert dc.address not in fake_awg.blocked


def test_device_limit_never_lifts_the_profile_cascade(services, fake_awg, make_active_client):
    """Поднятие предела устройства не открывает закрытое пределом профиля."""
    c = make_active_client(name="k", tg_id=7304)
    dc = services.add_device(c.id, "phone")
    services._device_set_block(dc.device_id, DeviceBlock.TRAFFIC_CLIENT)
    services.set_device_traffic_limit(dc.device_id, 0)
    assert _dbits(services, dc.device_id) & int(DeviceBlock.TRAFFIC_CLIENT), "предел устройства снял причину профиля"
    assert dc.address in fake_awg.blocked


def test_device_limit_drops_only_its_own_markers_even_when_the_block_stays(services, make_active_client):
    """Отметки «сказано» про это устройство сбрасываются при любой смене
    предела; отметки профиля и других устройств остаются — иначе им придут
    повторные уведомления."""
    c = make_active_client(name="m", tg_id=7305)
    did = services.add_device(c.id, "phone").device_id
    other = services.add_device(c.id, "laptop").device_id
    for marker in (f"dev_over:{did}", f"dev80:{did}", f"dev_over:{other}", f"dev80:{other}", "cli_over", "cli80"):
        services.db.add_traffic_notified(c.id, marker)
    _used(services, did, 100)
    services.set_device_traffic_limit(did, 50)                  # расход выше нового предела
    assert services.db.get_traffic_notified(c.id) == {f"dev_over:{other}", f"dev80:{other}", "cli_over", "cli80"}


def test_a_reset_device_limit_lets_the_over_limit_notice_come_again(services, fake_awg, make_active_client):
    """Исчерпание сообщается один раз; после правки предела и нового
    исчерпания — снова, тем же набором событий."""
    c = make_active_client(name="n", tg_id=7306)
    did = services.add_device(c.id, "phone").device_id
    services.set_device_traffic_limit(did, 100)
    _used(services, did, 120)
    first = eventto.heard(services, services.check_traffic_limits)
    assert first and all(to == 7306 for _k, to in first), first
    assert eventto.heard(services, services.check_traffic_limits) == [], "исчерпание сообщено дважды"
    services.set_device_traffic_limit(did, 110)                 # всё ещё исчерпан
    assert eventto.heard(services, services.check_traffic_limits) == first, "после правки предела о новом исчерпании молчок"


def test_device_limit_of_the_admin_profile_is_written(services, make_active_client):
    """Устройству администратора предел ставится (не закрывается — только
    сообщается); сеттер отказа не знает."""
    admin = make_active_client(name="adm", tg_id=config.ADMIN_ID)
    did = services.add_device(admin.id, "phone").device_id
    services.set_device_traffic_limit(did, 300)
    assert services.db.get_device(did).traffic_limit == 300


# ── предел профиля ───────────────────────────────────────────────────────────

def test_profile_limit_of_the_admin_writes_nothing(services, make_active_client):
    """Профиль администратора не ограничивается: ни предела, ни строки истории."""
    admin = make_active_client(name="adm", tg_id=config.ADMIN_ID)
    services.set_client_traffic_limit(admin.id, 100)
    assert services.db.get_client(admin.id).traffic_limit == 0
    assert _cli_history(services, admin.id) == [], "у профиля администратора записана история предела"


def test_profile_limit_on_a_missing_profile_is_silent(services):
    assert services.set_client_traffic_limit(987654, 100) is None
    with services.db._tx() as c:
        assert c.execute("SELECT COUNT(*) FROM client_quota_histories").fetchone()[0] == 0


def test_profile_limit_change_is_archived_with_the_previous_value_only_when_it_changes(services, make_active_client):
    c = make_active_client(name="q", tg_id=7307)
    services.set_client_traffic_limit(c.id, 1000)
    assert _cli_history(services, c.id) == [(c.id, 0, "limit_changed")]
    services.set_client_traffic_limit(c.id, 1000)
    assert len(_cli_history(services, c.id)) == 1, "повтор того же предела записан в историю"
    services.set_client_traffic_limit(c.id, 2000)
    assert _cli_history(services, c.id) == [(c.id, 0, "limit_changed"), (c.id, 1000, "limit_changed")]
    assert services.db.get_client(c.id).traffic_limit == 2000


def test_profile_cascade_lifts_only_strictly_below_the_limit_with_its_bonus(services, fake_awg, make_active_client):
    """Потолок профиля — предел плюс выданная добавка; ровно на потолке профиль
    исчерпан. Снятие — с профиля и всех его устройств, и в ядре тоже."""
    c = make_active_client(name="r", tg_id=7308)
    dc = services.add_device(c.id, "phone")
    services.set_client_traffic_limit(c.id, 100)
    services.db.update_client_fields(c.id, bonus_bytes=50, bonus_granted_month=1)
    _used(services, dc.device_id, 150)
    services.check_traffic_limits()
    assert _cbits(services, c.id) & int(ClientBlock.TRAFFIC_CLIENT)
    assert _dbits(services, dc.device_id) & int(DeviceBlock.TRAFFIC_CLIENT) and dc.address in fake_awg.blocked
    services.set_client_traffic_limit(c.id, 100)                # 150 против 100 + 50 — ровно на потолке
    assert _cbits(services, c.id) & int(ClientBlock.TRAFFIC_CLIENT), "снято ровно на потолке с добавкой"
    services.set_client_traffic_limit(c.id, 101)                # 150 < 151: добавка в счёт
    assert not _cbits(services, c.id) & int(ClientBlock.TRAFFIC_CLIENT), "добавка не учтена при снятии"
    assert not _dbits(services, dc.device_id) & int(DeviceBlock.TRAFFIC_CLIENT)
    assert dc.address not in fake_awg.blocked


def test_profile_limit_does_not_count_a_gateway_slot_device(services, fake_awg, make_active_client):
    """Устройство в слоте шлюза в сумму профиля не входит: его транзитный
    трафик — не расход человека."""
    c = make_active_client(name="g", tg_id=7309)
    phone = services.add_device(c.id, "phone").device_id
    pi = services.add_device(c.id, "pi").device_id
    services.db.gateway_add(pi, "awglink", 443, "10.99.99.0/30", slot_id=1)
    _used(services, phone, 50)
    _used(services, pi, 10_000)
    services._client_set_block(c.id, ClientBlock.TRAFFIC_CLIENT)
    services._device_set_block(phone, DeviceBlock.TRAFFIC_CLIENT)
    services.set_client_traffic_limit(c.id, 60)
    assert not _cbits(services, c.id) & int(ClientBlock.TRAFFIC_CLIENT), "трафик слота шлюза посчитан в сумму профиля"
    assert not _dbits(services, phone) & int(DeviceBlock.TRAFFIC_CLIENT)


def test_profile_limit_keeps_the_markers_while_exhausted_and_drops_its_own_when_lifted(services, make_active_client):
    """Пока профиль исчерпан, отметки «сказано» остаются (повтора нет); снятие
    сбрасывает только отметки профиля, отметки устройств остаются."""
    c = make_active_client(name="s", tg_id=7310)
    did = services.add_device(c.id, "phone").device_id
    for marker in ("cli_over", "cli80", f"dev_over:{did}"):
        services.db.add_traffic_notified(c.id, marker)
    _used(services, did, 100)
    services.set_client_traffic_limit(c.id, 100)                # ровно на пределе — исчерпан
    assert services.db.get_traffic_notified(c.id) == {"cli_over", "cli80", f"dev_over:{did}"}
    services.set_client_traffic_limit(c.id, 200)
    assert services.db.get_traffic_notified(c.id) == {f"dev_over:{did}"}


def test_profile_limit_never_lifts_a_device_own_limit(services, fake_awg, make_active_client):
    """Снятие причины профиля не трогает свой предел устройства."""
    c = make_active_client(name="t", tg_id=7311)
    dc = services.add_device(c.id, "phone")
    services._device_set_block(dc.device_id, DeviceBlock.TRAFFIC_USER)
    services._client_set_block(c.id, ClientBlock.TRAFFIC_CLIENT)
    services._device_set_block(dc.device_id, DeviceBlock.TRAFFIC_CLIENT)
    services.set_client_traffic_limit(c.id, 0)
    assert _dbits(services, dc.device_id) == int(DeviceBlock.TRAFFIC_USER)
    assert dc.address in fake_awg.blocked, "свой предел устройства открыт снятием причины профиля"
