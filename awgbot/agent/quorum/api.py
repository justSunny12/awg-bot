"""api.py — договор модуля quorum: машины лидера, кандидата и голосующего.

Операций диспетчера нет (модуль проводу и политике не виден — пометок `@read`/`@act`/`@rule` нет). Машина — объект
с памятью окна (на диск не пишется: окно начинается заново с процессом); время — монотонные секунды аргументом
`now`; источник случайности (разброс повтора опроса кандидата) — тоже аргументом: модуль ни часов, ни случайности
не читает. Исходы, которые обязаны пережить перезапуск (решение «забираю», ограждение, принятая эпоха, «ничья сказана»),
хранит потребитель (поля автоматов `quorum_lead`, `quorum_cand` резерва; хранилище стороны шлюза). Голосующего
исполняют оба потребителя одной реализацией — `voter()`.
"""
from __future__ import annotations

from typing import Callable, Iterable, Protocol

from awgbot.agent.quorum.model import CandidateStep, LeaderStep, ProbeVerdict, Tally, Timing, VoterStep
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.probe import Probe, ProbeInfo, Reply, Role, View


# разброс: (нижняя, верхняя) → число из [нижняя, верхняя] равномерно; вызывающий даёт `random.uniform`, тест — своё
Spread = Callable[[float, float], float]


class Leader(Protocol):
    """Лидер линии: считает «да» по пробам голосующих."""

    def probe_in(self, p: Probe, now: float) -> ProbeVerdict:
        """Проба голосующего. `adopt` — эпоха пробы больше моей: что делать, решает вызывающий."""

    def reply_for(self, p: Probe, now: float, info: ProbeInfo | None = None) -> Reply: ...

    def set_members(self, voters: Iterable[Node], v: int, g: int, now: float) -> None:
        """Состав сменился: окно прежнего поколения `grace_s`; пробы снятых узлов уходят."""

    def set_epoch(self, e: int) -> None: ...

    def tick(self, now: float) -> LeaderStep:
        """Раз в `tick_s`. `fence` — «да» меньше половины дольше T_down (T_down_rf, если кандидат среди «да»);
        `unfence` — «да» не меньше половины дольше U, после старта — первым же большинством."""

    def fence_now(self, now: float) -> None:
        """Ограждение извне (старт, принятие чужой эпохи): счёт заново."""

    def arm(self, armed: bool) -> None:
        """Эпоха у лидера по решению о переезде, большинства «да» под ней ещё не было (`armed` ложь): право записи
        есть, лишения кворума нет — до первого большинства «да»."""

    def away(self, q2: bool) -> None:
        """Отъезд: ответчик на своём сервере считает «да» для возврата «сразу» — роль `follow`, эпоха пробы не сверяется
        (ни в счёте, ни в исходе пробы: `adopt` в отъезде нет)."""

    def role(self) -> Role: ...

    def fenced(self) -> bool: ...

    def starting(self) -> bool: ...

    def start_hopeful(self, now: float) -> bool:
        """Большинство «да» ещё возможно за счёт голосующих, от которых не пришло ни одной пробы."""

    def tally(self, now: float) -> Tally: ...

    def views(self) -> dict[Node, View]:
        """Последний взгляд каждого голосующего (для ничьей и карточки)."""


class Candidate(Protocol):
    """Кандидат линии второй стороны: считает «нет»."""

    def set_members(self, voters: Iterable[Node], v: int) -> None: ...

    def set_own(self, w: View, now: float) -> None: ...

    def view_in(self, node: Node, w: View, now: float, *, since: str = "", e: int = 0,
                info: ProbeInfo | None = None) -> None: ...

    def channel(self, node: Node, alive: bool) -> None: ...

    def tick(self, now: float) -> tuple[CandidateStep, ...]:
        """Шаги такта в порядке исполнения."""

    def blocked(self) -> tuple[CandidateStep, ...]:
        """Решение не прошло предусловия открытия: «забираю» снято — `Rel`."""

    def reset(self) -> None:
        """После решения или смены лидера — счёт заново."""

    def pledged(self) -> tuple[Node, ...]: ...

    def unpledge(self, nodes: Iterable[Node]) -> None: ...

    def seen_again(self) -> tuple[Node, ...]:
        """Сказали «нет», после него «вижу», канал жив, а кандидат ничего не решает — их обязательство зря."""

    def idle(self) -> bool: ...

    def decided(self) -> bool: ...

    def take_deadline(self) -> float | None: ...

    def is_tie(self) -> bool: ...

    def tally(self) -> Tally: ...

    def infos(self) -> dict[Node, ProbeInfo]: ...


class Voter(Protocol):
    """Голосующий: взгляд на лидера по ответам на пробы."""

    def start(self, now: float) -> None: ...

    def probe_view(self) -> View:
        """Взгляд в пробе: `held` вместо «вижу», пока держится обязательство."""

    def probe_out(self, now: float, interval: float) -> int:
        """Номер новой пробы."""

    def unsent(self, s: int, now: float) -> None:
        """Проба не ушла из своего сокета: моя слепота, а не молчание лидера."""

    def reply_in(self, r: Reply, now: float) -> tuple[VoterStep, ...]: ...

    def tick(self, now: float) -> tuple[VoterStep, ...]: ...

    def restart(self, now: float) -> bool: ...

    def said_no(self, now: float) -> None: ...

    def release(self, e: int) -> bool: ...

    def rollback(self) -> bool: ...

    def take(self, e: int) -> bool: ...

    def epoch_in(self, e: int) -> bool: ...

    def raise_to(self, e: int) -> None: ...

    def pause(self, now: float, seconds: float) -> None: ...

    def paused(self, now: float) -> bool: ...

    def view(self) -> View: ...

    def since(self) -> float: ...

    def epoch(self) -> int: ...

    def blind_for(self, now: float) -> float: ...

    def info(self) -> ProbeInfo | None: ...

    def last(self) -> Reply | None: ...


def leader(l: Side, v: int, epoch: int, candidate: Node, timing: Timing) -> Leader:
    from awgbot.agent.quorum._leader import LeaderMachine
    return LeaderMachine(l, v, epoch, candidate, timing)


def candidate(l: Side, v: int, me: Node, timing: Timing, spread: Spread) -> Candidate:
    """`spread` — разброс повтора опроса `qask`: следующий опрос — через `ask_repeat_s · spread(0,6; 1,4)` (± 40 %:
    строго периодический запрос выглядит маячком)."""
    from awgbot.agent.quorum._candidate import CandidateMachine
    return CandidateMachine(l, v, me, timing, spread)


def voter(l: Side, me: Node, timing: Timing) -> Voter:
    from awgbot.agent.quorum._voter import VoterMachine
    return VoterMachine(l, me, timing)


__all__ = ["Candidate", "Leader", "Spread", "Voter", "candidate", "leader", "voter"]
