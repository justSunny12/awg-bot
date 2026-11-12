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
    (ключ, человеческое имя, у сервера, на шлюзе). Режим без VPN — словами, а
    не 1/0; подсети и адреса — в <code>, когда строка идёт в HTML; пустое
    значение — словом «нет» (род у полей разный — «не задан» с «подсетями» не
    согласуется): «—» в ёлочках читалось бы присланным прочерком. Живёт в домене: уведомления собираются
    здесь же, а слой текстов только берёт."""
    import html as _html
    esc = (lambda s: _html.escape(str(s), quote=False)) if html else (lambda s: str(s))
    out = []
    for key, human, mine, theirs in items:
        if key == "LAN_MODE":
            fmt = lambda v, empty: {"1": "включён", "0": "выключен"}.get(v, esc(v) if v else empty)   # noqa: E731
        elif html:
            fmt = lambda v, empty: f"<code>{esc(v)}</code>" if v else empty     # noqa: E731
        else:
            fmt = lambda v, empty: f"«{v}»" if v else empty                       # noqa: E731
        out.append(f"{esc(human)}: у сервера {fmt(mine, 'нет')}, на шлюзе {fmt(theirs, 'нет')}")
    return out
