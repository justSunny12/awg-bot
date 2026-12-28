"""running.py — живое сообщение хода обновления (`bot/live.py`): ключ сообщения — `fleet:<ход>`, вид — по прочитанному
ходу.

Строка хода читает от имени человека чата одной пачкой ход, шлюзы набора, план и слоты (итог `done` — ещё репозиторий
выпусков для ссылки на список изменений), а каналы — только когда есть шлюз не на связи: им нужно «был на связи».
Состояние — из прочитанного хода, а не из варианта строки: строка могла отстать, и показ рисует то, что есть сейчас.
Две оговорки. Прочитанный ход — уже другой (`run.id` не тот, что у строки): строка — шаблоном, чужой ход в это
сообщение не ложится. Строка закрывает сообщение (`live_end`), а ход ещё идёт: закрытое сообщение больше не правится,
и выглядеть оно обязано итогом — тоже шаблоном строки. Отказ чтения — шаблоном строки (`live.deliver`).

Кнопки итога строит таблица действий строки (`events/actions.py`) — они в `note.markup`; у строк хода их нет.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone, tzinfo
from typing import Any, Final

from awgbot.agent.notify.eventq.model import Event
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings.model import Value, Zone
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Channel, Slot
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import REPO, FleetGw, Plan, Reason, Run
from awgbot.bot import live, reads
from awgbot.bot.agent import Link
from awgbot.bot.events import compose
from awgbot.bot.events.compose import Note
from awgbot.bot.fleet import hosts
from awgbot.common.clock import show_zone
from awgbot.render import hosts as words
from awgbot.render import moment
from awgbot.render import running as page
from awgbot.render.clock import Clock
from awgbot.render.fleet import why_words

PREFIX: Final = "fleet"
ENDED: Final = frozenset({"done", "rolled_back", "rollback_failed"})
_AWAY: Final = frozenset({"away", "stayed", "absent"})        # строка говорит «не на связи с …»


def key(run: str) -> str:
    return f"{PREFIX}:{run}"


def _why(reason: Reason | None) -> str:
    return "" if reason is None else why_words(str(reason.why), str(reason.code), str(reason.key), int(reason.n))


def _order(run: Run, rows: Sequence[Slot], fleet: dict[int, FleetGw]) -> list[Slot]:
    """Шлюзы в порядке хода: сделавшие шаг — как шли, затем тот, на ком ход не удался, затем прочие — резервные, последним
    тот, что несёт трафик (так их обходит ход)."""
    went = [int(s.slot) for s in run.steps if s.slot is not None]
    if run.failed_slot is not None:
        went.append(int(run.failed_slot))
    first = list(dict.fromkeys(went))

    def place(row: Slot) -> tuple[int, int]:
        n = int(row.id)
        g = fleet.get(n)
        return (first.index(n), 0) if n in first else (len(first), int(bool(g is not None and g.active)))
    known = [row for row in rows if int(row.id) in fleet]
    return sorted(known, key=place)


class _Shown:
    """Что показ знает о хостах этой строки: ход, шлюзы набора, их строки слотов, план, часы показа и «был на связи»."""

    def __init__(self, run: Run, fleet: dict[int, FleetGw], rows: list[Slot], plan: Plan, clock: Clock,
                 seen: dict[int, str]) -> None:
        self.run, self.fleet, self.rows, self.plan, self.clock, self.seen = run, fleet, rows, plan, clock, seen
        self.names = {int(r.id): r for r in rows}

    def state(self, row: Slot) -> hosts.Gw:
        return hosts.gateway(self.fleet[int(row.id)], self.run, str(self.run.tag))

    def door(self, slot: int) -> str:
        row = self.names.get(int(slot))
        return page.door(int(slot), str(row.name) if row is not None else "")

    def plain(self, slot: int) -> str:
        row = self.names.get(int(slot))
        return page.plain(int(slot), str(row.name) if row is not None else "")

    def _success(self, state: str) -> str:
        """Хост встал на выпуск хода, и ход идёт вперёд; в откате и в итогах хост называет свою версию."""
        return words.SUCCESS if state == "done" and self.run.state == "running" else ""

    def gateway(self, row: Slot) -> page.Host | None:
        st = self.state(row)
        value = self._success(st.state) or words.gateway(st.state, tag=st.tag, prev=st.prev, reason=_why(st.reason),
                                                         seen=self.seen.get(int(row.id), ""))
        if not value:
            return None
        detail = str(st.reason.detail) if st.reason is not None else ""
        label = page.gw_label(int(row.id), str(row.name), str(row.label), over=self.run.state in ENDED)
        return page.Host(label, value, detail)

    def wait(self) -> str:
        w, e = self.plan.wait, self.plan.expect
        if w is not None and w.why == "releases":
            return words.WAIT_RELEASES
        if w is not None or e is not None:
            return words.wait_back([self.plain(int(n)) for n in (e.slots if e is not None else [])])
        return ""

    def server(self) -> page.Host:
        st = hosts.server(self.run, self.plan)
        # ступеней у сервера бывает несколько: до возврата он стоит на последней вставшей, а не на выпуске хода
        at = self.plan.server if st.state in ("next", "last", "turn") else self.run.tag
        value = self._success(st.state) or words.server(st.state, tag=str(at), prev=str(self.run.prev),
                                                        reason=_why(st.reason), wait=self.wait())
        return page.Host(words.SERVER, value, str(st.reason.detail) if st.reason is not None else "")

    def prior(self, many: bool) -> str:
        """Куда возвращаются — готовым HTML: у всех один прежний выпуск или у каждого свой."""
        return words.prior(hosts.back_to(self.run, self.fleet.values()), many)

    def table(self) -> list[page.Host]:
        made = [self.gateway(row) for row in self.rows]
        return [*(h for h in made if h is not None), self.server()]


def _who(run: Run, without: Sequence[int] = (), *, main: bool = True) -> tuple[str, bool]:
    return words.who(*hosts.touched(run, without, main=main))


def _done(v: _Shown, body: str, repo: str) -> str:
    run = v.run
    stepped = [int(s.slot) for s in run.steps if s.slot is not None]
    names = [v.door(n) for n in dict.fromkeys(stepped)]
    server = any(s.slot is None for s in run.steps)
    return page.done(str(run.tag), server, names, body, repo)


def _failed_back(v: _Shown) -> str:
    run = v.run
    stayed: list[page.Stay] = []
    if run.revert_failed_main:
        r = run.reason_main
        stayed.append(page.Stay("", str(v.plan.server or run.tag), _why(r), str(r.detail) if r is not None else ""))
    out: list[int] = []
    for n in run.revert_failed:
        g = v.fleet.get(int(n))
        st = g.step if g is not None else None
        if st is None or st.run != run.id or st.state != "revert_failed":
            continue                                           # вернулся поздним ответом
        out.append(int(n))
        stayed.append(page.Stay(v.door(int(n)), str(st.target or run.tag), _why(st.error),
                                str(st.error.detail) if st.error is not None else ""))
    # сервер вернул сторож — отдельного сообщения об этом нет, а строк хостов в этом итоге нет тоже
    began = _why(run.reason) if hosts.guarded(run) else ""
    absent = [int(r.id) for r in v.rows if v.state(r).state == "absent"]
    left = [*out, *hosts.gone(run, v.fleet.values())]
    main, many = hosts.touched(run, left, main=not run.revert_failed_main)
    if run.revert_failed_main:                                 # откат кончился на сервере: шлюзы остались с ним
        return page.failed_back(stayed, "", "", [], str(run.tag), with_server=many, began=began)
    back = words.who(main, many)[0] if main or many else ""
    return page.failed_back(stayed, back, v.prior(main and many > 0 or many > 1), [v.door(n) for n in absent], str(run.tag),
                            lost=bool(run.restored) and hosts.moved(run, v.fleet.values(), left), began=began)


def _text(v: _Shown, body: str, repo: str) -> str:
    run = v.run
    if run.state == "done":
        return _done(v, body, repo)
    if run.state == "rollback_failed":
        return _failed_back(v)
    if run.state == "rolled_back":
        who, several = _who(run, hosts.gone(run, v.fleet.values()))
        table = v.table()
        why = _why(run.reason)
        return page.cancelled(str(run.tag), v.prior(several), (who, several), table, lost=bool(run.restored),
                              why="" if any(why in h.value for h in table) else why)
    if run.state == "rolling_back":
        who, several = _who(run)
        return page.undoing(str(run.tag), v.prior(several), who, v.table())
    return page.going(str(run.tag), v.table())


def _clock(tz: tzinfo, at: datetime) -> Clock:
    # вход тянет обработчики, а они — этот модуль: берётся при показе, как у часов событий (`bot/zone.py`)
    from awgbot.bot.middleware import ADMIN, clock_for
    return clock_for(ADMIN, tz, at.astimezone(tz))


async def _seen(link: Link, away: list[int], at: datetime) -> tuple[Clock, dict[int, str]]:
    """Часы показа и «был на связи» шлюзов не на связи; чтение не ответило — без срока: строке есть что сказать и так."""
    sl = link.of(slots_api.Api, "slots")
    got = await link.batch(link.of(settings_api.Api, "settings").zone.call(), *(sl.channel.call(n) for n in away))
    zone, *channels = got
    tz = show_zone(zone.name, timezone.utc) if isinstance(zone, Zone) else timezone.utc
    clock = _clock(tz, at)
    seen = {int(c.slot): clock.dt_bare(c.seen_at) for c in channels if isinstance(c, Channel) and c.seen_at is not None}
    return clock, seen


async def build(link: Link, chat: int, event: Event, note: Note) -> Note:
    """Строка хода чату `chat` (чтения — от имени его человека): ход и его хосты по прочитанному; итог — тоже."""
    fields = compose.fields_of(event) or {}
    rid = str(fields.get("run") or "")
    upd = link.of(updates_api.Api, "updates")
    calls: list[Any] = [upd.run.call(), upd.gateways.call(), upd.plan.call(str(fields.get("tag") or "")),
                        link.of(slots_api.Api, "slots").list.call()]
    if event.variant == "done":
        calls.append(link.of(settings_api.Api, "settings").get.call([REPO.key]))
    run, fleet_rows, plan, slot_rows, *more = reads.batch_ok(await link.batch(*calls), "")
    if not isinstance(run, Run) or run.id != rid or not rid:
        return note
    if event.live_end and run.state not in ENDED:
        return note
    fleet = {int(g.slot): g for g in fleet_rows}
    rows = _order(run, slot_rows, fleet)
    # «был на связи» не зависит от «сейчас»: момент строки — лишь опора часов показа
    at = moment.parse_iso(str(event.at), timezone.utc) if event.at else datetime.fromtimestamp(0, timezone.utc)
    probe = _Shown(run, fleet, rows, plan, _clock(timezone.utc, at), {})
    away = [int(r.id) for r in rows if not fleet[int(r.id)].online and probe.state(r).state in _AWAY]
    clock, seen = await _seen(link, away, at) if away else (probe.clock, {})
    shown = _Shown(run, fleet, rows, plan, clock, seen)
    repo: list[Value] = more[0] if more else []
    body = str(plan.body) if hosts.same(str(plan.tag), str(run.tag)) else ""
    return Note(_text(shown, body, repo[0].text if repo else ""), note.markup, note.silent)


live.register(PREFIX, build)


__all__ = ["ENDED", "PREFIX", "build", "key"]
