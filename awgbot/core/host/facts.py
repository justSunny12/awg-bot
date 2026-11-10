"""facts.py — факты о самом хосте и уборка прежних сборок модуля ядра.

Три вопроса, на которые отвечает только программа с правами: вердикт SMART
диска (`smartctl`), слово питания платы (`vcgencmd`), версия модуля ядра AWG
(`modinfo`). Ответ — по тому, что программа сказала: её отказ, срок и вывод
не по форме — отказ вызова, а не «пусто»; вызывающий обязан отличать «не
узнать» от «всё в порядке». «Нечем посмотреть» (программы нет на хосте) у
SMART и питания — ответ `None`: это свойство хоста, а не сбой.

Уборка сборок — скриптом поставки `awg-kernel-install.sh prune`: манифест
берётся из того же каталога поставки, что и скрипт, — путь к нему вызывающий
не называет.
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.common import timeouts
from awgbot.core.host.model import MODVER, AwgModule, Script, Smart
from awgbot.core.os.host import Host, scrub
from awgbot.proto.errors import ApiError, invalid

READ_S: Final = timeouts.LOCAL_READ - 1.0            # программа чтения — в классе «чтение»
SMART_S: Final = 15.0                                # `smartctl -H`: чтение класса «применение», срок прежний
MODINFO_S: Final = 10.0                              # `modinfo`: чтение класса «применение», срок прежний
PRUNE_S: Final = timeouts.LOCAL_SCRIPT - 10.0        # скрипт уборки: внутри класса «скрипт» (прежде 120 — сам класс)
MODULE: Final = "amneziawg"
PRUNE_SCRIPT: Final = "awg-kernel-install.sh"
MANIFEST: Final = "awg.lock"                         # манифест версии AWG — в каталоге поставки, рядом со скриптом
OUT_MAX: Final = 4000                                # знаков хвоста вывода скрипта в ответе
HOW_MAX: Final = 64

# блочное устройство: под /dev одно-два звена из знаков имени (`sda`, `nvme0n1`, `mapper/vg-root`), каждое
# с буквы или цифры — аргумент программы, а не ключ и не путь наверх
_DEV: Final = re.compile(r"/dev/[A-Za-z0-9][A-Za-z0-9_.+\-]{0,31}(?:/[A-Za-z0-9][A-Za-z0-9_.+\-]{0,24})?")
_THROTTLED: Final = re.compile(r"throttled=(?:0x)?([0-9A-Fa-f]{1,8})")
_VERSION: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+~:\-]*")
_SRCVERSION: Final = re.compile(r"[0-9A-Fa-f]+")
_COLOR: Final = re.compile(r"\x1b\[[0-9;]*m")        # скрипт красит свои метки: в ответе краске не место


def smart_of(code: int) -> Smart | None:
    """Вердикт по битам кода возврата `smartctl`. Биты 0–2 — смотреть нечем
    (строка команды, устройство не открылось, команда SMART не прошла); бит 3 —
    диск сам сообщает FAILING; иначе — прошёл (биты 4–7 — пороги и записи
    журнала ошибок, отказом диска не считаются)."""
    if code & 0b111:
        return None
    return "FAIL" if code & 0b1000 else "OK"


def throttled_of(out: str) -> int | None:
    """Слово из `throttled=0x50005`; вывод не по форме — `None`."""
    m = _THROTTLED.fullmatch(out.strip())
    return int(m.group(1), 16) if m else None


def module_of(out: str) -> AwgModule | None:
    """Строки `version:` и `srcversion:` из вывода `modinfo` (первая каждого
    вида; `version` модуль может и не объявлять). Ни одной из двух или значение
    не по форме — `None`: это не описание модуля."""
    found: dict[str, str] = {}
    for line in out.splitlines():
        key, sep, value = line.partition(":")
        if sep and key in ("version", "srcversion") and key not in found:
            found[key] = value.strip()
    version, src = found.get("version", ""), found.get("srcversion", "")
    if not found or max(len(version), len(src)) > MODVER:
        return None
    if (version and _VERSION.fullmatch(version) is None) or (src and _SRCVERSION.fullmatch(src) is None):
        return None
    return AwgModule(version, src)


def _plain(text: str) -> str:
    """Вывод скрипта для ответа: без ключей и без краски."""
    return _COLOR.sub("", scrub(text)).strip()


class Facts:
    def __init__(self, host: Host, *, scripts: str | None = None) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой); нет — уборка
        сборок отказывает `unavailable`."""
        self._host: Final = host
        self._scripts: Final = scripts

    def smart(self, dev: str) -> Smart | None:
        if type(dev) is not str or _DEV.fullmatch(dev) is None:
            raise invalid("dev", "shape")
        try:
            done = self._host.run(["smartctl", "-H", dev], timeout=SMART_S, ok=range(256))
        except ApiError as e:
            if e.name == "unavailable":
                return None                                   # программы нет: смотреть нечем
            raise
        return smart_of(done.code)

    def throttled(self) -> int | None:
        try:
            done = self._host.run(["vcgencmd", "get_throttled"], timeout=READ_S)
        except ApiError as e:
            if e.name == "unavailable":
                return None                                   # программы нет: спросить нечем
            raise
        word = throttled_of(done.out)
        if word is None:
            raise ApiError("failed", {"cmd": "vcgencmd", "why": "output"})
        return word

    def awg_module(self) -> AwgModule:
        done = self._host.run(["modinfo", MODULE], timeout=MODINFO_S, ok=range(256))
        if done.code != 0:
            return AwgModule("", "")                          # модуля для запущенного ядра на диске нет
        got = module_of(done.out)
        if got is None:
            raise ApiError("failed", {"cmd": "modinfo", "why": "output"})
        return got

    def awg_prune(self) -> Script:
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        try:
            done = self._host.run([self._scripts + PRUNE_SCRIPT, "prune"], timeout=PRUNE_S,
                                  env={"AWG_LOCK": self._scripts + MANIFEST}, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                return Script(False, "timeout", f"скрипт уборки сборок не отработал за {int(PRUNE_S)} с")
            raise
        said, noise = _plain(done.out), _plain(done.err)
        # итог скрипт печатает в stdout последней строкой; в stderr — трассировка команд и предупреждения
        how = next((ln.strip()[:HOW_MAX] for ln in reversed(said.splitlines()) if ln.strip()), "") if done.code == 0 else ""
        return Script(done.code == 0, how, (said + "\n" + noise).strip()[-OUT_MAX:])
