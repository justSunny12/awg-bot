"""
Доктор обязан не только находить отказ, но и указывать на нужный слой.

Ошибка адресации здесь дороже ложного срабатывания: человек идёт чинить не ту
машину. Так и вышло в бою — линк молчал три с половиной часа, а слой докладывал
«Линк поднят» зелёным, и внимание уезжало на шлюз.
"""
from __future__ import annotations

import types

import pytest

from awgbot.common import config
from awgbot.infra import routing
from awgbot.runtime import routing_doctor as doc

pytestmark = pytest.mark.unit


@pytest.fixture
def healthy(monkeypatch):
    """Все слои зелёные — чтобы тест менял ровно одну переменную."""
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    monkeypatch.setattr(routing.selfcheck, "self_check", lambda force=False: (True, "ок"))
    monkeypatch.setattr(routing.probes, "link_peer_address", lambda: "10.99.99.2")
    monkeypatch.setattr(routing.policy, "table_route", lambda: "default dev awglink")
    monkeypatch.setattr(routing.policy, "rule_present", lambda: True)
    monkeypatch.setattr(routing.policy, "mss_clamp_present", lambda: True)
    monkeypatch.setattr(routing.probes, "probe_gateway", lambda *a, **k: routing.PROBE_OK)
    monkeypatch.setattr(routing.probes, "last_probe_latency_ms", lambda: 40)
    monkeypatch.setattr(routing.policy, "hook_present", lambda: True)
    monkeypatch.setattr(routing.sets, "list_sets", lambda: [])


def _link_row(rows):
    return [r for r in rows if "Линк" in r[1]][0]


def test_fresh_handshake_is_green(healthy, monkeypatch):
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda: 42)
    assert _link_row(doc._probe_layers())[0] == doc._OK


def test_stale_handshake_is_a_failure_not_a_green_line(healthy, monkeypatch):
    """Хендшейк в три часа при пересогласовании раз в две минуты — мёртвый линк.

    Прежде слой красил зелёным всё, где хендшейк просто существует, и человек
    шёл чинить шлюз вместо стороны, которая молчит.
    """
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda: 12551)
    row = _link_row(doc._probe_layers())
    assert row[0] == doc._BAD, "протухший хендшейк обязан быть отказом"
    assert "шлюз" in row[2].lower(), "нужно назвать, где чинить"


def test_short_blip_does_not_redden_a_working_link(healthy, monkeypatch):
    """Порог с запасом: короткий провал связи не должен краснить исправный линк."""
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda: 200)
    assert _link_row(doc._probe_layers())[0] == doc._OK


def test_threshold_exceeds_wireguard_reject_time():
    """Порог обязан быть больше REJECT_AFTER_TIME, иначе ловил бы норму."""
    assert doc._STALE_HANDSHAKE > 180


# ── маршрут может существовать и вести не туда ───────────────────────────────

def _plumbing_facts(core_inproc, monkeypatch, route):
    """Факты обвязки у core: маршрут каждой подсети пользователей — `route`
    (как его напечатал бы `ip -j route show <подсеть>`), юнит резолвера есть."""
    from awgbot.infra.routing import backend
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    subnets = [s for s, _i in config.routing_client_subnets()]
    for s in subnets:
        core_inproc.route.subnet_routes[s] = [dict(route, dst=s)]
    core_inproc.facts.units = {f"{config.ROUTING_DNSMASQ_SERVICE}.service"}
    return backend.get().facts(None, subnets)


def test_route_pointing_away_from_awg_is_a_failure(monkeypatch, core_inproc):
    """Проверять наличие маршрута мало.

    Чужой via-маршрут перекрывал connected. Наружу всё уходило, ответы
    пользователям отправлялись в мёртвую сеть — а доктор был полностью зелёным, потому что маршрут
    «есть». Три часа разбора стоили ровно этой строки.
    """
    facts = _plumbing_facts(core_inproc, monkeypatch, {"gateway": "172.29.172.2", "dev": "amn0"})
    with pytest.raises(routing.RoutingUnavailable, match="мимо awg0") as ei:
        routing._check_static_plumbing(facts)
    assert "via 172.29.172.2 dev amn0" in str(ei.value), "в отказе не названо, куда ведёт маршрут"


def test_connected_route_through_awg_passes(monkeypatch, core_inproc):
    facts = _plumbing_facts(core_inproc, monkeypatch,
                            {"dev": "awg0", "protocol": "kernel", "scope": "link", "prefsrc": "10.8.1.1"})
    from awgbot.infra import nftguard
    monkeypatch.setattr(nftguard, "nat_covers", lambda subnet: True)   # NAT пользователей — таблица бота
    routing._check_static_plumbing(facts)          # не бросает


def test_no_route_to_the_users_is_a_failure(monkeypatch, core_inproc):
    """Явного маршрута подсети нет (есть только маршрут по умолчанию) — обратный
    трафик не дойдёт до пользователей."""
    from awgbot.infra.routing import backend
    monkeypatch.setattr(config, "GUEST", False)
    core_inproc.route.subnet_routes[config.ROUTING_CLIENT_SUBNET] = [{"dst": "default", "dev": "eth0"}]
    core_inproc.facts.units = {f"{config.ROUTING_DNSMASQ_SERVICE}.service"}
    facts = backend.get().facts(None, [s for s, _i in config.routing_client_subnets()])
    with pytest.raises(routing.RoutingUnavailable, match="нет маршрута до"):
        routing._check_static_plumbing(facts)


# ── рубильник и пересборка цепочки ходят под одним замком ────────────────────

def test_liveness_tick_toggles_marking_under_the_lock():
    """Тик и реконсиляция трогают одну цепочку.

    Без общего замка тик может включить маркировку в тот момент, когда
    _routing_apply ещё перекладывает наборы и цепочку. Пересобирается и то, по
    чему матчит правило, и список правил — увидеть это состояние наполовину
    значит метить не тем набором и не для тех профилей.
    """
    import inspect
    from awgbot.domain import services

    src = inspect.getsource(services.Services.routing_liveness_tick)
    call = src.index("routing.set_marking_enabled")
    lock = src.rindex("with routing.mutation_lock", 0, call)
    assert lock < call, "рубильник дёргается вне замка"


def test_probe_stays_outside_the_lock():
    """Зонд длится секунды (сеть).

    Держать на это время реконсиляцию значило бы менять один отказ на другой.
    """
    import inspect
    from awgbot.domain import services

    src = inspect.getsource(services.Services.routing_liveness_tick)
    probe = src.index("self.routing_probe()")
    lock = src.index("with routing.mutation_lock")
    assert probe < lock, "зонд не должен держать замок"


# ── замок не держат на время сети ────────────────────────────────────────────

def test_list_download_happens_outside_the_mutation_lock():
    """Источники с таймаутом по 15 с — заметное время под замком.

    Тик живости берёт тот же замок, чтобы дёрнуть рубильник маркировки, и
    работает раз в 30 с с max_instances=1. Держи скачивание под замком — и
    отвал шлюза во время обновления списков не гасился бы до конца загрузки,
    то есть тик, сделанный частым ради быстрой реакции, простаивал бы именно
    там, где реакция нужна.
    """
    import inspect
    from awgbot.domain import services

    src = inspect.getsource(services.Services.routing_update_lists)
    lock = src.rindex("with routing.mutation_lock")
    assert src.index("routing.fetch") < lock, "скачивание не должно держать замок"
    # запись результата — наоборот, под замком
    assert lock < src.index('_routing_write_cache("tun_domains"')


# ── кэш самопроверки: «не работает» обязан перепроверяться ────────────────────

@pytest.fixture()
def selfcheck_env(monkeypatch):
    """Управляемое окружение самопроверки: state.up — есть ли интерфейс линка.

    Считаем ЗАХОДЫ в проверку: суть теста в том, сколько раз вердикт сверяется
    с железом, а не какой он. Факты хоста — один вопрос исполнителю на заход
    (`facts`), он и считается.
    """
    from awgbot.infra.routing import backend
    from awgbot.core.route.model import Facts
    state = types.SimpleNamespace(up=True, calls=0)

    class _Executor:
        def facts(self, link, subnets):
            state.calls += 1
            return Facts(True, True, "Dnsmasq version 2.90", True, True, state.up, ())

    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    monkeypatch.setattr(routing.selfcheck, "_check_host_tools", lambda facts: None)
    monkeypatch.setattr(routing.selfcheck, "_check_static_plumbing", lambda facts: None)
    monkeypatch.setattr(backend, "get", lambda: _Executor())
    routing.invalidate_self_check()
    yield state
    routing.invalidate_self_check()


def test_negative_verdict_rechecks_itself(selfcheck_env, monkeypatch):
    """Окружение чинится СНАРУЖИ — обновлением ядра, перезапуском линка, правкой
    руками, — и бот обязан это заметить сам.

    Прежде кэш сбрасывался только там, где окружение менял сам бот, поэтому
    вердикт «интерфейса нет», вынесенный на минуту простоя, держался до
    перезапуска бота или до ближайшего обновления списков — до шести часов
    после того, как причина устранена. Всё это время маршрутизация выключена
    у ВСЕХ пользователей.
    """
    selfcheck_env.up = False
    assert routing.self_check()[0] is False
    was = selfcheck_env.calls

    routing.self_check()                       # в пределах TTL к железу не ходим
    assert selfcheck_env.calls == was

    selfcheck_env.up = True
    monkeypatch.setattr(routing.selfcheck, "_selfcheck_at",
                        routing._selfcheck_at - routing._SELFCHECK_BAD_TTL - 1)
    ok, why = routing.self_check()
    assert ok is True and why == "ок"
    assert selfcheck_env.calls > was, "вердикт не перепроверился с железом"


def test_positive_verdict_is_not_rechecked(selfcheck_env, monkeypatch):
    """«Ок» держим бессрочно: проверка ходит в подпроцессы, а available() зовут
    ещё и при отрисовке экранов. Ложное «ок» ловится зондом живости, ложное
    «не работает» не ловится ничем."""
    assert routing.self_check()[0] is True
    was = selfcheck_env.calls

    monkeypatch.setattr(routing.selfcheck, "_selfcheck_at",
                        routing._selfcheck_at - routing._SELFCHECK_BAD_TTL * 10)
    for _ in range(5):
        routing.self_check()
    assert selfcheck_env.calls == was, "положительный вердикт перепроверяется зря"


def test_force_still_bypasses_the_cache(selfcheck_env):
    """force=True остаётся способом спросить железо немедленно — на нём держится
    сброс после того, как бот сам поменял окружение."""
    assert routing.self_check()[0] is True
    was = selfcheck_env.calls
    selfcheck_env.up = False
    assert routing.self_check(force=True)[0] is False
    assert selfcheck_env.calls > was


def test_negative_verdict_backs_off_up_to_the_cap(selfcheck_env, monkeypatch):
    """Сломанная обвязка стоила 12–18 exec на каждый тик и каждый рендер:
    перепроверка раз в минуту. Теперь интервал растёт 60 → 120 → 240 → 300 с,
    а починка руками бота (invalidate) или «Доктор» (force) сбрасывают его."""
    selfcheck_env.up = False
    assert routing.self_check()[0] is False
    expected = [60, 120, 240, 300, 300]
    for i, ttl in enumerate(expected, start=1):
        assert routing._selfcheck_bad_streak == i
        was = selfcheck_env.calls
        monkeypatch.setattr(routing.selfcheck, "_selfcheck_at", routing._selfcheck_at - ttl + 5)
        routing.self_check()
        assert selfcheck_env.calls == was, f"перепроверили раньше бэкоффа {ttl} с"
        monkeypatch.setattr(routing.selfcheck, "_selfcheck_at", routing._selfcheck_at - 6)
        routing.self_check()
        assert selfcheck_env.calls > was, f"не перепроверили по истечении {ttl} с"
    # починили снаружи, дождались потолка — «ок», стрик обнулён
    selfcheck_env.up = True
    monkeypatch.setattr(routing.selfcheck, "_selfcheck_at", routing._selfcheck_at - 301)
    assert routing.self_check()[0] is True and routing._selfcheck_bad_streak == 0
    # снова сломалось — отсчёт с минуты, а invalidate обнуляет стрик
    selfcheck_env.up = False
    monkeypatch.setattr(routing.selfcheck, "_selfcheck_at", 0.0)
    routing.invalidate_self_check()
    assert routing.self_check()[0] is False and routing._selfcheck_bad_streak == 1
    routing.invalidate_self_check()
    assert routing._selfcheck_bad_streak == 0
