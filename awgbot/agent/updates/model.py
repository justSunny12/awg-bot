"""model.py — типы договора модуля updates.

Обновления — своя установка (цель, проверка выпусков на GitHub, уведомление один раз на версию,
итог после перезапуска, сторож обновления) и набор: одна кнопка обновляет шлюзы по одному
(резервные, последним активный), затем сервер AWG, с откатом всего набора; шлюзы ниже
сервера ведёт такой же ход — к версии сервера. Обновление идёт только вперёд: выпуск старше установленного —
отказ (`older`); назад — только откат по снимку (`awg-bot rollback`, сторож). Набор ведёт ход только
внутри своей линии (`proto.release.LINE`): внутри линии выпуски ролей совместимы по определению,
выпуск сверяется только с линией и с установленным (не старше). Ответы —
фактами и кодами; слова для человека рисует тот, кто их показывает (`render/updates.py`). Номеров
сообщений модуль не хранит: обновляемое сообщение хода — ключ `live` события, отметка — у бота.

Тексты, которые приходят извне, идут как есть и только там, где это сказано: тело выпуска (список
изменений с GitHub), причина снятия выпуска из его заголовка, текст системы шлюза о неудаче
(`SysText`). Почему не прочитаны метаданные выпуска — кодом (`MetaBad`).

Слова канала шлюза семейства `upd` (`upd`, `upd_commit`, `upd_revert`, `upd_ack`) и их тела —
словарь провода `agent/wire/gwchan` (владелец — `slots`); форма у линии одна. Шлюз другой
линии выпуска (у слотов — «голая карточка», `Slot.usable` ложь) в наборе не участвует. Восстановление
резервной копии выпуск не меняет (копию восстанавливает установленный код):
перехода на выпуск копии у модуля нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Max, Min, Moment, SysText
from awgbot.proto.types import Count

Tag = Annotated[str, Max(32)]                            # тег выпуска или версия, как записаны («v4.2.0»); пусто — нет;
                                                         # предел свой, не `Version`: тег GitHub с «v» и шире показа
Changes = Annotated[str, Max(125_000)]                   # тело выпуска на GitHub (его предел — 125 000 знаков)
Sha256 = Annotated[str, Min(64), Max(64)]                # sha256 строчными hex
Digest = Annotated[str, Max(71)]                         # «sha256:<hex>» как в метке и в команде шлюзу; пусто — нет
Url = Annotated[str, Max(2048)]
RunId = Annotated[str, Max(16)]                          # номер хода набора или команды шлюзу
GuardMinutes = Annotated[int, Min(2), Max(60)]           # окно сторожа обновления
# кто подтвердил жизнь нового процесса: telegram — первый ответ Telegram интерфейсу; channel — первое подписанное
# слово сервера (шлюз); agent — служба агента поднялась и открыла сокет, а адаптера Telegram у установки нет
# (сервер «настроить позже»: ждать ответа Telegram не от кого)
AliveBy = Literal["telegram", "channel", "agent"]
JobName = Annotated[str, Max(16)]                        # вид задания службы хоста (`core.job.model.JobKind`)


# ── выпуск ───────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Target:
    """Выпуск, на который можно обновиться: тег и список изменений."""
    tag: Tag
    body: Changes


@dataclass(frozen=True)
class ReleaseRef:
    """Выпуск для установки: где лежат архив и подпись, чем сверить архив, какое поколение
    AmneziaWG он несёт (0 — не объявлено). `not_target` — снят или предварительный: ступенью вверх не служит."""
    tag: Tag
    asset_url: Url | None
    sha256: Sha256 | None
    sig_url: Url | None
    generation: Count
    not_target: bool = False


# ── своя установка ───────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Blocked:
    """Обновиться на `tag` сейчас нельзя: идёт переезд профилей на поколение `generation`, а
    выпуск несёт ядро поколения `release_generation`."""
    why: Literal["migration_generation"]
    tag: Tag
    generation: Count
    release_generation: Count


# почему не прочитаны метаданные выпуска. Ассет: нет digest, нет адреса, больше предела, sha256 не совпал. Разбор:
# не JSON, не объект, неизвестная схема, нет версии или она не совпала с тегом, нет поколения ядра, нет линии
# совместимости, нет минимума.
MetaBad = Literal["no_digest", "no_url", "too_big", "digest_mismatch", "not_json", "not_object", "schema",
                  "no_version", "version_mismatch", "no_generation", "no_line", "no_requires"]


@dataclass(frozen=True)
class Skipped:
    """Выпуск новее установленного, который не рассматривается: метаданных нет (`no_meta`) или
    они не прочитаны (`meta_bad`, `detail` — код причины)."""
    tag: Tag
    why: Literal["no_meta", "meta_bad"]
    detail: Literal[MetaBad, ""] = ""


@dataclass(frozen=True)
class UpdatesState:
    """Что модуль знает сам; службу хоста не зовёт (цель кнопки и почему на неё не встать — `Plan`:
    им нужно поколение ядра при идущем переезде). `available` — последняя найденная версия новее
    установленной (пусто — обновляться не на что или ещё не проверяли); `checked` — когда последний
    раз ходили на GitHub (`None` — эта версия ещё не ходила)."""
    available: Tag
    muted: bool
    checked: Moment | None
    skipped: list[Skipped]


@dataclass(frozen=True)
class Checked:
    """Итог проверки на GitHub: цель (`None` — обновлять не на что) и не ответил ли GitHub (тогда
    прежняя цель не стирается)."""
    target: Target | None
    failed: bool


@dataclass(frozen=True)
class Installed:
    """Что установлено: версия (`proto.release.VERSION`), digest архива выпуска (пусто —
    сборка не из выпуска), из выпуска ли сборка, поколение AmneziaWG поставки."""
    version: Tag
    digest: Digest
    release_build: bool
    generation: Count


@dataclass(frozen=True)
class Install:
    """Состояние установщика: `busy` — идёт установка, фиксация или откат (чтение службы хоста
    `update.state`; не узнать — отказ службы хоста, а не «свободен»); `guard` — сторож обновления
    взведён (новая версия ещё не подтвердила жизнь; метка `update-guard`); `jobs` — виды идущих заданий
    службы хоста (пусто — нет). Начать установку можно, когда `not busy and not jobs`; сопряжение, смену
    ключей и ход набора держит только `busy`."""
    busy: bool
    guard: bool
    jobs: Annotated[tuple[JobName, ...], Max(16)] = ()


@dataclass(frozen=True)
class Rolled:
    """Сторож вернул прежнюю версию: с какой на какую, окно сторожа, момент метки."""
    version: Tag
    prev: Tag
    minutes: GuardMinutes | None
    at: Moment | None


# ── цель ступени ─────────────────────────────────────────────────────────────
# line — выпуск другой линии, чем своя (`need` — его линия): ход набора идёт только внутри линии;
# older — выпуск старше установленного (`need` — установленный): обновление только вперёд;
# requires — выпуск ставится только с минимума (`need` — минимум); generation — другое поколение AmneziaWG;
# not_release — своя сборка не из выпуска. Сверки версии одной роли с версией другой нет:
# внутри линии роли совместимы по определению
GateWhy = Literal["line", "older", "requires", "generation", "not_release"]


@dataclass(frozen=True)
class Gate:
    """Почему ступень сейчас не поставить (линия, понижение, минимум, поколение, сборка не из
    выпуска): код и версия, которой не хватает (у `older` — установленная, у `line` — линия выпуска)."""
    why: GateWhy
    need: Tag = ""


# ── набор: причины ───────────────────────────────────────────────────────────
FleetWhy = Literal[
    "gw_no_answer",          # шлюз на связи не ответил на шаг за 30 минут; вернувшемуся — ещё минута
    "gw_lost",               # шлюз не на связи дольше 15 минут посреди хода
    "gw_version",            # шлюз вышел на связь не той версией, какой ему положено в ходе: `key` — она
    "gw_revert_no_answer",   # шлюз на связи не ответил на откат за 30 минут; вернувшемуся — ещё минута
    "gateway",               # шлюз ответил неудачей: `code` — его код (`wire/gwchan/reasons`), `detail` — текст системы
    "server_step_late",      # обновление сервера AWG не закончилось за 20 минут
    "server_step_not_applied",   # обновление сервера AWG не применилось: работает прежняя версия
    "server_silent",         # сторож вернул прежнюю версию сервера AWG (`minutes` — окно)
    "server_apply_failed",   # ступень сервера не запустилась: `code` — код отказа `apply`
    "server_not_back",       # прежняя версия сервера AWG не вернулась
    "server_no_prev",        # прежней версии сервера AWG нет — откатывать некуда
]


@dataclass(frozen=True)
class Reason:
    """Причина неудачи шага или отката: код и то, что к нему нужно. `code` — код второго уровня
    (код шлюза у `gateway`, код отказа `apply` у `server_apply_failed`); `detail` — текст системы
    (показывается отдельной обрезанной строкой); `key` и `n` — данные причины шлюза (`k` и `n` провода)."""
    why: FleetWhy
    code: Annotated[str, Max(32)] = ""
    detail: SysText = ""
    minutes: GuardMinutes | None = None
    key: Tag = ""
    n: Count = 0


# ── набор: ход и шлюзы ───────────────────────────────────────────────────────
RunState = Literal["", "running", "rolling_back", "done", "rolled_back", "rollback_failed"]
GwState = Literal["", "queued", "sent", "accepted", "done", "failed", "rolled_back", "refused",
                  "reverting", "reverted", "revert_failed"]
# шаг хода / возврат вслед за сервером, вернувшимся ниже шлюза откатом по снимку
CommandWhy = Literal["fleet", "back"]


@dataclass(frozen=True)
class RunStep:
    """Шаг хода вперёд: сервер AWG (`slot` — `None`) или шлюз, и на какой выпуск."""
    slot: SlotId | None
    tag: Tag


@dataclass(frozen=True)
class Run:
    """Ход набора. `steps` — сделанное вперёд по порядку, `undo` — сколько из них ещё не
    откачено (откат идёт с конца); `n`, `total` — шаг хода для строки главной;
    `failed_main`/`failed_slot` — на ком ход не удался; `revert_failed_main`/`revert_failed` —
    кто не вернулся к итогу хода (`reason_main` — почему сервер; почему шлюз — `error` его записи, `gateway(slot).step`,
    пока её `run` — этот ход, а `state` — `revert_failed`: `reverted` — вернулся поздним ответом); `reason` — с чем ход
    ушёл в откат, об оставшихся не говорит; `restored` — откату есть кого возвращать: хост встал
    на выпуск хода или начал вставать, и сделанное за это время могло пропасть; `server_step` — сервер посреди своего шага.
    Ключ обновляемого сообщения хода — `fleet:<id>`."""
    id: RunId
    tag: Tag
    prev: Tag
    state: RunState
    at: Moment | None
    steps: list[RunStep]
    undo: Count
    n: Count
    total: Count
    failed_main: bool
    failed_slot: SlotId | None
    reason: Reason | None
    revert_failed_main: bool
    revert_failed: list[SlotId]
    reason_main: Reason | None
    main_undone: bool
    restored: bool
    server_step: Literal["apply", "revert"] | None


@dataclass(frozen=True)
class GwStep:
    """Шлюз в наборе. `run` — номер хода (пусто — возврат вслед за сервером, вне хода); `step` —
    слово шага установки, которое прислал шлюз; `hold` — шлюз держит прежнее до фиксации или
    отката хода."""
    run: RunId
    target: Tag
    prev: Tag
    state: GwState
    step: Annotated[str, Max(32)]
    error: Reason | None
    why: CommandWhy | None
    hold: bool


@dataclass(frozen=True)
class FleetGw:
    """Слот в наборе. Имя, подпись, «был на связи», «другая линия выпуска» (голая
    карточка) интерфейс берёт чтениями слотов в той же пачке. `version` — версия агента шлюза по
    его привету; `online` — канал на связи; `release` — шлюз на сборке из
    выпуска; `participant` — участник набора вне хода (на связи, своей линии выпуска, из выпуска; шлюз другой
    линии — никогда); `step` — состояние в наборе (`None` — команд не было). Версия, к которой
    шлюз ведётся, — выпуск парка: `Plan.release` вне хода, цель хода (`Run.tag`) в ходе."""
    slot: SlotId
    version: Tag
    online: bool
    active: bool
    release: bool
    participant: bool
    step: GwStep | None


@dataclass(frozen=True)
class Wait:
    """Почему ход стоит: `releases` — выпуска хода нет в списке; `reconnect` — не все шлюзы на связи (кто —
    `Plan.expect`)."""
    why: Literal["releases", "reconnect"]


@dataclass(frozen=True)
class Expect:
    """Ход ждёт шлюзы не на связи: кого и до какого момента — вперёд это срок, по которому он откатится, в откате —
    срок, по которому пойдёт без них."""
    slots: list[SlotId]
    until: Moment


# чем шлюз не даёт начать ход: другая линия выпусков, не на связи, сборка не из выпуска, посреди своей команды
# (обновляется / возвращается на прежнюю версию), версия не та — не сервера и не выпуска хода
ObstacleWhy = Literal["line", "offline", "build", "updating", "returning", "version"]


@dataclass(frozen=True)
class Obstacle:
    """Шлюз, с которым ход не начать; `version` — его версия (пусто — не узнать)."""
    slot: SlotId
    why: ObstacleWhy
    version: Tag


@dataclass(frozen=True)
class Plan:
    """План набора к выпуску (без хода и шлюзов — они отдельными чтениями). `release` — выпуск
    набора (пусто — сервер не на сборке из выпуска или выпуски не проверялись); `tag`, `body` —
    цель и её список изменений (пусто — цели нет); `goal` — выпуск, к которому ход поведёт кнопка: сама цель, версия
    сервера (есть шлюз ниже неё — сперва выравнивается парк) или выпуск хода, чей откат не удался (пусто — вести некуда
    или ход идёт); `server` — версия сервера сейчас. Цель — всему
    парку: шлюзы по одному (резервные, последним активный), затем сервер. `settled` — сервер не
    посреди своего шага; `wait`, `expect` — почему ход стоит и кого ждёт (пока ход
    идёт или откатывается); `blocked` — почему на `goal` (а её нет — на цель) сейчас не встать (`None` — можно или цели нет;
    цели под потолком идущего переезда нет — почему до выпуска выше потолка не дотянуться).
    Цель — выпуск своей линии: выпуск другой линии набор целью не берёт (`gate` — `line`). `obstacles` — шлюзы, с
    которыми ход к `goal` не начать; её нет — пусто."""
    release: Tag
    tag: Tag
    body: Changes
    goal: Tag
    server: Tag
    settled: bool
    wait: Wait | None
    expect: Expect | None
    blocked: Blocked | None
    obstacles: list[Obstacle]


# ── причины отказа (`data.why`) ──────────────────────────────────────────────
# `failed` — состояние предмета или исход исполненного: повтор того же вызова ответит тем же
GENERATION: Final = "migration_generation"   # идёт переезд профилей, выпуск несёт другое поколение ядра: стадия на
                                             # дни, кончает её администратор — сама не пройдёт
NOTHING: Final = "nothing"               # обновлять или повторять нечего
CHANGED: Final = "changed"               # цель сменилась — открыть заново
NOT_READY: Final = "not_ready"           # не все шлюзы в строю (`data.gateways` — [{slot, why, version}], `Obstacle`)
NO_PREV: Final = "no_prev"               # откатиться не на что
OLDER: Final = "older"                   # выпуск старше установленного (`data.installed`, `data.target`): обновление
                                         # только вперёд, назад — откат по снимку
LINE: Final = "line"                     # выпуск другой линии (`data.line` — его, `data.own` — своя): ход набора — внутри
                                         # линии
ARCHIVE: Final = "archive"               # архив не принят службой хоста: `data.check` — её код проверки
                                         # (`core.model.DeniedWhy`), `data.signed` — подписан ли выпуск
FETCH_FAILED: Final = "fetch_failed"     # архив не скачался или sha256 не совпал
# `busy` — занятость, которая пройдёт сама; проверяется раньше сети и раньше первой записи, под ключом
# идемпотентности не хранится (повтор того же нажатия исполняется заново). Ключа `retry` в данных нет: `busy{retry}` —
# слово диспетчера «этот ключ ещё исполняется»
RUNNING: Final = "running"               # ход набора уже идёт
LINKS: Final = "links"                   # идёт смена ключей линка или подключение шлюза
# идёт установка, фиксация или откат (`update.state().busy` службы хоста: в том числе ход переходного пакета 5.0.0,
# который держит замок установки); то же слово, что у слотов (`slots` `INSTALLING`); не узнать — отказ службы хоста
INSTALLING: Final = "installing"
# `unavailable` — не достали соседа
CHECK: Final = "check"                   # список выпусков перед ходом не получен (GitHub не ответил)

# ── ожидание занятости ───────────────────────────────────────────────────────
# Ступень (шаг сервера в ходе, ступень шлюза по команде) начинается, только когда установщик свободен и заданий
# службы хоста нет; занято — ждём не дольше `BUSY_WAIT_S` от первого «занято» до принятой ступени («свободно» между
# ними срок не снимает; одно правило ролей). Опрос — у шлюза `gw.upd.model.BUSY_POLL_S`, у сервера — тактом набора
BUSY_WAIT_S: Final = 600

# ── настройки ────────────────────────────────────────────────────────────────
_UPD: Final = "agent/updates.yaml"
POLL_SCHEDULE: Final = Setting("updates.poll_schedule", "day", Limits("custom", choices=("day", "week", "month")), _UPD,
                               settable=True)
POLL_HOUR: Final = Setting("updates.poll_hour", 10, Limits("int", 0, 23), _UPD)
POLL_MINUTE: Final = Setting("updates.poll_minute", 0, Limits("int", 0, 59), _UPD)
GUARD_MINUTES: Final = Setting("updates.guard_minutes", 10, Limits("int", 2, 60, unit="min"), _UPD)
GUARD_BOOT_MINUTES: Final = Setting("updates.guard_boot_minutes", 5, Limits("int", 1, 30, unit="min"), _UPD)
REPO: Final = Setting("updates.repo", "justSunny12/awg-bot", Limits("str", max=128), _UPD, hot=False)
ASSET: Final = Setting("updates.asset_name", "awg-bot.tgz", Limits("str", max=128), _UPD, hot=False)
META_ASSET: Final = Setting("updates.meta_asset_name", "awg-bot-release.json", Limits("str", max=128), _UPD, hot=False)
SETTINGS: Final = (POLL_SCHEDULE, POLL_HOUR, POLL_MINUTE, GUARD_MINUTES, GUARD_BOOT_MINUTES, REPO, ASSET, META_ASSET)
