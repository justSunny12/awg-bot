"""kernel.py — таблица файервола хоста на хосте: чтения ядра, проверка и постановка текста,
файл загрузки.

При старте системы файл грузит юнит поставки (его ставит и включает установщик); служба хоста
в общий конфиг nftables не пишет и службу nftables не включает: та при старте и при обновлении
своего пакета стирает все правила хоста, и включать её — подставлять под стирание чужие правила.
Файл появился впервые — служба хоста поднимает юнит: установщик на первой установке поднять его
не мог (файла ещё не было), а перезапуск службы nftables возвращает таблицу только работающему юниту.

Решений здесь нет: что ставить и когда — у `guard.py`; здесь — как это делается
программами и файлами хоста.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Final

from awgbot.common import timeouts
from awgbot.core.fw._res import BOOT_UNIT, RULES_FILE
from awgbot.core.fw.host import render as table
from awgbot.core.fw.model import SetLive
from awgbot.core.fw.nftjson import elem_str, listing, sets_of
from awgbot.core.os.host import Host
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

# Потолки шагов: самая длинная команда (постановка — проверка и загрузка) укладывается в свой
# класс времени с запасом на ожидание замка, чтения сверки и ответ об отказе.
APPLY_S: Final = timeouts.LOCAL_APPLY / 3
READ_S: Final = timeouts.LOCAL_READ - 1.0
READ_MAX: Final = 8 << 20
# подъём юнита загрузки — без ожидания задания systemd (`--no-block`): срок только на постановку в очередь
START_S: Final = 2.0


def _elems(sets: list[dict[str, Any]]) -> tuple[str, ...]:
    """Элементы наборов из ответа nft — строками, без повторов, по порядку."""
    return tuple(sorted({elem_str(el) for s in sets for el in s.get("elem", []) or []} - {""}))


class HostTable:
    def __init__(self, host: Host, *, rules_file: str = RULES_FILE) -> None:
        self._host: Final = host
        self._file: Final = rules_file
        self._dir: Final = rules_file.rsplit("/", 1)[0]

    # ── чтения ядра ──────────────────────────────────────────────────────────
    def doc(self, *args: str) -> list[Any] | None:
        """`nft -j list …` нашей таблицы: объекты ответа; `None` — таблицы, набора или цепочки нет."""
        return listing(self._host, ["list", *args], READ_S)

    def table(self) -> list[Any] | None:
        return self.doc("table", table.FAMILY, table.NAME)

    def live(self, name: str) -> SetLive:
        doc = self.doc("set", table.FAMILY, table.NAME, name)
        if doc is None:
            return SetLive(False)
        return SetLive(True, _elems(sets_of(doc)))

    def seen(self, *names: str) -> tuple[SetLive, ...]:
        """Наборы `names` нашей таблицы одним её чтением, по порядку названного. Чего в ответе нет — `SetLive(False)`:
        это «в ответе не названо», и отсутствием в ядре становится только после чтения самого набора (`live`)."""
        found = sets_of(self.table() or [])
        picked = ([s for s in found if s.get("name") == name] for name in names)
        return tuple(SetLive(bool(sets), _elems(sets)) for sets in picked)

    @staticmethod
    def nat(doc: list[Any] | None) -> bool:
        """Есть ли в таблице маскарад."""
        rules = [x["rule"] for x in doc if isinstance(x, dict) and isinstance(x.get("rule"), dict)] if doc else []
        return any("masquerade" in json.dumps(r) for r in rules)

    # ── постановка ───────────────────────────────────────────────────────────
    def check(self, text: str) -> None:
        self._host.run(["nft", "-c", "-f", "-"], timeout=APPLY_S, stdin=text.encode("utf-8"))

    def file_text(self) -> str | None:
        """Файл загрузки как записан; нет или не читается — `None` (сверка поставит его заново)."""
        try:
            return self._host.read(self._file, limit=READ_MAX).decode("utf-8", "replace")
        except OSError:
            return None

    def accept(self, text: str) -> None:
        """Проверить, записать файл загрузки, поставить в ядро. Порядок важен:
        файл не опережает проверку; ядро не приняло — прежний файл возвращён."""
        self.check(text)
        prev = self.file_text()
        self._host.mkdir(self._dir)
        self._host.write(self._file, text.encode("utf-8"), mode=0o644)
        try:
            self._host.run(["nft", "-f", self._file], timeout=APPLY_S)
        except ApiError:
            try:
                if prev is None:
                    self._host.remove(self._file)        # первого файла не было — отвергнутый не оставлять
                else:
                    self._host.write(self._file, prev.encode("utf-8"), mode=0o644)
            except (ApiError, OSError) as e:
                log.error("файервол хоста: прежний файл таблицы не возвращён: %s", e)
            raise
        if prev is None:
            self._boot_start()

    def _boot_start(self) -> None:
        """Поднять юнит загрузки: работающий, он возвращает таблицу сразу после перезапуска и перечитывания
        службы nftables. Уже работает — systemd ничего не делает. Отказ — строка журнала: таблица уже стоит,
        при старте системы её грузит включённый юнит."""
        try:
            self._host.run(["systemctl", "--no-block", "start", BOOT_UNIT], timeout=START_S)
        except (ApiError, OSError) as e:
            log.warning("файервол хоста: юнит загрузки таблицы %s не поднят: %s", BOOT_UNIT, e)


__all__ = ["APPLY_S", "READ_S", "START_S", "HostTable"]
