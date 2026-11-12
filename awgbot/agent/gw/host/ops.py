"""ops.py — хост шлюза: линк, обвязка, путь к Telegram и GitHub, рестарты, метка выпуска.

Тела — функциями по частям (`_link`, `_kernel`, `_marks`, `_reassert`, `_bundle`); здесь —
исполнитель с прежними именами для прежнего слоя (ответы — прежние) и операция
договора `repair` в его типах.

Чтения и правки хоста — через фасад обвязки (служба хоста); процессов модуль
не запускает, сам читает только файлы — `/proc/sys/net/ipv4/ip_forward`,
метку выпуска и модуль по каталогам ядра. Каждая проба возвращает данные, а
не бросает: панель обязана рисоваться и на полумёртвом шлюзе.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.host import _bundle, _kernel, _link, _marks, _reassert
from awgbot.agent.gw.host._ports import Check, Ports, Rec
from awgbot.agent.gw.model import Repaired
from awgbot.agent.kernel.clock import Clock

__all__ = ["Host", "Ports"]


class Host:
    def __init__(self, *, clock: Clock, ports: Ports) -> None:
        self.clock: Final = clock
        self.p: Final = ports

    # ── линк и обвязка ──────────────────────────────────────────────────────
    def link_status(self) -> tuple[bool, float | None, int, int]:
        return _link.link_status(self)

    def plumbing_checks(self) -> list[Check]:
        return _link.plumbing_checks(self)

    def router_masq_check(self, info: Rec | None, route: Rec) -> Check | None:
        return _link.router_masq_check(self, info, route)

    def router_masq_stale_now(self) -> bool:
        return _link.router_masq_stale_now(self)

    def unit_enabled(self) -> bool:
        return _link.unit_enabled(self)

    def uplink_policy_heal(self) -> list[str]:
        return _link.uplink_policy_heal(self)

    def kernel_coverage(self, modules_root: str = "/lib/modules",
                        running: str | None = None) -> tuple[list[str], int]:
        return _kernel.kernel_coverage(self, modules_root, running)

    def versions(self) -> tuple[str, str]:
        return _kernel.versions(self)

    # ── путь к Telegram и GitHub, подсети соседей ───────────────────────────
    def tg_mark_missing(self, info: Rec | None = None) -> list[str]:
        return _marks.tg_mark_missing(self, info)

    def gh_route_check(self, info: Rec | None) -> Check:
        return _marks.gh_route_check(self, info)

    def peer_nets_missing(self, info: Rec | None) -> list[str] | None:
        return _marks.peer_nets_missing(self, info)

    def peer_nets_check(self, info: Rec | None) -> Check | None:
        return _marks.peer_nets_check(self, info)

    def tg_mark_ensure(self, missing: list[str] | None = None) -> int:
        return _marks.tg_mark_ensure(self, missing)

    # ── рестарты ────────────────────────────────────────────────────────────
    def reassert_guarded(self, why: str) -> tuple[bool, str]:
        return _reassert.reassert_guarded(self, why)

    def reassert_due(self) -> bool:
        return _reassert.reassert_due(self)

    def reassert_throttled(self, why: str) -> bool:
        return _reassert.reassert_throttled(self, why)

    def restart_link(self) -> tuple[bool, str]:
        return _reassert.restart_link(self)

    def restart_awg(self) -> tuple[bool, str]:
        """То же, что restart_link, — общее имя для раздела «🔧 Сервис» обеих ролей."""
        return self.p.hooks.restart_link()

    def reassert(self) -> tuple[bool, str]:
        """Полный реассерт: рестарт юнита шлюза — тот зовёт gw-скрипт, который
        идемпотентно переставляет правила и переподнимает линк. Под общим
        замком применения: параллельно с документом конфигурации не дёргаем."""
        return self.p.hooks.reassert_guarded("кнопка «Восстановить»")

    def unit_settled(self, limit: float) -> str:
        return _reassert.unit_settled(self, limit)

    # ── метка выпуска и пометка ─────────────────────────────────────────────
    def bundle_issued_applied(self) -> int:
        return _bundle.bundle_issued_applied(self)

    def bundle_issued_raise(self, ts: int) -> None:
        _bundle.bundle_issued_raise(self, ts)

    def gateway_claim_if_needed(self) -> str | None:
        return _bundle.gateway_claim_if_needed(self)

    def gateway_claim_message(self, pubkey: str) -> str:
        """Подписанный ключом линка токен «я шлюз с таким аплинком» — с
        возможностями канала агента (контракт канала)."""
        return self.p.keys.claim(pubkey)

    def gateway_mark_status(self) -> str:
        return _bundle.gateway_mark_status(self)

    # ── договор ─────────────────────────────────────────────────────────────
    def repair(self) -> Repaired:
        ok, why = self.reassert()
        return Repaired(ok=bool(ok), why="" if ok else str(why)[:500])
