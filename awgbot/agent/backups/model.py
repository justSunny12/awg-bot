"""model.py — типы договора модуля backups (роль сервера).

Резервная копия сервера AWG — один шифрованный файл: база, настройки, конфиги
интерфейса и линков, выданные стороны шлюзов и метка с описью шлюзов. Копия
бывает по кнопке, по расписанию раз в месяц и после события, которое делает
прежнюю копию негодной (смена ключей линка, замена устройства шлюза и т. п.).
Присланную копию модуль осматривает и строит план: что вернётся, что останется
текущим, что будет со шлюзами; восстановление идёт вне процесса агента и
докладывает итог маркером, который читает следующий старт.

Ответы — фактами и кодовыми словами; слова для человека рисует тот, кто их
показывает. Ключевой фразы и ключа копий нет ни в одном ответе: фраза только
принимается (`phrase_set`).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.slots.model import Label, SlotId
from awgbot.proto.types import Max, Min, Moment

Count = Annotated[int, Min(0)]
Name = Annotated[str, Max(64)]                           # имя шлюза, профиля, устройства — как в базе
Version = Annotated[str, Max(24)]                        # выпуск, как его показывают; пусто — неизвестен
Host = Annotated[str, Max(253)]                          # адрес сервера из настроек; пусто — не задан
Text = Annotated[str, Max(40)]                           # момент из метки копии — как записан: файл чужой, формы не обещает
Fingerprint = Annotated[str, Min(12), Max(12)]           # отпечаток присланного файла: начало sha256, hex
CopyName = Annotated[str, Min(1), Max(128)]              # имя файла копии в каталоге копий
FileName = Annotated[str, Max(255)]                      # имя присланного файла, как его назвал человек
DbPath = Annotated[str, Min(1), Max(4096)]               # путь к файлу базы SQLite
Detail = Annotated[str, Max(1000)]                       # ответ внешнего исполнителя как есть
Phrase = Annotated[str, Min(1)]                          # ключевая фраза — только на вход, ни в одном ответе её нет
Month = Annotated[str, Max(7)]                           # «ГГГГ-ММ» месячной копии; пусто — не было или не месячная

PHRASE_MIN: Final = 8                                    # символов во фразе без пробелов по краям

# ── раздел копий ─────────────────────────────────────────────────────────────
# куда уходит копия по расписанию: почта — только при настроенном ящике, иначе чат администратора
Channel = Literal["telegram", "email"]
# строка слота в разделе — только когда есть что сказать: outdated — шлюз не умеет присылать свои
# настройки в копию (старый выпуск); waiting — настройки ещё не приходили; offline — шлюз не на связи,
# в копии его настройки на момент `keep_at`
SlotState = Literal["outdated", "waiting", "offline"]
# из-за чего копия сейчас ждёт: join — подключение шлюза командой; rekey — смена ключей линка;
# pair — приглашение пары серверов (ключ стороны принявшего ещё в базе)
BusyKind = Literal["join", "rekey", "pair"]


@dataclass(frozen=True)
class SlotRow:
    """Строка слота в разделе копий. `seen` — когда шлюз последний раз был на
    связи, `keep_at` — от какого момента его настройки в копии (`None` — не было)."""
    slot: SlotId
    name: Name
    label: Label
    state: SlotState
    seen: Moment | None
    keep_at: Moment | None


@dataclass(frozen=True)
class Busy:
    """Копия ждёт факта — фиксации или возврата: на диске промежуточные ключи,
    шлюз может быть уже на новых. `slot` — `None` у приглашения пары."""
    kind: BusyKind
    slot: SlotId | None
    name: Name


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
EventKind = Literal["rekey", "assign", "replace", "remove", "token", "chport", "host", "reserve", "keep"]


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
    """Снятая копия: файлы в каталоге копий (`open` отдаёт их по имени);
    `partial` — снимок базы не снялся, в копии базы нет (последняя полная копия
    в каталоге сохранена)."""
    names: list[CopyName]
    partial: bool
    made_at: Moment
    caption: Caption


# made — копия снята и ждёт доставки в чат администратора (`mail_failed` — почтой не ушла), доставку
# закрывает `copy_delivered`; mailed — копия снята и ушла почтой (всё закрыто); missed — месячная
# копия не снята: ключевая фраза не задана; busy — месячная копия ждёт конца подключения или смены
# ключей (повтор через минуты)
CopyFactKind = Literal["made", "mailed", "missed", "busy"]
MarkAt = Annotated[str, Min(1), Max(40)]                 # момент отметки события — как записан: им её и закрывают


@dataclass(frozen=True)
class CopyFact:
    """Что такт копий сделал. `copy` — у `made` и `mailed`; `busy` — у `busy`;
    `month` — месяц месячной копии (у `made`, `mailed`, `missed`; у копии по
    событию пусто); `event_at` — отметка события, по которой снята копия по
    событию (её возвращают в `copy_delivered`); у `missed`: `told` — о пропуске
    этого месяца уже сказано (сказать снова не нужно), `has_slots` — в копии
    были бы ключи линков шлюзов, а не только ключи устройств."""
    kind: CopyFactKind
    copy: Made | None = None
    busy: Busy | None = None
    mail_failed: bool = False
    has_slots: bool = False
    month: Month = ""
    event_at: MarkAt | None = None
    told: bool = False


# ── осмотр присланной копии и план ───────────────────────────────────────────
# линия базы: same — тот же сервер или его продолжение; clean — копия на чистый сервер;
# unreadable — текущая база не читается; foreign — копия чужого сервера на сервер со своими данными
PlanLine = Literal["same", "clean", "unreadable", "foreign"]
# слот копии против текущего: тот же; ключи линка сменились; другое устройство; устройство в переезде
# профилей; снят после копии; встаёт из копии целиком (пустой сервер); добавлен после копии
SlotCase = Literal["same", "rekeyed", "device", "twin", "removed", "restored", "added"]
ReleaseKind = Literal["same", "up", "down"]              # выпуск копии против установленного


@dataclass(frozen=True)
class SlotPlan:
    """Слот в плане: имя, подпись и линк — из копии или текущие."""
    slot: SlotId
    case: SlotCase
    name: Name = ""
    label: Label = ""
    link_if: Annotated[str, Max(15)] = ""


@dataclass(frozen=True)
class ReleaseStep:
    """Переход на выпуск копии: `kind` — `same`, перехода нет; `installed` — что
    работает сейчас; `withdrawn` — выпуск копии помечен снятым (причина
    издателя; пусто — не снят)."""
    kind: ReleaseKind
    tag: Annotated[str, Max(32)]
    version: Version
    installed: Version
    digest: Annotated[str, Max(80)]
    withdrawn: Annotated[str, Max(500)] = ""


@dataclass(frozen=True)
class RestorePlan:
    """План восстановления — тот же, что исполнит слияние после остановки
    службы. `empty` — слотов нет и ни один не снимался: шлюзовая часть встаёт из
    копии целиком; `replaced_*` — у копии чужого сервера: сколько профилей и
    устройств пропадёт; `expired_now` — у другой линии: подписки, истёкшие к
    моменту восстановления; `first_slot_back` — база не читается, слот 1 по
    файлам мог быть снят; `release` — переход на выпуск копии (`None` — не
    считался)."""
    line: PlanLine
    empty: bool
    slots: list[SlotPlan]
    replaced_profiles: Count
    replaced_devices: Count
    expired_now: Count
    host_copy: Host
    host_cur: Host
    first_slot_back: bool
    created_at: Text
    release: ReleaseStep | None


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
    и её срок не вышел; `install_busy` — идёт обновление, фиксация или откат
    (спрашивается, только когда копия есть и восстановление не идёт)."""
    running: bool
    file: bool
    install_busy: bool


@dataclass(frozen=True)
class Prepared:
    """Копия и план — на месте, откуда их возьмёт восстановление; выпуск копии
    скачан, если нужен переход."""
    created_at: Text
    release: ReleaseStep | None


# ── итог восстановления ──────────────────────────────────────────────────────

@dataclass(frozen=True)
class LostDevice:
    """Устройство копии, которое не встало: его адрес уже занят."""
    device: Name
    profile: Name
    address: Annotated[str, Max(43)]


@dataclass(frozen=True)
class RestoreMerge:
    """Итог слияния: линия, каждый слот, устройства, которые не встали,
    подписки, истёкшие к моменту восстановления."""
    line: PlanLine
    empty: bool
    created_at: Text
    slots: list[SlotPlan]
    lost: list[LostDevice]
    expired: Count = 0


@dataclass(frozen=True)
class RestoreReport:
    """Восстановление завершено. `version` — шло с переходом на выпуск копии
    (пусто — та же версия); `source` — имя файла копии."""
    created_at: Text
    source: FileName
    version: Version
    merge: RestoreMerge | None


@dataclass(frozen=True)
class RestoreFailed:
    """Восстановление, запущенное из чата, не прошло. `detail` — причина словами
    сценария восстановления; `release` — выпуск копии, на который не перешли
    (пусто — перехода не было); `installed` — что работает (пусто — неизвестно)."""
    detail: Detail
    release: Version
    installed: Version


# причина отказа восстановления кодом — по месту отказа в сценарии восстановления:
# до остановки службы — install_busy (идёт обновление, фиксация или откат), open (копия не
# зашифрована), decrypt (не расшифровалась), unpack (не распаковалась), not_backup (нет метки),
# label (метка не прошла сторожа), step_failed (база копии 4.x не прошла шаг схемы), release (выпуск
# копии не проверен), release_signature (подпись выпуска), release_archive (архив выпуска не тот),
# release_floor (выпуск ставится только с минимума), release_schema (выпуск не прочтёт базу), plan
# (план не построен), kernel (ядро AmneziaWG выпуска не собралось), awg_dir (каталог конфигов AWG не по
# форме), reserve_busy (сервер занят парой: свои пользователи у второго сервера, его — здесь или ждём
# правки журнала), stop (служба не остановилась); после остановки — release_script (скрипт выпуска не
# запустился), release_env (окружение выпуска не собралось), code_swap (код выпуска не лёг), copy_lost
# (распакованная копия потерялась), merge (слияние), prepare (подготовка файлов), blocks (блокировки не
# наложены), swap (замена файлов); aborted — операция прервана без названной причины
RestoreCode = Literal["", "install_busy", "open", "decrypt", "unpack", "not_backup", "label", "step_failed",
                      "release", "release_signature", "release_archive", "release_floor", "release_schema",
                      "plan", "kernel", "awg_dir", "reserve_busy", "stop", "release_script", "release_env",
                      "code_swap", "copy_lost", "merge", "prepare", "blocks", "swap", "aborted"]


@dataclass(frozen=True)
class RestoreDone:
    """Что оставило восстановление к этому старту: отказ и/или итог. `code` —
    причина отказа кодом (слова — в `failed.detail`); пусто — отказа нет или
    его оставил сценарий без кода (прежнего вида)."""
    failed: RestoreFailed | None
    done: RestoreReport | None
    code: RestoreCode = ""


# back — шлюз вышел на связь после восстановления; not_back — не вышел за срок ожидания
WaitKind = Literal["back", "not_back"]


@dataclass(frozen=True)
class WaitFact:
    """Шлюз после восстановления. `empty` — восстанавливался пустой сервер (путь —
    подключить шлюз заново), иначе связь с ним не менялась; `link_if` — его линк;
    `bot` — имя бота шлюза для ссылки на его чат (пусто — неизвестно); `no_bot` —
    у шлюза своего бота нет вовсе (вопросы шлюза решаются на нём самом), а не
    «бот неизвестен»."""
    kind: WaitKind
    gateway: GatewayRef
    empty: bool = False
    link_if: Annotated[str, Max(15)] = ""
    bot: Annotated[str, Max(64)] = ""
    no_bot: bool = False


# ── слияние возврата с резерва ───────────────────────────────────────────────
Table = Annotated[str, Min(1), Max(64)]
PerTable = Annotated[dict[str, Count], Max(64)]          # таблица → строк
LostKind = Literal["conflict", "orphan"]                  # уступила строке резерва / родителя в основе нет


@dataclass(frozen=True)
class MergeMark:
    """Ключ и значение состояния, которые ложатся той же транзакцией, что
    слияние: отметка «эпизод слит» не отстаёт от его записи."""
    key: Annotated[str, Min(1), Max(64)]
    value: Annotated[str, Max(64)]


@dataclass(frozen=True)
class LostRow:
    """Строка основы, не вставшая при слиянии. `conflict` — уступила строке
    резерва по `column` (`value` — значение, как его записала база); `orphan` —
    строка резерва, чьего родителя в основе нет. `owner` — имя профиля: у сироты —
    из реплики, у уступившего устройства — из основы; пусто — не известно."""
    kind: LostKind
    table: Table
    id: Count
    name: Name
    column: Annotated[str, Max(64)] = ""
    value: Annotated[str, Max(256)] = ""
    owner: Name = ""


@dataclass(frozen=True)
class MergeReport:
    """Итог трёхстороннего слияния: сколько строк вставлено, удалено, обновлено,
    перенесено под новый номер и дописано по таблицам; не вставшие строки основы;
    у скольких устройств дельта прошлого месяца ушла в архив."""
    inserted: PerTable
    deleted: PerTable
    updated: PerTable
    remapped: PerTable
    appended: PerTable
    lost: list[LostRow]
    month_archived: Count


# Причины отказа `failed` (`data.why`)
GUEST: Final = "guest"                                   # гостевой экземпляр: действие над хостом недоступно
AWAY: Final = "reserve_away"                             # пользователи у второго сервера пары (`data.peer`)
HOSTING: Final = "reserve_hosting"                       # у сервера пользователи второго (`data.peer`)
# ждём правки журнала (`data.peer`): `data.wait` — tail (мои правки ещё переносятся ко второму серверу) или
# journal (жду его журнал после потери связи)
WAITING: Final = "reserve_waiting"
NO_PHRASE: Final = "no_phrase"                           # ключевая фраза не задана: копий нет
SHORT: Final = "short"                                   # фраза короче PHRASE_MIN
NO_FILE: Final = "no_file"                               # файла нет, срок отложенного вышел или имя не копии
RUNNING: Final = "running"                               # восстановление уже запущено
INSTALL_BUSY: Final = "install_busy"                     # идёт обновление, фиксация или откат
LAUNCH: Final = "launch"                                 # восстановление не запустилось (`data.detail`)
MAIL: Final = "mail"                                     # копия письмом не ушла (`data.detail` — отказ почты словами)
# осмотр копии
OPEN: Final = "open"                                     # копия не зашифрована
NOT_BACKUP: Final = "not_backup"                         # не копия сервера AWG
RANDOM_KEY: Final = "random_key"                         # копия прежних выпусков на случайном ключе
WRONG_PHRASE: Final = "wrong_phrase"                     # фраза не подходит
GW_COPY: Final = "gw_copy"                               # копия шлюза прежних выпусков
# снята ниже версии совместимости (`data.version`; пусто — не названа); `data.floor` — граница, по которой
# отказано, когда это не линия совместимости (копия 4.x ниже нижней границы копий)
TOO_OLD: Final = "too_old"
COPY_GENERATION: Final = "copy_generation"               # снята на другом поколении AmneziaWG
OTHER_ADMIN: Final = "other_admin"                       # копия другого администратора: из чата — нельзя
BUILD_COPY: Final = "build_copy"                         # снята промежуточной сборкой
SCHEMA_NEWER: Final = "schema_newer"                     # база копии новее кода
SCHEMA_OLDER: Final = "schema_older"                     # база копии старше кода: нужен её выпуск
DB_UNREADABLE: Final = "db_unreadable"                   # база в копии не читается
# база копии 4.x не прошла шаг схемы: `data.cause` — код причины ядра (`state_unowned`, `step_failed`, …),
# у ключей состояния без владельца — `data.keys` (первые двадцать)
STEP_FAILED: Final = "step_failed"
# переход на выпуск копии (`data.version` — выпуск копии)
NOT_RELEASE: Final = "not_release"                       # копия снята не выпуском (нет digest)
GITHUB_DOWN: Final = "github_down"                       # выпуски на GitHub не прочитаны
NO_RELEASE: Final = "no_release"                         # такого выпуска нет
OTHER_DIGEST: Final = "other_digest"                     # выпуск есть, архив другой
META_BAD: Final = "meta_bad"                             # метаданные выпуска не годятся
OTHER_GENERATION: Final = "other_generation"             # выпуск другого поколения AmneziaWG (`data.generation`, `data.here`)
UP_REQUIRES: Final = "up_requires"                       # выпуск ставится только с минимума (`data.requires`)
FETCH_FAILED: Final = "fetch_failed"                     # выпуск не скачался
# слияние возврата
PEER_FORMER: Final = "peer_former"                       # снимок или реплика прежней раскладки
UNRULED: Final = "unruled"                               # колонки без правила слияния (`data.table`)
ORPHANS: Final = "orphans"                               # слияние оставило строки без родителя (`data.tables`) — откат
