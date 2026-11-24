"""_voter.py — правило голосующего: взгляд на лидера по ответам на пробы, обязательство «нет», известная эпоха.

Проба каждые P (с разбросом, интервал даёт вызывающий); ответа нет за `reply_s` — пропуск: первый даёт взгляд `sus`,
дальше `resend_n` досылок, каждая через `resend_s` от отправки предыдущей пробы; пропуск после последней досылки
(третий подряд) — `uns`. Взгляд в пробе — до этой пробы: досылки несут `sus`, лидер их за «да» не считает, поэтому
последняя проба со взглядом `see` ушла не позже чем за `detect_s` до «не вижу» — на этот запас опирается связка цифр
(лидер огорожен раньше, чем кандидат решает). Запасной срок — молчание `no_s` от последнего ответа: мера молчания
под паузой лидера, после слепоты своего сокета и у голосующего, ещё не видевшего лидера (`new`: пропуск у него
подозрения не открывает). «Вижу» из `uns` и `new` — два ответа подряд, из `sus` — один; за ответом, вернувшим
«вижу», сразу идёт проба: она уже несёт `see`, и лидер не ждёт «да» узла до плановой пробы или до шага из «не вижу»
(до 16 с) — одиночная потеря пакета и обрыв связи на 8–12 с не доводят его до лишения кворума.

Проба, не ушедшая из своего сокета (`unsent`: сокета зонда ещё нет, ошибка отправки), — моя слепота, а не молчание
лидера: ответа она не ждёт, и время до неё в `no_s` не идёт. Слепота подряд — с первой неушедшей пробы до факта,
что проба ушла: на неё пришёл ответ или она пропала без ответа (из сокета она, значит, вышла).

Обязательство «нет»: сказав кандидату `qview{uns}`, голосующий `pledge_s` не шлёт лидеру «вижу» — пробы идут со
взглядом `held`; каждое новое «нет» отсчитывает срок заново, досрочного снятия нет (слова кандидата его не трогают).
Обязательство — о лидере под эпохой по фактам: эпоха, поднятая словом `qtake`, — ещё не переезд. `qpause` лидера —
«не вижу» не наступает до срока или до ответа после молчания под паузой дольше `no_s` — того, что без паузы было бы
«не вижу» (лидер замолк и вернулся): лидер шлёт паузу до остановки, и ответ, пришедший, пока процесс ещё
завершается, паузу не снимает — иначе она гасла бы до остановки и второй сервер забирал пользователей посреди
планового обновления. Эпоха — наибольшая из ответов пробы, `qstate`, `state{e}`; отдельно — эпоха по фактам (без
поднятой словом кандидата).

Сроки сравниваются в одном виде — «момент ≥ начало + срок», тем же выражением, что отдаёт `deadline`: побудка ровно
в отданный момент обязана срок застать (разность моментов в плавающей точке может оказаться на младший разряд
меньше срока).
"""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.agent.quorum.model import Adopt, ProbeDue, TakeAnswer, Timing, Unpledged, Viewed, VoterStep
from awgbot.agent.wire.quorum.nodes import Node, Side
from awgbot.agent.wire.quorum.probe import ProbeInfo, Reply, View
from awgbot.agent.wire.quorum.words import TakeHow


@dataclass
class _Pledge:
    e: int                # эпоха по фактам в момент «нет»
    until: float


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
        self.see_out: float | None = None             # отправка последней пробы со взглядом `see`
        self.next_probe = 0.0
        self.pending: dict[int, float] = {}           # номер пробы → когда отправлена
        self.streak = 0               # ответов подряд (для «вижу» из uns/new)
        self.misses = 0               # пропусков подряд в этом подозрении
        self.uns_i = 0                # сколько первых проб из «не вижу» уже поставлено по шагам
        self.seq = 0
        self._pledge: _Pledge | None = None
        self.pause_until = 0.0
        self.pause_silent = False     # под паузой молчание дольше no_s (лидер замолк) — следующий ответ снимает паузу
        self._last: Reply | None = None

    # ── пробы ───────────────────────────────────────────────────────────────
    def start(self, now: float) -> None:
        self.started = now
        self._since = now
        self.next_probe = now

    def probe_view(self) -> View:
        if self._pledge is not None and self._view in ("see", "sus"):
            return "held"
        return self._view

    def probe_out(self, now: float, interval: float) -> int:
        if self.probe_view() == "see":
            self.see_out = float(now)
        self.seq = (self.seq + 1) % (2 ** 31)
        self.pending[self.seq] = now
        steps = self.timing.uns_steps_s
        if self._view == "uns" and self.uns_i < len(steps):
            # первые пробы из «не вижу» — чаще плановых: короткий обрыв связи кончается «вижу» раньше, чем лидер
            # доживает без «да» узла до лишения кворума
            self.next_probe = now + float(steps[self.uns_i])
            self.uns_i += 1
        else:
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
        self.misses = 0
        self.blind_since = None                       # проба ушла и вернулась — сокет работает
        if self.pause_silent:                         # пауза — до срока или ответа после молчания
            self.pause_until, self.pause_silent = 0.0, False
        if int(r.e) > int(self.fact):
            self.fact = int(r.e)
        if int(r.e) > int(self._epoch):
            self._epoch = int(r.e)
            out.append(Adopt(epoch=self._epoch))
        due = False
        if self._view in ("uns", "new"):
            self.streak += 1
            if self.streak >= 2:
                self._set("see", now)
                out.append(Viewed("see"))
                due = True                            # пробы шли с `uns`/`new`: «да» узла вернёт только новая проба
            else:
                # второй ответ подряд — не ждать плановой пробы: лидер вернулся, «да» узла ему нужно сейчас
                self.next_probe = min(self.next_probe, now + self.timing.resend_s)
        elif self._view == "sus":
            self._set("see", now)
            out.append(Viewed("see"))
            due = True                                # досылка ушла с `sus`: «да» узла вернёт только новая проба
        if self._unpledge(now):
            out.append(Unpledged())
            due = due or self._view == "see"
        if due:
            self.next_probe = min(self.next_probe, now)
            out.append(ProbeDue())
        return tuple(out)

    def tick(self, now: float) -> tuple[VoterStep, ...]:
        out: list[VoterStep] = []
        t = self.timing
        lost = sorted((at, s) for s, at in self.pending.items() if now >= at + t.reply_s)
        for at, s in lost:
            del self.pending[s]
            self._miss(at, now, out)
        end = self._silence_end()
        if end is not None and now >= end and self._view != "uns":
            if self.paused(now):
                self.pause_silent = True              # молчание, которое без паузы было бы «не вижу»
            else:
                self._to_uns(now, out)
        if self._unpledge(now):
            out.append(Unpledged())
            if self._view == "see":                   # срок вышел при «вижу» — «да» лидеру сразу, не с плановой пробой
                self.next_probe = min(self.next_probe, now)
        if now >= self.next_probe:
            out.append(ProbeDue())
        return tuple(out)

    def deadline(self, now: float) -> float | None:
        if self.started is None:
            return None
        t = self.timing
        marks = [self.next_probe]
        if self.pending:
            marks.append(min(self.pending.values()) + t.reply_s)
        if self._pledge is not None:
            marks.append(float(now) if int(self.fact) > self._pledge.e else self._pledge.until)
        end = self._silence_end()
        if end is not None and self._view != "uns":
            if end <= now and self.paused(now):
                # молчание под паузой отмечает такт; отмечено — «не вижу» не раньше конца паузы
                marks.append(self.pause_until if self.pause_silent else float(now))
            else:
                marks.append(end)
        return max(float(now), min(marks))

    def restart(self, now: float) -> bool:
        # вторая сторона только что забрала своих пользователей — она жива, и «не вижу», набранное до этого факта, о
        # ней сейчас ничего не говорит; эпоха и обязательство — как были; уже «вижу» — не трогать
        if self._view == "see":
            return False
        self._view, self._since, self.started = "new", now, now
        self.last_reply = self.blind_at = self.see_out = None
        self.pending.clear()
        self.streak = self.misses = self.uns_i = 0
        self.next_probe = min(self.next_probe, now)
        return True

    # ── слова кандидата и лидера ─────────────────────────────────────────────
    def said_no(self, now: float) -> None:
        # под эпохой по фактам: «нет» сказано о лидере, который её держит; под эпохой, поднятой словом `qtake`,
        # обязательство пережило бы состоявшийся переезд и держало бы `held` уже против нового лидера
        self._pledge = _Pledge(int(self.fact), now + self.timing.pledge_s)

    def pledge_restore(self, e: int, now: float) -> None:
        # запись на диске несёт только эпоху: возраст по часам стены скачок часов снял бы раньше срока
        self._pledge = _Pledge(int(e), now + self.timing.pledge_s)

    def pledge(self) -> int | None:
        return self._pledge.e if self._pledge is not None else None

    def take(self, e: int, how: TakeHow, now: float) -> TakeAnswer:
        e = int(e)
        if how == "code":
            # решение администратора: условий нет; эпоха вперёд не фактом — откатится по `qrel{e}` или `state{idle}`
            if e + 1 > self._epoch:
                self._epoch = e + 1
            return "ok"
        if int(self._epoch) > e + 1 or int(self.fact) > e:
            return "epoch"
        if int(self._epoch) == e + 1:
            return "ok"                               # повтор: ответ на прежнее слово мог не дойти
        if self._view == "see":
            return "seen"
        p = self._pledge
        if p is None or p.e != e or now >= p.until:
            # без обязательства мои пробы могли идти лидеру с `see`: его «да» ещё может быть живо
            return "lapsed"
        self._epoch = e + 1
        return "ok"

    def release(self, e: int) -> bool:
        # эпоха, поднятая по `qtake{e}` до e + 1 без факта, — назад к факту: «забираю» отменено; обязательство
        # остаётся до срока — «нет» сказано, и лидер под e не получит «да» раньше, чем оно выйдет
        e = int(e)
        if int(self._epoch) == e + 1 and int(self.fact) <= e:
            self._epoch = int(self.fact)
            return True
        return False

    def rollback(self) -> bool:
        if int(self._epoch) > int(self.fact):
            self._epoch = int(self.fact)
            return True
        return False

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

    # ── внутреннее ──────────────────────────────────────────────────────────
    def _miss(self, at: float, now: float, out: list[VoterStep]) -> None:
        """Проба, отправленная в `at`, осталась без ответа."""
        t = self.timing
        self.blind_since = None                       # пропала без ответа — значит, из сокета ушла
        self.streak = 0                               # «вижу» из uns/new — два ответа ПОДРЯД
        if self._view == "see":
            self._set("sus", now)
            out.append(Viewed("sus"))
            self.misses = 1
        elif self._view == "sus":
            self.misses += 1
        if self._view != "sus":
            return
        if self.misses <= t.resend_n:
            # от отправки пропавшей пробы, а не от момента, заметившего пропуск: шкала обнаружения не зависит от того,
            # когда машину разбудили
            self.next_probe = min(self.next_probe, at + t.resend_s)
        elif not self.paused(now):
            self._to_uns(now, out)

    def _to_uns(self, now: float, out: list[VoterStep]) -> None:
        self._set("uns", now)
        out.append(Viewed("uns"))
        steps = self.timing.uns_steps_s
        self.uns_i = 0
        if steps:
            self.next_probe = min(self.next_probe, now + float(steps[0]))
            self.uns_i = 1

    def _silence_end(self) -> float | None:
        """Запасной срок «не вижу»: `no_s` от последнего ответа; до начала проб отсчёта нет."""
        heard = self.last_reply if self.last_reply is not None else self.started
        # время слепоты — не молчание
        base = heard if self.blind_at is None else self.blind_at if heard is None else max(heard, self.blind_at)
        if base is None:
            return None
        end = base + self.timing.no_s
        if self.see_out is not None:
            # проба, опоздавшая к плановому сроку, могла уйти с `see` под самый конец молчания: «не вижу» раньше
            # `detect_s` после неё застало бы её «да» у лидера живым дольше, чем считает связка цифр
            end = max(end, self.see_out + self.timing.detect_s)
        return end

    def _unpledge(self, now: float) -> bool:
        # по сроку; и когда линия по фактам ушла за эпоху обязательства (клон или новый лидер ответил эпохой
        # больше): «не скажу «да» лидеру под e» больше не о ком — переезд состоялся
        p = self._pledge
        if p is not None and (now >= p.until or int(self.fact) > p.e):
            self._pledge = None
            return True
        return False

    def _set(self, w: View, now: float) -> None:
        if w != self._view:
            self._view, self._since = w, now
            if w != "see":
                self.streak = 0


__all__ = ["VoterMachine"]
