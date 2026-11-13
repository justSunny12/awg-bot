"""probe.py — подъём, снятие и стирание зондов; итог операции — как `Script`.

Подъём (`up`): проверка текста и имени — до хоста; каталог конфигов роли (0700),
пространство, порт ответчика линии файлом `<имя>.port` (таблица пускает порты всех
стоящих); тот же конфиг при стоящем интерфейсе — только таблица («up: same»), другой —
`awg syncconf` (сессия не рвётся), не вышло — интерфейс пересоздаётся. Новый интерфейс
создаётся у хоста под временным именем `awgq<число>`, получает ключи и только потом
уходит в пространство: сокет остаётся у хоста. Не поднялся — его конфиг прочь, отказ.

Снятие (`down`): интерфейс, конфиг и порт прочь; пространство остаётся, таблица
переписывается по портам оставшихся (у линий серверов порты ответчиков могут
различаться). Стирание (`wipe`): все интерфейсы зондов, конфиги, порты, временные
файлы, пространство и сам каталог прочь.

Отказ при снятии одного интерфейса или пространства («уже нет») — не отказ операции:
итог тот же, что после успешного снятия.
"""
from __future__ import annotations

import logging
import secrets
import time
from typing import Callable, Final

from awgbot.core.link.model import Script
from awgbot.core.os.host import Host
from awgbot.core.os.programs import PATH_ENV
from awgbot.core.zone.quo import conf, state, table
from awgbot.core.zone.quo.steps import Late, Result, Steps, perform

log = logging.getLogger("awgbot.core")

DIR_MODE: Final = 0o700
CONF_MODE: Final = 0o600
PORT_MODE: Final = 0o644                              # порт ответчика — не секрет
OUT_MAX: Final = 4000                                 # знаков итога в ответе
HOW_MAX: Final = 64


def tmp_name() -> str:
    """Временное имя нового интерфейса у хоста: своё у каждого подъёма (подъёмы
    зондов разных линий идут разом), с префиксом зондов — стирание его узнает."""
    return f"{conf.PREFIX}{secrets.randbelow(10 ** 10):010d}"


class Probes:
    """Зонды кворума над хостом: `ns` — пространство зондов; `clock` — монотонные часы
    сроков; `wall` — часы хоста (возраст рукопожатия); `fresh` — временное имя
    нового интерфейса."""

    def __init__(self, host: Host, ns: str, *, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time, fresh: Callable[[], str] = tmp_name) -> None:
        self._host: Final = host
        self._ns: Final = ns
        self._clock: Final = clock
        self._wall: Final = wall
        self._fresh: Final = fresh

    def steps(self, budget: float) -> Steps:
        return Steps(self._host, self._ns, budget, self._clock)

    # ── операции ─────────────────────────────────────────────────────────────
    def up(self, folder: str, port: int, name: str, text: str, budget: float) -> Result:
        return perform(self.steps(budget), lambda s: self._up(s, folder, port, conf.iface_name(name), text))

    def down(self, folder: str, port: int, name: str, budget: float) -> Result:
        return perform(self.steps(budget), lambda s: self._down(s, folder, port, conf.iface_name(name)))

    def wipe(self, folder: str, budget: float) -> Result:
        return perform(self.steps(budget), lambda s: self._wipe(s, folder))

    def status(self, folder: str, budget: float) -> Result:
        return perform(self.steps(budget), lambda s: state.report(s, self._host, folder, self._wall))

    # ── подъём ───────────────────────────────────────────────────────────────
    def _up(self, s: Steps, folder: str, port: int, name: str, text: str) -> None:
        if not conf.checked(text):
            s.die("конфиг зонда не прошёл проверку")
        if not name.startswith(conf.PREFIX):
            s.die("имя интерфейса зонда — awgq<линия><цель>")
        if not any(self._host.exists(f"{d}/awg") for d in PATH_ENV.split(":")):
            s.die("нет amneziawg-tools (awg)")
        s.run(["modprobe", "amneziawg"], err=False)
        self._folder(folder)
        dst = f"{folder}/{name}.conf"
        self._ns_ensure(s)
        self._port_file(f"{folder}/{name}.port", port)   # порт ответчика этой линии — таблица пускает все стоящие
        if self._same(dst, text) and s.nsx("ip", "link", "show", name, out=False, err=False).code == 0:
            table.write(s, self._host, folder, port)
            s.say("up: same")
            return
        self._host.write(dst, text.encode("utf-8"), mode=CONF_MODE)
        if not self._iface_up(s, folder, name, text):
            self._host.remove(dst)
            s.die(f"интерфейс зонда {name} не поднялся")
        table.write(s, self._host, folder, port)
        s.say("up: ok")

    def _iface_up(self, s: Steps, folder: str, name: str, text: str) -> bool:
        sc = f"{folder}/.{name}.setconf"
        self._host.write(sc, conf.for_setconf(text).encode("utf-8"), mode=CONF_MODE)
        addr, resp = conf.value(text, "Address"), conf.value(text, "AllowedIPs")
        if s.nsx("ip", "link", "show", name, out=False, err=False).code == 0:
            if s.nsx("awg", "syncconf", name, sc).code == 0:
                self._host.remove(sc)
                # прежний адрес — прочь: источник пробы сверяет ответчик
                s.nsx("ip", "addr", "flush", "dev", name, err=False)
                s.nsx("ip", "route", "flush", "dev", name, err=False)
                s.nsx("ip", "addr", "replace", addr, "dev", name)
                s.nsx("ip", "route", "replace", resp, "dev", name)
                return True
            s.nsx("ip", "link", "del", name, err=False)
        tmp = self._fresh()
        if s.run(["ip", "link", "add", tmp, "type", "amneziawg"]).code != 0:
            self._host.remove(sc)
            return False
        if s.run(["awg", "setconf", tmp, sc]).code != 0:
            self._host.remove(sc)
            s.run(["ip", "link", "del", tmp])
            return False
        self._host.remove(sc)
        if s.run(["ip", "link", "set", tmp, "netns", s.ns]).code != 0:
            s.run(["ip", "link", "del", tmp])
            return False
        s.nsx("ip", "link", "set", tmp, "name", name)
        s.nsx("ip", "addr", "replace", addr, "dev", name)
        mtu = conf.value(text, "MTU")
        if mtu:
            s.nsx("ip", "link", "set", name, "mtu", mtu)
        s.nsx("ip", "link", "set", name, "up")
        # итог подъёма — маршрут до ответчика: без него проба уходит мимо зонда
        return s.nsx("ip", "route", "replace", resp, "dev", name).code == 0

    def _ns_ensure(self, s: Steps) -> None:
        if not self._host.exists(state.ns_path(s.ns)) and s.run(["ip", "netns", "add", s.ns]).code != 0:
            s.die(f"пространство {s.ns} не создалось")
        s.nsx("ip", "link", "set", "lo", "up")
        s.nsx("sysctl", "-qw", "net.ipv4.ip_forward=0", err=False)

    def _folder(self, folder: str) -> None:
        """Каталог конфигов роли с недостающими каталогами над ним; права 0700 —
        и у каталога, который уже был."""
        parts = folder.strip("/").split("/")
        for i in range(1, len(parts)):
            above = "/" + "/".join(parts[:i])
            if not self._host.exists(above):
                self._host.mkdir(above, mode=0o755)
        if not self._host.exists(folder):
            self._host.mkdir(folder, mode=DIR_MODE)
        self._host.chmod(folder, DIR_MODE)

    def _port_file(self, path: str, port: int) -> None:
        # стоящий файл переписывается на месте: права у него прежние
        self._host.write(path, f"{port}\n".encode("utf-8"), mode=self._host.mode(path) or PORT_MODE)

    def _same(self, dst: str, text: str) -> bool:
        if not self._host.regular(dst):
            return False
        try:
            return self._host.read(dst) == text.encode("utf-8")
        except OSError:
            return False

    # ── снятие и стирание ────────────────────────────────────────────────────
    def _down(self, s: Steps, folder: str, port: int, name: str) -> None:
        if not name:
            s.die("нет имени интерфейса")
        if self._host.exists(state.ns_path(s.ns)):
            s.nsx("ip", "link", "del", name, err=False)
        for path in (f"{folder}/{name}.conf", f"{folder}/.{name}.setconf", f"{folder}/{name}.port"):
            self._host.remove(path)
        if self._host.exists(state.ns_path(s.ns)):
            table.write(s, self._host, folder, port)
        s.say("down: ok")

    def _wipe(self, s: Steps, folder: str) -> None:
        if self._host.exists(state.ns_path(s.ns)):
            for name in " ".join(state.probe_ifaces(s)).split():
                s.nsx("ip", "link", "del", name, err=False)
            s.run(["ip", "netns", "del", s.ns], err=False)
        # временные файлы `awg setconf` — скрытые: `.<имя>.setconf`
        hidden = [n for n in self._host.names(folder)
                  if n.startswith(".") and n.endswith(".setconf") and len(n) >= len("..setconf")]
        for group in (table.listed(self._host, folder, ".conf"), table.listed(self._host, folder, ".port"),
                      [f"{folder}/{n}" for n in hidden if self._host.regular(f"{folder}/{n}")]):
            for path in group:
                self._host.remove(path)
        try:
            self._host.rmdir(folder)
        except OSError:
            pass                                          # в каталоге осталось чужое — каталог остаётся
        s.say("wipe: ok")


def script_of(mode: str, budget: float, call: Callable[[], Result]) -> Script:
    """Итог операции ответом договора: вывод, затем ошибки, хвост — не длиннее
    `OUT_MAX`; при успехе слово итога — последняя строка, строки «ВНИМАНИЕ» — в журнал.
    Срок вышел — неуспех со словами о сроке."""
    try:
        got = call()
    except Late:
        return Script(False, "", f"скрипт зондов {mode} не отработал за {int(budget)} с")
    out = (got.out + got.err).strip()
    for line in out.splitlines():
        if line.startswith("ВНИМАНИЕ") and got.code == 0:
            log.warning("зонды %s: %s", mode, line)
    how = next((ln.strip()[:HOW_MAX] for ln in reversed(out.splitlines()) if ln.strip()), "") if got.code == 0 else ""
    return Script(got.code == 0, how, out[-OUT_MAX:])
