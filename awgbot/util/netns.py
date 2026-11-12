"""
netns.py — именованные сетевые пространства Linux глазами процесса бота: где
лежит файл пространства и поднято ли оно.

В чужое пространство процесс бота сам не входит: сокеты там (зонды кворума,
гостевой канал в зоне резерва) открывает служба хоста и отдаёт дескриптором
(`infra/netsock`). Здесь — только то, что можно без прав: путь и проверка, что
пространство есть.
"""
from __future__ import annotations

import os

NETNS_DIR = "/run/netns"


def path_of(name: str) -> str:
    """Путь к файлу именованного пространства (`ip netns add`)."""
    return os.path.join(NETNS_DIR, str(name))


def exists(path: str) -> bool:
    return os.path.exists(path)
