"""tg.py — часть пакета reserve (см. __init__): пул адресов Telegram (анонсы
сетей) и доставка вебхука бота основы на резерв (Т-РУ19, Т-РУ25). Правила —
как у пакета; пояс показа — аргументом `tz`."""
from __future__ import annotations

from datetime import tzinfo
from typing import Any

from awgbot.render.moment import parse_iso

from .fmt import _e, _n, _when


# ── пул адресов Telegram и вебхук (этап 7) ──────────────────────────────────

def tg_pool_stale(since: str, *, tz: tzinfo) -> str:
    """Т-РУ25: анонсы сетей Telegram не обновлялись."""
    at = _date(since, tz=tz)
    return ("⚠️ Анонсы сетей Telegram не обновлялись" + (f" с {at}" if at else "")
            + ": источник не отвечает — пул адресов для управления ботом прежний")


def tg_pool_core_lost(prefix: str) -> str:
    return (f"⚠️ Сеть <code>{_e(prefix)}</code> со страницы Bot API больше не анонсирует Telegram — пул её держит, "
            "но страница могла устареть")


def tg_pool_ok() -> str:
    return "🟢 Анонсы сетей Telegram снова обновляются"


def _date(iso: Any, *, tz: tzinfo) -> str:
    try:
        return parse_iso(iso, tz).strftime("%d.%m")
    except (ValueError, TypeError):
        return ""


def webhook_stalled_reserve(primary: str, since: str, error: str, port: int, *, tz: tzinfo) -> str:
    """Т-РУ19 админу резерва: Telegram не доставляет обновления бота основы сюда."""
    return (f"⚠️ Telegram не доставляет обновления бота {_n(primary)} на этот сервер с {_when(since, tz=tz)}: "
            f"<code>{_e(error)}</code> — проверь, открыт ли у хостинга порт <code>{int(port)}</code>")


def webhook_foreign_reserve(primary: str) -> str:
    """Админу резерва: вебхук бота основы больше не у её бота здесь — Telegram забрала основа."""
    return (f"⚠️ Управление ботом {_n(primary)} вернулось на основной сервер: гостевой экземпляр остановлен и больше не "
            "обрабатывает запросы")


def webhook_restored_reserve(primary: str) -> str:
    return f"🟢 Доставка обновлений бота {_n(primary)} восстановлена"
