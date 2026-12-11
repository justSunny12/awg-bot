"""Сторож канала запускается на старте процесса сам, без коммита `gw.host` (расписание `OnStart`).

Цена ошибки: коммит `gw.host` бывает только при смене того, что сторож читает, а его память («конфига линка нет с»,
«клиент погашен») у нового процесса пуста. Конфиг линка, пропавший до перезапуска, сторож не заметил бы никогда:
клиент не гаснет через `LINK_GONE_S` и каждые ~45 с ходит к службе хоста за конфигом, которого нет.
"""
from __future__ import annotations

from awgbot.agent.gw.channel.model import LINK_GONE_S, SESSION_PAUSES_S

from awgbot.agent.kernel.sched import OnStart

from ._make import wait

WATCH = "gw.channel.watch"


def _started(c) -> None:
    """Старт процесса: долгая задача сессии и первый запуск сторожа по его расписанию (`OnStart` исполняет
    планировщик ядра; планировщик стенда старта не знает — запуск делает тест)."""
    job = {j.name: j for j in c.st.built.jobs}[WATCH]
    assert isinstance(job.when, OnStart) and job.when.delay == 0, job.when
    c.run()
    assert wait(lambda: c.net.count() >= 1 or c.waiter.count() >= 1), "долгая задача сессии не пошла"
    c.st.tick(WATCH)


def test_a_link_config_gone_before_and_after_a_restart_retires_the_client(make):
    first = make()
    first.scene.conf = None
    _started(first)
    first.close()

    again = make(scene=first.scene)                 # новый процесс: та же обвязка, коммитов `gw.host` нет
    _started(again)
    again.advance(LINK_GONE_S + 1)
    again.st.tick(WATCH)                            # такт по моменту, который вернул его запуск на старте
    reads = len(again.scene.host.calls_of("link_conf"))
    for _ in range(3):
        again.advance(SESSION_PAUSES_S[-1] * 1.5)
    assert len(again.scene.host.calls_of("link_conf")) == reads, "погашенный клиент ходит за конфигом линка"
    assert not again.api.state().online
