"""model.py — типы договора модуля updates.

Обновления — своя установка (цель, проверка выпусков на GitHub, уведомление
один раз на версию, итог после перезапуска, сторож обновления) и набор: одна
кнопка обновляет сервер AWG и его шлюзы по одному с откатом всего набора,
шлюзы, пропустившие ход, догоняют выпуск набора. Ответы — фактами и кодовыми
словами; слова для человека рисует тот, кто их показывает.

Тексты, которые приходят извне, идут как есть и только там, где это сказано:
тело выпуска (список изменений с GitHub), причина снятия выпуска из его
заголовка, ответ шлюза о неудаче, причина, по которой не прочитаны метаданные
выпуска (для журнала).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.model import AfterVersion, PeerName
from awgbot.agent.slots.model import Label, SlotId
from awgbot.proto.types import Max, Min, Moment

Tag = Annotated[str, Max(32)]                            # тег выпуска или версия, как записаны («v4.2.0»); пусто — нет
Changes = Annotated[str, Max(125_000)]                   # тело выпуска на GitHub (его предел — 125 000 знаков)
Sha256 = Annotated[str, Min(64), Max(64)]                # sha256 строчными hex
Digest = Annotated[str, Max(71)]                         # «sha256:<hex>» как в метке и в команде шлюзу; пусто — нет
Url = Annotated[str, Max(2048)]
SigText = Annotated[str, Max(1024)]                      # текст файла подписи выпуска; пусто — подписи у выпуска нет
RunId = Annotated[str, Max(16)]                          # номер хода набора или команды шлюзу
Count = Annotated[int, Min(0)]
GuardMinutes = Annotated[int, Min(2), Max(60)]           # окно сторожа обновления
GwName = Annotated[str, Max(64)]
Detail = Annotated[str, Max(300)]


# ── выпуск ───────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Target:
    """Выпуск, на который можно обновиться: тег и список изменений."""
    tag: Tag
    body: Changes


@dataclass(frozen=True)
class ReleaseRef:
    """Выпуск для установки: где лежат архив и подпись, чем сверить архив,
    какое поколение AmneziaWG он несёт (0 — не объявлено)."""
    tag: Tag
    asset_url: Url | None
    sha256: Sha256 | None
    sig_url: Url | None
    generation: Count


# ── своя установка ───────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Blocked:
    """Обновиться на `tag` сейчас нельзя: идёт переезд профилей на поколение
    `generation`, а выпуск несёт ядро поколения `release_generation`."""
    why: Literal["migration_generation"]
    tag: Tag
    generation: Count
    release_generation: Count


@dataclass(frozen=True)
class Skipped:
    """Выпуск новее установленного, который не рассматривается: метаданных нет
    (`no_meta`) или они не прочитаны (`meta_bad`, `detail` — почему, для журнала)."""
    tag: Tag
    why: Literal["no_meta", "meta_bad"]
    detail: Detail = ""


@dataclass(frozen=True)
class UpdatesState:
    """`available` — последняя найденная версия новее установленной (пусто —
    обновляться не на что или ещё не проверяли); `target` — цель кнопки по
    сохранённому списку (пусто — обновлять не на что); `blocked` — почему на
    цель сейчас не обновиться (`None` — можно или цели нет); `checked` — когда
    последний раз ходили на GitHub (`None` — эта версия ещё не ходила)."""
    available: Tag
    target: Tag
    muted: bool
    checked: Moment | None
    blocked: Blocked | None
    skipped: list[Skipped]


@dataclass(frozen=True)
class Checked:
    """Итог проверки на GitHub: цель (`None` — обновлять не на что) и не
    ответил ли GitHub (тогда прежняя цель не стирается)."""
    target: Target | None
    failed: bool


@dataclass(frozen=True)
class CheckFacts:
    """Такт проверки: что найдено, не ответил ли GitHub, и о какой версии
    сказать администратору (`None` — не о чем: заглушено, уже сказано, цель
    ждёт конца переезда или её ход только что откатился)."""
    found: Target | None
    failed: bool
    announce: Target | None


@dataclass(frozen=True)
class Applied:
    """Итог своего обновления после перезапуска: на `tag` ли встал процесс
    (`ok`; иначе работает `installed`) и список изменений установленного (только
    при `ok`, пусто — GitHub не ответил). `how` — `own`: обычный итог;
    `command`: шаг по команде сервера AWG (на шлюзе — одна строка)."""
    tag: Tag
    ok: bool
    installed: Tag
    changes: Changes
    how: Literal["own", "command"]


@dataclass(frozen=True)
class PrevSwept:
    """Такт уборки снимка данных прежней версии: убран ли снимок этим вызовом и
    чьи данные в нём были (пусто — версия в снимке не записана)."""
    dropped: bool
    version: Tag


@dataclass(frozen=True)
class MessageRef:
    """Сообщение в чате: номер чата и сообщения."""
    chat: int
    message: Annotated[int, Min(1)]


# ── набор: причины ───────────────────────────────────────────────────────────
# Почему шаг набора не удался или откат не прошёл:
FleetWhy = Literal[
    "gw_no_answer",          # шлюз на связи, но не ответил на шаг за 30 минут
    "gw_revert_no_answer",   # шлюз на связи, но не ответил на откат за 30 минут
    "gateway",               # шлюз ответил неудачей: `detail` — его слова (пусто — слово состояния)
    "server_step_late",      # обновление сервера AWG не закончилось за 20 минут
    "server_step_not_applied",   # обновление сервера AWG не применилось: работает прежняя версия
    "server_silent",         # сторож вернул прежнюю версию сервера AWG (`minutes` — окно)
    "server_apply_failed",   # ступень сервера не запустилась: `detail` — код отказа `apply`
    "needs_gw",              # серверу AWG нужны агенты шлюзов новее, чем в выпуске
    "server_not_back",       # прежняя версия сервера AWG не вернулась
    "server_no_prev",        # прежней версии сервера AWG нет — откатывать некуда
    "server_held_away",      # мои пользователи у второго сервера `peer` — откат после их возврата
    "server_held_guest",     # у меня пользователи второго сервера `peer` — откат после их возврата
]


@dataclass(frozen=True)
class Reason:
    """Причина неудачи шага или отката: код и то, что к нему нужно."""
    why: FleetWhy
    detail: Detail = ""
    minutes: GuardMinutes | None = None
    peer: PeerName = ""


# ── набор: команды шлюзам и ответы ───────────────────────────────────────────
CommandKind = Literal["upd", "upd_commit", "upd_revert"]
CommandWhy = Literal["fleet", "catchup", "follow"]       # шаг хода / догон пропущенного хода / следование за сервером


@dataclass(frozen=True)
class UpdBody:
    """Тело команды шлюзу. `upd`: `id`, `target`, `digest`, `why`, `hold`,
    `tries` (прошлых неудач); `upd_commit`: `id`; `upd_revert`: `id`, `to`."""
    id: RunId
    target: Tag = ""
    digest: Digest = ""
    why: CommandWhy | None = None
    hold: bool = False
    tries: Count = 0
    to: Tag = ""


@dataclass(frozen=True)
class Send:
    """Что отправить шлюзу слота."""
    slot: SlotId
    what: CommandKind
    body: UpdBody


@dataclass(frozen=True)
class Ack:
    """Ответ шлюза на команду (`upd_ack`) как пришёл: незнакомое состояние и
    чужой номер команды такт пропускает."""
    id: Annotated[str, Max(64)]
    state: Annotated[str, Max(32)]
    step: str = ""
    error: str = ""


# ── набор: факты для администратора ──────────────────────────────────────────
FleetFactKind = Literal[
    "gw_caught_up",          # шлюз вышел на связь и догнал выпуск набора (`version`)
    "gw_followed_up",        # шлюз обновлён вслед за сервером AWG (`version`)
    "gw_followed_down",      # шлюз вернулся к выпуску набора вслед за сервером AWG (`version`)
    "gw_catchup_failed",     # догон не удался, повтор назначен (`reason`, `tries` — неудач)
    "gw_catchup_given_up",   # догон не удался в последний раз, повторов нет (`reason`)
    "server_rolled_back",    # сторож вернул прежнюю версию сервера AWG (`version` → `prev`, `minutes`, `mark`)
]


@dataclass(frozen=True)
class FleetFact:
    """Что сказать администратору после такта. `mark` — метка отката сторожем:
    пока о ней не сказано, такт повторяет факт."""
    kind: FleetFactKind
    slot: SlotId | None = None
    version: Tag = ""
    prev: Tag = ""
    reason: Reason | None = None
    tries: Count = 0
    minutes: GuardMinutes | None = None
    mark: Annotated[str, Max(40)] = ""


ServerAct = Literal["", "apply", "commit", "revert"]


@dataclass(frozen=True)
class FleetOut:
    """Что сделать после такта: `send` — команды шлюзам; `server` — действие
    сервера над собой (пусто — нет), `step` — ступень для `apply`; `facts` — что
    сказать администратору; `live` — живое сообщение хода изменилось; `final` —
    ход закончился."""
    send: list[Send]
    server: ServerAct
    step: ReleaseRef | None
    facts: list[FleetFact]
    live: bool
    final: bool


# ── набор: ход и шлюзы ───────────────────────────────────────────────────────
RunState = Literal["", "running", "rolling_back", "done", "rolled_back", "rollback_failed"]
GwState = Literal["", "queued", "sent", "accepted", "done", "failed", "rolled_back", "refused", "lost",
                  "reverting", "reverted", "revert_failed"]


@dataclass(frozen=True)
class RunStep:
    """Шаг хода вперёд: сервер AWG (`slot` — `None`) или шлюз, и на какой выпуск."""
    slot: SlotId | None
    tag: Tag


@dataclass(frozen=True)
class FleetRun:
    """Ход набора. `steps` — сделанное вперёд по порядку, `undo` — сколько из
    них ещё не откачено (откат идёт с конца); `failed_main`/`failed_slot` — на
    ком ход не удался; `revert_failed_main`/`revert_failed` — кто не вернулся
    (`reason_main` — почему сервер); `server_step` — сервер посреди своего шага;
    `message` — живое сообщение хода (`None` — ещё не показано)."""
    id: RunId
    tag: Tag
    prev: Tag
    state: RunState
    at: Moment | None
    steps: list[RunStep]
    undo: Count
    failed_main: bool
    failed_slot: SlotId | None
    reason: Reason | None
    revert_failed_main: bool
    revert_failed: list[SlotId]
    reason_main: Reason | None
    main_undone: bool
    server_step: Literal["apply", "revert"] | None
    message: MessageRef | None


@dataclass(frozen=True)
class GwStep:
    """Шлюз в наборе. `run` — номер хода (пусто — догон или следование вне хода);
    `step` — слово шага установки, которое прислал шлюз; `hold` — шлюз держит
    прежнее до фиксации или отката хода; `next_at` — когда повтор догона;
    `final` — повторов больше нет."""
    run: RunId
    target: Tag
    prev: Tag
    state: GwState
    step: Annotated[str, Max(32)]
    error: Reason | None
    why: CommandWhy | None
    hold: bool
    tries: Count
    next_at: Moment | None
    final: bool


@dataclass(frozen=True)
class FleetGw:
    """Слот в наборе. `online` — канал на связи и устройство есть; `upd` — шлюз
    умеет команду; `release` — шлюз на сборке из выпуска; `participant` —
    участник хода (на связи, умеет команду, из выпуска); `bot` — имя бота шлюза
    для ссылки (пусто — неизвестно); `want` — версия агента в выпуске набора
    или цели; `step` — состояние в наборе (`None` — команд не было)."""
    slot: SlotId
    name: GwName
    label: Label
    version: Tag
    online: bool
    seen: Moment | None
    active: bool
    device: bool
    upd: bool
    release: bool
    participant: bool
    bot: Annotated[str, Max(64)]
    want: Tag
    step: GwStep | None


@dataclass(frozen=True)
class Wait:
    """Почему ход стоит: `releases` — выпуски ещё не перечитаны после
    перезапуска; `outside` — шлюз `slot` выполняет команду вне хода (до
    `target`); `reconnect` — шлюзы прежнего процесса ещё переподключаются."""
    why: Literal["releases", "outside", "reconnect"]
    slot: SlotId | None = None
    target: Tag = ""


@dataclass(frozen=True)
class Expect:
    """После перезапуска сервера ход ждёт переподключения шлюзов: кого и до
    какого момента."""
    slots: list[SlotId]
    until: Moment


@dataclass(frozen=True)
class FleetPlan:
    """План набора. `release` — выпуск набора (пусто — сервер не на сборке из
    выпуска или выпуски не проверялись); `tag`, `body` — цель и её список
    изменений (пусто — цели нет); `server`, `server_want` — версия сервера AWG
    сейчас и в цели; `gw_changes` — цель меняет агентов шлюзов; `needs_gw` —
    сначала шлюзы, не ниже `needs_gw_ver`; `pair_after` — что перестанет
    работать в паре серверов; `settled` — сервер не посреди своего шага;
    `wait`, `expect` — почему ход стоит и кого ждёт."""
    release: Tag
    tag: Tag
    body: Changes
    server: Tag
    server_want: Tag
    gw_changes: bool
    needs_gw: bool
    needs_gw_ver: Tag
    gateways: list[FleetGw]
    run: FleetRun | None
    pair_after: AfterVersion | None
    settled: bool
    wait: Wait | None
    expect: Expect | None


@dataclass(frozen=True)
class StartFacts:
    """Старт процесса: итог своего обновления (`None` — обновления не было или
    о нём говорит живое сообщение хода) и такт набора после отката сервера
    сторожем."""
    applied: Applied | None
    fleet: FleetOut


@dataclass(frozen=True)
class RunProgress:
    """Строка главной, пока идёт ход: цель и шаг `n` из `total`."""
    tag: Tag
    n: Annotated[int, Min(1)]
    total: Annotated[int, Min(1)]


@dataclass(frozen=True)
class FleetCard:
    """Шлюз в наборе для карточки слота: его строка, выпуск набора, ход."""
    row: FleetGw
    release: Tag
    run: FleetRun | None


# ── переход на выпуск резервной копии ────────────────────────────────────────

@dataclass(frozen=True)
class ReleasePlan:
    """Переход на выпуск, на котором снята копия: `same` — версия та же,
    переходить не нужно; `up`, `down` — с `installed` на `version` выпуском
    `release`. `withdrawn` — выпуск снят (причина из его заголовка, пусто — не
    снят): восстановить можно, но потом лучше обновиться."""
    kind: Literal["same", "up", "down"]
    tag: Tag
    version: Tag
    installed: Tag
    digest: Digest
    withdrawn: Detail
    release: ReleaseRef | None


@dataclass(frozen=True)
class Fetched:
    """Выпуск копии скачан и сверен по sha256: путь архива в каталоге
    резервных копий и текст его подписи (пусто — у выпуска подписи нет)."""
    path: Annotated[str, Max(4096)]
    sig: SigText


# Причины отказа `failed` (`data.why`)
AWAY: Final = "reserve_away"             # мои пользователи у второго сервера (`data.peer`) — до их возврата
HOSTING: Final = "reserve_hosting"       # у меня пользователи второго сервера (`data.peer`) — до их возврата
WAITING: Final = "reserve_waiting"       # `data.wait`: tail — мои правки ещё переносятся ко второму серверу,
                                         # journal — жду его журнал после потери связи (`data.peer`)
GENERATION: Final = "migration_generation"   # идёт переезд профилей, выпуск несёт другое поколение ядра
GUEST: Final = "guest"                   # гостевой экземпляр хостом и набором не управляет
RUNNING: Final = "running"               # ход набора уже идёт
NOTHING: Final = "nothing"               # обновлять или повторять нечего
CHANGED: Final = "changed"               # цель сменилась — открыть заново
LINKS: Final = "links"                   # идёт смена ключей линка или подключение шлюза
FENCED: Final = "fenced"                 # сервер лишён кворума: решений не исполняет
# переход на выпуск копии
NOT_RELEASE: Final = "not_release"       # копия снята на сборке не из выпуска — только на той же версии
GITHUB_DOWN: Final = "github_down"       # GitHub не ответил
NO_RELEASE: Final = "no_release"         # выпуска этой версии на GitHub нет
OTHER_DIGEST: Final = "other_digest"     # выпуск на GitHub — не тот архив, на котором снята копия
META_BAD: Final = "meta_bad"             # метаданные выпуска не прочитаны
OTHER_GENERATION: Final = "other_generation"     # другое поколение AmneziaWG (`data.generation`, `data.here`)
UP_REQUIRES: Final = "up_requires"       # выпуск ставится только с минимума выше установленного (`data.requires`)
FETCH_FAILED: Final = "fetch_failed"     # архив не скачался или sha256 не совпал
# архив не принят службой хоста — её код проверки (у `sha_mismatch` — `data.signed`)
ArchiveWhy = Literal["no_keys", "keys", "sig_shape", "unknown_key", "bad_signature", "sha_mismatch", "no_version",
                     "archive", "version_mismatch", "no_sig"]
