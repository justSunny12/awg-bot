"""facts.py — факты о самом хосте, которые спрашивают программу с правами или каталоги ядра, и
уборка прежних сборок модуля ядра.

Вердикт SMART диска (`smartctl`), слово питания платы (файл прошивки, без него —
`vcgencmd`), версия модуля ядра AWG (`modinfo`), покрытие установленных ядер модулем
(`/lib/modules`), другие хозяева правил файервола (настройка ufw, служба firewalld). Ответ —
по тому, что программа сказала: её отказ, срок и вывод не по форме — отказ вызова, а не
«пусто»; вызывающий обязан отличать «не узнать» от «всё в порядке». «Нечем посмотреть»
(программы нет на хосте) у SMART и питания — ответ `None`: это свойство хоста, а не сбой.

Уборка сборок — скриптом поставки `awg-kernel-install.sh prune`: манифест берётся из того же
каталога поставки, что и скрипт, — путь к нему вызывающий не называет. Исход — строкой итога
скрипта `prune: pruned | nothing`, причины — кодами строк `ОШИБКА[…]`.
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.common import timeouts
from awgbot.core.host._res import FIREWALLD_UNIT, MANIFEST, MODULES, OSRELEASE, PRUNE_SCRIPT, THROTTLED, UFW_CONF
from awgbot.core.host.model import KERNEL, KERNELS, MODVER, AwgModule, Kernels, PruneHow, Rivals, Smart
from awgbot.core.model import Ran
from awgbot.core.os import scriptout
from awgbot.core.os.host import Host, read_failed
from awgbot.proto.errors import ApiError, invalid

READ_S: Final = timeouts.LOCAL_READ - 1.0            # программа чтения — в классе «чтение»
SMART_S: Final = 15.0                                # `smartctl -H`: чтение класса «применение», срок прежний
MODINFO_S: Final = 10.0                              # `modinfo`: чтение класса «применение», срок прежний
PRUNE_S: Final = timeouts.LOCAL_SCRIPT - 10.0        # скрипт уборки: внутри класса «скрипт»
MODULE: Final = "amneziawg"
PRUNE_HOWS: Final[tuple[PruneHow, ...]] = ("pruned", "nothing")
# где лежит модуль в дереве ядра: DKMS — updates/dkms, пакетная сборка — kernel/net, прочие — extra.
# Без обхода дерева модулей: рекурсия шла по тысячам файлов на каждое ядро
MODULE_DIRS: Final = ("updates/dkms", "kernel/net", "extra")
_ALIVE: Final = frozenset({"active", "reloading"})

# блочное устройство: под /dev одно-два звена из знаков имени (`sda`, `nvme0n1`, `mapper/vg-root`), каждое
# с буквы или цифры — аргумент программы, а не ключ и не путь наверх
_DEV: Final = re.compile(r"/dev/[A-Za-z0-9][A-Za-z0-9_.+\-]{0,31}(?:/[A-Za-z0-9][A-Za-z0-9_.+\-]{0,24})?")
_THROTTLED: Final = re.compile(r"throttled=(?:0x)?([0-9A-Fa-f]{1,8})")
_HEX: Final = re.compile(r"(?:0x)?([0-9A-Fa-f]{1,8})")
_VERSION: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+~:\-]*")
_SRCVERSION: Final = re.compile(r"[0-9A-Fa-f]+")
_KVER: Final = re.compile(r"^(\d+)\.(\d+)\.(\d+)(.*)$")
_UFW_ENABLED: Final = re.compile(r"""^[ \t]*ENABLED[ \t]*=[ \t]*["']?([A-Za-z]+)""", re.M)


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


def ufw_of(text: str) -> bool:
    """Включён ли ufw по его настройке: действует последнее присваивание `ENABLED` (файл читает sh)."""
    found = _UFW_ENABLED.findall(text)
    return bool(found) and found[-1].lower() == "yes"


class Facts:
    def __init__(self, host: Host, *, scripts: str | None = None) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой); нет — уборка
        сборок отказывает `unavailable{why: scripts}`."""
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
        """Файл прошивки (Pi 4/5 отдаёт hex с «0x» или без) — без запуска программы на каждый такт;
        нет его или он не по форме — `vcgencmd`."""
        try:
            m = _HEX.fullmatch(self._host.read(THROTTLED, limit=64).decode("ascii", "replace").strip())
        except (OSError, ApiError):
            m = None
        if m is not None:
            return int(m.group(1), 16)
        try:
            done = self._host.run(["vcgencmd", "get_throttled"], timeout=READ_S)
        except ApiError as e:
            if e.name == "unavailable":
                return None                                   # программы нет: спросить нечем
            raise
        word = throttled_of(done.out)
        if word is None:
            raise ApiError("failed", {"why": "output", "program": "vcgencmd"})
        return word

    def awg_module(self) -> AwgModule:
        done = self._host.run(["modinfo", MODULE], timeout=MODINFO_S, ok=range(256))
        if done.code != 0:
            return AwgModule("", "")                          # модуля для запущенного ядра на диске нет
        got = module_of(done.out)
        if got is None:
            raise ApiError("failed", {"why": "output", "program": "modinfo"})
        return got

    def kernels(self) -> Kernels:
        """Ядра без модуля amneziawg среди ТЕХ, в которые эта машина может загрузиться: того же
        варианта, что запущенное (суффикс после версии — Raspberry Pi OS кладёт в один пакет
        ядра всех плат: -v8, -2712, -v7l, и чужие здесь не загрузятся никогда), и не старше
        запущенного (назад не откатываемся). Смысл — НОВОЕ ядро из apt до перезагрузки: dkms
        молча пропускает ядро без заголовков, и загрузка в него оставила бы хост без AWG.
        Запущенное ядро — из `/proc` (не прочитано — `failed{why: read, path}`), ядро на диске —
        каталог `/lib/modules/<имя>` (и пустой: модуля в нём нет)."""
        found = self._host.names(MODULES)
        if not found:
            return Kernels(0, 0, ())                          # ядер на диске нет — запущенное не нужно
        m = _KVER.match(self._release())
        run_ver = tuple(int(x) for x in m.groups()[:3]) if m else None
        run_flavor = m.group(4) if m else ""
        missing: list[str] = []
        considered = 0
        for name in found:
            kdir = f"{MODULES}/{name}"
            if self._host.regular(kdir):
                continue                                      # файл, а не каталог ядра
            km = _KVER.match(name)
            if run_ver is not None:
                if not km or km.group(4) != run_flavor:
                    continue                                  # ядро другой платы или варианта
                if tuple(int(x) for x in km.groups()[:3]) < run_ver:
                    continue                                  # старее запущенного — назад не идём
            considered += 1
            if not any(n.startswith(MODULE + ".ko") for sub in MODULE_DIRS for n in self._host.names(f"{kdir}/{sub}")):
                missing.append(name)
        names = tuple(n for n in sorted(missing) if len(n) <= KERNEL)[:KERNELS]
        return Kernels(considered, len(missing), names)

    def _release(self) -> str:
        try:
            return self._host.read(OSRELEASE, limit=256).decode("ascii", "replace").strip()
        except OSError as e:
            raise read_failed(OSRELEASE, e) from None
        except ApiError:                                     # длиннее предела: не имя ядра
            raise ApiError("failed", {"why": "read", "path": OSRELEASE}) from None

    def awg_prune(self) -> Ran[PruneHow]:
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        try:
            done = self._host.run([self._scripts + PRUNE_SCRIPT, "prune"], timeout=PRUNE_S,
                                  env={"AWG_LOCK": self._scripts + MANIFEST}, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                return scriptout.timed_out(str(e.data.get("detail") or ""))
            raise
        return scriptout.ran(done, label="prune", hows=PRUNE_HOWS, where=PRUNE_SCRIPT)

    def rivals(self) -> Rivals:
        """ufw — по его настройке (`ENABLED=yes`: её пишут `ufw enable`/`ufw disable`, и по ней он
        грузит правила при старте системы), без запуска программы; файла нет — ufw не
        установлен. firewalld — активна ли служба. Не прочиталось — `None`: не узнать."""
        try:
            ufw: bool | None = ufw_of(self._host.read(UFW_CONF).decode("utf-8", "replace"))
        except FileNotFoundError:
            ufw = False
        except (OSError, ApiError):
            ufw = None
        try:
            done = self._host.run(["systemctl", "show", FIREWALLD_UNIT, "--property=ActiveState"],
                                  timeout=READ_S, ok=range(256))
            state = dict(ln.split("=", 1) for ln in done.out.splitlines() if "=" in ln).get("ActiveState")
            firewalld: bool | None = None if done.code != 0 or state is None else state in _ALIVE
        except ApiError:
            firewalld = None
        return Rivals(ufw, firewalld)
