"""_cand.py — части стенда общей сборки для сторон кандидата: ядро с записью «диск» в журнал стенда, эпоха своего
голосующего на миг слова шлюзу основы, игрушечный сосед движка, принимающий одно событие."""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable

from awgbot.agent.reserve.fsm.table import Event, MachineSpec, Next, Row, Transition
from tests5.reserve.fsm._make import Data, initial


class Disk:
    """Ядро для сборки: `to_disk` кладёт в журнал стенда стадию решения кандидата на этот миг."""

    def __init__(self, bench: Any) -> None:
        self._bench = bench

    def to_disk(self) -> None:
        self._bench.log.append(("disk", self._bench.stage()))
        self._bench.rig.kernel.to_disk()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._bench.rig.kernel, name)


class OwnEpoch:
    """Эпоха своего голосующего о её линии на этот миг — в запись журнала о слове шлюзу основы."""

    def __init__(self, bench: Any) -> None:
        self._bench = bench

    @property
    def epoch(self) -> int | None:
        built = self._bench.built
        seen = built.socks.voters.seen(self._bench.her_iface) if built is not None else None
        return int(seen.epoch) if seen is not None else None


def hearing(key: str, kind: str, heard: list[Any], fail: Callable[[], bool]) -> MachineSpec[Any]:
    """Игрушечный сосед, который берёт одно событие: тело — в перечень стенда; по слову теста — отказ."""

    def takes(row: Row, ev: Event, f: object) -> bool:
        return True

    def note(row: Row, ev: Event, f: object) -> Next:
        if fail():
            raise RuntimeError("DUMMY")
        heard.append(ev.body)
        data: Any = row.data
        return Next(row=replace(row, data=replace(data, n=data.n + 1)))

    name: Any = key
    events: Any = (kind,)
    return MachineSpec(key=name, states=("idle",), events=events,
                       table=(Transition(f"{key}.X1", (), kind, takes, note),), facts=lambda cur: {},
                       initial=initial(key, "idle"), data=Data)


__all__ = ["Disk", "OwnEpoch", "hearing"]
