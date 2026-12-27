"""words.py — мелкие помощники слов, общие у шаблонов событий: экранирование
прежними способами, дни словами, версия с буквой, шлюз в кавычках с подписью,
ссылка на сущность из поля-ссылки и адреса меток по прежнему правилу, момент
из поля и момент показа, поля события.

Экранирований три — не небрежность: прежние тексты профилей и устройств
экранировали имя без кавычек (`esc`), тексты бота — с кавычками (`esc_q`),
тексты копий, шлюзов и маршрутизации — без кавычек и с пустым вместо отсутствующего
(`esc_blank`). Слова переезжают байт в байт, поэтому каждая функция слов берёт
тот, которым пользовалась прежде.

Шаблон знает только поля события и пояс показа; «сейчас» (где год показывается
только не текущий) — момент показа, его берёт `now(tz)`. Ссылки на экраны бота
шаблон ставит метками (`ref`); прежняя функция с именем бота получает адреса
тем же правилом, что и раньше (`t_me`).
"""
from __future__ import annotations

import html
import re
from datetime import datetime, tzinfo
from typing import Any, Callable, Final, Mapping, cast

from awgbot.render import moment
from awgbot.render.events import Shown, ref, resolve_refs
from awgbot.render.units import plural_ru

# хост занят: идёт установка или задание службы хоста — одни слова у ступени обновления сервера и шлюза, ждавшей
# свободы весь срок, и у запуска восстановления
NAMELESS: Final = "без имени"
OCCUPIED: Final = "занят: хост выполняет другое действие"
# служба хоста отказала (занятость не прочитана, ступень не принята) — одни слова у ролей
HOST_REFUSED: Final = "служба хоста отказала"
# вид метки → начало параметра /start у ссылки на экран бота сервера
_START: Final = {"slot": "gw-", "profile": "cl-", "device": "dev-"}
_BOT: Final = re.compile(r"[A-Za-z0-9_]{3,64}")


def esc(s: object) -> str:
    """Имя в разметке: `&`, `<`, `>` — сущностями, кавычки как есть."""
    return html.escape(str(s), quote=False)


def esc_q(s: object) -> str:
    """Имя в разметке вместе с кавычками (так экранируют тексты бота)."""
    return html.escape(str(s))


def days(n: int) -> str:
    """«1 день», «3 дня», «14 дней»."""
    return f"{n} {plural_ru(n, 'день', 'дня', 'дней')}"


def name_of(value: object) -> str:
    """Имя из поля-ссылки `{id, name}` на момент события; у записи без имени (пир, заведённый не ботом) — словом: имя по
    умолчанию подставляет экран по карточке, а в событии её нет."""
    return str(value["name"]) or NAMELESS if isinstance(value, Mapping) else ""


def link(kind: str, value: object, text: str) -> str:
    """Метка ссылки на сущность из поля-ссылки; `text` — уже размеченный текст."""
    ident = value["id"] if isinstance(value, Mapping) else 0
    return ref(kind, int(ident), text)


def num(s: Shown, name: str, default: int = 0) -> int:
    """Число из поля; необязательного поля нет — `default`."""
    value = s.get(name)
    return default if value is None else int(cast(int, value))


def items(s: Shown, name: str) -> list[object]:
    """Перечень из поля; необязательного поля нет — пусто."""
    value = s.get(name)
    return list(value) if isinstance(value, (list, tuple)) else []


def text(s: Shown, name: str, default: str = "") -> str:
    """Строка из поля; необязательного поля нет — `default`."""
    value = s.get(name)
    return default if value is None else str(value)


def when(s: Shown, name: str) -> datetime:
    """Момент из поля — в поясе показа."""
    return moment.parse_iso(str(s.fields[name]), s.tz)


def when_or_none(s: Shown, name: str) -> datetime | None:
    """Необязательный момент: нет поля — `None`."""
    value = s.get(name)
    return None if value is None else moment.parse_iso(str(value), s.tz)


def at_of(s: Shown) -> datetime:
    """Момент события (опора показа дат: текущий год и месяц — его)."""
    return when(s, "at")


OS_SHOWN: Final = 200                    # знаков текста системы в строке уведомления


def os_line(s: Shown, name: str = "os") -> str:
    """Текст ошибки системы (поле вида `os_text`) — отдельной моноширинной строкой, обрезанной до
    `OS_SHOWN` знаков; поля нет — пусто."""
    value = text(s, name).strip()
    if not value:
        return ""
    cut = value if len(value) <= OS_SHOWN else value[:OS_SHOWN - 1] + "…"
    return f"<code>{html.escape(cut, quote=False)}</code>"


def lines(*parts: str) -> str:
    """Строки уведомления по порядку, пустые пропускаются (необязательная строка текста системы и т. п.)."""
    return "\n".join(x for x in parts if x)


def esc_blank(s: Any) -> str:
    """Подстановка в размеченный текст: пусто и отсутствующее — пусто, кавычки как есть."""
    return html.escape(str(s or ""), quote=False)


def ver(v: Any) -> str:
    """Версия с буквой v: голое «2.4.2.8» Telegram принимает за IP-адрес и
    рисует ссылкой. Теги релизов уже с буквой — не удваиваем."""
    v = str(v or "").strip()
    return v if v.startswith("v") else f"v{v}"


def now(tz: tzinfo) -> datetime:
    """Момент показа в поясе показа: по нему решается, нужен ли год у даты."""
    return datetime.now(tz)


def gw_ref(name: str, label: str = "", *, slot: int = 0) -> str:
    """«Шлюз 2» (дача): имя — меткой ссылки на карточку слота, если слот есть
    (`slot` 0 — снят: ссылки нет); без имени — «шлюз N»."""
    shown = esc_blank(name) or (f"шлюз {slot}" if slot else "шлюз")
    if slot:
        shown = ref("slot", int(slot), shown)
    return f"«{shown}»" + (f" ({esc_blank(label)})" if label else "")


def said_by(slot: int, name: str = "", label: str = "", gone: bool = False) -> str:
    """Первая строка события, которое сказал сам шлюз: какой (размеченный вид `render.events.from_gateway`). Имени не
    узнать — номером и без ссылки: чей это номер сейчас, не известно; слот снят (`gone`) — номером с пометкой."""
    if gone:
        return f"Шлюз {int(slot)} (снят):\n"
    return f"Шлюз {gw_ref(name, label, slot=slot)}:\n" if name else f"Шлюз {int(slot)}:\n"


def gw_link(name: str, slot: int) -> str:
    """Имя слота меткой ссылки на карточку; имени в событии нет (строки слота уже нет или имя не прочиталось) —
    «Шлюз N» без ссылки: пустая ссылка в тексте не видна, и фраза осталась бы без подлежащего."""
    if not name:
        return f"Шлюз {int(slot)}" if slot else "Шлюз"
    return ref("slot", int(slot), esc_blank(name))


def t_me(bot_username: str = "", chats: dict[str, Any] | None = None) -> Callable[[str, int], str | None]:
    """Адреса меток ссылок по прежнему правилу: экраны бота сервера —
    `https://t.me/<бот>?start=<параметр>` (без имени бота — без ссылки); чаты ботов
    — `https://t.me/<имя>` по `chats` (вид метки → {'username'}), имя не по форме —
    без ссылки."""
    def href(kind: str, ident: int) -> str | None:
        if kind in _START:
            return f"https://t.me/{bot_username}?start={_START[kind]}{int(ident)}" if bot_username else None
        user = str(((chats or {}).get(kind) or {}).get("username") or "")
        return f"https://t.me/{user}" if _BOT.fullmatch(user) else None
    return href


def linked(marked: str, bot_username: str = "", chats: dict[str, Any] | None = None) -> str:
    """Размеченный текст с метками — адресами по прежнему правилу (`t_me`)."""
    return resolve_refs(marked, t_me(bot_username, chats))


def entity(value: Any) -> tuple[int, str]:
    """Номер и имя из поля-ссылки (`{id, name}`)."""
    if not isinstance(value, dict):
        return 0, ""
    return int(value.get("id") or 0), str(value.get("name") or "")


def nth(values: list[Any], i: int, default: Any = "") -> Any:
    """Элемент параллельного перечня; короче — умолчание."""
    return values[i] if i < len(values) else default
