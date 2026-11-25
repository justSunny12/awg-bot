"""Готовые взгляды голосующего шлюза — вызовами договора, без полей тела.

Два способа вести время. С поднятой задачей зондов (`rig.probes()`): такт `gw.reserve.quorum` двигает часы, ответы
подаются читателю задачи (`see`, `unseen`, `answer_last`). Без потока задачи: один оборот задачи исполняется в потоке
теста под подставными часами (`Rig.turn`), ответчик — `Drive`: так проверяются сроки с точностью до оборота.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.wire.pair.guest import GwState

from . import _make as M
from ._peer import reply_to


def sent(rig: Any, kind: str) -> list[dict[str, Any]]:
    """Тела слов вида `kind`, ушедших своему серверу каналом конфигурации."""
    return [dict(c["body"]) for c in rig.channel.calls_of("send") if c["kind"] == kind]


def qviews(rig: Any) -> list[dict[str, Any]]:
    return sent(rig, "qview")


def heard(rsv: Any) -> list[Any]:
    """Всё, что шлюз сказал резерву к этому мигу. Слово, поставленное в очередь сессии не её потоком (оборот задачи,
    такт), уходит после `pong` первого барьера и до `pong` второго — поэтому барьеров два."""
    return list(rsv.sync()) + list(rsv.sync())


# ── с задачей зондов ─────────────────────────────────────────────────────────
def answer_last(rig: Any, *, e: int = M.E, r: str = "lead", to: str = M.H_RESP, addr: str = M.H_ADDR) -> bool:
    """Ответить на последнюю пробу к ответчику `to` (если она была)."""
    d = rig.dgram(addr)
    probes = d.probes(to)
    if not probes:
        return False
    d.reply(reply_to(probes[-1], e=e, r=r), (to, M.QPORT))
    return True


def see(rig: Any, *, e: int = M.E) -> None:
    """Голосующий видит свой сервер: пробы с ответами, пока взгляд не станет «вижу». Ответ, вернувший «вижу», даёт
    пробу тем же оборотом — на неё ответ тоже подан: иначе следующий такт начал бы с пропуска."""
    d = rig.dgram(M.H_ADDR)
    done = 0
    for _ in range(8):
        rig.qtick(16)
        while done < len(d.probes(M.H_RESP)):
            done = len(d.probes(M.H_RESP))
            d.reply(reply_to(d.probes(M.H_RESP)[-1], e=e), (M.H_RESP, M.QPORT))
        vote = rig.api.vote()
        if vote is not None and vote.view in ("see", "held"):
            return
    raise AssertionError(f"подготовка: голосующий не увидел сервер — {rig.api.vote()}")


def unseen(rig: Any) -> None:
    """Голосующий не видит свой сервер: пробы уходят, ответов нет (шкала — 11 с от пробы: пропуск и две досылки)."""
    rig.dgram(M.H_ADDR)
    for _ in range(60):
        rig.qtick(1)
        vote = rig.api.vote()
        if vote is not None and vote.view == "uns":
            return
    raise AssertionError(f"подготовка: без ответов взгляд не «не вижу» — {rig.api.vote()}")


# ── оборотами задачи, без её потока ──────────────────────────────────────────
class Drive:
    """Обороты задачи зондов под подставными часами и подставной ответчик зонда: `live()` — отвечает на каждую новую
    пробу тем же мигом (и на ту, что ответ вызвал), `dead()` — молчит. `at` — моменты отправки проб по порядку."""

    def __init__(self, rig: Any, *, addr: str = M.H_ADDR, resp: str = M.H_RESP, e: int = M.E, r: str = "lead") -> None:
        self.rig, self.resp, self.e, self.r = rig, resp, e, r
        rig.net.instant = True
        self.d = rig.dgram(addr)
        self.at: list[float] = []
        self.answered = 0
        self.alive = False
        self._note()

    def probes(self) -> list[Any]:
        return self.d.probes(self.resp)

    def _note(self) -> None:
        self.at += [self.rig.mono()] * (len(self.probes()) - len(self.at))

    def _answer(self) -> None:
        while self.alive and self.answered < len(self.at):
            self.answered = len(self.at)
            self.d.feed(reply_to(self.probes()[-1], e=self.e, r=self.r))
            self.rig.turn()
            self._note()

    def live(self, *, pending: bool = True) -> "Drive":
        """Ответчик ожил; `pending` — ответить и на последнюю уже ушедшую пробу."""
        self.alive = True
        self.answered = max(0, len(self.at) - 1) if pending else len(self.at)
        self._answer()
        return self

    def dead(self) -> "Drive":
        self.alive = False
        return self

    def turn(self, seconds: float = 0.0) -> float:
        """Сдвиг часов и оборот; ответ — срок, который оборот передал ожиданию."""
        wait = self.rig.turn(seconds)
        self._note()
        self._answer()
        return float(wait)

    def run(self, seconds: float, step: float = 0.5) -> None:
        for _ in range(round(seconds / step)):
            self.turn(step)

    def view(self) -> str | None:
        vote = self.rig.api.vote()
        return vote.view if vote is not None else None

    def until(self, view: str, *, step: float = 0.5, limit: float = 80.0) -> float:
        """Обороты до взгляда `view`; ответ — момент оборота, который его дал."""
        for _ in range(round(limit / step) + 1):
            if self.view() == view:
                return float(self.rig.mono())
            self.turn(step)
        raise AssertionError(f"подготовка: взгляд не стал {view!r} за {limit} с — {self.rig.api.vote()}")

    def bring(self, view: str) -> "Drive":
        """Довести взгляд до `view` от только что созданного голосующего (`new`)."""
        if view in ("see", "sus"):
            self.live().until("see")
        if view == "sus":
            self.dead().until("sus")
        if view == "uns":
            self.until("uns")
        assert self.view() == view, f"подготовка: взгляд {self.view()!r}, а не {view!r}"
        return self


def stage(rig: Any, *, guest: bool = True) -> tuple[Any, Drive]:
    """Раздел `quorum`, по желанию — сессия гостевого канала, один такт: голосующий создан, сокет зонда открыт.
    Дальше время идёт оборотами (`Drive`)."""
    rig.qput()
    rsv = None
    if guest:
        rsv = rig.guest()
        rsv.say(GwState(state="idle", move=0))
        rsv.sync()
    rig.qtick()
    return rsv, Drive(rig)
