"""model.py — типы договора модуля quorum: цифры времени, состав и счёт, решения машин, правило зондов.

Линия `l` — сторона пары (`a` — пригласивший, `b` — принявший); лидер линии — хост, несущий её пользователей;
кандидат — второй сервер; голосующие — ансамбль без лидера, v = n − 1, порог t = ⌊v/2⌋ + 1.

Модуль чистый: ни сети, ни базы, ни часов, ни значений настроек. Он не модуль диспетчера и не строка сборки ролей:
его объявления настроек (`SETTINGS`) собирает `reserve.model.SETTINGS` (на шлюзе цифры приходят разделом `quorum`
документа — `Timing.of`, настроек кворума у шлюза нет). Импортируют договор: `agent/reserve`, `agent/gw/reserve`,
`agent/peers` и `agent/firewall` (правило зондов — чистые функции ниже).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal, Sequence, cast, get_args

from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node, is_server
from awgbot.agent.wire.quorum.probe import View
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.agent.wire.quorum.words import DEFAULT_PORT
from awgbot.proto.types import SHAPES, IfAddr4, Net4

_SLOT: Final = re.compile(r"[0-9]{1,2}")            # номер слота в причине `slot:N`

# ── цифры времени ────────────────────────────────────────────────────────────
TimingRule = Literal[
    "up",            # up_seconds < yes_window_seconds + down_seconds + такт + 7 (лидер огорожен раньше самого
                     # раннего решения: окно «да», срок лишения, запасной путь тактом, запас)
    "yes_window",    # yes_window_seconds < ⌈1,4·probe_seconds⌉ + reply + 3 (интервал пробы + ответ + запас)
    "vote",          # vote_seconds < 2·⌈1,4·ask_repeat_seconds⌉ + reply (один потерянный круг не рвёт окно узла)
    "pledge",        # pledge_seconds < vote_seconds + confirm + 5 (покрывает годность голоса и подтверждение)
    "tie",           # tie_seconds ≤ up_seconds
    "probe_port",    # probe_seconds < 5 или порт вне 1…65535
    "below_tick",    # down, unfence, pause или tie_clear меньше такта
]


@dataclass(frozen=True)
class TimingFault:
    """Связка цифр нарушена: правило, ключ, что есть и что нужно (целые секунды). `key` — имя цифры формы провода
    (`TimingDigits`: `up_seconds`, `vote_seconds`…; оно же последняя часть ключа настройки `reserve.quorum.…`), у
    порта ответчика — `port`."""
    rule: TimingRule
    key: str
    have: int
    need: int


@dataclass(frozen=True)
class Timing:
    """Цифры времени линии. Настройками (и формой провода `TimingDigits`) едут одиннадцать; остальные — постоянные
    правила: у лидера, кандидата и голосующих одной линии они обязаны совпадать по построению."""
    probe_s: int = 15             # интервал пробы P (± 40 %)
    reply_s: int = 3              # ответа нет за — пропуск
    resend_s: int = 4             # досылка — через столько от отправки предыдущей пробы
    resend_n: int = 2             # досылок; пропуск после последней — «не вижу»
    uns_steps_s: tuple[int, ...] = (4, 8, 16)     # из «не вижу»: шаг первых проб, дальше обычный интервал
    yes_window_s: int = 27        # окно «да» у лидера W; столько же свежа отметка удержания
    down_s: int = 15              # лишение кворума T_down
    unfence_s: int = 30           # возврат к лидерству U
    up_s: int = 55                # окно «нет» узла у кандидата T_up
    ask_repeat_s: int = 4         # быстрый круг опроса `qask` (± 40 %, целыми секундами: 2…6)
    ask_slow_s: int = 30          # редкий круг опроса (± 40 %): решение сейчас невозможно
    vote_s: int = 15              # голос годен столько от выдачи опроса
    pledge_s: int = 30            # обязательство «нет» — столько от последнего «нет»
    confirm_s: int = 10           # срок подтверждения «забираю»
    hold_gap_s: int = 10          # подтверждение — не раньше up_s + столько после своей отметки удержания
    tie_s: int = 90               # ничья T_tie
    tie_clear_s: int = 60         # отбой ничьей
    pause_s: int = 300            # плановая пауза лидера — не дольше
    tick_s: int = 5               # такт — запасной путь: сроки исполняются побудкой (`deadline` машин)
    port: int = DEFAULT_PORT

    @property
    def fresh_s(self) -> int:               # ⌈1,4·P⌉
        return (14 * self.probe_s + 9) // 10            # в целых: 1.4 * 15 в плавающей — 21.000…04

    @property
    def detect_s(self) -> int:
        """От отправки пробы до «не вижу» по третьему пропуску: reply + resend_n·resend (11 с). Досылки несут `sus`,
        поэтому последняя проба со взглядом `see` ушла не позже чем за столько до «не вижу»."""
        return self.reply_s + self.resend_n * self.resend_s

    @property
    def no_s(self) -> int:
        """Запасной срок «не вижу» от последнего ответа: ⌈1,4·P⌉ + detect (32 с). Основной путь — третий пропуск
        подряд; срок — мера молчания под паузой лидера и после слепоты своего сокета."""
        return self.fresh_s + self.detect_s

    @property
    def hold_s(self) -> int:
        """Кандидат не просит подтверждения раньше чем через столько после своей последней отметки удержания (и
        после своего старта): up + hold_gap (65 с) — лидер, державшийся отметкой, к этому сроку огорожен."""
        return self.up_s + self.hold_gap_s

    @property
    def start_quiet_s(self) -> int:         # max(pause_s, yes_window_s, down_s)
        return max(self.pause_s, self.yes_window_s, self.down_s)

    def fault(self) -> TimingFault | None:
        """Связка цифр: `None` — сходятся. Главное свойство — «лидер останавливается раньше, чем кандидат начинает»:
        нарушено — кворум линии не включается."""
        from awgbot.agent.quorum import _rules
        return _rules.fault(self)

    @classmethod
    def of(cls, digits: TimingDigits | None, port: int = DEFAULT_PORT) -> "Timing":
        """Из формы провода (раздел `quorum` документа шлюза, `st.quo.tm`) или значений настроек; значение не целое —
        умолчание поля. `digits is None` — умолчания: так собирает сервер, у которого значений настроек ещё нет;
        шлюз с разделом без цифр машину не собирает вовсе — он не голосует (`TimingDigits.from_dict`)."""
        d = cls(port=port if isinstance(port, int) and not isinstance(port, bool) else DEFAULT_PORT)
        if digits is None:
            return d

        def num(v: object, default: int) -> int:
            return v if isinstance(v, int) and not isinstance(v, bool) else default

        g = digits
        return cls(probe_s=num(g.probe_seconds, d.probe_s), yes_window_s=num(g.yes_window_seconds, d.yes_window_s),
                   down_s=num(g.down_seconds, d.down_s), up_s=num(g.up_seconds, d.up_s),
                   unfence_s=num(g.unfence_seconds, d.unfence_s), ask_repeat_s=num(g.ask_repeat_seconds, d.ask_repeat_s),
                   vote_s=num(g.vote_seconds, d.vote_s), pledge_s=num(g.pledge_seconds, d.pledge_s),
                   pause_s=num(g.pause_seconds, d.pause_s), tie_s=num(g.tie_seconds, d.tie_s),
                   tie_clear_s=num(g.tie_clear_seconds, d.tie_clear_s), port=d.port)

    def digits(self) -> TimingDigits:
        return TimingDigits(probe_seconds=self.probe_s, yes_window_seconds=self.yes_window_s,
                            down_seconds=self.down_s, up_seconds=self.up_s, unfence_seconds=self.unfence_s,
                            ask_repeat_seconds=self.ask_repeat_s, vote_seconds=self.vote_s,
                            pledge_seconds=self.pledge_s, pause_seconds=self.pause_s, tie_seconds=self.tie_s,
                            tie_clear_seconds=self.tie_clear_s)


# ── состав и счёт ────────────────────────────────────────────────────────────
def threshold(v: int) -> int:
    """Строгое большинство от v."""
    return int(v) // 2 + 1


def majority(k: int, v: int) -> bool:
    """k строго больше половины v."""
    return 2 * int(k) > int(v)


def half_or_more(k: int, v: int) -> bool:
    return 2 * int(k) >= int(v)


@dataclass(frozen=True)
class Ensemble:
    """Голосующие одного состава линии (состав без лидера) под его поколением. Машины считают по ансамблю:
    действующему, а пока предложенный состав не вступил в силу — по действующему и предложенному, по каждому
    отдельно («да» не меньше половины там и там; «нет» больше половины там и там). Голос узла идёт в счёт каждого
    ансамбля, где узел есть."""
    g: int
    voters: tuple[Node, ...]

    @property
    def v(self) -> int:
        return len(self.voters)


@dataclass(frozen=True)
class Members:
    """Состав линии с правилами: кто голосует о лидере, порог, возможны ли решения по голосам."""
    form: MembersForm

    @property
    def gateways(self) -> tuple[Node, ...]:
        return tuple(m for m in self.form.members if not is_server(m))

    def voters(self, leader: Node) -> tuple[Node, ...]:
        """Ансамбль без лидера; лидер не в составе — `ValueError`."""
        if leader not in self.form.members:
            raise ValueError("leader")
        return tuple(m for m in self.form.members if m != leader)

    def ensemble(self, leader: Node) -> Ensemble:
        """Ансамбль этого состава для машин; лидер не в составе — `ValueError`."""
        return Ensemble(int(self.form.g), self.voters(leader))

    def v(self, leader: Node) -> int:
        return len(self.voters(leader))

    def t(self, leader: Node) -> int:
        return threshold(self.v(leader))

    @property
    def enabled(self) -> bool:
        """Хотя бы один шлюз (v ≥ 2): без него зонд и счёт есть, решений нет."""
        return bool(self.gateways)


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
        if self.code == "timing" and self.rule is not None:
            return f"timing:{self.rule}"
        if self.code == "overlap" and self.net is not None:
            return f"overlap:{self.net}"
        if self.code == "slot" and self.slot is not None:
            return f"slot:{int(self.slot)}"
        return self.code

    @classmethod
    def parse(cls, word: str) -> "Off | None":
        """Обратное `wire()`; код вне перечня или аргумент не по форме (правило вне `TimingRule`, сеть не IPv4 CIDR,
        слот не число, лишний аргумент) — `None`."""
        code, _, arg = str(word or "").partition(":")
        if code not in get_args(OffCode):
            return None
        off_code = cast(OffCode, code)
        if code == "timing":
            return cls(off_code, rule=cast(TimingRule, arg)) if arg in get_args(TimingRule) else None
        if code == "overlap":
            return cls(off_code, net=Net4(arg)) if SHAPES[Net4](arg) else None
        if code == "slot":
            return cls(off_code, slot=int(arg)) if _SLOT.fullmatch(arg) else None
        return cls(off_code) if not arg else None


def off_reasons(m: Members | None, *, acked: bool, timing: TimingFault | None = None,
                overlaps: tuple[Net4, ...] = (), big_slots: tuple[int, ...] = (), keys_ok: bool = True,
                line_differs: bool = False) -> tuple[Off, ...]:
    """Пусто — включён. Порядок причин (как в 4.2.0): `no_gateways` (состава нет — `m is None`; состав из двух
    серверов без шлюзов — не причина, а v < 2 без решений), `not_acked`, `keys`, `timing`, `overlap` по сетям,
    `slot` по слотам, `release` последней. `line_differs` — сессия пары закрыта словом `need_release`
    (`SessionView.line_peer`): причина `release`; лидер не огораживается, кандидат не решает, окна кода по голосам
    нет."""
    out: list[Off] = []
    if m is None:
        out.append(Off("no_gateways"))
    if not acked:
        out.append(Off("not_acked"))
    if not keys_ok:
        out.append(Off("keys"))
    if timing is not None:
        out.append(Off("timing", rule=timing.rule))
    out.extend(Off("overlap", net=net) for net in overlaps)
    out.extend(Off("slot", slot=int(slot)) for slot in big_slots)
    if line_differs:
        out.append(Off("release"))
    return tuple(out)


# ── решения машин ────────────────────────────────────────────────────────────
# в счёт (и проба с эпохой меньше моей: её «да» не засчитается, но взгляд узла запомнен) / эпоха пробы больше моей
# (в отъезде — нет: эпоха не сверяется) / чужая линия или узел вне состава
ProbeVerdict = Literal["count", "adopt", "ignore"]
LeaderStep = Literal["hold", "fence", "unfence"]


@dataclass(frozen=True)
class Ask:
    """Круг опроса `n`: `qask{n}` узлам `nodes` — всем шлюзам линии с живым каналом (и видящим: их «вижу» нужно
    счёту и ничьей). Голос на этот круг годен `vote_s` от выдачи шага."""
    nodes: tuple[Node, ...]
    n: int


@dataclass(frozen=True)
class Confirm:
    """Окна «нет» вышли у большинства: просить подтверждение — `qtake{e, n, how: vote}` шлюзам `nodes` (множество N
    без своего голоса; при повторе — те из N, кто ещё не ответил). Шаг идёт следом за шагом `Ask` того же `tick`,
    `n` — номер этого круга. Эпоху и запись решения ведёт вызывающий."""
    nodes: tuple[Node, ...]
    n: int


@dataclass(frozen=True)
class Take:
    """Подтвердивших вместе со своим голосом больше половины: решение «забираю» принято — к исполнению. `nodes` —
    подтвердившие шлюзы."""
    nodes: tuple[Node, ...]


@dataclass(frozen=True)
class Rel:
    """Решение снято: срок подтверждения вышел, отказ уронил N до половины либо большинство годных «нет» распалось
    в исполнении. `nodes` — все шлюзы, кому шёл `Confirm` этого решения: им `qrel{e}`."""
    nodes: tuple[Node, ...]


@dataclass(frozen=True)
class Tie:
    over: bool = False                     # ничья объявлена / ничьей нет дольше срока отбоя


CandidateStep = Ask | Confirm | Take | Rel | Tie

# ответ голосующего на `qtake`: записываю e + 1 / отказ с причиной слова `qtake_no` (`wire.quorum.words.TakeWhy`)
TakeAnswer = Literal["ok", "seen", "lapsed", "epoch"]


@dataclass(frozen=True)
class ProbeDue:
    """Пора слать пробу."""


@dataclass(frozen=True)
class Viewed:
    view: Literal["see", "sus", "uns"]     # взгляд сменился: `see`, `uns` — `qview` без `n` кандидату и копия
                                           # лидеру; `sus` шлюз словом не говорит (свой голосующий — `set_own`)


@dataclass(frozen=True)
class Adopt:
    epoch: int                             # ответ с эпохой больше известной


@dataclass(frozen=True)
class Unpledged:
    """Срок обязательства «нет» вышел или линия ушла за его эпоху: запись обязательства с диска — прочь."""


VoterStep = ProbeDue | Viewed | Adopt | Unpledged


@dataclass(frozen=True)
class Tally:
    """Счёт для показа: кто «да», кто «нет», кто молчит (у кандидата — по словам немолчащих узлов, правило — в
    протоколе `Candidate`; у обеих машин — по действующему составу)."""
    yes: tuple[Node, ...]
    no: tuple[Node, ...]
    silent: tuple[Node, ...]


# ── правило зондов (чистые функции; берут `peers`, `firewall`, `reserve`) ─────
def is_probe_peer(iface_addrs: Sequence[IfAddr4], allowed: Sequence[str]) -> bool:
    """Пир интерфейса — зонд кворума, а не устройство: разрешённые адреса в блоке зондов, и правило зондов на этом
    интерфейсе действует."""
    from awgbot.agent.quorum import _rules
    return _rules.probe_peer([str(a) for a in iface_addrs], [str(a) for a in allowed])


def user_subnet(iface_addrs: Sequence[IfAddr4]) -> Net4 | None:
    """Подсеть пользователей интерфейса: первый адрес вне блока зондов; нет такого — `None`."""
    from awgbot.agent.quorum import _rules
    net = _rules.first_user_net([str(a) for a in iface_addrs])
    return Net4(net) if net is not None else None


def probe_rule_on(iface_addrs: Sequence[IfAddr4]) -> bool:
    """Правило зондов действует на интерфейсе: его подсети пользователей с блоком зондов не пересекаются."""
    from awgbot.agent.quorum import _rules
    return _rules.rule_on([str(a) for a in iface_addrs])


# ── настройки (собирает `reserve.model.SETTINGS`) ────────────────────────────
# Пределы — по отдельности; связка — `Timing.fault()`.
_F: Final = "agent/reserve.yaml"
PORT: Final = Setting("reserve.quorum.port", DEFAULT_PORT, Limits("int", 1, 65535), _F, hot=False)
PROBE_S: Final = Setting("reserve.quorum.probe_seconds", 15, Limits("int", 5, 300), _F)
YES_WINDOW_S: Final = Setting("reserve.quorum.yes_window_seconds", 27, Limits("int", 10, 3600), _F)
DOWN_S: Final = Setting("reserve.quorum.down_seconds", 15, Limits("int", 5, 3600), _F)
UP_S: Final = Setting("reserve.quorum.up_seconds", 55, Limits("int", 20, 86_400), _F)
UNFENCE_S: Final = Setting("reserve.quorum.unfence_seconds", 30, Limits("int", 5, 3600), _F)
ASK_REPEAT_S: Final = Setting("reserve.quorum.ask_repeat_seconds", 4, Limits("int", 2, 3600), _F)
VOTE_S: Final = Setting("reserve.quorum.vote_seconds", 15, Limits("int", 5, 3600), _F)
PLEDGE_S: Final = Setting("reserve.quorum.pledge_seconds", 30, Limits("int", 10, 3600), _F)
PAUSE_S: Final = Setting("reserve.quorum.pause_seconds", 300, Limits("int", 5, 86_400), _F)
TIE_S: Final = Setting("reserve.quorum.tie_seconds", 90, Limits("int", 30, 86_400), _F)
TIE_CLEAR_S: Final = Setting("reserve.quorum.tie_clear_seconds", 60, Limits("int", 5, 3600), _F)
SETTINGS: Final = (PORT, PROBE_S, YES_WINDOW_S, DOWN_S, UP_S, UNFENCE_S, ASK_REPEAT_S, VOTE_S, PLEDGE_S, PAUSE_S,
                   TIE_S, TIE_CLEAR_S)

__all__ = ["Adopt", "Ask", "CandidateStep", "Confirm", "Ensemble", "LeaderStep", "Members", "Off", "OffCode",
           "ProbeDue", "ProbeVerdict", "Rel", "SETTINGS", "Take", "TakeAnswer", "Tally", "Tie", "Timing",
           "TimingFault", "TimingRule", "Unpledged", "View", "Viewed", "VoterStep", "half_or_more", "is_probe_peer",
           "majority", "off_reasons", "probe_rule_on", "threshold", "user_subnet"]
