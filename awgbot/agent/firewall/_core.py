"""_core.py — общее исполнителя модуля firewall: настройки и сборка спецификации.

Настройки фильтра — свои (`model.SETTINGS`): читаются при каждом обращении, пишутся записью владельца
(`Conf.put`: своя реакция не зовётся, такты верхних будятся). Списки в файле — перечнями YAML: чтение и
запись идут здесь, приведением к перечню строк и портов, и всегда своей константой объявления.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from functools import partial
from typing import Sequence

from awgbot.agent.firewall._host import Host
from awgbot.agent.firewall.needs import Sshd
from awgbot.agent.firewall.model import ALLOW, ENABLED, OPEN_TCP, OPEN_UDP, SSH_PORT
from awgbot.agent.firewall.spec import allow as spec_allow
from awgbot.agent.firewall.spec import build as spec_build
from awgbot.agent.firewall.spec.facts import Gather
from awgbot.agent.firewall.spec.resolve import resolve_many
from awgbot.agent.firewall.store import Store
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.slots import api as slots_api
from awgbot.common.names import Remembered
from awgbot.core.fw.model import HostSpec
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.firewall")

def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


@dataclass
class Core:
    conf: Conf
    host: Host
    store: Store
    events: Emitter
    gather: Gather
    names: Remembered
    sshd: Bind[Sshd]
    slots: slots_api.Api
    told: set[str] = field(default_factory=set)      # записи IPv6 списка, о которых журнал уже сказал

    # ── настройки ────────────────────────────────────────────────────────────
    def enabled(self) -> bool:
        return bool(self.conf.get(ENABLED))

    def allow(self) -> list[str]:
        """Список входа. Записи IPv6 (вписанные в файл руками) в список не входят: по IPv6 к SSH не пускается никто,
        и ближайшая запись списка их не сохраняет; строка журнала — одна на запись."""
        got: Sequence[object] = self.conf.get(ALLOW) or ()
        out: list[str] = []
        for x in got:
            if ":" in str(x):
                if str(x) not in self.told:
                    self.told.add(str(x))
                    log.warning("файервол: запись IPv6 в списке входа не принимается и отброшена: %s", x)
                continue
            out.append(str(x))
        return out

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

    # ── спецификация ─────────────────────────────────────────────────────────
    def allowed(self) -> spec_allow.Allowed:
        """Список входа адресами — без прочих фактов таблицы: имена, удержанные адреса принятой, туннельные
        записи."""
        held = _held(self.host.accepted())
        return spec_allow.allowed(self.allow(), partial(resolve_many, self.names), lambda: held, self.gather.tunnel_nets())

    def spec(self, allow: Sequence[str] | None = None, filter: bool | None = None, *,
             listening: Sequence[Port] | None = None) -> spec_build.Spec:
        """Таблица по фактам и настройкам; `allow`, `filter` — вместо настроек; `listening` — порты sshd, уже
        прочитанные действием (`None` — читаются здесь). Факт не узнать — `HostRefused` службы хоста: таблица
        не собирается."""
        accepted = self._accepted()
        f = self.gather.facts(accepted)
        held = _held(accepted)
        entries = list(allow) if allow is not None else self.allow()
        a = spec_allow.allowed(entries, partial(resolve_many, self.names), lambda: held, f.tunnel_nets4)
        sshd = self.sshd.get().listening() if listening is None else list(listening)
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
