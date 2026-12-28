"""checknotes.py — пояснение проверки шлюза словами: одни на «🩺 Здоровье» и в уведомлениях о тревоге.

Коды — договор шлюза (`gw.model.NoteCode`), полноту сверяет тест. Имена в пояснении — данные хоста, экранируются здесь.
"""
from __future__ import annotations

import html
from collections.abc import Callable, Mapping
from typing import Final, Protocol, Sequence

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.textfmt.base import num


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


def port53(names: Sequence[str]) -> str:
    """Порт 53 занят чужим процессом — его имя и адрес словами (что из них узнано; сырой текст): без них администратору
    нечего освобождать. `names` — код, имя, адрес."""
    _code_, who, where = (*names, "", "", "")[:3]
    return (f"порт 53{f' на {where}' if where else ''} занят чужим процессом{f' «{who}»' if who else ''} — освободи порт, "
            "затем «🚑 Восстановить»")


# почему обвязка не поставила локальную сеть (`core.link.model.LanFail`); порт 53 — со своими данными (`port53`)
LAN_FAIL: Final[Mapping[str, str]] = {
    "lan_busy": "списки локальной сети не обновились за 2 минуты — жду следующей попытки",
    "lan_no_subnet": "локальная подсеть не задана — задай её в «🗺 Подсети» карточки шлюза",
    "lan_no_addr": "у шлюза нет адреса из локальной подсети — проверь его сеть и «🗺 Подсети»",
    "lan_no_uplink": "аплинк шлюза не известен",
    "pkg_install": "пакеты для локальной сети не установились",
    "nft_rejected": "таблица локальной сети не применилась",
    "lan_table": "таблица локальной сети не применилась",
    "dnsmasq_test": "резолвер не принял свою конфигурацию",
    "dnsmasq_down": "резолвер не запустился",
}


def lan_fail(names: Sequence[str]) -> str:
    """Отказ локальной сети словами (сырой текст) по пояснению `failed`: код, у порта 53 — имя и адрес; иное — пусто."""
    code = names[0] if names else ""
    return port53(names) if code == "lan_port53" else LAN_FAIL.get(code, "")


Said = Callable[[Note, "Clock | None"], str]


def _code(s: str) -> str:
    return f"<code>{html.escape(s, quote=False)}</code>"


def _names(n: Note) -> str:
    return ", ".join(_code(str(x)) for x in n.names if x)


def _with(lead: str, tail: Callable[[Note], str]) -> Said:
    """Слова, к которым приписано названное (имена или число); названного нет — одни слова."""
    def said(n: Note, _clock: Clock | None) -> str:
        more = tail(n)
        return f"{lead} {more}" if more else lead
    return said


def _same(words: str) -> Said:
    return lambda _n, _clock: words


def _number(n: Note) -> str:
    return "" if n.number is None else num(n.number)


def _silent(n: Note, clock: Clock | None) -> str:
    who = _names(n)
    since = f" {clock.tg_r(n.since)}" if n.since is not None and clock is not None else ""
    return f"{who} молчит{since}" if who else f"молчит{since}"


def _failed(n: Note, _clock: Clock | None) -> str:
    """Отказ локальной сети — теми же словами, что в уведомлении о VPN за шлюзом; иное — что не удалось, именами."""
    said = lan_fail(n.names)
    if said:
        return html.escape(said, quote=False)
    return _with("сбой:", _names)(n, _clock) if n.names else "сбой"


def _moved(n: Note, _clock: Clock | None) -> str:
    was, now = (*n.names, "", "")[:2]
    return f"было {_code(was)}, стало {_code(now)}" if was and now else "сменилось"


def _stale(n: Note, clock: Clock | None) -> str:
    return "сервер не подтвердил правки" + (f", отправлены {clock.tg_r(n.since)}" if n.since is not None and clock is not None
                                             else "")


NOTES: Final[Mapping[str, Said]] = {
    "unread": _same("хост не ответил"),
    "off": _same("выключено"),
    "absent": lambda n, c: _with("не найдено:", _names)(n, c) if n.names else "не найдено",
    "subnet_missing": _with("нет подсети пользователей", _names),
    "subnet_unknown": _same("подсеть пользователей не узнать"),
    "missing": lambda n, c: _with("нет:", _names)(n, c) if n.names else
    "не поставлены" if n.number is None else _with("не хватает:", _number)(n, c),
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


def note(n: Note | None, clock: Clock | None = None) -> str:
    """Пояснение проверки словами (HTML); пояснения нет или код незнаком — пусто. Без часов (уведомление: момента в поле
    события нет) — без «с какого момента»."""
    if n is None:
        return ""
    said = NOTES.get(n.code)
    return "" if said is None else said(n, clock)


__all__ = ["LAN_FAIL", "NOTES", "Note", "lan_fail", "note", "port53"]
