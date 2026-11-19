"""build.py — сборка модуля update: установка выпуска, служебные команды установщика и запуск
восстановления из резервной копии.

Что сборка берёт из `Base`: хост (архив и копия файла восстановления — в своём каталоге под
его `/tmp`, программы `systemd-run` и установщик поставки), пути — `paths.awg_bot` (установщик
поставки, полный путь), `paths.agent_data` (каталог данных агента: его каталог резервных копий
`backups/` и отметка установщика `update-running` — читаются без следования ссылкам),
`paths.keys_dir` (ключи подписи выпусков, путь хоста — его задаёт только стенд с подставным
корнем; `None` — ключи установленной поставки, `core/keys/`). Сверх `Base`: установленная
версия — выпуск самой поставки (`proto/release.py::VERSION`): с ней сверяется версия
принятого архива (понижения нет).
Реестр заданий, хранилище образов, замок обвязки и множитель сроков модулю не нужны: свои
ожидания у него только в сроках программ (их множит хост). Шагов жизни нет.
В сборку гостевой зоны модуль не входит.
"""
from __future__ import annotations

from pathlib import Path

from awgbot.core import verify
from awgbot.core.os.base import Base, Built
from awgbot.core.update import api
from awgbot.core.update.ops import Update
from awgbot.proto.release import VERSION


def build(base: Base) -> Built:
    p = base.paths
    keys = Path(base.real(str(p.keys_dir))) if p.keys_dir is not None else verify.KEYS_DIR
    return Built("update", api.Api, Update(base.host, awg_bot=p.awg_bot, agent_data=p.agent_data, installed=VERSION,
                                           keys_dir=keys))
