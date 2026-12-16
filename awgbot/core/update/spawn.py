"""spawn.py — запуск команды установщика временным юнитом и ожидание замка установки.

Временный юнит (`systemd-run --collect`) — потому что в группе процессов службы хоста команда
была бы снята вместе с ней на её же остановке. Ответ `systemd-run` значит только «юнит
поставлен»: отметку замка установки (`update-running` с pid) установщик пишет первым действием
уже в юните. Пока её нет, ни служба хоста, ни агент по отметке занятость не видят, — поэтому
вызывающий держит свой замок `_busy`, пока не увидит живой pid в отметке (`lock_seen`): тогда
«занято» непрерывно от приёма архива до конца установки, и вход заданий в этот промежуток
закрыт. Отметки нет весь срок — установщик уже отказал и вышел (итог скажут его маркеры и
версия), ответ уходит как принятый.
"""
from __future__ import annotations

import secrets
import time
from typing import Callable, Final, Mapping, Sequence

from awgbot.core.os.host import Host
from awgbot.core.update.model import LOCK_POLL_S
from awgbot.proto.errors import ApiError

SPAWN_S: Final = 20.0                    # запуск временного юнита: работы установщика не ждёт


def spawn_failed(program: str, **more: object) -> ApiError:
    return ApiError("failed", {"why": "spawn", "program": program, **more})


def detach(host: Host, prefix: str, argv: list[str], env: Mapping[str, str], *, unit_env: str = "",
           after: Sequence[Sequence[str]] = (), stop_s: int = 0) -> str:
    """Команда установщика временным юнитом; имя юнита — со случайным хвостом
    (повтор не упрётся в «юнит уже есть»). `unit_env` — переменная окружения с именем юнита;
    `after` — команды юнита после выхода основной при любом её исходе (`ExecStopPost=`, по
    порядку); `stop_s` — срок его останова (`TimeoutStopSec=`). Не запустился —
    `failed{why: spawn}`; `systemd-run` не ответил в срок — отказ срока как есть (поставлен ли
    юнит, не известно)."""
    unit = f"{prefix}-{secrets.token_hex(4)}"
    setenv = [f"--setenv={key}={value}" for key, value in {**env, **({unit_env: unit} if unit_env else {})}.items()]
    props = [f"--property=ExecStopPost={' '.join(cmd)}" for cmd in after]
    if stop_s:
        props.append(f"--property=TimeoutStopSec={stop_s}")
    try:
        host.run(["systemd-run", "--collect", "--quiet", *setenv, *props, f"--unit={unit}", *argv], timeout=SPAWN_S)
    except ApiError as e:
        if e.name == "unavailable":                  # systemd-run нет на хосте — тот же исход: не запустился
            raise spawn_failed("systemd-run", detail="absent") from None
        if e.name == "failed" and e.data.get("why") in ("exit", "spawn"):
            raise spawn_failed("systemd-run", **{k: v for k, v in e.data.items()
                                                 if k in ("code", "detail")}) from None
        raise
    return unit


def settled(program: str) -> list[str]:
    """Команда выхода юнита установки и отката набора (`ExecStopPost=`, при любом исходе; отказ её юниту
    не в счёт). Установщик, убитый посреди дела (нехватка памяти, kill -9), своей ловушки не исполняет:
    план возврата или отметка второй половины лежат, службы стоят. `__update_settle` делает то же, что
    загрузка: лежит план или отметка — перезапуск службы хоста (её запуск доводит возврат), иначе
    стоящее — запуск."""
    return ["-" + program, "__update_settle"]


def lock_seen(running: Callable[[], bool], limit_s: float, *, clock: Callable[[], float] = time.monotonic,
              sleep: Callable[[float], None] = time.sleep) -> bool:
    """Ждать, пока `running()` не скажет «замок установки взят», не дольше `limit_s`; ответ —
    увидели ли. Отметка не прочиталась — это ещё не «взят»: установщик мог как раз её писать,
    ждём дальше."""
    deadline = clock() + max(0.0, limit_s)
    while True:
        try:
            if running():
                return True
        except ApiError:
            pass
        left = deadline - clock()
        if left <= 0:
            return False
        sleep(min(LOCK_POLL_S, left))
