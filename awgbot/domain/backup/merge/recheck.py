"""Прежний путь части `recheck` — тот же модуль, что `awgbot/agent/backups/merge/recheck.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля доходят до тела.

Здесь — порт пересчёта над прежним слоем (`Pass`): слой базы над собранным файлом и
проход сроков подписок прежнего сервисного слоя на нём; оба берутся в момент вызова,
как прежде импортом внутри функции. Настройки установки, часы показа и биты
блокировок ставятся модулю его именами — те же объекты, что давал импорт уровня
модуля."""
import contextlib
import sys

from awgbot.agent.blocks import ClientBlock, DeviceBlock
from awgbot.common import config
from awgbot.util import timeutil

from awgbot.agent.backups.merge import recheck as _same


@contextlib.contextmanager
def _no_host_blocks():
    """Адреса в список блокировок хоста ставит restore по списку из итога, а не
    сервисный слой здесь (`awg.block_ip` на время пересчёта — пустой)."""
    from awgbot.infra import awg
    saved = awg.block_ip
    awg.block_ip = lambda ip: None
    try:
        yield
    finally:
        awg.block_ip = saved


class _Pass:
    """Прежний слой над файлом базы, собранной слиянием."""

    def open(self, db_path):
        from awgbot.infra.db import Database
        return Database(db_path)

    def check_expiry(self, db):
        from awgbot.domain.services import Services
        with _no_host_blocks():
            Services(db).check_expiry(tell=False)  # слова такта выбрасываются: о них уже говорили


_same.PASS = _Pass()
_same.config = config
_same.timeutil = timeutil
_same.ClientBlock = ClientBlock
_same.DeviceBlock = DeviceBlock
sys.modules[__name__] = _same
