"""snaps.py — снимок «весь список» для кнопки уведомления.

Отчёт о восстановлении показывает первые не вставшие устройства (`render.restore.LOST_SHOWN`), остальное —
«и ещё N»; весь список кладётся снимком в хранилище бота, кнопка `open:lost_rows` ведёт на него. Снимок —
только когда в тексте вошли не все: иначе кнопка вела бы на тот же список. Строки — те же, что в тексте;
профиль в строке — ссылкой на его карточку (адрес экрана без метки «-n»: экран снимка сам открыт новым
сообщением, ссылки внутри него ведут на месте меню).

Функция синхронная над `Db`: из цикла событий — через `Db.run`.
"""
from __future__ import annotations

from datetime import datetime, tzinfo
from typing import Any, Callable, Mapping

from awgbot.bot.lists import snapshot
from awgbot.bot.store import Db
from awgbot.render import restore
from awgbot.render.events import ref, resolve_refs
from awgbot.render.words import entity, esc_blank, esc_q, nth

LOST_ROWS = "open:lost_rows"


def _lost(fields: Mapping[str, Any], href: Callable[[str, int], str | None]) -> list[str]:
    profiles, addresses = list(fields.get("lost_profiles") or []), list(fields.get("lost_addresses") or [])
    out = []
    for i, device in enumerate(list(fields.get("lost_devices") or [])):
        pid, name = entity(nth(profiles, i, None))
        client = ref("profile", pid, esc_q(name)) if pid else esc_blank(name)
        out.append(resolve_refs(restore.lost_row(device, client, nth(addresses, i)), href))
    return out


def lost_rows(db: Db, username: str, actions: tuple[str, ...], fields: Mapping[str, Any], chat: int, *,
              href: Callable[[str, int], str | None], now: datetime, tz: tzinfo) -> str:
    """Параметр `/start` снимка не вставших устройств или пусто (действия нет, все вошли в текст, нет имени
    бота, снимок не записался)."""
    if LOST_ROWS not in actions:
        return ""
    devices = list(fields.get("lost_devices") or [])
    if len(devices) <= restore.LOST_SHOWN:
        return ""
    return snapshot.keep(db, username, chat, restore.LOST_TITLE, _lost(fields, href), now=now, tz=tz)


__all__ = ["LOST_ROWS", "lost_rows"]
