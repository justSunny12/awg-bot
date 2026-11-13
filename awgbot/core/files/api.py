"""api.py — договор модуля files: файлы хоста с ключами — агенту, целиком.

Здесь только то, чему нужен закрытый ключ: выданная шлюзовая сторона линка
(она едет шлюзу, из неё выводится ключ канала) и выгрузки, которые уносят
конфиги с ключами за пределы хоста (резервная копия, пакет резерва) или
выводят из них ключ (канал пары). Где хватает открытого — порт, адреса, ключи
пиров, — их отдаёт `iface` без ключей. Операции открыты только агенту.
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.files.model import LINKS, SIDE_TEXT, ExportSet
from awgbot.core.iface.model import ConfStage
from awgbot.proto.ops import read
from awgbot.proto.types import Fd, IfName, Max


class Api(Protocol):
    @read
    def side(self, link: IfName, stage: ConfStage) -> Annotated[str, Max(SIDE_TEXT)]:
        """Шлюзовая сторона линка слота, выданная этим сервером: `/root/gw-<линк>.conf`
        (`live`) или её новые ключи до смены (`next`, тот же файл с `.next`) —
        целиком, с закрытым ключом шлюза. Файла нет — `invalid{why: unknown}`; не
        прочитан — `failed{why: read, os}`; длиннее предела — `limit`."""

    @read(time="apply")
    def export(self, kind: ExportSet, main: IfName, links: Annotated[tuple[IfName, ...], Max(LINKS)],
               extra: IfName | None) -> Fd:
        """Выгрузка набора `kind` — `tar` (без сжатия) с файлами по порядку, каждый
        под именем, каким он лежит в резервной копии (`awg/<имя>.conf`,
        `root/gw-<линк>.conf`), с правами `0600`:
        - `backup` — конфиг интерфейса сервера `main`, затем по каждому линку из
          `links` его шлюзовая сторона и сторона сервера, затем линк пары `extra`;
          файла нет — его нет и в выгрузке (линк без выданной стороны, пары нет);
        - `package` — конфиг `main` (нет — `invalid{why: unknown}`) и второй под
          переезд `extra` (нет — его нет в выгрузке); `links` — пусто;
        - `pair` — конфиг линка пары `main` (нет — выгрузка пуста); `links` —
          пусто, `extra` — нет.
        Файл есть, а не прочитан — отказ всей выгрузки `failed{why: read, os}`:
        выгрузка без него выглядела бы полной. Набор с лишним (`links` или
        `extra` там, где их нет) — `invalid`."""
