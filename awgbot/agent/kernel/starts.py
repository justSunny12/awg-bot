"""starts.py — обход шагов старта модулей и сбор замечаний при запуске.

Шаги старта (`wiring.Start`) идут в порядке слоёв роли, внутри модуля — в порядке объявления:
сначала все без `after_listen` (до подъёма сокета агента — до открытия диспетчера), затем после подъёма — с `after_listen`. Отказ шага с `fatal`
останавливает процесс, прочие — строка журнала и следующий шаг.

Замечания при запуске: после шагов старта `remarks` зовёт `Built.remarks()` каждого модуля,
сортирует строки по `Remark.rank` (порядок для человека — как у замечаний выпуска 4.2, свой у
сервера и у шлюза; числа `rank` всех модулей — из одной таблицы) и выпускает одно событие
`evt_health_startup_remarks` с полем `remarks: list<remark>`; пустой перечень — события нет. Заглушённые человеком
отсеивает модуль, который объявил `Built.sift`, `mark` события — отметка сказанного набора. Это одно
из двух мест выпуска вне модуля (закрытое исключение сторожа); имён модулей и кодов замечаний ядро
не знает.
"""
from __future__ import annotations

import json
import logging
from typing import Sequence

from awgbot.proto.events import evt_health_startup_remarks

from .events import Emitter
from .wiring import Built, Remark, Sifted

log = logging.getLogger("awgbot.kernel.starts")


def run(modules: Sequence[Built[object]], *, after_listen: bool) -> frozenset[str]:
    """Шаги старта модулей своей группы — по порядку. Отказ шага с `fatal` — исключение наружу
    (процесс останавливается); прочие — строка журнала и следующий шаг. Ответ — имена шагов, которые не
    прошли: вход процесса по нему решает, снимать ли то, что шаг должен был принять."""
    failed: list[str] = []
    for module in modules:
        for step in module.starts:
            if step.after_listen != after_listen:
                continue
            try:
                step.run()
            except Exception:
                if step.fatal:
                    log.error("шаг старта %s не прошёл — процесс останавливается", step.name)
                    raise
                log.exception("шаг старта %s не прошёл — дальше следующий", step.name)
                failed.append(step.name)
    return frozenset(failed)


def remarks(modules: Sequence[Built[object]], events: Emitter) -> int:
    """Собрать замечания, выпустить одно событие; ответ — сколько строк. Модуль, чей сбор упал, —
    строка журнала: замечания остальных уходят без него."""
    found: list[Remark] = []
    whole = True
    for module in modules:
        if module.remarks is None:
            continue
        try:
            found += list(module.remarks())
        except Exception:                                # noqa: BLE001 — сбор одного не срывает остальных
            log.exception("замечания при запуске модуля %s не собраны", module.name)
            whole = False
    keys = tuple(dict.fromkeys(r.key for r in found))
    sift = next((m.sift for m in modules if m.sift is not None), None)
    said = Sifted(frozenset(keys)) if sift is None else sift(keys, whole)
    found = [r for r in found if r.key in said.told]
    if not found:
        return 0
    found.sort(key=lambda r: r.rank)                     # сортировка устойчива: внутри ранга — порядок слоёв
    events.emit(evt_health_startup_remarks, "", {"remarks": [
        {"code": r.code, "rank": r.rank, "data": json.dumps(dict(r.data), ensure_ascii=False, sort_keys=True)}
        for r in found], "mark": said.mark})
    return len(found)


__all__ = ["remarks", "run"]
