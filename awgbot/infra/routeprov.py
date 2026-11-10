"""routeprov.py — развёртывание обвязки условной маршрутизации: просьба к службе хоста.

Шаги (юнит резолвера, при его отсутствии пакет, обвязка хоста, её закрепление,
линк до шлюза) исполняет служба хоста одним заданием (`route.provision`): у
агента процессов нет. Здесь — просьба, ожидание итога опросом и слова для
человека: отказавший шаг называется так же, как прежде, с последними строками
его вывода. Отдельный модуль, а не часть пакета `infra/routing`: тот ходит к
службе хоста только через исполнителя таблицы транзита.
"""
from __future__ import annotations

from awgbot.common import config

# шаг задания → как он назван человеку
STEPS = {"unit": "проверка юнита dnsmasq", "apt": "установка dnsmasq", "host": "обвязка хоста",
         "pin": "закрепление обвязки от ребута", "link": "линк до шлюза"}
LIMIT_S = 30 + 4 * 600           # сумма сроков шагов у службы хоста (вопрос о юните, пакет, три прогона скриптов)
TAIL_CHARS = 1500                # знаков вывода последнего шага в ответе
GUEST_REFUSED = "гостевой экземпляр обвязку маршрутизации не разворачивает"
BUSY = "развёртывание уже идёт — дождись его итога"


class ProvisionError(RuntimeError):
    """Обвязка не развёрнута; текст — шаг и причина для человека."""


def provision() -> str:
    """Развернуть обвязку и поднять линк. Возвращает хвост вывода последнего шага.
    ProvisionError — шаг отказал (название шага и последние строки вывода), не
    уложился в срок или не запустился; развёртывание уже идёт; служба хоста
    отказала, занята или недоступна. Ждёт итога всё время работы шагов — зовётся
    из рабочего потока. Гостевой экземпляр к службе хоста не ходит."""
    if config.GUEST:
        raise ProvisionError(GUEST_REFUSED)
    from awgbot.infra import coreclient, corejob, corewords
    from awgbot.proto.errors import RemoteError
    what = "развёртывание обвязки"
    try:
        job = corejob.run(lambda: coreclient.route().provision(), limit=LIMIT_S)
    except RemoteError as e:
        if (e.name, e.data.get("why")) == ("busy", "job"):
            raise ProvisionError(BUSY) from None
        raise ProvisionError(corewords.refusal(what, e)) from None
    if job is None:                                    # задание опросом не снимается: исход неизвестен
        raise ProvisionError(f"{what}: служба хоста не закончила за {LIMIT_S + corejob.SLACK_S} с")
    out, how = str(job.out).strip(), str(job.how)
    if job.ok:
        return out[-TAIL_CHARS:]
    step, _, why = how.partition(" ")
    name = STEPS.get(step)
    if name is None:                                   # итог не от шага: сбой самого задания
        raise ProvisionError(f"{what}: служба хоста отказала ({', '.join(w for w in (how, out) if w)})")
    if why.startswith("rc "):
        raise ProvisionError(f"{name} не отработал:\n{out}" if out else f"{name} не отработал: код {why[3:]}")
    if why == "timeout":
        raise ProvisionError(f"{name}: не уложилось в срок" + (f":\n{out}" if out else ""))
    reason = "программы или скрипта нет на сервере" if why.startswith("unavailable") else why
    if step == "unit":
        raise ProvisionError(f"{name} не прошла: {reason}")
    raise ProvisionError(f"{name}: не запустилось ({reason})")
