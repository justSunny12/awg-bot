"""model.py — типы договора модуля reserve: положение сервера в паре, коды отказов и срывов, настройки.

Ответы — фактами и кодами; слова для человека рисует тот, кто показывает. Ресурсы экранов раздела «🛟 Резерв» —
`res/model/`, ответы действий — `acts/model.py`. Все файлы — под строгим mypy.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.quorum.model import SETTINGS as QUORUM_SETTINGS
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Max, Min

PeerName = Annotated[str, Max(64)]                       # имя второго сервера; пусто — пары нет
Version = Annotated[str, Max(24)]                        # выпуск или линия совместимости; пусто — неизвестно
Host = Annotated[str, Max(253)]                          # имя DNS или адрес
Count = Annotated[int, Min(0)]
Epoch = Annotated[int, Min(0)]                           # эпоха права записи линии данных
EpisodeId = Annotated[str, Max(16)]                      # эпизод переезда или возврата (16 hex); пусто — хода нет

# ── положение сервера: кто пишет решения этой базы ───────────────────────────
# here — решения пишутся здесь; peer — их пишет второй сервер (мои пользователи и бот у него, эта база следует);
# fenced — сейчас их не пишет никто на этом хосте: эпоха здесь, права записи нет
Writer = Literal["here", "peer", "fenced"]
# почему права записи нет: quorum — «да» голосующих меньше половины; start — после старта процесса до первого
# большинства «да»; members — гостевой экземпляр ждёт состав голосующих; hook — гостевой экземпляр: Telegram бота
# забрала основа; tail — гостевой экземпляр: хвост из открытия не перенесён; yield — гостевой экземпляр уступил
# эпоху основе. Гостевой экземпляр, открытый аварийным кодом, пишет сразу (держатель с правом записи):
# своей причины ограждения у кода нет
FenceWhy = Literal["quorum", "start", "members", "hook", "tail", "yield"]
BARRING: Final[frozenset[FenceWhy]] = frozenset({"quorum", "start", "members"})


@dataclass(frozen=True)
class Standing:
    """Положение сервера — одним снимком сохранённых строк (журнал, автомат лидера кворума, автомат гостя), без сети и
    службы хоста; верно с первого мгновения после старта (шаг старта модуля проходит до открытия диспетчера).
    `barred` — действия над хостом и решения вне раздела «🛟 Резерв» запрещены: причина ограждения из `BARRING`.
    Исполняет порты `kernel.wiring.Writes`, `access.Fence`, `peers.Following` (`reserve/serves.py`)."""
    writes: Writer
    barred: bool
    fence: tuple[FenceWhy, ...]
    peer: PeerName


# ── можно ли трогать хост ────────────────────────────────────────────────────
AwayWhy = Literal["away", "hosting"]       # away — мои пользователи у второго сервера; hosting — его у меня
Waiting = Literal["tail", "journal"]       # tail — мой хвост переносится к держателю; journal — жду правки бота резерва
Busy = Literal["leaving", "returning", "taking", "releasing"]


@dataclass(frozen=True)
class AwayVerdict:
    """Можно ли начинать действие над хостом (обновление, восстановление копии, откат, переезд профилей). `why`,
    `waiting` и `busy` пусты — можно; `busy` — ход идёт прямо сейчас. Исполняет порты `Hold` модулей `updates`,
    `backups`, `migration` (форма `Held{why, peer, wait, busy}` — у сервиса: `busy` —
    `reserve_busy` первым при любом `why`, сам ход — полем `busy`; `why` — `away` / `reserve_hosting`, `waiting` —
    `reserve_waiting`; `migration` ожидания не смотрит). Терминал (`awg-bot update`,
    `restore`, `rollback`) снимает `waiting` — и только его — переменной `AWG_RESERVE_IGNORE_WAIT=1` со строкой о том,
    что будет потеряно (`tail` — мои изменения, `journal` — изменения с резерва); `why` и `busy` снимает только
    `awg-bot rollback --force` вторым согласием."""
    why: AwayWhy | None
    waiting: Waiting | None
    busy: Busy | None
    peer: PeerName


@dataclass(frozen=True)
class AfterVersion:
    """Что перестанет работать в паре после перехода на выпуск `version` линии `line`: `out` — переезд моих
    пользователей, `inn` — приём его, `back` — цель старше установленного выпуска (откат); `line` — линии
    разойдутся: сессия пары закроется словом `need_release`, пара останется и будет ждать, пока линии не сравняются
    (переезд в обе стороны, журнал и пакет — до тех пор нет)."""
    out: bool
    inn: bool
    back: bool
    line: bool
    peer: PeerName
    version: Version
    line_to: Version
    peer_version: Version
    peer_line: Version


@dataclass(frozen=True)
class Gate:
    """Как бот встречает человека (удобство показа: права и ограждение действий держит диспетчер). `fenced` — сервер
    лишён кворума: всем, кроме администратора и администратора второго сервера, — короткий ответ; `away` — пульт у
    основы: бот здесь, пользователи у второго сервера."""
    fenced: bool
    away: bool
    peer: PeerName


# ── коды отказов действий (`failed{why}` и данные) ───────────────────────────
NO_PAIR: Final = "no_pair"
BUSY: Final = "busy"                       # идёт ход: данные — {"busy": Busy}
PAIRED: Final = "paired"
GUEST_ONLY: Final = "guest_only"           # операция гостевого экземпляра у сервера (и наоборот — `SERVER_ONLY`)
SERVER_ONLY: Final = "server_only"
NO_LINK: Final = "no_link"                 # канала к гостевому экземпляру нет или он не ответил

MoveRefusal = Literal["no_pair", "not_home", "hosting", "peer_down", "direction", "no_domain", "peer_addr",
                      "not_ready", "no_seal", "busy"]                       # direction — данные `Direction`
ReturnRefusal = Literal["not_away", "peer_down", "own_tail"]
# peer_up — второй сервер на связи (сессия, закрытая словом `need_release`, — не на связи: срок `too_soon` — от её
# закрытия)
ForceRefusal = Literal["not_away", "peer_up", "too_soon", "down_unknown", "guest_answers"]   # too_soon: {"minutes"}
EvictRefusal = Literal["not_hosting", "peer_down", "returning"]
UnpairRefusal = Literal["no_pair", "away", "hosting"]
# «✍️ Вернуть запись гостю» (гость уступил эпоху основе, а она снова пропала): not_serving — приёма нет; not_ro —
# гость не уступал эпоху; peer_seen — второй сервер на связи; stale — уступка другой эпохи; no_link — канала к гостю нет
RearmRefusal = Literal["not_serving", "not_ro", "peer_seen", "stale", "no_link"]
RecordRefusal = Literal["fenced", "following", "own_addr", "proved", "busy", "provider"]   # provider: {"fault", "detail"}
# «🗑 Не ждать»: delivering — журнал бота резерва принимается сейчас;
# peer_serves — второй сервер на связи и несёт моих пользователей: правки придут сами
DropRefusal = Literal["delivering", "peer_serves"]
# «📤 Вернуть бота на …»: not_mine — Telegram бота не у этого
# сервера; peer_down — второй сервер не на связи; not_hosting — он моих пользователей не несёт; giving — уже отдаётся
PultRefusal = Literal["not_mine", "peer_down", "not_hosting", "giving"]

# ── срывы хода (коды автоматов `out`, `back`, `in`) ──────────────────────────
# Коды совпадают с причинами срыва таблиц переходов `fsm/target/{out,back,in}.tsv`. Новая причина — правкой
# договора, не строкой.
MoveFail = Literal[
    # переезд (out)
    "step_timeout",        # шаг не уложился в срок (out.T15a)
    "peer_refused",        # второй сервер отказал в приёме — его код в `peer_code` (out.T15b, слово `down`)
    "clones_failed",       # второй сервер не поднял профили — его код в `peer_code`
    "eph_bad",             # разовый ключ второго сервера не годится (out.T15c)
    "record_unchanged",    # провайдер не сменил запись — `DnsFault` и текст отдельно (out.T15d)
    "replica_too_big",     # финальная реплика не уложится в канал (out.T15e)
    "no_webhook",          # второй сервер не взял право отвечать — вебхук не поставлен (out.T11a)
    "tg_silent",           # право отвечать не проверено — Telegram не ответил (out.T13)
    # возврат (back)
    "merge_failed",        # слияние не прошло — код слияния в `merge_code`, иначе текст системы (back.T05)
    "peer_holds",          # второй сервер законно держит бота (back.T09)
    # приём (in)
    "open_no_result",      # процесс открытия завершился без итога (код юнита — данными)
    "open_failed",         # процесс открытия отказал — код в `open_code`
    "open_timeout",        # процесс открытия не завершился за 35 минут
    "record_timeout",      # смена DNS-записи не подтверждена за срок
    "serve_refused",       # зона не приняла режим обслуживания
    "tg_mark",             # отметка «ставь вебхук» не записана
    "replica_put",         # реплика не положена гостевому экземпляру
    "no_released",         # основа не передала бота в срок
    "peer_alive",          # основа на связи — пользователи возвращаются к ней (удержание)
    "relaunch_lost",       # параметры открытия утеряны — перезапустить нечем (удержание)
    "blocked",             # предусловия открытия не выполнены — код в `block`
    # общие
    "host_rebooted",       # сервер перезагрузился посреди шага
    "host_side",           # служба хоста отказала (операция и код — отдельной строкой текста системы)
]
# код слияния возврата (`backups.model`: UNRULED, ORPHANS) — к `merge_failed`
MergeWhy = Literal["unruled", "orphans"]

# код срыва процесса открытия (шаг `fail` операции `open_step`)
OpenFail = Literal[
    "key_timeout",         # ключ пакета от основы не пришёл за 2 минуты
    "key_form",            # ключ пакета не того вида, пуст, не hex, не той длины
    "wrong_key",           # ключ пакета не снял пакет
    "code_wrong",          # аварийный код не подошёл
    "share_form",          # точка ключа кворума не того вида
    "shares_few",          # точек мало или они одной точки
    "shares_mismatch",     # ключ кворума не собрался
    "no_secret",           # нет ни точек, ни кода с ящиком, ни ключа пакета
    "input",               # вход процесса не прочитан, не по форме, аргументы не те
    "store",               # хранилище гостя не пустое или не прочитано
    "pkg_missing",         # пакета нет
    "pkg_form",            # пакет не того формата, отпечатка или поколения
    "pkg_part",            # в пакете нет обязательной части
    "journal",             # журнал не применён
    "token",               # в части бота нет токена или он не того вида
    "no_admin",            # в базе основы нет администратора или у него нет привязки Telegram (до подъёма зоны)
    "replica",             # реплика пуста или не открылась
    "zone",                # зона не поднялась
    "dns_manual",          # DNS-запись основы — вручную: автоматическая смена невозможна
    "dns_provider",        # провайдер DNS отказал
    "record_timeout",      # обновление записи не подтвердилось за срок
    "record_fact",         # факт записи не подтвердился за 30 минут
    "other",               # непредвиденный отказ (текст системы — отдельно)
]
# «код не подошёл» — попытка в счёт
CODE_WRONG: Final[frozenset[str]] = frozenset({"key_timeout", "key_form", "wrong_key", "code_wrong"})

# почему приём сейчас не начнётся: busy — зона
# занята; not_home — мои пользователи не на этом сервере; not_ready — готовность выключена; direction — направление
# «к себе» не готово (данные `Direction`); no_data — данных для переезда нет (или ящика кода этого поколения);
# manual_dns — DNS-запись основы вручную; damper — пауза 2 минуты после отказа открытия; interval — между
# автоматическими переездами меньше `reserve.min_interval_minutes`; code_closed — приём аварийного кода закрыт
TakeBlock = Literal["busy", "not_home", "not_ready", "direction", "no_data", "manual_dns", "damper", "interval",
                    "code_closed"]

# ── настройки ────────────────────────────────────────────────────────────────
# `reserve.suspect_seconds` ниже планки «такт + keepalive» не исполняется — планка остаётся правилом сессии.
# `reserve.quorum.*`, `reserve.rf_block_minutes` объявляет
# `agent/quorum` (собираются здесь), `reserve.tg_pool_*` — `channels.telegram`.
_F: Final = "agent/reserve.yaml"
READY: Final = Setting("reserve.ready", False, Limits("bool"), _F, screen=True)
RETURN: Final = Setting("reserve.return", "immediate", Limits("str", choices=("immediate", "button")), _F, screen=True)
RF_VIA_MINE: Final = Setting("reserve.rf_via_mine", True, Limits("bool"), _F, screen=True)
PAIR_CIDR: Final = Setting("reserve.pair_cidr", "10.99.98.0/30", Limits("str", form="net4"), _F, hot=False)
PAIR_PORT: Final = Setting("reserve.pair_port", 47101, Limits("int", 1, 65535), _F, hot=False)
CHANNEL_PORT: Final = Setting("reserve.pair_channel_port", 8788, Limits("int", 1, 65535), _F, hot=False)
ZONE_CIDR: Final = Setting("reserve.zone_cidr", "169.254.77.0/30", Limits("str", form="net4"), _F, hot=False)
ZONE_RF_CIDR: Final = Setting("reserve.zone_rf_cidr", "169.254.77.4/30", Limits("str", form="net4"), _F, hot=False)
ZONE_TG_CIDR: Final = Setting("reserve.zone_tg_cidr", "169.254.77.8/30", Limits("str", form="net4"), _F, hot=False)
ZONE_POOL: Final = Setting("reserve.zone_pool", "169.254.96.0/19", Limits("str", form="net4"), _F, hot=False)
RSV_CIDRS: Final = Setting("reserve.rsv_cidrs", ("10.99.97.0/30", "10.99.97.4/30"), Limits("list"), _F, hot=False)
SUSPECT_S: Final = Setting("reserve.suspect_seconds", 40, Limits("int", 5, 3600), _F)
PROBE_S: Final = Setting("reserve.probe_seconds", 15, Limits("int", 5, 600), _F)
ASK_S: Final = Setting("reserve.ask_seconds", 60, Limits("int", 5, 3600), _F)
NOTIFY_ONLINE_MIN: Final = Setting("reserve.notify_online_minutes", 15, Limits("int", 1, 1440, unit="min"), _F)
PKG_MIN: Final = Setting("reserve.pkg_minutes", 30, Limits("int", 1, 1440, unit="min"), _F)
MIN_INTERVAL_MIN: Final = Setting("reserve.min_interval_minutes", 30, Limits("int", 0, 1440, unit="min"), _F)
HEALTHY_S: Final = Setting("reserve.healthy_seconds", 300, Limits("int", 10, 86_400), _F)
RELAY_IDLE_H: Final = Setting("reserve.relay_idle_hours", 2, Limits("int", 1, 168, unit="h"), _F)
RELAY_MAX_D: Final = Setting("reserve.relay_max_days", 7, Limits("int", 1, 60, unit="d"), _F)
SETTINGS: Final = (READY, RETURN, RF_VIA_MINE, PAIR_CIDR, PAIR_PORT, CHANNEL_PORT, ZONE_CIDR, ZONE_RF_CIDR,
                   ZONE_TG_CIDR, ZONE_POOL, RSV_CIDRS, SUSPECT_S, PROBE_S, ASK_S, NOTIFY_ONLINE_MIN, PKG_MIN,
                   MIN_INTERVAL_MIN, HEALTHY_S, RELAY_IDLE_H, RELAY_MAX_D) + QUORUM_SETTINGS

__all__ = ["AfterVersion", "AwayVerdict", "AwayWhy", "BARRING", "BUSY", "Busy", "CODE_WRONG", "Count",
           "DropRefusal", "Epoch", "EpisodeId", "EvictRefusal", "FenceWhy", "ForceRefusal", "GUEST_ONLY", "Gate", "Host",
           "MergeWhy", "MoveFail", "MoveRefusal", "NO_LINK", "NO_PAIR", "OpenFail", "PAIRED", "PeerName",
           "PultRefusal", "RearmRefusal", "RecordRefusal", "ReturnRefusal", "SERVER_ONLY", "SETTINGS", "Standing",
           "TakeBlock", "UnpairRefusal", "Version", "Waiting", "Writer"]
