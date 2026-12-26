"""listing.py — слова корня «🛰 Шлюзы»: доступ через шлюзы на сервере (развёрнут ли, включён ли, работает ли), шлюзы
строками — несущий трафик первым, — новый шлюз в подключении, автопереключение, общие списки и связь подсетей, пояснение
о резерве и подписи кнопок.

Что показать, решает обработчик по ответам агента; здесь — слова и их склейка. Имена шлюзов — от человека: экранируются
здесь, слова-кнопки приходят готовыми.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final, Literal

from awgbot.render.gateways import terms
from awgbot.render.panel.client import RF_NAME
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e, num
from awgbot.render.textfmt.fit import Step
from awgbot.render.timeutil.fmt import age_short

# доступ целиком: разворачивается / не развёрнут / ждёт перезапуска бота / выключен / включён
Fn = Literal["deploying", "unprov", "sleep", "off", "on"]
# шлюз строкой: замена устройства (ждёт новое, ждёт код, код принят), по замерам (на связи, проверка, нет интернета,
# не отвечает), другая линия выпусков
State = Literal["join", "join_code", "join_link", "ok", "check", "noinet", "down", "line"]

RF: Final = f"🇷🇺 {RF_NAME}"
RF_SAID: Final = RF_NAME                     # всплывашка тумблера доступа: без значка
DEPLOYING: Final = "разворачиваю…"
NOT_DEPLOYED: Final = "не развёрнут"
ASLEEP: Final = "ждёт перезапуска бота"
OFF: Final = "выключен · разрешения и списки сохранены"
NO_GATEWAY: Final = "🔴 шлюз не назначен"
WORKING: Final = "🟢 работает"
# служба хоста не ответила о самопроверке обвязки: «не узнать» — не «работает» и не «сломано»
UNKNOWN: Final = "⚪ не узнать: служба хоста не ответила"
OTHER_LINES: Final = "шлюзы на другой версии — сначала обнови их"

DEPLOY_HINT: Final = ("«🚀 Развернуть» поставит на сервер AWG dnsmasq, перехват DNS пользователей, NAT, маршруты и линк до "
                      "будущего шлюза — займёт до минуты. Шлюз подключишь следующим шагом.")
ASLEEP_HINT: Final = "На сервере всё готово — РФ-доступ заработает после перезапуска бота"
ABOUT: Final = ("Шлюз — устройство в локальной сети, через которое российские сервисы открываются с российского адреса. "
                "Подключи шлюзом своё устройство или новое")
AUTO_OFF: Final = ("⚠️ Автопереключение выключено: упадёт активный шлюз — российские сервисы станут открываться с зарубежного "
                   "адреса, пока не переключишь на резерв вручную")

AUTO: Final = "Автопереключение"
CODE: Final = "⏳ подключение: введи код с экрана шлюза"
LINKING: Final = "⏳ подключение: код принят, шлюз настраивается"
CLOSING: Final = "⏳ подключение отменяется"
# шлюз на выпуске, с которым сервер не говорит: действий ему нет
OTHER_LINE: Final = "⚪ другая версия — сначала обнови шлюз"

LISTS_AND_PEERS: Final = "📋 Списки и связь подсетей"
SWITCHED: Final = "Последнее переключение"
PEERS_SHOWN: Final = 6                       # адресов шлюза на виду; прочие — дверью в «🔗 Связь подсетей»
PEERS_OFF: Final = "🔗 Связь подсетей недоступна: нет адресов в туннеле — см. карточку шлюза"
PEERS_FEW: Final = "🔗 Связь подсетей появится, когда VPN за шлюзом будет включён хотя бы у двух шлюзов"

NOTE_AUTO: Final = ("Трафик несёт один шлюз, второй ждёт в резерве.\n"
                    "Перестал отвечать активный, а резерв жив — бот переключит трафик на резерв и останется на нём.\n"
                    "Вернуть — словом «переключить» у резерва")
NOTE_HAND: Final = "Трафик несёт один шлюз, второй ждёт в резерве.\nПереключить вручную — словом «переключить» у резерва"

DEPLOY: Final = "🚀 Развернуть"
RESTART: Final = "🔁 Перезапустить сейчас"
ENABLE: Final = "✅ Включить"
JOIN: Final = "🛰 Подключить шлюз"
SPARE: Final = "➕ Резерв"
NO_SLOTS: Final = "Включать не на чем: шлюза нет — сначала подключи шлюз"


# ── доступ целиком ───────────────────────────────────────────────────────────
def head(fn: Fn, on: str) -> str:
    """Первая строка под путём; `on` — состояние включённого доступа (`NO_GATEWAY`, `WORKING`, `UNKNOWN`, `broken`)."""
    said = {"deploying": DEPLOYING, "unprov": NOT_DEPLOYED, "sleep": ASLEEP, "off": OFF, "on": on}[fn]
    return rich.para(f"{RF} {said}")


def broken(why: str) -> str:
    """Включён, а не работает; `why` — простой текст причины, пусто — причины нет."""
    return f"🔴 не работает: {_e(why)}" if why else "🔴 не работает"


def alone(name: str) -> str:
    """Шлюз один; `name` — простой текст."""
    return rich.para(f"Резерва нет: упадёт {_e(name)} — российские сервисы станут открываться с зарубежного адреса")


# ── шлюзы строками ───────────────────────────────────────────────────────────
def standing(active: bool, state: State, *, ping: int | None, bad_for: int, until: str) -> str:
    """Значение строки шлюза: `ping` — ответ линка, мс; `bad_for` — сколько не отвечает, с; `until` — до какого момента
    ждут новое устройство (готовая разметка даты)."""
    who = terms.ACTIVE if active else terms.STANDBY
    if state == "ok":
        return f"🟢 {who}{terms.ping(ping)}"
    if state == "check":
        return f"🟡 {who}, {terms.CHECKING}"
    if state == "noinet":
        return f"🔴 {who}, нет доступа в интернет" + (f" {age_short(bad_for)}" if bad_for else "")
    if state == "down":
        return f"🔴 {who}, {terms.silent(bad_for)}"
    if state == "join":
        return f"🔁 замена устройства: жду новое до {until}"
    return {"join_code": CODE, "join_link": LINKING, "line": OTHER_LINE}[state]


def new_join(name: str, state: str, until: str) -> tuple[str, str]:
    """Строка нового шлюза в подключении (двери нет: карточки ещё нет); `name` — простой текст."""
    said = {"waiting": f"🟡 подключение: жду шлюз до {until}", "connected": CODE, "closing": CLOSING}.get(state, LINKING)
    return f"🛰 {_e(name)}", said


def verb(value: str, word: str) -> str:
    """Значение строки со словом-кнопкой за « · »."""
    return f"{value} · {word}"


# ── списки и связь подсетей ──────────────────────────────────────────────────
def lists_title(peers: bool, when: str) -> str:
    """Заголовок блока: `when` — разметка «когда обновлены», пусто — ещё не обновлялись."""
    return f"{LISTS_AND_PEERS if peers else terms.LISTS} · " + (f"обновлены {when}" if when else terms.NEVER)


def lists_value(count: int, when: str) -> str:
    return f"{num(count)} · {when}" if when else terms.NEVER


def peer_label(name: str) -> str:
    """Подпись строки шлюза в связи подсетей; `name` — простой текст."""
    return f"🔗 {_e(name)}"


def twins(nets: Sequence[str], more: str = "") -> str:
    """Адреса в туннеле одной строкой; `more` — слово-дверь «и ещё N» к остальным."""
    shown = f"<code>{_e(', '.join(nets))}</code>"
    return f"{shown} {more}" if more else shown


def more(n: int) -> str:
    """Подпись двери к адресам, не вставшим в строку: «и ещё 3»."""
    return f"и ещё {n}"


def note(auto: bool) -> str:
    return rich.quote(*(NOTE_AUTO if auto else NOTE_HAND).split("\n"), more=True)


def page(steps: Sequence[Step], *blocks: str) -> str:
    """Экран: путь (последний шаг — сам корень) и блоки по порядку; пустые пропускаются."""
    return rich.path(*steps) + "".join(blocks)


__all__ = ["ABOUT", "ASLEEP", "ASLEEP_HINT", "AUTO", "AUTO_OFF", "CLOSING", "CODE", "DEPLOY", "DEPLOYING", "DEPLOY_HINT",
           "ENABLE", "Fn", "JOIN", "LINKING", "LISTS_AND_PEERS", "NOTE_AUTO", "NOTE_HAND", "NOT_DEPLOYED",
           "NO_GATEWAY", "NO_SLOTS", "OFF", "OTHER_LINE", "OTHER_LINES", "PEERS_FEW", "PEERS_OFF", "PEERS_SHOWN", "RESTART",
           "RF", "RF_SAID", "SPARE", "SWITCHED", "State", "UNKNOWN", "WORKING", "alone", "broken", "head", "lists_title",
           "lists_value", "more", "new_join", "note", "page", "peer_label", "standing", "twins", "verb"]
