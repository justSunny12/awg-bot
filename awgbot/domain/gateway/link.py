"""link.py — линк, обвязка, ядро и версии — что агент видит на хосте.

Тела — у модуля хоста шлюза агента (`agent/gw/host/_link.py`); здесь
прежние имена методов.
"""

from __future__ import annotations

from awgbot.domain.gateway.agentports_host import module


class LinkMixin:
    """Линк, обвязка, ядро и версии — что агент видит на хосте."""

    def link_status(self) -> tuple[bool, float | None, int, int]:
        """(интерфейс поднят, возраст хендшейка в сек | None, rx, tx) — одним
        вопросом core (`iface.show`): хендшейк и счётчики в нём же."""
        return module(self, "host").link_status()

    def plumbing_checks(self) -> list:
        return module(self, "host").plumbing_checks()

    def _router_masq_check(self, info: dict | None, route: dict):
        """Маскарад соседей к роутеру: проверка группы «svc» и флаг для тика."""
        return module(self, "host").router_masq_check(info, route)

    def _router_masq_stale_now(self) -> bool:
        """Перепроверка флага маскарада к роутеру перед реассертом — на свежем состоянии."""
        return module(self, "host").router_masq_stale_now()

    def _unit_enabled(self) -> bool:
        return module(self, "host").unit_enabled()

    def uplink_policy_heal(self) -> list[str]:
        """Перевыставить правило/маршрут аплинка, если пропали (см. gwguard)."""
        return module(self, "host").uplink_policy_heal()

    def kernel_coverage(self, modules_root: str = "/lib/modules",
                        running: str | None = None) -> tuple[list[str], int]:
        """Ядра без модуля amneziawg среди тех, в которые эта машина может
        загрузиться. Возвращает (без модуля, сколько ядер рассмотрено)."""
        return module(self, "host").kernel_coverage(modules_root, running)

    def versions(self) -> tuple[str, str]:
        """(version, srcversion) модуля AWG; служба хоста не ответила — пустые строки."""
        return module(self, "host").versions()
