"""build.py — сборка модуля iface: интерфейсы AWG хоста.

`build(base)` отдаёт исполнитель договора над `base.host` и каталогом конфигов
`base.paths.awg_dir`. Модели интерфейсов сервера лежат в каталоге состояния службы хоста
(`base.paths.state`, подкаталог `iface`); в сборке для зоны (`base.zone`) и без каталога
состояния моделей нет — все интерфейсы правятся файлом. Шаг жизни `restore` (до открытия
сокета) сводит модели с файлами: пиры файла вне модели — в модель, файл — из модели; у
сборки без моделей шагов нет. `define` берёт `base.jobs` и каталог скриптов
`base.paths.scripts`; свои ожидания (тишина после правки, шаг сверки отпечатка) умножаются
на `base.scale`.
"""
from __future__ import annotations

from awgbot.core.iface import api
from awgbot.core.iface.ops import Iface
from awgbot.core.iface.store import Store
from awgbot.core.os.base import Base, Built


def build(base: Base) -> Built:
    models = None if base.zone or base.paths.state is None else Store(base.host, str(base.paths.state))
    impl = Iface(base.host, base.paths.awg_dir, models=models, jobs=base.jobs, scripts=base.paths.scripts,
                 scale=base.scale)
    return Built("iface", api.Api, impl, restore=impl.start if models is not None else None)
