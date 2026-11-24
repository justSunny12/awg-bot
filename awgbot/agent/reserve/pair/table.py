"""table.py — автомат `pair`: таблица переходов, начальная строка, проекция `PairView`, сборка `MachineSpec`.

Чистые правила над строкой, событием и снимком фактов (`facts.Facts`); итоги — `moves.py`. Строки — номера целевой
таблицы; буква после номера — то же правило другим событием или его завершение. Одно событие у нескольких строк —
первая подходящая по порядку таблицы.

Строки целевой таблицы, которые правилом не стали, и почему:
- `pair.T03`, `T06`, `T10`, `T12`, `T15`, `T27`, `T30`, `T38` — отказы до записи: их делает вызывающий (`PairRefused`,
  ничего не пишется) либо пустой ответ движка (охрана не прошла — «не мой переход»); у `T12` «пригласивший без новой
  формы» снят вместе с прежней формой канала;
- `pair.T04`, `T36` — номера сообщений бота: живое сообщение сопряжения ведёт бот по `live = invite:<id>` событий;
- `pair.T20` — «второй сервер прежнего выпуска»: его место заняло слово `need_release` (`pair.T20n`: приглашение
  живо, `refused_version`, событие `refused_release`);
- `pair.T34` — отметка «ключ мог стать известен второй стороне» по `st.exposed`: пишет `pair/keys`, его зовёт
  вызывающий в той же транзакции, что `word:st`; `pair.T35` (новое поколение без хода), `T41`…`T49` — ключи переезда
  (`pair/keys`: первое поколение — та же транзакция, что строка пары; прочее — действия автоматов хода и кворума);
- `pair.T40` — `gone` посреди переезда: охрана `T39` не проходит, пара не снимается (строка журнала — у вызывающего).

Отступления от целевой таблицы у вошедших строк:
- закрытие приглашения всегда идёт через `closing`: `T05`, `T07`, `T16` (целевое `none`) оставляют строку в `closing`
  до исхода снятия линка (`T05r`) либо срока (`T05d`) — как `T19`, `T23`, `T24`; отмена из `closing` правила не имеет;
- снятие линка и слово отказа — действия закрывающей строки, а не следующей за ней отмены;
- ключи линка у принявшего (`LinkPeerPut`) — действие `T13` следом за ответом `pair_admin`, а не `T14`: они берутся
  из памяти сопряжения, а её `T14` уже снимает;
- слово `gone` при удалении пары (`T37`) говорит вызывающий до перехода, таблица его не повторяет;
- `T28` — событие соседа `session:opened`; `T29`, `T37`, `T39` оставляют шаг `gone` до снятия линка (`T37r`, `T37d`).

Сверх целевой таблицы: `T05r`, `T05d`, `T37r`, `T37d` (выше), `T13r` (принявший: шаг `LinkPeerPut` отказал — ключи
линка из `pair_ok` не встали либо памяти сопряжения к шагу уже нет: закрытие с `invite_progress.refused{reason=link}`;
удачный исход шага правила не имеет — пару той же транзакцией, что `T14`, ставит исполнитель),
`T16r` (принявший получил `need_release`), `T17b`
(`pair_hello` не принят, приглашение живо — слово `pair_refused`), `T25e` (ключи к `pair_ok` выпущены — открытый
ключ своей стороны в приглашение), `T31t` (такт: направления, выключенные версией, — и при сессии, закрытой словом
`need_release`, когда `st` не ходит), `N01` (принявший: пригласивший не отвечает — `invite_progress.waiting`, раз на
серию — серию считает сеанс), `N02` (принявший: код у пригласившего не подошёл — `invite_progress.wrong`).
Исходы действий зоны (`effect:zone_ok`, `effect:zone_failed`) правил не имеют: удаление пары от них не зависит.
"""
from __future__ import annotations

import sqlite3
from dataclasses import replace
from typing import Callable, Final, Sequence, get_args

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.fsm.table import Event, MachineSpec, Next, Row, Transition
from awgbot.agent.reserve.fsm.views import PairEvent, PairState, PairView
from awgbot.agent.reserve.pair import moves as m
from awgbot.agent.reserve.pair.facts import Reader
from awgbot.agent.reserve.pair.model import (PAIR_STATES, Abort, Cancel, Joined, LineSeen, LinkDone, Linked, PairData,
                                             PairTableEvent, Staged)
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.pair.words import PairEph, PairHello, PairWrong

KEY: Final = "pair"
EVENTS: Final[tuple[str, ...]] = tuple(get_args(PairTableEvent)) + tuple(get_args(PairEvent))
PAIRING: Final = ("waiting", "connected", "accepted")
ANY_INVITE: Final = PAIRING + ("closing",)
GONE: Final = "none/" + m.GONE_STEP
Guard = Callable[[Row, Event, object], bool]


def _yes(row: Row, ev: Event, f: object) -> bool:
    return True


def _fresh(kind: type, *, host: bool) -> Guard:
    """Новое приглашение или подключение: пары нет и прежняя уже снята, готовность включена, Telegram настроен;
    пригласившему нужен и собственный адрес — он уходит в строку приглашения. Вызывающий проверил это до линка;
    здесь — те же условия по снимку транзакции (между проверкой и записью они могли смениться)."""
    def guard(row: Row, ev: Event, f: object) -> bool:
        x = m.fx(f).base
        return (isinstance(ev.body, kind) and x.peer is None and row.step != m.GONE_STEP and x.ready and x.tg
                and (x.own_host or not host))
    return guard


def _cancel(row: Row, ev: Event, f: object) -> bool:
    b = ev.body
    got = m.data(row).invite
    return isinstance(b, Cancel) and got is not None and (not b.id or b.id == got.id)


def _expired(role: str = "") -> Guard:
    def guard(row: Row, ev: Event, f: object) -> bool:
        return (m.data(row).invite is not None and m.fx(f).base.expired
                and (not role or m.role_is(row, role)))
    return guard


def _hello_expired(row: Row, ev: Event, f: object) -> bool:
    h = ev.body
    return (isinstance(h, PairHello) and m.role_is(row, "inviter") and h.pair == m.inv(row).id
            and m.fx(f).base.expired)


def _hello_refused(row: Row, ev: Event, f: object) -> bool:
    return (isinstance(ev.body, PairHello) and m.role_is(row, "inviter") and not m.fx(f).base.expired
            and m.hello_refusal(row, ev, f) is not None)


def _role(role: str, kind: type | None = None) -> Guard:
    return lambda row, ev, f: m.role_is(row, role) and (kind is None or isinstance(ev.body, kind))


def _live(role: str, kind: type) -> Guard:
    """Пара встаёт только при живой памяти сопряжения: без неё (перезапуск) конверт не открыть и ключи не взять."""
    return lambda row, ev, f: m.role_is(row, role) and isinstance(ev.body, kind) and m.fx(f).base.live


def _eph_in(row: Row, ev: Event, f: object) -> bool:
    x = m.fx(f)
    return isinstance(ev.body, PairEph) and m.role_is(row, "acceptor") and x.code and bool(x.sid)


def _accept_ok(row: Row, ev: Event, f: object) -> bool:
    return m.role_is(row, "acceptor") and m.fx(f).admin is not None


def _ok_body(row: Row, ev: Event, f: object) -> bool:
    return m.role_is(row, "inviter") and m.fx(f).code


def _staged(row: Row, ev: Event, f: object) -> bool:
    b = ev.body
    return isinstance(b, LinkDone) and b.op == "rekey_stage" and b.ok and m.role_is(row, "inviter")


def _unconfirmed(row: Row, ev: Event, f: object) -> bool:
    return m.fx(f).base.confirm_due and m.free(row, ev, f)


def _opened(row: Row, ev: Event, f: object) -> bool:
    return not m.data(row).confirmed


def _st(row: Row, ev: Event, f: object) -> bool:
    return isinstance(ev.body, St) and m.fx(f).base.peer is not None


def _dir_on(row: Row, ev: Event, f: object) -> bool:
    return _st(row, ev, f) and m.dir_back(row, f)


def _confirmed(row: Row, ev: Event, f: object) -> Next:
    return Next(row=replace(row, data=replace(m.data(row), confirmed=True)))


def _unreachable(row: Row, ev: Event, f: object) -> Next:
    return Next(row=row, emits=(m.progress("waiting", m.inv(row)),))


TABLE: Final[Sequence[Transition[object]]] = (
    # приглашение (пригласивший)
    Transition("pair.T01", ("none",), "button:invite_issue", _fresh(Staged, host=True), m.issued),
    Transition("pair.T02", ANY_INVITE, "button:invite_issue", _fresh(Staged, host=True), m.issued),
    Transition("pair.T05", PAIRING, "button:invite_cancel", _cancel, m.cancelled),
    Transition("pair.T05r", ("closing",), "effect:link", m.rollback_done, m.closed, note="new"),
    Transition("pair.T05d", ("closing",), "due", _yes, m.close_again, note="new"),
    Transition("pair.T07", PAIRING, "tick:invite", _expired(), m.expired),
    # подключение (принявший)
    Transition("pair.T08", ("none",), "button:accept_go", _fresh(Joined, host=False), m.joined),
    Transition("pair.T09", ANY_INVITE, "button:accept_go", _fresh(Joined, host=False), m.joined),
    Transition("pair.T11", ("waiting", "connected"), "word:accept_eph", _eph_in, m.acceptor_eph),
    Transition("pair.T13", ("connected",), "word:accept_ok", _accept_ok, m.accept_ok),
    Transition("pair.T14", ("connected",), "word:accept_commit", _live("acceptor", Linked), m.linked),
    Transition("pair.T13r", ("connected",), "effect:link", m.put_failed, m.put_refused, note="new"),
    Transition("pair.N02", ("connected",), "word:accept_wrong", _role("acceptor", PairWrong), m.wrong_seen,
               note="new"),
    Transition("pair.T16", ("waiting", "connected"), "word:accept_abort", _role("acceptor", Abort), m.aborted),
    Transition("pair.T16r", ("waiting", "connected"), "word:need_release", _role("acceptor", LineSeen),
               m.apart_acceptor, note="new"),
    Transition("pair.N01", ("waiting", "connected"), "session:unreachable", _role("acceptor"), _unreachable,
               note="new"),
    # сессия сопряжения (пригласивший)
    Transition("pair.T19", PAIRING, "word:pair_hello", _hello_expired, m.expired),
    Transition("pair.T17b", PAIRING, "word:pair_hello", _hello_refused, m.hello_refused, note="new"),
    Transition("pair.T17", ("waiting",), "word:pair_hello", m.hello_ok, m.hello),
    Transition("pair.T18", ("connected", "accepted"), "word:pair_hello", m.hello_ok, m.hello),
    Transition("pair.T20n", PAIRING, "word:need_release", _role("inviter", LineSeen), m.apart_inviter, note="chg"),
    # код сопряжения
    Transition("pair.T24", ("connected",), "button:pair_code", _expired("inviter"), m.expired),
    Transition("pair.T21", ("connected",), "button:pair_code", m.is_try(True), m.code_ok),
    Transition("pair.T22", ("connected",), "button:pair_code", m.is_try(False, False), m.code_wrong),
    Transition("pair.T23", ("connected",), "button:pair_code", m.is_try(False, True), m.code_refused),
    Transition("pair.T25", ("accepted",), "word:pair_ok_body", _ok_body, m.ok_body, note="chg"),
    Transition("pair.T25e", ("accepted",), "effect:link", _staged, m.rekey_staged, note="new"),
    Transition("pair.T26", ("accepted",), "word:pair_admin", _live("inviter", Linked), m.linked),
    # пара
    Transition("pair.T28", ("linked",), "session:opened", _opened, _confirmed),
    Transition("pair.T29", ("linked",), "tick:pair_confirm", _unconfirmed, m.unpair_unconfirmed),
    Transition("pair.T32", ("linked",), "word:st", m.same_base_new, m.st_seen),
    Transition("pair.T33", ("linked",), "word:st", _dir_on, m.st_seen),
    Transition("pair.T31", ("linked",), "word:st", _st, m.st_seen),
    Transition("pair.T31t", ("linked",), "tick:invite", m.marks_moved, m.st_seen, note="new"),
    Transition("pair.T37", ("linked",), "button:unpair", m.free, m.unpair_plain),
    Transition("pair.T39", ("linked",), "word:peer_gone", m.free, m.unpair_plain),
    Transition("pair.T37r", (GONE,), "effect:link", m.rollback_done, m.closed, note="new"),
    Transition("pair.T37d", (GONE,), "due", _yes, m.close_again, note="new"),
)


def view(row: Row) -> PairView:
    d = m.data(row)
    inv = d.invite
    pairing = row.state in ANY_INVITE
    state: PairState = row.state if row.state in PAIR_STATES else "none"
    return PairView(state=state, role=inv.role if inv is not None else "",
                    id=inv.id if inv is not None else "", peer=inv.peer if inv is not None else "",
                    expires=inv.expires if inv is not None and pairing else None,
                    sessions=inv.sessions if inv is not None else 0,
                    confirmed=d.confirmed if row.state == "linked" else not pairing)


def spec(reader: Reader, clock: Clock) -> MachineSpec[object]:
    """Автомат `pair` целиком: факты — `facts.Reader` в транзакции перехода."""

    def facts(cur: sqlite3.Cursor) -> object:
        return reader(cur)

    def initial() -> Row:
        return Row(machine=KEY, state="none", step="", episode="", epoch=0, rev=0, entered=clock.moment(), due=None,
                   tries=0, why="", data=PairData())

    return MachineSpec(key=KEY, states=tuple(PAIR_STATES), events=EVENTS, table=TABLE, facts=facts, initial=initial,
                       data=PairData)


__all__ = ["ANY_INVITE", "EVENTS", "GONE", "KEY", "PAIRING", "TABLE", "spec", "view"]
