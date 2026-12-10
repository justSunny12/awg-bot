"""base.py — с чем собирается модуль службы хоста и что сборка от него получает.

Каждый модуль (`core/<модуль>/`) отдаёт сборке одну функцию `build.py::build(base: Base) ->
Built`: исполнитель своего договора (`api.Api`) над общим, что держит служба хоста, и свои
шаги жизни процесса. Сборка (`core/server.py`) знает только эту функцию — не тела модулей и не
их конструкторы.

Общее у модулей (`Base`): хост (`os/host.py` — программы и файлы), реестр заданий, хранилище принятых образов, замок обвязки шлюза,
начало остановки (`os/halt.py` — будит длинные чтения), роль хоста и пути,
которые задаёт окружение юнита (`Paths`). Свои ресурсы хоста (имена файлов, таблиц, юнитов) модуль
называет сам — в своём закрытом `_res.py`; сюда попадает только то, что различается между
установками и сборками.
"""
from __future__ import annotations

import posixpath
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Final, Literal, Mapping

from awgbot.core.desired import Desired
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.os.fileops import under
from awgbot.core.os.halt import Halt
from awgbot.core.os.host import Host
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import AWG_BOT

Step = Callable[[], None]


def each(*steps: Step | None) -> Step:
    """Шаги по очереди одним шагом: отказ одного не отменяет следующие; первый отказ поднимается,
    когда отработали все. Так идут шаги жизни модулей у сборки и части модуля в его шаге."""
    todo = tuple(s for s in steps if s is not None)

    def run() -> None:
        first: Exception | None = None
        for step in todo:
            try:
                step()
            except Exception as e:               # noqa: BLE001 — следующий шаг обязан получить свой ход
                if first is None:
                    first = e
        if first is not None:
            raise first
    return run


# Роль хоста — настройка установки (`AWG_CORE_ROLE`): сервер AWG или шлюз. По одному каталогу
# конфигов роль не узнать — у шлюза в нём лежит аплинк, и его имя ничем не отличается от
# имени интерфейса сервера; модуль, чьё поведение зависит от роли, берёт её отсюда
Role = Literal["server", "gateway"]
ROLES: Final[tuple[Role, ...]] = ("server", "gateway")


@dataclass(frozen=True)
class Paths:
    """Где что лежит на этой установке: окружение юнита службы хоста (`core/main.py`).
    Умолчания — пути установки."""
    state: Path | None = Path("/var/lib/awg-core")   # каталог состояния службы хоста; `None` — в памяти процесса
    scripts: str | None = "/opt/awg-bot/install/"     # скрипты поставки, с косой чертой; нет — их операции `unavailable`
    awg_dir: str = "/etc/amnezia/amneziawg"           # конфиги AWG
    dnsmasq_conf: str = "/etc/awgbot-dns/conf.d/awgbot-routing.conf"   # файл списков доменов резолвера пользователей
    dnsmasq_unit: str = "awgbot-dns"                  # служба резолвера пользователей (свой экземпляр dnsmasq)
    awg_bot: str = AWG_BOT                            # установщик поставки (помощник хоста)
    # настройки службы хоста (root, 0700): файл окружения юнита части бота — его читает systemd от
    # root, поэтому он не в каталоге части бота, где пользователь бота подложил бы на его место ссылку
    core_conf: str = "/etc/awg-bot/core"
    agent_conf: str = "/etc/awg-bot/agent"            # настройки части агента
    agent_data: str = "/var/lib/awg-bot"              # данные части агента
    bot_conf: str = "/etc/awg-bot/bot"                # каталог части бота: настройки показа
    # ключи подписи выпусков (путь хоста; только стенды с подставным корнем); `None` — ключи установленной поставки
    keys_dir: Path | None = None


@dataclass(frozen=True)
class Base:
    """Общее, над чем собираются модули. `scale` — множитель сроков процесса (`AWG_CORE_TIME_SCALE`): сроки программ хост
    умножает сам, а свои ожидания вне программ (слушатель после перезапуска, замки и
    подобные) модуль умножает на него. `role` — роль хоста (`AWG_CORE_ROLE`). `root` — корень хоста
    (`AWG_CORE_ROOT`): пути хоста лежат под ним; настоящий путь (`real`) нужен только тому,
    что идёт к ядру мимо хоста, — наблюдению за каталогом. `halt` — начало остановки процесса: его
    ставит остановка, длинные чтения модулей по нему отвечают сразу, как по истечении срока."""
    host: Host
    jobs: Jobs
    desired: Desired
    lock: ApplyLock
    paths: Paths
    scale: float = 1.0
    role: Role = "server"
    root: str = "/"
    halt: Halt = field(default_factory=Halt)

    def real(self, path: str) -> str:
        """Настоящий путь пути хоста `path` — под корнем хоста."""
        return under(self.root, path)

    def dirs(self, *paths: object) -> tuple[str, ...]:
        """Каталоги хоста `paths` (`None` — пропуск) — настоящими путями, без повторов."""
        return tuple(dict.fromkeys(self.real(str(p).rstrip("/") or "/") for p in paths if p is not None))

    def own(self, *files: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
        """Свои файлы хоста `files` в общих каталогах системы — парами «каталог (настоящий путь) →
        шаблоны своих имён» (`*` в имени — любые имена, которые модуль там пишет), без повторов."""
        out: dict[str, dict[str, None]] = {}
        for path in files:
            folder, name = posixpath.split(path)
            out.setdefault(self.real(folder or "/"), {})[name] = None
        return tuple((folder, tuple(names)) for folder, names in out.items())


@dataclass(frozen=True)
class Built:
    """Собранный модуль: имя (`модуль` в `модуль.метод`), договор и исполнитель; шаги жизни
    процесса — в порядке модулей у сборки:
    - `restore` — на старте, до открытия сокета: ограждающие ресурсы из принятого состояния;
    - `settle` — сразу после открытия сокета: уборка и долгие шаги, которым клиенты не нужны;
    - `check` — такт сверки: хост разошёлся с принятым — вернуть;
    - `stop` — при остановке, в обратном порядке модулей: что модуль сохраняет напоследок.
    Отказ шага одного модуля шагов остальных не отменяет.

    `served` — операции модуля по ролям хоста (`SERVED` его договора): роль → имена методов.
    Умолчания нет: модуль, не назвавший ролей своих операций, не собирается, а не открывает
    их обеим ролям.

    `staged` — свои каталоги (настоящие пути), куда модуль пишет файлы подменой, `scratch` — каталоги
    одних копий на вызов, `owned` — общие каталоги системы (`/etc`, `/etc/ssh`, `/etc/systemd/system`…)
    с шаблонами имён, которые модуль там пишет (`Base.own`): остатки оборванных записей в них убирает
    старт службы хоста раньше `restore` (`fileops.sweep_staged`), в общих — только остатки своих
    имён: временный файл другой программы по тому же соглашению об именах там не трогается."""
    module: str
    api: type
    impl: object
    served: Mapping[str, frozenset[str]]
    restore: Step | None = None
    settle: Step | None = None
    check: Step | None = None
    stop: Step | None = None
    staged: tuple[str, ...] = ()
    scratch: tuple[str, ...] = ()
    owned: tuple[tuple[str, tuple[str, ...]], ...] = ()


__all__ = ["Step", "each", "Role", "ROLES", "Paths", "Base", "Built"]
