"""model.py — типы приёма пользователей второго сервера (`take`, автомат `in`): данные строки, снимок фактов,
закрытый перечень событий таблицы, тела событий, объекты вызова действий над процессом открытия и тела их исходов,
сроки.

Приём: основа просит («готовься принять» — `go_req`, кнопкой), кворум решает «забираю» по точкам шлюзов, или
администратор основы вводит аварийный код в боте этого сервера; процесс открытия (`take/proc`, юнит службы хоста с
песочницей) собирает ключ, кладёт базу основы в хранилище гостя, поднимает клон VPN и юнит гостевого экземпляра,
меняет DNS-запись; гость ставит вебхук — пользователи и бот основы здесь. Возврат — по слову основы (`back_req`,
`back`), хвост соединений пересылается основе до `reserve.relay_max_days` или тишины `reserve.relay_idle_hours`.

События таблицы — имена словаря целевой таблицы `fsm/target/in.tsv` в итоговой форме: ход процесса открытия —
событием `open:step` (операция агента `reserve.open_step`; запасной канал — `zone.open_state` тактом), «забираю» по
кворуму (точки по каналу пары и по гостевому каналу) — `quorum:open`, «гостю можно ставить вебхук» — `right:ready`,
реплика и журнал гостя — `guest:replica`, `guest:released_jrn` (события соседей — `fsm/views.InEvent`). Строка о
прежней форме (`in.T24b`: ключ пакета открытым в `go` — сторона без конверта) в итог не идёт; срок другой загрузки
хоста (`in.T15`) — событие движка `host_rebooted`; удаление пары (`in.T31`) — событие движка `unpair`. Перечень
автомата для движка — `get_args(InTableEvent) + get_args(views.InEvent)`.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.acts.model import OpenStep
from awgbot.agent.reserve.fsm.views import CandView, GuestHostView, JrnView, MoveKind, RecordView, RightView
from awgbot.agent.reserve.model import EpisodeId, MoveFail, TakeBlock
from awgbot.agent.reserve.package.model import PkgIn
from awgbot.agent.reserve.res.model import Direction, KeepKind
from awgbot.agent.wire.pair.st import St
from awgbot.core.zone.model import ZoneState
from awgbot.proto.types import Hidden, Max, Min, Moment, SysText

# ── сроки и пределы ──────────────────────────────────────────────────────────
OPEN_WAIT_S: Final = 35 * 60             # процесс открытия не завершился за столько от старта — срыв
TAKEN_WAIT_S: Final = 10 * 60            # путь без ключа основы: после `done` вебхука нет — удержание (`holding`)
DONE_BUTTON_WAIT_S: Final = 37 * 60      # путь с ключом основы: основа не передала бота — захват
RELEASE_WAIT_S: Final = 90               # возврат: `released` гостя ждём не дольше (иначе реплика с диска)
RESUME_AFTER_S: Final = 360              # `released` отдан, `back` нет, основа снова «в отъезде» — гость снова здесь
FAIL_DAMPER_S: Final = 120               # после срыва открытия — пауза перед новой автоматической попыткой
REFUSED_TELL_S: Final = 3600             # отказ того же сервера по той же причине — событие не чаще
RELAUNCH_S: Final = 60                   # удержание без клонов: перезапуск процесса тем же входом, ± 40 %
KEEP_S: Final = 60                       # доделки после смены записи (запись, подача, вебхук), ± 40 %
CODE_TRIES: Final = 3                    # попыток кода в час (счёт — у `quorum_cand`, `CandView.tries_left`)
OID_LEN: Final = 16                      # номер открытия (hex)


def new_oid() -> str:
    """Новый номер открытия: его выдаёт тот, кто кладёт вход процесса (`Take.open_input`)."""
    return secrets.token_hex(OID_LEN // 2)


InTableEvent = Literal[
    "word:go_req",                       # основа: «готовься принять» (тело — `words.GoReq`)
    "word:go",                           # основа: ключ пакета конвертом к разовому ключу процесса (тело — `GoIn`)
    "word:go_refused",                   # конверт ключа отвергнут, пока процесс его ждёт (тело — `GoRefused`)
    "word:released_store",               # основа отдала бота кнопкой: реплика (тело — `ReleasedIn`)
    "word:released_jrn_store",           # основа отдала бота кнопкой: право записи журналом (тело — `ReleasedIn`)
    "word:back_req",                     # основа: «верни пользователей» (тело — `EpisodeWord`)
    "word:back",                         # основа: пользователи дома (тело — `EpisodeWord`)
    "word:resume",                       # основа: слияние не прошло — гость снова здесь (тело — `EpisodeWord`)
    "button:code_in",                    # аварийный код принят к открытию (тело — `CodeIn`)
    "button:evict",                      # «↩️ Вернуть всё на …» у резерва: слово `evict` основе
    "guest:hello_jrn",                   # гость (пере)подключился к локальному каналу
    "tick:in",                           # такт приёма: сроки, факты зоны и юнита процесса (тело — `InTick`)
    "effect:open",                       # исход действия над процессом открытия (`OpenRan`)
    "effect:zone_ok",                    # исход действия над зоной (`zone.model.ZoneDone`)
    "effect:zone_failed",                # (`zone.model.ZoneFailed`)
    "effect:keys",                       # исход действия над ключами (`pair.keys.model.KeysDone`)
]
IN_STATES: Final[tuple[str, ...]] = ("idle", "opening", "cloning", "serving_wait", "holding", "record_unknown",
                                     "serving", "releasing", "relaying")
OpenBy = Literal["key", "share", "code"]


@dataclass(frozen=True)
class Keep:
    """Что не доделано после смены записи процессом открытия (удержание): запись, подача, перезапуск, вебхук; код
    срыва; когда."""
    kind: KeepKind
    why: MoveFail
    at: Moment


@dataclass(frozen=True)
class InData:
    """Данные строки `in` (эпизод приёма). `kind`, `by` — вид переезда и чем открыт пакет; `gen` — поколение пакета;
    `oid` — номер открытия (`reserve.open_step` чужого номера — ничего); `cut` — открыт аварийным кодом: момент
    запуска процесса по часам этого хоста (граница решений основы; его же процесс кладёт в строку эпохи гостя);
    `k_passed` — конверт ключа передан процессу; шаги процесса: `up_sent` (клоны подняты, `up` сказан), `done`
    (итог процесса), `record_set` (запись сменена процессом — дальше зона не снимается: удержание), `record_until`
    (исход смены не известен: факт ждём до этого момента), `served` (подача в зону включена); захват бота
    (`forced` — основа не передала бота, `tg_taken` — гость поставил вебхук); удержание (`keep`); возврат
    (`released` — `released` основе отдан, `back_pending` — `back` ждёт остановки гостя, `relay_until` — пересылка
    хвоста до, `relay_prev` — пересылка, уступившая этому открытию: вернуть при срыве); отметки отказов (`fail_at` —
    пауза автоматических попыток, `auto_at` — последний автоматический переезд, `refused` — о каком отказе уже
    сказано и когда)."""
    kind: MoveKind | None = None
    by: OpenBy | None = None
    gen: Annotated[int, Min(0)] = 0
    oid: Annotated[str, Max(16)] = ""
    cut: Moment | None = None
    k_passed: bool = False
    up_sent: bool = False
    done: bool = False
    record_set: bool = False
    record_until: Moment | None = None
    served: bool = False
    forced: bool = False
    tg_taken: bool = False
    keep: Keep | None = None
    released: bool = False
    back_pending: bool = False
    relay_until: Moment | None = None
    relay_prev: bool = False
    fail_at: Moment | None = None
    auto_at: Moment | None = None
    refused: Annotated[str, Max(32)] = ""
    refused_at: Moment | None = None


@dataclass(frozen=True)
class InFacts:
    """Снимок фактов `in`: пара есть, вторая сторона на связи и её последнее `st` (сессия), пакет второй стороны у
    меня (`package.received`), почему приём сейчас не начнётся (`block` и направление к нему), фаза зоны со слов её
    скрипта (`zone.state`; не прочитана — `None`: «не узнать» — не «зоны нет»), окно кода (`CandView`), журнал
    своей базы (`JrnView`), факт записи (`RecordView`), право отвечать (`RightView`), гость у бота резерва
    (`GuestHostView`), есть ли ящик кода поколения пакета, вход процесса открытия этого номера в памяти (перезапуск
    — потерян), живой ли гость (ведёт журнал под эпохой эпизода — срыв переезда у основы после передачи бота)."""
    paired: bool
    peer_alive: bool
    peer_st: St | None
    pkg: PkgIn | None
    block: TakeBlock | None
    block_dir: Direction | None
    zone: ZoneState | None
    cand: CandView
    jrn: JrnView
    record: RecordView
    right: RightView
    guest: GuestHostView
    code_box: bool
    input_kept: bool
    guest_live: bool


# ── тела событий ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class EpisodeWord:
    """Тело эпизодного слова основы: эпизод и номер слова (свой ли эпизод — охраной)."""
    ep: EpisodeId
    n: Annotated[int, Min(1)]


@dataclass(frozen=True)
class GoIn:
    """Тело `word:go`: эпизод, поколение пакета, номер открытия; конверт ключа — в памяти подпакета до действия
    `OpenSend` (в строку и очередь действий секреты не идут)."""
    ep: EpisodeId
    gen: Annotated[int, Min(0)]
    oid: Annotated[str, Max(16)]


@dataclass(frozen=True)
class GoRefused:
    """Тело `word:go_refused`: почему конверт не передан процессу (`form` — не hex; `gen` — не то поколение;
    `oid` — не тот процесс; `host` — служба хоста отказала `open_send`)."""
    why: Literal["form", "gen", "oid", "host"]


@dataclass(frozen=True)
class ReleasedIn:
    """Тело `word:released_store` / `word:released_jrn_store`: эпизод; реплика уже собрана из частей и ждёт у
    приёма (байты — не в событии); журналом — эпоха и последний номер."""
    ep: EpisodeId
    epoch: Annotated[int, Min(0)] | None = None
    last: Annotated[int, Min(0)] | None = None


@dataclass(frozen=True)
class CodeIn:
    """Тело `button:code_in`: код проверен по форме и правам до перехода; вход процесса (код, точка и ящик) — в
    памяти подпакета под номером открытия `oid`; `at` — момент запуска процесса (граница `cut`)."""
    oid: Annotated[str, Max(16)]
    at: Moment


@dataclass(frozen=True)
class StepIn:
    """Тело `open:step`: номер открытия и шаг (`acts.model.OpenStep`); `via` — откуда: слово процесса (`agent`) или
    итог юнита службы хоста тактом (`unit`: юнит завершился без `done`/`fail` — код завершения `code`, хвост stderr
    — `detail`)."""
    oid: Annotated[str, Max(16)]
    step: OpenStep
    via: Literal["agent", "unit"] = "agent"
    code: Annotated[int, Min(0), Max(255)] | None = None


@dataclass(frozen=True)
class QuorumOpen:
    """Тело `quorum:open` (шлёт `quorum_cand`): «забираю» по кворуму — номер открытия (точки и ящик кворума уже в
    памяти подпакета — `Take.open_input`), вид переезда, момент решения."""
    oid: Annotated[str, Max(16)]
    kind: Literal["dead", "rf"]
    at: Moment


@dataclass(frozen=True)
class ServingUnowned:
    """Тело `zone:serving_unowned` (шлёт такт приёма): зона обслуживает пользователей второго сервера, а строки `in`
    нет (открытие из терминала без агента) — с какого момента по слову скрипта зоны; граница `cut` — из слова гостя
    (`GuestJrn.cut`), когда он скажет."""
    since: Moment | None


@dataclass(frozen=True)
class InTick:
    """Тело `tick:in`: юнит процесса открытия со слов службы хоста (работает ли; не узнать — `None`)."""
    open_running: bool | None


# ── действия над процессом открытия: `Host(op=…)` автомата `in`; исполнитель — `Take.execute` ──
@dataclass(frozen=True)
class OpenStart:
    """Запустить процесс открытия (`zone.open_start`): номер открытия; вход — из памяти подпакета под этим номером
    (секреты в строку и очередь действий не идут; после перезапуска агента входа нет — исход `input_lost`);
    `await_k` — переезд кнопкой (процесс ждёт конверт ключа); размеры пакета, базы и снимка — из пакета и зоны в
    момент запуска; хранилище гостя монтируется заново пустым службой хоста."""
    oid: Annotated[str, Max(16)]
    await_k: bool


@dataclass(frozen=True)
class OpenSend:
    """Вторая строка процессу (`zone.open_send`) — конверт ключа пакета из памяти подпакета под этим номером."""
    oid: Annotated[str, Max(16)]


@dataclass(frozen=True)
class OpenStop:
    """Остановить юнит процесса открытия (`zone.open_stop`); юнита нет — не отказ."""
    oid: Annotated[str, Max(16)]


OpenAct = OpenStart | OpenSend | OpenStop
EV_OPEN: Final = "effect:open"
EV_STEP: Final = "open:step"


@dataclass(frozen=True)
class OpenRan:
    """Тело `effect:open`: какое действие и как прошло; отказ — код службы хоста (`guest` — гостевой экземпляр
    работает; `spawn`, `dir` — не поставлен юнит или каталог; `not_waiting`, `not_running` — вторая строка не к
    месту) либо `input_lost` (входа этого номера в памяти нет); текст системы — отдельно."""
    op: Literal["start", "send", "stop"]
    oid: Annotated[str, Max(16)]
    ok: bool
    code: Annotated[str, Max(32)] = ""
    detail: SysText = ""


# ── аварийный код ────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class CodeSecret:
    """Вход процесса по коду — память подпакета до запуска (не строка, не очередь): код как введён, точка второго
    сервера (этого) на прямой кода и ящик кода поколения пакета — hex."""
    code: Annotated[str, Max(64), Hidden()]
    point: Annotated[str, Max(256), Hidden()]
    box: Annotated[str, Max(256), Hidden()]


@dataclass(frozen=True)
class SharesSecret:
    """Вход процесса по точкам кворума: точки многочлена `Mq` (x, y hex) не меньше порога и ящик кворума."""
    points: Annotated[tuple[tuple[int, Annotated[str, Max(256), Hidden()]], ...], Min(2), Max(254)]
    box: Annotated[str, Max(256), Hidden()]
    t: Annotated[int, Min(2), Max(254)]


@dataclass(frozen=True)
class SealedK:
    """Вторая строка процессу: конверт ключа пакета к разовому ключу процесса (слово `go`), hex."""
    sealed: Annotated[str, Max(384), Hidden()]


OpenSecret = CodeSecret | SharesSecret | SealedK


__all__ = ["CODE_TRIES", "CodeIn", "CodeSecret", "OpenSecret", "SealedK", "SharesSecret", "DONE_BUTTON_WAIT_S", "EV_OPEN", "EV_STEP", "EpisodeWord",
           "FAIL_DAMPER_S", "GoIn", "GoRefused", "IN_STATES", "InData", "InFacts", "InTableEvent", "InTick", "KEEP_S",
           "Keep", "OID_LEN", "OPEN_WAIT_S", "OpenAct", "OpenBy", "OpenRan", "OpenSend", "OpenStart",
           "OpenStop", "QuorumOpen", "REFUSED_TELL_S", "RELAUNCH_S", "RELEASE_WAIT_S", "RESUME_AFTER_S", "ReleasedIn", "ServingUnowned", "StepIn",
           "TAKEN_WAIT_S", "new_oid"]
