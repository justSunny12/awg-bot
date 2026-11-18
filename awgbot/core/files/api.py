"""api.py — договор модуля files: файлы хоста с ключами — агенту, одним непрозрачным
архивом для резервной копии.

Всё, что агент разбирал бы, отдают типизированные чтения владельцев: шлюзовая сторона
линка слота — `link.slot_side`, образ интерфейса для пакета резерва — `iface.image`,
ключи линка пары — `link.pair_keys`. Операция открыта только классу `agent`.
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.core.files.model import LINKS, ExportSet
from awgbot.proto.ops import read
from awgbot.proto.types import Fd, IfName, Max


class Api(Protocol):
    @read(time="apply", secret=True)
    def export(self, kind: ExportSet, main: IfName, links: Annotated[tuple[IfName, ...], Max(LINKS)],
               extra: IfName | None) -> Fd:
        """Выгрузка набора `kind` — `tar` (без сжатия) с файлами по порядку, каждый под
        именем, каким он лежит в резервной копии, с правами `0600`: конфиг интерфейса
        сервера `main` (`awg/<имя>.conf`; нет — `invalid{why: unknown}`), затем по каждому
        линку из `links` его шлюзовая сторона (`root/gw-<линк>.conf`) и сторона сервера
        (`awg/<линк>.conf`), затем линк пары `extra` (`awg/<имя>.conf`), затем файлы каталога
        части бота (`bot/bot.env`, `bot/display.yaml`). Файла линка, пары или части бота нет
        — его нет и в выгрузке (линк без выданной стороны, пары нет, бот не ставился). Файл
        есть, а не прочитан — отказ всей выгрузки `failed{why: read, path}` (`detail` —
        слово errno): выгрузка без него выглядела бы полной."""
