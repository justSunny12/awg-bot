"""
nets.py — подсети: пересечение с учётом вложенности; адреса и имена.

Одна функция на сервис и тексты: «одинаковые» подсети — частный случай,
192.168.0.0/16 против 192.168.1.0/24 тоже пересечение. Здесь же — разрешение
имени в IPv4 с потолком ожидания (одно место вместо копий по ролям).

Пересечение, разбор подсетей и проверка IP-литерала переехали в
`awgbot/common/nets.py` (их читают форматы канала в common); здесь те же объекты
под прежними именами. Разрешение имени остаётся здесь: тесты подменяют пул,
потолок и сам вызов на этом модуле, и подмена должна доходить до resolve4.
"""
from __future__ import annotations

import socket
from concurrent import futures

from awgbot.common.nets import classify, is_ip, is_ipv4, normalize, noverlap, overlap, parse  # noqa: F401

# Разрешение имён с потолком ожидания: у getaddrinfo своего таймаута нет, а
# socket.setdefaulttimeout его не ограничивает и меняет умолчание всему
# процессу. Просроченный вызов бросаем на произвол: поток отвиснет сам, а
# ждавший в очереди снимается — к резолверу уже не пойдёт и свежих за собой
# не задержит.
RESOLVE_TIMEOUT = 3.0
_resolve_pool = futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="awg-resolve")


def getaddrinfo_timed(host: str, *, timeout: float = RESOLVE_TIMEOUT, family: int = 0,
                      proto: int = socket.IPPROTO_TCP):
    """socket.getaddrinfo(host) не дольше timeout; futures.TimeoutError — не успел."""
    fut = _resolve_pool.submit(socket.getaddrinfo, host, None, family=family, proto=proto)
    try:
        return fut.result(timeout=timeout)
    except futures.TimeoutError:
        fut.cancel()                                  # ещё в очереди — снят; уже идёт — отвиснет сам
        raise


def resolve4(host: str, timeout: float = RESOLVE_TIMEOUT) -> str:
    """Первый IPv4 имени в порядке ответа резолвера; пусто — не разрешилось
    или не уложилось в потолок. Умолчание таймаута сокетов процесса не трогает."""
    try:
        infos = getaddrinfo_timed(host, timeout=timeout, family=socket.AF_INET)
    except (futures.TimeoutError, OSError, UnicodeError):
        return ""
    for info in infos or ():
        addr = str(info[4][0])
        if is_ipv4(addr):
            return addr
    return ""


__all__ = ["overlap"]
