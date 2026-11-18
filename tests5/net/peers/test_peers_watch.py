"""Долгая задача `peers.watch`: ручная правка конфига интерфейса сервера замечается длинным чтением `conf_wait` и
сообщается одним событием на правку; память параметров сбрасывается.

Цена ошибки: администратор правит конфиг руками и не узнаёт, что правка не переживёт пересборку (или получает
десяток сообщений на одну правку в редакторе); после перезапуска агента или службы хоста каждая отметка
выглядит правкой и администратор получает ложное «конфиг правили вручную»; правка, стёршая пиры, остаётся
незамеченной до следующей правки; конфиг устройства собирается по устаревшим параметрам интерфейса.
"""
from __future__ import annotations

from awgbot.core.iface.model import WATCH_MAX

from . import _make
from ._make import MAIN, Dev

EDITED = "evt_interface_config_edited"


def _edited(st) -> list[tuple[str, str]]:
    return [k for k in st.events.kinds() if k[0] == EDITED]


def test_the_long_read_waits_ten_seconds_and_passes_the_last_mark(tmp_path):
    st, ports = _make.peers_stand(tmp_path)
    _make.watch(st, ports, ("DUMMY-r1", True, False), ("DUMMY-r2", False, True))
    calls = ports.scene.calls("iface.conf_wait")
    assert all(c["iface"] == MAIN and c["seconds"] == WATCH_MAX for c in calls), "ждёт не основной или не 10 с"
    assert [c["seen"] for c in calls[:3]] == [None, "DUMMY-r1", "DUMMY-r2"], "отметка не передаётся дальше"


def test_the_long_read_goes_over_the_waiting_connection(tmp_path):
    """Ждущий вызов занимает поток исполнителя: у агента он идёт отдельным соединением клиента."""
    st, ports = _make.peers_stand(tmp_path)
    _make.watch(st, ports, ("DUMMY-r1", True, False))
    assert "iface.conf_wait" in ports.scene.host.long_reads, "длинное чтение заняло общее соединение"


def test_the_first_mark_of_the_process_is_a_sweep_without_noted(tmp_path):
    """`foreign` без `known` (первый вызов процесса) — не правка: только сверка, без «правили вручную»."""
    st, ports = _make.peers_stand(tmp_path, _make.placed(_make.main_box(), Dev(1, "10.8.1.2")),
                                  devices=[Dev(1, "10.8.1.2")])
    _make.watch(st, ports, ("DUMMY-r1", True, False))
    assert _edited(st) == [], "первая отметка процесса названа ручной правкой"
    assert ports.scene.calls("iface.conf_peers") or ports.scene.calls("iface.allowed"), "сверки не было"


def test_after_a_restart_of_the_host_service_an_erased_peer_is_still_restored(tmp_path):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a])
    _make.watch(st, ports, ("DUMMY-r1", True, False))
    assert _edited(st) == [(EDITED, "restored")], "возврат после перезапуска службы хоста не сказан"


def test_a_hand_edit_is_one_noted_event(tmp_path):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.placed(_make.main_box(), a), devices=[a])
    _make.watch(st, ports, ("DUMMY-r1", True, False), ("DUMMY-r2", True, True))
    assert _edited(st) == [(EDITED, "noted")], "правка руками не сказана или сказана не одним событием"
    assert st.events.of(EDITED)[0].fields == {"iface": MAIN}


def test_a_hand_edit_that_erased_peers_is_one_restored_and_no_noted(tmp_path):
    a = Dev(1, "10.8.1.2")
    box = _make.placed(_make.main_box(), a)
    st, ports = _make.peers_stand(tmp_path, box, devices=[a])

    def erase():
        box.file.clear()                                       # правка в редакторе стёрла пир устройства
        return ("DUMMY-r2", True, True)
    _make.watch(st, ports, ("DUMMY-r1", True, False), erase)
    assert _edited(st) == [(EDITED, "restored")], "правка, стёршая пиры, — не одно событие «возвращено»"
    assert len(ports.scene.calls("iface.rebuild")) == 1


def test_two_edits_are_two_events(tmp_path):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.placed(_make.main_box(), a), devices=[a])
    _make.watch(st, ports, ("DUMMY-r1", True, False), ("DUMMY-r2", True, True), ("DUMMY-r3", True, True))
    assert _edited(st) == [(EDITED, "noted"), (EDITED, "noted")], "не по событию на правку"


def test_an_own_write_or_a_quiet_timeout_is_no_event_and_no_write(tmp_path):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.placed(_make.main_box(), a), devices=[a])
    _make.watch(st, ports, ("DUMMY-r1", True, False), ("DUMMY-r2", False, True), ("DUMMY-r2", False, True))
    assert _edited(st) == [], "своя запись службы хоста или тишина названы правкой"
    assert ports.scene.writes() == []


def test_a_failed_return_is_retried_on_the_next_answer_without_an_edit(tmp_path):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.main_box(), devices=[a])
    ports.scene.refuse("iface.rebuild", "failed", "exit")

    def quiet_and_allow():
        ports.scene.allow("iface.rebuild")                     # служба хоста снова принимает возврат
        return ("DUMMY-r1", False, True)
    _make.watch(st, ports, ("DUMMY-r1", True, False), quiet_and_allow, ("DUMMY-r1", False, True))
    assert len(ports.scene.calls("iface.rebuild")) >= 2, "неудавшийся возврат не повторён без правки"
    assert _edited(st) == [(EDITED, "restored")], "повтор возврата не сказан или сказан дважды"


def test_a_hand_edit_drops_the_memory_of_the_parameters(tmp_path):
    a = Dev(1, "10.8.1.2")
    st, ports = _make.peers_stand(tmp_path, _make.placed(_make.main_box(), a), devices=[a])
    st.api.params(MAIN)
    st.api.params(MAIN)
    asked = len(ports.scene.calls("iface.params"))
    _make.watch(st, ports, ("DUMMY-r1", True, False), ("DUMMY-r2", True, True))
    before = len(ports.scene.calls("iface.params"))
    st.api.params(MAIN)
    assert asked == 1, "параметры интерфейса перечитываются на каждый конфиг"
    assert len(ports.scene.calls("iface.params")) == before + 1, "после правки руками параметры — из памяти"


def test_an_edit_of_the_second_interface_is_seen_while_the_first_one_is_still_waited_for(tmp_path):
    """Переезд: интерфейсов два. Правка окна переезда замечается, пока длинное чтение основного ещё ждёт, а
    не после его срока."""
    import threading

    from awgbot.core.iface.model import ConfChange
    from awgbot.core.job.model import Job, Started
    from awgbot.core.model import Ran
    from awgbot.core.iface.model import Defined

    from ._make import MOVING

    st, ports = _make.peers_stand(tmp_path, _make.main_box(), _make.moving_box())
    host = ports.scene.host
    host.answer("iface.define", Started(job="DUMMY0123456789a"))
    host.answer("job.wait", Job(id="DUMMY0123456789a", kind="ifdefine", ran=Ran(end="ok", how="created")))
    host.answer("iface.define_result", Defined(created=True, port=51821))
    st.api.iface_define(MOVING, "10.8.2", 51821)

    stop, release, seen_moving = threading.Event(), threading.Event(), threading.Event()
    moving = ["DUMMY-w1", "DUMMY-w2"]
    first_main = threading.Event()

    def answer(iface: str, seen: str | None, seconds: int) -> ConfChange:
        if iface == MAIN:
            first_main.set()
            release.wait(timeout=30)
            stop.set()
            return ConfChange(rev=seen or "DUMMY-m0", foreign=False, known=True)
        if moving:
            rev = moving.pop(0)
            return ConfChange(rev=rev, foreign=True, known=rev != "DUMMY-w1")
        seen_moving.set()                          # ответы окна разобраны — третье чтение
        release.wait(timeout=30)
        return ConfChange(rev=seen or "DUMMY-w0", foreign=False, known=True)

    ports.scene.waits = [answer] * 20
    task = threading.Thread(target=lambda: _make.task(st.built).run(stop), daemon=True)
    task.start()
    try:
        assert first_main.wait(timeout=10)
        assert seen_moving.wait(timeout=10), "окно переезда не читается, пока ждёт основной"
        assert _edited(st) == [(EDITED, "noted")] and st.events.of(EDITED)[0].fields == {"iface": MOVING}, \
            "правка окна переезда не замечена, пока ждёт основной"
    finally:
        release.set()
        task.join(timeout=10)
    assert not task.is_alive(), "долгая задача не остановилась"
