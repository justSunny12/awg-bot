"""Подставной пользователь гостевого экземпляра для прогонов скрипта зоны
(`install/reserve-zone-setup.sh`).

Скрипт заводит пользователя `awg-guest` (`id`, `useradd`), отдаёт ему каталоги
(`chown` с его uid и gid) и кладёт файлы в них закладкой с его владельцем. На
машине разработки и на стенде такого пользователя нет, а закладка с чужим
владельцем без root не встанет: здесь «пользователь гостя» — сам процесс теста
(`id -u awg-guest` отвечает uid теста), `id -u` без имени — `root_uid` (проверка
«запуск от root»), `useradd` и `chown` пишут строку в журнал `log` (если назван).
"""
from __future__ import annotations

import os
from pathlib import Path

from tests.conftest import fake_cmd

GUEST_USER = "awg-guest"
# начало подставного `systemctl`: гостя нет — `is-active` отвечает «не работает» (код 3, без `--quiet` —
# словом inactive, как systemd) и в журнал не пишется; `--take` и `--store-fresh` при работающем госте отказывают
GUEST_INACTIVE = '[ "$1" = is-active ] && { [ "$2" = --quiet ] || echo inactive; exit 3; }\n'


def fake_guest_user(bin_dir: Path, *, root_uid: str = "0", exists: bool = True, log: Path | None = None) -> None:
    """Подмены `id` и `useradd` в `bin_dir`. `exists=False` — пользователя ещё нет:
    `id` по имени отказывает, пока `useradd` его не завёл (отметка — файл рядом)."""
    made = bin_dir / ".guest-user-made"
    if exists:
        made.write_text("", encoding="utf-8")
    elif made.exists():
        made.unlink()
    uid, gid = os.getuid(), os.getgid()
    fake_cmd(bin_dir / "id", f'case "$*" in\n'
                             f'  "-u {GUEST_USER}") [ -e "{made}" ] && echo {uid} || exit 1 ;;\n'
                             f'  "-g {GUEST_USER}") [ -e "{made}" ] && echo {gid} || exit 1 ;;\n'
                             f'  -u) echo {root_uid} ;;\n'
                             f'  *) echo "uid={root_uid}" ;;\n'
                             'esac\n')
    line = f'echo "useradd $*" >> "{log}"\n' if log is not None else ""
    fake_cmd(bin_dir / "useradd", f'{line}: > "{made}"\nexit 0\n')
    # владелец — и так процесс теста; chown только пишется в журнал (на macOS он ещё и не в /usr/bin)
    line = f'echo "chown $*" >> "{log}"\n' if log is not None else ""
    fake_cmd(bin_dir / "chown", f'{line}exit 0\n')
