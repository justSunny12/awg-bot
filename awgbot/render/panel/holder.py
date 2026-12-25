"""holder.py — слова главной держателя переданных устройств: приветствие после принятого кода, почему доступа нет (по
владельцу), строки таблицы — подписка владельца одним статусом и расход по устройствам; главная, когда держать нечего.

Что показать, решает обработчик по ответам агента; здесь — только слова. Слова-кнопки приходят готовыми.
Срок подписки владельца держателю не показывается: это дело владельца, держателю важно, работает ли VPN.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final, Literal

from awgbot.render import links, person
from awgbot.render.person import Person
from awgbot.render.panel.client import SUBSCRIPTION
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e, used_of_limit
from awgbot.render.units import volume

NO_DEVICES_HINT: Final = "Попроси у друга новое приглашение и открой ссылку из него"

USAGE_SHOWN: Final = 3               # устройств с расходом на главной; прочие — в «📱 Устройства»

# статус паузы владельца, которую поставил администратор
ADMIN_PAUSE_STATUS: Final = "⏸️ на паузе (поставил администратор)"

# почему на переданных устройствах нет доступа — по профилю владельца, от самой сильной причины
Closed = Literal["", "traffic", "paused", "expired", "blocked"]
_CLOSED: Final[dict[str, str]] = {
    "traffic": "⛔ У профиля {who} исчерпан лимит трафика — доступ приостановлен",
    "paused": "⏸️ Подписка профиля {who} на паузе — доступ приостановлен",
    "expired": "🔴 У профиля {who} истекла подписка — доступ приостановлен",
    "blocked": "⛔ Профиль {who} заблокирован — доступ приостановлен",
}


def greeting(device_name: str) -> str:
    """Первый экран после принятого кода передачи — сразу выбор платформы, как у пользователя; имя не прочиталось
    (пусто) — без него."""
    called = f" «{_e(device_name)}»" if device_name else ""
    return (f"🎉 <b>Тебе передали устройство{called}</b>\n\n"
            "Нужна помощь с настройкой? Выбери, что настраиваешь")


def empty_main(name: str) -> str:
    """Главная без переданных устройств: держать нечего — подсказка, где взять новое."""
    return rich.head(f"👋 <b>{_e(name)}</b> · устройств нет") + rich.para(NO_DEVICES_HINT)


def closed_line(closed: Closed, owner: Person) -> str:
    """Почему доступа нет — жирным; доступ есть — пусто."""
    return f"<b>{_CLOSED[closed].format(who=person.link(owner))}</b>" if closed else ""


def status_only(pause: str | None, expired: bool) -> str:
    """Подписка владельца одним статусом; `pause` — вид видимой паузы (`user` — его своя), `None` — её нет."""
    if pause is not None:
        return "⏸️ на паузе" if pause == "user" else ADMIN_PAUSE_STATUS
    if expired:
        return "🔴 истекла"
    return "🟢 активна"


def terms_fact(owner: Person, status: str) -> tuple[str, str]:
    return f"{SUBSCRIPTION} профиля {person.link(owner)}", status


def more(left: int) -> str:
    """Счёт устройств, чей расход на главную не поместился."""
    return f"ещё {left}"


def usage_facts(rows: Sequence[tuple[int, str, int, int]], rest: str) -> list[tuple[str, str]]:
    """Расход переданного — (устройство, имя, расход, предел): против предела устройства, иначе профиля владельца. Имя —
    дверь в карточку; не больше `USAGE_SHOWN`, прочих — счёт дверью `rest`."""
    out = [(f"📊 {rich.go(links.param(links.DEV, device), name)}",
            used_of_limit(used, limit) if limit else f"{volume(used)} (безлимит)") for device, name, used, limit in rows[:USAGE_SHOWN]]
    return out + ([(rich.MORE, rest)] if len(rows) > USAGE_SHOWN else [])


__all__ = ["Closed", "NO_DEVICES_HINT", "USAGE_SHOWN", "closed_line", "empty_main", "greeting", "more", "status_only",
           "terms_fact", "usage_facts"]
