"""Core узла стенда.

Узел стенда — один процесс прежнего рантайма в своём сетевом пространстве
(`nsenter --net`); пространство файлов у узлов общее, поэтому сокет core по
пути из юнита у них был бы один на всех. Здесь core собирается в самом
процессе узла над настоящим хостом его пространства: команды прежнего слоя
доходят до настоящих nft, awg и ip этого узла тем же кодом core, что на
хостах, — без сокета между ними (сокет, юнит и процесс core проверяются
отдельно, не сценариями пары). Принятое состояние узла — в его рабочем
каталоге; такт сверки идёт фоновым потоком, как у процесса core.

Гостевой экземпляр core не получает: гость к core хоста не ходит.
"""
from __future__ import annotations

import atexit
import logging
import threading
from pathlib import Path

log = logging.getLogger("lab.core")


def install(state: Path | None = None, *, tick: bool = False, awg_bot: str | None = None,
            open_dir: str | None = None) -> None:
    """Поставить core этому процессу. `state` — каталог состояния core узла (по
    умолчанию — `core` рядом с данными узла); `tick` — вести такт сверки
    (долгоживущему узлу — да, разовой команде — нет); `awg_bot` — программа, которой
    core ставит процесс открытия резерва (`<программа> reserve open …`; на хосте —
    установщик поставки), `open_dir` — каталог core для входа процесса открытия и
    временных файлов сертификата (у узлов стенда файловое пространство общее)."""
    from awgbot.common import config
    if config.GUEST:
        return
    from awgbot.core import server
    from awgbot.core.desired import Desired
    from awgbot.core.tick import PERIOD_S
    from awgbot.infra import coreclient

    root = state if state is not None else Path(config.DATA_DIR) / "core"
    desired = Desired(root / "desired")
    desired.open()
    # Файл таблицы файервола и общий конфиг nftables — у каждого узла свои: на хосте это
    # /etc/nftables.d и /etc/nftables.conf, общие для всех пространств стенда. Служба nftables
    # ВМ не включается: постоянство правил стенду не нужно.
    from awgbot.infra import nftguard
    nftguard.RULES_FILE = str(root / "guard.nft")
    scripts = str(Path(config.BASE_DIR) / "install") + "/"      # скрипт зоны резерва — из поставки узла
    from awgbot.core.os.programs import AWG_BOT
    from awgbot.core.zone.opener import OPEN_DIR
    core = server.build(_LabHost(scripts=(scripts,)), desired, awg_dir=config.AWG_DIR, state=root, scripts=scripts,
                        fw_rules=nftguard.RULES_FILE, fw_conf=str(root / "nftables.conf"),
                        gw_lock=str(root / "awg-gw-apply.lock"), awg_bot=awg_bot or AWG_BOT,
                        open_dir=open_dir or OPEN_DIR)
    try:
        core.restore()
    except Exception as e:                                   # noqa: BLE001 — как у процесса core: вернёт такт
        log.warning("принятое состояние на узел не встало: %s", e)
    link = own_link(core.dispatcher)
    link.hello()
    coreclient.use(link)
    atexit.register(_quiet, core.stop)
    if tick:
        stop = threading.Event()

        def loop() -> None:
            while not stop.wait(PERIOD_S):
                _quiet(core.check)
        threading.Thread(target=loop, name="lab-core-tick", daemon=True).start()
        atexit.register(stop.set)


def own_link(dispatcher):
    """Связь этого процесса с core в процессе — с теми же классом и частью, что на хосте
    через сокет: класс — по юниту и uid процесса (`server.classify`), часть — та, что
    назвал бы клиент прежнего кода (`coreclient.own_part`). Процесс открытия резерва на
    стенде идёт в том же юните, что на хосте, — он класс `open` со своими командами, а не
    агент со всеми: расхождение части с классом здесь — тот же отказ привета, что на хосте."""
    import os
    from awgbot.core import server
    from awgbot.infra import coreclient
    from awgbot.proto.transport.fds import Cred
    from awgbot.proto.transport.inproc import InProc
    # пользователь узла — тот, под кем узел запущен: класс решают юнит (как на хосте) и он
    client = server.classify(agent_uid=os.getuid())(Cred(os.getuid(), os.getgid(), os.getpid()))
    if client is None:
        raise RuntimeError("процессу этого юнита core класса не выдаёт")
    return InProc(dispatcher, client=client, part=coreclient.own_part(), via="core")


def _lab_host():
    from awgbot.core.os.host import Done, LinuxHost

    class LabHost(LinuxHost):
        """Хост узла стенда: всё настоящее, кроме включения службы nftables в ВМ."""

        def run(self, argv, **kw):
            if list(argv) == ["systemctl", "enable", "nftables"]:
                return Done(0, "", "")
            return super().run(argv, **kw)
    return LabHost


def _LabHost(**kw):
    return _lab_host()(**kw)


def _quiet(step) -> None:
    try:
        step()
    except Exception as e:                                   # noqa: BLE001
        log.warning("core узла: %s", e)
