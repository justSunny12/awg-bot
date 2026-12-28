"""card.py — слова карточки шлюза: путь с состоянием линка и ролью, строки таблицы, блок «Сеть и диск», строка о
замере.

Что показать, решает обработчик по ответам агента; здесь — только слова и склейка. Слова-кнопки приходят готовыми, а
подписи для них берутся отсюда. Чужие строки (адреса, имена интерфейсов) экранируются здесь; имя шлюза — шагом пути,
его экранирует путь. Чего не узнать, то так и сказано: «нет замера», «нет данных», `NO_LINK` — не ноль и не «всё
хорошо».
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.fleet import PLACE
from awgbot.render.gateways import checks, terms
from awgbot.render.gateways.terms import REFRESH, REPAIR, SMB
from awgbot.render.overview import month
from awgbot.render.settings import service as settings_service
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step
from awgbot.render.timeutil import age_short
from awgbot.render.units import Split, disk_lines, pair, volume_split
from awgbot.render.words import esc_q, ver

LINK: Final = "📡 Линк"
KEYS: Final = settings_service.KEYS          # строка есть, только пока новые ключи ждут шлюз
RECALL: Final = "отозвать"
PING: Final = "Пинг"
LOAD: Final = "📈 Нагрузка"
POWER: Final = "🔌 Питание"
ADDRESS: Final = "🌐 Адрес"
DISKS: Final = "Диски"
TUNNEL: Final = "🗺 Из туннеля"
CARRIES: Final = "несёт трафик"
STANDBY: Final = "в резерве"
REPLACING: Final = "🔁 идёт замена устройства"
NO_HANDSHAKE: Final = "хендшейка нет"
PING_SILENT: Final = "нет ответа 🔄"
PING_ASK: Final = "проверить 🔄"
NOT_MEASURED: Final = "нет замера"
HEALTH_OK: Final = "🟢 в порядке"
HEALTH_BAD: Final = "🔴 есть проблемы"
HEALTH_SMART: Final = "🔴 сбой SMART"
HEALTH_ASK: Final = "проверить"
ON: Final = "вкл"
OFF: Final = "выкл"
NO_DATA: Final = "нет данных"
NO_ADDRESS: Final = "адрес не определён"
UNSEEN: Final = "Не все подсети видны из туннеля"
ALL: Final = "весь список"
MAKE_ACTIVE: Final = "▶️ Сделать активным"
TWINS_SHOWN: Final = 6                       # адресов в туннеле в блоке; прочие — дверью в список
_DOT: Final = {True: "🟢", False: "🔴", None: "🟡"}


def head(steps: Sequence[Step], name: str, link_ok: bool | None, carries: bool | None,
         replacing: bool = False) -> str:
    """Путь до шлюза (`name` — простой текст), под ним состояние линка и роль: хвостом пути они не встают в строку
    телефона. Роли нет (`None`) — шлюз чужой линии выпусков: маршрутизация его не берёт, и «в резерве» было бы
    неправдой. Идёт замена устройства — сказано это: линк на ключах новой команды, и его состояние о прежнем шлюзе не
    говорит."""
    role = "" if carries is None else f" {CARRIES if carries else STANDBY}"
    said = REPLACING if replacing else f"{_DOT[link_ok]}{role}"
    return rich.path(*steps, Step(name, subject=True)) + rich.para(said)


def other_line() -> str:
    """Шлюз на другой линии выпусков: что с этим делать — сразу под путём."""
    return rich.para(terms.OTHER_LINE)


# почему сервер не собрал настройки для шлюза (коды `slots.model.Unbuilt`)
_UNBUILT: Final = {
    "wide_net": "подсеть за одним из шлюзов слишком широкая, пересекается с другой, или подсетей слишком много",
    "admin": "слишком много устройств администратора",
    "host": "служба хоста сервера AWG не ответила",
    "conf": "конфигурация не прошла проверку"}


def unbuilt(code: str) -> str:
    """Сервер собрал шлюзу настройки не полностью: несобранное до него не дойдёт, и на шлюзе остаётся прежнее."""
    return rich.para(f"⚠️ Настройки для шлюза не собраны: {_UNBUILT.get(code, _UNBUILT['conf'])}. На шлюзе остаются прежние. "
                     "Подробности — <code>journalctl -u awg-agent</code> на сервере AWG")


def behind(gateway: str, server: str) -> str:
    """Шлюз на выпуске старше сервера: сам он до него не обновится — ведёт ход, который начинает администратор."""
    return rich.para(f"🟡 Шлюз на {esc_q(ver(gateway))}, сервер AWG на {esc_q(ver(server))} — обнови его в {PLACE}")


def clock_off(skew: int) -> str:
    """Часы шлюза разошлись с часами сервера на `skew` секунд (больше нуля — спешат): по ним идут TLS и расписания."""
    side = "спешат" if skew > 0 else "отстают"
    return rich.para(f"⚠️ Часы шлюза {side} на {age_short(abs(skew))} — проверь на нём синхронизацию времени")


# почему сервер оборвал связь со шлюзом (коды `slots.model.ChannelFault`)
_BROKEN: Final = "пришло повреждённое сообщение"
_STALE: Final = "пришло старое сообщение"
_FAULTS: Final = {
    "hello_timeout": "шлюз подключился, но вовремя не представился",
    "signature": "подпись сообщения не сошлась",
    "wrong_slot": "шлюз подключился к линку другого шлюза",
    "too_long": _BROKEN, "not_message": _BROKEN, "damaged": _BROKEN, "no_kind": _BROKEN,
    "replay": _STALE, "nonce": _STALE}


def fault(code: str, when: str) -> str:
    """Последний отказ сервера шлюзу, пока тот не на связи; `when` — момент разметкой. Код без слов — пусто."""
    why = _FAULTS.get(code, "")
    return rich.para(f"⚠️ Связь со шлюзом прервана {when}: {why}") if why else ""


def link(iface: str, port: int, handshake_s: float | None) -> str:
    """«`awg-link-gw:51821` · хендшейк 40 с»; рукопожатия не было — так и сказано."""
    seen = NO_HANDSHAKE if handshake_s is None else f"хендшейк {age_short(handshake_s)}"
    return f"<code>{_e(iface)}:{int(port)}</code> · {seen}"


def keys_wait(since: str, word: str) -> str:
    """Новые ключи ждут шлюз (`since` — разметка «с какого момента»); `word` — слово-кнопка отзыва."""
    return f"⏳ новые ждут шлюз с {since} · {word}"


def ping(ms: int | None, silent: bool) -> str:
    """Подпись значения-кнопки пинга: последний замер, «нет ответа» или «проверить» — замера ещё нет."""
    if silent:
        return PING_SILENT
    return PING_ASK if ms is None else f"{int(ms)} мс {REFRESH}"


def _frac(milli: int) -> str:
    """Тысячные — до десятых, через запятую; ноль после запятой не пишется."""
    tenths = round(milli / 100)
    whole, part = divmod(tenths, 10)
    return f"{whole},{part}" if part else str(whole)


def load(cpu: int | None, temp_mc: int | None, ram: tuple[int, int] | None) -> str:
    """«CPU 12% | 48,5 °C · RAM 3,13/7,63 ГБ»; без загрузки процессора — температура первой; ничего — «нет замера».
    `ram` — (занято, всего), байт."""
    temp = "" if temp_mc is None else f"{_frac(temp_mc)} °C"
    first = temp if cpu is None else f"CPU {int(cpu)}%" + (f" | {temp}" if temp else "")
    shown = [one for one in (first, "" if ram is None else f"RAM {pair(*ram)}") if one]
    return " · ".join(shown) or NOT_MEASURED


def power(now: Sequence[str]) -> str:
    """Что взведено в слове питания сейчас."""
    return f"⚠️ {_e(checks.throttle(now))}"


def traffic_label(clock: Clock) -> str:
    return f"📊 Трафик за {month.label(clock)}"


def traffic(total: int | None, split: Split | None) -> str:
    """Месяц устройства шлюза; устройства нет в учёте — «нет данных», а не ноль."""
    return NO_DATA if total is None else volume_split(total, split)


def health(problems: int | None, smart_failed: bool) -> str:
    """Здоровье по проверкам монитора и SMART; проверок ещё нет (`None`) — «проверить», а не зелёное."""
    if problems:
        return HEALTH_BAD
    if smart_failed:
        return HEALTH_SMART
    return HEALTH_ASK if problems is None else HEALTH_OK


def switch(on: bool, verb: str) -> str:
    """Значение тумблера и слово-кнопка за ним."""
    return f"{ON if on else OFF} · {verb}"


def address(ip: str | None) -> str:
    return NO_ADDRESS if ip is None else f"<code>{_e(ip)}</code>"


def smb(counts: tuple[int, int] | None) -> str:
    """Службы шлюза: свои и розданные ему соседями."""
    return NO_DATA if counts is None else f"свои — {counts[0]}, внешние — {counts[1]}"


def unseen(door: str) -> str:
    """Предупреждение над блоком сети: `door` — слово-дверь в список подсетей с подписью `UNSEEN`."""
    return rich.para(f"⚠️ {door}")


def _rows(label: str, values: Sequence[str]) -> list[tuple[str, str]]:
    """Значения одной строки таблицы, каждое своей строкой: подпись — у первой, прочие — вложенные."""
    return [(label if n == 0 else rich.NEST, one) for n, one in enumerate(values)]


def network(twins: Sequence[tuple[str, str]], ip: str | None, disks: Sequence[tuple[int, int]] | None,
            counts: tuple[int, int] | None, more: str) -> str:
    """Блок «🗺 Сеть и диск»: адрес шлюза снаружи, носители (`None` — шлюз не ответил: строки нет), до `TWINS_SHOWN`
    подсетей с их адресами в туннеле (`twins` — (подсеть, адрес в туннеле)), службы SMB (`None` — не узнать); хвост
    подсетей — `more`, слово-дверь в список с подписью `ALL`. SMB в заголовке — когда службы есть."""
    rows = [(ADDRESS, address(ip))]
    if disks:
        rows += _rows(DISKS, [line.strip() for line in disk_lines(list(disks))])
    rows += _rows(TUNNEL, [f"<code>{_e(real)}</code> → <code>{_e(twin)}</code>" for real, twin in twins[:TWINS_SHOWN]])
    rows.append((SMB, smb(counts)))
    tail = ""
    if not twins:
        tail = rich.para("🗺 Адресов в туннеле пока нет")
    elif len(twins) > TWINS_SHOWN:
        tail = rich.para(f"🗺 {more}")
    title = f"🗺 Сеть и диск · подсетей {len(twins)}" + (" · SMB" if counts is not None and any(counts) else "")
    return rich.fold(title, rich.facts(rows), tail)


def foot(clock: Clock, at: Moment | None, refresh: str) -> str:
    """«обновлено 2 минуты назад 🔄» — когда шлюз снял замер; не ответил — момента нет, только `refresh`."""
    return rich.foot(refresh if at is None else f"обновлено {clock.tg_r(at)} {refresh}")


def page(top: str, notes: Sequence[str], rows: Sequence[tuple[str, str]], *blocks: str) -> str:
    """Карточка: путь, пометки под ним, таблица, затем блоки как есть (предупреждение, сеть, ряд действий, низ)."""
    return "".join([top, *notes, rich.facts(rows), *blocks])


__all__ = ["ADDRESS", "ALL", "CARRIES", "DISKS", "HEALTH_ASK", "HEALTH_BAD", "HEALTH_OK", "HEALTH_SMART", "KEYS", "LINK", "LOAD",
           "MAKE_ACTIVE", "NOT_MEASURED", "NO_ADDRESS", "NO_DATA", "NO_HANDSHAKE", "OFF", "ON", "PING", "PING_ASK",
           "PING_SILENT", "POWER", "RECALL", "REFRESH", "REPAIR", "SMB", "STANDBY", "TUNNEL", "TWINS_SHOWN", "UNSEEN", "address", "behind", "clock_off", "fault",
           "foot", "head", "health", "keys_wait", "link", "load", "network", "other_line", "page", "ping", "power", "smb", "switch",
           "traffic", "traffic_label", "unbuilt", "unseen"]
