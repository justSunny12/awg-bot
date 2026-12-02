"""Устройство шлюза в переезде: двойник ему рождается и готовность ждёт его, но в числах и строках людей его нет —
у шлюзов свои числа (`gateways_*`, `gateways`) и свои строки обзора; в перечнях имён шлюз помечен, в «перестанут
работать», переехавших и ответе отмены его нет, «устройство переехало» о нём не говорится.

Цена ошибки: администратор видит «1 из 3 устройств», где устройств людей два; профиль администратора «не
переехал», пока не переехал шлюз; «можно завершать» звучит, пока шлюз на прежнем аплинке, и завершение обрывает ему
связь; подтверждение начала обещает одни числа, а готовность показывает другие; состав без шлюзов меняет ответы;
шлюз в перечне выдан за устройство профиля администратора; подтверждение завершения грозит шлюзу как человеку;
администратору приходит «ваше устройство переехало» о шлюзе — сразу или позже, когда слот освободят.
"""
from __future__ import annotations


def _person_and_gateway(w):
    """Профиль с телефоном и устройством шлюза; оба выходили на связь только что."""
    p = w.user(700, "Ann")
    phone = w.dev(p, "Phone")
    gw = w.dev(p, "NAS")
    w.devices.gateway_put(gw, True)
    return p, phone, gw


def _moved(w, *devices) -> None:
    for d in devices:
        w.traffic.online(w.twin(d))
    w.counters()
    w.sched("migration").run_woken()


def _counts(p) -> tuple[int, int, int, int, int, int]:
    return (p.profiles_done, p.profiles_total, p.devices_done, p.devices_total, p.gateways_done, p.gateways_total)


def test_the_start_counts_the_gateway_apart_and_gives_it_a_twin(w):
    p, phone, gw = _person_and_gateway(w)
    w.prepared()
    pre = w.migration.start_preview()
    assert (pre.profiles, pre.devices, pre.gateways, pre.create) == (1, 1, 1, 2), \
        "подтверждение начала считает шлюз устройством человека или не рождает ему двойника"
    with w.admin_as():
        got = w.migration.start()
    assert (got.profiles, got.devices, got.gateways, got.born) == (1, 1, 1, 2)
    assert w.twin(gw) is not None, "устройству шлюза двойник не родился"
    assert _counts(w.migration.progress()) == (0, 1, 0, 1, 0, 1)


def test_the_profile_moves_by_its_own_devices_while_the_composition_waits_for_the_gateway(w):
    p, phone, gw = _person_and_gateway(w)
    w.started()
    _moved(w, phone)
    got = w.migration.progress()
    assert _counts(got) == (1, 1, 1, 1, 0, 1), "профиль «не переехал» из-за шлюза"
    assert got.complete is False, "готовность не ждёт шлюз"
    assert w.mig_events.of("evt_migration_ready") == [], "«можно завершать», пока шлюз на прежнем аплинке"
    _moved(w, gw)
    assert w.migration.progress().complete is True
    ready = w.mig_events.of("evt_migration_ready")
    assert [(e.fields["devices_done"], e.fields["devices_total"], e.fields["gateways_done"],
             e.fields["gateways_total"]) for e in ready] == [(1, 1, 1, 1)]


def test_the_overview_lists_the_gateway_on_its_own_row(w):
    p, phone, gw = _person_and_gateway(w)
    w.started()
    seen_before = w.migration.overview().gateways
    _moved(w, gw)
    ov = w.migration.overview()
    assert [(r.profile, r.moved, r.live) for r in ov.rows] == [(p, 0, 1)], "шлюз посчитан в строке профиля"
    assert [(r.device, r.moved) for r in ov.gateways] == [(gw, True)]
    assert len(seen_before) == 1 and seen_before[0].moved is False and seen_before[0].seen > 0, \
        "строка шлюза до переезда без его выхода на связь"


def test_the_reads_of_one_profile_skip_the_gateway(w):
    p, phone, gw = _person_and_gateway(w)
    w.started()
    assert [r.device for r in w.migration.profile_devices(p)] == [phone]
    pp = w.migration.profile_progress(p)
    assert (pp.moved, pp.live, pp.visible) == (0, 1, 1), "устройство шлюза в готовности профиля"


def test_a_composition_of_only_a_gateway_is_still_a_move_and_says_its_readiness(w):
    p = w.user(700, "Ann")
    gw = w.dev(p, "NAS")
    w.devices.gateway_put(gw, True)
    w.started()
    assert _counts(w.migration.progress()) == (0, 0, 0, 0, 0, 1)
    assert w.migration.progress().complete is False
    _moved(w, gw)
    ready = w.mig_events.of("evt_migration_ready")
    assert [(e.fields["profiles_total"], e.fields["gateways_done"], e.fields["gateways_total"])
            for e in ready] == [(0, 1, 1)]


def test_a_composition_without_gateways_answers_as_before(w):
    p = w.user(700, "Ann")
    d = w.dev(p)
    w.prepared()
    assert w.migration.start_preview().gateways == 0
    with w.admin_as():
        assert w.migration.start().gateways == 0
    _moved(w, d)
    got = w.migration.progress()
    assert _counts(got) == (1, 1, 1, 1, 0, 0) and got.complete is True
    assert w.migration.overview().gateways == []
    assert [e.fields["gateways_total"] for e in w.mig_events.of("evt_migration_ready")] == [0]


def test_the_gateway_mark_is_read_at_the_moment_of_the_read(w):
    """Слот освободили посреди переезда — устройство снова считается устройством человека."""
    p, phone, gw = _person_and_gateway(w)
    w.started()
    w.devices.gateway_put(gw, False)
    assert _counts(w.migration.progress()) == (0, 1, 0, 2, 0, 0)
    assert w.migration.overview().gateways == []


def test_the_progress_asks_the_handshakes_of_the_twins_only(w):
    """Готовности нужен только переезд — выход на связь старых записей шлюзов (он нужен строкам обзора) не читается."""
    p, phone, gw = _person_and_gateway(w)
    w.started()
    before = len(w.traffic.api.calls_of("handshakes"))
    w.migration.progress()
    asked = [set(int(d) for d in c["devices"]) for c in w.traffic.api.calls_of("handshakes")[before:]]
    assert asked == [{int(w.twin(phone)), int(w.twin(gw))}]


def test_the_progress_of_a_profile_reads_the_devices_once(w, monkeypatch):
    """Видимые записи профиля — из того же снимка, что и состав: второе чтение могло бы разойтись с первым."""
    p, phone, gw = _person_and_gateway(w)
    w.started()
    reads: list[str] = []
    for op in ("all", "of_profile"):
        def counted(*a, _op=op, _was=getattr(w.devices, op)):
            reads.append(_op)
            return _was(*a)
        monkeypatch.setattr(w.devices, op, counted)
    pp = w.migration.profile_progress(p)
    assert len(reads) == 1, reads
    assert (pp.moved, pp.live, pp.visible) == (0, 1, 1)


def _names(got) -> list[tuple[str, str, bool]]:
    return [(n.profile, n.device, n.gateway) for n in got]


def test_the_lists_of_names_mark_the_gateway(w):
    p, phone, gw = _person_and_gateway(w)
    w.started()
    assert _names(w.migration.pending()) == [("Ann", "Phone", False), ("Ann", "NAS", True)], \
        "в перечне не переехавших шлюз не помечен"


def test_who_stops_working_at_the_finish_are_people_only(w):
    p, phone, gw = _person_and_gateway(w)
    w.started()
    fp = w.migration.finish_preview()
    assert fp.pairs == 2 and _names(fp.dropped) == [("Ann", "Phone", False)], \
        "подтверждение завершения называет шлюз среди тех, кто перестанет работать"
    with w.admin_as():
        got = w.migration.finish()
    assert got.pairs == 2 and _names(got.dropped) == [("Ann", "Phone", False)] and got.failed == []


def test_the_moved_devices_and_the_cancel_count_people_only(w):
    p, phone, gw = _person_and_gateway(w)
    w.started()
    _moved(w, phone, gw)
    assert w.migration.moved_devices() == [w.twin(phone)], "двойник шлюза посчитан переехавшим устройством"
    with w.admin_as():
        assert w.migration.cancel() == 1, "ответ отмены считает двойника шлюза"


def test_an_orphan_of_a_gateway_is_marked(w):
    p, phone, gw = _person_and_gateway(w)
    w.started()
    t_phone, t_gw = w.twin(phone), w.twin(gw)
    with w.admin_as():
        w.migration.cancel()
    w.traffic.online(t_phone)
    w.traffic.online(t_gw)
    got = sorted((o.device, o.name, o.gateway) for o in w.migration.orphans())
    assert got == sorted([(t_phone, "Phone", False), (t_gw, "NAS", True)]), "сирота шлюза не помечен"


def test_the_gateway_twin_takes_its_turn_without_a_word(w):
    """Жребий двойника шлюза взят — «устройство переехало» о нём не скажется и тогда, когда слот освободят."""
    p, phone, gw = _person_and_gateway(w)
    w.started()
    _moved(w, phone, gw)
    told = w.mig_events.of("evt_migration_device_moved")
    assert [e.fields["device"]["id"] for e in told] == [int(w.twin(phone))], "«переехало» сказано о шлюзе"
    w.devices.gateway_put(gw, False)
    w.tick("migration.watch")
    assert len(w.mig_events.of("evt_migration_device_moved")) == 1, "жребий двойника шлюза не взят"
