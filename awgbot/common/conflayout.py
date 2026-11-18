"""
conflayout.py — раскладка настроек по каталогам частей: ключ настроек → файл каталога
части и путь в нём.

Ключ в коде остаётся прежним — «основа.путь», где основа — имя прежнего файла каталога
`conf/` без расширения (`app.routing.enabled`, `limits.traffic_bonus_gb`); файл нового
каталога находит эта таблица. Строка — (основа, путь в прежнем файле, файл части, путь в
нём); пустой путь — файл целиком. Строка покрывает свой путь и всё под ним: ключ
`app.routing.failover.enabled` лежит там же, где раздел `routing.failover`. Пути одной
основы не вложены друг в друга, поэтому ключ находит не больше одной строки.

Внутри файла части ключ лежит под тем же путём, что в прежнем файле: раздел `app.yaml`
переезжает разделом (`routing.enabled` — в `agent/routing.yaml` тоже `routing.enabled`),
файл бизнес-правил — файлом, а файлы показа — разделами одного `bot/display.yaml`; тихие часы и
тумблеры уведомлений (аварии на e-mail, события пользователей администратору) — разделами
`agent/notifications.yaml`: их объявляет и читает агент (решает, выпускать ли событие и слать ли
письмо; тихие часы едут в копию настроек шлюза), тихие часы исполняет бот.
Раздел маршрутизации делится по ключам: РФ-доступ и списки — `agent/routing.yaml`,
пробы шлюзов, переключение, линки, локальные сети и SMB в туннеле — `agent/gateways.yaml`.
Пути хоста (`awg.conf_dir`, `routing.dnsmasq_*`, `gateway.conf_dir`, `gateway.unit`) пока
лежат у агента рядом со своим разделом: их читает код агента, и пока читает — им место
там же, где остальной раздел.

Каталоги частей — соседи прежнего каталога `conf/` (`/etc/awg-bot/agent`,
`/etc/awg-bot/bot`). Раскладка по частям действует, когда рядом с `conf/` есть каталог
агента; иначе всё читается прежним каталогом, как раньше. Ключ без строки здесь в
раскладке по частям не читается и не пишется — у каждого ключа, который читает код,
строка есть (сторож в тестах).

Модуль — только данные и чистые функции над ними: файлы читают и пишут модуль
настроек, фасад конфигурации и таблица пакета переезда.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

Row = tuple[str, str, str, str]

PARTS: Final = ("agent", "bot")               # каталоги частей рядом с прежним `conf/`
LEGACY_DIR: Final = "conf"                    # прежний каталог: все файлы настроек в одном месте

_NET: Final = "agent/network.yaml"
_RT: Final = "agent/routing.yaml"
_GW: Final = "agent/gateways.yaml"
_SCH: Final = "agent/schedule.yaml"
_DISPLAY: Final = "bot/display.yaml"

ROUTING_RF: Final = ("enabled", "gw_interface", "client_subnet", "table", "fwmark", "lists_home_urls",
                     "lists_refresh_hours", "user_domains_max", "denylist", "dnsmasq_conf", "dnsmasq_service")
ROUTING_GW: Final = ("probe_targets", "probe_port", "probe_seconds", "probe_idle_multiplier", "failover",
                     "link_ports", "link_cidrs", "gateways_max", "lan_space", "link_channel_port", "smb_tunnel")

ROWS: Final[tuple[Row, ...]] = (
    # сеть, интерфейс, конфиги устройств, файервол хоста; роль и признак гостя — здесь же
    ("app", "role", _NET, "role"),
    ("app", "guest", _NET, "guest"),
    ("app", "awg", _NET, "awg"),
    ("app", "network", _NET, "network"),
    ("app", "client_config", _NET, "client_config"),
    ("app", "firewall", _NET, "firewall"),
    ("app", "online_handshake_seconds", _NET, "online_handshake_seconds"),
    ("app", "missing_sweeps_threshold", _NET, "missing_sweeps_threshold"),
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
    # файлы бизнес-правил, резерва и обновлений — как есть
    ("subscription", "", "agent/subscription.yaml", ""),
    ("limits", "", "agent/limits.yaml", ""),
    ("grace", "", "agent/grace.yaml", ""),
    ("pause", "", "agent/pause.yaml", ""),
    ("reserve", "", "agent/reserve.yaml", ""),
    ("updates", "", "agent/updates.yaml", ""),
    ("resource_alerts", "", "agent/resource_alerts.yaml", ""),
    ("email", "", "agent/mail.yaml", ""),
    # тихие часы — у агента: объявляет `notify.eventq`, звук сообщения выбирает бот по его чтению
    ("quiet_hours", "", "agent/notifications.yaml", "quiet_hours"),
    # тумблеры уведомлений — у агента: их объявляют и читают модули агента (`notify.mail`, `traffic`, …)
    ("notifications", "", "agent/notifications.yaml", "notifications"),
    # показ — один файл бота, по разделу на прежний файл
    ("bot_identity", "", _DISPLAY, "bot_identity"),
)

ENV: Final = "env"                            # прежний файл окружения установки
# переменная окружения (или начало имени — у токенов ботов слотов) → файл части; номер
# администратора не переезжает никуда: он — участник с привязкой
ENV_ROWS: Final[tuple[tuple[str, str], ...]] = (
    ("BOT_TOKEN", "bot/bot.env"),
    ("GW_BOT_TOKEN_", "agent/secrets.env"),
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


def place(source: str, key: str) -> tuple[str, str]:
    """То же для пары «файл прежнего каталога, ключ в нём» (`app.yaml`, `routing.enabled`;
    пустой ключ — файл целиком; `env` — переменная окружения)."""
    if source == ENV:
        for name, target in ENV_ROWS:
            if key == name or (name.endswith("_") and key.startswith(name)):
                return target, key
        raise KeyError(f"{source}:{key}: строки раскладки нет")
    if not source.endswith(".yaml"):
        raise KeyError(f"{source}: не файл настроек")
    return _find(source[:-len(".yaml")], key)


def stems() -> tuple[str, ...]:
    """Основы ключей, которые знает таблица."""
    return tuple(dict.fromkeys(r[0] for r in ROWS))


def files(stem: str | None = None) -> tuple[str, ...]:
    """Файлы частей с настройками (все или одной основы) — по порядку таблицы."""
    return tuple(dict.fromkeys(r[2] for r in ROWS if stem is None or r[0] == stem))


def stems_of(name: str) -> tuple[str, ...]:
    """Основы, ключи которых лежат в файле части."""
    return tuple(dict.fromkeys(r[0] for r in ROWS if r[2] == name))


_MISS: Final = object()


def _walk(obj: Any, path: str) -> Any:
    for seg in path.split(".") if path else ():
        if not isinstance(obj, dict) or seg not in obj:
            return _MISS
        obj = obj[seg]
    return obj


def _put(into: dict[str, Any], path: str, value: Any) -> None:
    *head, last = path.split(".")
    for seg in head:
        nxt = into.get(seg)
        if not isinstance(nxt, dict):
            nxt = into[seg] = {}
        into = nxt
    into[last] = value


def assemble(stem: str, contents: Mapping[str, Any]) -> Any:
    """Прежний файл основы `stem`, собранный из содержимого файлов частей
    (`{файл части: разобранное}`): то, что прочёл бы прежний каталог. Чего в файлах нет —
    того нет; ключи файлов частей вне таблицы не видны. Файл целиком, которого нет или
    который не словарь, — пустой словарь."""
    out: dict[str, Any] = {}
    for r_stem, r_path, r_file, r_key in ROWS:
        if r_stem != stem:
            continue
        val = _walk(contents.get(r_file, _MISS), r_key)
        if val is _MISS:
            continue
        if r_path:
            _put(out, r_path, val)
        elif isinstance(val, dict):
            out = {**val, **out}
    return out


def split(stem: str, data: Any) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Обратно: прежний файл основы → (`{файл части: его доля}`, остаток без строки в
    таблице — то, что раскладка не знает и не переносит молча)."""
    placed: dict[str, dict[str, Any]] = {}
    rest: dict[str, Any] = {}
    if not isinstance(data, dict):
        return placed, rest
    rows = [r for r in ROWS if r[0] == stem]

    def walk(obj: dict[str, Any], prefix: str, rest_at: dict[str, Any]) -> None:
        for k, v in obj.items():
            path = _join(prefix, str(k))
            row = next((r for r in rows if _covers(r[1], path)), None)
            if row is not None:
                _put(placed.setdefault(row[2], {}), _join(row[3], path[len(row[1]):].lstrip(".")), v)
            elif isinstance(v, dict) and any(r[1].startswith(path + ".") for r in rows):
                sub: dict[str, Any] = {}
                walk(v, path, sub)
                if sub:
                    rest_at[str(k)] = sub
            else:
                rest_at[str(k)] = v

    walk(data, "", rest)
    return placed, rest


def parts_root(conf_dir: str | Path) -> Path | None:
    """Корень каталогов частей, если настройки разложены по ним: рядом с прежним каталогом
    `conf/` есть каталог агента. `None` — прежняя раскладка (всё в `conf_dir`). Каталог
    с другим именем — всегда прежняя раскладка: временный каталог настроек не наткнётся
    на случайного соседа."""
    d = Path(conf_dir)
    if d.name != LEGACY_DIR:
        return None
    root = d.parent
    return root if (root / PARTS[0]).is_dir() else None


def part_dirs(root: Path) -> tuple[Path, ...]:
    """Каталоги частей, которые есть на диске (у шлюза без бота каталога бота нет)."""
    return tuple(root / p for p in PARTS if (root / p).is_dir())
