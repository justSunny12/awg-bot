"""model.py — типы договора модуля quorum: цифры времени, состав и счёт, решения машин, правило зондов.

Линия `l` — сторона пары (`a` — пригласивший, `b` — принявший); лидер линии — хост, несущий её пользователей;
кандидат — второй сервер; голосующие — ансамбль без лидера, v = n − 1, порог t = ⌊v/2⌋ + 1.

Модуль чистый: ни сети, ни базы, ни часов, ни значений настроек. Он не модуль диспетчера и не строка сборки ролей:
его объявления настроек (`SETTINGS`) собирает `reserve.model.SETTINGS` (на шлюзе цифры приходят разделом `quorum`
документа — `Timing.of`, настроек кворума у шлюза нет). Импортируют договор: `agent/reserve`, `agent/gw/reserve`,
`agent/peers` и `agent/firewall` (правило зондов — чистые функции ниже).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal, Sequence

from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node
from awgbot.agent.wire.quorum.probe import View
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.agent.wire.quorum.words import DEFAULT_PORT
from awgbot.proto.types import IfAddr4, Net4

# ── цифры времени ────────────────────────────────────────────────────────────
TimingRule = Literal[
    "up",            # up_seconds < yes_window_seconds + down_seconds + такт + 15
    "yes_window",    # yes_window_seconds < 1,4·probe_seconds + 15
    "rf_block",      # rf_block_minutes·60 ≤ up_seconds
    "no",            # no_seconds < 2·probe_seconds
    "down_rf",       # T_down_rf ≤ 0
    "tie",           # tie_minutes·60 ≤ up_seconds
    "probe_port",    # probe_seconds < 5 или порт вне 1…65535
    "grace",         # grace_seconds < 1,4·probe_seconds + reply
    "pledge",        # pledge_minutes < 1
    "below_tick",    # unfence, ask_repeat, pause или tie_clear меньше такта
]


@dataclass(frozen=True)
class TimingFault:
    """Связка цифр нарушена: правило, ключ настройки, что есть и что нужно (целые секунды)."""
    rule: TimingRule
    key: str
    have: int
    need: int


@dataclass(frozen=True)
class Timing:
    probe_s: int = 15             # интервал пробы P (± 40 %)
    reply_s: int = 3              # ответа нет за — пропуск
    resend_s: int = 5             # досылка после пропуска
    resend_n: int = 2
    no_s: int = 45                # «не вижу» T_no
    yes_window_s: int = 40        # окно «да» у лидера W
    down_s: int = 20              # лишение кворума T_down
    unfence_s: int = 30           # возврат к лидерству U
    up_s: int = 100               # решение кандидата T_up
    rf_block_s: int = 900         # кандидат сам видит лидера T_up_rf
    ask_repeat_s: int = 30        # повтор опроса qask (± 40 %)
    pledge_s: int = 600           # обязательство «нет» — не дольше
    tie_s: int = 180              # ничья T_tie
    tie_clear_s: int = 60         # отбой ничьей
    grace_s: int = 120            # окно прежнего поколения
    pause_s: int = 300            # плановая пауза лидера — не дольше
    tick_s: int = 5
    port: int = DEFAULT_PORT

    @property
    def fresh_s(self) -> int: ...           # ⌈1,4·P⌉

    @property
    def start_quiet_s(self) -> int: ...     # max(pause_s, yes_window_s, down_s)

    @property
    def down_rf_s(self) -> int: ...         # rf_block_s − (up_s − down_s)

    def fault(self) -> TimingFault | None:
        """Связка цифр: `None` — сходятся. Главное свойство — «лидер останавливается раньше, чем кандидат начинает»:
        нарушено — кворум линии не включается."""

    @classmethod
    def of(cls, digits: TimingDigits | None, port: int = DEFAULT_PORT) -> "Timing":
        """Из формы провода (раздел `quorum` документа шлюза, `st.quo.tm`) или значений настроек; нет — умолчания;
        значение не целое — умолчание поля."""

    def digits(self) -> TimingDigits: ...


# ── состав и счёт ────────────────────────────────────────────────────────────
def threshold(v: int) -> int:
    """Строгое большинство от v."""


def majority(k: int, v: int) -> bool:
    """k строго больше половины v."""


def half_or_more(k: int, v: int) -> bool: ...


@dataclass(frozen=True)
class Members:
    """Состав линии с правилами: кто голосует о лидере, порог, возможны ли решения по голосам."""
    form: MembersForm

    @property
    def gateways(self) -> tuple[Node, ...]: ...

    def voters(self, leader: Node) -> tuple[Node, ...]:
        """Ансамбль без лидера; лидер не в составе — `ValueError`."""

    def v(self, leader: Node) -> int: ...

    def t(self, leader: Node) -> int: ...

    @property
    def enabled(self) -> bool:
        """Хотя бы один шлюз (v ≥ 2): без него зонд и счёт есть, решений нет."""


# no_gateways — шлюзов-голосующих нет; not_acked — второй сервер не подтвердил состав; keys — ключи переезда не
# подтверждены; timing — связка цифр (`rule`); overlap — подсеть пользователей пересекает блок зондов (`net`);
# slot — номер слота выше предела адресного плана (`slot`); release — у серверов пары разные линии выпуска: сессия
# пары закрыта словом `need_release` — кворум обеих линий выключен, пока линии не сравняются
OffCode = Literal["no_gateways", "not_acked", "keys", "timing", "overlap", "slot", "release"]


@dataclass(frozen=True)
class Off:
    """Почему кворум линии не включён."""
    code: OffCode
    rule: TimingRule | None = None
    net: Net4 | None = None
    slot: int | None = None

    def wire(self) -> str:
        """`код` или `код:аргумент` — так причина едет в `st.quo.why`."""

    @classmethod
    def parse(cls, word: str) -> "Off | None": ...


def off_reasons(m: Members | None, *, acked: bool, timing: TimingFault | None = None,
                overlaps: tuple[Net4, ...] = (), big_slots: tuple[int, ...] = (), keys_ok: bool = True,
                line_differs: bool = False) -> tuple[Off, ...]:
    """Пусто — включён. `line_differs` — сессия пары закрыта словом `need_release` (`SessionView.line_peer`): причина
    `release`; лидер не огораживается, кандидат не решает, окна кода по голосам нет."""


# ── решения машин ────────────────────────────────────────────────────────────
ProbeVerdict = Literal["count", "adopt", "ignore"]   # в счёт / эпоха пробы больше моей / чужая линия или узел
LeaderStep = Literal["hold", "fence", "unfence"]


@dataclass(frozen=True)
class Ask:
    nodes: tuple[Node, ...]                # кого опросить `qask`


@dataclass(frozen=True)
class Rel:
    """Большинства «нет» больше нет или решение не прошло предусловия: `qrel` голосующим."""


@dataclass(frozen=True)
class Take:
    """«Нет» больше половины держится срок: забираю."""


@dataclass(frozen=True)
class Tie:
    over: bool = False                     # ничья объявлена / ничьей нет дольше срока отбоя


CandidateStep = Ask | Rel | Take | Tie


@dataclass(frozen=True)
class ProbeDue:
    """Пора слать пробу."""


@dataclass(frozen=True)
class Viewed:
    view: Literal["see", "sus", "uns"]     # взгляд сменился: `qview` кандидату и копия лидеру


@dataclass(frozen=True)
class Adopt:
    epoch: int                             # ответ с эпохой больше известной


@dataclass(frozen=True)
class Unpledged:
    """Срок обязательства «нет» вышел или линия ушла за его эпоху."""


VoterStep = ProbeDue | Viewed | Adopt | Unpledged


@dataclass(frozen=True)
class Tally:
    """Счёт для показа: кто «да», кто «нет», кто молчит."""
    yes: tuple[Node, ...]
    no: tuple[Node, ...]
    silent: tuple[Node, ...]


# ── правило зондов (чистые функции; берут `peers`, `firewall`, `reserve`) ─────
def is_probe_peer(iface_addrs: Sequence[IfAddr4], allowed: Sequence[str]) -> bool:
    """Пир интерфейса — зонд кворума, а не устройство: разрешённые адреса в блоке зондов, и правило зондов на этом
    интерфейсе действует."""


def user_subnet(iface_addrs: Sequence[IfAddr4]) -> Net4 | None:
    """Подсеть пользователей интерфейса: первый адрес вне блока зондов; нет такого — `None`."""


def probe_rule_on(iface_addrs: Sequence[IfAddr4]) -> bool:
    """Правило зондов действует на интерфейсе: его подсети пользователей с блоком зондов не пересекаются."""


# ── настройки (собирает `reserve.model.SETTINGS`) ────────────────────────────
# Пределы — по отдельности; связка — `Timing.fault()`.
_F: Final = "agent/reserve.yaml"
PORT: Final = Setting("reserve.quorum.port", DEFAULT_PORT, Limits("int", 1, 65535), _F, hot=False)
PROBE_S: Final = Setting("reserve.quorum.probe_seconds", 15, Limits("int", 5, 300), _F)
NO_S: Final = Setting("reserve.quorum.no_seconds", 45, Limits("int", 10, 3600), _F)
YES_WINDOW_S: Final = Setting("reserve.quorum.yes_window_seconds", 40, Limits("int", 10, 3600), _F)
DOWN_S: Final = Setting("reserve.quorum.down_seconds", 20, Limits("int", 5, 3600), _F)
UP_S: Final = Setting("reserve.quorum.up_seconds", 100, Limits("int", 20, 86_400), _F)
UNFENCE_S: Final = Setting("reserve.quorum.unfence_seconds", 30, Limits("int", 5, 3600), _F)
ASK_REPEAT_S: Final = Setting("reserve.quorum.ask_repeat_seconds", 30, Limits("int", 5, 3600), _F)
GRACE_S: Final = Setting("reserve.quorum.grace_seconds", 120, Limits("int", 5, 3600), _F)
PAUSE_S: Final = Setting("reserve.quorum.pause_seconds", 300, Limits("int", 5, 86_400), _F)
TIE_CLEAR_S: Final = Setting("reserve.quorum.tie_clear_seconds", 60, Limits("int", 5, 3600), _F)
PLEDGE_MIN: Final = Setting("reserve.quorum.pledge_minutes", 10, Limits("int", 1, 1440, unit="min"), _F)
TIE_MIN: Final = Setting("reserve.quorum.tie_minutes", 3, Limits("int", 1, 1440, unit="min"), _F)
RF_BLOCK_MIN: Final = Setting("reserve.rf_block_minutes", 15, Limits("int", 1, 1440, unit="min"), _F)
SETTINGS: Final = (PORT, PROBE_S, NO_S, YES_WINDOW_S, DOWN_S, UP_S, UNFENCE_S, ASK_REPEAT_S, GRACE_S, PAUSE_S,
                   TIE_CLEAR_S, PLEDGE_MIN, TIE_MIN, RF_BLOCK_MIN)

__all__ = ["Adopt", "Ask", "CandidateStep", "LeaderStep", "Members", "Off", "OffCode", "ProbeDue", "ProbeVerdict",
           "Rel", "SETTINGS", "Take", "Tally", "Tie", "Timing", "TimingFault", "TimingRule", "Unpledged", "View",
           "Viewed", "VoterStep", "half_or_more", "is_probe_peer", "majority", "off_reasons", "probe_rule_on",
           "threshold", "user_subnet"]
