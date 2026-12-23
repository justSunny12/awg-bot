"""add.py — слова ввода своих сайтов: приглашение и итог разбора пачки первыми строками экрана, откуда начат ввод.

Человек вставляет списком, и молча взять половину нельзя: итог говорит, что взято, что нет и почему (по причине —
одной строкой, до пяти адресов поимённо, остальное — «и ещё N» ссылкой на снимок всех отказов), что не поместилось
и когда заработает.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final, Mapping, Sequence

from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.tail import more_count, more_link
from awgbot.render.units import plural_ru

PROMPT: Final = (f"{head('➕ Свои сайты')}\n\nПришли адреса — через пробел, с новой строки или через запятую, можно "
                 "ссылками. Добавляй те, что пишут «вы не из России».")
NOTHING: Final = "⚠️ Не нашёл в сообщении ни одного адреса"
SNAP_TITLE: Final = "⚠️ Не добавлено"
SHOWN: Final = 5                         # отказов одной причины и добавленных поимённо
ADDED_CUT: Final = 60
REFUSED_CUT: Final = 40

# код отказа записи (`routing.model.DomainWhy`) → слова; образец адреса после «вида» — моноширинным
WHY: Final[Mapping[str, str]] = {
    "format": "нужен адрес вида <code>sberbank.ru</code>",
    "ip": "это IP-адрес, а нужен домен",
    "duplicate": "уже в списке",
    "reserved": "этот домен добавлять нельзя",
    "too_long": "слишком длинное имя",
    "empty": "пусто",
    "idna": "не удалось разобрать имя",
    "chars": "недопустимые символы в имени",
    "zone": "зона не может быть числом",
}


def _short(entry: str, limit: int) -> str:
    return entry if len(entry) <= limit else entry[:limit - 1] + "…"


@dataclass(frozen=True)
class Outcome:
    """Итог `routing.domains_add` словами бота: отказы сгруппированы по причине в порядке первого появления."""
    added: list[str]
    refused: Sequence[tuple[str, str]]
    over_limit: int = 0
    limit: int = 0
    routed_now: int = 0
    owner: bool = False                  # список чужой (администратор): переподключается владелец
    groups: dict[str, list[str]] = field(init=False)

    def __post_init__(self) -> None:
        groups: dict[str, list[str]] = {}
        for entry, why in self.refused:
            groups.setdefault(why, []).append(entry)
        object.__setattr__(self, "groups", groups)

    @property
    def needs_snap(self) -> bool:
        return any(len(v) > SHOWN for v in self.groups.values())


def snap_rows(refused: Sequence[tuple[str, str]]) -> list[str]:
    """Строки снимка всех отказов: «`адрес` — причина»."""
    return [f"<code>{_e(_short(entry, ADDED_CUT))}</code> — {WHY[why]}" for entry, why in refused]


def apply_hint(added: int, now: int, *, owner: bool) -> str:
    """Сколько добавленных направлено сразу, сколько — при первом запросе; нули не выводим. Совет «не сработало» —
    всегда: кэш браузера держит прежний адрес, переподключение его сбрасывает."""
    if now >= added:
        lead = "Адрес направлен сразу" if added == 1 else "Адреса направлены сразу"
    elif now > 0:
        lead = f"Адреса {now} из {added} направлены сразу, остальные — при первом запросе"
    else:
        lead = "Адрес направится при первом запросе" if added == 1 else "Адреса направятся при первом запросе"
    return f"{lead}; не сработало — " + ("пусть владелец переподключится" if owner else "переподключи VPN")


def report(o: Outcome, *, bot_username: str = "", snap: str = "") -> str:
    """`snap` — параметр ссылки на снимок всех отказов: хвост каждой причины ведёт туда; без него — текстом."""
    parts: list[str] = []
    if o.added:
        shown = ", ".join(f"<code>{_e(_short(d, ADDED_CUT))}</code>" for d in o.added[:SHOWN])
        parts.append(f"✅ Добавлено: {shown}{more_count(len(o.added) - SHOWN)}")
    for why, entries in o.groups.items():
        shown = ", ".join(f"<code>{_e(_short(r, REFUSED_CUT))}</code>" for r in entries[:SHOWN])
        rest = len(entries) - SHOWN
        more = (more_link(rest, bot_username, snap) if snap and rest > 0 else f" и ещё {rest}" if rest > 0 else "")
        parts.append(f"⚠️ Не добавлено: {shown}{more} — {WHY[why]}")
    if o.over_limit:
        parts.append(f"📦 Не поместилось: {o.over_limit} — в списке максимум {o.limit} "
                     f"{plural_ru(o.limit, 'адрес', 'адреса', 'адресов')}")
    if not parts:
        return NOTHING
    if o.added:
        parts.append(apply_hint(len(o.added), o.routed_now, owner=o.owner))
    return "\n".join(parts)


__all__ = ["ADDED_CUT", "NOTHING", "Outcome", "PROMPT", "REFUSED_CUT", "SHOWN", "SNAP_TITLE", "WHY", "apply_hint",
           "report", "snap_rows"]
