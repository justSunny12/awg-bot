"""Сторож канала запускается на старте процесса сам, без коммита `gw.host`.

Цена ошибки: коммит `gw.host` бывает только при смене того, что сторож читает, а его память («конфига линка нет с»,
«клиент погашен») у нового процесса пуста. Конфиг линка, пропавший до перезапуска, сторож не заметил бы никогда:
клиент не гаснет через `LINK_GONE_S` и каждые ~45 с ходит к службе хоста за конфигом, которого нет.
"""
from __future__ import annotations

from awgbot.agent.gw.channel.model import LINK_GONE_S, SESSION_PAUSES_S

from ._make import wait

WATCH = "gw.channel.watch"


def _started(c) -> None:
    c.run()
    assert wait(lambda: WATCH in c.st.sched.woken()), "старт долгой задачи не разбудил сторожа"
    assert c.st.sched.run_woken() == (WATCH,)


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
