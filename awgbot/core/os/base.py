"""base.py — с чем собирается модуль службы хоста и что сборка от него получает.

Каждый модуль (`core/<модуль>/`) отдаёт сборке одну функцию `build.py::build(base: Base) ->
Built`: исполнитель своего договора (`api.Api`) над общим, что держит служба хоста, и свои
шаги жизни процесса. Сборка (`core/server.py`) знает только эту функцию — не тела модулей и не
их конструкторы; одна и та же функция собирает модуль и для службы хоста сервера, и для
сборки гостевой зоны (`core/guest.py`), различие — в `Base`.

Общее у модулей (`Base`): хост (`os/host.py` — программы и файлы; в зоне — исполнитель
зоны), реестр заданий, хранилище принятых образов, замок обвязки шлюза, роль хоста и пути,
которые задаёт окружение юнита (`Paths`). Свои ресурсы хоста (имена файлов, таблиц, юнитов) модуль
называет сам — в своём закрытом `_res.py`; сюда попадает только то, что различается между
установками и сборками.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Final, Literal

from awgbot.core.desired import Desired
from awgbot.core.guest import DnsReload
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.os.fileops import under
from awgbot.core.os.host import Host
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import AWG_BOT

Step = Callable[[], None]
# Роль хоста — настройка установки (`AWG_CORE_ROLE`): сервер AWG или шлюз. По одному каталогу
# конфигов роль не узнать — у шлюза в нём лежит аплинк, и его имя ничем не отличается от
# имени интерфейса сервера; модуль, чьё поведение зависит от роли, берёт её отсюда
Role = Literal["server", "gateway"]
ROLES: Final[tuple[Role, ...]] = ("server", "gateway")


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
    # каталог, куда юнит перезапуска резолвера зоны кладёт отметку применённых списков (`dns_reload="watch"`);
    # у службы хоста сервера отметки нет
    dns_applied: str | None = None
    awg_bot: str = AWG_BOT                            # установщик поставки (помощник хоста)
    # каталог времени работы службы хоста (каталог сокета, в памяти; root): в нём её свои каталоги —
    # вход процесса открытия резерва, состояние гостевой зоны
    run_dir: str = "/run/awg-core"
    open_dir: str = "/run/awg-core/rsvopen"           # вход процесса открытия резерва: каталог рядом с сокетом, в памяти
    # настройки службы хоста (root, 0700): файл окружения юнита части бота — его читает systemd от
    # root, поэтому он не в каталоге части бота, где пользователь бота подложил бы на его место ссылку
    core_conf: str = "/etc/awg-bot/core"
    agent_conf: str = "/etc/awg-bot/agent"            # настройки части агента
    agent_data: str = "/var/lib/awg-bot"              # данные части агента
    bot_conf: str = "/etc/awg-bot/bot"                # каталог части бота: настройки показа
    zone_ns: str = "awg-guest"                        # сетевое пространство гостевой зоны резерва
    quo_ns: str = "awg-quo"                           # сетевое пространство зондов кворума
    # ключи подписи выпусков (путь хоста; только стенды с подставным корнем); `None` — ключи установленной поставки
    keys_dir: Path | None = None


@dataclass(frozen=True)
class Base:
    """Общее, над чем собираются модули. `zone` — сборка для гостевой зоны: сокета, заданий и
    юнитов нет, моделей интерфейсов сервера нет (модуль отвечает по своей докстроке договора).
    `scale` — множитель сроков процесса (`AWG_CORE_TIME_SCALE`): сроки программ хост
    умножает сам, а свои ожидания вне программ (слушатель после перезапуска, замки и
    подобные) модуль умножает на него. `role` — роль хоста (`AWG_CORE_ROLE`); сборка для
    зоны идёт в процессе гостевого экземпляра на сервере. `root` — корень хоста
    (`AWG_CORE_ROOT`): пути хоста лежат под ним; настоящий путь (`real`) нужен только тому,
    что идёт к ядру мимо хоста, — наблюдению за каталогом."""
    host: Host
    jobs: Jobs
    desired: Desired
    lock: ApplyLock
    paths: Paths
    zone: bool = False
    scale: float = 1.0
    role: Role = "server"
    root: str = "/"

    def real(self, path: str) -> str:
        """Настоящий путь пути хоста `path` — под корнем хоста."""
        return under(self.root, path)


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


__all__ = ["Step", "Role", "ROLES", "Paths", "Base", "Built"]
