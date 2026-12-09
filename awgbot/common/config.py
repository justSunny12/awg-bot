"""
config.py — пути установки и роль хоста для команд терминала.

Каталоги установки: корень настроек частей (`/etc/awg-bot`: `agent/`, `bot/`, `core/`) и
каталог состояния (`/var/lib/awg-bot`). Настроек модулей здесь нет: их читает агент своим
ядром (`agent/kernel/conf`) по объявлениям, а токен бота и администратор — не настройки
установки вовсе (файл окружения юнита бота пишет служба хоста, администратор — участник с
привязкой у агента).

Роль хоста — у службы хоста: ключ `AWG_CORE_ROLE` её файла окружения `core/core.env` под
корнем настроек. Читается при каждом вызове `role()`, а не на импорте: модуль берут команды
терминала, которым роль нужна для слов, а не для запуска.
"""
from __future__ import annotations

import os
from pathlib import Path

# Состояние и настройки вынесены из каталога кода: обновление кода их не трогает, а
# установщик работает по фиксированным путям. Для разработки и нестандартных установок
# путь переопределяет переменная окружения; без неё — путь установки, а если его нет
# (запуск из исходников) — каталог в корне репозитория (модуль лежит в awgbot/common/ →
# корень = parents[2]). Шаблоны поставки `conf/` разложены так же, как корень настроек.
BASE_DIR = Path(__file__).resolve().parents[2]


def _resolve_dir(env_var: str, fhs: str, dev: Path) -> Path:
    v = os.environ.get(env_var)
    if v:
        return Path(v)
    return Path(fhs) if Path(fhs).exists() else dev


ETC_DIR = _resolve_dir("AWG_BOT_ETC_DIR", "/etc/awg-bot", BASE_DIR / "conf")
DATA_DIR = _resolve_dir("AWG_BOT_DATA_DIR", "/var/lib/awg-bot", BASE_DIR / "data")
DB_PATH = DATA_DIR / "bot.db"
CORE_ENV = ETC_DIR / "core" / "core.env"
ROLE_KEY = "AWG_CORE_ROLE"


def role() -> str:
    """Роль хоста из файла окружения службы хоста (`server`, `gateway`) как записана; файла
    или ключа нет, файл не прочитать — пустая строка (не узнать). Строки `KEY=VALUE` — как их
    читает systemd: пустые и с `#` пропускаются, кавычки вокруг значения снимаются."""
    try:
        text = CORE_ENV.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        # не только «нет файла»: команда терминала не от root упирается в каталог core (0700),
        # и роль ей нужна для слов, а не для запуска — трассировка вместо них ни к чему
        return ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip() == ROLE_KEY:
            return value.strip().strip('"').strip("'")
    return ""


__all__ = ["BASE_DIR", "CORE_ENV", "DATA_DIR", "DB_PATH", "ETC_DIR", "ROLE_KEY", "role"]
