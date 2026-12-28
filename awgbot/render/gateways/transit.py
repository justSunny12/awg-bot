"""transit.py — слова вопроса «включить или выключить VPN за шлюзом» и его исхода.

Вопрос говорит, чем включение грозит локальной сети (шлюз — точка отказа), что делать на роутере до выключения, с
какими шлюзами свяжутся подсети и что без своего резолвера шлюз пойдёт на запасной. Исход — применит ли шлюз сам:
агент устарел — после обновления, не на связи — когда появится.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final, Literal

from awgbot.render.gateways.terms import LAN
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e

YES_ON: Final = "✅ Включить"
YES_OFF: Final = "☑️ Выключить"
SETTINGS: Final = "⚙️ Настройки"           # дверь к своему резолверу
OTHER: Final = "другая"                     # подсеть, а не та, что назвал шлюз
NET_EMPTY: Final = "Пусто — пришли подсеть"
NET_ONE: Final = "Нужна одна подсеть"
NET_STALE: Final = "Эта подсеть больше не подходит — задай другую"
FIX_NETS: Final = "Поправь «🗺 Подсети» в настройках шлюза"
ALREADY_ON: Final = "Уже включён"
ALREADY_OFF: Final = "Уже выключен"

_ON: Final = ("Роутер отдаёт шлюзу весь трафик локальной сети: заблокированное уйдёт в туннель, остальное — напрямую. "
              "VPN на устройствах этой сети станет не нужен.",
              "Роутер настроишь сам — покажу, что именно.",
              "⚠️ Шлюз станет точкой отказа: упадёт — локальная сеть без интернета, резерв не поможет")
_OFF: Final = ("⚠️ Сначала убери на роутере маршрутизацию всего трафика на шлюз — иначе локальная сеть останется без "
               "интернета.",
               "Свои домены сохранятся")

# как шлюз узнает о новом режиме: сам по каналу, после обновления агента, когда снова выйдет на связь
Applied = Literal["", "outdated", "offline"]


def ask(name: str, on: bool) -> tuple[str, ...]:
    """Вопрос и что будет; `name` — простой текст."""
    verb = "Включить" if on else "Выключить"
    return rich.para(f"🔀 <b>{verb} VPN за шлюзом {_e(name)}?</b>"), rich.para(*(_ON if on else _OFF))


def local(net: str, other: str, opens: bool) -> str:
    """Подсеть, с которой включится режим; `other` — слово-кнопка «другая» (пусто — подсеть уже задана шлюзу); `opens` —
    включение откроет её из VPN."""
    now = f"{LAN}: <code>{_e(net)}</code>" + (f" · {other}" if other else "")
    return rich.para(now, *(("Она станет доступна твоим устройствам через VPN",) if opens else ()))


def not_here(net: str, stands: Sequence[str]) -> str:
    """У шлюза нет адреса в подсети (простой текст); `stands` — где он стоит."""
    said = f"У шлюза нет адреса в {net}"
    return f"{said}: он стоит в {', '.join(stands)}" if stands else said


def net_ask(name: str, unknown: bool) -> tuple[str, ...]:
    """Приглашение подсети; `unknown` — шлюз свою не назвал: сказано, почему спрашиваем."""
    why = ("Шлюз не сообщил, в какой сети стоит",) if unknown else ()
    return (rich.para(f"🗺 <b>{LAN} шлюза {_e(name)}</b>"),
            rich.para(*why, "Отправь подсеть сообщением, например: <code>192.168.1.0/24</code>"))


def linked_on(names: Sequence[str]) -> str:
    """Подсети свяжутся с подсетями этих шлюзов (имена — простой текст)."""
    return rich.para("🔗 Связь подсетей: устройства локальных подсетей шлюзов станут доступны из подсетей других шлюзов "
                     f"с включённым VPN за шлюзом ({_e(', '.join(names))})")


def linked_off(name: str) -> str:
    return rich.para(f"🔗 Связь подсетей {_e(name)} с другими шлюзами выключится")


def no_resolver(door: str) -> str:
    """Своего резолвера нет; `door` — слово-кнопка к нему."""
    return rich.para("⚠️ Свой резолвер не задан: шлюз пойдёт на <code>1.1.1.1</code> через туннель, без защиты от DoH — "
                     f"лучше задать свой в «{door}»")


def done(on: bool, how: Applied) -> str:
    """Режим записан на сервере; применит ли его шлюз и когда."""
    state = "включён" if on else "выключен"
    if how == "outdated":
        return f"⚠️ VPN за шлюзом {state}, но агент шлюза устарел: применится, когда обновишь шлюз"
    if how == "offline":
        return f"VPN за шлюзом {state} — шлюз не на связи: применит, когда появится"
    return f"VPN за шлюзом {state} — шлюз применит сам"


__all__ = ["ALREADY_OFF", "ALREADY_ON", "Applied", "FIX_NETS", "NET_EMPTY", "NET_ONE", "NET_STALE", "OTHER", "SETTINGS", "YES_OFF",
           "YES_ON", "ask", "done", "linked_off", "linked_on", "local", "net_ask", "no_resolver",
           "not_here"]
