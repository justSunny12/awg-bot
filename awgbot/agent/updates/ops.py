"""ops.py — исполнитель договора модуля updates (`api.Api`).

Тела — функциями частей: своя установка (`_self/`: список выпусков и цель, ступень, отметка жизни, итог после
перезапуска), набор (`_fleet/`: ход, откат, шлюзы вне хода, такт), выпуски GitHub (`github/`). Здесь — операции
договора и закрытые методы, которые зовут исполнения портов нижних (`serves.py`), такты и шаги старта этой же
сборки. Публичных методов вне `Api` нет.
"""
from __future__ import annotations

import re
from typing import Final, Mapping, Sequence

from awgbot.agent.slots.model import JoinRelease, SlotId
from awgbot.agent.updates import _aim as aim
from awgbot.agent.updates import _cache as cache
from awgbot.agent.updates import store as st
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import actions, hello, order, outside, plan, view
from awgbot.agent.updates._fleet import tick as fleet_tick
from awgbot.agent.updates._self import apply as own
from awgbot.agent.updates._self import target as tg
from awgbot.agent.updates.github.release import plain
from awgbot.agent.updates.model import (ASSET, REPO, AliveBy, Checked, FleetGw, Gate, Install, Installed, Plan,
                                        ReleaseRef, Rolled, Run, RunId, Tag, UpdatesState, Url)
from awgbot.agent.wire.gwchan.kinds import Json, Kind, Message
from awgbot.common import version
from awgbot.proto import release as own_release
from awgbot.proto.errors import ApiError, clip
from awgbot.proto.types import Moment, Version

_TAG: Final = re.compile(r"v?\d+\.\d+\.\d+(\.\d+)?")


def _ref(r: object) -> ReleaseRef:
    from awgbot.agent.updates.github.release import Release
    assert isinstance(r, Release)
    return ReleaseRef(tag=r.tag, asset_url=r.asset_url, sha256=r.sha256, sig_url=r.sig_url,
                      generation=r.awg_generation())


class Updates:
    def __init__(self, ctx: Ctx) -> None:
        self._c = ctx

    # ── своя установка: что видно ────────────────────────────────────────────
    def state(self) -> UpdatesState:
        return tg.state(self._c)

    def installed(self) -> Installed:
        from awgbot.agent.updates.github.pick import is_release_build
        inst = cache.installed()
        got = cache.cached(self._c, strict=False)
        release = inst is not None and got is not None and is_release_build(inst, got)
        return Installed(version=plain(own_release.VERSION), digest=cache.digest(self._c), release_build=release,
                         generation=version.supply(self._c.lock).generation)

    def install(self) -> Install:
        got = self._c.host.state()
        return Install(busy=bool(got.busy), guard=self._c.host.guard_armed(), jobs=tuple(got.jobs))

    def releases(self) -> list[ReleaseRef] | None:
        got = cache.cached(self._c, strict=False)
        return None if got is None else [_ref(r) for r in got]

    def pick(self) -> ReleaseRef | None:
        from awgbot.agent.updates.github import pick as pk
        inst, rels = cache.installed(), cache.cached(self._c)
        if inst is None or rels is None or not pk.is_release_build(inst, rels):
            return None
        got = pk.pick_target(inst, rels, own_release.LINE, aim.ceiling(self._c))
        return None if got is None else _ref(got)

    def gate(self, target: Tag) -> Gate | None:
        return tg.gate(self._c, target)

    def asset_url(self, tag: Tag) -> Url:
        if _TAG.fullmatch(str(tag).strip()) is None:
            raise ApiError("invalid", {"why": "tag", "detail": clip(tag, 32)})
        return (f"https://github.com/{self._c.conf.get(REPO)}/releases/download/v{plain(str(tag).strip())}/"
                f"{self._c.conf.get(ASSET)}")

    # ── своя установка: действия ─────────────────────────────────────────────
    def check(self) -> Checked:
        return tg.check(self._c)

    def mute(self, on: bool) -> None:
        self._c.store.put(st.MUTED, "1" if on else "0")

    def restart(self) -> None:
        own.restart(self._c)

    def apply(self, target: ReleaseRef, hold: RunId = "") -> None:
        own.apply(self._c, target, hold)

    def alive(self, reason: AliveBy) -> bool:
        return own.alive(self._c, reason)

    def commit(self) -> None:
        self._c.host.commit()

    def revert(self, to: Version = "") -> None:
        own.revert(self._c, to)

    def revert_ready(self, to: Version = "") -> bool:
        return self._c.host.revert_ready(to)

    def rolled_take(self) -> Rolled | None:
        return own.rolled_take(self._c)

    # ── набор: что видно ─────────────────────────────────────────────────────
    def plan(self, target: Tag = "") -> Plan:
        return view.plan_of(self._c, target)

    def run(self) -> Run | None:
        return view.current(self._c)

    def gateways(self) -> list[FleetGw]:
        return view.gateways(self._c)

    def gateway(self, slot: SlotId) -> FleetGw | None:
        return view.one(self._c, slot)

    def running(self) -> bool:
        return plan.running(self._c)

    def release(self) -> Tag:
        return aim.release(self._c)

    # ── набор: действия администратора ───────────────────────────────────────
    def fleet_start(self, tag: Tag) -> RunId:
        return actions.fleet_start(self._c, tag)

    def fleet_retry(self) -> RunId | None:
        return actions.fleet_retry(self._c)

    def fleet_gw_retry(self, slot: SlotId) -> None:
        actions.fleet_gw_retry(self._c, slot)

    # ── исполнениям портов нижних (`serves.py`) ──────────────────────────────
    def _for_join(self) -> JoinRelease | None:
        """Выпуск для команды подключения — версия сервера (каждый выпуск — всему парку); выпуска этой версии в
        сохранённом списке нет (своя сборка или выпуск, удалённый с GitHub) — шлюз ставится только из набора
        (`kit`). Выпуски ещё не проверялись — `None`."""
        if aim.releases(self._c) is None:
            return None
        return JoinRelease(version=plain(own_release.VERSION),
                           kit=aim.release_of(self._c, own_release.VERSION) is None)

    def _in_flight(self) -> bool:
        """Какой-либо шлюз посреди своей команды — шаг хода, догон, следование или сданный возврат — и держит
        очередь (`outside.in_flight`: то же определение, что у очереди и хода, со сроком `LOST_AFTER_S` без сессии)."""
        return outside.in_flight(self._c)

    def _opened(self, slot: SlotId, version: str) -> Sequence[tuple[Kind, Mapping[str, Json]]]:
        if not self._c.fleet:
            return ()
        got = hello.hello(self._c, int(slot), version)
        fleet_tick.decided(self._c, got.emits, got.live)
        fleet_tick.kick(self._c)
        # слово в эту же сессию: команда, которую шлюз мог не получить или итог которой мог потеряться, или сданный
        # возврат (вслед за сервером или откат удержания) тем же номером; сданная фиксация — ещё раз, однажды
        words: list[tuple[Kind, Mapping[str, Json]]] = []
        for _slot, kind, body in got.send:
            if kind == "upd":
                words.append(("upd", body))
            elif kind == "upd_revert":
                words.append(("upd_revert", body))
            elif kind == "upd_commit":
                words.append(("upd_commit", body))
        return words

    def _word(self, slot: SlotId, msg: Message) -> Sequence[tuple[Kind, Mapping[str, Json]]]:
        if not self._c.fleet or msg.kind != "upd_ack":
            return ()
        got = order.ack(self._c, int(slot), dict(msg.body))
        if got is None:
            return ()                                     # запись не тронута — такт будить незачем
        fleet_tick.decided(self._c, got.emits, got.live)
        fleet_tick.kick(self._c)
        return ()

    def _closed(self, slot: SlotId) -> None:
        """Сессия шлюза закрылась посреди его команды (шаг в пути или сданный возврат любого вида —
        `outside.away`, то же определение, что у очереди и хода): такт отмечает обрыв — очередь «по одному» шлюз
        держит и без сессии, но не дольше `LOST_AFTER_S` от обрыва; по сроку следующему команду даст такт, которого
        будит сам срок."""
        if self._c.fleet and outside.away(self._c, int(slot)):
            fleet_tick.kick(self._c)

    # ── тактам и шагам старта этой сборки ────────────────────────────────────
    def _check_tick(self) -> None:
        tg.tick_check(self._c)

    def _check_start(self) -> None:
        if self._c.store.get(st.MUTED) == "1" or cache.check_recent(self._c):
            return
        tg.tick_check(self._c)

    def _fleet_tick(self) -> Moment | None:
        return fleet_tick.run_job(self._c)

    def _prev_sweep(self) -> None:
        own.prev_sweep(self._c)

    def _on_start(self) -> None:
        cache.adopt_installed_digest(self._c)
        own.confirm(self._c)
        own.aborted(self._c)
        if self._c.fleet and self._c.host.rolled():
            from awgbot.agent.updates._fleet import rollback
            # события и запись хода; шаги отката — такту
            fleet_tick.process(self._c, rollback.rolled(self._c), plan.once(self._c))

    def _alive_self(self) -> None:
        """Сервер без адаптера Telegram: сторож взведён — отметка жизни от подъёма сокета (ждать ответа Telegram
        не от кого — иначе сторож откатывал бы каждое обновление)."""
        if self._c.telegram is None or not self._c.host.guard_armed():
            return
        if not self._c.telegram.adapter().on:
            own.alive(self._c, "agent")

    def _rolled_told(self, mark: str) -> None:
        """О метке отката сказано (или сказать некому): та же метка — прочь (сравнение моментов: событие несёт
        момент в поясе хранения, метка — как её записал установщик)."""
        at = str(self._c.host.rolled().get("at") or "")
        try:
            same = bool(at) and self._c.clock.parse(at) == self._c.clock.parse(mark)
        except ValueError:
            same = at == mark
        if same:
            self._c.host.rolled_drop(at)


__all__ = ["Updates"]
