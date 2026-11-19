"""script.py — скрипт зоны (`reserve-zone-setup.sh`) под службой хоста: окружение, прогон, исход.

Скрипт берётся из каталога поставки; окружение собирается здесь: пути зоны — закрытые
константы модуля и пути окружения службы хоста, подсети и таблица — `ZoneNets` вызова,
параметры клона — по форме. Секретное (ключи клона) идёт скрипту вводом, в аргументы и
журнал не попадает.

Исход режима — `Ran`: код 0 и строка итога `<режим>: <слово>` — `ok` с вариантом
операции и предупреждениями кодами строк `ВНИМАНИЕ[…]`; иначе — `refused` с кодом причины
строки `ОШИБКА[…]`; снят по сроку — `timeout`. Строки «ВНИМАНИЕ» удавшегося прогона
служба хоста кладёт и в свой журнал.
"""
from __future__ import annotations

import logging
from typing import Callable, Collection, Final, Mapping, TypeVar

from awgbot.core.model import Ran
from awgbot.core.os import scriptout
from awgbot.core.os.host import Done, Host, scrub
from awgbot.core.zone._res import RUN_DIR, SCRIPT, VAR_DIR
from awgbot.core.zone.model import ZoneNets
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

H = TypeVar("H")


class ZoneScript:
    def __init__(self, host: Host, *, scripts: str | None, zone: str, links: str, state: str) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой); нет — режимы скрипта
        отказывают `unavailable{why: scripts}`. `zone` — имя пространства зоны; `links` —
        каталог сторон постоянных линков шлюзов основы; `state` — каталог состояния зоны
        (службы хоста: туда скрипт пишет файл итога)."""
        self._host: Final = host
        self._scripts: Final = scripts
        self._zone: Final = zone
        self._links: Final = links
        self._state: Final = state

    def present(self) -> None:
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})

    def paths(self) -> dict[str, str]:
        return {"RSV_ZONE": self._zone, "RSV_RUN": RUN_DIR, "RSV_VAR": VAR_DIR, "RSV_STATE_DIR": self._state,
                "RSV_LINKS_DIR": self._links}

    def env(self, nets: ZoneNets) -> dict[str, str]:
        return {**self.paths(), "ZONE_CIDR": str(nets.zone_cidr), "ZONE_RF_CIDR": str(nets.rf_cidr),
                "ZONE_TG_CIDR": str(nets.tg_cidr), "ZONE_POOL": str(nets.pool), "RF_TABLE": str(int(nets.rf_table))}

    def done(self, mode: str, env: Mapping[str, str], timeout: float, stdin: bytes | None = None) -> Done:
        """Прогон режима `mode` (`--take`, …) с любым кодом; срок и отказы запуска — как у хоста."""
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        return self._host.run([self._scripts + SCRIPT, mode], timeout=timeout, env=env, stdin=stdin, ok=range(256))

    def ran(self, mode: str, env: Mapping[str, str], timeout: float,
            hows: Collection[H] | Mapping[str, H] | Callable[[str], H | None], *, stdin: bytes | None = None) -> Ran[H]:
        """Режим `mode` исходом; слово итога — строка `<режим без «--»>: <слово>`. `hows` —
        перечень слов, словарь «слово → вариант» или правило над словом (слово с числом —
        `guest-mem: 400M`): `None` — слово вне перечня операции."""
        label = mode.removeprefix("--")
        try:
            got = self.done(mode, env, timeout, stdin)
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                return scriptout.timed_out(str(e.data.get("detail") or ""))
            raise
        if got.code == 0:
            for line in scrub("\n".join((got.out, got.err))).splitlines():
                if line.startswith("ВНИМАНИЕ"):
                    log.warning("%s %s: %s", "зона", mode, line)
        if callable(hows):
            said = scriptout.word_of(got.out, label) or scriptout.word_of(got.err, label) or ""
            how = hows(said)
            hows = {said: how} if how is not None else {}
        return scriptout.ran(got, label=label, hows=hows, where=f"{SCRIPT} {mode}")
