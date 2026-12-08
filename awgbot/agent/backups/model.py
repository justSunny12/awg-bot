"""model.py — типы договора модуля backups (роль сервера).

Резервная копия сервера AWG — один шифрованный файл: база, настройки, конфиги интерфейса и
линков, выданные стороны шлюзов, файлы части бота (набор `backup` службы хоста), метка с описью
шлюзов и следы интерфейса — файлом бота `state/ui.json` (содержимое отдаёт бот,
`channels.telegram.ui_export()`; агент его не читает; бота нет — копия без этого файла).
Конфиг, который служба хоста не прочла, — отказ копии с причиной, а не копия без него. Копии ниже
своей линии (`proto.release.LINE`, у 5.0.0 — копии 4.x) не принимаются: разбора прежней формы нет.
Восстановление выпуск сервера не меняет: копию, снятую на выпуске не новее
установленного, восстанавливает установленный код (шаги схемы 5.x доводят её базу); копия с выпуска
новее установленного — отказ (сначала обновиться).
Копия бывает по кнопке, по расписанию раз в месяц и после изменения, которое делает прежнюю копию
негодной (сверка отпечатков в такте `backups.event`).
Присланную копию модуль осматривает и строит план: что вернётся, что останется текущим, что будет
со шлюзами; восстановление идёт вне процесса агента (установщик) и докладывает итог маркером,
который читает шаг старта следующего процесса — итог говорит событием.

Ответы — фактами и кодами; слова для человека рисует тот, кто их показывает. Ключевой фразы и
ключа копий нет ни в одном ответе и ни в одном отказе: фраза только принимается (`phrase_set`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Final, Literal

from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.slots.model import Label, SlotId
from awgbot.common import conflayout
from awgbot.proto.types import Addr4, Hidden, Max, Min, Moment, SysText

Count = Annotated[int, Min(0)]
Name = Annotated[str, Max(64)]                           # имя шлюза, профиля, устройства — как в базе
Version = Annotated[str, Max(24)]                        # выпуск, как его показывают; пусто — неизвестен
Host = Annotated[str, Max(253)]                          # адрес сервера из настроек; пусто — не задан
Text = Annotated[str, Max(40)]                           # момент из метки копии — как записан: файл чужой, формы не обещает
Fingerprint = Annotated[str, Min(12), Max(12)]           # отпечаток присланного файла: начало sha256, hex
CopyName = Annotated[str, Min(1), Max(128)]              # имя файла копии в каталоге копий
FileName = Annotated[str, Max(255)]                      # имя присланного файла, как его назвал человек
Phrase = Annotated[str, Min(1), Hidden()]                # ключевая фраза — только на вход, ни в одном ответе её нет
# присланный файл копии — не больше: как у файла из чата бота сервера и копии через шлюз (предел Bot API на
# скачивание файла ботом); копия больше не пришла бы ни одним из путей, и терминал держится того же
COPY_IN_MAX: Final = 20 * 1024 * 1024
RestoreUnit = Annotated[str, Max(64)]                    # юнит сценария восстановления, как его назвала служба хоста
Month = Annotated[str, Max(7)]                           # «ГГГГ-ММ» месячной копии; пусто — не было или не месячная
MailTo = Annotated[str, Max(254)]                        # ящик, куда ушла копия

PHRASE_MIN: Final = 8                                    # символов во фразе без пробелов по краям

# ── раздел копий ─────────────────────────────────────────────────────────────
# куда уходит копия по расписанию: почта — только при настроенном ящике, иначе чат администратора
Channel = Literal["telegram", "email"]
# строка слота в разделе — только когда есть что сказать: outdated — шлюз другой линии выпуска (у слотов —
# голая карточка): свои настройки в копию он не присылает; waiting — настройки ещё не приходили; offline —
# шлюз не на связи, в копии его настройки на момент `keep_at`
SlotState = Literal["outdated", "waiting", "offline"]
# из-за чего копия сейчас ждёт: join — подключение шлюза командой; rekey — смена ключей линка
BusyKind = Literal["join", "rekey"]


@dataclass(frozen=True)
class SlotRow:
    """Строка слота в разделе копий — только когда есть что сказать. Имя, подпись и «был на
    связи» интерфейс берёт чтениями слотов в той же пачке; здесь — состояние настроек шлюза в
    копии: `keep_at` — от какого момента его настройки в копии (`None` — не было)."""
    slot: SlotId
    state: SlotState
    keep_at: Moment | None


@dataclass(frozen=True)
class Busy:
    """Копия ждёт факта — фиксации или возврата: на диске промежуточные ключи, шлюз может быть
    уже на новых. `slot` — чей линк."""
    kind: BusyKind
    slot: SlotId


@dataclass(frozen=True)
class BackupsState:
    """Раздел копий. `encryption` — ключевая фраза задана (без неё копий нет
    вовсе); `has_slots` — у сервера есть шлюзы (их ключи — в копии);
    `last_month` — «ГГГГ-ММ» последней месячной копии (пусто — ещё не было);
    `busy` — копия сейчас ждёт; `event_at` — момент последнего события, после
    которого нужна свежая копия (`None` — свежая копия не нужна)."""
    encryption: bool
    channel: Channel
    has_slots: bool
    last_month: Month
    slots: list[SlotRow]
    busy: Busy | None
    event_at: Moment | None


# ── снятая копия ─────────────────────────────────────────────────────────────
# событие, после которого нужна свежая копия
EventKind = Literal["rekey", "assign", "replace", "remove", "token", "chport", "host", "keep"]


@dataclass(frozen=True)
class GatewayRef:
    """Шлюз в подписи копии. `live` — слот есть сейчас (снятый называется без
    ссылки на карточку)."""
    slot: SlotId
    name: Name
    label: Label
    live: bool = True


@dataclass(frozen=True)
class Offline:
    """Шлюз не на связи с `seen`; его настройки в копии — на `keep_at`."""
    gateway: GatewayRef
    seen: Moment
    keep_at: Moment


@dataclass(frozen=True)
class EventWhy:
    """Событие, по которому снята копия; `gateway` — `None`, когда событие не о
    шлюзе (адрес сервера, порт канала, пара)."""
    kind: EventKind
    gateway: GatewayRef | None


@dataclass(frozen=True)
class Caption:
    """Из чего строится подпись копии и письма: все шлюзы, кто из них не на
    связи, события, по которым снята копия (пусто — копия не по событию)."""
    gateways: list[GatewayRef]
    offline: list[Offline]
    why: list[EventWhy]


@dataclass(frozen=True)
class Made:
    """Снятая копия: файлы в каталоге копий (`open` отдаёт их по имени); `partial` — снимок
    базы не снялся, в копии базы нет (последняя полная копия в каталоге сохранена). `mailed_to`
    — копия ушла письмом на этот ящик (канал «почта»); `None` — ждёт доставки в чат (файл —
    чтением `open`, доставку закрывает `delivered`); `mail_failed` — письмо не ушло
    (`mail_check` — код причины почты, `notify.mail.model.CheckWhy`), копия ждёт доставки в чат."""
    names: list[CopyName]
    partial: bool
    made_at: Moment
    caption: Caption
    mailed_to: MailTo | None = None
    mail_failed: bool = False
    mail_check: Annotated[str, Max(32)] = ""


# ── осмотр присланной копии и план ───────────────────────────────────────────
# линия базы: same — тот же сервер или его продолжение; clean — копия на чистый сервер;
# unreadable — текущая база не читается; foreign — копия чужого сервера на сервер со своими данными
PlanLine = Literal["same", "clean", "unreadable", "foreign"]
# слот копии против текущего: тот же; ключи линка сменились; другое устройство; устройство в переезде
# профилей; снят после копии; встаёт из копии целиком (пустой сервер); добавлен после копии
SlotCase = Literal["same", "rekeyed", "device", "twin", "removed", "restored", "added"]


@dataclass(frozen=True)
class SlotPlan:
    """Слот в плане: имя, подпись и линк — из копии или текущие."""
    slot: SlotId
    case: SlotCase
    name: Name = ""
    label: Label = ""
    link_if: Annotated[str, Max(15)] = ""


@dataclass(frozen=True)
class RestorePlan:
    """План восстановления — тот же, что исполнит слияние после остановки
    службы. `empty` — слотов нет и ни один не снимался: шлюзовая часть встаёт из
    копии целиком; только у копии другой линии базы (на той же линии журнал снятых слотов
    чистится по сроку, и «слотов нет» значит «все сняли», а не «новый сервер»);
    `replaced_*` — у копии чужого сервера: сколько профилей и устройств пропадёт; `expired_now` — у другой линии: подписки, истёкшие к
    моменту восстановления; `first_slot_back` — база не читается, слот 1 по
    файлам мог быть снят; `version` — выпуск, на котором снята копия (не новее
    установленного: восстанавливает установленный код)."""
    line: PlanLine
    empty: bool
    slots: list[SlotPlan]
    replaced_profiles: Count
    replaced_devices: Count
    expired_now: Count
    host_copy: Host
    host_cur: Host
    first_slot_back: bool
    version: Version
    created_at: Text


@dataclass(frozen=True)
class Inspection:
    """Копия годится: она отложена под отпечатком на час (одна за раз), план —
    для вопроса человеку."""
    fp: Fingerprint
    created_at: Text
    plan: RestorePlan


@dataclass(frozen=True)
class RestoreReady:
    """Можно ли сейчас начинать восстановление отложенной копии — то, что кнопка
    «♻️ Восстановить» проверяет до ответа на нажатие: `running` — восстановление в
    этом процессе уже запущено или готовится; `file` — копия под отпечатком отложена
    и её срок не вышел; `busy` — идёт установка или задание службы хоста
    (спрашивается, только когда копия есть и восстановление не идёт)."""
    running: bool
    file: bool
    busy: bool


# ── итог восстановления ──────────────────────────────────────────────────────
# Форма маркеров итога восстановления (`restore-done.json`, `restore-failed.json` в каталоге данных агента:
# JSON-объект с полями `RestoreReport` / `RestoreFailed`) — договор «установщик ↔ агент» файлами: их пишет
# сценарий восстановления вне процесса агента, читает и убирает шаг старта `backups.restore_done` и говорит
# событиями. Запись `merge.lost` несёт сверх полей `LostDevice` номер профиля `profile_id` (событие итога
# называет профиль ссылкой; записи без номера в событие не попадают). Рядом сценарий оставляет файл следов
# интерфейса восстановленной копии `restore-ui.json` (байты `state/ui.json` копии) — шаг старта отдаёт его
# боту и убирает. В ответы операций эти типы не выходят.

@dataclass(frozen=True)
class LostDevice:
    """Устройство копии, которое не встало: его адрес уже занят."""
    device: Name
    profile: Name
    address: Annotated[str, Max(43)]


@dataclass(frozen=True)
class RestoreMerge:
    """Итог слияния: линия, каждый слот, устройства, которые не встали, подписки, истёкшие к
    моменту восстановления, и `blocked` — адреса закрытых устройств собранной базы (чтение
    `blocks.closed()`): сценарий восстановления ставит на них запрет у службы хоста до подъёма
    интерфейсов — доступа без причины нет ни секунды. `provision` — обвязку доступа через
    шлюзы развернуть: в результате линк обвязки задан, а на этом сервере его не было (новый сервер) — агент
    разворачивает её на старте, прочтя маркер итога. `windows` — интерфейсы окна переезда результата (интерфейсы
    роли `moving` у `peers`): их конфиги из копии сценарий восстановления, как и линки слотов, не называет
    «положенными, но не поднятыми» — окном ведает переезд, а не человек."""
    line: PlanLine
    empty: bool
    created_at: Text
    slots: list[SlotPlan]
    lost: list[LostDevice]
    expired: Count = 0
    blocked: Annotated[list[Addr4], Max(65_536)] = field(default_factory=list)
    provision: bool = False
    windows: list[Annotated[str, Max(15)]] = field(default_factory=list)


@dataclass(frozen=True)
class RestoreReport:
    """Восстановление завершено: `created_at` — момент копии, `merge` — итог слияния."""
    created_at: Text
    merge: RestoreMerge | None


def conf_names() -> tuple[str, ...]:
    """Файлы настроек агента в каталоге частей, которые едут в копию и которые вход слияния кладёт рядом с
    живыми под `.restore-new` (имена `agent/<файл>`): файлы раскладки части агента и файл секретов агента. Один
    перечень у снятия копии и у сценария восстановления (root берёт цели замены отсюда, а не из каталога агента)."""
    from awgbot.agent.kernel.secretfile import PATH_IN_PART      # ядро агента договору не нужно при импорте
    names = [f for f in conflayout.files() if f.startswith("agent/")]
    if PATH_IN_PART not in names:
        names.append(PATH_IN_PART)
    return tuple(dict.fromkeys(names))


# причина отказа восстановления кодом — по месту отказа в сценарии восстановления:
# до остановки службы — busy (хост занят: идёт обновление, фиксация или откат, либо задание службы
# хоста), open (копия не зашифрована), decrypt (не расшифровалась), unpack (не распаковалась), not_backup (нет метки),
# label (метка не прошла сторожа), newer (копия снята на выпуске новее установленного), plan (план не
# построен), awg_dir (каталог конфигов AWG не по форме), stop (служба не остановилась); после остановки — copy_lost (распакованная копия потерялась), merge (слияние), prepare
# (подготовка файлов), blocks (блокировки не наложены), swap (замена файлов); aborted — операция прервана
# без названной причины
RestoreCode = Literal["", "busy", "open", "decrypt", "unpack", "not_backup", "label", "newer", "plan",
                      "awg_dir", "stop", "copy_lost", "merge", "prepare", "blocks", "swap",
                      "aborted"]


@dataclass(frozen=True)
class RestoreFailed:
    """Восстановление, запущенное из чата, не прошло: `code` — причина по месту отказа
    (`RestoreCode`), `detail` — текст системы сценария восстановления (показывается отдельной
    обрезанной строкой; решений по нему нет); `version` — выпуск, на котором снята копия (у `newer` — новее
    установленного; пусто — не прочитан); `installed` — что работает (пусто — неизвестно)."""
    code: RestoreCode
    detail: SysText
    version: Version
    installed: Version


# ── причины отказа `failed` (`data.why`) ─────────────────────────────────────
NO_PHRASE: Final = "no_phrase"                           # ключевая фраза не задана: копий нет
SHORT: Final = "short"                                   # фраза короче PHRASE_MIN
NO_FILE: Final = "no_file"                               # файла нет, срок отложенного вышел или имя не копии
# служба хоста не отдала файлы копии / не приняла запуск восстановления: `data.op`, `data.code`, `data.host_why`,
# `data.detail`, `data.path` — поля `proto.errors.HostRefusal` (его `why` — под именем `host_why`: ключ `why` занят
# кодом самого отказа; конфиг не прочитан при выгрузке — `host_why: read`, `path` — какой: копия не снимается без
# него)
HOST: Final = "host"
LAUNCH: Final = "launch"
# осмотр копии
# файл не зашифрован как копия: нет заголовка шифрованной копии или режим в нём не тот (открытый архив, мусор,
# пустой файл)
OPEN: Final = "open"
NOT_BACKUP: Final = "not_backup"                         # расшифрован своей фразой, а внутри не копия сервера AWG
WRONG_PHRASE: Final = "wrong_phrase"                     # фраза не подходит
# снята ниже своей линии `proto.release.LINE` (у 5.0.0 — копии 4.x не принимаются; `data.version` — выпуск
# копии, пусто — не назван)
TOO_OLD: Final = "too_old"
# снята на выпуске новее установленного (`data.version` — выпуск копии, `data.installed` — установленный):
# восстановление выпуск не меняет — сначала обновиться до него
NEWER: Final = "newer"
COPY_GENERATION: Final = "copy_generation"               # снята на другом поколении AmneziaWG
OTHER_ADMIN: Final = "other_admin"                       # копия другого администратора: из чата — нельзя
BUILD_COPY: Final = "build_copy"                         # снята промежуточной сборкой
SCHEMA_NEWER: Final = "schema_newer"                     # база копии новее кода
DB_UNREADABLE: Final = "db_unreadable"                   # база в копии не читается
TOO_BIG: Final = "too_big"                               # файл больше `COPY_IN_MAX`: не читается дальше предела
# файл — копия, которую модуль сам приготовил к восстановлению (под одноразовым ключом), а не резервная копия
PREPARED: Final = "prepared"

# ── причины отказа `busy` (`data.why`): временное, повтор тем же вызовом ──────────
# копия кнопкой — `BusyKind` (`join | rekey`, `data.slot` — чей линк); восстановление — `RUNNING`, хост занят —
# `update | job` (`_restore.UPDATE`, `_restore.JOB`)
RUNNING: Final = "running"                               # восстановление уже идёт — повтор после конца

# ── настройки ────────────────────────────────────────────────────────────────
# канал — своя проверка владельца: значение из `Channel`, «почта» — только при настроенном ящике
_SCH: Final = "agent/schedule.yaml"
ENABLED: Final = Setting("app.scheduler.backup_enabled", True, Limits("bool"), _SCH, settable=True)
CHANNEL: Final = Setting("app.scheduler.backup_channel", "telegram", Limits("custom", choices=("telegram", "email")),
                         _SCH, settable=True)
DAY: Final = Setting("app.scheduler.backup_day", 1, Limits("int", 1, 28), _SCH, settable=True)
HOUR: Final = Setting("app.scheduler.backup_hour", 12, Limits("int", 0, 23), _SCH, settable=True)
SETTINGS: Final = (ENABLED, CHANNEL, DAY, HOUR)
