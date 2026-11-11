"""life.py — рождение и уход интерфейса сервера AWG: второй интерфейс под
переезд (`define`) и снятие отслужившего (`retire`).

`define` — скрипт поставки `awg-server-init.sh` заданием: он создаёт конфиг с
ключами, общий PSK, включает и поднимает `awg-quick@<интерфейс>`; ждёт модуль
ядра и systemd — дольше класса «скрипт». Окружение скрипта — только названное
здесь: имя, префикс подсети и порт по форме, каталог конфигов — константа
core; окружение агента скрипту не достаётся. Вывод — без ключей.

`retire` — интерфейс вниз и с автозагрузки. Вниз — остановкой его юнита
`awg-quick@<интерфейс>`, а не `awg-quick down` мимо systemd: иначе oneshot-юнит
остаётся «active» без интерфейса в ядре, и всё, что судит по юниту (возврат на
прежнюю версию, перезагрузка), считает интерфейс поднятым. Интерфейс, который
держит не юнит (поднят руками или юнит уже числится остановленным), после
остановки всё ещё в ядре — его снимает `awg-quick down` по конфигу. Конфиг
остаётся: он единственный след прежних параметров. Какой интерфейс у сервера
основной, core не знает (это настройка агента) — стережёт то, что видно с
хоста: интерфейс обязан иметь конфиг в каталоге AWG и не быть линком (слота,
пары, к резерву) — те снимают свои скрипты, вместе с маршрутами и правилами.
"""
from __future__ import annotations

import ipaddress
import logging
import re
from typing import Final

from awgbot.common import timeouts
from awgbot.core.job.model import OUT_MAX, Started
from awgbot.core.link.model import Script
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host, scrub, tail
from awgbot.core.os.jobs import Jobs
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

SCRIPT: Final = "awg-server-init.sh"
JOB: Final = "ifdefine"                               # вид задания: второй `define` разом не идёт
DEFINE_S: Final = 180.0                               # скрипту: модуль ядра, ключи, `systemctl enable --now`
READ_S: Final = timeouts.LOCAL_READ - 1.0
# Снятие — в класс «применение» (60 с): замок до 5 с, взгляд в ядро до 4, остановка юнита до 15,
# снова ядро до 4, `awg-quick down` мимо юнита до 10 и ядро после него до 4, с автозагрузки до 10, и по
# три секунды на добивание программы, снятой по сроку (зависшая проверка ядра или остановка обрывает
# путь вниз), — ответ успевает уйти
RETIRE_WAIT_S: Final = 5.0
STOP_S: Final = 15.0
DOWN_S: Final = 10.0
DISABLE_S: Final = 10.0
_ANY: Final = frozenset(range(256))
_PREFIX: Final = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}")
# линки: слота (`awglink`, `awglink2`…), пары серверов, к резерву, зонды кворума — не интерфейсы сервера
_LINK: Final = re.compile(r"awg(?:link|pair|rsv|q)[A-Za-z0-9_.-]*")


def prefix_ok(value: str) -> bool:
    """Первые три октета подсети `X.Y.Z` — так их читает скрипт (адрес сервера —
    `X.Y.Z.1/24`); проверка — тем, что из них выходит адрес IPv4."""
    if _PREFIX.fullmatch(value) is None:
        return False
    try:
        ipaddress.IPv4Address(f"{value}.1")
    except ValueError:
        return False
    return True


def server_name(iface: str) -> None:
    """Имя интерфейса сервера: слова программы `awg` и имена линков — `invalid`."""
    if iface in ("all", "interfaces"):
        raise invalid("iface", "unknown")
    if _LINK.fullmatch(iface) is not None:
        raise invalid("iface", "link")


class Life:
    def __init__(self, host: Host, awg_dir: str, *, jobs: Jobs | None, scripts: str | None) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце), `jobs` —
        реестр заданий; нет любого — `define` отказывает `unavailable`."""
        self._host: Final = host
        self._dir: Final = awg_dir.rstrip("/")
        self._jobs: Final = jobs
        self._scripts: Final = scripts

    def define(self, iface: str, subnet_prefix: str, listen_port: int | None) -> Started:
        if self._scripts is None or self._jobs is None:
            raise ApiError("unavailable", {"why": "scripts"})
        server_name(iface)
        if not prefix_ok(subnet_prefix):
            raise invalid("subnet_prefix", "shape")
        env = {"AWG_IF": str(iface), "SUBNET_PREFIX": subnet_prefix, "AWG_QUICK_DIR": self._dir}
        if listen_port is not None:
            env["LISTEN_PORT"] = str(int(listen_port))
        argv = [self._scripts + SCRIPT]

        def work() -> Script:
            try:
                done = self._host.run(argv, timeout=DEFINE_S, env=env, ok=_ANY)
            except ApiError as e:
                if e.name == "failed" and e.data.get("why") == "timeout":
                    # хвост, который собрал хост, обрезан где придётся — в итог не идёт
                    return Script(False, "", f"скрипт {SCRIPT} не отработал за {int(DEFINE_S)} с")
                # скрипта нет или он не запустился: итог словами, а не пустой строкой
                words = [e.name, str(e.data.get("why") or ""), str(e.data.get("os") or "")]
                return Script(False, "", f"скрипт {SCRIPT} не запустился: " + " ".join(w for w in words if w))
            # скрипт создаёт ключи; печатать их ему незачем, но вывод уходит агенту — вычищаем до обрезки
            out = scrub((done.out + done.err).strip())
            how = ""
            if done.code == 0:
                how = "created" if re.search(r"^CREATED=1$", done.out, re.M) else "exists"
            return Script(done.code == 0, how, out[-OUT_MAX:])
        return Started(self._jobs.start(JOB, work))

    def retire(self, iface: str, gate: Gate) -> bool:
        """`gate` — замок интерфейса (его заводят только при конфиге на диске)."""
        unit = f"awg-quick@{iface}"
        with gate.within(RETIRE_WAIT_S):
            path = f"{self._dir}/{iface}.conf"
            if not self._host.exists(path):
                raise invalid("iface", "unknown")
            # Шаги независимы: не опустился — с автозагрузки всё равно снимаем (после перезагрузки
            # он хотя бы не поднимется), и наоборот. Отказ — первый из случившихся, после обоих шагов.
            first: ApiError | None = None
            was_up = True
            try:
                was_up = self._down(iface, path, unit)
            except ApiError as e:
                first = e
            try:
                done = self._host.run(["systemctl", "disable", unit], timeout=DISABLE_S, ok=_ANY)
                if done.code != 0:
                    raise ApiError("failed", {"cmd": "systemctl", "why": "disable", "code": done.code,
                                              "tail": tail(scrub(done.err or done.out))})
            except ApiError as e:
                first = first or e
            if first is not None:
                raise first
            log.info("интерфейс %s: %s, снят с автозагрузки", iface, "опущен" if was_up else "в ядре его не было")
            return was_up

    def _up(self, iface: str) -> bool:
        """Интерфейс AWG в ядре. Спрашивается сама программа AWG и одно поле (порт): ключей в
        выводе нет, а «нет такого интерфейса» у неё — ненулевой код."""
        return self._host.run(["awg", "show", iface, "listen-port"], timeout=READ_S, ok=_ANY).code == 0

    def _down(self, iface: str, path: str, unit: str) -> bool:
        """Интерфейс вниз. `False` — в ядре его и не было (не отказ: снимать нечего)."""
        was = self._up(iface)
        # Юнит останавливается и без интерфейса в ядре: «active» без интерфейса — та самая
        # ложь, которую оставлял `awg-quick down` мимо systemd (его ExecStop тогда отказывает,
        # и юнит уходит в «не работает» — правду о нём говорит именно это)
        try:
            stop = self._host.run(["systemctl", "stop", unit], timeout=STOP_S, ok=_ANY)
        except ApiError as e:
            # остановка ещё идёт у systemd: `awg-quick down` рядом с его ExecStop — гонка за интерфейс
            raise ApiError(e.name, {k: v for k, v in e.data.items() if k != "tail"}) from None
        if not was:
            return False
        if not self._up(iface):
            return True
        if stop.code != 0:
            log.warning("интерфейс %s: юнит %s не остановился (код %d) — снимаю awg-quick down", iface, unit, stop.code)
        # интерфейс держит не юнит (его юнит уже числился остановленным) — снять по конфигу
        try:
            done = self._host.run(["awg-quick", "down", path], timeout=DOWN_S, ok=_ANY)
        except ApiError as e:
            # хвост хоста (срок) может нести строки хуков конфига — в отказ не идёт
            raise ApiError(e.name, {k: v for k, v in e.data.items() if k != "tail"}) from None
        if done.code == 0 or not self._up(iface):
            return True
        raise ApiError("failed", {"cmd": "awg-quick", "why": "down", "code": done.code, "tail": tail(scrub(done.err))})
