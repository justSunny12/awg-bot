"""Догадки о сборке модуля identity и подставные порты-вызовы — в одном месте: договор называет их не до конца.

Что взято из договора: `identity/build.py::build(base, …) -> Built[Api]`; нижний сосед — `access.Api`
(`access.changed`); порты у себя — `Completes` (место на каждое назначение кода, «`Mapping[TargetPurpose,
Bind[Completes]]` конструктора»), `Profiled`, `PeerNamed`; исполнение порта `access.Actors` —
`identity/serves.py::Actors`; исполнения «соседа нет» — `identity/serves.py::NoCompletes`, `NoProfiles`, `NoPeer`.

Догадки (правятся здесь на стыке):
- имена аргументов `build`: `access`, `completes`, `profiled`, `peer`; места портов — `Bind`;
- `serves.Actors(identity_api)` — конструктор берёт исполнителя `Api` модуля; `NoCompletes()`, `NoProfiles()`,
  `NoPeer()` — без аргументов;
- «перезапуск» — повторная сборка модуля над той же базой (новый исполнитель, то же ядро).

Порты `Completes`, `Profiled`, `PeerNamed` — вызываемые протоколы (`__call__`): общий подставной сосед
`tests5.kit.fake` их не берёт (методов без «_» у них нет), поэтому здесь — узкий `CallPort` с тем же
приёмом сценария (`tests5.kit.script`): исходы по порядку, последний остаётся, незаданный — провал.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any, Callable, Mapping

from awgbot.agent.access import api as access_api
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.proto.errors import ApiError
from tests5.kit import EventLog, Stand, bound, fake, stand
from tests5.kit.script import Outcome, Script

CALL = "__call__"


class CallPort:
    """Подставной вызываемый порт: `answer(v)`, `answer_with(fn)`, `refuse(name, data)`, `raises(e)`, `reset()`;
    `calls` — аргументы вызовов по порядку."""

    def __init__(self, name: str) -> None:
        self._script = Script(name)

    def reset(self) -> "CallPort":
        """Забыть заданные исходы (журнал вызовов остаётся): дальше — только то, что задано после."""
        self._script._plan.pop(CALL, None)
        return self

    def answer(self, value: Any = None) -> "CallPort":
        self._script.add(CALL, Outcome(value=value))
        return self

    def answer_with(self, fn: Callable[..., Any]) -> "CallPort":
        self._script.add(CALL, Outcome(fn=lambda args: fn(*args)))
        return self

    def refuse(self, name: str, data: Mapping[str, object] | None = None) -> "CallPort":
        self._script.add(CALL, Outcome(error=ApiError(name, data)))
        return self

    def raises(self, error: BaseException) -> "CallPort":
        self._script.add(CALL, Outcome(error=error))
        return self

    @property
    def calls(self) -> list[tuple[Any, ...]]:
        """Аргументы вызовов по порядку (именованные — следом за позиционными)."""
        return [c["args"] for c in self._script.of(CALL)]

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._script.take(CALL, {"args": args + tuple(kwargs.values())})


class Ports:
    """Подставные соседи и порты identity одного стенда."""

    def __init__(self) -> None:
        self.access = fake(access_api.Api)
        self.access.answer("changed", None)
        self.profile = CallPort("identity.Completes[profile]")
        self.holder = CallPort("identity.Completes[holder]")
        self.profiled = CallPort("identity.Profiled")
        self.peer = CallPort("identity.PeerNamed")
        self.peer.answer([])                               # пары нет: пара никого не называет

    def changed(self) -> list[Mapping[str, Any]]:
        """Вызовы `access.changed` по порядку."""
        return self.access.calls_of("changed")


def _deps(ports: Ports, role: str) -> dict[str, Any]:
    from awgbot.agent.identity import serves as identity_serves
    if role == "gateway":
        return {"access": ports.access,
                "completes": {"profile": bound(identity_serves.NoCompletes(), "identity.completes.profile"),
                              "holder": bound(identity_serves.NoCompletes(), "identity.completes.holder")},
                "profiled": bound(identity_serves.NoProfiles(), "identity.profiled"),
                "peer": bound(identity_serves.NoPeer(), "identity.peer")}
    return {"access": ports.access,
            "completes": {"profile": bound(ports.profile, "identity.completes.profile"),
                          "holder": bound(ports.holder, "identity.completes.holder")},
            "profiled": bound(ports.profiled, "identity.profiled"),
            "peer": bound(ports.peer, "identity.peer")}


def identity_stand(tmp_path: str | Path, *, ports: Ports | None = None, role: str = "server") -> tuple[Stand, Ports]:
    """Модуль identity своей сборкой над подставными соседями (у шлюза — исполнения «соседа нет»)."""
    from awgbot.agent.identity import build as identity_build
    ports = ports or Ports()
    st = stand(identity_build.build, "identity", tmp_path, role=role, **_deps(ports, role))   # type: ignore[arg-type]
    return st, ports


def rebuild(st: Stand, ports: Ports, *, role: str = "server") -> Built[Any]:
    """Перезапуск процесса глазами модуля: новая сборка над той же базой и теми же часами."""
    from awgbot.agent.identity import build as identity_build
    made = identity_build.build(st.base, **_deps(ports, role))
    return made[0] if isinstance(made, tuple) else made


def with_access(st: Stand, ports: Ports, *, owners: Any) -> tuple[Built[Any], Any]:
    """Модуль access над той же базой, с портом участников — исполнением `identity/serves.py::Actors` над
    собранным identity: «кто я» и проверки диспетчера идут по настоящим привязкам и ролям. Отдаёт собранный
    access и его `Guard`. Сигналы access — в свой `EventLog` (`built_events`)."""
    from awgbot.agent.access import build as access_build
    from awgbot.agent.access import serves as access_serves
    from awgbot.agent.access.model import table
    from awgbot.agent.identity import api as identity_api
    from awgbot.agent.identity import serves as identity_serves
    events = EventLog("access", kernel=st.kernel)
    base: Base = dataclasses.replace(st.base, events=events)
    rules = dict(table({"access": access_api.Api, "identity": identity_api.Api}))
    built = access_build.build(base, rules=rules, actors=bound(identity_serves.Actors(st.api), "access.actors"),
                               owners=bound(owners, "access.owners"), fence=bound(access_serves.NoFence(), "access.fence"))
    built = built[0] if isinstance(built, tuple) else built
    return built, access_build.guard(built)


def tg(subject: int | str, label: str = "", handle: str = "") -> BindingRef:
    """Привязка Telegram для перечней `admin_put` и `peer_admin_put`."""
    return BindingRef(provider="telegram", subject=str(subject), label=label, handle=handle)


def subjects(participant: Any) -> list[tuple[str, str]]:
    """Привязки участника «поставщик, номер» по порядку появления."""
    return [(b.provider, b.subject) for b in participant.bindings]


def why(e: Any) -> tuple[str, object]:
    """Код и причина отказа из `pytest.raises(ApiError)`."""
    return e.value.name, e.value.data.get("why")


__all__ = ["CallPort", "Ports", "identity_stand", "rebuild", "subjects", "tg", "why", "with_access"]
