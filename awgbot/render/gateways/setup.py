"""setup.py — слова «⚙️ Настройки шлюза»: имя, подпись, подсети за шлюзом, SSH-доступ; приглашения к вводу, причины, по
которым подсеть не принята, и вопрос «снять шлюз?» с его исходами.

Имя, подпись и подсети — от человека: экранируются здесь. Подсеть, которую не взяли, называется так, как её прислали.
"""
from __future__ import annotations

import ipaddress
from collections.abc import Sequence
from typing import Final

from awgbot.render.gateways import terms
from awgbot.render.gateways.terms import REPLACE
from awgbot.render.settings.terms import ask, too_long
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

NAME: Final = "Имя"
LABEL: Final = "Подпись"
NO_LABEL: Final = "не задана"
NO_NETS: Final = "не заданы"
SSH_WHAT: Final = "порт, адреса"
# шлюз на другой линии выпусков: его агент команд сервера не примет
UPDATE_FIRST: Final = "сначала обнови шлюз"
REMOVE: Final = "➖ Снять"
IN_ROW: Final = 2                           # подсетей в строке экрана; прочие — счётом
IN_ASK: Final = 6                           # и в приглашении
# таблица адресов в туннеле не встала: подсети записаны, а из туннеля в них ещё не попасть
NO_TABLE: Final = "⚠️ Подсети записаны, но из туннеля пока не открываются: таблица адресов в туннеле не встала"

NAME_ASK: Final = "Имя шлюза"
NAME_HINT: Final = "Пришли новое имя"
LABEL_HINT: Final = "Где стоит шлюз, одним-двумя словами: «дача», «офис». До 20 символов; «-» — убрать"
# пустое сообщение (стикер, фото) — не «убрать»: снять подпись или подсети можно только словом «-»
LABEL_EMPTY: Final = "Пусто — пришли подпись или «-»"
NETS_EMPTY: Final = "Пусто — пришли подсети через пробел или «-»"
NETS_TITLE: Final = "Подсети: не принято"
LAN_NEEDED: Final = "Включён VPN за шлюзом: сначала выключи его, потом убирай подсети"

ALREADY: Final = "Шлюз уже снят"
NOT_SWITCHED: Final = "Трафик на другой шлюз не перешёл — снятия нет, шлюз остаётся"
_GONE: Final = "Линк снимется, {name} станет обычным устройством"


def label_long(most: int) -> str:
    return too_long(LABEL, most)


def page(steps: Sequence[Step], rows: Sequence[tuple[str, str]], actions: str, *, no_table: bool) -> str:
    """Экран: путь до шлюза (`steps`), таблица «что · чем менять», предупреждение о таблице адресов, ряд действий."""
    return "".join([rich.path(*steps, Step(terms.SETUP_STEP)), rich.facts(rows), rich.para(NO_TABLE) if no_table else "",
                    actions])


def plain(value: str, verb: str = "") -> str:
    """Значение строки от человека и глагол после « · » (пусто — без него)."""
    return f"{_e(value)} · {verb}" if verb else _e(value)


def label(value: str, verb: str) -> str:
    return plain(value, verb) if value else f"{NO_LABEL} · {verb}"


def nets(listed: Sequence[str], most: int = IN_ROW) -> str:
    """Подсети: первые `most` моноширинно, прочие — счётом."""
    if not listed:
        return NO_NETS
    shown = ", ".join(f"<code>{_e(n)}</code>" for n in listed[:most])
    return shown + (f" и ещё {len(listed) - most}" if len(listed) > most else "")


# ── приглашения ──────────────────────────────────────────────────────────────
def name_ask(name: str) -> tuple[str, ...]:
    return ask(NAME_ASK, f"«{_e(name)}»", NAME_HINT)


def label_ask(name: str, now: str) -> tuple[str, ...]:
    return ask(f"Подпись {_e(name)}", f"«<code>{_e(now)}</code>»" if now else NO_LABEL, LABEL_HINT)


def nets_ask(listed: Sequence[str], *, transit: bool, peers: bool, space: str) -> tuple[str, ...]:
    """Приглашение подсетей: «-» — только без VPN за шлюзом; пояснение — когда адреса в туннеле работают (`space`
    непуст)."""
    hint = ["Пришли все подсети через пробел, например <code>192.168.1.0/24</code> — список заменится целиком"
            + ("" if transit else "; «-» — убрать все")]
    if transit:
        hint.append("VPN за шлюзом работает для первой подсети в списке")
    whom = "твоим устройствам и подсетям других шлюзов" if peers else "только твоим устройствам"
    note = rich.quote("Из туннеля сеть открывается по своим адресам в туннеле: два последних октета — те же, что в "
                      f"реальных. Доступ — {whom}.",
                      f"Если сеть, где сейчас твоё устройство, сама в <code>{_e(space)}</code>, эти адреса из неё не "
                      "откроются", more=True) if space else ""
    return rich.para(f"{terms.NETS.split(' ', 1)[0]} <b>{terms.step(terms.NETS)}</b> · сейчас {nets(listed, IN_ASK)}"), \
        rich.para(*hint), *((note,) if note else ())


# ── не принятые подсети ──────────────────────────────────────────────────────
def _how(twin: str, other_twin: str) -> str:
    """Как пересеклись бы адреса в туннеле двух подсетей: совпали или одна внутри другой."""
    a, b = ipaddress.IPv4Network(twin, strict=False), ipaddress.IPv4Network(other_twin, strict=False)
    if a == b:
        return f"у обеих <code>{a}</code>"
    inner, outer = (a, b) if a.subnet_of(b) else (b, a)
    return f"<code>{inner}</code> внутри <code>{outer}</code>"


def _twin(other: str, twin: str, other_twin: str) -> str:
    how = f" ({_how(twin, other_twin)})" if twin and other_twin else ""
    return (f"в туннеле пересеклась бы с <code>{_e(other)}</code>{how}: адреса в туннеле подсетей одного шлюза не должны "
            "пересекаться")


def why(code: str, *, other: str = "", twin: str = "", other_twin: str = "", most: int = 0) -> str:
    """Причина, по которой подсеть не взята, — разметкой; незнакомый код — пусто."""
    if code == "twin":
        return _twin(other, twin, other_twin)
    if code == "reserved":
        where = f" (<code>{_e(other)}</code>)" if other else ""
        return f"в служебном пространстве сервера AWG{where}: выбери другую подсеть"
    return {
        "many": f"у шлюза не больше {most} подсетей",
        "format": "не похоже на подсеть",
        "ipv6": "только IPv4",
        "public": "нужна частная подсеть: 10.0.0.0/8, 172.16.0.0/12 или 192.168.0.0/16",
        "wide": "шире /16: в туннеле на шлюз приходится /16, сузь подсеть",
        "host": "это один адрес, а нужна подсеть",
        "overlap": "пересекается с другой подсетью в списке",
        "users": "это подсеть профилей VPN",
        "link": "это подсеть линка",
    }.get(code, "")


def refused(entry: str, said: str) -> str:
    """Строка не принятого: как прислали — и почему."""
    return f"<code>{_e(entry)}</code> — {said}" if said else f"<code>{_e(entry)}</code>"


# ── снять шлюз ───────────────────────────────────────────────────────────────
def remove_ask(kind: str, name: str, other: str) -> tuple[str, ...]:
    """Вопрос «снять?»: `kind` — `standby` (активный остаётся), `active` (трафик уйдёт на `other`), `last`. `other` —
    единственный другой шлюз; пусто — их несколько. Имена — простой текст."""
    n, o = _e(name), _e(other)
    title = f"Снять {n} с резерва?" if kind == "standby" else f"Снять {n} с роли шлюза?"
    body = {
        "standby": (f"Резерва не останется: упадёт {o} — российские сервисы станут открываться с зарубежного адреса" if o
                    else "Другие шлюзы останутся, трафик пользователей не затронут"),
        "active": (f"Трафик сразу перейдёт на {o or 'другой шлюз'} — российские сервисы начнут открываться с адреса его сети, приложения "
                   "могут попросить войти заново"),
        "last": "РФ-доступ выключится: чтобы вернуть, включи его и подключи новый шлюз",
    }[kind]
    return rich.para(f"➖ <b>{title}</b>"), rich.para(f"{body}. {_GONE.format(name=n)}")


def removed(name: str, last: bool) -> str:
    """Исход снятия простым текстом (всплывашка)."""
    return f"{name} больше не шлюз, РФ-доступ выключен" if last else f"{name} больше не шлюз"


__all__ = ["ALREADY", "IN_ASK", "IN_ROW", "LABEL", "LABEL_EMPTY", "LABEL_HINT", "LAN_NEEDED", "NAME", "NAME_ASK",
           "NAME_HINT", "NETS_EMPTY", "NETS_TITLE", "NOT_SWITCHED", "NO_LABEL", "NO_NETS", "NO_TABLE", "REMOVE",
           "REPLACE", "SSH_WHAT", "UPDATE_FIRST", "label", "label_ask", "label_long", "name_ask", "nets", "nets_ask",
           "page", "plain", "refused", "remove_ask", "removed", "why"]
