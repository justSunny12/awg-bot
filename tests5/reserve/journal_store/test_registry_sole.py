"""Правило «родитель, заведённый хвостом ради единственного ребёнка, без него не встаёт» на настоящем реестре
владения: каждая запись `sole_child` называет таблицу, которая ссылается на неё (`refs`), — иначе правило молча не
действует (перенос узнаёт родителя по ссылке ребёнка).

Цена ошибки: запись `sole_child`, перевёрнутая или названная не той таблице, — перенос хвоста ставит профиль хвоста
активным без его аккаунта (родитель встаёт без ребёнка), а сторожа реестра этого не видят.
"""
from __future__ import annotations

from awgbot.proto import owners


def _db() -> dict[str, owners.Record]:
    return {r.name: r for r in owners.load().of_kind("db")}


def _points_to(db: dict[str, owners.Record], child: str, parent: str) -> bool:
    return any(f.table == parent for f in db[child].facts.refs) if child in db else False


def test_every_sole_child_of_the_registry_points_back_to_its_parent():
    db = _db()
    declared = [(name, r.facts.sole_child) for name, r in db.items() if r.facts.sole_child]
    assert declared, "условие: в реестре есть записи sole_child"
    broken = [(parent, child) for parent, child in declared if not _points_to(db, child, parent)]
    assert broken == [], f"sole_child без ссылки ребёнка на родителя — правило не действует: {broken}"


def test_the_participant_is_brought_for_its_sole_identity():
    db = _db()
    assert db["participants"].facts.sole_child == "identities"
    assert _points_to(db, "identities", "participants")


def test_a_device_is_no_sole_child_of_its_routing_switch():
    """Строку переключателя устройства хвост ради устройства не заводит: у устройства нет ссылки на неё."""
    db = _db()
    assert db["routing_device"].facts.sole_child == ""
    assert not _points_to(db, "devices", "routing_device")


def test_host_data_and_month_archives_stay_out_of_the_tail_of_an_old_epoch():
    """В хвост старой эпохи не идут данные хоста (держатель их не захватывает — обратно не вернулись бы) и архивы
    месяца (их пишет сброс месяца, а сброс из хвоста не переносится) — как в прежнем выпуске; остальные таблицы
    решений в хвост идут."""
    db = _db()
    out = sorted(name for name, r in db.items() if r.facts.tail is False)
    assert out == ["gateways", "server_traffic_monthly", "traffic_monthly"]
    assert db["devices"].facts.tail is True and db["clients"].facts.tail is True
