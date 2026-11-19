"""Подъём совместимости сторон пары (`reserve/pair/compat`) для тестов.

Договор (`pair/compat/api.py`): сборка `Compat(settings, zone, health, slots, configs, clock)`. Свой выпуск и линия —
`proto.release.VERSION`, `LINE`.

Догадки (договор их не называет; на стыке правится только этот файл):
- функция сборки — `build.build(...)` подпакета, аргументы по порядку докстроки;
- `settings` — настройки модуля (`kernel.conf.Conf`; здесь `DictConf` над `reserve.model.SETTINGS`), готовность —
  `reserve.ready`;
- `zone` — `zone.api.Zone`, `health` — `health.api.Api`, `slots` — `slots.api.Api`, `configs` — `configs.api.Api`
  (откуда порты AWG пользователей и поколение AmneziaWG, договор не говорит: `configs` таких операций не имеет, поэтому
  тесты `mine()` порты и поколение не сверяют);
- кэш нехватки зоны идёт по часам сборки (`clock`): срок `ZONE_CACHE_S` двигается `FakeClock.shift`.

`direction`, `release`, `after` — без чтений: соседи в них не программируются (их вызов — провал теста).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from awgbot.agent.reserve.pair.compat.model import Side
from awgbot.agent.wire.pair.st import St, StPkg
from tests5.kit import DictConf, FakeClock, fake


@dataclass
class Rig:
    compat: Any
    conf: DictConf
    clock: FakeClock
    zone: Any
    health: Any
    slots: Any
    configs: Any


def make(settings: dict[str, object] | None = None) -> Rig:
    from awgbot.agent.configs import api as configs_api
    from awgbot.agent.health import api as health_api
    from awgbot.agent.reserve import model as rmodel
    from awgbot.agent.reserve.pair.compat import build    # лениво: тела может ещё не быть
    from awgbot.agent.reserve.zone import api as zone_api
    from awgbot.agent.slots import api as slots_api
    conf = DictConf(rmodel.SETTINGS, settings or {})
    clock = FakeClock()
    zone, health = fake(zone_api.Zone), fake(health_api.Api)
    slots, configs = fake(slots_api.Api), fake(configs_api.Api)
    compat = build.build(conf, zone, health, slots, configs, clock.clock)
    return Rig(compat=compat, conf=conf, clock=clock, zone=zone, health=health, slots=slots, configs=configs)


# ── стороны ──────────────────────────────────────────────────────────────────
def side(*, me: bool, **over: Any) -> Side:
    """Сторона, готовая по всем причинам: одна линия, тот же выпуск, готова, со шлюзом, одно поколение AWG, разные
    порты, зоне хватает."""
    base = Side(me=me, name="Alpha" if me else "Beta", version="5.0.0", line="5.0.0", ready=True, gw=True, gen=1,
                ports=(51820,) if me else (443,), zone=None)
    return replace(base, **over)


def st(**over: Any) -> St:
    """Слово `st` второй стороны: готова, со шлюзом, без нехватки зоны."""
    base = St(ready=True, name="Beta", version="5.0.0", gen=1, ports=(443,), host="beta.example.org", you="",
              admin=(), admin_opened=False, gw=True, tg_path=False, out="home", inn="idle", ep="",
              pkg=StPkg(gen=0, fp=""), healthy=True, can_return=False, online=0, mem_free=0)
    return replace(base, **over)


def xyz(version: str) -> tuple[int, int, int]:
    """Выпуск по X.Y.Z (четвёртая цифра — хотфикс — в сравнении не участвует)."""
    parts = [int(p) for p in version.split(".")[:3]]
    return parts[0], parts[1], parts[2]


__all__ = ["Rig", "make", "side", "st", "xyz"]
