"""panel.py — слова экрана «🇷🇺 РФ-доступ»: от кого устройства (гость), охват, что с доступом, таблица устройств, свои сайты,
переданные другим — строкой без кнопки; исход касания всплывашкой. Слова-кнопки приходят готовыми."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from awgbot.render.panel.client import RF_NAME
from awgbot.render.rfaccess.terms import SITES
from awgbot.render.lists import page_label
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

ABOUT: Final = ("Включишь — банки, госуслуги, маркетплейсы будут открываться с российского адреса, заблокированное — "
                "через VPN. Ссылки менять не нужно")
EMPTY: Final = f"Устройств пока нет — добавь устройство, и {RF_NAME} включится здесь"
DOWN: Final = "🔴 временно недоступен — российские сайты пока открываются с зарубежного адреса"
ON: Final = "✅ вкл"
OFF: Final = "☑️ выкл"
TURN_ON: Final = "включить"
TURN_OFF: Final = "выключить"
ALL_ON: Final = "✅ Включить на всех"
ALL_OFF: Final = "☑️ Выключить везде"
SITES_ADD: Final = "добавить"
SITES_OPEN: Final = "открыть"
SITE_CUT: Final = 30                     # адрес в строке панели
LENT_MAX: Final = 4                      # строк о переданных; больше — на одну меньше и счёт остальных


@dataclass(frozen=True)
class Facts:
    on: int
    total: int
    up: bool                                           # трафик через шлюз проходит (`Subject.state == "up"`)
    domains: Sequence[str] = ()
    lent: Sequence[tuple[str, str]] = ()               # (устройство, ссылка на держателя)
    donor: str = ""                                    # гостю: ссылка на владельца, если он один


def device_label(name: str, foreign: bool) -> str:
    """Имя с «✳️» у устройства не от бота, как в карточке."""
    return f"{name} ✳️" if foreign else name


def cell(label: str) -> str:
    """Устройство в таблице (HTML) — по нему же подсвечивается новое значение."""
    return f"📱 {_e(label)}"


def state(on: bool, verb: str) -> str:
    """Значение строки; `verb` — слово-кнопка, пусто — устройством управляет другой."""
    return " · ".join(filter(None, (ON if on else OFF, verb)))


def _sites(domains: Sequence[str], verb: str) -> tuple[str, str]:
    if not domains:
        return SITES, f"нет · {verb}"
    first = domains[0] if len(domains[0]) <= SITE_CUT else domains[0][:SITE_CUT - 1] + "…"
    more = f" и ещё {len(domains) - 1}" if len(domains) > 1 else ""
    return SITES, f"<code>{_e(first)}</code>{more} · {verb}"


def _lent(lent: Sequence[tuple[str, str]]) -> str:
    if not lent:
        return ""
    shown = lent if len(lent) <= LENT_MAX else lent[:LENT_MAX - 1]
    lines = [f"«{_e(name)}» — у профиля {holder}, {RF_NAME}ом на нём управляет он" for name, holder in shown]
    if len(shown) < len(lent):
        lines.append(f"… и ещё {len(lent) - len(shown)}")
    return rich.para(*lines)


def page(steps: Sequence[Step], f: Facts, rows: Iterable[tuple[str, str]], turns: str, every: str, sites: str,
         at: tuple[int, int]) -> str:
    """`rows` — строки страницы `at`, `every` — ряд «на всех», `sites` — слово у своих сайтов."""
    if not f.total:
        about = rich.para(EMPTY)
    elif not f.on:
        about = rich.para(ABOUT)
    else:
        where = "всех устройствах" if f.on >= f.total else f"{f.on} из {f.total}"
        about = rich.para(f"<b>Включён на {where}</b>") + ("" if f.up else rich.para(DOWN))
    return "".join([rich.path(*steps, page=page_label(*at)), rich.para(f"От профиля {f.donor}") if f.donor else "", about,
                    rich.facts(rows), turns, every, rich.facts([_sites(f.domains, sites)]), _lent(f.lent)])


def said(label: str, on: bool) -> str:
    return f"«{label}»: {RF_NAME} {'включён' if on else 'выключен'}"


def said_all(on: bool) -> str:
    return f"{RF_NAME} {'включён' if on else 'выключен'} на всех устройствах"


__all__ = ["ABOUT", "ALL_OFF", "ALL_ON", "DOWN", "EMPTY", "Facts", "LENT_MAX", "SITES_ADD", "SITES_OPEN", "TURN_OFF", "TURN_ON",
           "cell", "device_label", "page", "said", "said_all", "state"]
