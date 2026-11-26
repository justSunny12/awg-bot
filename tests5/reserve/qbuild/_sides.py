"""_sides.py — подставные стороны кворума: `ServerQuorum` в одиночку, без движка и базы.

Каждая сторона (`lead`, `qk`, `probes`, `gw`, `sections`, `pause`, `card`, `cand`, `pkeys`, `host`, `qback`,
`peer_card`, а у сокетов — `task` и `voters`) — объект,
который на любой вход пишет вызов в общий список мира (`World.calls`: имя `сторона.вход` и аргументы, по порядку) и
отдаёт ответ, названный тестом (`World.answers`); `breaks("qk.tick")` — вход с этого места бросает, `mends` — снова
отвечает. Вызов пишется до исхода: сорвавшийся тоже виден. Движок — подставной: `view(SessionView)` отдаёт проекцию
сессии мира (`World.session`, правка — `sess(up=…, since=…)`) и тоже пишется в список (`engine.view`).

Таблица слов — настоящая, с обработчиками стороны лидера, как их называет сборка (`build.lead_routes`).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any, Callable, cast

from awgbot.agent.reserve.fsm.views import SessionView
from awgbot.agent.reserve.quorum import build as quorum_build
from awgbot.agent.reserve.quorum.qback_side import qback_routes
from awgbot.agent.reserve.quorum.quorum import ServerQuorum
from awgbot.agent.reserve.quorum.routes import Routes

UP = SessionView(up=True, since=None, down_since=None, peer_st=None, peer_st_at=None, peer_version="", line_peer="")


def _answers() -> dict[str, Any]:
    return {"lead.word_in": True, "qk.ok_in": True, "probes.qprobe_in": True, "gw.word": True, "pause.opened": ()}


@dataclass
class World:
    calls: list[tuple[str, tuple[Any, ...]]] = field(default_factory=list)
    broken: set[str] = field(default_factory=set)
    answers: dict[str, Any] = field(default_factory=_answers)
    session: SessionView = UP
    routes: Any = None
    q: Any = None

    # ── швы ──────────────────────────────────────────────────────────────────
    def breaks(self, *names: str) -> None:
        self.broken.update(names)

    def mends(self, *names: str) -> None:
        self.broken.difference_update(names)

    def sess(self, **kw: Any) -> None:
        """Правка проекции сессии канала пары."""
        self.session = replace(self.session, **kw)

    def note(self, name: str, *args: Any) -> Any:
        self.calls.append((name, args))
        if name in self.broken:
            raise RuntimeError("DUMMY")
        return self.answers.get(name)

    # ── чтения стенда ────────────────────────────────────────────────────────
    def mark(self) -> None:
        """С этого места считать вызовы заново."""
        self.calls.clear()

    def names(self, *only: str) -> list[str]:
        return [name for name, _ in self.calls if not only or name in only]

    def args(self, name: str) -> list[tuple[Any, ...]]:
        return [args for n, args in self.calls if n == name]


class Part:
    """Сторона: любой вход — запись в список мира и ответ, названный тестом."""

    def __init__(self, world: World, name: str) -> None:
        self._world = world
        self._name = name

    def __getattr__(self, op: str) -> Callable[..., Any]:
        if op.startswith("_"):
            raise AttributeError(op)

        def call(*args: Any, **kw: Any) -> Any:
            return self._world.note(f"{self._name}.{op}", *args, *kw.values())
        return call


class EngineStub:
    def __init__(self, world: World) -> None:
        self._world = world

    def view(self, kind: type, *, cur: Any = None) -> Any:
        self._world.note("engine.view", kind)
        return self._world.session


def make() -> World:
    """Мир с открытой сессией канала пары; стороны отвечают «взял» на свои слова и пусто на остальное."""
    w = World()
    lead, qk, probes, gw = (cast(Any, Part(w, name)) for name in ("lead", "qk", "probes", "gw"))
    socks: Any = SimpleNamespace(task=Part(w, "task"), voters=Part(w, "voters"))
    w.routes = Routes()
    cand, pkeys, host, qback = (cast(Any, Part(w, name)) for name in ("cand", "pkeys", "host", "qback"))
    quorum_build.lead_routes(w.routes, lead=lead, qk=qk, probes=probes, gw=gw)
    quorum_build.cand_routes(w.routes, side=cand, pkeys=pkeys)
    qback_routes(w.routes, qback)
    w.q = ServerQuorum(cast(Any, EngineStub(w)), lead, qk, probes, socks, gw, cast(Any, Part(w, "sections")),
                       cast(Any, Part(w, "pause")), cast(Any, Part(w, "card")), w.routes, cand=cand, pkeys=pkeys,
                       host=host, qback=qback, peer_card=cast(Any, Part(w, "peer_card")))
    return w


__all__ = ["UP", "World", "make"]
