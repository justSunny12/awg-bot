"""build.py — сборка модуля update: установка выпуска, служебные команды установщика и запуск
восстановления из резервной копии.

Что сборка берёт из `Base`: хост (архив и копия файла восстановления — в своём каталоге под
его `/tmp`, программы `systemd-run` и установщик поставки), пути — `paths.awg_bot` (установщик
поставки, полный путь), `paths.agent_data` (каталог данных агента: его каталог резервных копий
`backups/` — читается без следования ссылкам), `paths.state` (каталог состояния службы хоста:
отметка установщика `update-running` — там, куда агент не пишет),
`paths.keys_dir` (ключи подписи выпусков, путь хоста — его задаёт только стенд с подставным
корнем; `None` — ключи установленной поставки, `core/keys/`). Сверх `Base`: установленная
версия — выпуск самой поставки (`proto/release.py::VERSION`): с ней сверяется версия
принятого архива (понижения нет).
Реестр заданий: установка читает идущие задания и сама становится входом заданий (`Jobs.guard`) —
файл замка заданий в каталоге состояния службы хоста (`_res.JOBS_LOCK`). Множитель сроков — на
ожидание замка установщиком после постановки юнита (`LOCK_SEEN_S`); сроки программ множит хост.
Хранилище образов и замок обвязки модулю не нужны. Шагов жизни нет.
"""
from __future__ import annotations

from pathlib import Path

from awgbot.core import verify
from awgbot.core.os.base import Base, Built
from awgbot.core.update import api
from awgbot.core.update._res import JOBS_LOCK
from awgbot.core.update.ops import Update
from awgbot.proto import release as own_release


def build(base: Base) -> Built:
    p = base.paths
    keys = Path(base.real(str(p.keys_dir))) if p.keys_dir is not None else verify.KEYS_DIR
    state = None if p.state is None else str(p.state)
    update = Update(base.host, base.jobs, awg_bot=p.awg_bot, agent_data=p.agent_data, state=state,
                    installed=own_release.VERSION, keys_dir=keys, scale=base.scale)
    base.jobs.guard(update.admit, lock=None if state is None else base.real(f"{state.rstrip('/')}/{JOBS_LOCK}"))
    return Built("update", api.Api, update, served=api.SERVED)
