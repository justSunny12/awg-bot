"""model.py — типы гостевой зоны на хосте резерва (`zone`): нехватка зоны, стороны линков шлюзов основы, объекты
действий над зоной для автоматов (`fsm.table.Host(op=…)`) и тела их исходов.

Зона — пространство гостя под службой хоста (`core/zone`): оболочка, хранилище, клон интерфейсов основы, подача
трафика, пересылка хвоста основе, юнит гостевого экземпляра, стороны постоянных линков шлюзов основы. Пути, имена
юнитов и пространств — закрытое службы хоста; подсети и таблица (`core.zone.model.ZoneNets`) — из настроек агента на
каждый вызов. Размеры (`store_mb`, `guest_need_mb`, `guest_memory_mb`) — чистые функции договора службы хоста.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.res.model import ZoneLack
from awgbot.core.zone.model import GuestFile, Relay, Tool
from awgbot.proto.types import Bytes, Max, Min, Port, SysText

Mb = Annotated[int, Min(0)]

PORT_LO: Final = 40000                   # порты сторон линков шлюзов основы в зоне — случайно из [PORT_LO, PORT_HI),
PORT_HI: Final = 60000                   # мимо слушающих на хосте и портов интерфейсов второй стороны (клоны)
PORT_TRIES: Final = 200
SLOTS_MAX: Final = 64                    # сторон линков в слове `slots_ok` (= `words.MAX_LIST`)
RF_SPARE_ID: Final = 30                  # запасной слот «шлюзы резерва» у гостевого экземпляра (метка зонда 1 << 30,
RF_SPARE_IF: Final = "awggr-n"           # таблица РФ-доступа + 30); линк — veth РФ-трафика в зону
SPARE_JITTER: Final = 0.4                # замер запасного вне несущего трафик — по редкому сроку со сдвигом ± 40 %
TOOLS: Final[tuple[Tool, ...]] = ("dnsmasq", "conntrack")   # без них зона не полна (резолвер зоны, сброс хвоста)


@dataclass(frozen=True)
class Shortage:
    """Почему этот сервер сейчас не примет пользователей второго: чего не хватает зоне (`plan` — план не прочитан;
    `dnsmasq`, `python` — нет пакета; `webhook_port` — нет свободного порта вебхука; `memory` — памяти мало) и при
    памяти — сколько нужно и сколько есть, МБ (части `st.zone`, `zone_need`, `zone_free`)."""
    why: ZoneLack
    need_mb: Mb = 0
    free_mb: Mb = 0


# ── действия над зоной: `Host(op=…)` автоматов; исполнитель — сторона хоста подпакета ──
@dataclass(frozen=True)
class ZoneShell:
    """Оболочка зоны (пространство, таблица, стороны линков шлюзов основы); порт гостевого канала — из настроек."""


@dataclass(frozen=True)
class ZoneStore:
    """Хранилище гостя; `size_mb` — размер, 0 — умолчание скрипта."""
    size_mb: Mb = 0


@dataclass(frozen=True)
class ZoneServe:
    """Подача трафика в зону: DNAT вебхука на `webhook_port` (нет — без него)."""
    webhook_port: Port | None


@dataclass(frozen=True)
class ZoneRelay:
    """Пересылка хвоста основе на «адрес:порт»."""
    to: Relay


@dataclass(frozen=True)
class ZoneRelayFlush:
    """Записи conntrack по портам клонов — прочь (DNAT хвоста уже в таблице хоста)."""


@dataclass(frozen=True)
class ZoneTeardown:
    """Снять зону переезда (клоны, veth, юниты гостя); оболочка остаётся."""


@dataclass(frozen=True)
class ZoneWipe:
    """Снять всё, включая оболочку и хранилище."""


@dataclass(frozen=True)
class ZoneGuestStart:
    """Гостевой экземпляр — запустить: сначала хранилище и потолок памяти по базе, с которой он стартует сейчас
    (большей из базы в хранилище, базы снимка и `db_bytes` — реплики, которую кладут сейчас); сбой потолка — строка
    журнала, старт идёт (прежний потолок лучше неподнятого гостя)."""
    db_bytes: Annotated[int, Min(0)] = 0


@dataclass(frozen=True)
class ZoneGuestStop:
    """Гостевой экземпляр — остановить."""


@dataclass(frozen=True)
class ZoneGuestPut:
    """Файл гостю из закрытого перечня службы хоста: `rep.bin` — снимок базы (реплика, принятая словом `released`,
    ждёт у приёма до этого действия), `tg_pool.json` — пул адресов Telegram, `tg_take` — отметка «ставить вебхук»."""
    name: GuestFile


@dataclass(frozen=True)
class ZoneTools:
    """Поставить пакеты зоны заданием службы хоста (до `core.zone.model.TOOLS_S`)."""
    names: Annotated[tuple[Tool, ...], Min(1), Max(2)]


@dataclass(frozen=True)
class ZoneLinksDrop:
    """Стороны линков шлюзов основы в зоне и их конфиги — прочь (удаление пары)."""


ZoneAct = (ZoneShell | ZoneStore | ZoneServe | ZoneRelay | ZoneRelayFlush | ZoneTeardown | ZoneWipe | ZoneGuestStart
           | ZoneGuestStop | ZoneGuestPut | ZoneTools | ZoneLinksDrop)
ZoneOp = Literal["shell", "store", "serve", "relay", "relay_flush", "teardown", "wipe", "guest_start", "guest_stop",
                 "guest_put", "tools", "links_drop"]

# исходы — события тому же автомату, что поставил действие
EV_OK: Final = "effect:zone_ok"
EV_FAILED: Final = "effect:zone_failed"


@dataclass(frozen=True)
class ZoneDone:
    """Тело `effect:zone_ok`: какое действие прошло и предупреждения исполнителя (коды службы хоста)."""
    op: ZoneOp
    warns: Annotated[tuple[Annotated[str, Max(64)], ...], Max(16)] = ()


@dataclass(frozen=True)
class ZoneFailed:
    """Тело `effect:zone_failed`: какое действие и как отказало — отказ исполнителя (`end`: `refused`, `timeout`,
    `why` — его код) либо отказ службы хоста общей формы (`op`, `code`, `why`); текст системы — отдельно."""
    op: ZoneOp
    end: Literal["refused", "timeout", "host"]
    code: Annotated[str, Max(64)] = ""
    why: Annotated[str, Max(64)] = ""
    detail: SysText = ""


class ZoneRefused(Exception):
    """Исполнитель службы хоста не сделал действие: `refused` — отказ скрипта (код `why`), `timeout` — снят по сроку;
    текст системы — хвост вывода, вычищенный службой хоста от ключей."""

    def __init__(self, end: Literal["refused", "timeout"], why: str = "", detail: str = "") -> None:
        super().__init__(end, why)
        self.end: Literal["refused", "timeout"] = end
        self.why = why
        self.detail = detail


@dataclass(frozen=True)
class CloneCount:
    """Сумма счётчиков пользователей по всем клонам зоны (пиры-зонды кворума не в счёт)."""
    rx: Bytes
    tx: Bytes


__all__ = ["CloneCount", "EV_FAILED", "EV_OK", "Mb", "PORT_HI", "PORT_LO", "PORT_TRIES", "RF_SPARE_ID", "RF_SPARE_IF",
           "SLOTS_MAX",
           "SPARE_JITTER", "Shortage", "TOOLS", "ZoneAct", "ZoneDone", "ZoneFailed", "ZoneGuestPut", "ZoneGuestStart",
           "ZoneGuestStop", "ZoneLinksDrop", "ZoneOp", "ZoneRefused", "ZoneRelay", "ZoneRelayFlush", "ZoneServe",
           "ZoneShell", "ZoneStore", "ZoneTeardown", "ZoneTools", "ZoneWipe"]
