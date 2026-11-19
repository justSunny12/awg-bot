"""_voter.py — правило голосующего: взгляд на лидера по ответам на пробы, обязательство «нет», известная эпоха.

Проба каждые P (с разбросом, ставит вызывающий); ответа нет за `reply_s` — пропуск: взгляд `sus`, досылка `resend_n`
проб через `resend_s`; ответа нет `no_s` подряд — `uns` (с момента последнего ответа). «Вижу» из `uns`/`new` — два
ответа подряд, из `sus` — один. Взгляд в пробе — до этой пробы. Проба, не ушедшая из своего сокета (`unsent`: сокета
зонда ещё нет, ошибка отправки), — моя слепота, а не молчание лидера: ответа она не ждёт, и время до неё в `no_s` не
идёт. Слепота подряд — с первой неушедшей пробы до факта, что проба ушла: на неё пришёл ответ или она пропала без
ответа (из сокета она, значит, вышла).

Обязательство «нет»: отдав кандидату `qview{uns}` под эпохой e, голосующий не скажет лидеру «вижу» под той же
эпохой — пробы идут со взглядом `held`, пока кандидат не скажет `qrel{e}` (снято) или `qtake{e}` (эпоха e + 1), но
не дольше `pledge_s`. `qpause` лидера — «не вижу» кандидату не уходит до срока или до ответа после молчания под
паузой дольше `no_s` — того, что без паузы было бы «не вижу» (лидер замолк и вернулся): лидер шлёт паузу до
остановки, и ответ, пришедший, пока процесс ещё завершается, паузу не снимает — иначе она гасла бы до остановки и
второй сервер забирал пользователей посреди планового обновления. Эпоха — наибольшая из ответов пробы, `qstate`,
`state{e}`; отдельно — эпоха по фактам (без поднятой словом кандидата).
"""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.agent.quorum.model import Adopt, ProbeDue, Timing, Unpledged, Viewed, VoterStep
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.probe import ProbeInfo, Reply, View


@dataclass
class _Pledge:
    e: int
    at: float


class VoterMachine:
    def __init__(self, l: Side, me: Node, timing: Timing) -> None:
        self.l, self.me, self.timing = l, me, timing
        self._view: View = "new"
        self._since = 0.0             # с какого момента взгляд
        self._epoch = 0
        self.fact = 0                 # эпоха по фактам (ответы ответчика, слова сервера) — без поднятой собой
        # отметки монотонных часов: «нет отметки» — None (ноль — обычный момент: часы вправе идти с нуля)
        self.started: float | None = None             # пробы начаты с
        self.last_reply: float | None = None          # последний ответ
        self.blind_at: float | None = None            # последняя проба, не ушедшая из сокета
        self.blind_since: float | None = None         # пробы подряд не уходят из сокета с; None — уходят
        self.next_probe = 0.0
        self.pending: dict[int, float] = {}           # номер пробы → когда отправлена
        self.streak = 0               # ответов подряд (для «вижу» из uns/new)
        self.resends = 0              # досылок в этом подозрении
        self.seq = 0
        self.pledge: _Pledge | None = None
        self.pause_until = 0.0
        self.pause_silent = False     # под паузой молчание дольше no_s (лидер замолк) — следующий ответ снимает паузу
        self._last: Reply | None = None

    # ── пробы ───────────────────────────────────────────────────────────────
    def start(self, now: float) -> None:
        self.started = now
        self._since = now
        self.next_probe = now

    def probe_view(self) -> View:
        if self.pledge is not None and self._view in ("see", "sus"):
            return "held"
        return self._view

    def probe_out(self, now: float, interval: float) -> int:
        self.seq = (self.seq + 1) % (2 ** 31)
        self.pending[self.seq] = now
        self.next_probe = now + float(interval)
        return self.seq

    def unsent(self, s: int, now: float) -> None:
        # ответа на неё не ждать — не пропуск (`sus`, досылки), и молчание до этого момента не «не вижу» (`no_s` — от
        # него); взгляд не меняется: о лидере проба ничего не узнала
        if self.pending.pop(int(s), None) is not None:
            self.blind_at = float(now) if self.blind_at is None else max(self.blind_at, float(now))
            if self.blind_since is None:
                self.blind_since = float(now)

    def blind_for(self, now: float) -> float:
        return max(0.0, float(now) - self.blind_since) if self.blind_since is not None else 0.0

    def reply_in(self, r: Reply, now: float) -> tuple[VoterStep, ...]:
        out: list[VoterStep] = []
        if r.l != self.l or r.s not in self.pending:
            return ()
        self.pending.clear()
        self.last_reply, self._last = now, r
        self.resends = 0
        self.blind_since = None                       # проба ушла и вернулась — сокет работает
        if self.pause_silent:                         # пауза — до срока или ответа после молчания
            self.pause_until, self.pause_silent = 0.0, False
        if int(r.e) > int(self.fact):
            self.fact = int(r.e)
        if int(r.e) > int(self._epoch):
            self._epoch = int(r.e)
            out.append(Adopt(epoch=self._epoch))
        if self._view in ("uns", "new"):
            self.streak += 1
            if self.streak >= 2:
                self._set("see", now)
                out.append(Viewed("see"))
        elif self._view == "sus":
            self._set("see", now)
            out.append(Viewed("see"))
        return tuple(out)

    def tick(self, now: float) -> tuple[VoterStep, ...]:
        out: list[VoterStep] = []
        t = self.timing
        lost = [s for s, at in self.pending.items() if now - at >= t.reply_s]
        if lost:
            for s in lost:
                del self.pending[s]
            self.blind_since = None                   # пропала без ответа — значит, из сокета ушла
            self.streak = 0                           # «вижу» из uns/new — два ответа ПОДРЯД
            if self._view == "see":
                self._set("sus", now)
                out.append(Viewed("sus"))
                self.resends = 0
            if self._view == "sus" and self.resends < t.resend_n:
                self.resends += 1
                self.next_probe = min(self.next_probe, now + t.resend_s)
        heard = self.last_reply if self.last_reply is not None else self.started
        base = heard if self.blind_at is None else self.blind_at if heard is None else max(heard, self.blind_at)
        # время слепоты — не молчание; отсчёта нет, пока пробы не начаты
        if base is not None and now - base >= t.no_s and self._view != "uns":
            if self.paused(now):
                self.pause_silent = True              # молчание, которое без паузы было бы «не вижу»
            else:
                self._set("uns", now)
                out.append(Viewed("uns"))
        # обязательство — по сроку; и когда линия ушла за его эпоху (клон или новый лидер ответил эпохой больше):
        # «не скажу «да» лидеру под e» больше не о ком — переезд состоялся
        if self.pledge is not None and (now - self.pledge.at >= t.pledge_s or int(self._epoch) > self.pledge.e):
            self.pledge = None
            out.append(Unpledged())
        if now >= self.next_probe:
            out.append(ProbeDue())
        return tuple(out)

    def restart(self, now: float) -> bool:
        # вторая сторона только что забрала своих пользователей — она жива, и «не вижу», набранное до этого факта, о
        # ней сейчас ничего не говорит; эпоха и обязательство — как были; уже «вижу» — не трогать
        if self._view == "see":
            return False
        self._view, self._since, self.started = "new", now, now
        self.last_reply = self.blind_at = None
        self.pending.clear()
        self.streak = self.resends = 0
        self.next_probe = min(self.next_probe, now)
        return True

    # ── слова кандидата и лидера ─────────────────────────────────────────────
    def said_no(self, now: float) -> None:
        self.pledge = _Pledge(int(self._epoch), now)

    def release(self, e: int) -> bool:
        # обязательство под той эпохой снято; эпоха, поднятая по `qtake{e}` до e + 1 без факта, — назад к факту:
        # «забираю» отменено, прежний лидер под e снова может набирать «да»
        e = int(e)
        done = False
        if self.pledge is not None and self.pledge.e == e:
            self.pledge = None
            done = True
        if int(self._epoch) == e + 1 and int(self.fact) <= e:
            self._epoch = int(self.fact)
            done = True
        return done

    def rollback(self) -> bool:
        if int(self._epoch) > int(self.fact):
            self._epoch = int(self.fact)
            return True
        return False

    def take(self, e: int) -> bool:
        # эпоха вперёд не фактом: откатится по `qrel{e}` или слову `state{idle}`, если открытие сорвётся
        e = int(e)
        if e + 1 > self._epoch:
            self._epoch = e + 1
        self.pledge = None
        return True

    def epoch_in(self, e: int) -> bool:
        if int(e) > int(self.fact):
            self.fact = int(e)
        if int(e) > int(self._epoch):
            self._epoch = int(e)
            return True
        return False

    def raise_to(self, e: int) -> None:
        # кандидат после «забираю»: прежнему лидеру под меньшей эпохой больше не «да» — только для своего слова и своей
        # пробы; фактом не становится: сорванное открытие и снятое исполнение её не отменяют
        if int(e) > int(self._epoch):
            self._epoch = int(e)

    def pause(self, now: float, seconds: float) -> None:
        self.pause_until = now + min(float(seconds), float(self.timing.pause_s))
        self.pause_silent = False

    def paused(self, now: float) -> bool:
        return now < self.pause_until

    # ── чтения ──────────────────────────────────────────────────────────────
    def view(self) -> View:
        return self._view

    def since(self) -> float:
        return self._since

    def epoch(self) -> int:
        return self._epoch

    def info(self) -> ProbeInfo | None:
        return self._last.i if self._last is not None else None

    def last(self) -> Reply | None:
        return self._last

    def _set(self, w: View, now: float) -> None:
        if w != self._view:
            self._view, self._since = w, now
            if w != "see":
                self.streak = 0


__all__ = ["VoterMachine"]
