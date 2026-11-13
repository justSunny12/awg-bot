"""href.py — адреса ссылок-меток события в Telegram.

Шаблон события ставит на место ссылки метку «вид:номер» (`render.ref`); какой у
неё адрес — знает интерфейс. Экраны бота сервера — `https://t.me/<бот>?start=…`
(имя бота ещё не известно — ссылки нет, остаётся текст); чат другого бота (бот
шлюза слота, бот сервера у шлюза) — `https://t.me/<имя>`; снимок списка, который место
выпуска записало в хранилище бота, — экран «весь список» по его ключу (метка несёт
ключ числом, `listlink.snap_ref`); человек — по имени его
аккаунта, пока имени нет — `tg://user?id=…` (у постороннего такая ссылка молча
превращается в текст, поэтому она запасная). Чего нет — того нет: метка без
адреса остаётся текстом.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Final

from awgbot.common import listlink

# вид метки → начало параметра /start у ссылки на экран бота сервера
START: Final = {"slot": "gw-", "profile": "cl-", "device": "dev-", "drift": "list-drift-"}
_BOT: Final = re.compile(r"[A-Za-z0-9_]{3,64}")
_ACCOUNT: Final = re.compile(r"[0-9]{1,19}")

Href = Callable[[str, int], "str | None"]


def _bot_chat(identity: Any) -> str | None:
    user = str((identity or {}).get("username") or "") if isinstance(identity, dict) else ""
    return f"https://t.me/{user}" if _BOT.fullmatch(user) else None


def _person(handle: object, account: object) -> str | None:
    user = str(handle or "").lstrip("@")
    if _BOT.fullmatch(user):
        return f"https://t.me/{user}"
    return f"tg://user?id={int(str(account))}" if _ACCOUNT.fullmatch(str(account or "")) else None


def _card(services: Any, slot: int) -> bool:
    """У слота есть карточка в боте сервера: слот заведён и за ним устройство."""
    if slot <= 0:
        return False
    look = getattr(getattr(services, "db", None), "gateway", None)
    if look is None:
        return True                                    # перечня слотов у сборки нет — ссылка по прежнему правилу
    try:
        row = look(slot)
    except Exception:                                  # noqa: BLE001 — не прочитано: без ссылки не оставляем
        return True
    return row is not None and bool(getattr(row, "device_id", None))


def of(services: Any) -> Href:
    """Адреса меток над сборкой этого процесса. Чтения — из нити (база)."""
    def href(kind: str, ident: int) -> str | None:
        if kind in START:
            if kind in ("slot", "drift") and not _card(services, int(ident)):
                return None                            # у слота без устройства (виртуального, снятого) карточки нет
            bot = str(getattr(services, "bot_username", "") or "")
            return f"https://t.me/{bot}?start={START[kind]}{int(ident)}" if _BOT.fullmatch(bot) else None
        if kind == "snap":                             # снимок списка в хранилище бота: номер метки — его ключ
            key = listlink.snap_key(int(ident))
            bot = str(getattr(services, "bot_username", "") or "")
            return f"https://t.me/{bot}?start={listlink.build('snap', key=key)}" if key and _BOT.fullmatch(bot) else None
        if kind == "gateway_bot":                      # бот шлюза слота `ident`
            identity = getattr(services, "gw_bot_identity", None)
            return _bot_chat(identity(int(ident))) if identity is not None and ident else None
        if kind == "server_bot":                       # у шлюза: бот его сервера
            server = getattr(services, "link_server_bot", None)
            return _bot_chat(server()) if server is not None else None
        if kind == "profile_tg":                       # человек профиля `ident`
            client = services.db.get_client(int(ident)) if ident else None
            if client is None:
                return None
            return _person(getattr(client, "tg_username", ""), getattr(client, "tg_id", ""))
        if kind == "participant_tg":                   # участник `ident`
            try:
                who = services.agent.identity.get(int(ident))
            except Exception:                          # noqa: BLE001 — участника больше нет
                return None
            for b in who.bindings:
                if b.provider == "telegram":
                    return _person(b.handle, b.subject)
            return None
        return None
    return href
