"""snaps.py — снимок всех не вставших устройств для ссылки «и ещё N» в отчёте о восстановлении.

Отчёт показывает первые не вставшие устройства (`render.restore.LOST_SHOWN`), остальное — «… и ещё N»; весь
список кладётся снимком в хранилище бота, и хвост в тексте отчёта становится ссылкой на него (метку «-n»
ставит сборка уведомления), а сам отчёт остаётся в чате. Снимок — только когда в тексте вошли не все. Строки —
те же, что в тексте; профиль в строке — ссылкой на его карточку (адрес экрана без метки «-n»: экран снимка сам
открыт новым сообщением, ссылки внутри него ведут на месте меню).

Функция синхронная над `Db`: из цикла событий — через `Db.run`.
"""
from __future__ import annotations

from datetime import datetime, tzinfo
from typing import Any, Callable, Mapping

from awgbot.bot.lists import snapshot
from awgbot.bot.store import Db
from awgbot.proto import events as ev
from awgbot.render import restore
from awgbot.render.events import ref, resolve_refs
from awgbot.render.words import entity, esc_blank, esc_q, nth



def _lost(fields: Mapping[str, Any], href: Callable[[str, int], str | None]) -> list[str]:
    profiles, addresses = list(fields.get("lost_profiles") or []), list(fields.get("lost_addresses") or [])
    out = []
    for i, device in enumerate(list(fields.get("lost_devices") or [])):
        pid, name = entity(nth(profiles, i, None))
        client = ref("profile", pid, esc_q(name)) if pid else esc_blank(name)
        out.append(resolve_refs(restore.lost_row(device, client, nth(addresses, i)), href))
    return out


def lost_rows(db: Db, username: str, kind: str, fields: Mapping[str, Any], chat: int, *,
              href: Callable[[str, int], str | None], now: datetime, tz: tzinfo) -> str:
    """Адрес снимка не вставших устройств (`https://t.me/<бот>?start=<снимок>`, без метки «-n») для
    `compose.note(more=…)` или пусто (не отчёт о восстановлении, все вошли в текст, нет имени бота, снимок не
    записался)."""
    if kind != ev.evt_backup_restore_done:
        return ""
    devices = list(fields.get("lost_devices") or [])
    if len(devices) <= restore.LOST_SHOWN:
        return ""
    param = snapshot.keep(db, username, chat, restore.LOST_TITLE, _lost(fields, href), now=now, tz=tz)
    return f"https://t.me/{username}?start={param}" if param else ""


__all__ = ["lost_rows"]
