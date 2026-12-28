"""model.py — типы договора gw.host: обвязка шлюза (юнит, таблица `awg_gw_guard`, линк, аплинк, замок применения).

Модуль цельный с закрытыми подпакетами: у линка, аплинка и таблицы один скрипт обвязки, один юнит и один замок
применения (его же берут транзакции env+link и аплинка). «Ничего не тронуто»
(юнит ещё запускается, идёт применение, обвязка у службы хоста занята) — отказ операции `busy{why}`;
«исполнитель запускался» — значение исхода. Вывод скриптов агент не разбирает: коды
приходят в `core.model.Ran` (`how`, `why`, `warns`), текст системы — полем `SysText`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, NamedTuple

from awgbot.agent.firewall.model import NetAny
from awgbot.agent.gw.model import Check, Token
from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.wire.gwchan.vocab import EnvKey, Print
from awgbot.proto.types import Addr4, Bytes, IfAddr4, IfName, Max, Moment, Net4, Port, SysText, WgKey

Handshake = Literal["fresh", "stale", "never", "absent", "unknown"]   # absent — интерфейса нет; unknown — хост не ответил


@dataclass(frozen=True)
class Link:
    """Линк до сервера по последнему такту: поднят ли, жив ли (рукопожатие не старше `app.gateway.handshake_max_age`
    — одно правило для монитора, поиска ключей и «несёт трафик»), рукопожатие, счётчики, свой адрес линка в ядре
    (по нему канал находит адрес сервера в /30 — `wire.gwchan.link.link_hosts`), адрес второй стороны в ядре при
    свежем рукопожатии (не старше `common.srvaddr.FRESH_S` на момент такта), счёт месяца, момент последнего
    рукопожатия (не было — `None`). Хранится момент, а не возраст: возраст меняется с каждым замером и делал бы
    запись фактов другой там, где линк тот же; возраст на момент замера показ считает сам — `at − handshake_at`."""
    up: bool
    alive: bool
    handshake: Handshake
    rx: Bytes
    tx: Bytes
    addr: IfAddr4 | None
    peer: Addr4 | None
    month: Annotated[str, Max(7)]                # «ГГГГ-ММ» месяца счёта
    month_rx: Bytes
    month_tx: Bytes
    at: Moment
    handshake_at: Moment | None = None           # умолчание — запись фактов прежней формы читается без него
    addr_unread: bool = False                    # чтение адреса отказано: `addr=None` — «не узнать», а не «адреса нет»


@dataclass(frozen=True)
class LinkPeer:
    """Пир линка в ядре сейчас: ключ, адрес и порт второй стороны (ядро не знает — `None`), момент последнего
    рукопожатия (не было — `None`), жив ли линк — рукопожатие было и не старше `app.gateway.handshake_max_age` (то
    же правило, что у `Link.alive`: порог — настройка этого модуля, соседи его не читают)."""
    pub: WgKey
    addr: Addr4 | None
    port: Port | None
    handshake: Moment | None
    alive: bool


@dataclass(frozen=True)
class Uplink:
    """Аплинк: интерфейс (нет — `None`), рукопожатие, хост Endpoint из конфига и адрес ли он, отпечаток ключа
    устройства, стоят ли политика «Telegram → аплинк» и маскарад (`None` — не узнать)."""
    iface: IfName | None
    handshake: Handshake
    endpoint: Token
    endpoint_is_ip: bool
    device: Annotated[str, Max(8)]
    rule: bool | None
    route: bool | None


Mark = Literal["unmarked", "confirmed", "foreign", "unconfirmed", "unknown"]   # помечен ли шлюз у сервера
# `activating` — обвязка запускается: прогон идёт или запуск ждёт очереди systemd (упавший прогон в паузе перед
# перезапуском — `failed`); `retrying` — прогон после отказа: systemd уже перезапускал юнит сам (`NRestarts` > 0), и
# идёт или стоит в очереди следующая попытка — прогон идёт, но обвязка уже падала
UnitState = Literal["active", "activating", "retrying", "inactive", "failed", "unknown"]


class StateTold(NamedTuple):
    """Поля `Plumbing`, которые говорит скрипт обвязки (`link.gw_state`): меняет их каждый его прогон."""
    mark: Mark
    lan_addr: Addr4 | None
    router: Addr4 | None
    installed: bool
    lan_if: IfName | None
    lan_fail: Annotated[str, Max(32)] | None
    lan_holder: Annotated[str, Max(32)] | None
    lan_holder_addr: Addr4 | None


@dataclass(frozen=True)
class Plumbing:
    """Юнит обвязки и итог последнего прогона скрипта (`link.gw_state`): состояние юнита, включён ли автозапуск
    (`None` — не узнать), пометка, адрес шлюза в локальной сети, роутер, итог записан прогоном нынешнего образца
    (есть строка роутера), стоит ли юнит.

    Несекретные факты того же обхода, которые читают соседи (своих чтений службы хоста у них нет):
    - `lan_if` — интерфейс локальной сети, на котором скрипт поставил VPN-транзит (не назван — `None`), и
      `lan_fail` — код причины, по которой раздел VPN-транзита не применился (`""` — применился или не включён);
      итог прогона не прочитан — оба `None`; `lan_holder`, `lan_holder_addr` — при `lan_port53` имя чужого
      слушателя порта 53 и его адрес (`link.gw_state`; не узнать или иная причина — пусто / `None`);
    - `lan_nets` — подсети IPv4 маршрутов `scope link` интерфейса маршрута по умолчанию (то, что скрипт кладёт в набор
      `lan4`); `()` — маршрута по умолчанию нет или подсетей у интерфейса нет; `None` — не узнать (маршрут или
      маршруты интерфейса не прочитаны);
    - `lan_nets6` — префиксы IPv6 сегмента того же интерфейса (то, что скрипт кладёт в набор `lan6` вместе с
      `fe80::/10`, `fc00::/7`); `()` — IPv6 на интерфейсе нет; `None` — не узнать, а также маршрута по умолчанию нет
      (сегмента нет — набор `lan6` не трогают);
    - `contract` — штамп договора линка из шапки стоящего конфига линка (`""` — конфига нет или он без штампа;
      `None` — конфиг не прочитан);
    - `link_print` — отпечаток раздела `link` стоящего конфига линка тем же правилом, что у снимка
      (`wire.gwchan.prints.link_print`: канонический текст без штампа и комментариев); `""` — конфига нет или он не
      разбирается; `None` — конфиг не прочитан;
    - `link_host` — хост `Endpoint` стоящего конфига линка (адрес или имя, без порта и ключей); `""` — конфига или
      строки `Endpoint` нет; `None` — конфиг не прочитан;
    - `uplink_print` — отпечаток раздела `uplink` стоящего конфига аплинка с ключами признания из строк юнита тем
      же правилом, что у снимка (`wire.gwchan.prints.uplink_print`); `""` — конфига аплинка нет; `None` — конфиг или
      строки юнита не прочитаны.
    Штамп, отпечаток и хост — из одного чтения конфига линка за обход; сам конфиг (с ключами) из обхода никуда не
    уходит. Транзакция, сменившая конфиг линка или аплинка (`apply`, `link_switch`, `uplink_put`,
    `uplink_keys_put`), сама правит отпечаток в фактах такта — новым, если знает, что встало, и «не узнать», если
    исход не узнан: иначе снимок до следующего такта вёз бы прежний, и сервер слал бы документ ещё раз. До первого
    такта все восемь — «не узнать»."""
    unit: UnitState
    enabled: bool | None
    mark: Mark
    lan_addr: Addr4 | None
    router: Addr4 | None
    installed: bool
    lan_if: IfName | None = None
    lan_fail: Annotated[str, Max(32)] | None = None
    lan_nets: tuple[Net4, ...] | None = None
    lan_nets6: tuple[NetAny, ...] | None = None
    contract: Annotated[str, Max(32)] | None = None
    link_print: Print | None = None
    link_host: Annotated[str, Max(253)] | None = None
    uplink_print: Print | None = None
    lan_holder: Annotated[str, Max(32)] | None = None
    lan_holder_addr: Addr4 | None = None


@dataclass(frozen=True)
class ConfSeen:
    """Выжимка последнего обхода, которую читает сторож канала: штамп и отпечаток стоящего конфига линка — те же, что
    `Plumbing.contract` и `.link_print` (с правкой отпечатка транзакцией); порт канала из строк юнита последнего
    обхода, который их прочитал (`channel_port`: `None` — порт не назван), и были ли строки юнита прочитаны хоть
    раз (`port_read`: ложь — порта не узнать, `channel_port` тогда `None`). До первого такта — всё «не узнать»."""
    contract: Annotated[str, Max(32)] | None
    link_print: Print | None
    channel_port: Port | None
    port_read: bool


@dataclass(frozen=True)
class Env:
    """Строки юнита обвязки, которые читают соседи (всё — по юниту, не по памяти агента)."""
    client_subnet: Net4 | None
    link_if: IfName | None
    admin_ips: tuple[Addr4, ...]
    lan_mode: bool
    lan_subnets: tuple[Net4, ...]
    peer_lan_nets: tuple[Net4, ...]
    resolver: Addr4 | None
    channel_port: Port | None


@dataclass(frozen=True)
class NamedSet:
    name: Token
    items: tuple[Token, ...]


@dataclass(frozen=True)
class SshPort:
    """Порт SSH в правиле таблицы и цепочка правила: `tunnel_in` — вход из туннеля (сервер по линку), `input` —
    переход снаружи на `ssh_in`."""
    chain: Token
    port: Port


@dataclass(frozen=True)
class Table:
    """Таблица `awg_gw_guard` одним чтением (`fw.gw_table`): есть ли, цепочки, наборы, интерфейсы маскарада, адреса
    маскарада к роутеру, порты SSH в правилах по цепочкам, стоит ли переход на `ssh_in` (цепочка `ssh_in` есть и
    правило порта в `input`)."""
    present: bool
    chains: tuple[Token, ...]
    sets: tuple[NamedSet, ...]
    masq_ifaces: tuple[IfName, ...]
    router_masq: tuple[Addr4, ...]
    ssh_ports: tuple[SshPort, ...]
    ssh_filter: bool


@dataclass(frozen=True)
class Stale:
    """Что такт увидел разошедшимся и что лечит `heal`. `ip_forward` — пересылка ядра прочитана выключенной (не
    прочиталась — не повод)."""
    tg_missing: tuple[Net4, ...] = ()
    client_masq: bool = False
    router_masq: bool = False
    ip_forward: bool = False


@dataclass(frozen=True)
class Probe:
    """Живой обход обвязки одного такта: линк, аплинк, таблица (нет или не прочиталась — `None`), юнит, проверки
    обвязки и что разошлось. Такт отдаёт обход соседям (`gw.sshaccess`, `gw.lan`, `gw.svc`, `gw.own`) — второго
    чтения тех же фактов у них нет:
    - `env` — строки юнита обвязки того же обхода; `None` — не прочитаны («не узнать», а не «режима нет»);
    - `peer` — пир линка из того же `iface.show`, что и `link` (правило `alive` и адреса — как у `link_peer()`);
      `None` — интерфейса линка нет, пиров не один или чтение отказало (отказ отличает `link.handshake ==
      "unknown"`).
    `env` и `peer` в факты такта (`observed`) не идут: вне такта правду о юните и пире знает только живое чтение."""
    link: Link
    uplink: Uplink
    table: Table | None
    plumbing: Plumbing
    checks: tuple[Check, ...]
    stale: Stale
    env: Env | None
    peer: LinkPeer | None


ReassertWhy = Literal["repair", "ip_forward", "tg_ranges", "client_masq", "router_masq", "ssh_port", "ssh_filter",
                      "keep_fw", "first_uplink", "own_lists", "peer_services"]
ReassertState = Literal["done", "throttled", "timeout", "failed"]


@dataclass(frozen=True)
class Healed:
    """Что вылечено: части политики аплинка и по каким поводам перевыставлена обвязка."""
    policy: tuple[Literal["rule", "route"], ...] = ()
    reasserted: tuple[ReassertWhy, ...] = ()


@dataclass(frozen=True)
class Reasserted:
    """Исход перевыставления обвязки. `timeout` — перевыставлено не подтверждено, своё поверх не откатывать: без
    `why` — перезапуск начат и юнит ещё работает (служба хоста сняла свой вызов по сроку либо юнит прочитан
    запускающимся), с `why = UNSURE` — начат ли перезапуск, не узнано (поздний `active` — не довод, что он прошёл
    по новым строкам); `throttled` — рано (чаще раза в 10 минут поводом такта не перевыставляем), ничего не тронуто;
    `failed` — скрипт отказал или юнит закончил не `active` (`why` — код причины обвязки из `Ran.why` либо код
    отказа службы хоста, `detail` — текст системы)."""
    state: ReassertState
    why: Annotated[str, Max(32)] = ""
    detail: SysText = ""


ApplyHow = Literal["unchanged", "syncconf", "restarted"]
# внутренние коды применения; на провод (`cfg_ack.failed`) — кодами `wire.gwchan.reasons.CfgWhy`
# `busy` — обвязка у службы хоста занята или вызов линка до неё не дошёл (временный отказ) уже после записи строк
# юнита: линк не тронут, строки возвращены, с `retry`
# `unknown` — исход записи строк юнита или постановки конфига линка неизвестен, с `retry`, без отката
# `link_refused` — скрипт линка запускался и отказал (вернул прежний) либо снят по сроку; `link_not_run` — служба хоста
# отказала в постановке конфига линка до прогона скрипта (`invalid`, `denied`, `limit`, `stale`, нет каталога
# скриптов, `failed{read | write | spawn}`): конфиг линка не тронут, прежний на месте; только с `failed`
# `store_write` — долг перевыставления не записан в базу (место кончилось): на хосте ничего не тронуто
ApplyWhy = Literal["", "still_applying", "unit_write", "store_write", "link_write", "link_refused", "link_not_run",
                   "no_handshake", "reassert", "busy", "unknown"]
# шаги отката, которые не удались: `unit_restore` — строки юнита не возвращены (обвязка у службы хоста занята до
# срока повтора или служба хоста отказала), а прежний конфиг линка и перевыставление всё равно шли;
# `link_restore` — прежний конфиг линка не вернулся (служба хоста отказала или скрипт не ответил `ok`);
# `unit_link_restore` — не вернулось ни то, ни другое
ApplyBack = Literal["", "unit_restore", "link_restore", "unit_link_restore"]


@dataclass(frozen=True)
class Applied:
    """Итог транзакции env + link (и постановки конфига линка). `retry` — юнит ещё применяет или его состояние не
    узнать после срока ожидания (`still_applying`): доработает сам, сервер пришлёт документ снова; либо обвязка у
    службы хоста оказалась занята или вызов линка до неё не дошёл уже после записи строк юнита (`busy`): линк не
    тронут, строки возвращены, сервер пришлёт документ снова; либо исход записи строк юнита или постановки конфига
    линка неизвестен (`unknown`: срок вызова вышел, вызов оборвался, служба хоста не ответила по существу —
    записанное могло встать; в `link_switch` ещё и скрипт снят по сроку — что успел, осталось на хосте): отката нет,
    вызывающий сверяет живое или повторяет; `failed` — не встало, прежнее на месте (скрипт отказал и вернул прежний —
    `link_refused`; служба хоста отказала до прогона скрипта — `link_not_run`, конфиг линка не тронут), в транзакции
    env + link — откат исполнен (и после скрипта, снятого по сроку: служба хоста его уже сняла, хост остался
    посередине; при `link_not_run` возвращаются только строки юнита, без перевыставления). `failed` с пустым
    `changed` — менять было нечего (повтор при долге): файлы стоят как в документе, не прошла обвязка. `back` —
    шаги отката, которые не удались (`unit_restore`, `link_restore`, `unit_link_restore`; `""` — откат целиком или
    его не было)."""
    state: Literal["ok", "retry", "failed"]
    changed: tuple[EnvKey | Literal["link"], ...]
    how: ApplyHow | None
    why: ApplyWhy = ""
    detail: SysText = ""
    back: ApplyBack = ""


UplinkState = Literal["applied", "refused", "reverted", "revert_failed", "revert_pending"]
# отказы транзакции аплинка, которые агент даёт до любых касаний хоста (ни скрипта, ни пробы): интерфейс не найден,
# чужой туннель, журнал не записан в базу агента
UPLINK_UNTOUCHED: Final = frozenset({"uplink_unnamed", "uplink_foreign", "write"})


@dataclass(frozen=True)
class UplinkPut:
    """Итог транзакции аплинка: `refused` — скрипт не принял, ничего не тронуто; `reverted` — не поднялся, прежний на
    месте; `revert_failed` — и прежний не вернулся (`back_why`, `back_detail`); `revert_pending` — откат отложен
    (службой хоста не исполнен: занята, недоступна, срок вышел), его доведёт `uplink_recover`. `why` — код причины
    обвязки из `Ran.why`."""
    state: UplinkState
    why: Annotated[str, Max(32)] = ""
    detail: SysText = ""
    back_why: Annotated[str, Max(32)] = ""
    back_detail: SysText = ""


@dataclass(frozen=True)
class Recovered:
    """Откат транзакции аплинка, прерванной перезапуском агента или отложенной: вернулся ли прежний."""
    ok: bool
    interrupted: bool
    back_detail: SysText = ""


FollowState = Literal["fresh", "same", "set", "skip"]
SkipWhy = Literal["", "no_uplink", "ip", "unresolved", "set_failed"]


@dataclass(frozen=True)
class Followed:
    state: FollowState
    why: SkipWhy = ""


# ── отказы ───────────────────────────────────────────────────────────────────
# `busy{why}` — ничего не тронуто
APPLYING: Final = "applying"                     # идёт применение (документ, транзакция аплинка, перевыставление)
ACTIVATING: Final = "activating"                 # юнит обвязки ещё запускается
RETRYING: Final = "retrying"                     # юнит обвязки повторяет прогон после отказа (`UnitState` `retrying`):
                                                 # рядом с тревогой о неудавшемся прогоне «ещё запускается» читалось бы
                                                 # противоречием; для вызывающего значит то же, что `activating`
UNIT_UNREAD: Final = "unit_unread"               # состояние юнита обвязки не прочитано (служба хоста не ответила)
# `Reasserted("timeout", why=UNSURE)` — исход перезапуска юнита обвязки не узнан, и начат ли он — тоже
UNSURE: Final = "unsure"

# ── сроки ────────────────────────────────────────────────────────────────────
REASSERT_GAP_S: Final = 600                      # перевыставление поводом такта — не чаще
LINK_PROBE_S: Final = 90                         # проба рукопожатия после перезапуска линка
REASSERT_WAIT_S: Final = 600                     # перезапуск юнита обвязки в транзакции env + link и в её откате
                                                 # ждём столько (на свежем VPN-транзите юнит ставит пакеты — минуты)
UNIT_WAIT_S: Final = 300                         # юнит обвязки и после этого ещё запускается — ждём столько сверх
UPLINK_PROBE_S: Final = 60                       # проба аплинка в транзакции
UPLINK_STALE_S: Final = 180                      # рукопожатие аплинка старше — имя Endpoint разрешается заново
INSTALL_WAIT_S: Final = 900                      # полная обвязка после сопряжения (задание `gwjoin`)

# ── настройки ────────────────────────────────────────────────────────────────
# порог живости линка — рабочее правило (живость для `peers.alive`, поиск при смене ключей), а не порог тревоги:
# с сервера не приходит, операцией не пишется — только правкой файла
HANDSHAKE_MAX_AGE: Final = Setting("app.gateway.handshake_max_age", 300, Limits("int", 60, 86400, unit="s"),
                                   "agent/gateways.yaml")
# интерфейс аплинка, заданный явно (пусто — определяется сам: тот, что назвал скрипт обвязки, иначе по хосту
# `Endpoint` линка, иначе единственный не-линк); задан — сильнее всех правил определения. Проверка владельца —
# форма имени интерфейса (`IfName`), иначе `invalid{why: uplink_interface}`
UPLINK_INTERFACE: Final = Setting("app.gateway.uplink_interface", "", Limits("str", max=15), "agent/gateways.yaml")
SETTINGS: Final = (HANDSHAKE_MAX_AGE, UPLINK_INTERFACE)

__all__ = ["ACTIVATING", "APPLYING", "Applied", "ApplyBack", "ApplyHow", "ApplyWhy", "ConfSeen", "Env", "FollowState",
           "Followed", "HANDSHAKE_MAX_AGE", "Handshake", "Healed", "INSTALL_WAIT_S", "LINK_PROBE_S", "Link", "LinkPeer",
           "Mark", "NamedSet", "Plumbing", "Probe", "REASSERT_GAP_S", "REASSERT_WAIT_S",
           "ReassertState", "ReassertWhy", "Reasserted", "Recovered", "SETTINGS", "SkipWhy", "SshPort", "Stale", "StateTold",
           "RETRYING", "Table", "UNIT_UNREAD", "UNIT_WAIT_S", "UNSURE", "UPLINK_INTERFACE", "UPLINK_PROBE_S", "UPLINK_STALE_S",
           "UPLINK_UNTOUCHED", "UnitState", "Uplink", "UplinkPut", "UplinkState"]
