"""forward.py — пересылка с линка к резерву и слово `state` резерва.

Пересылку открывает только сам шлюз: по слову своего сервера (`away` в разделе) или по `state{serving}` резерва вместе
с фактом записи DNS на адрес резерва. Закрывает: `idle` своего сервера — только если его номер переезда не старше
последнего `serving` резерва, `state{idle}` резерва, раздел пропал. Факт записи «не знаю» решения не меняет. Источники
пересылки — все AllowedIPs стороны зоны (адрес зоны и подсети туннеля основы), кроме сетей, куда ходит бот сам.
Служба хоста не ответила, открыта ли пересылка, — пересылка не решается вовсе («не узнать» — не «закрыта»): ни
отметки «открыта с», ни скрипта, ни снимка серверу.

Событие о переезде (`evt_gateway_users_moved_to_reserve`) — при любом открытии пересылки (по слову и по такту), один
раз на номер переезда, по своему взгляду зонда на сервер в момент открытия: «не вижу» — громкое с письмом (`dead`),
«вижу» — без звука (`seen`: так решило большинство). Выпускается в той же транзакции, что запись открытой пересылки;
закрытие пересылки снимает его ждущую заметку (нить переезда).

`state{idle}` со срывом (`why`) после отданной этим шлюзом точки — переезд не состоялся: одно событие
`evt_gateway_reserve_move_failed`, отметка снимается. Отметку связывает с попыткой первый `serving` после точки (номер
пакета); исход попытки без срыва, срыв другой попытки и `qrel` до её начала снимают её молча.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.reserve._ctx import Ctx, Parts, log
from awgbot.agent.gw.reserve.records import Progress, Reresolve, Section
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.wire.pair.guest import GwState
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Net4


def thread_of(kind: str, fields: dict[str, object]) -> str:
    """Нить события по каталогу — тот ключ, что очередь дала ему при выпуске."""
    thread = events_load.catalog()[kind].resolved().thread
    return thread.key(fields) if thread is not None else ""


class Forward:
    def __init__(self, ctx: Ctx, parts: Parts) -> None:
        self._c: Final = ctx
        self._p: Final = parts
        self._withdrawn: int | None = None                 # переезд, чья заметка уже снята (до следующей заметки)

    # ── слово резерва ────────────────────────────────────────────────────────
    def state_in(self, word: GwState) -> None:
        if self._c.store.section() is None or word.state not in ("serving", "idle"):
            return
        if word.e:
            self._p.voters.epoch_in(int(word.e))           # эпоха линии от резерва — голосующим
        if word.state == "idle":
            self._p.voters.settle()                        # моих у него нет: поднятая по qtake эпоха — назад к факту
        _w, since = self._p.voters.own_view()              # до транзакции: замок голосующих — не под ней
        with self._c.store.tx():
            sec = self._c.store.section()
            if sec is None:
                return
            pr = self._c.store.progress()
            if pr.share_given_at:
                self._share_mark(sec, pr, word, since)
            if (word.state == "serving" and int(word.move) > pr.done_away and sec.peer_host and sec.record):
                # переезд: аплинк — на адрес второго сервера по записи сразу; серия попыток на номер переезда — слово
                # приходит на taking, запись меняется позже, повтор ведёт обход
                pr.reresolve = Reresolve(sec.record, sec.peer_host, "away", int(word.move))
                pr.done_away = int(word.move)
            pr.reserve_state, pr.reserve_move, pr.reserve_state_at = word.state, int(word.move), self._c.moment()
            self._c.store.progress_put(pr)
        self.decide()

    def _share_mark(self, sec: Section, pr: Progress, word: GwState, since: str) -> None:
        """Отметка отданной точки и слово резерва (в транзакции вызывающего)."""
        bound = pr.share_move is not None
        if word.state == "serving":
            if not bound:
                pr.share_move = int(word.move)
            return
        why = str(word.why or "")
        if not why:
            if bound:
                pr.share_given_at, pr.share_move = "", None
            return
        if not bound or pr.share_move == int(word.move):
            at = since or pr.share_given_at
            fields: dict[str, object] = {"reserve": sec.reserve_name(), "reason": why[:32]}
            if at:
                fields["since"] = at
            self._c.events.emit(ev.evt_gateway_reserve_move_failed, "", fields)
        pr.share_given_at, pr.share_move = "", None

    def share_released(self) -> None:
        """`qrel` кандидата: «не забираю». Попытка с моей точкой ещё не началась — и не начнётся: отметка снимается;
        началась — её исход скажет `state`."""
        with self._c.store.tx():
            if self._c.store.section() is None:
                return
            pr = self._c.store.progress()
            if pr.share_given_at and pr.share_move is None:
                pr.share_given_at = ""
                self._c.store.progress_put(pr)
                log.info("reserve: кандидат не забирает — отметка отданной точки снята")

    def share_given(self) -> None:
        """Точка ушла кандидату: отметка для слова `state{idle, why}`; попытку свяжет первый `serving`."""
        with self._c.store.tx():
            if self._c.store.section() is None:
                return
            pr = self._c.store.progress()
            pr.share_given_at, pr.share_move = self._c.moment(), None
            self._c.store.progress_put(pr)

    # ── решение о пересылке ──────────────────────────────────────────────────
    def decide(self) -> None:
        sec = self._c.store.section()
        if sec is None:
            return
        pr = self._c.store.progress()
        fact: bool | None = None
        rsv = self._p.watch.rsv()
        if rsv is None:
            # служба хоста не сказала, открыта ли пересылка: «не узнать» — не «закрыта»; решать не по чему — ни отметки
            # «открыта с», ни вызова скрипта, ни снимка серверу (решит такт, когда состояние прочитается)
            return
        is_open = bool(rsv.open)
        if sec.state != "away" and pr.reserve_state == "serving":        # запрос к авторитетному серверу — вне транзакции
            fact = self._p.record.points_to(sec.record, sec.peer_host) if sec.record and sec.peer_host else False
        w, since = self._p.voters.own_view()
        # запасной источник пересылки (подсеть пользователей из юнита обвязки — служба хоста) — до транзакции
        spare = self._spare(sec) if not is_open and (sec.state == "away" or pr.reserve_state == "serving") else None
        step = ""
        srcs: tuple[Net4, ...] = ()
        with self._c.store.tx():
            sec2 = self._c.store.section()
            if sec2 is None:
                return
            pr = self._c.store.progress()
            want = False
            serving = pr.reserve_state == "serving"
            if sec2.state == "away":
                want = True
            elif serving:
                want = is_open if fact is None else bool(fact)    # факт не прочитался и кэша нет — ничего не менять
            if sec2.state == "idle" and sec2.move >= pr.reserve_move and serving:
                want = False                              # основа вернула пользователей и её слово новее
            if want and not is_open:
                srcs = self._sources(sec2, spare)
                pr.open_at = self._c.moment()
                self._moved_notice(sec2, pr, w, since)
                self._c.store.progress_put(pr)
                step = "open"
            if not want:
                # переезд кончился: ждущая заметка о нём уже неправда — снята в той же транзакции, где решено
                self.withdraw_moved(pr)
                if is_open:
                    step = "close"
        if step:
            self._apply(step, srcs)

    def _apply(self, step: str, srcs: tuple[Net4, ...]) -> None:
        opening = step == "open" and bool(srcs)
        try:
            ran = self._c.host.rsv_put("open", srcs) if opening else self._c.host.rsv_put("close")
        except HostRefused as e:
            log.warning("reserve: пересылка с линка к резерву не %s: %s", "открыта" if step == "open" else "закрыта", e)
            return
        if ran.end != "ok":
            log.warning("reserve: пересылка с линка к резерву не %s: %s %s",
                        "открыта" if step == "open" else "закрыта", ran.why or ran.end, ran.text)
            return
        self._p.watch.opened(opening)
        if opening:
            log.info("reserve: пересылка с линка к резерву открыта для %s", ",".join(srcs))
        else:
            log.info("reserve: пересылка с линка к резерву закрыта")

    def _moved_notice(self, sec: Section, pr: Progress, w: str, since: str) -> None:
        """Пользователи переехали (в транзакции записи открытой пересылки)."""
        move = pr.reserve_move
        if move and pr.moved_told == move:
            return                                        # этот переезд уже объявлен
        pr.moved_told = move
        fields: dict[str, object] = {"move": move, "reserve": sec.reserve_name()}
        if since:
            fields["since"] = since
        if sec.record:
            fields["record"] = sec.record
        if sec.peer_host:
            fields["address"] = sec.peer_host
        self._c.events.emit(ev.evt_gateway_users_moved_to_reserve, "seen" if w in ("see", "held") else "dead", fields)
        self._withdrawn = None                            # новая заметка — её нить снимет конец переезда
        log.info("reserve: пользователи переехали на резерв (взгляд зонда: %s)", w or "нет")

    def withdraw_moved(self, pr: Progress) -> None:
        """Переезд кончился: ждущая заметка о нём снята. Снятая нить помнится до следующей заметки: такт решает о
        пересылке каждые 5 с, а запись в очередь на каждом — лишняя; после перезапуска — одно снятие на всякий случай."""
        told = pr.moved_told
        if told is None or self._withdrawn == told:
            return
        self._c.events.withdraw(thread_of(ev.evt_gateway_users_moved_to_reserve, {"move": told}))
        self._withdrawn = told

    def _sources(self, sec: Section, spare: Net4 | None) -> tuple[Net4, ...]:
        """Что пускать с линка при открытой пересылке: все AllowedIPs стороны зоны; сети, куда бот ходит сам, — путь
        наружу, не источники; конфиг без них — подсеть пользователей из юнита обвязки (`spare`, прочитана до
        транзакции: служба хоста внутри неё не зовётся)."""
        mine = self._zone_nets(sec)
        if mine:
            return tuple(Net4(n) for n in mine)
        return (spare,) if spare else ()

    def _zone_nets(self, sec: Section) -> list[str]:
        try:
            nets = wgconf.split_list(wgconf.parse(sec.conf).get("Peer", "AllowedIPs"))
        except wgconf.WgConfError:
            nets = []
        try:
            out = {str(n) for n in self._c.telegram.networks().out}
        except ApiError:
            out = set()
        return [n for n in nets if n not in out]

    def _spare(self, sec: Section) -> Net4 | None:
        """Подсеть пользователей из юнита обвязки — только когда AllowedIPs стороны зоны источников не дают."""
        if self._zone_nets(sec):
            return None
        try:
            return self._c.gwhost.env().client_subnet
        except (HostRefused, ApiError):
            return None


__all__ = ["Forward", "thread_of"]
