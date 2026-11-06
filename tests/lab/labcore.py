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


def install(state: Path | None = None, *, tick: bool = False) -> None:
    """Поставить core этому процессу. `state` — каталог состояния core узла (по
    умолчанию — `core` рядом с данными узла); `tick` — вести такт сверки
    (долгоживущему узлу — да, разовой команде — нет)."""
    from awgbot.common import config
    if config.GUEST:
        return
    from awgbot.core import server
    from awgbot.core.desired import Desired
    from awgbot.core.os.host import LinuxHost
    from awgbot.core.tick import PERIOD_S
    from awgbot.infra import coreclient
    from awgbot.proto.transport.inproc import InProc

    root = state if state is not None else Path(config.DATA_DIR) / "core"
    desired = Desired(root / "desired")
    desired.open()
    core = server.build(LinuxHost(scripts=()), desired, awg_dir=config.AWG_DIR, state=root)
    try:
        core.restore()
    except Exception as e:                                   # noqa: BLE001 — как у процесса core: вернёт такт
        log.warning("принятое состояние на узел не встало: %s", e)
    link = InProc(core.dispatcher, client="agent", part="agent", via="core")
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


def _quiet(step) -> None:
    try:
        step()
    except Exception as e:                                   # noqa: BLE001
        log.warning("core узла: %s", e)
