"""model.py — соответствия состояний автоматов перечням ресурсов экранов (`reads`): что из строки автомата видит
экран. Ресурсы — `reserve.res.model`; состояния и проекции автоматов — `fsm/views.py`. Своих типов ресурсов здесь нет.

Правило: ресурс называет понятие пары, а не шаг автомата: шаги переезда — шесть позиций живого сообщения хода
(`MoveStep`, как в 4.2.0), приём — пять состояний (`res.InState`), мои пользователи — четыре (`res.OutState`).
Соответствие — данные (константы ниже); сборщик берёт их, а не свою копию правила.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.reserve.fsm.views import BackState, InState, OutState
from awgbot.agent.reserve.res.model import InState as InWord
from awgbot.agent.reserve.res.model import MoveStep
from awgbot.agent.reserve.res.model import OutState as OutWord

# шаг переезда по строке `out` («состояние/шаг»); `home`, `away` — шага нет
MOVE_STEP: Final[Mapping[str, MoveStep]] = {
    "preparing/pkg": "data",
    "preparing/eph": "key",
    "opening": "raising",
    "pointing": "record",
    "handing": "handing",
    "confirming": "handed",
    "confirming/verdict": "handed",
}

# мои пользователи по строке `out` при `back` в `idle` / `forced` (иначе — `returning`)
OUT_WORD: Final[Mapping[OutState, OutWord]] = {
    "home": "home",
    "preparing": "leaving",
    "opening": "leaving",
    "pointing": "leaving",
    "handing": "leaving",
    "confirming": "leaving",
    "away": "away",
}

# состояния `back`, при которых мои пользователи «возвращаются»; `relaying` — дома, хвост пересылается (экран — срок
# `relay_until`); `forced` — рычаг выдан и ждёт слияния: пользователи здесь, строка «вернул без второго сервера»
RETURNING: Final[frozenset[BackState]] = frozenset({"asking", "merging", "restarting", "taking_tg", "pointing_back",
                                                    "releasing_peer"})

# приём пользователей второй стороны по строке `in`: `holding` — VPN здесь, бот не взят (как `serving` без `tg`)
IN_WORD: Final[Mapping[InState, InWord]] = {
    "idle": "idle",
    "opening": "taking",
    "cloning": "taking",
    "serving_wait": "taking",
    "record_unknown": "taking",
    "holding": "serving",
    "serving": "serving",
    "releasing": "releasing",
    "relaying": "relaying",
}

__all__ = ["IN_WORD", "MOVE_STEP", "OUT_WORD", "RETURNING"]
