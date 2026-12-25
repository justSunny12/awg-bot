"""resolver.py — слова экрана «🔒 Свой резолвер»: что он даёт, чего стоит и что решено. Предложение при старте — теми же
словами (`render/dns`)."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render import dns
from awgbot.render.settings import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

NOW_PUBLIC: Final = "Сейчас DNS пользователей публичный"
LATER: Final = "Свой резолвер — при следующем переезде"
NEVER: Final = "DNS пользователей остаётся публичным"


def blocked(reason: str) -> str:
    return f"Переехать сейчас нельзя: {reason}"


def blocked_toast(reason: str) -> str:
    return f"{blocked(reason)}. Решение записано — при следующем переезде"


def page(steps: Sequence[Step], own: str, answers: str, *, pending: bool, reason: str) -> str:
    """`reason` — почему переезд сейчас не начать; пусто — можно."""
    return "".join([rich.path(*steps, Step(terms.step(terms.RESOLVER))),
                    rich.para(NOW_PUBLIC + (", при переезде станет свой" if pending else "")), rich.para(dns.own_offer(own)),
                    rich.para(f"🚚 {_e(blocked(reason))}") if reason else "",
                    rich.quote(*dns.PRIVATE_DNS_WHAT.split("\n"), more=True), answers])


__all__ = ["LATER", "NEVER", "NOW_PUBLIC", "blocked", "blocked_toast", "page"]
