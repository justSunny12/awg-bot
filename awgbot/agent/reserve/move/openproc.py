"""
openproc.py — часть пакета reserve (см. __init__): запуск процесса открытия
пакета (tools/rsvopen) на резерве — выделено из inbound (там автомат приёма).

Процесс запускает служба хоста временным юнитом с песочницей (`zone.open_start`):
агент называет вход (секреты — только там), ждать ли вторую строку и размеры
пакета, снимка `rep.bin` и базы, из которых служба хоста считает потолок памяти;
программу, свойства юнита и окружение составляет она. Хранилище гостя монтирует
агент до запуска (в пространстве хоста — у юнита с файловой песочницей своё
пространство монтирования); код завершения и хвост stderr (`rsvopen.err`) —
свойствами юнита у службы хоста.
"""
from __future__ import annotations

import os

from awgbot.common import config, settings

from awgbot.agent.kernel.transit import ServiceError
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
bootid: Any = None                                  # awgbot.infra.bootid — в момент вызова
nftguard: Any = None                               # awgbot.infra.nftguard — в момент вызова
own_host: Any = None                                # awgbot.domain.services.selfhost.own_host — в момент вызова
quoprobe: Any = None                                # awgbot.infra.quoprobe — в момент вызова
rsvzone: Any = None                                 # awgbot.infra.rsvzone — в момент вызова
rsvopenctl: Any = None                              # awgbot.infra.rsvopenctl — в момент вызова
ReserveOpenProcMixin: Any = None                    # прежний класс-примесь: собирает прежний путь

OPEN_UNIT = "awg-bot-rsvopen"                       # имя юнита у службы хоста: по нему процесс получает класс `open`
# память процесса агента о процессе открытия (`self.__dict__`): запущен ли он этим процессом
# агента и не сказан ли уже его код; ждёт ли он вторую строку
_WATCH = "_rsvopen_watch"
_LINE = "_rsvopen_stdin_open"


def _open_payload(self, kind: str) -> dict:
    plan = rsvzone.plan()
    try:
        port = int(plan.get("webhook_port") or 0)
    except ValueError:
        port = 0
    return {"set_record": kind != "button", "tg_take": False, "webhook_port": port, "self_host": own_host(),
            "target_ip": self.reserve_own_ip(), "tg_pool": list(nftguard.tg_pool()),
            "channel_port": int(settings.get_int("app.routing.link_channel_port", 8787) or 8787),
            "probe_port": int(quoprobe.port())}

def _rsvopen_launch(self, payload: dict, keep_stdin: bool = False) -> None:
    """Процесс открытия — временным юнитом у службы хоста. Секреты — только во
    входе (у службы хоста — файлом в памяти, процесс его удаляет). Хранилище
    гостя монтирует агент — в пространстве хоста, до запуска юнита: у юнита с
    файловой песочницей своё пространство монтирования (slave), и tmpfs,
    смонтированный внутри него, хосту и юнитам гостя не виден. Каталоги записи
    зоны служба хоста создаёт до запуска. `keep_stdin` — переезд кнопкой: процесс
    ждёт вторую строку — конверт с ключом пакета (`_rsvopen_send`)."""
    try:
        pkg_size = os.path.getsize(str(config.DATA_DIR / "reserve" / "guest.pkg"))
    except OSError:
        pkg_size = 0
    db_size = rsvzone.db_size_of(self.rsv_get("rsv_pkg_in").get("db_size"))
    rep_size, rep_db = rsvzone.rep_sizes()
    try:
        # tmpfs — у хоста, юнит его видит; размер — по большей из баз: основы из слова `pkg` и
        # снимка `rep.bin` (заголовок открыт); не известна ни одна — по пакету; процесс открытия
        # перемонтирует хранилище под настоящую базу (после журнала она больше)
        rsvzone.store(rsvzone.store_mb(max(db_size, rep_db) or pkg_size))
    except rsvzone.ZoneError as e:
        raise ServiceError(f"хранилище гостя не смонтировано: {e}")
    try:
        # потолок памяти юнита служба хоста считает по тем же трём числам (`open_memory_mb`): пакет,
        # снимок `rep.bin` (перезагрузка резерва посреди обслуживания — база гостя из него, и она
        # больше ушедшей в пакете) и база — большая из базы основы (слово `pkg`) и базы снимка
        rsvopenctl.start(payload, await_k=bool(keep_stdin), pkg_bytes=pkg_size, db_bytes=max(db_size, rep_db),
                         rep_bytes=rep_size)
    except rsvzone.ZoneError as e:
        raise ServiceError(str(e))
    self.__dict__[_WATCH] = True
    self.__dict__[_LINE] = bool(keep_stdin)
    rsvzone.open_status_write("launched")

def _rsvopen_forget(self) -> None:
    """Новый эпизод открытия: процесс прошлого — не его. Звать под `_LOCK` до перехода
    в taking (вместе с записью состояния): запуск идёт уже после замка, и такт,
    увидевший taking в этой щели, иначе прочёл бы код прошлого процесса (кнопкой — дошёл
    до done и вышел, пока зона обслуживала, его никто не опрашивал) и засчитал новому
    открытию срыв «завершился без итога (код 0)». До запуска нового код неизвестен,
    такт ждёт хода по open.status."""
    self.__dict__[_WATCH] = False
    self.__dict__[_LINE] = False

def _rsvopen_send(self, line: dict) -> str:
    """Вторая строка процессу открытия (конверт с ключом пакета) — у службы
    хоста файлом, который процесс ждёт. Пусто — передано; иначе причина."""
    if not self.__dict__.get(_LINE):
        return "процесс открытия не ждёт ключ"
    self.__dict__[_LINE] = False
    try:
        rsvopenctl.send(line)
    except rsvzone.ZoneError as e:
        log.info("резерв: ключ процессу открытия не передан: %s", e)   # слова службы хоста — в журнал, не в уведомление
        if e.why == "not_waiting":
            return "процесс открытия не ждёт ключ"
        if e.why == "not_running":
            return "ключ процессу открытия не передан — процесс уже завершился"
        return "ключ процессу открытия не передан — служба хоста не ответила"
    return ""

def _rsvopen_exit(self) -> tuple[int | None, str]:
    """Код завершения процесса открытия (None — идёт, не запускался или не узнать) и
    хвост его stderr — со слов службы хоста. Код говорится один раз на запуск; после
    перезапуска агента юнит по-прежнему у службы хоста — код известен и тогда."""
    if self.__dict__.get(_WATCH) is False:
        return None, ""
    try:
        got = rsvopenctl.state()
    except rsvzone.ZoneError as e:
        log.debug("резерв: состояние процесса открытия не прочитано: %s", e)
        return None, ""
    if got.run != "exited" or got.code is None:
        return None, ""
    self.__dict__[_WATCH] = False
    return int(got.code), str(got.tail)

def _rsvopen_gone(self) -> bool:
    """Юнита процесса открытия нет — со слов службы хоста (systemd его не знает:
    хост перезагрузился, `/run` пуст). Служба хоста не ответила — не «нет», а «не
    узнать». Этот процесс агента только готовит запуск (`_rsvopen_forget`, юнит
    ещё не поставлен) — тоже не «нет»."""
    if self.__dict__.get(_WATCH) is False:
        return False
    try:
        got = rsvopenctl.state()
    except rsvzone.ZoneError as e:
        log.debug("резерв: состояние процесса открытия не прочитано: %s", e)
        return False
    return got.run == "none"

def _host_boot() -> str:
    """Признак этой загрузки хоста для отметок срока на монотонных часах (их начало —
    загрузка ядра); гостевой экземпляр процессом открытия не управляет — пусто, как
    и не прочитанный признак: отметка тогда читается по одним часам, как прежде."""
    if config.GUEST:
        return ""
    try:
        return str(bootid.read_boot_id() or "")[:64]
    except Exception as e:                                # noqa: BLE001 — признака нет, а не срыв такта
        log.debug("резерв: признак загрузки хоста не прочитан: %s", e)
        return ""

def _rsvopen_stop() -> None:
    """Остановить временный юнит процесса открытия (срыв, `back` на шаге up);
    отказ службы хоста — строка в журнал, не исключение; гостевой экземпляр и шлюз
    процессом открытия не управляют — молча."""
    try:
        rsvopenctl.stop()
    except rsvzone.ZoneError as e:
        if e.code:
            log.info("резерв: юнит процесса открытия не остановлен: %s", e)
