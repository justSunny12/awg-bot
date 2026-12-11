"""life.py — рождение и уход интерфейса сервера AWG: второй интерфейс под переезд
(`define`) и снятие отслужившего (`retire`).

`define` — скрипт поставки `awg-server-init.sh` заданием: он создаёт конфиг с ключами,
общий PSK, включает и поднимает `awg-quick@<интерфейс>`; ждёт модуль ядра и systemd —
дольше класса «скрипт». Окружение скрипта — только названное здесь: имя, префикс подсети и
порт по форме, каталог конфигов — константа службы хоста; окружение агента скрипту не
достаётся. Вывод — без ключей. Созданный конфиг тем же заданием становится моделью
интерфейса сервера (`accept`), порт — данными исхода (`define_result`).

`retire` — интерфейс вниз и с автозагрузки. Вниз — остановкой его юнита
`awg-quick@<интерфейс>`, а не `awg-quick down` мимо systemd: иначе oneshot-юнит
остаётся «active» без интерфейса в ядре, и всё, что судит по юниту (возврат на
прежнюю версию, перезагрузка), считает интерфейс поднятым. Интерфейс, который
держит не юнит (поднят руками или юнит уже числится остановленным), после
остановки всё ещё в ядре — его снимает `awg-quick down` по конфигу. Модель интерфейса, прежний
файл приёма и копия конфига от своей записи (`.bak`) снимаются тем же шагом под замком, когда оба
шага удались, а сам конфиг переименовывается в `<интерфейс>.conf.old` (прежний такой файл
заменяется): след прежних параметров остаётся, но интерфейс больше не сервера — перечень конфигов
его не называет (порт погашенного уходит из таблицы файервола), по имени он не выбирается и модель
из него не заводится, а повтор гашения получает «конфига нет» (`invalid{why: unknown}`). Не
удалось — модель остаётся: интерфейс может быть ещё поднят, повтор `retire` доберёт. Какой интерфейс у сервера
основной, служба хоста не знает (это настройка агента) — стережёт то, что видно с
хоста: интерфейс обязан иметь конфиг в каталоге AWG и не быть линком (слота или
прежних выпусков) — те снимают свои скрипты, вместе с маршрутами и правилами.
"""
from __future__ import annotations

import dataclasses
import ipaddress
import logging
import re
from typing import Callable, Final

from awgbot.common import timeouts
from awgbot.core.iface import store
from awgbot.core.iface._res import LINK_NAME, SCRIPT, UNIT, WORDS
from awgbot.core.iface.model import DEFINE_S, Defined
from awgbot.core.job.model import JobHow, JobId, Started
from awgbot.core.model import Ran
from awgbot.core.os import scriptout
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host, exit_failed, run_unit, tail, write_failed
from awgbot.core.os.jobs import Jobs, Outcome
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.core")

JOB: Final = "ifdefine"                               # вид задания: второй `define` разом не идёт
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
_VALUE: Final = re.compile(r"^([A-Z_]+)=(.*)$", re.M)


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
    if iface in WORDS:
        raise invalid("iface", "unknown")
    if LINK_NAME.fullmatch(iface) is not None:
        raise invalid("iface", "link")


class Life:
    def __init__(self, host: Host, awg_dir: str, *, jobs: Jobs, scripts: str | None,
                 accept: Callable[[str, bool], None], models: store.Store | None = None,
                 scale: float = 1.0) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце; нет — `define`
        отказывает `unavailable{why: scripts}`), `jobs` — реестр заданий; `accept(iface, write)` —
        модель интерфейса сервера из конфига скрипта (её ещё нет — из файла) и, если `write`,
        файл из модели: конфиг, который уже был, задание не трогает. `scale` — множитель
        ожидания замка интерфейса. `models` — модели интерфейсов сервера (`None` — шлюз): `retire`
        снимает модель погашенного."""
        self._host: Final = host
        self._dir: Final = awg_dir.rstrip("/")
        self._jobs: Final = jobs
        self._scripts: Final = scripts
        self._accept: Final = accept
        self._models: Final = models
        self._scale: Final = scale

    def define(self, iface: str, subnet_prefix: str, listen_port: int | None) -> Started:
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        server_name(iface)
        if not prefix_ok(subnet_prefix):
            raise invalid("subnet_prefix", "shape")
        env = {"AWG_IF": str(iface), "SUBNET_PREFIX": subnet_prefix, "AWG_QUICK_DIR": self._dir}
        if listen_port is not None:
            env["LISTEN_PORT"] = str(int(listen_port))
        argv = [self._scripts + SCRIPT]

        def work() -> Outcome[Defined]:
            try:
                done = self._host.run(argv, timeout=DEFINE_S, env=env, ok=_ANY)
            except ApiError as e:
                if e.name == "failed" and e.data.get("why") == "timeout":
                    # хвост, который собрал хост, обрезан где придётся — в итог не идёт
                    return Outcome(scriptout.timed_out())
                raise                                    # скрипта нет, не запустился — исход по правилу реестра
            # скрипт создаёт ключи; печатать их ему незачем, но вывод уходит агенту — чистит `tail`
            if done.code != 0:
                return Outcome(scriptout.refused(scriptout.why_of(done.out + "\n" + done.err, where=SCRIPT),
                                                 text=done.err.strip() or done.out))
            values = dict(_VALUE.findall(done.out))
            port = values.get("LISTEN_PORT", "")
            if not (port.isascii() and port.isdigit() and 0 < int(port) < 65536):
                log.warning("%s: порт приёма в выводе не назван", SCRIPT)
                return Outcome(scriptout.refused("unknown", text=done.out))
            how: JobHow = "created" if values.get("CREATED") == "1" else "exists"
            self._accept(iface, how == "created")
            return Outcome(Ran("ok", how=how, text=tail(done.err or done.out)), Defined(how == "created", Port(int(port))))
        return Started(self._jobs.start(JOB, work))

    def result(self, job: JobId) -> Defined:
        got = self._jobs.result(job, JOB).data
        if not isinstance(got, Defined):
            raise invalid("job", "unknown")
        return got

    def retire(self, iface: str, gate: Gate) -> bool:
        """`gate` — замок интерфейса (его заводят только при конфиге на диске)."""
        unit = UNIT.format(iface)
        with gate.within(RETIRE_WAIT_S * self._scale):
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
                    raise exit_failed("systemctl", done, "disable")
            except ApiError as e:
                first = first or e
            if first is not None:
                raise first
            if self._models is not None:
                try:
                    self._models.drop(iface)             # модели нет — снимать нечего, не отказ
                except OSError as e:
                    # повтор `retire` доберёт: шаги выше повторяемы, а модель снимается только после них
                    raise write_failed(self._models.path(iface), e) from None
                try:
                    # в прежнем файле — закрытый ключ снятого интерфейса: хранить его больше не для чего
                    self._models.prev.drop(iface)
                except OSError as e:
                    raise write_failed(self._models.prev.path(iface), e) from None
                try:
                    # прежний текст конфига рядом с ним — его оставляет своя запись (`access.Confs.write`), и в нём
                    # тот же закрытый ключ; сам конфиг остаётся следом прежних параметров, его копия — лишняя
                    self._host.remove(path + ".bak")
                except OSError as e:
                    raise write_failed(path + ".bak", e) from None
                try:
                    # последним: до него повтор `retire` находит конфиг и доберёт отказавшее выше
                    self._host.rename(self._dir, f"{iface}.conf", f"{iface}.conf.old")
                except OSError as e:
                    raise write_failed(path, e) from None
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
            stop = run_unit(self._host, ["systemctl", "stop", unit], timeout=STOP_S)
        except ApiError as e:
            # срез по сроку — `timeout{why: unit}`: остановка ещё идёт у systemd, и `awg-quick down`
            # рядом с его ExecStop — гонка за интерфейс; прочий отказ — без хвоста вывода
            raise _bare(e) from None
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
            raise _bare(e) from None
        if done.code == 0 or not self._up(iface):
            return True
        # обычный вывод (строки хуков конфига) в отказ не идёт — только вывод ошибок
        raise exit_failed("awg-quick", dataclasses.replace(done, out=""), "down")


def _bare(e: ApiError) -> ApiError:
    """Отказ программы без текста её вывода: срок вышел — хвост собран где придётся."""
    return ApiError(e.name, {k: v for k, v in e.data.items() if k != "detail"})


__all__ = ["JOB", "prefix_ok", "server_name", "Life"]
