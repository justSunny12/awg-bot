"""mergeports.py — соседи слияния (`awgbot/agent/backups/merge/`) над прежним слоем.

Слияние копии с хостом (`awg-bot restore`, его исполняет tools/restore_merge) и
трёхстороннее слияние возврата пользователей с резерва соседей не импортируют —
получают их портами. Здесь порты собираются над тем, чем слияние пользовалось
прежде: метка копии и её сторожа, место плана, слотовые ключи, слои базы и AWG,
биты причин блокировки, общие имена строк пары. Модули прежнего слоя берутся в
момент вызова, как прежде импортом внутри функции: подмена атрибута источника
видна телу.
"""
from __future__ import annotations

import contextlib

from awgbot.agent.backups.merge import MergeError, _ports, run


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


class _Profiles:
    def tgs(self, con):
        from awgbot.infra.db import Database
        return Database.client_tgs(con)


class _Confs:
    def split(self, text):
        from awgbot.infra.awg import parsers
        return parsers._split_conf(text)

    def build(self, header, peers):
        from awgbot.infra.awg import parsers
        return parsers._build_conf(header, peers)


def _bits() -> _ports.Bits:
    from awgbot.agent.blocks import ClientBlock, DeviceBlock
    return _ports.Bits(device_own=int(DeviceBlock.TRAFFIC_USER), device_total=int(DeviceBlock.TRAFFIC_CLIENT),
                       client_total=int(ClientBlock.TRAFFIC_CLIENT))


def rows():
    """Общие для пары имена строк — те же, что у журнала пары и реплики пакета."""
    from awgbot.util import dbnames
    return dbnames


def ports() -> _ports.Ports:
    """Соседи слияния копии с хостом; место плана — то же, что ставит прежний путь плана."""
    from awgbot.domain.backup import meta, plan
    from awgbot.domain.services.gateway_link import slotkeys
    import awgbot.util.timeutil  # noqa: F401 — пояс показа часам пересчёта ставит прежний путь часов
    return _ports.Ports(site=plan.SITE, label=meta, slotkeys=slotkeys, profiles=_Profiles(), confs=_Confs(),
                        bits=_bits(), legacy=_Pass())


def restore(copy_dir: str, **kwargs) -> dict:
    """Слить распакованную копию с хостом (`merge.run`) с соседями прежнего слоя."""
    return run(ports(), copy_dir, **kwargs)


def recheck(db_path: str) -> dict:
    """Пересчёт собранной базы по фактическому времени — портом прежнего слоя."""
    from awgbot.agent.backups.merge import recheck as body
    import awgbot.util.timeutil  # noqa: F401 — пояс показа часам пересчёта ставит прежний путь часов
    return body.recheck(_Pass(), _bits(), db_path)


__all__ = ["MergeError", "ports", "recheck", "restore", "rows"]
