"""
conflayout.py — раскладка настроек по каталогам частей: ключ настроек → файл каталога
части и путь в нём.

Ключ в коде остаётся прежним — «основа.путь», где основа — имя файла настроек прежних
выпусков без расширения (`app.routing.enabled`, `limits.traffic_bonus_gb`); файл каталога
части находит эта таблица. Строка — (основа, путь в прежнем файле, файл части, путь в
нём); пустой путь — файл целиком. Строка покрывает свой путь и всё под ним: ключ
`app.routing.failover.enabled` лежит там же, где раздел `routing.failover`. Пути одной
основы не вложены друг в друга, поэтому ключ находит не больше одной строки.

Внутри файла части ключ лежит под тем же путём, что в прежнем файле: раздел общего файла
установки (основа `app`) переезжает разделом (`routing.enabled` — в `agent/routing.yaml` тоже
`routing.enabled`), файл бизнес-правил — файлом; тихие часы и тумблеры уведомлений (аварии
на e-mail, события пользователей администратору) — разделами `agent/notifications.yaml`: их
объявляет и читает агент (решает, выпускать ли событие и слать ли письмо; тихие часы едут в
копию настроек шлюза), тихие часы исполняет бот.
Раздел маршрутизации делится по ключам: РФ-доступ и списки — `agent/routing.yaml`,
пробы шлюзов, переключение, линки, локальные сети и SMB в туннеле — `agent/gateways.yaml`.

У каждого объявленного ключа (кроме секретных — их файлы окружения таблица не знает)
строка есть и ведёт в файл его объявления; строки без объявленного ключа нет (сторожа в
тестах).

Модуль — только данные и чистые функции над ними: файлы читает и пишет ядро настроек
агента (`agent/kernel/conf`), перечень файлов берёт резервная копия (`agent/backups`).
"""
from __future__ import annotations

from typing import Final

Row = tuple[str, str, str, str]

_NET: Final = "agent/network.yaml"
_RT: Final = "agent/routing.yaml"
_GW: Final = "agent/gateways.yaml"
_SCH: Final = "agent/schedule.yaml"

ROUTING_RF: Final = ("enabled", "gw_interface", "client_subnet", "table", "fwmark", "lists_home_urls",
                     "lists_refresh_hours", "user_domains_max", "denylist")
ROUTING_GW: Final = ("probe_targets", "probe_port", "probe_seconds", "probe_idle_multiplier", "failover",
                     "link_ports", "link_cidrs", "gateways_max", "lan_space", "link_channel_port", "smb_tunnel")

ROWS: Final[tuple[Row, ...]] = (
    # сеть, интерфейс, конфиги устройств, файервол хоста
    ("app", "awg", _NET, "awg"),
    ("app", "network", _NET, "network"),
    ("app", "client_config", _NET, "client_config"),
    ("app", "firewall", _NET, "firewall"),
    ("app", "online_handshake_seconds", _NET, "online_handshake_seconds"),
    # РФ-доступ и списки
    *(("app", f"routing.{k}", _RT, f"routing.{k}") for k in ROUTING_RF),
    # шлюзы: на сервере — пробы, переключение, линки, локальные сети; на шлюзе — его раздел
    *(("app", f"routing.{k}", _GW, f"routing.{k}") for k in ROUTING_GW),
    ("app", "gateway", _GW, "gateway"),
    # пороги алертов
    ("app", "monitoring", "agent/monitoring.yaml", "monitoring"),
    # расписание и история; пояс показа — здесь же
    ("app", "timezone", _SCH, "timezone"),
    ("app", "scheduler", _SCH, "scheduler"),
    ("app", "misfire_grace", _SCH, "misfire_grace"),
    ("app", "history", _SCH, "history"),
    # файлы бизнес-правил и обновлений — как есть
    ("subscription", "", "agent/subscription.yaml", ""),
    ("limits", "", "agent/limits.yaml", ""),
    ("grace", "", "agent/grace.yaml", ""),
    ("pause", "", "agent/pause.yaml", ""),
    ("updates", "", "agent/updates.yaml", ""),
    ("resource_alerts", "", "agent/resource_alerts.yaml", ""),
    ("email", "", "agent/mail.yaml", ""),
    # тихие часы — у агента: объявляет `notify.eventq`, звук сообщения выбирает бот по его чтению
    ("quiet_hours", "", "agent/notifications.yaml", "quiet_hours"),
    # тумблеры уведомлений — у агента: их объявляют и читают модули агента (`notify.mail`, `traffic`, …)
    ("notifications", "", "agent/notifications.yaml", "notifications"),
)


def _covers(row_path: str, path: str) -> bool:
    return not row_path or path == row_path or path.startswith(row_path + ".")


def _join(head: str, tail: str) -> str:
    return f"{head}.{tail}" if head and tail else head or tail


def _find(stem: str, path: str) -> tuple[str, str]:
    for r_stem, r_path, r_file, r_key in ROWS:
        if r_stem == stem and _covers(r_path, path):
            return r_file, _join(r_key, path[len(r_path):].lstrip("."))
    wider = any(r_stem == stem for r_stem, *_ in ROWS)
    raise KeyError(f"{stem}.{path}: ключ шире строки раскладки — раздел делится между файлами" if wider
                   else f"{stem}.{path}: строки раскладки нет")


def locate(key: str) -> tuple[str, str]:
    """Файл части и путь в нём для ключа настроек «основа.путь». `KeyError` — строки нет
    или ключ шире строки (раздел, который делится между файлами: `app.routing`)."""
    stem, _, path = key.partition(".")
    if not stem or not path:
        raise KeyError(f"{key!r}: ключ — «основа.путь»")
    return _find(stem, path)


def files(stem: str | None = None) -> tuple[str, ...]:
    """Файлы частей с настройками (все или одной основы) — по порядку таблицы."""
    return tuple(dict.fromkeys(r[2] for r in ROWS if stem is None or r[0] == stem))


def stems_of(name: str) -> tuple[str, ...]:
    """Основы, ключи которых лежат в файле части."""
    return tuple(dict.fromkeys(r[0] for r in ROWS if r[2] == name))
