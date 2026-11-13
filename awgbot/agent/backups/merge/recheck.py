"""recheck.py — часть пакета merge (см. __init__): пересчёт по фактическому
времени того, что встало из бэкапа (другая линия базы), — до того, как пиры
получат доступ. Без сети и без уведомлений: «истекла» по такому пользователю уже
уходило с прежнего сервера.

- подписка, истёкшая к моменту восстановления, — expired и бит EXPIRY
  пользователю и его устройствам; пороги «скоро истечёт», пересечённые к моменту
  восстановления, помечаются отправленными молча — то же делает проход
  check_expiry бота, здесь его уведомления выбрасываются;
- устройство и профиль, чей месячный расход не меньше лимита, — бит
  TRAFFIC_USER / TRAFFIC_CLIENT, как check_traffic_limits, и отметка «уже
  сказано»; только если счётчики бэкапа — этого месяца (иначе их снимет и
  обнулит догон месячного сброса на старте).

Прежний слой — портом (`_ports.Pass`), аргументом `recheck`: слой базы над
собранным файлом и проход сроков подписок на нём; биты причин блокировки
(`_ports.Bits`) — тоже аргументом; их отдаёт вызывающий.
"""
from __future__ import annotations

from awgbot.common import config
from awgbot.render import timeutil

from ._ports import Base, Bits, Pass


def _pair(db: Base, dev_id: int) -> list[int]:
    out = [dev_id]
    for r in db._connection().execute("SELECT id FROM devices WHERE twin_of = ? OR id = "
                                      "(SELECT twin_of FROM devices WHERE id = ?)", (dev_id, dev_id)):
        if int(r[0]) not in out:
            out.append(int(r[0]))
    return out


def traffic(db: Base, bits: Bits) -> int:
    """Биты лимитов по счётчикам бэкапа — по правилу check_traffic_limits:
    шлюзы не в счёт; у пары переезда расход — сумма обеих строк против лимита
    пары, старая строка отдельно не судится; тотал профиля — против лимита с
    бонусом; профиль админа не блокируется. Возвращает число заблокированных
    устройств."""
    if (db.get_state("last_monthly_reset") or "") != timeutil.now().strftime("%Y-%m"):
        return 0
    n = 0
    for client in db.list_clients(include_service=False):
        if client.activation_status != "active" or client.tg_id == config.ADMIN_ID:
            continue
        devices = [d for d in db.list_devices(client.id, all_rows=True) if not d.is_gateway]
        by_id = {d.id: d for d in devices}
        paired_old = {d.twin_of for d in devices if d.twin_of is not None}
        for dev in devices:
            if dev.id in paired_old or not dev.traffic_limit:
                continue
            used = int(dev.traffic_rx_month) + int(dev.traffic_tx_month)
            mate = by_id.get(dev.twin_of) if dev.twin_of else None
            if mate is not None:
                used += int(mate.traffic_rx_month) + int(mate.traffic_tx_month)
            if used >= int(dev.traffic_limit):
                for d in _pair(db, dev.id):
                    db.device_mask_apply(d, or_bits=bits.device_own)
                db.add_traffic_notified(client.id, f"dev_over:{dev.id}")
                n += 1
        climit = int(client.traffic_limit or 0)
        total = sum(int(d.traffic_rx_month) + int(d.traffic_tx_month) for d in devices)
        if climit and total >= climit + int(client.bonus_bytes or 0):
            db.client_mask_apply(client.id, or_bits=bits.client_total)
            for dev in devices:
                db.device_mask_apply(dev.id, or_bits=bits.device_total)
                n += 1
            db.add_traffic_notified(client.id, "cli_over")
    return n


def recheck(port: Pass, bits: Bits, db_path: str) -> dict[str, int]:
    """Пересчёт на собранной базе. {"expired": n, "traffic": n}."""
    db = port.open(db_path)
    try:
        before = {c.id for c in db.list_clients(include_service=False) if c.status == "expired"}
        port.check_expiry(db)                      # уведомления выбрасываются: уже уходили
        after = {c.id for c in db.list_clients(include_service=False) if c.status == "expired"}
        blocked = traffic(db, bits)
        return {"expired": len(after - before), "traffic": blocked}
    finally:
        db.close()
