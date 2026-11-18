"""_core.py — общее исполнителя модуля firewall: настройки, кто действует, сборка спецификации.

Настройки фильтра — свои (`model.SETTINGS`): читаются при каждом обращении, пишутся записью владельца
(`Conf.put`: своя реакция не зовётся, такты верхних будятся). Списки в файле — перечнями YAML; объявления
со списком по умолчанию `()` типизированы пустым кортежем, поэтому чтение и запись идут здесь, одним
приведением к перечню строк и портов.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Final, Mapping, Sequence, cast

from awgbot.agent.firewall._host import Host
from awgbot.agent.firewall.spec.resolve import Remembered
from awgbot.agent.firewall.api import FactsUnknown, Sections, Sshd
from awgbot.agent.firewall.model import ALLOW, ENABLED, OPEN_TCP, OPEN_UDP, SSH_PORT, By, Channel, Extra
from awgbot.agent.firewall.spec import allow as spec_allow
from awgbot.agent.firewall.spec import build as spec_build
from awgbot.agent.firewall.spec.facts import Gather
from awgbot.agent.firewall.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf, Declared
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused, api_error
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.slots import api as slots_api
from awgbot.core.fw.model import HostSpec
from awgbot.proto.errors import ApiError

_CHANNELS: Final[Mapping[str, Channel]] = {"telegram": "chat", "cli": "terminal"}


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def facts_refusal(e: FactsUnknown) -> ApiError:
    """Раздел резерва не узнан — отказ общей формы: службы хоста, что не ответила резерву (`__cause__`),
    иначе — без названной операции."""
    cause = e.__cause__
    if isinstance(cause, HostRefused):
        return api_error(cause.refusal)
    return ApiError("unavailable", {"via": "core", "op": "", "code": "unavailable", "why": "", "detail": ""})


@dataclass
class Core:
    conf: Conf
    host: Host
    store: Store
    events: Emitter
    clock: Clock
    actor: Callable[[], str | None]
    gather: Gather
    names: Remembered
    sections: Bind[Sections]
    sshd: Bind[Sshd]
    slots: slots_api.Api

    # ── настройки ────────────────────────────────────────────────────────────
    def enabled(self) -> bool:
        return bool(self.conf.get(ENABLED))

    def allow(self) -> list[str]:
        got: Sequence[object] = self.conf.get(ALLOW) or ()
        return [str(x) for x in got]

    def ssh_port(self) -> int:
        return int(self.conf.get(SSH_PORT))

    def open_tcp(self) -> list[object]:
        return list(self.conf.get(OPEN_TCP) or ())

    def open_udp(self) -> list[object]:
        return list(self.conf.get(OPEN_UDP) or ())

    def _put(self, decl: Declared[Any], value: object) -> None:
        self.conf.put(cast("Declared[object]", decl), value)

    def put(self, *, allow: Sequence[str] | None = None, enabled: bool | None = None,
            open_tcp: Sequence[int] | None = None, open_udp: Sequence[int] | None = None,
            ssh_port: int | None = None) -> None:
        if allow is not None:
            self._put(ALLOW, [str(x) for x in allow])
        if enabled is not None:
            self.conf.put(ENABLED, bool(enabled))
        if open_tcp is not None:
            self._put(OPEN_TCP, [int(p) for p in open_tcp])
        if open_udp is not None:
            self._put(OPEN_UDP, [int(p) for p in open_udp])
        if ssh_port is not None:
            self.conf.put(SSH_PORT, int(ssh_port))

    # ── кто действует ────────────────────────────────────────────────────────
    def by(self, user: str = "") -> By:
        """Канал — по актору вызова; имя — только с терминала. Актор не назван или не из известных —
        терминал: от канала зависит, сузится ли список сразу или пробой, и безопасная ветка — проба."""
        kind = (self.actor() or "").partition(":")[0]
        channel = _CHANNELS.get(kind, "terminal")
        return By(channel=channel, user=user[:32] if channel == "terminal" else "")

    def epoch(self) -> float:
        return self.clock.now().timestamp()

    # ── спецификация ─────────────────────────────────────────────────────────
    def allowed(self) -> spec_allow.Allowed:
        """Список входа адресами — без прочих фактов таблицы: имена, удержанные адреса принятой, туннельные
        записи."""
        held = _held(self.host.accepted())
        return spec_allow.allowed(self.allow(), self.names.resolve, lambda: held, self.gather.tunnel_nets())

    def spec(self, allow: Sequence[str] | None = None, filter: bool | None = None) -> spec_build.Spec:
        """Таблица по фактам и настройкам; `allow`, `filter` — вместо настроек. Факт не узнать —
        `HostRefused` службы хоста или `FactsUnknown` раздела резерва: таблица не собирается."""
        extra: Extra = self.sections.get().extra()
        accepted = self.host.accepted()
        f = self.gather.facts(extra, accepted)
        held = _held(accepted)
        entries = list(allow) if allow is not None else self.allow()
        a = spec_allow.allowed(entries, self.names.resolve, lambda: held, f.tunnel_nets4)
        sshd = self.sshd.get().listening()
        return spec_build.build(f, a, filter=self.enabled() if filter is None else bool(filter),
                                ssh_port=self.ssh_port(), open_tcp=self.open_tcp(), open_udp=self.open_udp(),
                                sshd=None if sshd is None else [int(p) for p in sshd], accepted=accepted)


def _held(accepted: HostSpec | None) -> dict[str, list[str]]:
    """Имя списка → адреса, с которыми оно стоит в принятой таблице."""
    if accepted is None:
        return {}
    return {str(n.name): [str(x) for x in n.nets] for n in accepted.ssh_notes}


__all__ = ["Core", "facts_refusal", "failed"]
