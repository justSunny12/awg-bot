"""_ports.py — что основа модуля slots зовёт у своих частей (подпакетов).

Исполнитель договора (`ops.Slots`) — один на модуль: операции основы он исполняет сам, остальные отдаёт части,
которой они принадлежат, вызовом её протокола ниже — с теми же аргументами и тем же ответом, что у операции
договора (`api.Api`: докстроки, отказы, классы времени — там). Сверх операций договора у части — шаги, которые
зовут основа и другие части (снятие слота, пересчёт документа, доставка, такты). Часть получает общий контекст
(`_ctx.Ctx`) и зовёт соседние части только через `ctx.parts.<часть>` по этим же протоколам.

Канал (`ChannelPart`) — хаб слов шлюза: слова сессии он раздаёт частям, которые их назвали (`Words.kinds`: линк,
документ, что шлюз сообщает, сопряжение, смена ключей), и верхним модулям (`needs.Rider`) по семейству вида; сессии
сопряжения — части сопряжения (`Pairing`). Ответ части на слово — слова той же сессии по порядку (`Out`), прочее она
шлёт сама `ctx.parts.channel.send`. Принятый снимок верхним (`Rider.snapshot`) отдаёт часть, принявшая его.

Объявления ядру: такты и долгие задачи всего модуля — у канала (`ChannelPart.jobs`, `tasks`; файл `jobs.py`
канала), шаги старта — у основы (`starts.py`), реакции на правку своих настроек — у документа
(`CfgPart.reacts`).
"""
from __future__ import annotations

from typing import Callable, Mapping, Protocol, Sequence

from awgbot.agent.access.model import DeviceId
from awgbot.agent.channels.telegram.model import BotIdentity
from awgbot.agent.kernel.sched import Job, Task
from awgbot.agent.slots.model import (Bot, BotPut, BotToken, Candidate, Cfg, Channel, ChannelPorts, Code,
                                      Delivery, Drift, FeedsHeld, FeedText, I1, Issued, Join, JoinClosed, JoinId,
                                      JoinKind, JoinVerdict, JoinWait, Keep, KeepBlock, Lan, LanPut, LanText, Link,
                                      LinkFact, LinkState, OldUplink, OwnLists, PeerNets, Peers, Rekey, RekeyStarted,
                                      SlotId, Smb, SmbTunnel)
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.proto.types import Addr4, IfName, Moment, Net4, WgKey

Out = tuple[Kind, Mapping[str, Json]]          # слово той же сессии: вид и тело по словарю провода


class Words(Protocol):
    """Часть, чьи слова возит канал слота (линк, документ, состояние шлюза, сопряжение, смена ключей). Зовётся только
    для пригодного слота в обычной сессии; ответные слова уходят той же сессии сразу и по порядку. На открытии
    сессии первой зовётся часть смены ключей (незавершённая смена фиксируется до любого слова сервера), её слова
    уходят после слов прочих частей; первое слово сервера — `role` (его шлёт канал). Закрыть сессию из своего
    шага (шлюз придёт снова) — `ctx.parts.channel.drop`. `closed` — сессия слота кончилась и новой нет (вытесненная
    новой сессией `closed` не даёт: за ней сразу `opened` новой)."""

    def kinds(self) -> frozenset[str]:
        """Виды слов шлюза, которые разбирает часть (постоянный перечень)."""
        ...

    def opened(self, slot: SlotId, hello: Message) -> Sequence[Out]:
        """Сессия открыта (после записи сессии): что шлюзу сразу."""
        ...

    def word(self, slot: SlotId, msg: Message) -> Sequence[Out]:
        """Слово шлюза вида из `kinds`; тело несёт и `ts` конверта — момент отправки по часам шлюза (справочно)."""
        ...

    def closed(self, slot: SlotId) -> None: ...


class LinkPart(Protocol):
    """Линк (`link/**`): линк слота — согласованное и живое, пинг, факты файерволу, шаги линка."""

    def links(self) -> list[Link]: ...

    def link(self, slot: SlotId) -> Link: ...

    def link_state(self, slot: SlotId) -> LinkState: ...

    def ping(self, slot: SlotId) -> int | None: ...

    def fw_links(self) -> list[LinkFact]: ...

    def drop(self, slot: SlotId, link_if: str, link_port: int, link_cidr: str, first: bool) -> None:
        """Линк уходящего слота (снятие, хвост ухода записи устройства): `first` — линк обвязки (`base_link`):
        остаётся на новых ключах (`link.slot_reset`), прочие снимаются (`link.slot_rollback`). Отказ службы хоста
        или исполнителя — `HostRefused` (`_host.ran_refused`)."""
        ...

    def tidy(self) -> None:
        """Ход такта `slots.links` по линкам: принять линк с конфигом без поднятого интерфейса, переезд юнита
        первого линка, сверка порта живого конфига с согласованным. Отказы гасит сам строкой журнала."""
        ...


class LanPart(Protocol):
    """Локальные сети (`lanmap/**`): локальные сети слотов, адреса в туннеле, связь подсетей, VPN-транзит."""

    def lan(self, slot: SlotId) -> Lan: ...

    def lan_space(self) -> Net4 | None: ...

    def lan_twins(self) -> list[Net4]: ...

    def peers(self, slot: SlotId) -> Peers: ...

    def peer_nets(self) -> PeerNets: ...

    def lan_nets(self, slot: SlotId, text: LanText) -> LanPut: ...

    def lan_mode(self, slot: SlotId, on: bool) -> None: ...

    def ensure(self) -> None:
        """Состав слотов сменился (снят, заведён, сменил подсети): таблица адресов в туннеле по образу и таблицы
        слотов (порт `Policy.put`) — сейчас. Отказ службы хоста — `HostRefused`."""
        ...

    def tick(self) -> None:
        """Ход такта `slots.lanmap` (сверка таблицы и таблиц слотов; после перезагрузки хоста — заново)."""
        ...

    def peer_lan_nets(self, slot: SlotId) -> list[Net4]:
        """Подсети соседей в туннеле для слота — в AllowedIPs шлюзовой стороны линка и в документ (у слота с
        VPN-транзитом — префиксы других слотов с транзитом; иначе пусто). Слота нет — `failed{no_slot}`."""
        ...

    def transit(self) -> list[SlotId]:
        """Слоты с VPN-транзитом по порядку `list` — файерволу и документу: пригодные и не в замене (не идёт
        сопряжение с заменой устройства или повторным подключением того же; ключи ещё не зафиксированы — стадии до
        `linked`)."""
        ...


class CfgPart(Protocol):
    """Документ (`cfg/**`): документ конфигурации слота, ответ шлюза, порт канала, расхождение, ожидания на шлюзе."""

    def cfg(self, slot: SlotId) -> Cfg: ...

    def drift(self, slot: SlotId) -> Drift: ...

    def channel_ports(self) -> ChannelPorts: ...

    def old_uplink(self) -> list[OldUplink]: ...

    def settle(self, slot: SlotId | None) -> None:
        """Пересчитать состояние документа слота (`None` — всех пригодных): поколение, отпечаток, причины «не
        собрано». Зовут действия, изменившие вход документа, и такт; чтения его не зовут."""
        ...

    def deliver(self, slot: SlotId | None) -> None:
        """Доставить документ шлюзам на связи (по расхождению отпечатков снимка с желаемым) — сейчас."""
        ...

    def settle_deliver(self, slot: SlotId | None) -> None:
        """`settle`, затем `deliver` одним ходом: желаемое собирается раз (секрет линка — раз на слот)."""

    def deliver_tick(self) -> Moment | None:
        """Ход такта `slots.deliver`: пересчёт и полная сверка доставки, снятие подстановок адреса сервера,
        доказанных при прежнем собственном адресе. Ответ — когда разбудить ещё раз."""
        ...

    def drift_tick(self) -> None:
        """Ход такта `slots.drift`: событие один раз на расхождение, снятие — при возврате."""
        ...

    def snapped(self, slot: SlotId, moved: bool) -> None:
        """Снимок шлюза принят (часть состояния шлюза): сверить документ с ним и доставить — сейчас. `moved` — полный
        снимок или дельта с отпечатками стоящего: на шлюзе что-то сменилось (в том числе руками), и документ того же
        отпечатка можно слать снова."""
        ...

    def words(self) -> Words: ...

    def reacts(self) -> Mapping[str, Callable[[], None]]:
        """Реакции на правку своих ключей настроек (`Built.setting_reacts`; смена порта канала)."""
        ...


class GwPart(Protocol):
    """Состояние шлюза (`snapshot/`, `keep/`, `own/`, `svc/`, `smb/`, `feeds/`): что шлюз
    сообщает и что ему раздают — снимок, копия настроек, свои списки, службы, «SMB в туннеле», фиды, подстановка
    адреса сервера."""

    def smb(self, slot: SlotId) -> Smb: ...

    def smb_tunnel(self) -> SmbTunnel: ...

    def smb_tunnel_put(self, on: bool) -> bool: ...

    def smb_sync(self) -> bool: ...

    def own_lists(self, slot: SlotId) -> OwnLists: ...

    def keep(self, slot: SlotId) -> Keep: ...

    def keep_block(self, slot: SlotId) -> KeepBlock | None: ...

    def keep_device_moved(self, slot: SlotId, old_pub: WgKey, new_pub: WgKey) -> None: ...

    def feeds_put(self, domains: FeedText, nets: list[Net4], checked_at: Moment | None) -> bool: ...

    def feeds(self) -> FeedsHeld: ...

    def srv_ep(self, slot: SlotId) -> Addr4 | None:
        """Адрес, по которому шлюз слота доказанно достучался до сервера (подстановка действует)."""
        ...

    def srv_ep_reset(self) -> int:
        """Собственный адрес сервера правили: подстановки, доказанные при прежнем, — прочь у всех слотов одной
        записью (такт `slots.deliver`). Ответ — сколько снято."""
        ...

    def resend(self, slot: SlotId) -> None:
        """Шлюз сменил то, что принимает (применил `env` документа: VPN-транзит мог включиться): фиды и канон своих
        списков, ушедшие этой сессией, уходят снова — сейчас (часть документа, раз на отпечаток документа)."""
        ...

    def lists(self, slot: SlotId) -> Delivery:
        """Доставка фидов локальной сети шлюзу слота и его ответ (части локальных сетей: `Lan.lists`)."""
        ...

    def removed(self, slot: SlotId, last: bool) -> None:
        """Слот снят (после коммита): его службы — из записей резолвера администратора; снят последний —
        «SMB в туннеле» выключается молча. Отказы гасит сам."""
        ...

    def smb_tick(self) -> None:
        """Ход такта `slots.smb`."""
        ...

    def deliver(self, slot: SlotId | None) -> None:
        """Досверить доставки живым сессиям (`None` — всем): фиды, записи служб соседей, свои списки — по
        расхождению с тем, что шлюз уже подтвердил; по сети уходит только разошедшееся. Зовёт канал каждым
        четвёртым тактом живости вслед за доставкой документа (как сверка доставок 4.2.0). Отказы гасит сам."""
        ...

    def words(self) -> Words: ...


class Pairing(Protocol):
    """Сессии сопряжения для канала (часть сопряжения → канал): на каких линках заявок слушать, ключ канала заявки, слова сессии.
    Слова заявке после действия человека (код принят, отказ) часть сопряжения шлёт `ctx.parts.channel.send` —
    канал ведёт их в живую сессию сопряжения слота (вид фазы сопряжения при живой сессии сопряжения — в неё; вид
    обеих фаз без неё — в обычную сессию; вид только фазы сопряжения без неё — никуда, как в 4.2.0: отказ, код и
    секреты заявки обычной сессии не идут). `join_refused` — последнее слово сессии сопряжения: после него канал её закрывает. Сессию
    сопряжения канал открывает, когда подпись первого слова сошлась ключом `key` и в `hello` есть поле `join`;
    ключом слота — это обычная сессия, даже с полями сопряжения (линк уже на постоянных ключах). Первое ответное
    слово сессии — вид с полем `nonce` (`join_eph` либо `join_refused`): нонс сервера кладёт канал. Дальше часть
    получает слова шлюза фазы сопряжения (`link_ack`); `link_done` канал гасит сам, прочее — разрыв."""

    def listen(self) -> list[tuple[SlotId, Net4]]:
        """Заявки, в которых сессия сопряжения возможна, и /30 их линков (сервер слушает свой адрес линка); срок
        заявки здесь не сверяется — приветствию после срока отвечает `opened`."""
        ...

    def barred(self, slot: SlotId, link_if: IfName) -> bool:
        """Обычная сессия слота запрещена: слот в сопряжении (заявка открыта или закрывается; код верный, а сторона
        сервера ещё не на постоянных ключах; записи нет, а на линке штамп сопряжения). Не узнать — запрещена."""
        ...

    def key(self, slot: SlotId) -> tuple[IfName, bytes] | None:
        """Линк заявки и ключ канала сессии сопряжения (из ключей токена); заявки нет — `None`."""
        ...

    def opened(self, slot: SlotId, hello: Message, peer: Addr4) -> Sequence[Out]:
        """Первое слово шлюза формы 5.x линии сервера с полями сопряжения; `peer` — адрес шлюза."""
        ...

    def word(self, slot: SlotId, msg: Message) -> Sequence[Out]: ...

    def closed(self, slot: SlotId) -> None: ...

    def refused(self, slot: SlotId, version: str | None, need: str) -> None:
        """В сессию сопряжения пришёл шлюз другой линии (`version`) или чужой формы (`None`): вариант
        `refused_release` события хода подключения (у чужой формы — раз на заявку); заявка ждёт до срока. `need` —
        выпуск сервера, а если линия шлюза новее — она сама. Канал уже ответил шлюзу (`need_release` либо
        молчание) и закрыл сессию."""
        ...


class JoinPart(Protocol):
    """Сопряжение (`join/**`): подключение шлюза командой, замена устройства, карантин до кода."""

    def joins(self) -> list[Join]: ...

    def join(self, slot: SlotId) -> Join | None: ...

    def join_wait(self, slot: SlotId, join: JoinId) -> JoinWait: ...

    def join_command(self, slot: SlotId, join: JoinId) -> str | None: ...

    def join_peek(self) -> SlotId: ...

    def candidates(self, slot: SlotId | None = None) -> list[Candidate]: ...

    def join_issue(self, kind: JoinKind, slot: SlotId | None, device: DeviceId | None) -> Issued: ...

    def join_code(self, slot: SlotId, join: JoinId, code: Code) -> JoinVerdict: ...

    def join_cancel(self, slot: SlotId, join: JoinId) -> JoinClosed | None: ...

    def bot_hold(self, slot: SlotId, me: Json) -> None:
        """Токен бота шлюза записан к заявке номера (`join_bot_put`, в транзакции и под замком вызывающего):
        отметка — номер и момент — и память о боте токена (`me`: вид `gw_bot_me_N`; `None` — не известно)."""
        ...

    def bot_held(self, slot: SlotId) -> bool:
        """Секрет заявки номера держит сопряжение: заявка номера до кода либо отметка `bot_hold` не старше срока
        заявки. Иначе — хвост (`_tails`), если он не ждёт переноса (`BotPart.carry_due`)."""
        ...

    def bot_unhold(self, slot: SlotId) -> bool:
        """Введён токен слота (`bot_put`, в транзакции и под замком вызывающего): у заявки номера, код по которой не
        принят, и у отметки без заявки — отметка ввода и память о боте прочь (последний ввод побеждает). Ответ —
        секрет заявки больше ничего не значит; код принят — `False`."""
        ...

    def forget(self, slot: SlotId) -> None:
        """Слот снят: живая сессия сопряжения слота — прочь (запись заявки снимает основа ключами слота)."""
        ...

    def linked(self, slot: SlotId) -> None:
        """Смена ключей после верного кода зафиксирована (`hello` новым ключом в обычной сессии; зовёт часть смены
        ключей вне замка переходов): карантин снят, отложенные конфиги замены прочь, таблица слота, файервол и
        документы — сейчас. Заявки в стадии «код принят» нет — ничего."""
        ...

    def tick(self) -> None:
        """Шаг такта `slots.terms`: сроки заявок, повтор возврата линка."""
        ...

    def pairing(self) -> Pairing: ...

    def words(self) -> Words:
        """Слова сопряжения в обычной сессии слота: конец сопряжения (`join_done`, `installed`)."""
        ...


class RekeyPart(Protocol):
    """Смена ключей (`rekey/**`): смена ключей линка каналом, I1 шлюзовой стороне."""

    def rekey_state(self, slot: SlotId) -> Rekey: ...

    def rekey_slots(self) -> list[SlotId]: ...

    def rekey(self, slot: SlotId) -> RekeyStarted: ...

    def rekey_cancel(self, slot: SlotId) -> None: ...

    def abort(self, slot: SlotId) -> None:
        """Слот уходит: новые и отложенные ключи смены — прочь (до шага линка снятия). Отказ — `HostRefused`."""
        ...

    def boot(self) -> None:
        """Шаг старта: зафиксировать незавершённую смену ключей."""
        ...

    def tick(self) -> None:
        """Шаг такта `slots.terms`: сроки смены ключей."""
        ...

    def i1_tick(self) -> None:
        """Шаг такта `slots.terms`: довоз I1 по плану (ждёт, пока идёт установка)."""
        ...

    def commit_due(self) -> None:
        """Такт `slots.rekey_commit` (его просит сама смена ключей через `COMMIT_DELAY_S` после `link_go`):
        сторона сервера — на новые ключи у смен, где `link_go` ушёл, а переключения ещё не было."""
        ...

    def i1(self, slot: SlotId) -> I1:
        """Строка I1 шлюзовой стороны линка слота по плану довоза (`Link.i1`; без службы хоста)."""
        ...

    def words(self) -> Words: ...

    # ── смена ключей после верного кода сопряжения: шлюзу её везёт часть сопряжения ──
    def busy(self, slot: SlotId) -> bool:
        """Смена ключей слота идёт (новые ключи готовы, шлюз спросил человека или сторона сервера переключается).
        Строку слота не сверяет."""
        ...

    def recorded(self, slot: SlotId) -> bool:
        """У слота есть запись смены ключей — любая, и отказ шлюза, который держится строкой карточки."""
        ...

    def committed(self, slot: SlotId) -> bool:
        """Сторона сервера слота уже на новых ключах, а `hello` новым ключом ещё не было."""
        ...

    def join_stage(self, slot: SlotId) -> None:
        """Смена ключей без вопроса после верного кода (`auto = join`): новые ключи рядом с живыми, без проверок
        набора обновлений, сопряжения, чужих смен и установки (слот чужой линии и уже идущая смена слота — отказ,
        как у `rekey`). Отказ — `HostRefused` либо `ApiError` по договору `rekey`."""
        ...

    def join_next(self, slot: SlotId) -> dict[str, Json] | None:
        """Тело `link_next` смены, ждущей шлюза, с конфигом новых ключей открытым текстом (`conf`; часть сопряжения
        запечатывает его ключом сопряжения сама). Смены, ждущей шлюза, нет или шлюзовая сторона новых ключей не
        прочиталась — `None`."""
        ...

    def join_ack(self, slot: SlotId, body: Mapping[str, Json]) -> None:
        """`link_ack` из сессии сопряжения: тот же ход, что в обычной сессии (`link_go` уходит той же сессией), но
        память `link_next`, ушедших обычным сессиям, не трогается."""
        ...


class BotPart(Protocol):
    """Бот (`bot/**`): бот шлюза — токен, кто он."""

    def bot(self, slot: SlotId) -> Bot: ...

    def token_slots(self) -> list[SlotId]: ...

    def bot_put(self, slot: SlotId, token: BotToken, me: BotIdentity | None) -> BotPut: ...

    def join_bot_put(self, slot: SlotId, token: BotToken, me: BotIdentity | None) -> None: ...

    def pushed(self, slot: SlotId) -> str | None:
        """Токен слота, введённый на сервере (отметка «введён» — отпечаток именно этого токена): его везёт шлюзу
        раздел `bot` документа. Токена нет, отметки нет или она о другом токене — `None` (токен из секретов без
        отметки мог устареть); файл секретов не читается — тоже `None`: раздела нет, бот шлюза не трогается."""
        ...

    def code_token(self, slot: SlotId) -> tuple[str, bool]:
        """Токен, который поедет шлюзу после верного кода (читается до того, как код что-либо заведёт, одним чтением
        файла), и токен ли это заявки: токен заявки номера при её отметке ввода, нет — токен слота, нет — пусто.
        Файл секретов не читается — `failed{why: bot, bot: refused}`."""
        ...

    def after_code(self, slot: SlotId, token: str, me: Json) -> None:
        """Верный код сопряжения (в транзакции принятия; `token` — из `code_token`, `me` — память о боте из записи
        заявки): токен есть — отметка «введён», память о боте токена заявки — памятью слота; шлюзу его повезёт
        документ после переноса (`carry`); токена нет — ничего: шлюз ждёт токен."""
        ...

    def carry_due(self, slot: SlotId, token: str) -> bool:
        """Токен заявки номера `token` (прочитан вызывающим под замком переходов) ждёт переноса в секрет слота:
        отметка «введён» — его отпечаток, заявки до кода нет. Файл не читается."""
        ...

    def carry(self, slot: SlotId, token: str = "") -> bool:
        """После коммита кода (и шагом старта, тактом хвостов), под замком переходов: перенос, если он положен, —
        секрет слота := `token` (тот, что вызывающий сверил под этим же замком; пусто — прочесть и сверить),
        секрет заявки прочь. Ответ — перенесено. Отказ файла секретов — строка журнала, повторит такт."""
        ...


class ChannelPart(Protocol):
    """Канал (`channel/**`, `jobs.py`): слушатель канала, сессии, первое слово (линия, чужая форма), слова верхних.

    Порядок открытия обычной сессии (как в 4.2.0): запись сессии и снятие «чужой линии» — одной транзакцией; первым
    шагом — `Words.opened` части смены ключей (её слова откладываются); первое слово сервера — `role` с нонсом; затем
    `Words.opened` частей состояния шлюза, документа, линка, сопряжения; затем отложенные слова смены ключей; затем
    `Rider.opened` верхних. Слушатели сверяют свой состав (адреса линков слотов и заявок) на старте задачи, каждым
    тактом живости, при `drop` и по `relisten`."""

    def channels(self) -> list[Channel]: ...

    def channel(self, slot: SlotId) -> Channel: ...

    def channel_alive(self, slot: SlotId) -> bool: ...

    def seen_at(self, slot: SlotId) -> Moment | None:
        """Когда шлюз слота последний раз был на связи (открытие и закрытие сессии, свежее рукопожатие живой
        сессии); не был или слота нет — `None`. Без проверки строки слота: отметку снимают вместе с ключами слота."""
        ...

    def say(self, slot: SlotId, kind: Kind, body: Mapping[str, Json]) -> bool: ...

    def send(self, slot: SlotId, kind: Kind, body: Mapping[str, Json]) -> bool:
        """Слово сервера живой сессии слота (обычной или сопряжения); `False` — сессии нет или запись не прошла.
        Частям модуля: любое слово сервера по словарю."""
        ...

    def role(self, slot: SlotId | None) -> None:
        """Слово `role` живым сессиям (`None` — всем) — если его тело сменилось."""
        ...

    def drop(self, slot: SlotId, key: bytes | None = None) -> None:
        """Закрыть сессии слота сейчас — обычную, сопряжения и взятую поставщиком чужой формы: слот снят, сменил
        устройство, переход ключей «не сейчас» (шлюз придёт снова). `key` — закрыть только сессии, чья подпись
        сошлась этим ключом канала: линк переключён на новые ключи — закрываются сессии на прежних (обычная или
        сопряжения), а шлюз, успевший прийти новым ключом, не трогается (как в 4.2.0). Можно звать из своего шага
        `Words`/`Pairing`: канал дальше слов этой сессии не шлёт. Состав слушателей сверяется заново (адрес снятого
        слота больше не слушается)."""
        ...

    def relisten(self) -> None:
        """Сверить состав слушателей сейчас, не дожидаясь такта живости: часть сопряжения зовёт, когда линк заявки
        появился или ушёл (выдача команды, отмена, срок, итог) — слушатель на его адресе встаёт или снимается
        сразу. Не ждёт: сверку делает задача слушателя."""
        ...

    def session_key(self, slot: SlotId) -> bytes | None:
        """Ключ канала, которым сошлась подпись приветствия живой обычной сессии слота (`None` — сессии нет):
        смене ключей — отличить приветствие прежним ключом от нового."""
        ...

    def jobs(self) -> tuple[Job, ...]:
        """Такты модуля (`slots.liveness`, `slots.deliver`, `slots.drift`, `slots.lanmap`, `slots.links`,
        `slots.smb`, `slots.rekey_commit`) — ходами частей и основы (`_tails.sweep`)."""
        ...

    def tasks(self) -> tuple[Task, ...]:
        """Долгая задача `slots.channel`."""
        ...


__all__ = ["BotPart", "CfgPart", "ChannelPart", "GwPart", "JoinPart", "LanPart", "LinkPart", "Out", "Pairing",
           "RekeyPart", "Words"]
