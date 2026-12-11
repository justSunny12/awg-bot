"""model.py — типы договора модуля host: порт sshd, факты о хосте, замеры, поколение AWG."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.core.job.model import Started
from awgbot.proto.types import Bytes, Max, Min, Moment, Port, Seconds, SysText

PROC: Final = 64                         # знаков в имени процесса, который держит порт
DETAIL: Final = 240                      # знаков найденной строки шапки
PATH: Final = 256                        # знаков в пути файла конфига
FILES: Final = 8                         # файлов, по которым узнан владелец
DEV: Final = 64                          # знаков в имени блочного устройства (`/dev/…`)
MODVER: Final = 64                       # знаков в версии и в srcversion модуля ядра
DISKS: Final = 64                        # файловых систем с данными в замере
PORTS: Final = 16                        # портов в ответах о sshd
KERNEL: Final = 64                       # знаков в имени ядра (каталог `/lib/modules/<имя>`)
KERNELS: Final = 16                      # имён ядер без модуля AWG в ответе
# Потолок задания смены порта, с: худший путь — проверки (sshd -t, sshd -T, systemctl show — по 20),
# перечитка юнитов (20), остановка и перезапуск (по 60), ожидание слушателя (5 и проба 20),
# откат (перечитка 20 и те же две команды по 60) — 365; дольше вызывающий задание не ждёт
PORT_PUT_S: Final = 400
SshdKind = Literal["", "omv", "generator"]   # никто (правит бот), openmediavault, иная программа
Smart = Literal["OK", "FAIL"]                # вердикт SMART: диск здоров, диск сам сообщает об отказе
PruneHow = Literal["pruned", "nothing"]
BootId = Annotated[str, Min(1), Max(64)]     # идентификатор загрузки ядра: меняется ровно при перезагрузке
HostPath = Annotated[str, Max(PATH)]         # путь файла на хосте — как его назвать человеку
Gen = Annotated[int, Min(1), Max(1000)]      # поколение протокола AWG


@dataclass(frozen=True)
class PortHolder:
    """Кто слушает порт; `proc=None` — сокет есть, а имени процесса не видно."""
    proc: Annotated[str, Max(PROC)] | None


@dataclass(frozen=True)
class SshdOwner:
    """Кто владеет sshd_config: `kind` пуст — никто, порт правит бот. `port` — порт по
    мнению владельца (OMV: из его базы), `None` — не узнать; `detail` — найденная строка
    шапки, как записана; `files` — файлы, по которым владелец узнан."""
    kind: SshdKind
    port: Port | None
    detail: Annotated[SysText, Max(DETAIL)]
    files: Annotated[tuple[HostPath, ...], Max(FILES)]


SshdProgram = Literal["sshd", "systemctl", "omv-confdbadm", "ss"]


@dataclass(frozen=True)
class PortPut:
    """Итог законченного задания смены порта sshd — данные, которых нет в `Ran`: какие
    файлы переписаны (успех — для журнала), на каком файле остановилось (`sshd_read`,
    `sshd_listen`, `sshd_write`), какие порты применил бы sshd (`sshd_effective`; пусто —
    порт по умолчанию), какая программа не запустилась или не ответила в срок
    (`sshd_program`, `sshd_slow`, `tool_missing`)."""
    written: Annotated[tuple[HostPath, ...], Max(FILES + 1)]
    path: HostPath | None
    ports: Annotated[tuple[Port, ...], Max(PORTS)]
    program: SshdProgram | None


@dataclass(frozen=True)
class AwgModule:
    """Модуль ядра amneziawg, каким его видит запущенное ядро на диске. Обе строки пусты —
    модуля нет. `version` у сборок апстрима меняется не с каждым тегом — сборки различает
    только `srcversion` (хеш исходников)."""
    version: Annotated[str, Max(MODVER)]
    srcversion: Annotated[str, Max(MODVER)]


@dataclass(frozen=True)
class Kernels:
    """Покрытие установленных ядер модулем amneziawg: сколько ядер на диске и для скольких модуля нет;
    `missing_names` — имена этих ядер по возрастанию, первые `KERNELS` (`missing` — счёт всех)."""
    total: Annotated[int, Min(0)]
    missing: Annotated[int, Min(0)]
    missing_names: Annotated[tuple[Annotated[str, Max(KERNEL)], ...], Max(KERNELS)]


@dataclass(frozen=True)
class AwgGen:
    """Поколение AmneziaWG этого хоста (файл состояния хоста; пишут установщик и финал
    переезда профилей). `applied` — поколение основного интерфейса (файла нет — первое);
    `target` — куда едет идущий переезд (нет переезда — `None`); `module_built` — тег
    собранного модуля ядра (пишет установщик; пусто — не записан)."""
    applied: Gen
    target: Gen | None
    module_built: Annotated[str, Max(MODVER)]


@dataclass(frozen=True)
class Boot:
    """Загрузка хоста: идентификатор ядра (меняется ровно при перезагрузке) и момент загрузки."""
    id: BootId
    at: Moment


@dataclass(frozen=True)
class CpuTicks:
    """Счётчики времени процессора с загрузки (тики): загрузку считает вызывающий по двум замерам."""
    busy: Annotated[int, Min(0)]
    total: Annotated[int, Min(0)]


@dataclass(frozen=True)
class DiskUse:
    """Файловая система: точка монтирования, всего и занято (как у df: блоки минус свободные), доступно."""
    mount: HostPath
    total: Bytes
    used: Bytes
    avail: Bytes                                   # доступно без резерва суперпользователя (как «свободно» у df)


@dataclass(frozen=True)
class Metrics:
    """Сырые замеры хоста одним чтением; `None` — данных нет. Проценты, пороги и округление
    — у вызывающего."""
    cpu: CpuTicks | None
    ram_total: Bytes | None
    ram_available: Bytes | None
    root: DiskUse | None                           # файловая система корня
    data: DiskUse | None                           # файловая система каталога данных агента
    disks: Annotated[tuple[DiskUse, ...], Max(DISKS)]   # носители с данными (корень первым; без служебных)
    uptime: Seconds | None
    root_dev: Annotated[str, Max(DEV)] | None      # блочное устройство корня — аргумент `smart`
    soc_temp_mc: int | None                        # температура SoC, тысячные градуса; датчика нет — None
    board: bool                                    # одноплатный компьютер со словом питания (`throttled`)
    at: Moment


@dataclass(frozen=True)
class Rivals:
    """Другие хозяева правил файервола на хосте; `None` — не узнать."""
    ufw: bool | None
    firewalld: bool | None


__all__ = ["PROC", "DETAIL", "PATH", "FILES", "DEV", "MODVER", "DISKS", "PORTS", "KERNEL", "KERNELS", "PORT_PUT_S", "SshdKind", "Smart",
           "PruneHow", "BootId", "HostPath", "Gen", "PortHolder", "SshdOwner", "SshdProgram", "PortPut", "AwgModule",
           "Kernels", "AwgGen", "Boot", "CpuTicks", "DiskUse", "Metrics", "Rivals", "Started"]
