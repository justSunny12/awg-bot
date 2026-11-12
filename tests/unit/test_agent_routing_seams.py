"""Стыки модуля маршрутизации агента с прежним слоем: администратор в выборках слоя
базы (профилем — как прежде номером аккаунта), шаги порта `Hooks` над подменами на
экземпляре `services`, память процесса при второй сборке агента, отказы операций
договора (пачка переключателей целиком до записи, выдача разрешения, живость запасных).

Цена ошибки: выборка «профиль администратора» разошлась с прежней «аккаунт
администратора» — администратор теряет свой РФ-доступ или чужое устройство попадает
в его набор; подмена прежнего слоя не доходит до тела — сборки и тесты, которые ею
управляют автоматом, молча проверяют настоящий зонд; прежний метод, ушедший в порт
и обратно, — рекурсия на первом такте; пачка, записанная до отказа, — половина
переключателей включена у человека, которому сказали «отказано»; вторая сборка агента
с чистым окном замеров — автомат переключения начинает отсчёт заново.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone

import pytest

from awgbot.agent.routing import model as m
from awgbot.common import config
from awgbot.proto.errors import ApiError
from tests.routingstand import Stand

pytestmark = pytest.mark.unit


def _why(e: pytest.ExceptionInfo[ApiError]) -> str:
    return str((e.value.data or {})["why"])


# ── администратор в выборках слоя базы ───────────────────────────────────────

def _admin_profile(services) -> int:
    """Как спрашивает модуль: профиль администратора по ответу идентичности; нет его —
    номер, которого нет ни у кого."""
    admin = services.admin_client()
    return 0 if admin is None else int(admin.id)


def _views(db, subjects, **admin):
    return (db.routing_allowed_client_ids(**admin),
            db.routing_active_addresses(**admin),
            {s: db.routing_device_counts(s, **admin) for s in subjects},
            {s: [d.id for d in db.list_routing_devices(s, **admin)] for s in subjects})


def _same(services, subjects):
    """Обе формы выборок — по аккаунту администратора и по его профилю — дают одно."""
    db = services.db
    by_tg = _views(db, subjects, admin_tg_id=config.ADMIN_ID)
    by_profile = _views(db, subjects, admin_profile=_admin_profile(services))
    assert by_tg == by_profile, f"выборки разошлись: по аккаунту {by_tg}, по профилю {by_profile}"
    return by_profile


def _dev(services, owner: int, name: str, *, on: bool = True, holder: int | None = None) -> int:
    d = services.add_device(owner, name)
    fields: dict = {"routing_on": 1 if on else 0}
    if holder is not None:
        fields["holder_client_id"] = holder
    services.db.update_device_fields(d.device_id, **fields)
    return d.device_id


def test_an_administrator_without_devices_is_allowed_and_has_nothing_to_count(services, make_active_client):
    admin = make_active_client(name="A", tg_id=config.ADMIN_ID)
    other = make_active_client(name="B", tg_id=2001)
    allowed, addrs, counts, devs = _same(services, [admin.id, other.id])
    assert allowed == [admin.id], "администратор с доступом без разрешения, чужой — нет"
    assert addrs == {} and counts == {admin.id: (0, 0), other.id: (0, 0)} and devs == {admin.id: [], other.id: []}


def test_the_administrators_lent_device_counts_for_its_holder(services, make_active_client):
    """Переданное устройство администратора — в наборе держателя: разрешение у
    дарителя-администратора его профилем, а не флагом."""
    admin = make_active_client(name="A", tg_id=config.ADMIN_ID)
    holder = make_active_client(name="H", tg_id=2002)
    own = _dev(services, admin.id, "own")
    lent = _dev(services, admin.id, "lent", holder=holder.id)
    allowed, addrs, counts, devs = _same(services, [admin.id, holder.id])
    assert allowed == sorted([admin.id, holder.id])
    assert sorted(addrs) == sorted([admin.id, holder.id])
    assert counts == {admin.id: (1, 1), holder.id: (1, 1)}
    assert devs == {admin.id: [own], holder.id: [lent]}


def test_the_administrator_holding_a_foreign_device_gets_it_only_by_its_owner(services, make_active_client):
    """Держатель — администратор, владелец без разрешения: устройство не его субъекта,
    как бы ни звали администратора; разрешили владельцу — появилось в обеих формах."""
    admin = make_active_client(name="A", tg_id=config.ADMIN_ID)
    owner = make_active_client(name="O", tg_id=2003)
    held = _dev(services, owner.id, "held", holder=admin.id)
    _a, addrs, counts, devs = _same(services, [admin.id, owner.id])
    assert addrs == {} and counts[admin.id] == (0, 0) and devs[admin.id] == []
    services.db.update_client_fields(owner.id, routing_allowed=1)
    _a, addrs, counts, devs = _same(services, [admin.id, owner.id])
    assert addrs and list(addrs) == [admin.id] and devs[admin.id] == [held]


def test_a_profile_without_a_telegram_binding_is_never_the_administrator(services, make_active_client):
    """Профиль без привязки (приглашение не принято): `tg_id` пуст — ни одна форма не
    признаёт его администратором."""
    admin = make_active_client(name="A", tg_id=config.ADMIN_ID)
    pending = services.create_client("P", 3, "year", 0).client_id
    _dev(services, pending, "p")
    allowed, addrs, counts, _d = _same(services, [admin.id, pending])
    assert pending not in allowed and pending not in addrs and counts[pending] == (0, 0)


def _bind_telegram(services, profile: int, subject: int) -> None:
    db = services.db
    with db._tx() as cur:
        cur.execute("INSERT INTO identities (participant_id, provider, subject, created_at) "
                    "SELECT participant_id, 'telegram', ?, ? FROM clients WHERE id = ?",
                    (str(subject), datetime(2026, 11, 12, tzinfo=timezone.utc).isoformat(), profile))


def test_a_second_telegram_account_of_the_administrator_changes_nothing(services, make_active_client):
    """Второй аккаунт у администратора: основным остаётся старейший, обе формы видят
    того же администратора."""
    admin = make_active_client(name="A", tg_id=config.ADMIN_ID)
    _dev(services, admin.id, "own")
    _bind_telegram(services, admin.id, 2999)
    allowed, addrs, counts, _d = _same(services, [admin.id])
    assert allowed == [admin.id] and list(addrs) == [admin.id] and counts[admin.id] == (1, 1)


def test_the_installation_administrator_as_a_second_account_is_nobody_in_both(services, make_active_client):
    """Аккаунт администратора установки — второй у чужого профиля: основной у профиля
    другой, и ни прежняя форма, ни профиль (идентичность его не найдёт) не дают ему прав."""
    someone = make_active_client(name="S", tg_id=2004)
    _dev(services, someone.id, "s")
    _bind_telegram(services, someone.id, config.ADMIN_ID)
    assert services.admin_client() is None
    allowed, addrs, counts, _d = _same(services, [someone.id])
    assert allowed == [] and addrs == {} and counts[someone.id] == (0, 0)


def test_no_administrator_means_nobody_is_allowed_by_default(services, make_active_client):
    """Администратора ещё нет: профиль «никто» — доступ только по флагу разрешения."""
    plain = make_active_client(name="P", tg_id=2005)
    granted = make_active_client(name="G", tg_id=2006)
    services.db.update_client_fields(granted.id, routing_allowed=1)
    on = _dev(services, granted.id, "g")
    _dev(services, plain.id, "p")
    allowed, addrs, counts, devs = _same(services, [plain.id, granted.id])
    assert allowed == [granted.id] and list(addrs) == [granted.id]
    assert counts == {plain.id: (0, 0), granted.id: (1, 1)} and devs[granted.id] == [on]


# ── шаги порта Hooks — подмены прежнего слоя ─────────────────────────────────

@pytest.fixture()
def slot(services, make_active_client):
    admin = make_active_client(name="A", tg_id=config.ADMIN_ID, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    return services.db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)


# имя у прежнего слоя → (вызов шага модуля, что вернёт подмена)
HOOKS = {
    "_probe_slot": (lambda r, gw: r._probe_slot(gw, active=True), "ok-sentinel"),
    "_rt_standby_interval": (lambda r, gw: r._rt_standby_interval(), 4242),
    "_rt_window_size": (lambda r, gw: r._rt_window_size(), 77),
    "_rt_idle_probe_interval": (lambda r, gw: r._rt_idle_probe_interval(), 12.5),
    "reconcile_routing": (lambda r, gw: r.reconcile_routing(), None),
    "_routing_read_cache": (lambda r, gw: r._routing_read_cache("tun_domains"), ["sentinel.example.org"]),
    "routing_available": (lambda r, gw: r.routing_available(), "available-sentinel"),
    "routing_engaged": (lambda r, gw: r.routing_engaged(), "engaged-sentinel"),
    "routing_probe": (lambda r, gw: r.routing_probe(), "probe-sentinel"),
}


@pytest.mark.parametrize("name", sorted(HOOKS))
def test_a_patch_on_services_reaches_the_module_step(services, slot, monkeypatch, name):
    """Тела модуля зовут шаг методом модуля, а тот — прежним методом экземпляра: подмена
    на экземпляре видна телу."""
    call, sentinel = HOOKS[name]
    seen = []

    def patched(*a, **kw):
        seen.append((a, kw))
        return sentinel
    monkeypatch.setattr(services, name, patched)
    got = call(services.agent.routing, slot)
    assert seen, f"{name}: подмена на экземпляре не дошла до модуля"
    assert got == sentinel, f"{name}: модуль ответил не тем, что вернула подмена"
    if name == "_probe_slot":
        assert seen == [((slot,), {"active": True})], "форма вызова прежнего метода — прежняя"


@pytest.mark.parametrize("name", sorted(HOOKS))
def test_the_previous_method_without_a_patch_runs_the_body_once(services, slot, monkeypatch, name):
    """Без подмены прежний метод идёт в тело модуля, а не обратно в порт: счётчик входов
    в прежний метод — один на вызов модуля, без рекурсии."""
    call, _sentinel = HOOKS[name]
    original = getattr(services, name)
    entered = []

    def counted(*a, **kw):
        entered.append(1)
        if len(entered) > 3:
            raise AssertionError(f"{name}: прежний метод вызван снова изнутри себя")
        return original(*a, **kw)
    monkeypatch.setattr(services, name, counted)
    call(services.agent.routing, slot)
    assert len(entered) == 1, f"{name}: входов в прежний метод {len(entered)}"


# ── память процесса при второй сборке агента ─────────────────────────────────

def test_a_second_build_of_the_agent_keeps_the_window_and_the_probe_memory(services):
    """Агент на экземпляре может собраться не один раз (ленивая сборка из двух потоков) —
    окно замеров и память зондов одни."""
    first = services.agent.routing
    first._rt_window_push(1, False)
    first._rt_window_push(1, True)
    first.live.standby_last[2] = "down"
    services.__dict__.pop("agent")
    second = services.agent.routing
    assert second is not first, "агент не пересобрался — тест ничего не проверяет"
    assert second.live is first.live
    assert second._rt_window(1) == [False, True], "окно замеров начато заново"
    assert second.live.standby_last == {2: "down"}


# ── операции договора: отказы над прежним слоем ──────────────────────────────

def test_switch_over_the_real_port_refuses_a_missing_slot_and_a_busy_lock(services, slot, monkeypatch):
    """Кнопка переключения: слота нет — `no_slot`; замок держит автомат дольше, чем
    ждёт кнопка, — `busy`, трафик не тронут."""
    from awgbot.infra import routing as infra_routing
    with pytest.raises(ApiError) as e:
        services.agent.routing.switch(9)
    assert _why(e) == m.NO_SLOT
    pi2 = services.add_device(services.admin_client().id, "Pi2")
    services.db.gateway_add(pi2.device_id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)
    monkeypatch.setattr(services, "SWITCH_WAIT_S", 0.05)
    held, release = threading.Event(), threading.Event()

    def automaton():
        with infra_routing.switch_lock:
            held.set()
            release.wait(10)
    t = threading.Thread(target=automaton)
    t.start()
    try:
        assert held.wait(10)
        with pytest.raises(ApiError) as e:
            services.agent.routing.switch(2)
        assert _why(e) == m.BUSY
    finally:
        release.set()
        t.join(10)
    assert services.db.get_state(services._RT_ACTIVE_KEY) in (None, ""), "отказанное переключение записало активный"


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


def test_a_batch_of_switches_is_checked_whole_before_any_write(st):
    """Одно устройство пачки — шлюз или без разрешения: ни одно устройство пачки не
    переключено, сверки нет."""
    st.profile(7, allowed=1)
    st.profile(8)
    st.device(1, 7)
    st.device(2, 7)
    st.device(3, 100, is_gateway=True)
    st.device(4, 8)
    chains = len(st.w.calls_of("chain"))
    for bad, why in ((3, m.GATEWAY), (4, m.NOT_ALLOWED)):
        with pytest.raises(ApiError) as e:
            st.r.devices_put([m.DeviceSwitch(device=1, on=True), m.DeviceSwitch(device=2, on=True),
                              m.DeviceSwitch(device=bad, on=True)])
        assert _why(e) == why and e.value.data["device"] == bad
        assert [st.w.devs[d].routing_on for d in (1, 2, 3, 4)] == [0, 0, 0, 0], "часть пачки записана до отказа"
    assert len(st.w.calls_of("chain")) == chains


def test_switching_off_is_never_refused(st):
    """Выключить можно и шлюзу, и устройству владельца без разрешения: отказ только при
    включении."""
    st.profile(8)
    st.device(3, 100, is_gateway=True, routing_on=1)
    st.device(4, 8, routing_on=1)
    assert st.r.devices_put([m.DeviceSwitch(device=3, on=False), m.DeviceSwitch(device=4, on=False)]) == 2
    assert st.w.devs[3].routing_on == 0 and st.w.devs[4].routing_on == 0
    st.r.device_put(4, False)                            # повтор — без изменения и без отказа


def test_revoking_tells_the_owner_and_holders_and_an_unknown_profile_tells_nobody(st):
    st.profile(7, allowed=1, tg=70)
    st.profile(8, tg=80)
    st.device(1, 7, routing_on=1)
    st.device(2, 7, holder_client_id=8, holder_tg_id=80, routing_on=1)
    tells = st.r.profiles_put([7, 555], False)
    assert sorted((t.to, t.what, t.profile, t.devices) for t in tells) == [(7, "revoked", 7, 1), (8, "revoked", 7, 1)]
    assert st.w.clients[7].routing_allowed == 0
    assert 555 not in st.w.clients, "профиль, которого нет, не заведён выдачей"
    assert st.r.profiles_put([7], False) == [], "флаг уже такой — некому говорить"


def test_the_standby_standing_has_three_values(st):
    """Запасной без замеров — `unknown`, с провалами по порогу — `dead`, с хорошими — `alive`."""
    st.slot(1, preferred=1)
    st.slot(2)
    st.slot(3)
    st.slot(4)
    st.r.store.set_state(st.r._RT_ACTIVE_KEY, "1")
    need = st.r._rt_fail_need()
    for _ in range(need):
        st.r._rt_window_push(3, False)
    st.r._rt_window_push(4, True)
    standby = {s.slot: s.standing for s in st.r.state().standby}
    assert standby == {2: "unknown", 3: "dead", 4: "alive"}
