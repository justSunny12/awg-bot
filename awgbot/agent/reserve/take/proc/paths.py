"""paths.py — файлы, с которыми процесс открытия работает сам, и имена файлов хранилища гостя.

Пути называет вход программы (в работе — пути хоста, в тестах — под временным корнем); имена файлов внутри хранилища
— только отсюда: имя из пакета второй стороны путём не становится (настройки ложатся по раскладке частей
`common/conflayout`, списки — по виду, прошедшему проверку имени).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True)
class ProcPaths:
    """`pkg` — принятый пакет второй стороны (`reserve/guest.pkg` каталога данных агента, на чтение); `keep_jrn` —
    каталог её журнала у этого сервера (`reserve/jrn`, на чтение); `store` — хранилище гостя (корень, в который
    процесс пишет); `rep` — снимок базы гостя `rep.bin` на диске гостя (каталог пишет гость: читается как данные, без
    следования ссылкам); `guest_jrn` — журнал данных гостя на его диске (чужой каталог: только чтение сборщиком)."""
    pkg: str
    keep_jrn: str
    store: str
    rep: str
    guest_jrn: str


# хранилище гостя: имена, которые знает процесс открытия
DB: Final = "data/bot.db"                       # база гостя
K: Final = "k"                                  # ключ пакета (hex, 0600) — гостю: записи журнала и снимок под ним
PKG_META: Final = "pkg.json"                    # поколение пакета, момент открытия, момент базы снимка, TTL записи
WEBHOOK: Final = "webhook.json"                 # порт, путь, секрет, сертификат вебхука гостя
TG_POOL: Final = "tg_pool.json"                 # пул адресов Telegram для слушателя вебхука (секретов нет)
UI: Final = "ui.part"                           # часть интерфейса бота (непрозрачные байты): гость отдаёт её боту
ENV: Final = "bot/bot.env"                      # токен бота основы — файл окружения бота гостя
CLONES: Final = "awg"                           # каталог конфигов клонов (кладёт служба хоста)
DNSMASQ_RF: Final = "dnsmasq-rf.conf"           # конфиг резолвера РФ-доступа гостя
DNSMASQ_UNIT: Final = "awg-bot-guest-dns"       # служба резолвера зоны — без «.service»: суффикс дописывают сами
# отметки прошлого обслуживания — не этому открытию
STALE_MARKS: Final = ("tg_take", "hook_foreign", "hook_set")
# хранилище, только что смонтированное заново: пустые каталоги скрипта зоны (ручной запуск на ином — отказ)
FRESH: Final = frozenset({"data", "conf", "awg"})
LIST_KIND: Final = re.compile(r"[a-z0-9_]{1,32}")


def list_name(kind: str) -> str | None:
    """Файл кэша списков РФ-доступа вида `kind`; вид не по форме — `None` (не кладётся)."""
    return f"data/routing-{kind}.lst" if LIST_KIND.fullmatch(kind) else None


__all__ = ["CLONES", "DB", "DNSMASQ_RF", "DNSMASQ_UNIT", "ENV", "FRESH", "K", "PKG_META", "ProcPaths", "STALE_MARKS",
           "TG_POOL", "UI", "WEBHOOK", "list_name"]
