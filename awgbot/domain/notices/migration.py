"""migration.py — часть пакета notices (см. __init__): поздравление
пользователю с первым подключением по новым настройкам и доклад админу о
готовности переезда."""

from __future__ import annotations

from awgbot.render import migration as _render


migration_hello = _render.migration_hello


def migration_ready(p) -> str:
    """Все живые переехали (слова — render/migration)."""
    return _render.migration_ready(p.clients_done, p.clients_total, p.devices_done, p.devices_total)
