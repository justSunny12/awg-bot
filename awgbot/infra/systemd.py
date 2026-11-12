"""systemctl гостевого экземпляра: он живёт в зоне резерва и к службе хоста не
ходит — свои юниты он спрашивает и перезапускает сам. Перезапуск резолвера зоны
(`restart`, routing/feeds) и автозагрузка юнитов на старте (`enabled_state`,
runtime/preflight). На хосте то же самое делает служба хоста (`unit.state`,
`unit.restart`), сюда хост не ходит.

restart отдаёт итог целиком (код и вывод): причину отказа — хвост stderr —
вызывающие показывают человеку; нет systemctl или завис — исключение ОС и
subprocess как есть. Потолок задаётся всегда: зависший на D-Bus systemctl
иначе держал бы поток без предела.
"""
from __future__ import annotations

import subprocess


def enabled_state(unit: str, timeout: int = 5) -> str:
    """Вывод `systemctl is-enabled` (enabled/disabled/not-found/…); пусто —
    systemctl недоступен."""
    try:
        proc = subprocess.run(["systemctl", "is-enabled", unit],
                              capture_output=True, timeout=timeout)
        return proc.stdout.decode(errors="replace").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def restart(unit: str, timeout: float = 60) -> subprocess.CompletedProcess:
    """`systemctl restart` — итог как есть (ненулевой код — не исключение:
    причину в stderr разбирает вызывающий); нет systemctl или завис —
    OSError / TimeoutExpired как есть."""
    return subprocess.run(["systemctl", "restart", unit], capture_output=True, timeout=timeout)


__all__ = ["enabled_state", "restart"]
