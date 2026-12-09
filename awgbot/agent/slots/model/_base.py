"""_base.py — типы договора модуля slots (роль сервера): слоты шлюзов, их линки, канал конфигурации, документ,
сопряжение, смена ключей, локальные сети и службы за шлюзами, бот шлюза.

Чтения — по ресурсам; вид для экрана собирает бот из одной пачки. Какой слот несёт трафик и жив ли он для
трафика — модуль маршрутизации. Моменты — `Moment`; возраст считает показ по своим часам. Причины — коды;
текст системы — отдельным полем `SysText`. Слов для человека в типах нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId
from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.wire.gwchan.doc import SectionName
from awgbot.agent.wire.gwchan.reasons import ReasonFamily
from awgbot.agent.wire.gwchan.snapshot import Heard
from awgbot.proto.types import Addr4, Bytes, Hidden, IfName, Max, Min, Moment, Net4, Port, Seconds, SysText

# ── идентификаторы и слова ───────────────────────────────────────────────────
SlotId = Annotated[int, Min(1), Max(64)]
Label = Annotated[str, Max(32)]                          # подпись места; пусто — нет
Name = Annotated[str, Max(64)]                           # имя устройства слота, как его назвал администратор
JoinId = Annotated[str, Min(16), Max(16)]                # номер заявки сопряжения: 8 случайных байт, hex
BotToken = Annotated[str, Min(20), Max(128), Hidden()]   # секрет на входе: не в журнал, отказы и идемпотентность
Version = Annotated[str, Max(24)]                        # «5.0.0» или «5.0.0.1»
Print = Annotated[str, Max(16)]                          # отпечаток раздела: 16 hex; пусто — заглушка
KeyPrint = Annotated[str, Max(9)]                        # отпечаток пары ключей для сверки глазами: «ab12 cd34»
Value = Annotated[str, Max(512)]                         # значение настройки обвязки (адреса, подсети, «0»/«1»)
LanText = Annotated[str, Max(4096)]                      # подсети одним сообщением; пусто или «—» — убрать все
Code = Annotated[str, Min(1), Max(16)]                   # код с экрана шлюза, как его ввёл человек
FeedText = Annotated[str, Max(8 << 20)]                  # фид доменов локальной сети одним текстом (≤ 8 МБ; только модулям)
FEED_NETS_MAX: Final = 65536                             # подсетей сервисов в фиде

LAN_SUBNETS_MAX: Final = 64                              # подсетей на слот — тот же предел, что проверка документа
JOIN_TRIES: Final = 3                                    # попыток кода на заявку

JoinKind = Literal["new", "replace", "same"]             # новый слот / другое устройство в слоте / то же заново
JoinState = Literal["waiting", "connected", "accepted", "linked", "closing"]
JoinStep = Literal["issued", "connected", "reconnected", "two_hosts", "wrong_code", "accepted", "linked", "done",
                   "refused_release", "closed"]          # что случилось с заявкой (вариант события хода подключения)
JoinWait = Literal["ask", "wait", "gone"]                # «ввести код»: можно / шлюз не подключился / заявки нет
JoinResult = Literal["ok", "format", "wait", "wrong", "refused", "gone", "expired"]
JoinClose = Literal["cancel", "code", "expired"]         # чем закрыта заявка
RekeyStage = Literal["", "staged", "asked", "going", "switched", "declined"]
RekeyAuto = Literal["", "i1", "join"]                    # смена без вопроса: довоз I1 / после кода сопряжения
RekeyFail = Literal["not_raised", "commit_failed", "timeout", "restart", "refused"]
BotBad = Literal["form", "server", "taken", "refused"]   # чем токен не годится
# устройство не годится слоту: чужое, занято слотом или открытой заявкой другого номера, двойник, без ключа;
# последние три — отказ заведения нового устройства верным кодом (`devices.add`)
DeviceBad = Literal["foreign", "busy", "twin", "no_key", "no_seat", "pool_full", "restart_pending"]
# envelope.Broken + сессия: нет hello за срок, ключ не того слота, вытеснена второй сессией, ввод-вывод
ChannelFault = Literal["too_long", "not_message", "damaged", "signature", "no_kind", "replay", "nonce",
                       "hello_timeout", "wrong_slot", "displaced", "io"]
DeliveryState = Literal["none", "sent", "ok", "failed"]
Unbuilt = Literal["no_device", "conf", "wide_net", "admin", "host"]   # почему сервер не собрал раздел

# ── настройки модуля ─────────────────────────────────────────────────────────
GW_INTERFACE: Final = Setting("app.routing.gw_interface", "", Limits("str", max=15), file="agent/routing.yaml",
                              hot=False, restore="line")                 # линк первого слота; пусто — слоты не развёрнуты
GATEWAYS_MAX: Final = Setting("app.routing.gateways_max", 2, Limits("int", 1, 15), file="agent/gateways.yaml",
                              hot=False)                 # 15 — предел пространства адресов в туннеле
LINK_PORTS: Final = Setting("app.routing.link_ports", [443, 8443], Limits("list"), file="agent/gateways.yaml",
                            hot=False)
LINK_CIDRS: Final = Setting("app.routing.link_cidrs", ["10.99.99.0/30", "10.99.99.4/30"], Limits("list"),
                            file="agent/gateways.yaml", hot=False)
LAN_SPACE: Final = Setting("app.routing.lan_space", "10.240.0.0/12", Limits("str", form="net4"),
                           file="agent/gateways.yaml", hot=False, restore="line")   # негодное — умолчание и причина (`Space.problem`)
CHANNEL_PORT: Final = Setting("app.routing.link_channel_port", 8787, Limits("int", 1, 65535),
                              file="agent/gateways.yaml", restore="line")
SMB_TUNNEL: Final = Setting("app.routing.smb_tunnel", False, Limits("bool"), file="agent/gateways.yaml")
SLOTS_MAX: Final = 15
BOT_TOKENS: Final = tuple(Setting(f"GW_BOT_TOKEN_{n}", "", Limits("str", max=128), file="agent/secrets.env",
                                  secret=True) for n in range(1, SLOTS_MAX + 1))   # токены ботов шлюзов (kernel.secretfile)
# токен, введённый к заявке сопряжения номера: секретом слота становится только после верного кода — отмена или
# срок заявки оставляют слот на прежнем боте
JOIN_BOT_TOKENS: Final = tuple(Setting(f"GW_JOIN_BOT_TOKEN_{n}", "", Limits("str", max=128), file="agent/secrets.env",
                                       secret=True) for n in range(1, SLOTS_MAX + 1))
SETTINGS: Final = (GW_INTERFACE, GATEWAYS_MAX, LINK_PORTS, LINK_CIDRS, LAN_SPACE, CHANNEL_PORT, SMB_TUNNEL,
                   *BOT_TOKENS, *JOIN_BOT_TOKENS)


# ── слот ─────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Slot:
    """Строка слота. `device` — устройство администратора на машине-шлюзе; `name` — его имя; `link` — имя
    интерфейса линка; `preferred` — при выборе несущего среди равно живых идёт первым (не больше одного слота);
    `lan_mode` — «за шлюзом — без VPN» (VPN-транзит); `replacing` — идёт сопряжение с заменой устройства или повторным
    подключением того же; ключи ещё не зафиксированы (стадии до `linked`); `usable` — шлюз работает
    шлюзом (`False` — шлюз на выпуске, с которым этот сервер не говорит: слот держит только линк, а маршрутизация,
    наборы обновлений и документ его не берут; подробности — `Channel.other`)."""
    id: SlotId
    device: DeviceId
    name: Name
    label: Label
    link: IfName
    preferred: bool
    lan_mode: bool
    lan_subnets: list[Net4]
    replacing: bool
    usable: bool
    created_at: Moment


@dataclass(frozen=True)
class CanAdd:
    """Можно ли завести ещё один слот: `why` — почему нет (`not_setup` — слоты не развёрнуты; `max` — потолок;
    `no_port`, `no_cidr` — в настройках нет порта или подсети следующего линка); `max` — потолок числа слотов."""
    ok: bool
    why: Literal["", "not_setup", "max", "no_port", "no_cidr"]
    max: Annotated[int, Min(0), Max(15)]


# ── линк ─────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Ping:
    """Последний удачный замер пинга с сервера до шлюза по линку (не старше суток)."""
    ms: Annotated[int, Min(0)]
    at: Moment


@dataclass(frozen=True)
class Rekey:
    """Смена ключей линка: стадия, с какого момента, отпечаток новой пары, без вопроса ли она; `busy` — смена
    идёт и новую начать нельзя (стадии `staged`, `asked`, `going`)."""
    stage: RekeyStage
    since: Moment | None
    print: KeyPrint
    auto: RekeyAuto
    busy: bool


@dataclass(frozen=True)
class I1:
    """Строка I1 шлюзовой стороны линка: `set` — стоит; `waiting` — довоз назначен (`next_at`); `retrying` — не
    встала, `tries` неудач; `server_none` — у интерфейса сервера I1 нет, везти нечего."""
    state: Literal["set", "waiting", "retrying", "server_none"]
    tries: Annotated[int, Min(0)]
    next_at: Moment | None


@dataclass(frozen=True)
class Link:
    """Линк слота. Согласованное — из строки слота. Живое — со слов `peers`; не узнать — `ok`, `handshake_at`,
    `ext_ip`, `port_live` равны `None`. `ok` — у пира линка рукопожатие не старше 180 с. `port_live` — порт
    живого конфига, если его сменили руками; `ping_failed` — замер недавно не удался. `keys_print` — отпечаток
    нынешней пары ключей линка (ключ шлюза — пир линка, ключ сервера — из шлюзовой стороны); не узнать — пусто."""
    slot: SlotId
    iface: IfName
    port: Port
    cidr: Net4
    server_addr: Addr4
    gateway_addr: Addr4
    ok: bool | None
    handshake_at: Moment | None
    ext_ip: Addr4 | None
    port_live: Port | None
    ping: Ping | None
    ping_failed: bool
    rekey: Rekey
    i1: I1
    keys_print: KeyPrint = ""


@dataclass(frozen=True)
class LinkState:
    """Линк для суждения о трафике пользователей: рукопожатие, сырые счётчики ядра (переподъём линка начинает их с
    нуля — по их снижению видно перезапуск) и порознь байты канала конфигурации за жизнь процесса с накладными на
    сообщение (переподъём их не обнуляет; вычитаются только из прироста). Пира у линка нет — счётчики ядра `None`:
    прежний замер не с чем сравнивать."""
    handshake: Moment | None
    rx: Bytes | None
    tx: Bytes | None
    channel_rx: Bytes
    channel_tx: Bytes


# ── канал конфигурации ───────────────────────────────────────────────────────
@dataclass(frozen=True)
class BotIdent:
    """Бот (шлюза или сервера): поставщик, короткое имя для ссылки, подпись."""
    provider: Literal["telegram"]
    handle: Annotated[str, Max(32)]
    name: Name


@dataclass(frozen=True)
class GwReason:
    """Причина отказа шлюза: семейство, код из его перечня (`wire/gwchan/reasons.py`; `unknown` — код, которого
    этот сервер не знает), о чём код, число при коде (0 — нет), текст системы."""
    family: ReasonFamily
    code: Annotated[str, Max(24)]
    key: Annotated[str, Max(64)]
    n: int
    detail: SysText


@dataclass(frozen=True)
class Delivery:
    """Доставка шлюзу и его ответ: не было / ушла, ответа нет / принята / не принята и почему."""
    state: DeliveryState
    why: GwReason | None
    at: Moment | None


@dataclass(frozen=True)
class PeerNetsSeen:
    """Подсети соседей на шлюзе по его снимку: все ли встали и каких нет."""
    ok: bool
    missing: list[Annotated[str, Max(64)]]


@dataclass(frozen=True)
class Fault:
    """Последний отказ сессии канала: строка не принята конвертом (коды `envelope.Broken`), `hello` формы 5.x без
    годного нонса (`nonce`), нет первого слова за срок при отсутствии живой сессии (`hello_timeout`), адрес сервера
    линка слота при чужом адресе шлюза (`wrong_slot`: слот узнаётся по паре адресов). Вытеснение второй сессией и
    обрыв соединения отказа не пишут (как в 4.2.0); открытая сессия отказ снимает."""
    code: ChannelFault
    at: Moment


@dataclass(frozen=True)
class OtherLine:
    """Шлюз слота на выпуске, с которым этот сервер не говорит («голая карточка»). `version` — выпуск шлюза
    (по приветствию формы 5.x; `None` — не известен); `line` — линия шлюза (`None` — не известна); `need` — какой
    выпуск нужен, чтобы шлюз снова работал шлюзом; `gateway` — обновляться шлюзу (до выпуска этого сервера),
    `False` — линия шлюза новее: серверу до `need`; `since` — с какого момента. Снимается первым приветствием
    линии сервера."""
    version: Version | None
    line: Version | None
    need: Version
    gateway: bool
    since: Moment


@dataclass(frozen=True)
class Channel:
    """Канал конфигурации слота. `online` — сессия открыта и рукопожатие свежее; `link_fresh` — `None`: не
    узнать; `seen_at` — когда шлюз последний раз был на связи; `ever` — был ли хоть раз. `version` — выпуск
    шлюза: приветствие открытой сессии, без неё — последний снимок. Прочие факты шлюза — из последнего снимка
    (`None` — шлюз не назвал); `outdated` — версия шлюза ниже версии сервера (той же линии);
    `other` — шлюз на выпуске, с которым сервер не говорит (`None` — слот пригоден, `Slot.usable`). `clock_skew` —
    `None`, если меньше двух минут или не известно. `bot` — кто бот шлюза (по токену или снимку); `no_bot` —
    своего бота у шлюза нет: последний снимок назвал адаптеры, и адаптера бота среди них нет (шлюз ждёт токен
    либо мессенджер токен не принял); «нет данных» — `False`. `attn` — сколько уведомлений ждёт в очереди шлюза с
    ботом, администратор которого ещё не открыл диалог с ботом (у шлюза без бота — всегда `None`). `srv_ep` —
    адрес, по которому шлюз доказанно достучался до сервера и который сервер подставляет в его документ.
    `bot_heard` — связь бота шлюза с мессенджером по последнему снимку (`ok` — на связи; `refused` — токен не
    принят; `unreachable` — не отвечает); `None` — шлюз не назвал (не узнать); у шлюза без бота — `None`.

    Сессия (как в 4.2.0): незнакомый вид и слово чужой стороны (шлюз прислал вид сервера) пропускаются, сессия
    цела; предела частоты слов нет; вторая сессия слота вытесняет первую. Слушатель встаёт на адрес нового слота и
    уходит с адреса снятого на старте, тактом живости `slots.liveness` и при снятии слота."""
    slot: SlotId
    online: bool
    link_fresh: bool | None
    since: Moment | None
    seen_at: Moment | None
    ever: bool
    has_snap: bool
    snapshot_at: Moment | None
    version: Version
    awg_generation: int | None
    outdated: bool
    other: OtherLine | None
    clock_skew: Seconds | None
    egress_ok: bool | None
    lan_addr: Addr4 | None
    bot: BotIdent | None
    no_bot: bool
    attn: Annotated[int, Min(1), Max(999)] | None
    srv_ep: Addr4 | None
    fault: Fault | None
    bot_heard: Heard | None = None


# ── документ конфигурации ────────────────────────────────────────────────────
@dataclass(frozen=True)
class CfgFailed:
    section: Literal[SectionName, "*"]                   # «*» — шлюз отверг документ целиком
    why: GwReason
    unreverted: bool = False                             # шлюз не применил раздел и не вернул прежнее


@dataclass(frozen=True)
class Cfg:
    """Документ слота: поколение у сервера и на шлюзе (`None` — не назвал); что расходится и уйдёт; что не
    применилось; что ждёт решения человека на шлюзе (`wait` — у любого шлюза, с ботом и без: в том числе смена
    аккаунтов администратора, которую шлюз принимает только ответом на нём самом); что отклонено; когда шлюз
    ответил; обещал ли повторить сам; почему сервер раздел не собрал; отпечаток ключей аплинка, который ждёт или
    отклонён (пусто — нет). Поколение на шлюзе — то, что шлюз назвал в снимке (`cfg.gen`). Временный отказ шлюза
    («повтори», `retry`) ответом не считается: отказы и ожидания из него не держатся, следующий ответ их не
    наследует."""
    slot: SlotId
    gen: Annotated[int, Min(0)]
    gen_gateway: Annotated[int, Min(0)] | None
    due: list[SectionName]
    failed: list[CfgFailed]
    wait: list[SectionName]
    declined: list[SectionName]
    applied_at: Moment | None
    retry: bool
    env_err: Unbuilt | None
    link_err: Unbuilt | None
    uplink_err: Unbuilt | None
    uplink_print: KeyPrint


DriftKind = Literal["env", "contract", "admin_missing", "admin_alien", "admin_gone", "link_unreverted",
                    "env_unreverted"]
DriftKey = Literal["", "admin_ips", "lan_subnets", "lan_mode", "resolver", "peer_lan_nets"]


@dataclass(frozen=True)
class DriftItem:
    """Одно расхождение: `env` — настройка обвязки `key` (`mine` — что выдал сервер, `theirs` — что на шлюзе);
    `contract` — шлюз отверг конфиг линка текущего документа (значений нет); `admin_*` — по адресам устройств
    администратора (`ADMIN_IPS` обвязки шлюза против адресов устройств профиля администратора): адрес у сервера, но
    не на шлюзе (`admin_missing`, адрес — `mine`), на шлюзе — адрес живого устройства другого профиля
    (`admin_alien`) или удалённого устройства (`admin_gone`; адрес — `theirs`); `link_unreverted` — вместо
    `contract`, когда шлюз отверг конфиг линка и не вернул прежний; `env_unreverted` — шлюз не применил настройки
    обвязки и не вернул прежние (значений нет: стоящее видно элементами `env`, если снимок с ними расходится). У
    `contract`, `*_unreverted` и `admin_*` ключа нет (`key` пусто — в событии поле не называется)."""
    kind: DriftKind
    key: DriftKey
    mine: Value
    theirs: Value


@dataclass(frozen=True)
class Drift:
    """Расхождение конфигурации слота целиком; `cut` — перечень обрезан; `told` — администратору сказано."""
    slot: SlotId
    items: list[DriftItem]
    cut: bool
    told: bool


# ── факты для верхних модулей и портов ───────────────────────────────────────
@dataclass(frozen=True)
class LinkFact:
    """Линк слота или заявки сопряжения для файервола: порт и адреса сторон (`None` — конфиг не прочитан);
    `quarantined` — линк на ключах токена сопряжения (с него пускается только канал); `transit` — через линк идёт
    VPN-транзит (у слота чужой линии — нет: линк и канал открыты, транзита нет)."""
    link: IfName
    port: Port | None
    gw4: Addr4 | None
    vps4: Addr4 | None
    quarantined: bool
    transit: bool


@dataclass(frozen=True)
class ChannelPorts:
    """Порт канала: нынешний (`None` — слоты не развёрнуты) и прежние, ещё открытые на время смены."""
    port: Port | None
    extra: list[Port]


@dataclass(frozen=True)
class SlotRoute:
    """Что слоты называют маршрутизации о слоте для его таблицы (порт `Policy`); шлюз маршрута для линка не
    «точка-точка» маршрутизация выводит сама."""
    slot: SlotId
    link: IfName


@dataclass(frozen=True)
class KeepBlock:
    """Сохранённый блок настроек шлюза: отпечаток, момент снятия по часам шлюза (не разобрать — момент приёма
    сервером), открытый ключ устройства, от которого он принят."""
    hash: Print
    at: Moment
    device_pub: Annotated[str, Max(64)]


@dataclass(frozen=True)
class JoinRelease:
    """Выпуск для подключаемого шлюза (порт `Releases`): версия, «только из набора» и репозиторий выпусков
    `владелец/имя`, откуда команда подключения берёт установщик (настройка репозитория модуля обновлений; пусто —
    не назван, и команду подключения не собрать — отказ `release`)."""
    version: Version
    kit: bool
    repo: Annotated[str, Max(128)] = ""


@dataclass(frozen=True)
class FeedsHeld:
    """Фиды у слотов: отпечаток (пусто — фидов нет), когда легли, когда удачно сверены с источниками."""
    hash: Annotated[str, Max(64)]
    at: Moment | None
    checked_at: Moment | None


# ── отказы `failed{why}` (общая форма отказа службы хоста — `proto.errors.HostRefusal`) ──
# временные условия (`fleet`, `joining`, `installing`) — `busy{why}`: повтор через секунды имеет смысл, а `failed`
# диспетчер хранит под ключом вызова — повтор тем же ключом получил бы сохранённый отказ
NO_SLOT: Final = "no_slot"                 # такого слота нет
NO_ADMIN: Final = "no_admin"               # профиля администратора ещё нет
LIMIT: Final = "limit"                     # слот не завести; data: {limit: <CanAdd.why>, max: int}
DEVICE: Final = "device"                   # устройство не годится слоту; data: {device: DeviceBad}
NO_DEVICE: Final = "no_device"             # у слота нет годного устройства: VPN-транзиту без аплинка не работать
FLEET: Final = "fleet"                     # `busy`: идёт набор обновлений
JOINING: Final = "joining"                 # `busy`: идёт подключение шлюза командой; data: {slot: SlotId}
JOINED: Final = "joined"                   # код уже принят: сопряжение не отменить
REKEY_ACTIVE: Final = "rekey_active"       # смена ключей уже идёт; data: {slot: SlotId}
LINE: Final = "line"                       # шлюз на другой линии выпусков — сначала обновить; data: {need: Version}
INSTALLING: Final = "installing"           # `busy`: служба хоста отвечает «идёт установка» (`update.state().busy`)
LAN_NEEDED: Final = "lan_needed"           # «за шлюзом — без VPN» требует локальной подсети
LAN_REFUSED: Final = "lan_refused"         # ни одной годной подсети: список прежний; data: {refused: list[LanRefused]}
BOT: Final = "bot"                         # токен не годится; data: {bot: BotBad}
SMB: Final = "smb"                         # «SMB в туннеле» не включить; data: {smb: _lan.SmbBlock}
SWITCH: Final = "switch"                   # трафик со слота не уведён (отказ маршрутизации) — слот на месте
FILTER: Final = "filter"                   # файервол сервера не обновлён — команда без карантина не выдаётся
RELEASE: Final = "release"                 # выпуск для шлюза не назван (метаданные выпусков не прочитаны)
WRITE: Final = "write"                     # файл фидов не записан — прежние фиды остаются; data: {os: SysText}
