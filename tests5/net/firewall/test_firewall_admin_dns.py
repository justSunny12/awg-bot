"""Резолвер администратора в сборке таблицы — без пробы; имена в памяти — без потоков.

Цена ошибки: сборка таблицы, спрашивающая резолвер администратора с пробой `UDP :53`, при молчащем резолвере
длится дольше потолка чтения — `table()` отказывает по сроку ровно тогда, когда идут смотреть, а каждое
действие и такт файервола дольше на срок пробы; пул потоков на каждую сборку при всех именах в памяти —
потоки на каждый такт и каждое чтение без единого запроса в сеть.
"""
from __future__ import annotations

import threading

from awgbot.agent.resolver.model import Admin, AdminState

from ._make import Names, fw_stand, last_put, nets, off

WAIT_S = 5                                                  # предохранитель: без него сломанный тест висел бы
NAMES = {"a.example.org": ["192.0.2.1"], "b.example.org": ["198.51.100.2"]}


def test_the_table_does_not_wait_for_the_probe_of_the_admin_resolver(tmp_path):
    st, w = fw_stand(tmp_path, settings=off())
    w.resolver.reset("admin_state").answer("admin_state", AdminState(addr="10.8.0.53", installed=True))
    probed, release = threading.Event(), threading.Event()

    def admin() -> Admin:                                    # проба молчащего резолвера: висит до отпуска
        probed.set()
        release.wait(WAIT_S)
        return Admin(addr="10.8.0.53", installed=True, serving=False)

    w.resolver.answer_with("admin", admin)
    try:
        st.api.sync()
        st.api.table()
    finally:
        release.set()
    assert not probed.is_set(), "сборка таблицы ждала пробы резолвера администратора"
    assert str(last_put(w).admin_dns4) == "10.8.0.53"


def test_an_admin_resolver_not_installed_has_no_rule(tmp_path):
    st, w = fw_stand(tmp_path, settings=off())
    st.api.sync()
    assert last_put(w).admin_dns4 is None


def test_names_all_in_memory_start_no_threads(tmp_path, monkeypatch):
    names = Names(NAMES)
    st, _ = fw_stand(tmp_path, settings=off(*NAMES), names=names)
    st.api.resolved()                                        # память заполнена
    asked = list(names.asked)
    started: list[str] = []
    start = threading.Thread.start

    def counted(self: threading.Thread) -> None:
        started.append(self.name)
        start(self)

    monkeypatch.setattr(threading.Thread, "start", counted)
    got = st.api.resolved()
    monkeypatch.undo()
    assert started == [], started
    assert names.asked == asked, "имя из памяти спрошено снова"
    assert nets(got.allow4) == nets(["192.0.2.1/32", "198.51.100.2/32"]) and got.unresolved == []
