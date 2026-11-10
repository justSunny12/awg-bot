"""ifacelife.py — рождение и уход интерфейса сервера AWG у службы хоста:
второй интерфейс под переезд (`iface.define`) и снятие отслужившего
(`iface.retire`).

Скрипт установщика (`install/awg-server-init.sh`) и программы `awg-quick`,
`systemctl` запускает служба хоста: ей идут имя интерфейса, префикс подсети и
порт — по форме; каталог конфигов она знает сама, окружение этого процесса
скрипту не достаётся. Подъём идёт заданием (до 180 с) — здесь просьба, опрос
итога с общим пределом и слова для человека. Гостевой экземпляр интерфейсами
сервера не управляет — отказ до обращения.
"""
from __future__ import annotations

import time

from awgbot.common import config
from awgbot.infra import corewords

GUEST_REFUSED = "гостевой экземпляр интерфейсами сервера не управляет"
JOB_POLL_S = 25                          # шаг опроса итога задания (`job.wait`), с
# общий предел ожидания: срок скрипта у службы хоста (180 с) с запасом — опрос не идёт вечно, если
# задание зависло (каждый опрос занимает одно из немногих соединений)
DEFINE_TOTAL_S = 210


class IfaceLifeError(RuntimeError):
    """Служба хоста не исполнила или отказала; текст — для человека и журнала."""


class ScriptFailed(IfaceLifeError):
    """Скрипт отработал с отказом; текст — его вывод (хвост показывает вызывающий)."""


def _refused(what: str, e) -> IfaceLifeError:
    text = corewords.refusal(what, e)
    if e.name == "invalid" and e.data.get("path"):
        text += f" — {e.data.get('path')}"
    if e.data.get("cmd"):
        text += f" — {e.data.get('cmd')}" + (f": {e.data.get('tail')}" if e.data.get("tail") else "")
    if e.name == "busy" or (e.name == "unavailable" and str(e.data.get("why") or "") in ("absent", "connect", "unsent")):
        text += " — повтори позже"
    return IfaceLifeError(text)


def define(iface: str, subnet_prefix: str, port: int | None = None) -> str:
    """Завести интерфейс сервера скриптом установщика и дождаться итога. Ответ —
    вывод скрипта (строки `ключ=значение`, среди них `LISTEN_PORT`). Скрипт
    отказал — `ScriptFailed` с его выводом; служба хоста отказала, занята или
    задание не уложилось — `IfaceLifeError` словами."""
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    what = f"интерфейс {iface}"
    if config.GUEST:
        raise IfaceLifeError(GUEST_REFUSED)
    try:
        started = coreclient.iface().define(iface, subnet_prefix, int(port) if port is not None else None)
        deadline = time.monotonic() + DEFINE_TOTAL_S
        while True:
            job = coreclient.job().wait(started.job, JOB_POLL_S)
            if job.done:
                break
            if time.monotonic() >= deadline:
                raise IfaceLifeError(f"{what}: задание не закончилось за {DEFINE_TOTAL_S} с")
    except RemoteError as e:
        raise _refused(what, e) from None
    except ValueError as e:                               # значение не прошло кодек договора
        raise IfaceLifeError(f"{what}: {e}") from None
    if not job.ok:
        raise ScriptFailed(job.out.strip() or job.how or "скрипт отказал без вывода")
    return job.out


def retire(iface: str) -> bool:
    """Интерфейс вниз и с автозагрузки (конфиг остаётся). `True` — был поднят и
    опущен, `False` — в ядре его не было. Шаг не вышел, служба хоста отказала
    или занята — `IfaceLifeError` словами (с программой и хвостом её вывода)."""
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    what = f"интерфейс {iface}"
    if config.GUEST:
        raise IfaceLifeError(GUEST_REFUSED)
    try:
        return bool(coreclient.iface().retire(iface))
    except RemoteError as e:
        raise _refused(what, e) from None
    except ValueError as e:
        raise IfaceLifeError(f"{what}: {e}") from None
