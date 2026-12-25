"""root.py — слова корня «⚙️ Настройки»: что настроено в каждом разделе — одной строкой. Чего прочитать не вышло
(`None`), того в строке нет: дверь раздела остаётся."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render.settings import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step
from awgbot.render.units import plural_ru
from awgbot.render.words import ver

NO_GATEWAYS: Final = "не подключены"


def _joined(*parts: str) -> str:
    return " · ".join(filter(None, parts))


def _word(on: bool) -> str:
    return "вкл" if on else "выкл"


def notify(quiet: tuple[int, int] | None, alerts: bool) -> str:
    """`quiet` — часы начала и конца; `None` — выключены."""
    return _joined("без тихих часов" if quiet is None else f"тихие часы {quiet[0]}–{quiet[1]}", f"алерты {_word(alerts)}")


def server(port: int | None, own_dns: bool | None) -> str:
    return _joined(f"порт {port}" if port else "", "" if own_dns is None else f"свой DNS {_word(own_dns)}")


def ssh(port: int, allow: int | None) -> str:
    """`allow` — сколько адресов пускает фильтр; `None` — он выключен."""
    return _joined(f"порт {port}", "отовсюду" if allow is None else f"{allow} {plural_ru(allow, 'адрес', 'адреса', 'адресов')}")


def mail(login: str) -> str:
    return _e(login) if login else "не подключена"


def subs(grace_days: int) -> str:
    return f"отсрочка {grace_days} дн."


def phrase(given: bool) -> str:
    """Задана ли ключевая фраза резервных копий."""
    return "шифрование вкл" if given else "⚠️ нет ключевой фразы"


def backups(when: tuple[int, int] | None, locked: bool | None) -> str:
    """`when` — день месяца и час копии по расписанию, `None` — выключена; `locked` — задана ли ключевая фраза."""
    return _joined("выкл" if when is None else f"{when[0]}-го в {terms.hour(when[1])}",
                   "" if locked is None else phrase(locked))


def updates(available: str) -> str:
    return f"доступна {_e(ver(available))}" if available else ""


def page(steps: Sequence[Step], version: str, rows: Iterable[tuple[str, str]]) -> str:
    return rich.path(*steps, Step(terms.ROOT), tail=ver(version) if version else "") + rich.facts(rows)


__all__ = ["NO_GATEWAYS", "backups", "mail", "notify", "page", "phrase", "server", "ssh", "subs", "updates"]
