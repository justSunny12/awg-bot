"""move.py — слова «🚚 Порт или подсеть»: что получит новый интерфейс, ввод своего порта и подсети, ход и итог подъёма.

Отказ подъёма называет причину без текста системы и путей: они — в журнале. Слова причин — те же, что у событий
переезда (`render/migration`).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from awgbot.render import migration
from awgbot.render.settings import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step
from awgbot.render.units import plural_ru

TITLE: Final = "🚚 Порт или подсеть"
NOW: Final = "Сейчас"
PORT: Final = "Новый порт"
SUBNET: Final = "Новая подсеть"
DNS: Final = "DNS"
RANDOM: Final = "случайный высокий"
FREE: Final = "первая свободная"
OWN_DNS: Final = "станет свой резолвер"
GO: Final = "🚚 Поднять интерфейс"

WARN: Final = ("⚠️ При завершении переезда устройства, не применившие новую конфигурацию, потеряют доступ — но перевыпуск "
               "конфигурации по ним останется доступен")
# раскрытое пояснение — не выше экрана телефона: в нём только то, чего не сказали абзацы над ним
NOTE: Final = ("Порт и подсеть вшиты в ссылки, поэтому меняются только переездом;\n"
               "прежние конфигурации работают до завершения — переходят, когда удобно;\n"
               "отменить переезд можно в любой момент — без последствий;\n"
               "кого отключит завершение, бот назовёт поимённо до подтверждения")

BAD_PORT: Final = "Порт — число от 1 до 65535, попробуй ещё раз"
BAD_SUBNET: Final = "Подсеть — вида 10.20.30.0/24, попробуй ещё раз"
NOT_PRIVATE: Final = "Подойдёт только частная подсеть: 10.x, 172.16–172.31 или 192.168.x"

GOING: Final = "🚚 Поднимаю новый интерфейс: ключи, порт, обфускация, автозагрузка — несколько секунд"
FAILED: Final = "⚠️ <b>Новый интерфейс не поднят</b>"
UNTOUCHED: Final = "Ничего не изменилось: прежний интерфейс работает как работал"


def now(port: int | None, subnet: str) -> str:
    return f"порт {port}, {_e(subnet)}" if port else _e(subnet)


def subnet(prefix: str) -> str:
    """Подсеть по первым трём октетам, простым текстом."""
    return f"{prefix}.0/24"


def plan(devices: int, profiles: int) -> str:
    return (f"Вторую конфигурацию получат все устройства, но готовность к завершению переезда считаем по {devices} "
            f"{plural_ru(devices, 'устройству', 'устройствам', 'устройствам')} у {profiles} "
            f"{plural_ru(profiles, 'профиля', 'профилей', 'профилей')} — тем, что были онлайн за последние две недели")


def page(steps: Sequence[Step], rows: Iterable[tuple[str, str]], devices: int, profiles: int, go: str) -> str:
    """`devices`, `profiles` — по кому судится готовность переезда; `go` — ряд кнопки подъёма."""
    return terms.page(steps, TITLE, rows, NOTE, tail=rich.para(plan(devices, profiles)) + rich.para(WARN)) + go


def ask_port() -> tuple[str, ...]:
    return (rich.para(f"✏️ <b>{PORT}</b> · 1–65535"),
            rich.para("Пришли номер порта. 443 подойдёт, если на сервере его никто не слушает: UDP на 443 похож на QUIC. "
                      "Занятый порт не возьму"))


def ask_subnet() -> tuple[str, ...]:
    return (rich.para(f"✏️ <b>{SUBNET}</b> · например, <code>10.20.30.0/24</code>"),
            rich.para("Занятую сервером, шлюзами или их локальными сетями не возьму. 192.168.0.0 и 192.168.1.0 лучше не "
                      "брать: они стоят у большинства роутеров, и устройство с такой же локальной сетью потеряет связь с "
                      "ней"))


def done(interface: str, port: int, prefix: str) -> str:
    return (f"✅ Новый интерфейс поднят: <code>{_e(interface)}</code>, порт {port}, <code>{_e(subnet(prefix))}</code>\n\n"
            "Прежний работает как работал. Дальше — переезд: каждое устройство получит вторую конфигурацию")


def port_taken(port: int | None) -> str:
    """`port` — какой просили; не просили — занятым оказался выбранный подъёмом."""
    return f"порт {port} занят — выбери другой" if port else "порт занят"


def _why(code: str, data: Mapping[str, object], port: int | None) -> str:
    if code in ("preparing", "restart"):
        return migration.blocked(code)
    if code == "blocked":
        return migration.blocked(str(data.get("blocked") or ""), int(str(data.get("generation") or 0)))
    if code == "port":
        return port_taken(port)
    if code == "subnet":
        return migration.subnet_refused(data)
    return migration.why(code)


def refused(code: str, data: Mapping[str, object], port: int | None) -> str | None:
    """Отказ подъёма с кодом `code` (`busy{why}` или `failed{why}`) и его данными; `port` — какой просили. Кода без слов
    — `None`: отказ говорится общими словами, без «ничего не изменилось»."""
    why = _why(code, data, port)
    if not why:
        return None
    return f"{FAILED}\n\n{why[:1].upper()}{why[1:]}\n\n{UNTOUCHED}"


__all__ = ["BAD_PORT", "BAD_SUBNET", "DNS", "FAILED", "FREE", "GO", "GOING", "NOTE", "NOT_PRIVATE", "NOW",
           "OWN_DNS", "PORT", "RANDOM", "SUBNET", "TITLE", "UNTOUCHED", "WARN", "ask_port", "ask_subnet", "done", "now", "page",
           "plan", "port_taken", "refused", "subnet"]
