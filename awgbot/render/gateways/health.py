"""health.py — слова «🩺 Здоровье» шлюза и вопроса «🚑 Восстановить»: проверки монитора по кодам, железо, исходы.

На экран идут только проверки с бедой: 🔴 — проверка не прошла, 🟡 — проверить нечем или обвязка чинится сама;
выключенное и прошедшее не выводится. Имя проверки и пояснение — по кодам договора шлюза: у каждого кода своё слово
(незнакомое пояснение — без слов, имя проверки остаётся). Чужое с хоста (имена цепочек, интерфейсов, адреса,
текст системы) экранируется здесь.

Величины нет — строки нет: «не узнать» не выглядит «в порядке». SMART без вердикта не назван вовсе, питание без слова
платы — тоже. Проверки, которые не ответили к сроку, — так и сказано, а не «проблем нет».
"""
from __future__ import annotations

import html
from collections.abc import Callable, Iterable, Mapping
from typing import Final, Protocol

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.gateway import own, why
from awgbot.render.gateways import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import num
from awgbot.render.units import GIB, amount

MIB: Final = 1024 ** 2
TITLE: Final = terms.HEALTH
NONE: Final = "🟢 проблем нет"
UNANSWERED: Final = "🟡 проверки не ответили вовремя"   # живой замер не уложился в срок: итог не узнан
NOT_MEASURED: Final = "Железо шлюз ещё не мерил после перезапуска — замер придёт с ближайшим тактом"
# строки таблицы железа
RAM: Final = "RAM"
DISK: Final = "Диск"
POWER: Final = "Питание"
MODULE: Final = "Модуль awg"
SMART_FAIL: Final = "🔴 SMART сообщает о сбое"
SMART_OK: Final = "SMART в порядке"
POWER_OK: Final = "в порядке"
REPLACE_DISK: Final = "Замени носитель: настройки шлюза сохраняются в резервную копию сервера AWG"
CHECK_POWER: Final = "Проверь блок питания"
REFRESH: Final = "🔄"
REPAIR: Final = "🚑 Восстановить"
# исходы «🚑 Восстановить»
REPAIRED: Final = "Шлюз восстановлен"
GOING: Final = "Перезапуск обвязки начат и ещё идёт — итог в «🩺 Здоровье» через пару минут"
UNSURE: Final = "Начат ли перезапуск обвязки, не узнать — загляни в «🩺 Здоровье» через пару минут"
EARLY: Final = "обвязку перевыставляли меньше 10 минут назад"
FAILED: Final = "обвязка не применилась"
APPLYING: Final = "шлюз сейчас применяет настройки"



class Note(Protocol):
    """Пояснение проверки, как его отдаёт монитор шлюза: код и названное."""
    @property
    def code(self) -> str: ...
    @property
    def names(self) -> tuple[str, ...]: ...
    @property
    def number(self) -> int | None: ...
    @property
    def since(self) -> Moment | None: ...


# код проверки → имя; перечень кодов — договор шлюза, полноту сверяет тест
CHECKS: Final[Mapping[str, str]] = {
    "guard": "Обвязка", "ip_forward": "Пересылка пакетов", "masq_isolation": "Изоляция маскарада",
    "chains": "Цепочки файервола", "forward_policy": "Политика пересылки", "unit": "Автозапуск обвязки",
    "uplink_policy": "Маршрут через аплинк", "uplink_masq": "Маскарад аплинка", "client_masq": "Маскарад пользователей",
    "router_masq": "Маскарад к роутеру", "tg_route": "Маршруты Telegram", "gh_route": "Маршруты GitHub",
    "peer_nets": "Подсети других шлюзов", "link": "Линк", "module": "Модуль AWG", "egress": "Выход наружу",
    "lists_script": "Скрипт списков", "transit": "VPN за шлюзом", "resolver": "Резолвер", "upstream": "Вышестоящий DNS",
    "lan_table": "Таблица локальной сети", "lists": "Списки локальной сети", "lan_traffic": "Трафик из локальной сети",
    "lan_dns": "DNS из локальной сети", "own_lists": "Свои списки", "smb_own": "SMB: свои", "smb_peers": "SMB: внешние",
    "ssh_port": "Порт SSH", "ssh_filter": "Фильтр SSH",
}
THROTTLE: Final[Mapping[str, str]] = {
    "under_voltage": "недонапряжение", "freq_capped": "частота ограничена", "throttled": "троттлинг",
    "soft_temp_limit": "мягкий предел температуры",
}
# занятая обвязка шлюза (`busy{why}`): ничего не тронуто
BUSY: Final[Mapping[str, str]] = {
    "applying": APPLYING,
    **{code: why.APPLY[code][1](code, 0) for code in ("activating", "retrying", "unit_unread")},
}

Said = Callable[[Note, Clock], str]


def _code(s: str) -> str:
    return f"<code>{html.escape(s, quote=False)}</code>"


def _names(n: Note) -> str:
    return ", ".join(_code(str(x)) for x in n.names if x)


def _with(lead: str, tail: Callable[[Note], str]) -> Said:
    """Слова, к которым приписано названное (имена или число); названного нет — одни слова."""
    def said(n: Note, _clock: Clock) -> str:
        more = tail(n)
        return f"{lead} {more}" if more else lead
    return said


def _same(words: str) -> Said:
    return lambda _n, _clock: words


def _number(n: Note) -> str:
    return "" if n.number is None else num(n.number)


def _silent(n: Note, clock: Clock) -> str:
    who = _names(n)
    since = f" {clock.tg_r(n.since)}" if n.since is not None else ""
    return f"{who} молчит{since}" if who else f"молчит{since}"


def _failed(n: Note, _clock: Clock) -> str:
    """Порт 53 занят чужим — слова уведомления о VPN за шлюзом; иное — что не удалось, именами."""
    if n.names and n.names[0] == "lan_port53":
        return html.escape(own.transit_check({"note": "failed", "names": ",".join(n.names)}), quote=False)
    return _with("сбой:", _names)(n, _clock) if n.names else "сбой"


def _moved(n: Note, _clock: Clock) -> str:
    was, now = (*n.names, "", "")[:2]
    return f"было {_code(was)}, стало {_code(now)}" if was and now else "сменилось"


def _stale(n: Note, clock: Clock) -> str:
    return "сервер не подтвердил правки" + (f", отправлены {clock.tg_r(n.since)}" if n.since is not None else "")


NOTES: Final[Mapping[str, Said]] = {
    "unread": _same("хост не ответил"),
    "off": _same("выключено"),
    "absent": _with("не найдено:", _names),
    "subnet_missing": _with("нет подсети пользователей", _names),
    "subnet_unknown": _same("подсеть пользователей не узнать"),
    "missing": lambda n, c: _with("нет:", _names)(n, c) if n.names else _with("не хватает:", _number)(n, c),
    "foreign_drop": _with("чужая политика пересылки", _names),
    "disabled": _with("автозапуск выключен:", _names),
    "no_uplink": _same("аплинка нет"),
    "other_iface": _with("маскарад не на интерфейсе маршрута по умолчанию", _names),
    "unconfirmed": _same("не подтверждено"),
    "no_default_route": _same("маршрута по умолчанию нет"),
    "no_gateway": _same("у маршрута по умолчанию нет роутера"),
    "rule_extra": _with("лишнее правило:", _names),
    "outside_lan": _with("вне локальной сети:", _names),
    "moved": _moved,
    "no_rule": _with("правила нет:", _names),
    "down": lambda n, c: f"{_names(n)} не работает" if n.names else "опущен",
    "never": _same("рукопожатия не было"),
    "silent": _silent,
    "all": _with("во всех ядрах:", _number),
    "by_traffic": _same("подтверждено трафиком"),
    "by_probe": lambda n, c: f"проба {num(n.number)} мс" if n.number is not None else "подтверждено пробой",
    "first_tick": _same("ждёт первого замера"),
    "old_script": _same("скрипт обвязки прежнего выпуска"),
    "failed": _failed,
    "no_link": _with("правки ждут линка:", _number),
    "stale_server": _stale,
    "pending": lambda n, c: _with("ждёт", _names)(n, c) if n.names else _with("ждут отправки:", _number)(n, c),
    "rejected": _with("не приняты:", _number),
    "synced": _same("согласованы с сервером"),
    "first": _same("первая отправка"),
    "unfilled": _same("набор адресов не перестроен"),
    "count": _with("серверов:", _number),
    "sshd_down": _same("sshd не запущен"),
    "not_on_port": _with("таблица не на порту sshd", _number),
    "no_filter_chain": _same("фильтр включён, а цепочки ssh_in нет"),
    "unknown": _same(""),
}


def check(code: str) -> str:
    return CHECKS[code]


def note(n: Note | None, clock: Clock) -> str:
    """Пояснение проверки словами (HTML); пояснения нет или код незнаком — пусто."""
    if n is None:
        return ""
    said = NOTES.get(n.code)
    return "" if said is None else said(n, clock)


def lines(mark: str, rows: Iterable[tuple[str, Note | None]], clock: Clock) -> str:
    """Строки проверок одного знака таблицей: имя слева, пояснение справа."""
    return rich.table([(f"{mark} {check(code)}", note(n, clock)) for code, n in rows])


def head(host: str) -> str:
    """Подпись первой строки — машина шлюза; она же — подпись подсветки исхода."""
    return f"🩺 <b>{html.escape(host, quote=False)}</b>"


def problems(n: int) -> str:
    return f"🔴 проблем: {n}"


def throttle(codes: Iterable[str]) -> str:
    return "; ".join(THROTTLE[c] for c in codes)


def power_bad(codes: Iterable[str]) -> str:
    return f"⚠️ {throttle(codes)}"


def power_was(codes: Iterable[str]) -> str:
    return f"{POWER_OK}; с загрузки было: {throttle(codes)}"


def ram_free(n: int) -> str:
    return f"свободно {amount(n, MIB)} МБ"


def disk_free(n: int) -> str:
    """Меньше 10 ГБ — с дробью, больше — целыми: дробь у большого числа ничего не говорит."""
    shown = amount(n, GIB) if n < 10 * GIB else num(round(n / GIB))
    return f"свободно {shown} ГБ"


def module(version: str, kernels: int | None) -> str:
    """Версия модуля; ядер несколько и собран для всех — так и сказано: у одного ядра это ничего не сообщает."""
    tail = f" · для всех ядер ({kernels})" if kernels is not None else ""
    return html.escape(version, quote=False) + tail


def foot(clock: Clock, at: Moment, refresh: str) -> str:
    return rich.foot(f"замер {clock.tg_r(at)} {refresh}")


def ask(name: str, carries: bool) -> tuple[str, ...]:
    """Вопрос «Восстановить?»: перерыв РФ-доступа называется, только если шлюз несёт трафик."""
    cut = " — РФ-доступ у всех прервётся на секунды" if carries else ""
    return (rich.para(f"🚑 <b>Восстановить {html.escape(name, quote=False)}?</b>"),
            rich.para(f"Переставлю правила шлюза и переподниму линк{cut}"))


def not_repaired(reason: str) -> str:
    """Отказ простым текстом: его экранирует показ."""
    return f"Шлюз не восстановлен: {reason}. Повтори через минуту"


def failed_why(code: str, detail: str) -> str:
    """Почему не поднялось: текст системы, а нет его — слова кода обвязки; нет и их — общие."""
    return detail.strip() or why.cfg_why(code) or FAILED


__all__ = ["APPLYING", "BUSY", "CHECKS", "CHECK_POWER", "DISK", "EARLY", "FAILED", "GOING", "MODULE", "NONE",
           "NOTES", "NOT_MEASURED", "POWER", "POWER_OK", "RAM", "REFRESH", "REPAIR", "REPAIRED", "REPLACE_DISK",
           "SMART_FAIL", "SMART_OK", "THROTTLE", "TITLE", "UNANSWERED", "UNSURE", "ask", "check", "disk_free",
           "failed_why", "foot", "head", "lines", "module", "not_repaired", "note", "power_bad", "power_was",
           "problems", "ram_free", "throttle"]
