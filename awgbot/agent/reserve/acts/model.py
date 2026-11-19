"""model.py — ответы действий раздела «🛟 Резерв» и операций терминала. Отказы — `failed{why: <код>, …данные}`;
слова — у бота."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.model import Busy, Count, Host, OpenFail, PeerName, Version
from awgbot.agent.reserve.res.model import DnsFault, Invite, Move
from awgbot.proto.types import Max, Port, SysText

Text = Annotated[str, Max(4096)]           # строка из чата: код сопряжения, токен провайдера, строка приглашения
Code = Annotated[str, Max(64)]             # аварийный код, как его показывают

# коды `failed{why}` действий раздела (сверх `reserve.model`)
UNWRITABLE: Final = "unwritable"           # файл настроек не разбирается на запись: {"detail": SysText}
NO_CODE: Final = "no_code"
MAIL: Final = "mail"                       # письмо не ушло: {"fault": <код почты>, "detail": SysText}
GONE: Final = "gone"
FOREIGN: Final = "foreign"
TOKEN_FORM: Final = "token_form"           # токен провайдера не по форме
# Telegram этого сервера не настроен (адаптера `channels.telegram` нет или у администратора нет привязки Telegram):
# резерву нужен бот на обоих серверах — сопряжение не начинается (`invite_issue`, `accept_check`, `accept_go`)
NO_TELEGRAM: Final = "no_telegram"
# «📤 Пригласить» без условий, которые у приглашения были всегда: готовность быть резервом не включена
# (`reserve.ready`) — пара не нужна; собственный адрес сервера не задан (`network.server_host` / `network.self_host`)
# — второму серверу некуда подключаться
NOT_READY: Final = "not_ready"
NO_HOST: Final = "no_host"
LINK: Final = "link"                       # линк пары не поднялся: {"step": LinkStep, "code": <код службы хоста>}
# отказ службы хоста — общей формы `unavailable{via: "core", op, code, why, detail}` (`kernel.host.HostRefusal`)

LinkStep = Literal["stage", "join", "peer", "endpoint"]
ZoneTool = Literal["dnsmasq", "conntrack"]


@dataclass(frozen=True)
class ReadyPut:
    """Готовность записана: какие пакеты гостевой зоны ставятся в фоне и что сейчас идёт."""
    tools: tuple[ZoneTool, ...]
    busy: Busy | None


# почему код новый: renewed — «🔄 Сменить код»; gateway_removed, gateway_replaced — состав шлюзов сменился;
# restored — сервер восстановлен из копии (ключи пары заново); пусто — показ прежнего
NewCodeWhy = Literal["", "renewed", "gateway_removed", "gateway_replaced", "restored"]


@dataclass(frozen=True)
class CodeShown:
    code: Code
    mail: bool
    why: NewCodeWhy


@dataclass(frozen=True)
class CodeMailed:
    code: Code
    addr: Annotated[str, Max(254)]


@dataclass(frozen=True)
class DnsCheck:
    """Итог «🧪 Проверить»: прошла ли; не прошла — где (провайдер или авторитетный сервер) и почему. Запись у
    авторитетного сервера не в порядке при годной настройке (`no_record`, `many_records`, `ttl_high`) — тоже «не
    прошла» с `at = "authoritative"`."""
    ok: bool
    at: Literal["", "provider", "authoritative"]
    fault: DnsFault | None
    detail: SysText


@dataclass(frozen=True)
class Invited:
    """Приглашение выпущено: оно, строка приглашения (несёт закрытый ключ линка — показывается один раз) и номер
    прежнего приглашения (пусто — не было): его сообщение бот снимает сам."""
    invite: Invite
    token: Text
    stale: Annotated[str, Max(16)]


PairCodeResult = Literal["format", "wait", "gone", "expired", "wrong", "refused", "ok"]


@dataclass(frozen=True)
class PairCode:
    result: PairCodeResult
    left: Count
    invite: Invite | None


# предупреждение перед подключением: no_gateway — у этого сервера нет
# шлюза со своим агентом (его пользователи к пригласившему не переедут, пока шлюз не подключён)
AcceptWarn = Literal["no_gateway"]
# not_token — не приглашение; damaged — повреждено; newer_form — приглашение формы новее (обнови бот); expired —
# срок вышел (`expires` данными); paired — резерв уже есть (`peer`); own — приглашение этого же сервера; release —
# линии разные: нужен выпуск `need`; not_ready — готовность выключена; awg_gen — разные поколения AmneziaWG (`mine`,
# `theirs`); no_telegram — Telegram этого сервера не настроен (`NO_TELEGRAM`)
AcceptRefusal = Literal["not_token", "damaged", "newer_form", "expired", "paired", "own", "release", "not_ready",
                        "awg_gen", "no_telegram"]


@dataclass(frozen=True)
class AcceptInfo:
    """Приглашение проверено: адрес и порт пригласившего, его выпуск, предупреждения; `ask_version` — выпуск
    пригласившего (X.Y.Z) новее своего: диалог предлагает сначала обновиться; есть ли у этого сервера шлюз."""
    host: Host
    port: Port
    version: Version
    warn: tuple[AcceptWarn, ...]
    ask_version: bool
    has_gateway: bool


EnterResult = Literal["pending", "opened", "closed", "garbled", "limit", "busy", "wrong", "open_failed", "no_box"]


@dataclass(frozen=True)
class CodeEntered:
    """Аварийный код принят к открытию: итог, сколько попыток осталось; `fail` — код срыва процесса открытия."""
    result: EnterResult
    left: Count
    fail: OpenFail | None = None
    detail: SysText = ""


@dataclass(frozen=True)
class MoveRun:
    """Ход начат: его эпизод (события хода несут `live = move:<id>`) и первое состояние."""
    id: Annotated[str, Max(16)]
    state: Move


@dataclass(frozen=True)
class Rearmed:
    superseded: Count                      # правок гостя заменено более поздними решениями второго сервера
    peer: PeerName


@dataclass(frozen=True)
class Delivery:
    """Что сервис доставки сообщений бота говорит о получателе: стоит ли адрес приёма, очередь, момент последней
    ошибки (секунды эпохи; 0 — нет)."""
    addressed: bool
    pending: Count
    error_at: Count = 0


OpenStepKind = Literal["eph", "journal", "key", "parts", "store", "clone_up", "record_try", "record_wait",
                       "record_set", "record_fact", "done", "fail"]


@dataclass(frozen=True)
class OpenStep:
    """Шаг процесса открытия. Поля — у своих
    шагов: `eph` — разовый ключ и поколение пакета; `key` — чем снят ключ пакета; `clone_up` — интерфейсы; `record_*` —
    имя и адрес записи; `done` — пропущена ли запись; `fail` — код срыва, «до ключа основы» (ключ основы мне не стал
    известен), сменена ли запись этим процессом.

    Итог сборки базы гостя по журналу — у шагов `clone_up` и `done` (база не по журналу — нули; числа —
    `journal.store.model.Opened`): `jgap` — первый недостающий номер разрыва журнала основы (`gap_n`), `jlost` —
    событий, не вставших в базу (`lost`), `jtail` — записей гостя, отложенных хвостом к переносу (`guest_tail`),
    `jbtail` — событий основы, оставшихся её хвостом (`base_tail`), `jggap` — записей гостя за разрывом его журнала
    (`guest_gap_n`). Разрыв (`jgap`, `jlost`) не молчит: администратору резерва — уведомлением, основе — состоянием
    пары; хвосты и разрыв журнала гостя — строкой журнала."""
    kind: OpenStepKind
    pkg_gen: int = 0
    eph: Annotated[str, Max(64)] = ""
    by: Literal["", "m", "k_sealed", "k_given"] = ""
    ifaces: tuple[Annotated[str, Max(15)], ...] = ()
    record: Host = ""
    target: Annotated[str, Max(64)] = ""
    record_skipped: bool = False
    fail: OpenFail | None = None
    pre_m: bool = False
    record_changed: bool = False
    detail: SysText = ""
    jgap: Count = 0
    jlost: Count = 0
    jtail: Count = 0
    jbtail: Count = 0
    jggap: Count = 0


@dataclass(frozen=True)
class PeerAddr:
    """Адрес второго сервера на линке пары: в конфиге, в ядре, было ли рукопожатие (секунд назад; `None` — нет)."""
    conf: Annotated[str, Max(64)]
    kernel: Annotated[str, Max(64)]
    handshake_age: Count | None
    up: bool


@dataclass(frozen=True)
class MachineRow:
    """Строка автомата для терминала (`awg-bot reserve state`): имя автомата, состояние, шаг, эпизод, срок. Имена —
    внутренние: показ в терминале и журналах, не в чате."""
    machine: Annotated[str, Max(16)]
    state: Annotated[str, Max(24)]
    step: Annotated[str, Max(24)]
    episode: Annotated[str, Max(16)]
    due: Annotated[str, Max(32)]


@dataclass(frozen=True)
class TraceRow:
    at: Annotated[str, Max(32)]
    machine: Annotated[str, Max(16)]
    src: Annotated[str, Max(48)]
    event: Annotated[str, Max(48)]
    dst: Annotated[str, Max(48)]
    rev: Count


__all__ = ["AcceptInfo", "AcceptRefusal", "AcceptWarn", "Code", "CodeEntered", "CodeMailed", "CodeShown",
           "Delivery", "DnsCheck", "EnterResult", "FOREIGN", "GONE", "Invited", "LINK", "LinkStep", "MAIL",
           "MachineRow", "MoveRun", "NO_CODE", "NO_HOST", "NO_TELEGRAM", "NOT_READY", "NewCodeWhy", "OpenStep", "OpenStepKind", "PairCode", "PairCodeResult",
           "PeerAddr", "ReadyPut", "Rearmed", "TOKEN_FORM", "Text", "TraceRow", "UNWRITABLE", "ZoneTool"]
