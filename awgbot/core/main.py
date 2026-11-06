"""main.py — процесс core: `python -m awgbot core`.

Где что лежит, говорит юнит окружением — конфигурацию остальных частей core
не читает:
    AWG_CORE_SOCK       сокет команд                 /run/awg-core/core.sock
    AWG_CORE_STATE      каталог состояния core       /var/lib/awg-core
    AWG_CORE_SCRIPTS    каталог скриптов поставки    /opt/awg-bot/install/
    AWG_CORE_AWG_DIR    каталог конфигов AWG         /etc/amnezia/amneziawg
    AWG_CORE_AGENT_UID  пользователь агента          0 (пока прежний процесс работает от root)
    AWG_CORE_SOCK_GID   группа файла сокета          группа процесса

Порядок старта: отпечаток поставки (до всего — по нему сверяется привет),
каталог принятого состояния, ограждающие ресурсы из него на хост, сокет, такт
сверки. Остановка по SIGTERM и SIGINT: приём
закрыт, начатые команды дожидаются своего срока.

Коды выхода: 0 — остановлен по сигналу; 1 — не поднялся (причина строкой в
журнале); 2 — окружение задано неверно.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from awgbot.common import log as reqlog
from awgbot.core import server, tick
from awgbot.core.desired import Desired
from awgbot.core.os.host import LinuxHost
from awgbot.proto import hello
from awgbot.proto.errors import ApiError
from awgbot.proto.transport.local import UnixServer

log = logging.getLogger("awgbot.core")


@dataclass(frozen=True)
class Settings:
    sock: str
    state: Path
    scripts: str
    awg_dir: str
    agent_uid: int
    sock_gid: int | None


def settings(env: Mapping[str, str]) -> Settings:
    """Окружение юнита → настройки процесса; негодное значение — `ValueError`."""
    def path(key: str, default: str) -> str:
        value = env.get(key, default)
        if not value.startswith("/") or os.path.normpath(value) != value.rstrip("/") or "\0" in value:
            raise ValueError(f"{key}: нужен полный путь, а не {value!r}")
        return value

    def number(key: str, default: int | None) -> int | None:
        raw = env.get(key)
        if raw is None:
            return default
        if not (raw.isascii() and raw.isdigit()) or len(raw) > 10:
            raise ValueError(f"{key}: нужно число, а не {raw!r}")
        return int(raw)

    scripts = path("AWG_CORE_SCRIPTS", "/opt/awg-bot/install/")
    uid = number("AWG_CORE_AGENT_UID", 0)
    assert uid is not None
    return Settings(sock=path("AWG_CORE_SOCK", "/run/awg-core/core.sock"),
                    state=Path(path("AWG_CORE_STATE", "/var/lib/awg-core")),
                    scripts=scripts if scripts.endswith("/") else scripts + "/",
                    awg_dir=path("AWG_CORE_AWG_DIR", "/etc/amnezia/amneziawg"),
                    agent_uid=uid, sock_gid=number("AWG_CORE_SOCK_GID", None))


async def serve(conf: Settings, stop: asyncio.Event) -> None:
    """Поднять core и держать до `stop`."""
    await asyncio.to_thread(hello.fingerprint)                   # до первого соединения и не в цикле событий
    desired = Desired(conf.state / "desired")
    desired.open()
    core = server.build(LinuxHost(scripts=(conf.scripts,)), desired, awg_dir=conf.awg_dir, state=conf.state,
                        scripts=conf.scripts)
    try:
        await asyncio.to_thread(core.restore)                    # ограждающие ресурсы — до первой команды
    except ApiError as e:                                        # отказ хоста — строкой: трасса о нём ничего не скажет
        log.error("принятое состояние на хост не встало (%s %r) — вернёт такт", e.name, e.data)
    except Exception:                                            # noqa: BLE001 — без них core всё равно нужен: такт вернёт
        log.exception("принятое состояние на хост не встало — вернёт такт")
    listener = UnixServer(conf.sock, core.dispatcher, part="core",
                          classify=server.classify(conf.agent_uid), shares=server.SHARES,
                          mode=0o660, group=conf.sock_gid)
    await listener.start()
    log.info("core слушает %s", conf.sock)
    ticking = asyncio.ensure_future(tick.run(core.check, stop))
    try:
        await stop.wait()
    finally:
        await listener.close()
        await asyncio.gather(ticking, return_exceptions=True)
        try:
            await asyncio.to_thread(core.stop)                   # что модули сохраняют напоследок
        except Exception:                                        # noqa: BLE001 — остановку это не держит
            log.exception("сохранение при остановке не удалось")
        log.info("core остановлен")


async def _run(conf: Settings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await serve(conf, stop)


def main() -> int:
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(reqlog.RequestFilter())
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s%(req)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    try:
        conf = settings(os.environ)
    except ValueError as e:
        print(f"[awg-core] {e}", file=sys.stderr)
        return 2
    try:
        asyncio.run(_run(conf))
    except OSError as e:
        print(f"[awg-core] не поднялся: {e}", file=sys.stderr)
        return 1
    return 0
