"""base.py — с чем собирается модуль службы хоста и что сборка от него получает.

Каждый модуль (`core/<модуль>/`) отдаёт сборке одну функцию `build.py::build(base: Base) ->
Built`: исполнитель своего договора (`api.Api`) над общим, что держит служба хоста, и свои
шаги жизни процесса. Сборка (`core/server.py`) знает только эту функцию — не тела модулей и не
их конструкторы; одна и та же функция собирает модуль и для службы хоста сервера, и для
сборки гостевой зоны (`core/guest.py`), различие — в `Base`.

Общее у модулей (`Base`): хост (`os/host.py` — программы и файлы; в зоне — исполнитель
зоны), реестр заданий, хранилище принятых образов, замок обвязки шлюза и пути, которые
задаёт окружение юнита (`Paths`). Свои ресурсы хоста (имена файлов, таблиц, юнитов) модуль
называет сам — в своём закрытом `_res.py`; сюда попадает только то, что различается между
установками и сборками.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from awgbot.core.desired import Desired
from awgbot.core.guest import DnsReload
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.os.host import Host
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import AWG_BOT

Step = Callable[[], None]


@dataclass(frozen=True)
class Paths:
    """Где что лежит на этой установке: окружение юнита службы хоста (`core/main.py`); у
    сборки гостевой зоны — каталоги зоны. Умолчания — пути установки."""
    state: Path | None = Path("/var/lib/awg-core")   # каталог состояния службы хоста; `None` — в памяти процесса
    scripts: str | None = "/opt/awg-bot/install/"     # скрипты поставки, с косой чертой; нет — их операции `unavailable`
    awg_dir: str = "/etc/amnezia/amneziawg"           # конфиги AWG (у зоны — конфиги клонов в хранилище гостя)
    dnsmasq_conf: str = "/etc/dnsmasq.d/awgbot-routing.conf"   # файл списков доменов резолвера пользователей
    dnsmasq_unit: str = "dnsmasq"                     # служба резолвера пользователей
    dns_reload: DnsReload = "unit"                    # списки резолвера: юнитом systemd / наблюдением за файлом (зона)
    awg_bot: str = AWG_BOT                            # установщик поставки (помощник хоста)
    open_dir: str = "/run/awg-core/rsvopen"           # вход процесса открытия резерва: каталог рядом с сокетом, в памяти
    agent_conf: str = "/etc/awg-bot/agent"            # настройки части агента
    agent_data: str = "/var/lib/awg-bot"              # данные части агента
    bot_conf: str = "/etc/awg-bot/bot"                # каталог части бота: файл адаптера, настройки показа
    zone_ns: str = "awg-guest"                        # сетевое пространство гостевой зоны резерва
    quo_ns: str = "awg-quo"                           # сетевое пространство зондов кворума
    keys_dir: Path | None = None                      # ключи подписи выпусков; `None` — ключи установленной поставки


@dataclass(frozen=True)
class Base:
    """Общее, над чем собираются модули. `zone` — сборка для гостевой зоны: сокета, заданий и
    юнитов нет, моделей интерфейсов сервера нет (модуль отвечает по своей докстроке договора).
    `scale` — множитель сроков процесса (`AWG_CORE_TIME_SCALE`): сроки программ хост
    умножает сам, а свои ожидания вне программ (слушатель после перезапуска и подобные)
    модуль умножает на него."""
    host: Host
    jobs: Jobs
    desired: Desired
    lock: ApplyLock
    paths: Paths
    zone: bool = False
    scale: float = 1.0


@dataclass(frozen=True)
class Built:
    """Собранный модуль: имя (`модуль` в `модуль.метод`), договор и исполнитель; шаги жизни
    процесса — в порядке модулей у сборки:
    - `restore` — на старте, до открытия сокета: ограждающие ресурсы из принятого состояния;
    - `settle` — сразу после открытия сокета: уборка и долгие шаги, которым клиенты не нужны;
    - `check` — такт сверки: хост разошёлся с принятым — вернуть;
    - `stop` — при остановке, в обратном порядке модулей: что модуль сохраняет напоследок.
    Отказ шага одного модуля шагов остальных не отменяет."""
    module: str
    api: type
    impl: object
    restore: Step | None = None
    settle: Step | None = None
    check: Step | None = None
    stop: Step | None = None


__all__ = ["Step", "Paths", "Base", "Built"]
