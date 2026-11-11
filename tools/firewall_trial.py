"""
tools/firewall_trial.py — часть `awg-bot firewall`: обвязка проверки входа,
общая для команд (`setup`, `deny`, `confirm`, `rollback`, `off`): кто начал,
готов ли хост к проверке, итог в чат.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

from awgbot.common import config
from awgbot.domain import fwtrial
from awgbot.domain.notices import firewall as notes
from awgbot.infra import nftguard

READY_WAIT = 30          # сколько секунд ждать базу бота и принятую таблицу: служба могла стартовать только что


def who() -> dict[str, str]:
    """Кто действует из терминала (начал проверку входа, откатил её, выключил
    фильтр): канал — терминал по SSH, пользователь — тот, кто вошёл (под sudo —
    его имя, а не root)."""
    import getpass
    import os
    user = os.environ.get("SUDO_USER") or getpass.getuser()
    return {"channel": fwtrial.SSH, "user": user}


def _hide_cb() -> str:
    from awgbot.bot.callbacks import HideCB
    return HideCB().pack()


def outcome_to_chat(outcome: str, rec: dict | None) -> None:
    """Итог проверки входа — новым сообщением со звуком (правка сообщения в
    Telegram беззвучна) и с одной кнопкой «Скрыть»; сообщение о начале проверки
    при этом убирается — под ним не остаётся кнопки отката."""
    if rec is None:
        return
    _to_chat(notes.trial_outcome(outcome, rec), rec)


def off_to_chat(rec: dict) -> None:
    """То же для проверки, которую сняло выключение фильтра целиком."""
    _to_chat(notes.off_outcome(rec), rec)


def _to_chat(text: str, rec: dict) -> None:
    from awgbot.infra import tgsend
    tgsend.send(text, [(notes.HIDE_BUTTON, _hide_cb())])
    tgsend.retire(int(rec.get("msg") or 0))


def ready(spec_now: Callable[[], Any], wait: int = READY_WAIT, pause: float = 1.0) -> bool:
    """Проверке входа нужны база бота (в ней запись о проверке) и принятая
    таблица в core (к ней возвращаются). Установщик зовёт мастер сразу после
    запуска службы, когда ни того, ни другого ещё может не быть, — ждём. Таблицу
    по текущим настройкам (`spec_now`), не дождавшись, ставим сами: это та же
    таблица, что поставит сверка бота. Базы так и нет — отказ."""
    def accepted() -> bool:
        try:
            return nftguard.accepted()
        except nftguard.GuardError:                  # core ещё не слушает — тоже «не готово»
            return False

    deadline = time.monotonic() + wait
    said = False
    while not (Path(config.DB_PATH).exists() and accepted()):
        if time.monotonic() >= deadline:
            break
        if not said:
            print("жду запуска бота (база и таблица файервола)…")
            said = True
        time.sleep(pause)
    if not Path(config.DB_PATH).exists():
        print("[ОШИБКА] базы бота ещё нет — запусти службу (systemctl start awg-bot) и повтори")
        return False
    if not nftguard.accepted():
        nftguard.apply(spec_now())
    return True
