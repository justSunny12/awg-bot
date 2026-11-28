"""_core.py — общее исполнителя модуля firewall: настройки, кто действует, сборка спецификации.

Настройки фильтра — свои (`model.SETTINGS`): читаются при каждом обращении, пишутся записью владельца
(`Conf.put`: своя реакция не зовётся, такты верхних будятся). Списки в файле — перечнями YAML: чтение и
запись идут здесь, приведением к перечню строк и портов, и всегда своей константой объявления.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Final, Mapping, Sequence

from awgbot.agent.firewall._host import Host
from awgbot.agent.firewall.spec.resolve import Remembered
from awgbot.agent.firewall.needs import Sshd
from awgbot.agent.firewall.model import ALLOW, ENABLED, OPEN_TCP, OPEN_UDP, SSH_PORT, By, Channel
from awgbot.agent.firewall.spec import allow as spec_allow
from awgbot.agent.firewall.spec import build as spec_build
from awgbot.agent.firewall.spec.facts import Gather
from awgbot.agent.firewall.store import Store
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.slots import api as slots_api
from awgbot.core.fw.model import HostSpec
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.firewall")

_CHANNELS: Final[Mapping[str, Channel]] = {"telegram": "chat", "cli": "terminal"}


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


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

    def put(self, *, allow: Sequence[str] | None = None, enabled: bool | None = None,
            open_tcp: Sequence[int] | None = None, open_udp: Sequence[int] | None = None,
            ssh_port: int | None = None) -> None:
        if allow is not None:
            self.conf.put(ALLOW, [str(x) for x in allow])
        if enabled is not None:
            self.conf.put(ENABLED, bool(enabled))
        if open_tcp is not None:
            self.conf.put(OPEN_TCP, [int(p) for p in open_tcp])
        if open_udp is not None:
            self.conf.put(OPEN_UDP, [int(p) for p in open_udp])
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
        `HostRefused` службы хоста: таблица не собирается."""
        accepted = self._accepted()
        f = self.gather.facts(accepted)
        held = _held(accepted)
        entries = list(allow) if allow is not None else self.allow()
        a = spec_allow.allowed(entries, self.names.resolve, lambda: held, f.tunnel_nets4)
        sshd = self.sshd.get().listening()
        return spec_build.build(f, a, filter=self.enabled() if filter is None else bool(filter),
                                ssh_port=self.ssh_port(), open_tcp=self.open_tcp(), open_udp=self.open_udp(),
                                sshd=None if sshd is None else [int(p) for p in sshd], accepted=accepted)

    def _accepted(self) -> HostSpec | None:
        """Принятая для сборки. Образ есть, а не прочитан (`failed{read}`), — таблица собирается как без принятой:
        образ — производное от данных модуля, и постановка его заменяет; иначе ни сверка, ни правка его бы не
        сменили, и таблица хоста застыла бы до ручного удаления файла. Теряются только прежние значения
        неузнанных фактов (удержанные адреса имён, порты при неузнанном sshd) — на одну постановку."""
        try:
            return self.host.accepted()
        except HostRefused as e:
            if (e.refusal.code, e.refusal.why) != ("failed", "read"):
                raise
            log.warning("файервол: принятая таблица не прочитана — ставлю заново: %s", e)
            return None


def _held(accepted: HostSpec | None) -> dict[str, list[str]]:
    """Имя списка → адреса, с которыми оно стоит в принятой таблице."""
    if accepted is None:
        return {}
    return {str(n.name): [str(x) for x in n.nets] for n in accepted.ssh_notes}


__all__ = ["Core", "failed"]
