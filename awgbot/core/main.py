"""main.py — процесс core: `python -m awgbot core`.

Где что лежит, говорит юнит окружением — конфигурацию остальных частей core
не читает:
    AWG_CORE_SOCK       сокет команд                 /run/awg-core/core.sock
    AWG_CORE_STATE      каталог состояния core       /var/lib/awg-core
    AWG_CORE_SCRIPTS    каталог скриптов поставки    /opt/awg-bot/install/
    AWG_CORE_AWG_DIR    каталог конфигов AWG         /etc/amnezia/amneziawg
    AWG_CORE_DNSMASQ_CONF  файл списков доменов в конфиге резолвера  /etc/dnsmasq.d/awgbot-routing.conf
    AWG_CORE_DNSMASQ_UNIT  служба резолвера пользователей            dnsmasq
    AWG_CORE_AWG_BOT    установщик поставки          /usr/local/bin/awg-bot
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
import re
import signal
import stat
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping

from awgbot.common import log as reqlog
from awgbot.core import server, tick
from awgbot.core.desired import Desired
from awgbot.core.os.host import LinuxHost
from awgbot.core.os.programs import AWG_BOT, LAN_HELPERS
from awgbot.proto import hello
from awgbot.proto.errors import ApiError
from awgbot.proto.transport.local import UnixServer

log = logging.getLogger("awgbot.core")
_UNIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}")       # имя службы systemd


@dataclass(frozen=True)
class Settings:
    sock: str
    state: Path
    scripts: str
    awg_dir: str
    dnsmasq_conf: str
    dnsmasq_unit: str
    agent_uid: int
    sock_gid: int | None
    awg_bot: str = AWG_BOT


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

    def unit(key: str, default: str) -> str:
        value = env.get(key, default)
        if _UNIT_NAME.fullmatch(value) is None:
            raise ValueError(f"{key}: нужно имя службы, а не {value!r}")
        return value

    scripts = path("AWG_CORE_SCRIPTS", "/opt/awg-bot/install/")
    uid = number("AWG_CORE_AGENT_UID", 0)
    assert uid is not None
    return Settings(sock=path("AWG_CORE_SOCK", "/run/awg-core/core.sock"),
                    state=Path(path("AWG_CORE_STATE", "/var/lib/awg-core")),
                    scripts=scripts if scripts.endswith("/") else scripts + "/",
                    awg_dir=path("AWG_CORE_AWG_DIR", "/etc/amnezia/amneziawg"),
                    dnsmasq_conf=path("AWG_CORE_DNSMASQ_CONF", "/etc/dnsmasq.d/awgbot-routing.conf"),
                    dnsmasq_unit=unit("AWG_CORE_DNSMASQ_UNIT", "dnsmasq"),
                    agent_uid=uid, sock_gid=number("AWG_CORE_SOCK_GID", None),
                    awg_bot=path("AWG_CORE_AWG_BOT", AWG_BOT).rstrip("/"))


def trusted_dir(path: str) -> str:
    """Каталог, содержимому которого core доверяет как своему (конфиги
    интерфейсов: их директивы исполняются при подъёме), обязан принадлежать
    самому процессу или root и не быть доступным на запись группе и остальным —
    как и все каталоги над ним. Иначе тот, кто может в него писать, получает
    права core. Каталога ещё нет — проверять нечего: появится — проверит
    следующий старт. Не так — `ValueError`.

    Проверяется каждое звено и названного пути, и настоящего: ссылку, лежащую в
    каталоге, куда пишет кто-то ещё, после проверки перенаправили бы. Отдаётся
    настоящий путь — по нему core и работает, а не по ссылкам."""
    real = os.path.realpath(path)
    for start in dict.fromkeys((os.path.abspath(path), real)):
        _trusted_chain(start, leaf=start)
    return real


def _trusted_chain(path: str, *, leaf: str) -> None:
    here = path
    while True:
        try:
            st = os.lstat(here)                  # само звено, а не то, на что оно указывает: у ссылки свой владелец
        except FileNotFoundError:
            pass
        else:
            if st.st_uid not in (0, os.geteuid()):
                raise ValueError(f"каталог {here}: чужой владелец (uid {st.st_uid})")
            # Липкий бит (/tmp) не даёт чужим менять имена, которые уже есть, — этого хватает
            # каталогам НАД нашим, но не ему самому: в нём любой завёл бы новый конфиг.
            sticky = bool(st.st_mode & 0o1000) and here != leaf
            if not stat.S_ISLNK(st.st_mode) and st.st_mode & 0o022 and not sticky:
                raise ValueError(f"каталог {here}: доступен на запись группе или остальным")
        parent = os.path.dirname(here)
        if parent == here:
            return
        here = parent


async def serve(conf: Settings, stop: asyncio.Event) -> None:
    """Поднять core и держать до `stop`."""
    await asyncio.to_thread(hello.fingerprint)                   # до первого соединения и не в цикле событий
    desired = Desired(conf.state / "desired")
    desired.open()
    core = server.build(LinuxHost(scripts=(conf.scripts,), helpers=(*LAN_HELPERS, conf.awg_bot)), desired,
                        awg_dir=conf.awg_dir, state=conf.state, awg_bot=conf.awg_bot,
                        scripts=conf.scripts, dnsmasq_conf=conf.dnsmasq_conf, dnsmasq_unit=conf.dnsmasq_unit,
                        open_dir=os.path.dirname(conf.sock) + "/rsvopen")   # каталог сокета — в памяти (RuntimeDirectory)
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
    ticking = asyncio.ensure_future(_then_tick(core, stop))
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


async def _then_tick(core: "server.Core", stop: asyncio.Event) -> None:
    """Сначала — то, что отложено до открытия сокета (уборка прежней обвязки,
    генераторы), затем такт сверки. Отказ отложенного такту не мешает: такт
    повторит."""
    try:
        await asyncio.to_thread(core.settle)
    except ApiError as e:
        log.error("после старта: отказ (%s %r) — вернёт такт", e.name, e.data)
    except Exception:                                            # noqa: BLE001 — такт обязан пойти
        log.exception("после старта: сбой")
    await tick.run(core.check, stop)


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
        conf = replace(conf, awg_dir=trusted_dir(conf.awg_dir))   # дальше — по настоящему пути, не по ссылкам
    except ValueError as e:
        print(f"[awg-core] {e}", file=sys.stderr)
        return 2
    try:
        asyncio.run(_run(conf))
    except OSError as e:
        print(f"[awg-core] не поднялся: {e}", file=sys.stderr)
        return 1
    return 0
