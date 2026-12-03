"""model.py — типы договора модуля link: линки и обвязка, которые ведут скрипты поставки.

Агент называет линк и шаг типами ниже; режим скрипта, имена и формы переменных
окружения, строки итога — закрытое службы хоста (`core/link/_script*.py`). Ключи
своей стороны службы хоста агенту не отдаются; ключи второй стороны и конфиги с
ключами — типами с пометой секрета (`WgPriv`, строки `Conf` с ключами).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.core.iface.model import ConfStage
from awgbot.proto.types import Addr4, IfName, Max, Min, Net4, Port, WgKey

CONF_LINES: Final = 64                   # строк конфига интерфейса
NEIGHBOURS: Final = 64                   # подсетей соседей у одного слота
ADMIN_IPS: Final = 64                    # адресов устройств администратора
IFACE_NETS: Final = 16                   # подсетей интерфейса шлюза, которые сверяет скрипт обвязки
SCRIPT_S: Final = 110                    # с — срок скрипту линка стороны сервера (класс операции — 120)
GW_SCRIPT_S: Final = 90                  # с — срок скрипту обвязки на шлюзе
JOIN_FINISH_S: Final = 1200              # с — задание полной обвязки `gwjoin`: замок до 300 и прогон до 900
UPLINK_WAIT_MAX: Final = 20              # с — дольше начало транзакции аплинка замка не ждёт
PING_COUNT: Final = 3                    # пингов по умолчанию у `slot_ping`
PING_COUNT_MAX: Final = 5
PING_WAIT_S: Final = 2                   # с — ожидание ответа на один пинг

HostName = Annotated[str, Min(1), Max(253)]      # имя или адрес IPv4 без порта; форму проверяет служба хоста
Endpoint = Annotated[str, Min(3), Max(259)]      # «хост:порт»
Keepalive = Annotated[str, Min(1), Max(11)]      # PersistentKeepalive: число или диапазон «25-35»
JoinId = Annotated[str, Min(16), Max(16)]        # id сопряжения: 16 знаков hex
I1 = Annotated[str, Min(1), Max(8192)]           # строка I1 интерфейса сервера: печатные знаки ASCII, одна строка
ObfValue = Annotated[str, Min(1), Max(21)]       # параметр обфускации: число или диапазон «a-b»
ConfValue = Annotated[str, Max(1024)]            # значение строки конфига; у ключей — секрет (журнал чистит)
Stamp = Annotated[str, Max(32)]                  # номер контракта линка в первой строке конфига

# ── виды конфига и белый список ключей (граница «что вправе лечь в конфиг awg-quick») ──
ConfKind = Literal["link", "uplink"]
ConfSection = Literal["Interface", "Peer"]
ALLOW_LIST: Final = "gw-wg-allow.list"           # файл каталога скриптов поставки: его же читает второй рубеж в sh


@dataclass(frozen=True)
class ConfLine:
    """Строка конфига интерфейса: секция, порядковый номер секции (несколько пиров), ключ, значение."""
    section: ConfSection
    index: Annotated[int, Min(0), Max(16)]
    key: Annotated[str, Min(1), Max(32)]
    value: ConfValue


@dataclass(frozen=True)
class Conf:
    """Конфиг интерфейса параметрами: вид, строки по белому списку вида, номер контракта линка."""
    kind: ConfKind
    lines: Annotated[tuple[ConfLine, ...], Max(CONF_LINES)]
    stamp: Stamp = ""


def conf_check(conf: Conf) -> None:
    """Проверка строк по белому списку вида (тот же список `ALLOW_LIST`, что у второго
    рубежа в скрипте): ключ вне списка, секция не по виду — `ValueError` с местом. Чистая
    функция договора: её зовут и служба хоста до записи, и агент до отправки шлюзу; тело
    (≈ 25 строк над разобранным списком) лежит в этом файле."""
    from awgbot.core.link import allow             # при вызове: договор грузится без тела модуля
    allow.check(conf)


# ── обфускация ───────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Obf:
    """Параметры обфускации линка — как их пишут в конфиг."""
    jc: ObfValue
    jmin: ObfValue
    jmax: ObfValue
    s1: ObfValue
    s2: ObfValue
    s3: ObfValue
    s4: ObfValue
    h1: ObfValue
    h2: ObfValue
    h3: ObfValue
    h4: ObfValue


# ── линк слота до шлюза (сервер) ─────────────────────────────────────────────
@dataclass(frozen=True)
class SlotLink:
    """Линк слота, каким его называет агент: служба хоста сама выводит адреса сторон
    из `net` и кладёт значения в конфиги обеих сторон."""
    iface: IfName
    port: Port                                    # ListenPort стороны сервера
    net: Net4                                     # подсеть линка, не уже /30
    endpoint_host: HostName | None = None         # адрес сервера в Endpoint шлюзовой стороны; нет — первый глобальный адрес
    keepalive: Keepalive | None = None            # нет — умолчание скрипта
    peer_lan_nets: Annotated[tuple[Net4, ...], Max(NEIGHBOURS)] = ()   # подсети соседей — в AllowedIPs шлюзовой стороны
    client_subnet: Net4 | None = None             # подсеть пользователей — в AllowedIPs шлюзовой стороны


@dataclass(frozen=True)
class SlotPing:
    """Пинг шлюза по линку слота: медиана RTT, мс; не ответил или линка нет — `None`."""
    ms: Annotated[int, Min(0)] | None


SlotPutStep = Literal["reassert", "adopt"]
SlotJoinStep = Literal["stage", "revert", "drop"]
SlotRekeyStep = Literal["stage", "commit", "revert", "drop"]
SlotPutHow = Literal["done"]
SlotJoinHow = Literal["staged", "reverted", "dropped", "nothing"]     # nothing — возвращать нечего: прежних ключей нет
SlotRekeyHow = Literal["staged", "committed", "reverted", "dropped"]
SlotResetHow = Literal["done"]
SlotRollbackHow = Literal["done"]


# ── сторона шлюза ────────────────────────────────────────────────────────────
GwMark = Literal["unmarked", "confirmed", "foreign", "unconfirmed"]   # что обвязка решила о помеченном устройстве
GwUplinkState = Literal["", "unchanged", "installed", "refused"]
# причина, по которой обвязка не поставила локальную сеть (строка `LAN_ERROR` файла итога — кодом)
LanFail = Literal["", "lan_busy", "lan_no_subnet", "lan_no_addr", "lan_no_uplink", "lan_port53", "pkg_install",
                  "nft_rejected", "lan_table", "dnsmasq_down"]
GwEnvKey = Literal["client_subnet", "link_if", "admin_ips", "lan_mode", "lan_subnets", "resolver", "peer_lan_nets",
                   "link_channel_port", "gateway_pubkey", "gateway_prev_pubkey", "tg_mark", "uplink_table"]


@dataclass(frozen=True)
class GwEnv:
    """Параметры обвязки шлюза — то, что лежит строками окружения её юнита. `None` и пусто —
    «не задано». У правки (`gw_env_put`) `None` — не трогать."""
    client_subnet: Net4 | None = None
    link_if: IfName | None = None
    admin_ips: Annotated[tuple[Addr4, ...], Max(ADMIN_IPS)] | None = None
    lan_mode: bool | None = None
    lan_subnets: Annotated[tuple[Net4, ...], Max(NEIGHBOURS)] | None = None
    resolver: Addr4 | None = None
    peer_lan_nets: Annotated[tuple[Net4, ...], Max(NEIGHBOURS)] | None = None
    link_channel_port: Port | None = None
    gateway_pubkey: WgKey | None = None           # ключ признания аплинка
    gateway_prev_pubkey: WgKey | None = None      #   и прежний
    tg_mark: Annotated[int, Min(1), Max(0x7FFFFFFF)] | None = None
    uplink_table: Annotated[int, Min(1), Max(0xFFFF)] | None = None   # служебные таблицы ядра 253–255 в юнит
                                                                       # и полную обвязку не идут: `invalid{path:
                                                                       # uplink_table, why: range}`


@dataclass(frozen=True)
class GwEnvPut:
    """Итог правки: менялся ли юнит и прежние значения названных полей — для отката той же правкой."""
    changed: bool
    prev: GwEnv
    dropped: Annotated[tuple[GwEnvKey, ...], Max(12)]     # какие из названных полей до правки не были заданы


@dataclass(frozen=True)
class UplinkKeys:
    """Ключи признания аплинка: нынешний и прежний. `None` — строки нет."""
    pub: WgKey | None
    prev_pub: WgKey | None


@dataclass(frozen=True)
class GwState:
    """Обвязка шлюза со слов хоста: стоит ли юнит и что обвязка записала при последнем
    применении (файл итога скрипта обвязки)."""
    installed: bool                               # юнит обвязки на месте
    applied: bool                                 # обвязка хоть раз применялась (итог записан)
    mark: GwMark
    gateway_pubkey: WgKey | None
    uplink: GwUplinkState
    uplink_if: IfName | None
    link_up: bool
    lan_mode: bool
    lan_if: IfName | None
    lan_addr: Addr4 | None
    lan_fail: LanFail
    ssh_port: Port | None
    ssh_filter: bool
    ssh_allow_count: Annotated[int, Min(0)]
    router: Addr4 | None


GwLinkHow = Literal["unchanged", "syncconf", "restarted"]
GwUplinkBeginHow = Literal["unchanged", "installed"]
GwUplinkEndHow = Literal["committed", "reverted", "unchanged"]
GwJoinHow = Literal["linked"]
GwApplyHow = Literal["done"]


__all__ = ["CONF_LINES", "NEIGHBOURS", "ADMIN_IPS", "IFACE_NETS", "SCRIPT_S", "GW_SCRIPT_S",
           "JOIN_FINISH_S", "UPLINK_WAIT_MAX", "PING_COUNT", "PING_COUNT_MAX", "PING_WAIT_S", "HostName",
           "Endpoint", "Keepalive", "JoinId", "I1", "ObfValue", "ConfValue", "Stamp", "ConfKind", "ConfSection",
           "ConfStage", "ALLOW_LIST", "ConfLine", "Conf", "conf_check", "Obf", "SlotLink", "SlotPing",
           "SlotPutStep", "SlotJoinStep", "SlotRekeyStep", "SlotPutHow", "SlotJoinHow", "SlotRekeyHow",
           "SlotResetHow", "SlotRollbackHow", "GwMark",
           "GwUplinkState", "LanFail", "GwEnvKey", "GwEnv", "GwEnvPut", "UplinkKeys", "GwState",
           "GwLinkHow", "GwUplinkBeginHow", "GwUplinkEndHow", "GwJoinHow", "GwApplyHow"]
