"""layout.py — раскладка хранилища и диска гостевого экземпляра: какие файлы и под какими именами кладёт процесс
открытия и читает гостевой экземпляр.

Хранилище гостя (в памяти, корень называет сборка: `take.proc.model.ProcPaths.store`) — имена относительно корня,
сегменты `[A-Za-z0-9_.-]` без `..`; имя из пакета второй стороны путём не становится никогда:
- база гостя — `DB`; ключ пакета (hex, 0600) — `K`: им гость пишет свой журнал и снимок базы;
- `PKG_META` — JSON `{"pkg_gen", "opened_at", "db_at", "ttl"}`: поколение пакета, момент открытия, момент базы
  снимка (база не из снимка — пусто), TTL записи основы (пауза гостя перед «переподключи VPN»; не известен — 0);
- `WEBHOOK` — JSON `{"port", "path", "secret", "key", "cert", "host"}`: вебхук гостя (путь и секрет — случайные,
  сертификат делает служба хоста); `TG_POOL` — JSON `{"pool": [подсеть, …]}`: пул адресов Telegram слушателя
  (секретов нет, 0644); `UI` — часть интерфейса бота основы (непрозрачные байты; нет — бот рисует меню заново);
- `ENV` — файл окружения бота гостя: строка `BOT_TOKEN=<токен бота основы>`;
- настройки — файлами раскладки частей каталога настроек (`common.conflayout`: `agent/<файл>.yaml`,
  `bot/<файл>.yaml`) из частей пакета, дополненные ключами гостя; кэш списков РФ-доступа — `list_name(вид)`;
- `CLONES` — каталог конфигов клонов (кладёт служба хоста); `DNSMASQ_RF` — конфиг резолвера РФ-доступа гостя,
  `DNSMASQ_UNIT` — его служба (без «.service»);
- отметки `STALE_MARKS` — отметки обслуживания (`tg_take` — «ставить вебхук», кладёт служба хоста по слову
  процесса открытия или бота резерва; `hook_foreign`, `hook_set` — пишет гость): процесс открытия стирает прежние;
- свежее монтирование — только пустые каталоги `FRESH` (иное при ручном запуске процесса — отказ до записи).

Диск гостя (корень — каталог диска гостя у сборки): `DISK_REP` — снимок базы под ключом пакета (пишет гость, процесс
открытия читает как данные), `DISK_JRN` — каталог журнала данных гостя.
"""
from __future__ import annotations

import re
from typing import Final

# хранилище гостя
DB: Final = "data/bot.db"
K: Final = "k"
PKG_META: Final = "pkg.json"
WEBHOOK: Final = "webhook.json"
TG_POOL: Final = "tg_pool.json"
UI: Final = "ui.part"
ENV: Final = "bot/bot.env"
CLONES: Final = "awg"
DNSMASQ_RF: Final = "dnsmasq-rf.conf"
DNSMASQ_UNIT: Final = "awg-bot-guest-dns"
STALE_MARKS: Final = ("tg_take", "hook_foreign", "hook_set")
FRESH: Final = frozenset({"data", "conf", "awg"})

# диск гостя
DISK_REP: Final = "rep.bin"
DISK_JRN: Final = "jrn"

LIST_KIND: Final = re.compile(r"[a-z0-9_]{1,32}")


def list_name(kind: str) -> str | None:
    """Файл кэша списков РФ-доступа вида `kind`; вид не по форме — `None` (не кладётся)."""
    return f"data/routing-{kind}.lst" if LIST_KIND.fullmatch(kind) else None


__all__ = ["CLONES", "DB", "DISK_JRN", "DISK_REP", "DNSMASQ_RF", "DNSMASQ_UNIT", "ENV", "FRESH", "K", "LIST_KIND",
           "PKG_META", "STALE_MARKS", "TG_POOL", "UI", "WEBHOOK", "list_name"]
