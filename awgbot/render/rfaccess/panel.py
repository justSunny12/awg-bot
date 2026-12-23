"""panel.py — слова экрана «🇷🇺 РФ-доступ»: шапка по тому, кто смотрит, охват по сохранённому (отметки на кнопках —
выбор до «✅ Применить»), свои сайты, переданные другим строкой без кнопки; итог применения всплывашкой."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

from awgbot.render.events import plain
from awgbot.render.panel.client import RF_NAME
from awgbot.render.rfaccess.terms import SITES
from awgbot.render.textfmt import TEXT_MAX, _u16
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.tail import more_count
from awgbot.render.units import plural_ru

ABOUT: Final = ("Включишь — банки, госуслуги, маркетплейсы будут открываться с российского адреса, заблокированное — "
                "через VPN. Отметь устройства ниже и нажми «✅ Применить» — ссылки менять не нужно.")
EMPTY_HINT: Final = "Добавь устройство — и отметь его здесь"
DOWN: Final = "🔴 временно недоступен — российские сайты пока открываются с зарубежного адреса"
ALL_DEVICES: Final = "Все устройства"
APPLY: Final = "✅ Применить"
SHOWN_DOMAINS: Final = 2                 # своих сайтов в строке поимённо; остальные — счётом, список — свой экран


@dataclass(frozen=True)
class Head:
    """Кто смотрит: свой раздел администратора, чужой профиль (готовая ссылка на карточку), гость с переданными
    устройствами одного владельца (готовая ссылка на него)."""
    own_admin: bool = False
    profile: str = ""
    donor: str = ""


@dataclass(frozen=True)
class Facts:
    on: int
    total: int
    up: bool                                           # трафик через шлюз проходит (`Subject.state == "up"`)
    domains: list[str] = field(default_factory=list)
    lent: list[tuple[str, str]] = field(default_factory=list)   # (устройство, ссылка на держателя)


def head(h: Head) -> str:
    """Свой — «🇷🇺 <b>РФ-доступ:</b>» (двоеточие внутри жирного); чужой или гостевой — имя после « · »."""
    if h.profile:
        return f"🇷🇺 <b>{RF_NAME}</b> · профиль {h.profile}:"
    if h.donor:
        return f"🇷🇺 <b>{RF_NAME}</b> · от профиля {h.donor}:"
    return f"🇷🇺 <b>{'Мой ' + RF_NAME if h.own_admin else RF_NAME}:</b>"


def text(h: Head, f: Facts) -> str:
    top = head(h)
    lines: list[str] = []
    if not f.total:
        lines += [f"{top} устройств пока нет", EMPTY_HINT]
    elif not f.on:
        lines += [f"{top} выкл", ABOUT]
    else:
        lines.append(f"{top} вкл на " + ("всех" if f.on >= f.total else f"{f.on} из {f.total}"))
        if not f.up:
            lines.append(DOWN)
    if f.domains:
        shown = ", ".join(f"<code>{_e(d)}</code>" for d in f.domains[:SHOWN_DOMAINS])
        lines.append(f"Свои сайты: {shown}{more_count(len(f.domains) - SHOWN_DOMAINS)}")
    return "\n".join([*lines, *_lent(lines, f.lent)])


def _lent(above: list[str], lent: list[tuple[str, str]]) -> list[str]:
    """Переданные другим — строкой на устройство, сколько влезает в сообщение под `above`; дальше — «… и ещё N»."""
    out: list[str] = []
    used = sum(_width(x) + 1 for x in above)
    for i, (name, holder) in enumerate(lent):
        line = f"Устройство «{_e(name)}» — у профиля {holder}, {RF_NAME}ом на нём управляет он"
        more = f"… и ещё {len(lent) - i}"
        last = i + 1 == len(lent)
        if used + _width(line) + (0 if last else 1 + _width(more)) > TEXT_MAX:
            return [*out, more]
        out.append(line)
        used += _width(line) + 1
    return out


def _width(marked: str) -> int:
    return _u16(plain(marked))


def device_label(name: str, foreign: bool) -> str:
    """Имя на кнопке отметки (HTML кнопка не рисует): «✳️» — устройство не от бота, как в карточке."""
    return f"{name} ✳️" if foreign else name


def sites_label(n: int) -> str:
    return f"{SITES}: {n}" if n else SITES


def applied(changes: list[tuple[str, bool]]) -> str:
    """Итог «✅ Применить»: одно устройство — по имени, несколько — счётом; нулевая часть не выводится, слово —
    по последнему числу («РФ-доступ включён на 1, выключен на 2 устройствах»)."""
    if len(changes) == 1:
        name, on = changes[0]
        return f"Устройство «{name}»: {RF_NAME} " + ("включён" if on else "выключен")
    on_n = sum(1 for _, on in changes if on)
    parts = [(word, n) for word, n in (("включён", on_n), ("выключен", len(changes) - on_n)) if n]
    body = ", ".join(f"{word} на {n}" for word, n in parts)
    return f"{RF_NAME} {body} " + plural_ru(parts[-1][1], "устройстве", "устройствах", "устройствах")


__all__ = ["ABOUT", "ALL_DEVICES", "APPLY", "DOWN", "EMPTY_HINT", "Facts", "Head", "SHOWN_DOMAINS", "applied",
           "device_label", "head", "sites_label", "text"]
