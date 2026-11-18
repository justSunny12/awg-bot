"""Догадки о сборке модуля identity и подставные порты-вызовы — в одном месте: договор называет их не до конца.

Что взято из договора: `identity/build.py::build(base, …) -> Built[Api]`; нижний сосед — `access.Api`
(`access.changed`); порты у себя — `Completes` (место на каждое назначение кода, «`Mapping[TargetPurpose,
Bind[Completes]]` конструктора»), `Profiled`, `PeerNamed`; исполнение порта `access.Actors` —
`identity/serves.py::Actors`; исполнения «соседа нет» — `identity/serves.py::NoCompletes`, `NoProfiles`, `NoPeer`.

Догадки (правятся здесь на стыке):
- имена аргументов `build`: `access`, `completes`, `profiled`, `peer_named`; места портов — `Bind`;
- `serves.Actors(identity_api)` — конструктор берёт исполнителя `Api` модуля; `NoCompletes()`, `NoProfiles()`,
  `NoPeer()` — без аргументов;
- «перезапуск» — повторная сборка модуля над той же базой (новый исполнитель, то же ядро).

Порты `Completes`, `Profiled`, `PeerNamed` — вызываемые протоколы (`__call__`): их подставляет
`tests5.kit.neighbour.fake_call` (исходы по порядку, последний остаётся, незаданный — провал, `reset()`).
"""
from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any, Mapping

from awgbot.agent.access import api as access_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.kernel.wiring import Base, Built
from tests5.kit import EventLog, Stand, bound, fake, stand
from tests5.kit.neighbour import fake_call

class Ports:
    """Подставные соседи и порты identity одного стенда."""

    def __init__(self) -> None:
        self.access = fake(access_api.Api)
        self.access.answer("changed", None)
        self.profile = fake_call(identity_api.Completes, "identity.Completes[profile]")
        self.holder = fake_call(identity_api.Completes, "identity.Completes[holder]")
        self.profiled = fake_call(identity_api.Profiled)
        self.peer = fake_call(identity_api.PeerNamed)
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
                "peer_named": bound(identity_serves.NoPeer(), "identity.peer_named")}
    return {"access": ports.access,
            "completes": {"profile": bound(ports.profile, "identity.completes.profile"),
                          "holder": bound(ports.holder, "identity.completes.holder")},
            "profiled": bound(ports.profiled, "identity.profiled"),
            "peer_named": bound(ports.peer, "identity.peer_named")}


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


__all__ = ["Ports", "identity_stand", "rebuild", "subjects", "tg", "why", "with_access"]
