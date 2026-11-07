"""slots.py — слоты шлюзов: таблица и бит метки слота, политика слота."""

from __future__ import annotations


from awgbot.common import config

from . import backend, marking

# ── слоты шлюзов ──────────────────────────────────
# У каждого слота своя таблица и свой бит метки — только ради зонда резерва:
# трафик пользователей ходит по таблице фичи, куда указывает активный линк.

def slot_table(slot_id: int) -> int:
    return config.ROUTING_TABLE + int(slot_id)


def slot_mark(slot_id: int) -> int:
    return 1 << int(slot_id)


def ensure_slot_policy(slot_id: int, iface: str, via: str = "") -> None:
    """Таблица и правило слота: путь зонда резерва через ЕГО линк. Идемпотентно.
    `via` — шлюз маршрута для не-p2p интерфейса (veth запасного слота в зоне:
    иначе на каждый адрес назначения нужна запись ARP)."""
    marking._settled(f"политика слота {slot_id}",
                     backend.get().slot_put(config.ROUTING_TABLE, int(slot_id), iface, via or None))


def drop_slot_policy(slot_id: int, iface: str = "") -> None:
    """Снять таблицу и правило слота (слот убран). Отсутствие — не ошибка."""
    marking._settled(f"снятие политики слота {slot_id}", backend.get().slot_drop(config.ROUTING_TABLE, int(slot_id)))
