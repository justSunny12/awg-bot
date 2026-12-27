"""model.py — типы договора модуля sshaccess: порт входа (sshd хоста). Один договор на сервер и шлюз:
шлюз исполняет его стороной `gw.sshaccess` с одним кодом отказа сверх общих (`SSHD_DOWN`) и своим правилом
такта расхождения.

Порт живёт в двух местах — в таблице файервола (настройка `firewall`) и в sshd; меняются оба. Списком входа и
таблицей занимается `firewall`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import Max, Moment, Port, SysText

OwnerKind = Literal["none", "omv", "generator"]          # кто владеет конфигом sshd: никто (правит агент) / OMV / иная
ProcName = Annotated[str, Max(64)]
HostPath = Annotated[str, Max(256)]
# чем кончилось задание смены порта sshd, когда sshd порт не принял (`core.model.Why` задания `sshdport`): прочитать
# конфиг / узнать слушателя / записать / проверить конфиг / узнать применённый порт / перезапустить / не слушает /
# не уложился в срок / программа не запустилась / итог не узнан, а sshd по факту на прежнем порту (служба хоста
# перезапущена посреди задания, обрыв) / обрыв оставил sshd без единого слушающего порта, и поднять его не вышло
PutHow = Literal["read", "listen", "write", "check", "effective", "restart", "silent", "slow", "program",
                 "interrupted", "down"]
# что известно о sshd: слушает (порты узнаны) / не запущен (служба хоста ответила: слушающих сокетов sshd нет) /
# узнать не удалось (служба хоста отказала или не ответила) — три разных исхода, «не узнать» не значит «не запущен»
SshdSeen = Literal["listening", "stopped", "unknown"]


@dataclass(frozen=True)
class PortChange:
    """Идущая смена порта: с какого на какой и с какого момента."""
    before: Port
    after: Port
    since: Moment


@dataclass(frozen=True)
class PortFact:
    """Порт входа. `table` — который держит таблица. `sshd` — что известно о sshd: `listening` — слушает на портах
    `listening` (непусто); `stopped` — не запущен (`listening` пусто); `unknown` — узнать не удалось: `why` — отказ
    службы хоста (вид, код причины, текст системы), `listening` пусто. `drift` — sshd слушает, но не на `table`
    (при `stopped` и `unknown` — всегда `False`; при идущей смене — тоже: таблица впереди sshd по построению).
    `change` — идущая смена порта (`None` — не идёт; исход — событием `evt_firewall_ssh_port_change`). Пока порт не
    узнан, ничего не пишется и не перевыставляется."""
    table: Port
    sshd: SshdSeen
    listening: list[Port]
    why: HostRefusal | None
    drift: bool
    change: PortChange | None = None


@dataclass(frozen=True)
class SshdOwner:
    """Кто владеет конфигом sshd; `port` — порт по мнению владельца (`None` — не узнать); `files` — файлы, по
    которым владелец узнан; `effective` — порты, которые sshd применил бы по конфигу (`sshd -T`, в его порядке;
    `None` — не узнать: отказ службы хоста — не «портов нет»); `detail` — найденная строка шапки от службы хоста
    (пусто, если её нет). Где человеку менять порт, называет бот по `kind`."""
    kind: OwnerKind
    port: Port | None
    files: list[HostPath]
    effective: list[Port] | None
    detail: Annotated[SysText, Max(240)] = ""


@dataclass(frozen=True)
class Busy:
    """Кто слушает порт: `by` — имя процесса (`None` — сокет есть, имя не видно)."""
    port: Port
    by: ProcName | None


PORT_CHANGE_S: Final = 400                               # с — потолок задания смены порта sshd (`core.host.PORT_PUT_S`)

# ── причины отказов `failed{why}` ───────────────────────────────────────────
FOREIGN_OWNER: Final = "foreign_owner"                   # конфигом владеет другая программа (`data.kind`; `data.listening`
                                                         # — первый слушающий порт, не узнан — `null`)
SAME: Final = "same"                                     # этот порт уже выбран (`data.port`)
PORT_TAKEN: Final = "port_taken"                         # порт занят чужим процессом (`data.port`, `data.by`)
SSHD: Final = "sshd"                                     # сторона шлюза (смена в вызове): sshd порт не принял, таблица
                                                         # возвращена (`data.how` — PutHow, `data.path`, `data.detail`);
                                                         # сервер исход смены говорит событием, а не отказом
KIND: Final = "sshdport"                                 # вид задания смены порта: `busy{why: job, kind}`, пока идёт
SSHD_DOWN: Final = "sshd_down"                           # sshd не запущен — менять порт нечему (сторона шлюза)
# отказ службы хоста — общей формы `unavailable{via: core, op, code, why, detail}`; владельца не узнать, слушающий
# порт не узнать (сторона шлюза) — оно же: порт не меняется, ничего не записано
# настроек у модуля нет: порт в таблице — настройка `firewall` (`app.network.ssh_port`)
