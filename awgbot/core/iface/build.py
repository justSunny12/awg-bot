"""build.py — сборка модуля iface: интерфейсы AWG хоста.

`build(base)` отдаёт исполнитель договора над `base.host` и каталогом конфигов
`base.paths.awg_dir`. Модели интерфейсов сервера ведёт только служба хоста сервера
(`base.role == "server"`, каталог состояния назван): они лежат в
`base.paths.state`, подкаталог `iface`, принятые в них конфиги — подкаталог `iface-prev`. У шлюза в том же каталоге — аплинк и линки: там все
интерфейсы правятся файлом. Шаг жизни `restore` (до открытия
сокета) обходит модели, а не каталог AWG, и сводит их с файлами: пиры файла вне модели — в
модель, файл — из модели; модель без конфига файла не воскрешает, конфиг без модели не
трогается; у сборки без моделей шагов нет. `define` берёт `base.jobs` и каталог скриптов
`base.paths.scripts`. Наблюдение за каталогом конфигов (`conf_wait`) идёт по настоящему пути
(`base.real`); начало остановки (`base.halt`) обрывает его ответом как по сроку. Свои ожидания
(замки интерфейса, тишина после правки) умножаются на `base.scale`.
"""
from __future__ import annotations

from awgbot.core.iface import api
from awgbot.core.iface._res import MODELS, PREV
from awgbot.core.iface.ops import Iface
from awgbot.core.iface.store import Store
from awgbot.core.os.base import Base, Built


def build(base: Base) -> Built:
    served = base.role == "server" and base.paths.state is not None
    models = Store(base.host, str(base.paths.state)) if served else None
    impl = Iface(base.host, base.paths.awg_dir, models=models, jobs=base.jobs, scripts=base.paths.scripts,
                 watch_dir=base.real(base.paths.awg_dir), scale=base.scale, halt=base.halt)
    state = str(base.paths.state).rstrip("/")
    staged = base.dirs(base.paths.awg_dir, *((f"{state}/{MODELS}", f"{state}/{PREV}") if served else ()))
    return Built("iface", api.Api, impl, restore=impl.start if models is not None else None,
                 staged=staged, served=api.SERVED)
