"""model.py — типы сеанса канала пары и гостевого канала шлюзов основы (`session`): данные строки автомата
`session`, снимок фактов, закрытый перечень событий таблицы, тела событий, сроки.

Канал пары — TCP внутри линка пары AWG: пригласивший слушает на своём адресе /30 (порт `reserve.pair_channel_port`),
принявший подключается. Конверт — GL1 (`wire/envelope`), подпись — ключом канала пары (`pair/keys.channel_key`),
повтор отсекают нонсы сессии: нонс стороны — поле конверта `nonce` ПЕРВОГО слова каждой стороны (сеанс кладёт и
снимает его сам; словари слов его не знают), каждое следующее слово подписано нонсом получателя; слово без привязки к
сессии отвергается. Первое слово сессии — `hello{version, line}` (у сопряжения — `pair_hello`); другая линия —
`need_release{need, line}` и закрытие: строка пары и линк остаются, клиент повторяет подключение своим сроком.

Гостевой канал — TCP внутри постоянного линка шлюза основы к зоне этого сервера: шлюз подключается к стороне зоны
(порт канала шлюзов `app.routing.link_channel_port`), подпись — ключом из PSK линка (`wire/keys.guest_key`), слова —
`wire/pair/guest.py`; шлюз другой линии получает `need_release` и не входит.

События таблицы — имена словаря целевой таблицы (`fsm/target/session.tsv`); удаление пары (целевые `button:unpair |
tick:pair_confirm | word:peer_gone`) — событие движка `unpair`. Перечень автомата для движка — `SessionTableEvent`
(событий соседей у `session` нет). Сверх целевой таблицы: `word:need_release` (пара разных линий ждёт, не рвётся) и
`tick:marks` (отметки адреса второй стороны и «где меня видят» — состояние, а не память процесса; строку пишет только
переход).

Отступление от целевой таблицы: такт `tick:gw_links` (отметки «шлюз не видит зону второго сервера», «все не видят» и
их события) идёт при любом состоянии сессии, а не только при `down`. Так было и в выпуске 4.2.0 (такт шёл по одной
паре, сессию не спрашивал): шлюз видит зону второго сервера своим линком, канал пары тут ни при чём, и при открытой
сессии шлюз так же может её не видеть. Целевая таблица назвала только `down`, потому что такты шлюзов при открытой
сессии в записанных трассах не встречались.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.fsm.views import SessionState
from awgbot.agent.reserve.model import Version
from awgbot.agent.wire.ident import Entry
from awgbot.agent.wire.pair.st import InBy, InKind, InTg, InWord, OutWord, St, StKeep
from awgbot.proto.types import Addr4, Bytes, Max, Min, Moment

# ── сроки (внутри своего линка — не правило «наружу ≤ 10 с») ─────────────────
RECONNECT_S: Final = 300                 # клиент канала пары: шаг переподключения до него, сдвиг ± 40 %
RECONNECT_JITTER: Final = 0.4
ACK_BASE_S: Final = 5                    # эпизодное слово без `ack`: повтор 5·2ⁿ с, не дольше `ACK_MAX_S`, пока сессия
ACK_MAX_S: Final = 60                    # жива
LIVENESS_TICK_S: Final = 5               # такт `reserve.liveness`
ENDPOINT_TICK_S: Final = 15              # такт `reserve.endpoint` (локальное чтение ядра), сдвиг 6 с
SEEN_FRESH_S: Final = 180                # рукопожатие линка пары свежее — адрес второй стороны годится
SEEN_TWICE_S: Final = 2 * 75             # «тот же адрес два такта подряд»: прежнее наблюдение старше — счёт заново
GW_DOWN_S: Final = 10 * 60               # шлюз основы не видит зону дольше — отметка «не видит» (событие по шлюзу)
ADDR_REPEAT_S: Final = 600               # подсказка адреса шлюзам основы — повтор, пока адрес свежий, ± 40 %
GW_UNKNOWN_KINDS: Final = 32             # незнакомых видов гостевого канала за сессию — строкой журнала, не больше
# планка порога подозрения живости: верхний край keepalive линка пары («25–35 с») плюс такт — тишина короче бывает и у
# живого линка; `reserve.suspect_seconds` ниже планки не исполняется
KEEPALIVE_MAX_S: Final = 35
SUSPECT_FLOOR_S: Final = KEEPALIVE_MAX_S + LIVENESS_TICK_S

SessionTableEvent = Literal[
    "word:session_opened",               # сессия открыта: у слушателя — первое подписанное его нонсом слово после
                                         # `hello`, у клиента — первый `st` слушателя (тело — `Opened`)
    "word:session_closed",               # сокет сессии закрыт (тело — `Closed`)
    "word:need_release",                 # сессия закрыта словом `need_release` — своим или второй стороны (тело —
                                         # `LineApart`)
    "word:st",                           # `st` второй стороны при паре (тело — `wire.pair.st.St`)
    "start:session_reset",               # шаг старта модуля: сессии нет, `st` второй стороны устарело
    "tick:liveness",                     # такт живости линка пары (тело — `Liveness`)
    "tick:gw_links",                     # такт: свои шлюзы и зона второго сервера (тело — `GwLinks`)
    "tick:marks",                        # отметки адреса: где видели вторую сторону, о каком её адресе сказано, где
                                         # меня видят (тело — `Marks`; события адреса сеанс выпускает той же
                                         # транзакцией)
]
SESSION_STATES: Final[tuple[SessionState, ...]] = ("down", "up")


@dataclass(frozen=True)
class SeenEp:
    """Где ядро видело вторую сторону в прошлый такт «запомнить адрес» (адрес:порт, когда, счётчик приёма): тот же
    адрес два такта подряд и рост приёма между ними — адрес пишется в конфиг линка. Состояние, а не память процесса:
    перезапуск между тактами счёт не обнуляет, если запись моложе `SEEN_TWICE_S`."""
    ep: Annotated[str, Max(64)]
    at: Moment
    rx: Bytes


@dataclass(frozen=True)
class SelfSeen:
    """Где меня видит вторая сторона (`st.you`) против собственного адреса: последнее `you`, совпадало ли, о каком
    адресе уже сказано; то же по слову шлюза (`gw_ip` при собственном `gw_own`) — отметка «сказано» общая. «Один раз
    на адрес» — в пределах одного расхождения: `you` снова совпал — отметка «сказано» снимается, и следующее
    расхождение (хоть с тем же адресом) говорится снова."""
    you: Addr4 | None
    ok: bool
    told: Addr4 | None
    gw_ip: Addr4 | None = None
    gw_own: Addr4 | None = None


@dataclass(frozen=True)
class SessionData:
    """Данные строки `session`: последнее `st` второй стороны типом (`None` — не сказала) и когда принято;
    `stale` — `st` устарело (после старта и при «нет связи»: первое `st` снимет); выпуск и линия из первого слова её
    последней сессии; `opened` — когда открыта нынешняя сессия (ставит каждое открытие, и то, что сменило живую
    сессию: по нему соседи узнают новую сессию); `line_peer` — линия второй стороны, когда сессия закрыта словом `need_release` (пусто — линии
    одни; снимает первая сессия одной линии); `closed_release` — когда закрыта так (срок рычага `too_soon` — от
    него); `down_since` — с какого момента второй сервер «нет связи»; адрес второй стороны («запомнить адрес»), о
    каком адресе сказано событием; где меня видит вторая сторона; шлюзы основы, не видящие зону второго сервера
    (`gw_down`), и сказано ли «все не видят»."""
    peer_st: St | None = None
    peer_st_at: Moment | None = None
    stale: bool = True
    peer_version: Version = ""
    peer_line: Version = ""
    opened: Moment | None = None
    line_peer: Version = ""
    closed_release: Moment | None = None
    down_since: Moment | None = None
    seen_ep: SeenEp | None = None
    ep_told: Addr4 | None = None
    self_seen: SelfSeen | None = None
    gw_down: Annotated[tuple[Annotated[int, Min(1), Max(253)], ...], Max(64)] = ()
    gw_all_down: bool = False


@dataclass(frozen=True)
class SessionFacts:
    """Снимок фактов `session`: пара есть (`pair/store`), подтверждена ли первой сессией (`PairView.confirmed`),
    идёт ли сопряжение (сессия пары тогда не ведётся), собственный адрес сервера сейчас (`api.OwnAddr`; не
    определился — `None`)."""
    paired: bool
    confirmed: bool
    pairing: bool
    own: Addr4 | None


# ── тела событий ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Opened:
    """Тело `word:session_opened`: выпуск и линия второй стороны из её первого слова (одной линии с этой)."""
    version: Version
    line: Version


@dataclass(frozen=True)
class Closed:
    """Тело `word:session_closed`: почему закрыта — сокет (`socket`), живость дошла до «нет связи» (`down`), порча
    слова (`wire`: незнакомый вид, не та сторона, не по форме, не та подпись — сессия рвётся)."""
    why: Literal["socket", "down", "wire"]


@dataclass(frozen=True)
class LineApart:
    """Тело `word:need_release`: линия и выпуск второй стороны (её первое слово или её `need_release`), старшая из
    двух (`need`) и кто сказал слово (`mine` — эта сторона ответила им на первое слово второй); `name` — имя из
    первого слова второй стороны, если оно читается (пусто — не узнано)."""
    version: Version
    line: Version
    need: Version
    mine: bool
    name: str = ""


@dataclass(frozen=True)
class Liveness:
    """Тело `tick:liveness`: шаг машины живости линка пары (`wire/live`) по счётчику приёма (`peers.link_live`):
    `down` — тишина дольше `reserve.suspect_seconds` (не ниже планки keepalive + 5) и проба без ответа
    `reserve.probe_seconds`; `up` — признак жизни после `down` (рост приёма, слово, ответ на пробу); `same` — без
    перемен."""
    step: Literal["same", "up", "down"]


@dataclass(frozen=True)
class Marks:
    """Тело `tick:marks`: где видели вторую сторону (`seen_ep`), о каком её адресе сказано (`ep_told`), где меня видят
    (`self_seen`) — целиком, как их решил сеанс в своей транзакции."""
    seen_ep: SeenEp | None
    ep_told: Addr4 | None
    self_seen: SelfSeen | None


@dataclass(frozen=True)
class GwLinks:
    """Тело `tick:gw_links`: свои шлюзы (слоты своей линии), которые дольше `GW_DOWN_S` не видят зону второго
    сервера (по их снимку), и все ли так."""
    down: Annotated[tuple[Annotated[int, Min(1), Max(253)], ...], Max(64)]
    all_down: bool


# почему адрес второго сервера не записан руками (`peer_addr_put`): invalid — не «адрес[:порт]»; no_pair — пары нет;
# rekey — идёт смена ключей линка (повторить позже); host — служба хоста отказала
EndpointRefusal = Literal["invalid", "no_pair", "rekey", "host"]


class EndpointRefused(Exception):
    def __init__(self, why: EndpointRefusal, detail: str = "") -> None:
        super().__init__(why)
        self.why: EndpointRefusal = why
        self.detail = detail


# ── части слова `st`, которые собирают подпакеты (сборщик — одна функция сессии) ──
@dataclass(frozen=True)
class StAbout:
    """Что сервер говорит о себе: готовность, имя, поколение AWG, порты пользователей, собственный адрес, свой
    администратор описателем (`identity.admin`), открывал ли бот этого сервера администратор второго
    (`Binding.seen_by` против `channels.telegram.adapter().number`), есть ли шлюз своей линии, стоит ли оболочка
    зоны с выходом шлюзов основы в Telegram (`tg_path`), устройств на связи, памяти доступно (0 — не узнать)."""
    ready: bool
    name: Annotated[str, Max(64)]
    gen: int
    ports: Annotated[tuple[int, ...], Max(4)]
    host: Annotated[str, Max(253)]
    admin: Annotated[tuple[Entry, ...], Max(16)]
    admin_opened: bool
    gw: bool
    tg_path: bool
    online: Annotated[int, Min(0)]
    mem_free: Annotated[int, Min(0)]


@dataclass(frozen=True)
class StMoves:
    """Проекции автоматов хода для `st`: `out` (`out` и `back`), `inn` (`in`), идущий эпизод, вид и чем открыт
    приём, бот второй стороны у меня, что не доделано после смены записи, здоров ли дольше
    `reserve.healthy_seconds` и можно ли вернуть «сразу», пульт (Telegram моего бота у меня, пользователи у второй
    стороны — с какого момента)."""
    out: OutWord
    inn: InWord
    ep: Annotated[str, Max(16)]
    healthy: bool
    can_return: bool
    in_kind: InKind | None = None
    in_by: InBy | None = None
    in_tg: InTg | None = None
    in_keep: StKeep | None = None
    tg_pult: Moment | None = None


@dataclass(frozen=True)
class GwPeer:
    """Шлюз основы на гостевом канале: слот у основы, выпуск и линия из его `hello`, с какого момента на связи."""
    slot: Annotated[int, Min(1), Max(253)]
    version: Version
    line: Version
    since: Moment


__all__ = ["ACK_BASE_S", "ACK_MAX_S", "ADDR_REPEAT_S", "Closed", "ENDPOINT_TICK_S", "EndpointRefusal",
           "EndpointRefused", "GW_DOWN_S", "GW_UNKNOWN_KINDS", "GwLinks", "GwPeer", "KEEPALIVE_MAX_S",
           "LIVENESS_TICK_S", "LineApart", "Liveness", "Marks", "Opened", "RECONNECT_JITTER", "RECONNECT_S",
           "SEEN_FRESH_S", "SEEN_TWICE_S", "SESSION_STATES", "SUSPECT_FLOOR_S", "SeenEp", "SelfSeen", "SessionData",
           "SessionFacts", "SessionTableEvent", "StAbout", "StMoves"]
