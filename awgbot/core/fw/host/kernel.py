"""kernel.py — таблица файервола хоста на хосте: чтения ядра, проверка и постановка текста,
файл загрузки и его закрепление при старте системы.

Решений здесь нет: что ставить и когда — у `guard.py`; здесь — как это делается
программами и файлами хоста.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Final

from awgbot.common import timeouts
from awgbot.core.fw._res import MAIN_CONF, NFT_UNIT, RULES_FILE
from awgbot.core.fw.host import render as table
from awgbot.core.fw.model import Counted, Relay, SetLive
from awgbot.core.fw.nftjson import elem_str, listing, sets_of
from awgbot.core.os.host import Host, tail
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

# Потолки шагов: самая длинная команда (первая постановка — проверка, загрузка,
# включение службы) и самая длинная проба (чтение метки, проверка, загрузка)
# укладываются в свой класс времени с запасом на ответ об отказе.
APPLY_S: Final = timeouts.LOCAL_APPLY / 3
ENABLE_S: Final = 10.0                                     # `systemctl enable` — короткий потолок, как у всех вызовов systemctl
READ_S: Final = timeouts.LOCAL_READ - 1.0
READ_MAX: Final = 8 << 20

# Пробная таблица несёт пустую цепочку-метку. Таблицу в ядре в окне пробы может
# сменить не служба хоста (перезапуск службы nftables грузит файл с принятой, `nft flush
# ruleset` сносит всё) — без метки служба хоста считала бы, что проба идёт, а человек
# проверял бы вход на прежней таблице и подтвердил бы непроверенную.
TRIAL_CHAIN: Final = "awg_trial"


def trial_text(text: str) -> str:
    return text + f"add chain {table.FAMILY} {table.NAME} {TRIAL_CHAIN}\n"


def has_chain(doc: list[Any] | None, name: str) -> bool:
    return any(isinstance(x, dict) and isinstance(x.get("chain"), dict) and x["chain"].get("name") == name
               for x in doc or [])


class HostTable:
    def __init__(self, host: Host, *, rules_file: str = RULES_FILE, main_conf: str = MAIN_CONF) -> None:
        self._host: Final = host
        self._file: Final = rules_file
        self._dir: Final = rules_file.rsplit("/", 1)[0]    # его и подключает общий конфиг: include "<каталог>/*.nft"
        self._conf: Final = main_conf

    # ── чтения ядра ──────────────────────────────────────────────────────────
    def doc(self, *args: str) -> list[Any] | None:
        """`nft -j list …` нашей таблицы: объекты ответа; `None` — таблицы, набора или цепочки нет."""
        return listing(self._host, ["list", *args], READ_S)

    def table(self) -> list[Any] | None:
        return self.doc("table", table.FAMILY, table.NAME)

    def marked(self) -> bool:
        """Стоит ли в ядре метка пробной таблицы."""
        return self.doc("chain", table.FAMILY, table.NAME, TRIAL_CHAIN) is not None

    def live(self, name: str) -> SetLive:
        doc = self.doc("set", table.FAMILY, table.NAME, name)
        if doc is None:
            return SetLive(False)
        return SetLive(True, tuple(sorted({elem_str(el) for s in sets_of(doc) for el in s.get("elem", []) or []} - {""})))

    def counters(self, name: str) -> tuple[Counted, ...]:
        doc = self.doc("set", table.FAMILY, table.NAME, name)
        out: dict[str, int] = {}
        for s in sets_of(doc or []):
            for el in s.get("elem", []) or []:
                addr, packets = elem_str(el), 0
                if isinstance(el, dict) and isinstance(el.get("elem"), dict) and isinstance(el["elem"].get("counter"), dict):
                    packets = int(el["elem"]["counter"].get("packets") or 0)
                if addr:
                    out[addr] = max(out.get(addr, 0), packets)
        return tuple(Counted(addr, out[addr]) for addr in sorted(out))

    def relay(self) -> Relay:
        doc = self.doc("chain", table.FAMILY, table.NAME, "prerouting")
        total, found = 0, False
        for item in doc or []:
            rule = item.get("rule") if isinstance(item, dict) else None
            expr = (rule or {}).get("expr") or []
            if not any(isinstance(e, dict) and "dnat" in e for e in expr):
                continue
            for e in expr:
                if isinstance(e, dict) and isinstance(e.get("counter"), dict):
                    total += int(e["counter"].get("packets") or 0)
                    found = True
        return Relay(found, total)

    @staticmethod
    def nat(doc: list[Any] | None) -> bool:
        """Есть ли в таблице маскарад."""
        rules = [x["rule"] for x in doc if isinstance(x, dict) and isinstance(x.get("rule"), dict)] if doc else []
        return any("masquerade" in json.dumps(r) for r in rules)

    # ── постановка ───────────────────────────────────────────────────────────
    def check(self, text: str) -> None:
        self._host.run(["nft", "-c", "-f", "-"], timeout=APPLY_S, stdin=text.encode("utf-8"))

    def load(self, text: str) -> None:
        self._host.run(["nft", "-f", "-"], timeout=APPLY_S, stdin=text.encode("utf-8"))

    def file_text(self) -> str | None:
        """Файл загрузки как записан; нет или не читается — `None` (сверка поставит его заново)."""
        try:
            return self._host.read(self._file, limit=READ_MAX).decode("utf-8", "replace")
        except OSError:
            return None

    def accept(self, text: str, *, pin: bool = True) -> None:
        """Проверить, записать файл загрузки, поставить в ядро. Порядок важен:
        файл не опережает проверку; ядро не приняло — прежний файл возвращён. Встала —
        закрепить загрузку при старте системы: на команде всегда (`pin`), при возврате
        принятой сверкой — только когда файла загрузки до неё не было (первая постановка)."""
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
        if pin or prev is None:
            self._persist()

    def _persist(self) -> None:
        """Таблица встала в ядро: закрепить её загрузку при старте — строка
        `include` в общем конфиге nftables и включённая служба. На каждой команде
        постановки (конфиг могли переписать, службу — выключить, и тогда таблица не
        переживёт перезагрузку) и при первой постановке сверкой; возврат принятой
        тактом и на старте службы хоста службу nftables не включает. Строка `include`
        уже есть — конфиг не трогается. Не вышло — строка в журнал: таблица
        стоит, но перезагрузку может не пережить."""
        try:
            try:
                cur = self._host.read(self._conf, limit=READ_MAX).decode("utf-8", "replace")
            except FileNotFoundError:
                cur = ""
            if self._dir not in cur:
                head = "" if cur else "#!/usr/sbin/nft -f\n"
                self._host.write(self._conf, (cur + head + f'\ninclude "{self._dir}/*.nft"\n').encode("utf-8"), mode=0o644)
                log.info("файервол хоста: include в %s", self._conf)
            done = self._host.run(["systemctl", "enable", NFT_UNIT], timeout=ENABLE_S, ok=range(256))
            if done.code != 0:
                log.warning("файервол хоста: служба nftables не включена (%s) — таблица может не пережить перезагрузку",
                            tail(done.err or done.out))
        except (ApiError, OSError) as e:
            log.warning("файервол хоста: загрузка таблицы при старте не закреплена: %s", e)


__all__ = ["APPLY_S", "READ_S", "TRIAL_CHAIN", "trial_text", "has_chain", "HostTable"]
