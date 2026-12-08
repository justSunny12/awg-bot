"""_gen.py — запись поколения AmneziaWG после повышения сменой ядра, доводимая до успеха.

Повышение делает основным интерфейс нового поколения раньше, чем это записано в файл поколения хоста и в настройку
идентификатора протокола: обе записи — вызовы службы хоста и соседа, и отказ любой из них не отменяет уже
случившуюся смену основного. Поэтому намерение пишется первым — отметкой `migration_generation_due` в транзакции
повышения, — а запись доводится, пока не удастся: хвостом завершения, шагом старта, тактом наблюдения и в начале
подготовки (цель нового окна считается от файла поколения). Обе записи идемпотентны — повтор ничего не задваивает.

Пока отметка стоит, поколение основного — её (`_state.generation`): это не подделка факта — интерфейс уже такой,
отстаёт файл; без неё «ядро ждёт переезда» звало бы переезжать на поколение, которым основной уже стал. Сборки
модуля ядра прежних тегов убираются один раз — после успешной записи (их держали, пока старый интерфейс обслуживал
людей; без смены поколения убирать нечего).
"""
from __future__ import annotations

import logging

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration._ctx import Ctx
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.migration")


def settle(c: Ctx) -> None:
    """Дописать поколение и идентификатор протокола по отметке и снять её. Отказ — как есть, отметка стоит."""
    due = c.store.gen_due()
    if due is None:
        c.tail.gen = False
        return
    gen, protocol = due
    c.tail.gen = True
    c.host.awg_gen_put(gen, None)
    if protocol:
        c.configs.protocol_put(protocol)
    with c.store.tx():
        c.store.gen_due_put(None)
    c.tail.gen = False
    c.tail.gen_why = ""
    log.info("переезд: поколение AmneziaWG %s записано в файл хоста", gen)
    prune(c)


def tail(c: Ctx) -> bool:
    """`settle` шагом хвоста: отказ службы хоста, `configs` или файла настроек (`OSError` у `Conf.put`) — строка
    журнала, повтор — тактом наблюдения, стартом или подготовкой. Предупреждение — один раз на причину до успеха:
    такт повторяет каждые 20 с, и стойкий отказ иначе заполнил бы журнал одной строкой."""
    try:
        settle(c)
        return True
    except (ApiError, HostRefused, OSError) as e:
        why = f"{type(e).__name__}: {e}"
        if why != c.tail.gen_why:
            c.tail.gen_why = why
            log.warning("переезд: поколение AmneziaWG в файле хоста не записано — повтор позже: %s", e)
        else:
            log.debug("переезд: поколение AmneziaWG снова не записано: %s", e)
        return False


def prune(c: Ctx) -> None:
    try:
        ran = c.host.awg_prune()
        if ran.end != "ok":
            log.warning("переезд: сборки ядра прежних тегов не убраны (%s): %s", ran.why or ran.end, ran.text)
    except HostRefused as e:
        log.warning("переезд: уборка сборок ядра не запущена: %s", e)


__all__ = ["prune", "settle", "tail"]
