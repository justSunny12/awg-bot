"""api.py — договор модуля slots: слоты шлюзов на сервере; порты к модулям выше слотов.

Вход канала (приветствие, снимок, ответы шлюза, сессии сопряжения) операциями не становится: его ведёт
слушатель внутри модуля (долгая задача `slots.channel`). Шлюз формы 5.x другой линии выпусков получает от
слушателя одно слово «нужен выпуск» и закрытую сессию; приветствие чужой формы (подпись сошлась, постоянной
части формы 5.x нет) слушатель закрывает молча, ничем не отвечая, — сначала спросив поставщика `ForeignHello`,
если он привязан. В обоих случаях слот держит линк и канал, а сам становится непригодным (`Slot.usable`,
подробности — `Channel.other`): документ, доставки, смена ключей, слова верхних модулей ему не идут, пока шлюз
не придёт с линией сервера. Действие, меняющее вход документа конфигурации
(подсети, VPN-транзит, токен бота, ключи линка, устройство слота), само пересчитывает состояние документа и
зовёт доставку: чтения ничего не досчитывают и не пишут. Чужие изменения входа документа слоты замечают сами —
такт `slots.deliver` будится коммитом и правкой настроек нижних модулей (`wake`); верхние, у которых вход
документа свой (резерв — разделы, маршрутизация — активный слот, файервол — фильтр входа), зовут
`channel_touch`.

Общее: слота нет — `failed{why: no_slot}`; шаг службы хоста не сделан (занята, недоступна, отказ или срок
исполнителя, у гостевого экземпляра линков нет) — `unavailable{via: "core", op, code, why, detail}`
(`kernel.host.HostRefusal`). Правила операций — пометки `@rule` / `@internal` (`access.model`): операции
администратора — роль `admin`, действия — только из чата бота (`CHAT`, как прежний перечень `BOT_ACTS`);
операции модулей — `@internal`. Класс времени: без пометки — мгновенно (база и память) либо чтение службы
хоста; `time="script"` — шаг линка (до 110 с).

Уход записи устройства слота (исполнение порта `devices.Lifecycle.device_leaving`, в транзакции записи устройства):
запись — половина пары переезда, а вторая остаётся (финал `devices.twin_keep` снимает исходную, отмена `twin_drop` —
двойника), — слот переходит на остающуюся запись пары: шлюз тот же. Пары нет или уходят обе записи — строка и
ключи слота снимаются без шагов службы хоста, а линк и токен бота шлюза («хвост» номера) убирает такт
`slots.links` после коммита; пока хвост не убран, номер новому слоту не выдаётся (`can_add`, `join_peek`). Линк
обвязки (линк первого слота) хвостом не бывает: после снятия слота он остаётся на хосте на новых ключах, и номер
освобождается, как только хвост убран.
"""
from __future__ import annotations

import builtins  # в классе `Api` имя `list` занято операцией: встроенный тип — `builtins.list`
from typing import Annotated, Final, Literal, Mapping, Protocol, Sequence

from awgbot.agent.access.model import ADMINS, CHAT, DeviceId, internal, rule
from awgbot.agent.channels.telegram.model import BotIdentity
from awgbot.agent.slots.model import (Bot, BotChoice, BotPut, BotToken, CanAdd, Candidate, Cfg, Channel,
                                      ChannelPorts, Code, Drift, FeedsHeld, Issued, Join, JoinClosed, JoinId,
                                      JoinKind, JoinRelease, JoinVerdict, JoinWait, Keep, KeepBlock, Label, Lan,
                                      FEED_NETS_MAX, FeedText, LanPut, LanText, Link, LinkFact, LinkState, OldUplink, OwnLists,
                                      PeerNets, Peers, Print, Rekey, RekeyStarted, Removed, Slot, SlotId, SlotRoute,
                                      Smb, SmbTunnel, Version)
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, IfName, Max, Moment, Net4, Port, WgKey


# ── порты к модулям выше слотов (исполнения — классы `serves.py` верхних, привязка `Bind` в сборке) ──
class Traffic(Protocol):
    """Маршрутизация (`routing/serves.py`). `active` — какой слот сейчас несёт трафик (слово `role`);
    `release` — слот уходит (снятие, замена устройства): увести с него трафик и стереть своё; не увела —
    отказ (`ApiError`), слот остаётся. Порт, а не `wake`: итог нужен до снятия линка. `mark` — метка, которой
    размечается трафик условной маршрутизации (`app.routing.fwmark`): слоты сверяют, что она не задевает биты
    меток слотов (`1 << номер`), — иначе пакет к адресу в туннеле ушёл бы не в тот линк. `on` — условная
    маршрутизация включена администратором: пока выключена, о расхождении конфигурации шлюзов слоты молчат."""

    def active(self) -> SlotId | None: ...

    def release(self, slot: SlotId) -> None: ...

    def mark(self) -> int: ...

    def on(self) -> bool: ...


class Policy(Protocol):
    """Маршрутизация: таблица и правило слота (путь зонда через его линк). Идемпотентно. Порт: таблица слота
    ставится вместе с таблицей адресов в туннеле при записи слота и правке подсетей."""

    def put(self, route: SlotRoute) -> None: ...


class Filter(Protocol):
    """Файервол сервера (`firewall/serves.py`; исполнение — `firewall.sync()`, `firewall.enabled()` половины
    `Inbound`). `refresh` — обновить таблицу по нынешним фактам слотов сейчас;
    отказ — `ApiError` (строгость решает зовущий: выдача команды подключения отказ поднимает, прочие места гасят
    строкой журнала). `enabled` — фильтр входа включён (`None` — не узнать): «что мешает SMB в туннеле»."""

    def refresh(self) -> None: ...

    def enabled(self) -> bool | None: ...


class Releases(Protocol):
    """Обновления (`updates/serves.py`): идёт ли набор (сопряжение и смена ключей отказывают); в пути ли команда
    обновления какому-либо шлюзу — в ходе набора или вне его (довоз I1 линку ждёт: смена ключей посреди установки
    шлюза сожгла бы попытку); каким выпуском ставить шлюз командой подключения (`None` — метаданные выпусков не
    прочитаны)."""

    def running(self) -> bool: ...

    def in_flight(self) -> bool: ...

    def for_join(self) -> JoinRelease | None: ...


class Sections(Protocol):
    """Резерв (`reserve/serves.py`): разделы `reserve` и `quorum` документа слота — тело по форме
    `wire/gwchan/doc.py` и его отпечаток; раздела нет (или его тело отказало) — ключа нет. Зовётся только для
    пригодного слота (`Slot.usable`). Хост зонда к серверу резерв берёт из `slots.channel(slot).srv_ep`, есть ли
    у шлюза свой бот — из `slots.channel(slot).bot`."""

    def of(self, slot: SlotId) -> Mapping[str, tuple[Mapping[str, Json], Print]]: ...


class Rider(Protocol):
    """Модуль, чьи слова возит канал слота: `updates` — `upd`, `reserve` — `quorum`, `backups` — `restore`;
    переходный пакет — `u42` (исполнитель есть, только если пакет в сборке; состояние шлюза приходит ему словом
    `u42_state` — первым словом части шлюза после начала сессии, полей в приветствии у семейства нет). Ответные
    слова уходят той же сессии сразу;
    прочие он шлёт сам операцией `slots.say`. `snapshot` — каждый принятый снимок (резерв берёт блоки `rsv`,
    `quo` и поле `srv_ep`: «адрес этого сервера, похоже, сменился» говорит он). Порт, а не `wake`: ответ нужен в
    той же сессии (порядок слов, нонсы). Сессии бывают только со шлюзами линии сервера: шлюз другой линии и
    сторона чужой формы до порта не доходят. Слова семейства без исполнителя пропускаются, как незнакомый вид.
    `closed` — сессия слота кончилась и новой нет (вытесненная второй сессией `closed` не даёт: за ней сразу
    `opened` новой, как в 4.2.0)."""
    family: Literal["upd", "quorum", "restore", "u42"]

    def opened(self, slot: SlotId, version: Version) -> Sequence[tuple[Kind, Mapping[str, Json]]]: ...

    def word(self, slot: SlotId, msg: Message) -> Sequence[tuple[Kind, Mapping[str, Json]]]: ...

    def snapshot(self, slot: SlotId, snap: Snapshot) -> None: ...

    def closed(self, slot: SlotId) -> None: ...


class ForeignSession(Protocol):
    """Соединение со стороной чужой формы, отданное поставщику `ForeignHello` (исполняют слоты). Подпись —
    конвертом GL1 ключом канала слота нонсом шлюза из его первого слова; первое слово сервера несёт нонс сервера
    полем `nonce` (его кладут слоты); номер `seq` ведут слоты в обе стороны (повтор и порча — сессия закрыта).
    Тела слоты не разбирают и словарём не проверяют. Байты сессии идут в счёт канала слота (`link_state`).
    `send` — `False`: сессия кончилась или запись не прошла; тело не словарь или строка длиннее
    `envelope.MAX_LINE` — `ValueError` (ошибка поставщика). `recv` — следующее слово шлюза телом конверта (с `t`,
    `seq`, `ts`); `None` — за `timeout_s` ничего или сессия кончилась (после конца — сразу). `close` —
    идемпотентно. Слоты сами закрывают её при остановке процесса, снятии слота и новой сессии того же слота
    (вторая вытесняет первую)."""
    opened_at: Moment

    def send(self, kind: str, body: Json) -> bool: ...

    def recv(self, timeout_s: float) -> Json | None: ...

    def close(self) -> None: ...


class ForeignHello(Protocol):
    """Поставщик приветствий чужой формы (один или ни одного; в 5.0.0 — переходный пакет `upgrade42/serves.py`).
    Слоты зовут `take` на каждое приветствие строки слота, у которого подпись сошлась ключом канала слота, а
    постоянной части формы 5.x нет (`kinds.first` → `None`), — после записи состояния «чужая линия» и до
    закрытия: `hello` — тело как есть, `session` — соединение. `True` — поставщик взял соединение и ведёт его
    своей задачей (слоты из сокета больше не читают); `False` — слоты закрывают соединение молча. Отвечает сразу,
    не ожидая шлюза (слушатель ждёт ответа). Сессии сопряжения и приветствия без нонса поставщику не отдаются.
    Поставщика нет — каждое такое приветствие закрывается молча."""

    def take(self, slot: SlotId, hello: Json, session: ForeignSession) -> bool: ...


class ForeignUpdate(Protocol):
    """Поставщик обновления шлюза чужой линии кнопкой карточки (один или ни одного; в 5.0.0 — переходный пакет).
    `can` — можно ли сейчас начать (читается на каждое чтение канала слота: `Channel.other.updatable`); `start` —
    начать, итог поставщик сообщает своими событиями; отказ — `ApiError` поставщика (коды — его договора), слоты
    отдают его как есть. Поставщика нет — у карточки действия нет, `update_start` отказывает."""

    def can(self, slot: SlotId) -> bool: ...

    def start(self, slot: SlotId) -> None: ...


class Api(Protocol):
    # ── слоты ────────────────────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def list(self) -> builtins.list[Slot]:
        """Все слоты: предпочтительный первым, затем по номеру. Слот чужой линии — в перечне с `usable = False`
        (соседи по нему решают, брать ли слот: маршрутизация, кворум, наборы обновлений)."""

    @read
    @rule(ADMINS)
    def get(self, slot: SlotId) -> Slot:
        ...

    @read
    @rule(ADMINS)
    def can_add(self) -> CanAdd:
        """Можно ли завести ещё один слот и каков потолок. Нет линка обвязки (`app.routing.gw_interface` пуст) —
        `not_setup`; строк слотов столько, сколько позволяет `app.routing.gateways_max`, — `max`; дальше — первый
        номер по порядку, не занятый строкой и хвостом (имя линка, порт или /30 у другой строки — номер
        пропускается): выше потолка адресов в туннеле — `max`, без порта или /30 в настройках — `no_port` /
        `no_cidr`."""

    @read
    @internal
    def base_link(self) -> IfName | None:
        """Линк первого слота — линк обвязки маршрутизации (`app.routing.gw_interface`, читается на старте);
        `None` — слоты не развёрнуты: доступ через шлюзы спит целиком (`routing`: `Engine.awake`, самопроверка,
        `traffic.Links.rf_links`)."""

    @read
    @rule(ADMINS)
    def by_device(self, device: DeviceId) -> SlotId | None:
        """Слот устройства (`None` — не назначено); двойник окна переезда находит слот оригинала."""

    @act
    @rule(ADMINS, via=CHAT)
    def prefer(self, slot: SlotId | None) -> None:
        """Предпочтительный слот (берёт трафик при холодном старте); `None` — нет. Только пишет признак: трафик
        перекладывает такт маршрутизации, разбуженный этой записью."""

    @act
    @rule(ADMINS, via=CHAT)
    def label(self, slot: SlotId, label: Label) -> None:
        """Подпись места: пробелы схлопываются, длиннее 20 знаков — режется; пустая, «-» или «—» — снять. Слово
        `role` шлюзу уходит заново."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def remove(self, slot: SlotId) -> Removed:
        """Убрать слот. Сначала трафик со слота уводит маршрутизация (порт `Traffic.release`; отказ —
        `failed{why: switch}`, слот на месте). Затем линк: первого слота (его линк — линк обвязки,
        `base_link`) — остаётся на новых ключах, прочих —
        снимается (служба хоста отказала — `unavailable`, слот на месте); строка, ключи состояния слота, заявка,
        токен бота шлюза — прочь; устройство перестаёт быть шлюзом (`devices.gateway_put(device, False)`)."""

    @act
    @internal
    def device_put(self, slot: SlotId, device: DeviceId) -> None:
        """Слот переезжает на другое устройство того же шлюза (двойник окна переезда профилей стал оригиналом)."""

    # ── линк ─────────────────────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def links(self) -> builtins.list[Link]:
        """Линки всех слотов в порядке `list`; не узнать живое — поля `None`, отказа нет."""

    @read
    @rule(ADMINS)
    def link(self, slot: SlotId) -> Link:
        """Линк слота: согласованное, живое, пинг из памяти, смена ключей, строка I1."""

    @read
    @internal
    def link_state(self, slot: SlotId) -> LinkState:
        """Рукопожатие и счётчики линка за вычетом канала конфигурации — уликам о трафике пользователей. Не
        узнать (`peers.show` отказал, в том числе интерфейса нет в ядре) — `unavailable`, а не нули."""

    @read
    @rule(ADMINS)
    def rekey_state(self, slot: SlotId) -> Rekey:
        """Идёт ли смена ключей линка и на какой стадии (без службы хоста)."""

    @read
    @rule(ADMINS)
    def rekey_slots(self) -> builtins.list[SlotId]:
        """Слоты, которым смену ключей можно предложить каналом: на устройстве, пригодны (`usable`)."""

    @act
    @rule(ADMINS, via=CHAT)
    def ping(self, slot: SlotId) -> int | None:
        """Замерить пинг с сервера до шлюза по линку сейчас, мс (медиана трёх, `link.slot_ping`; `None` — не
        отвечает). Успех помнится сутки, неудача — пять минут. Служба хоста не ответила — `unavailable`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def rekey(self, slot: SlotId) -> RekeyStarted:
        """Выпустить новые ключи линка и предложить их шлюзу; живые не тронуты, пока шлюз не согласится. Шлюз не
        на связи — предложение уйдёт при подключении. Отказы: `rekey_active` (`data.slot`), `line` (шлюз на другой
        линии выпусков, `data.need`), `joining`, `fleet`, `installing` (служба хоста отвечает «идёт установка»:
        `update.state().busy`); ключи не выпущены — `unavailable`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def rekey_cancel(self, slot: SlotId) -> None:
        """Отозвать смену ключей, пока сервер не переключился: новые ключи убираются, шлюзу — отзыв (сразу или
        при подключении). Смены нет — ничего."""

    # ── канал конфигурации ───────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def channels(self) -> builtins.list[Channel]:
        """Каналы всех слотов в порядке `list`; свежесть линка не узнать — `link_fresh` `None`, `online` — по
        сессии."""

    @read
    @rule(ADMINS)
    def channel(self, slot: SlotId) -> Channel:
        """Канал слота: сессия, факты шлюза из снимка, бот шлюза, последний отказ сессии."""

    @read
    @rule(ADMINS)
    def cfg(self, slot: SlotId) -> Cfg:
        """Документ слота: что расходится, ждёт человека, отклонено, не применилось, не собрано. Состояние
        документа пересчитывают действия и такт; чтение не пишет."""

    @read
    @rule(ADMINS)
    def drift(self, slot: SlotId) -> Drift:
        """Расхождение настроек обвязки и адресов устройств администратора между сервером и шлюзом — элементами."""

    @read
    @internal
    def snapshot(self, slot: SlotId) -> Snapshot | None:
        """Последний принятый снимок шлюза (`None` — не было)."""

    @read
    @internal
    def channel_alive(self, slot: SlotId) -> bool:
        """Сессия канала слота открыта."""

    @act
    @internal
    def channel_touch(self, slot: SlotId | None = None) -> None:
        """Вход документа изменился у модуля выше слотов (разделы резерва и кворума, активный слот, фильтр
        входа): пересчитать состояние документа слота (`None` — всех) и доставить шлюзам на связи сейчас — и
        документ, и слово `role`."""

    @act
    @internal
    def say(self, slot: SlotId, kind: Kind, body: Mapping[str, Json]) -> bool:
        """Отправить шлюзу слово семейства верхнего модуля (`upd`, `quorum`, `restore`, `u42`) — по словарю провода.
        `False` — шлюз не на связи (у слота чужой линии сессии нет); очереди нет. Вид не из этих семейств или тело не
        по форме — `invalid`, и раньше вопроса «на связи ли»: слово не по форме отказывает и без сессии."""

    # ── локальные сети за шлюзом ─────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def lan(self, slot: SlotId) -> Lan:
        """Подсети слота, адреса в туннеле, пространство, резолвер шлюза, соседи, доставка фидов."""

    @read
    @rule(ADMINS)
    def lan_space(self) -> Net4 | None:
        """Пространство адресов в туннеле (`None` — выключено целиком: настройка негодна или пересекается с
        подсетями пользователей, линков, служебными адресами)."""

    @read
    @internal
    def lan_twins(self) -> builtins.list[Net4]:
        """Пространство адресов в туннеле целиком (выключено — пусто) — конфигу устройства администратора (порт
        `configs.Lan`): от слотов и подсетей не зависит, выданный конфиг не перевыпускается после их правки."""

    @read
    @rule(ADMINS)
    def peers(self, slot: SlotId) -> Peers:
        """Соседи слота по связи подсетей и почему её нет."""

    @read
    @rule(ADMINS)
    def peer_nets(self) -> PeerNets:
        """Связь подсетей всех слотов с VPN-транзитом."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def lan_nets(self, slot: SlotId, text: LanText) -> LanPut:
        """Локальные подсети за шлюзом, как их прислал человек: годные записываются (весь список слота),
        остальные возвращаются с причиной; таблица адресов в туннеле, таблица слота (порт `Policy.put`) и
        документы слотов обновляются тут же. Убрать все при VPN-транзите — `failed{why: lan_needed}`; ни одной
        годной — `failed{why: lan_refused}` (`data.refused` — первые три отказа; `LanPut.refused` — все); таблица
        не встала — подсети записаны, `Lan.space.table_error` назовёт отказ."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def lan_mode(self, slot: SlotId, on: bool) -> None:
        """VPN-транзит («за шлюзом — без VPN»). Включить без подсети — `failed{why: lan_needed}`; без годного
        устройства слота (запись не читается `devices.get`) — `failed{why: no_device}`."""

    @act
    @internal
    def feeds_put(self, domains: FeedText, nets: Annotated[builtins.list[Net4], Max(FEED_NETS_MAX)],
                  checked_at: Moment | None) -> bool:
        """Фиды локальной сети для шлюзов от маршрутизации (такт `routing.feeds` качает их и сверяет с
        источниками): `domains` — фид доменов (строки `ipset=/…`), `nets` — подсети сервисов, `checked_at` — момент
        удачной полной сверки (`None` — сбор неполный и прежних фидов нет: публикуется, сверка не засчитана). Тот
        же отпечаток — только отметка сверки: шлюзам с VPN-транзитом на связи — `lists_ok`. Другой — файл фидов
        заменяется и уходит шлюзам с VPN-транзитом. Ответ — фиды сменились. Не записались — отказ, прежние
        остаются."""

    @read
    @internal
    def feeds(self) -> FeedsHeld:
        """Какие фиды у слотов: отпечаток (пусто — фидов нет: после восстановления копии поход сразу), когда легли
        и когда удачно сверены — такту `routing.feeds` («неполный сбор при прежних фидах — не публиковать»)."""

    # ── службы, свои списки, копия настроек ──────────────────────────────────
    @read
    @rule(ADMINS)
    def smb(self, slot: SlotId) -> Smb:
        """Службы слота числами, доставка розданного ему, видны ли свои устройствам администратора."""

    @read
    @rule(ADMINS)
    def smb_tunnel(self) -> SmbTunnel:
        """«SMB в туннеле»: тумблер и что мешает его включить (состояние резолвера администратора — у
        `resolver`; не узнать — `unavailable`)."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def smb_tunnel_put(self, on: bool) -> bool:
        """«SMB в туннеле»: имена SMB-служб за шлюзами — устройствам администратора. Ответ — записи резолвера
        администратора поставлены (сняты); `False` — тумблер переставлен, а записи не встали. Включить нельзя —
        `failed{why: smb}` (`data.smb`); тумблер не записан — отказ настроек, тумблер и записи прежние."""

    @act(time="script")
    @internal
    def smb_sync(self) -> bool:
        """Свести записи резолвера администратора со службами слотов и тумблером — модулю выше, чей факт
        сменился (фильтр входа). `True` — записи менялись."""

    @read
    @rule(ADMINS)
    def own_lists(self, slot: SlotId) -> OwnLists:
        """Свои списки глазами слота."""

    @read
    @rule(ADMINS)
    def keep(self, slot: SlotId) -> Keep:
        """Копия настроек шлюза в базе сервера и что с ней."""

    @read
    @internal
    def keep_block(self, slot: SlotId) -> KeepBlock | None:
        """Отпечаток и происхождение сохранённого блока настроек шлюза (`None` — блока нет)."""

    @act
    @internal
    def keep_device_moved(self, slot: SlotId, old_pub: WgKey, new_pub: WgKey) -> None:
        """Устройство слота сменило ключ переездом профилей: блок, принятый от прежнего ключа, остаётся блоком
        «той же машины»."""

    # ── сопряжение ───────────────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def joins(self) -> builtins.list[Join]:
        """Все открытые заявки сопряжения — и новых слотов, у которых строки ещё нет."""

    @read
    @rule(ADMINS)
    def join(self, slot: SlotId) -> Join | None:
        ...

    @read
    @rule(ADMINS)
    def join_wait(self, slot: SlotId, join: JoinId) -> JoinWait:
        """Можно ли вводить код к заявке."""

    @read(secret=True)
    @rule(ADMINS)
    def join_command(self, slot: SlotId, join: JoinId) -> str | None:
        """Команда подключения заявки заново — та же, что выдана (`None` — заявки нет или команда не собралась).
        Ответ — секрет (в команде закрытый ключ шлюзовой стороны). Ходит к службе хоста."""

    @read
    @rule(ADMINS)
    def join_peek(self) -> SlotId:
        """Номер слота, который получит следующая команда нового подключения. Отказы: `fleet`, `installing`,
        `limit` (`data.limit`, `data.max`)."""

    @read
    @rule(ADMINS)
    def candidates(self) -> builtins.list[Candidate]:
        """Устройства администратора, выпущенные ботом и не занятые слотами."""

    @act(time="script", secret=True)
    @rule(ADMINS, via=CHAT)
    def join_issue(self, kind: JoinKind, slot: SlotId | None, device: DeviceId | None, bot: BotChoice) -> Issued:
        """Выдать команду подключения шлюза. `new` — новый слот (`slot` — `None`); `replace` — другое устройство
        в слоте; `same` — то же устройство заново. `device` — своё устройство администратора без слота, `None` —
        завести новое. Прежняя заявка слота закрывается (`replaced`). Линк встаёт на ключи токена, файервол
        получает карантин строго (порт `Filter.refresh`): не обновился — линк назад, `failed{why: filter}`.
        `bot` без токена и без `keep` — шлюз без бота. Отказы: `no_admin`, `limit`, `device` (`data.device`),
        `fleet`, `installing` (служба хоста отвечает «идёт установка»), `release`, `filter`; служба хоста —
        `unavailable`. Событие `evt_gateway_join_progress{issued}`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def join_code(self, slot: SlotId, join: JoinId, code: Code) -> JoinVerdict:
        """Код с экрана шлюза. Не совпал — шлюзу «код не совпал»; верный — живой сессии сопряжения секреты и
        новые ключи, строка слота записана, устройство стало шлюзом; три неверных кода и вышедший срок
        закрывают заявку (шлюзу — отказ, линк — назад; не вернулся — `revert.ok = False`, такт повторит). Отказ
        после кода — `failed{why: device}` либо `unavailable`. События `evt_gateway_join_progress`."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def join_cancel(self, slot: SlotId, join: JoinId) -> JoinClosed | None:
        """Отменить сопряжение до принятого кода: шлюзу — отказ, линк — как был до заявки. Заявки нет — `None`;
        код уже принят — `failed{why: joined}`."""

    @act(secret=True)
    @rule(ADMINS, via=CHAT)
    def join_bot_put(self, slot: SlotId, token: BotToken, me: BotIdentity | None = None) -> None:
        """Токен бота шлюза при подключении командой — до кода; строки слота может ещё не быть (номер —
        `join_peek`). `me` — кто бот этого токена по ответу мессенджера (нет ответа — имя придёт со снимком
        шлюза). Токен не годится — `failed{why: bot}` (`data.bot`)."""

    # ── бот шлюза ────────────────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def bot(self, slot: SlotId) -> Bot:
        """Бот шлюза по номеру слота — строки слота может ещё не быть (ввод токена до кода сопряжения)."""

    @read
    @rule(ADMINS)
    def token_slots(self) -> builtins.list[SlotId]:
        """Слоты, которым новый токен бота шлюза довезёт канал (пригодные: `usable`)."""

    @act(secret=True)
    @rule(ADMINS, via=CHAT)
    def bot_put(self, slot: SlotId, token: BotToken, me: BotIdentity | None = None) -> BotPut:
        """Новый токен бота шлюза: уедет разделом документа (сейчас, если шлюз на связи); «без бота» снимается.
        `me` — как у `join_bot_put`; без него бот сверяется по номеру в токене. Токен не по форме, бот сервера,
        бот другого шлюза — `failed{why: bot}` (`data.bot`)."""

    @act
    @rule(ADMINS, via=CHAT)
    def bot_off(self, slot: SlotId) -> bool:
        """Убрать бота шлюза: шлюз остаётся на связи с сервером, администратору пишет письмом. Ответ — шлюз на
        связи (решение уходит сейчас, иначе при подключении; шлюзу чужой линии — когда он придёт с линией
        сервера)."""

    @act
    @rule(ADMINS, via=CHAT)
    def update_start(self, slot: SlotId) -> None:
        """Обновить шлюз слота чужой линии (кнопка карточки): начинает поставщик `ForeignUpdate`. Слот пригоден,
        поставщика нет или он отвечает «нельзя» (`can`) — `failed{why: no_update}`; отказ поставщика — как есть."""

    # ── переезд профилей ─────────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def old_uplink(self) -> builtins.list[OldUplink]:
        """Слоты, чей шлюз ещё не поднимал аплинк нового интерфейса переезда профилей."""

    # ── факты для верхних модулей ────────────────────────────────────────────
    @read
    @internal
    def fw_links(self) -> builtins.list[LinkFact]:
        """Линки слотов и заявок сопряжения (порт, адреса сторон, карантин, транзит) — файерволу. Конфиг линка
        не прочитан — поля `None`, отказа нет."""

    @read
    @internal
    def channel_ports(self) -> ChannelPorts:
        """Порт канала конфигурации: нынешний и прежние, ещё открытые."""

    @read
    @internal
    def channel_port(self) -> Port:
        """Настроенный порт канала конфигурации (`app.routing.link_channel_port`) — всегда, и без своих развёрнутых
        слотов (у `channel_ports` тогда `port = None`): его слушает гостевой экземпляр резерва для шлюзов основы.
        Мгновенная."""

    @read
    @internal
    def trusted_addresses(self) -> builtins.list[Addr4]:
        """Адреса устройств администратора, которым сейчас доверяют шлюзы (по их снимкам): освободившийся
        адрес не отдаётся другому устройству, пока он здесь (исполнение порта `devices.Reserved`)."""


_READS: Final = frozenset({"list", "get", "can_add", "base_link", "by_device", "links", "link", "link_state",
                           "rekey_state", "rekey_slots", "channels", "channel", "cfg", "drift", "snapshot",
                           "channel_alive", "lan", "lan_space", "lan_twins", "peers", "peer_nets", "feeds",
                           "smb", "smb_tunnel", "own_lists", "keep", "keep_block", "joins", "join", "join_wait",
                           "join_command", "join_peek", "candidates", "bot", "token_slots", "old_uplink", "fw_links",
                           "channel_ports", "channel_port", "trusted_addresses"})
_ACTS: Final = frozenset({"prefer", "label", "remove", "device_put", "ping", "rekey", "rekey_cancel", "channel_touch",
                          "say", "lan_nets", "lan_mode", "feeds_put", "smb_tunnel_put", "smb_sync",
                          "keep_device_moved", "join_issue", "join_code", "join_cancel", "join_bot_put", "bot_put",
                          "bot_off", "update_start"})
# модуль есть только в сборке сервера; если резерв включит его в сборку гостевого экземпляра — только чтения
SERVED: Final = {"server": _READS | _ACTS, "guest": _READS}
