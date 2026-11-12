"""common.py — общее для частей канала: модуль канала агента, журнал, обрезка значений,
строки расхождения, замок слияния своих списков."""
from __future__ import annotations

from awgbot.agent.slots.chan.live import _OWN_LOCK, log  # noqa: F401  — прежние имена (тот же журнал и замок)
from awgbot.agent.slots.snapshot._drift import cut as _cut  # noqa: F401  — прежнее имя (сверка соседей)


def chan(obj):
    """Модуль канала конфигурации агента для объекта прежнего слоя: у сервисов — из
    сборки агента; у объекта без агента (примесь канала на заглушке базы — так её
    собирает сборщик эталонов провода) — над ним самим, один на объект."""
    if getattr(type(obj), "agent", None) is not None:
        return obj.agent.chan
    got = obj.__dict__.get("_chan_standalone")
    if got is None:
        from awgbot.domain.services import agentports_slots_chan
        got = obj.__dict__["_chan_standalone"] = agentports_slots_chan.standalone(obj)
    return got


def drift_lines(items: list, html: bool) -> list[str]:
    """Строки расхождения «что выдаёт сервер — что стоит на шлюзе» из структуры
    (ключ, человеческое имя, у сервера, на шлюзе); слова — в `render/gateway/drift`
    (их же рисует шаблон события)."""
    from awgbot.render.gateway import drift as _drift_words
    return _drift_words.drift_lines(items, html)
