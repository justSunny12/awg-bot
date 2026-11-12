"""Пиры-зонды кворума на интерфейсе пользователей: сверка пиров и опрос трафика.

Выпуск с кворумом кладёт на `awg0` служебные пиры-зонды голосующих
(169.254.88.0/24) и второй `Address` из того же блока. Откат на выпуск без
кворума оставляет их в конфиге и в ядре. Цена ошибки: сверка, не знающая
блока, заводит каждый зонд в карантин служебного профиля и шлёт
«🚨 Чужой пир в конфиге сервера» со звуком после каждого отката; опрос,
не знающий блока, показывает «📶 Онлайн» больше на число голосующих. И
наоборот — правило, задевшее настоящих пиров, прячет чужой доступ.

Реальная временная БД; конфиг и дамп — текстом в том виде, как их пишет и
отдаёт сервер, через тот же разбор, что в работе: конфиг лежит файлом на
подставном хосте core и читается им (`tests/corekit.py`), бот сам конфиг не
читает — каждый тест это проверяет.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.infra import awg
from awgbot.util import timeutil
from tests import eventto
from tests.corekit import watch_conf_reads, wg_form_keys, wgkey

pytestmark = pytest.mark.integration

# ключи — заглушки по форме WireGuard: пира с ключом не по форме core не отдаёт
PROBES = [(wgkey("P4"), "169.254.88.4"), (wgkey("P5"), "169.254.88.5"),
          (wgkey("P6"), "169.254.88.6")]
PROBE_KEYS = {pub for pub, _ in PROBES}
STRANGER = wgkey("S")
MIXED = wgkey("M")

_awg_host = None                 # интерфейсы AWG подставного хоста core текущего теста
_put: set = set()                # интерфейсы, чей конфиг тест положил


@pytest.fixture(autouse=True)
def _live(core_inproc, fake_awg, monkeypatch):
    """Конфиги — файлами хоста core; ключи устройств — по форме; бот сам ни
    одного конфига интерфейса не читает."""
    global _awg_host
    _awg_host = core_inproc.awg()
    _put.clear()
    wg_form_keys(monkeypatch, fake_awg)
    reads = watch_conf_reads(monkeypatch)
    served: set = set()
    real = core_inproc.call

    def call(method, params=None, **kw):
        out = real(method, params, **kw)
        if method in ("iface.conf_peers", "iface.addrs"):
            served.add(params["iface"])
        return out
    monkeypatch.setattr(core_inproc, "call", call)
    yield
    _awg_host = None
    assert reads == [], f"бот сам прочитал конфиг интерфейса: {reads}"
    # контроль подмены: положенный конфиг core отдал сверке или опросу — иначе
    # «тревоги нет» и «пропаж нет» были бы зелёными и без конфига
    assert _put <= served, f"конфиг положен, но не прочитан: {sorted(_put - served)}"


def _conf_42(users, *, extra=(), comma=False):
    """awg0.conf как его пишет выпуск с кворумом: пользователи, второй адрес
    интерфейса из блока зондов и пиры-зонды .4 .5 .6 (с PSK и keepalive, как
    служебные пиры)."""
    addr = ("Address = 10.8.1.1/24, 169.254.88.1/26" if comma
            else "Address = 10.8.1.1/24\nAddress = 169.254.88.1/26")
    header = f"[Interface]\nPrivateKey = DUMMY\n{addr}\nListenPort = 43125\nJc = 4"
    blocks = [f"[Peer]\nPublicKey = {pub}\nPresharedKey = DUMMY\nAllowedIPs = {ip}/32"
              for pub, ip in list(users) + list(extra)]
    blocks += [f"[Peer]\n# зонд кворума\nPublicKey = {pub}\nPresharedKey = DUMMY\n"
               f"AllowedIPs = {ip}/32\nPersistentKeepalive = 25" for pub, ip in PROBES]
    return header + "\n\n" + "\n\n".join(blocks) + "\n"


def _set_conf(monkeypatch, text, iface="awg0"):
    _awg_host.put(iface, text)
    _put.add(iface)


def _sweep(services) -> list:
    """События сверки пиров (сама сверка уведомлений не возвращает)."""
    def step() -> None:
        assert services.reconcile_peers() == []
    return eventto.fresh(services, step)


def _users(services, make_active_client, n=2, tg_id=7100):
    client = make_active_client(tg_id=tg_id, device_limit=5)
    ids = [services.add_device(client.id, f"d{i}").device_id for i in range(n)]
    return client, [services.db.get_device(i) for i in ids]


# ── сверка пиров ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("comma", [False, True], ids=["two_address_lines", "address_with_comma"])
def test_probe_peers_are_not_quarantined_and_raise_no_alarm(services, fake_awg, make_active_client,
                                                            monkeypatch, comma):
    services.ensure_admin_client()
    _client, devs = _users(services, make_active_client)
    _set_conf(monkeypatch, _conf_42([(d.public_key, d.address) for d in devs], comma=comma))
    before = {d.public_key for d in services.db.list_all_devices()}

    for sweep in range(3):                                 # и повтор ничего не меняет
        notes = _sweep(services)
        assert notes == [], f"сверка {sweep + 1}: события на зонды: {[n.name for n in notes]}"

    after = {d.public_key for d in services.db.list_all_devices()}
    assert not after & PROBE_KEYS, "пир-зонд заведён в базу (карантин)"
    assert after == before, f"состав устройств изменился: +{after - before} −{before - after}"
    sid = services.db.get_service_client_id()
    assert services.db.count_devices(sid) == 0, "в служебном профиле появились карантинные записи"
    assert not fake_awg.blocked & {ip for _, ip in PROBES}, "на адрес зонда наложен DROP"


def test_device_missing_count_does_not_grow_next_to_probes(services, fake_awg, make_active_client,
                                                           monkeypatch):
    """Зонды не должны сбить сопоставление: устройства, которые в конфиге
    есть, не копят пропажи и через порог не удаляются молча."""
    _client, devs = _users(services, make_active_client, n=3, tg_id=7101)
    _set_conf(monkeypatch, _conf_42([(d.public_key, d.address) for d in devs]))
    for _ in range(config.MISSING_SWEEPS_THRESHOLD + 1):
        services.reconcile_peers()
    for d in devs:
        fresh = services.db.get_device(d.id)
        assert fresh is not None, f"устройство {d.name} удалено сверкой"
        assert fresh.missing_count == 0, f"устройство {d.name}: missing_count={fresh.missing_count}"


def test_a_device_gone_from_the_conf_is_still_counted_missing_next_to_probes(
        services, fake_awg, make_active_client, monkeypatch):
    """Контроль обратной стороны: зонды в конфиге не маскируют пропажу
    настоящего устройства."""
    _client, devs = _users(services, make_active_client, n=2, tg_id=7102)
    kept, gone = devs
    _set_conf(monkeypatch, _conf_42([(kept.public_key, kept.address)]))
    services.reconcile_peers()
    assert services.db.get_device(gone.id).missing_count == 1, "пропажа устройства рядом с зондами не замечена"
    assert services.db.get_device(kept.id).missing_count == 0


def test_a_stranger_outside_the_block_still_raises_the_alarm_once(services, fake_awg, make_active_client,
                                                                  monkeypatch):
    """Рельс не должен стать лазейкой: чужой пир вне блока зондов — карантин и
    тревога со звуком, ровно одна на пир; зонды рядом в тревогу не попадают."""
    services.ensure_admin_client()
    _client, devs = _users(services, make_active_client, n=1, tg_id=7103)
    stranger = (STRANGER, "10.8.1.77")
    _set_conf(monkeypatch, _conf_42([(d.public_key, d.address) for d in devs], extra=[stranger]))

    notes = [n for n in _sweep(services) if n.role == "admin"]
    assert len(notes) == 1, f"ожидалась одна тревога, пришло: {[(n.name, n.fields) for n in notes]}"
    assert notes[0].fields == {"address": "10.8.1.77"} and notes[0].urgency == "critical"
    q = next(d for d in services.db.list_all_devices() if d.public_key == stranger[0])
    assert q.client_id == services.db.get_service_client_id(), "чужой пир не в карантине"

    assert _sweep(services) == [], "тревога о том же пире повторилась на второй сверке"


# ── опрос трафика ────────────────────────────────────────────────────────────

def _dump(rows):
    """Текст `awg show awg0 dump`: строка интерфейса и пиры в полном формате."""
    lines = ["DUMMY-priv\tDUMMY-pub\t43125\toff"]
    for pub, ip, hs, rx, tx in rows:
        lines.append(f"{pub}\t(none)\t198.51.100.9:5000\t{ip}/32\t{hs}\t{rx}\t{tx}\t25")
    return "\n".join(lines) + "\n"


def _set_dump(monkeypatch, rows):
    text = _dump(rows)
    monkeypatch.setattr(awg, "show_dump", lambda iface=None: awg.parse_dump(text), raising=False)


def test_online_count_does_not_include_probes_with_a_fresh_handshake(services, fake_awg, make_active_client,
                                                                     monkeypatch):
    _client, devs = _users(services, make_active_client, n=2, tg_id=7110)
    on, off = devs
    now = int(timeutil.now().timestamp())
    _set_dump(monkeypatch, [(on.public_key, on.address, now - 10, 100, 50),
                            (off.public_key, off.address, 0, 0, 0)]
              + [(pub, ip, now - 5, 999, 999) for pub, ip in PROBES])
    services.poll_traffic()
    assert services.db.get_state("online_count") == "1", \
        f"онлайн посчитал зонды: {services.db.get_state('online_count')}"


def test_only_probes_online_gives_zero(services, fake_awg, make_active_client, monkeypatch):
    """Ни одного устройства на связи, а зонды живы — в панели «0», а не число
    голосующих."""
    _users(services, make_active_client, n=1, tg_id=7111)
    services.db.set_state("online_count", "5")             # прежняя цифра должна смениться
    now = int(timeutil.now().timestamp())
    _set_dump(monkeypatch, [(pub, ip, now - 5, 1, 1) for pub, ip in PROBES])
    services.poll_traffic()
    assert services.db.get_state("online_count") == "0"


def test_device_counters_are_untouched_by_probes(services, fake_awg, make_active_client, monkeypatch):
    """Трафик и рукопожатия устройств считаются как без зондов; зонды не
    оставляют в базе ни устройств, ни опорных выборок."""
    _client, devs = _users(services, make_active_client, n=2, tg_id=7112)
    a, b = devs
    now = int(timeutil.now().timestamp())
    devices_before = {d.id for d in services.db.list_all_devices()}

    _set_dump(monkeypatch, [(a.public_key, a.address, now - 30, 100, 50),
                            (b.public_key, b.address, 0, 0, 0)]
              + [(pub, ip, now - 5, 10_000, 20_000) for pub, ip in PROBES])
    services.poll_traffic()
    _set_dump(monkeypatch, [(a.public_key, a.address, now - 20, 130, 70),
                            (b.public_key, b.address, 0, 0, 0)]
              + [(pub, ip, now - 3, 90_000, 80_000) for pub, ip in PROBES])
    services.poll_traffic()

    fa, fb = services.db.get_device(a.id), services.db.get_device(b.id)
    assert (fa.traffic_rx_month, fa.traffic_tx_month) == (30, 20), "трафик устройства сбит зондами"
    assert (fb.traffic_rx_month, fb.traffic_tx_month) == (0, 0)
    assert fa.last_handshake == now - 20 and not fb.last_handshake
    assert {d.id for d in services.db.list_all_devices()} == devices_before, "опрос завёл записи на зонды"
    assert set(services.db.get_samples_all()) <= devices_before


# ── пир блока с чем-то ещё — чужой ───────────────────────────────────────────

@pytest.mark.parametrize("allowed", [
    "AllowedIPs = 169.254.88.9/32, 10.8.1.77/32",
    "AllowedIPs = 169.254.88.9/32\nAllowedIPs = 10.8.1.77/32",
    "AllowedIPs = 169.254.88.9/32,0.0.0.0/0",
    "AllowedIPs = 169.254.88.9/32\nAllowedIPs = 0.0.0.0/0",
    "AllowedIPs = 169.254.88.9/0",                    # адрес блока, а маршрут — весь интернет
], ids=["comma_user", "lines_user", "comma_default", "lines_default", "block_ip_wide_prefix"])
def test_a_block_peer_that_also_routes_something_else_is_a_stranger_with_one_alarm(
        services, fake_awg, make_active_client, monkeypatch, allowed):
    """Адрес из блока зондов не должен быть пропуском: пир, которому кроме
    адреса блока выдан адрес пользователей или весь интернет, — чужой доступ.
    Сверка заводит его в карантин и шлёт тревогу со звуком — ровно одну;
    настоящие зонды рядом в тревогу не попадают."""
    services.ensure_admin_client()
    _client, devs = _users(services, make_active_client, n=1, tg_id=7104)
    conf = _conf_42([(d.public_key, d.address) for d in devs])
    conf += f"\n[Peer]\nPublicKey = {MIXED}\nPresharedKey = DUMMY\n{allowed}\n"
    _set_conf(monkeypatch, conf)

    notes = [n for n in _sweep(services) if n.role == "admin"]
    assert len(notes) == 1, f"ожидалась одна тревога на пир «блок + ещё», пришло: {[n.fields for n in notes]}"
    assert notes[0].urgency == "critical"
    q = [d for d in services.db.list_all_devices() if d.public_key == MIXED]
    assert q and q[0].client_id == services.db.get_service_client_id(), "пир «блок + ещё» не в карантине"
    assert not {d.public_key for d in services.db.list_all_devices()} & PROBE_KEYS, "настоящий зонд в карантине"
    assert _sweep(services) == [], "тревога о том же пире повторилась на второй сверке"


# ── подсеть пользователей в блоке: правило зондов выключено ─────────────────

def _users_in_block(services, make_active_client, tg_id, n=3):
    """Устройства с адресами 169.254.88.2… — как у сервера, чья подсеть
    пользователей пересекает блок зондов."""
    client = make_active_client(tg_id=tg_id, device_limit=5)
    ids = [services.db.create_device(client.id, f"b{i}", wgkey(f"U{tg_id}{i}"), "DUMMY", f"169.254.88.{i + 2}",
                                     private_key="DUMMY") for i in range(n)]
    return [services.db.get_device(i) for i in ids]


@pytest.mark.parametrize("address", [
    "Address = 169.254.88.1/24",
    "Address = 169.254.88.1/24 # пользователи",
    "Address = 169.254.0.1/16",
    "Address = 169.254.88.1/26\nAddress = 169.254.0.1/16",
], ids=["block_only", "block_only_commented", "wider_net", "block_line_and_wider_net"])
def test_devices_of_a_users_subnet_inside_the_block_never_go_missing(services, fake_awg, make_active_client,
                                                                     monkeypatch, address):
    """Подсеть пользователей 169.254.88.x — экзотика, но законная. Прими сверка
    её устройства за зонды — каждое копит пропажи и через порог сверок
    удаляется молча, вместе с доступом людей."""
    services.ensure_admin_client()
    devs = _users_in_block(services, make_active_client, tg_id=7120)
    header = f"[Interface]\nPrivateKey = DUMMY\n{address}\nListenPort = 43125\nJc = 4"
    peers = [f"[Peer]\nPublicKey = {d.public_key}\nPresharedKey = DUMMY\nAllowedIPs = {d.address}/32" for d in devs]
    _set_conf(monkeypatch, header + "\n\n" + "\n\n".join(peers) + "\n")

    for sweep in range(config.MISSING_SWEEPS_THRESHOLD + 1):
        notes = _sweep(services)
        assert notes == [], f"сверка {sweep + 1}: {[(n.name, n.fields) for n in notes]}"
    for d in devs:
        fresh = services.db.get_device(d.id)
        assert fresh is not None, f"устройство {d.address} удалено сверкой как «пропавшее»"
        assert fresh.missing_count == 0, f"устройство {d.address}: missing_count={fresh.missing_count}"


def test_online_counts_devices_of_a_users_subnet_inside_the_block(services, fake_awg, make_active_client,
                                                                  monkeypatch):
    """Подсеть пользователей в блоке — устройства 169.254.88.x на связи считаются
    в «📶 Онлайн», а не выпадают как зонды. Подсеть опрос берёт оттуда же, откуда
    сверка, — из строк Address конфига интерфейса (один источник), а не из
    `routing.client_subnet`: с разными источниками сверка считала бы пиры
    устройствами, а опрос — зондами."""
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "", raising=False)
    devs = _users_in_block(services, make_active_client, tg_id=7121)
    header = "[Interface]\nPrivateKey = DUMMY\nAddress = 169.254.88.1/24\nListenPort = 43125\n"
    _set_conf(monkeypatch, header + "".join(f"\n[Peer]\nPublicKey = {d.public_key}\nAllowedIPs = {d.address}/32\n"
                                         for d in devs))
    now = int(timeutil.now().timestamp())
    _set_dump(monkeypatch, [(d.public_key, d.address, now - 10, 1, 1) for d in devs])
    services.poll_traffic()
    assert services.db.get_state("online_count") == "3", \
        f"устройства подсети 169.254.88.0/24 не в онлайне: {services.db.get_state('online_count')}"


def test_the_setting_alone_does_not_switch_the_probe_rule_for_the_online_count(services, fake_awg,
                                                                                 make_active_client, monkeypatch):
    """`routing.client_subnet` в блоке, а Address интерфейса — обычная подсеть:
    источник один (Address), зонды остаются зондами."""
    monkeypatch.setattr(config, "ROUTING_CLIENT_SUBNET", "169.254.88.0/24")
    _users(services, make_active_client, n=1, tg_id=7123)
    _set_conf(monkeypatch, _conf_42([]))
    now = int(timeutil.now().timestamp())
    _set_dump(monkeypatch, [(pub, ip, now - 5, 1, 1) for pub, ip in PROBES])
    services.poll_traffic()
    assert services.db.get_state("online_count") == "0", services.db.get_state("online_count")


def test_an_unreadable_conf_keeps_the_probe_rule_on_for_the_online_count(services, fake_awg, make_active_client,
                                                                          monkeypatch):
    """Конфиг не прочитан — подсети не известны, правило действует: адрес блока
    без подсети пользователей в нём — не устройство."""
    _users(services, make_active_client, n=1, tg_id=7124)

    # конфига awg0 на хосте нет — core отказывает
    now = int(timeutil.now().timestamp())
    _set_dump(monkeypatch, [(pub, ip, now - 5, 1, 1) for pub, ip in PROBES])
    services.poll_traffic()
    assert services.db.get_state("online_count") == "0"


def test_a_skipped_probe_peer_is_logged_once_per_key(services, fake_awg, make_active_client, monkeypatch, caplog):
    """В 4.1.0 законных зондов нет: пир в блоке — ручная правка, и след ему
    нужен, но одной строкой на ключ, а не на каждую сверку."""
    import logging
    services.ensure_admin_client()
    _client, devs = _users(services, make_active_client, tg_id=7125)
    _set_conf(monkeypatch, _conf_42([(d.public_key, d.address) for d in devs]))
    caplog.set_level(logging.INFO)
    for _ in range(3):
        assert _sweep(services) == []
    lines = [r.getMessage() for r in caplog.records if "в блоке зондов кворума — не устройство, пропущен" in r.getMessage()]
    assert len(lines) == len(PROBES), lines
    for pub, ip in PROBES:
        assert any(pub[:8] in ln and ip in ln for ln in lines), (pub, lines)
    assert not any(d.public_key[:8] in ln for d in devs for ln in lines), "устройство названо зондом"


def test_online_counts_a_block_peer_that_also_has_another_address(services, fake_awg, make_active_client,
                                                                  monkeypatch):
    """Пир «адрес блока + адрес пользователей» — не зонд: на связи он — в
    онлайне (как и любой чужой пир), настоящие зонды — нет."""
    _users(services, make_active_client, n=1, tg_id=7122)
    now = int(timeutil.now().timestamp())
    text = _dump([(pub, ip, now - 5, 1, 1) for pub, ip in PROBES])
    text += f"{MIXED}\t(none)\t198.51.100.9:5000\t169.254.88.9/32,10.8.1.77/32\t{now - 5}\t1\t1\t25\n"
    monkeypatch.setattr(awg, "show_dump", lambda iface=None: awg.parse_dump(text), raising=False)
    services.poll_traffic()
    assert services.db.get_state("online_count") == "1", \
        f"онлайн: {services.db.get_state('online_count')} (ожидался один пир «блок + ещё»)"


# ── окно переезда: два интерфейса, правило — у каждого своё ─────────────────

def _two_ifaces(monkeypatch, confs: dict, dumps: dict):
    """Переезд профилей: опрос обходит awg0 и awg1. Конфиг и дамп — свои у
    каждого интерфейса (конфиг None — не читается)."""
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "awg1")
    for name, text in confs.items():
        if text is not None:
            _set_conf(monkeypatch, text, name)

    def show_dump(iface=None):
        return awg.parse_dump(_dump(dumps[awg.iface_of(iface)]))
    monkeypatch.setattr(awg, "show_dump", show_dump, raising=False)


def _block_users_conf(devs) -> str:
    return ("[Interface]\nPrivateKey = DUMMY\nAddress = 169.254.88.1/24\nListenPort = 43126\n"
            + "".join(f"\n[Peer]\nPublicKey = {d.public_key}\nAllowedIPs = {d.address}/32\n" for d in devs))


def test_in_the_migration_window_the_probe_rule_is_per_interface_not_global(services, fake_awg,
                                                                             make_active_client, monkeypatch):
    """Окно переезда: на awg0 обычная подсеть и живые зонды, на awg1 подсеть
    пользователей внутри блока 169.254.88.0/24. Правило, посчитанное на все
    интерфейсы сразу, ошиблось бы в одну из сторон: выключенное глобально —
    «📶 Онлайн» больше на число голосующих; включённое глобально — устройства
    awg1 выпадают из онлайна как зонды."""
    _client, devs = _users(services, make_active_client, n=1, tg_id=7130)
    block_devs = _users_in_block(services, make_active_client, tg_id=7131, n=2)
    now = int(timeutil.now().timestamp())
    _two_ifaces(monkeypatch,
                confs={"awg0": _conf_42([(d.public_key, d.address) for d in devs]),
                       "awg1": _block_users_conf(block_devs)},
                dumps={"awg0": [(d.public_key, d.address, now - 10, 1, 1) for d in devs]
                       + [(pub, ip, now - 5, 1, 1) for pub, ip in PROBES],
                       "awg1": [(d.public_key, d.address, now - 10, 1, 1) for d in block_devs]})
    services.poll_traffic()
    assert services.db.get_state("online_count") == "3", (
        f"онлайн {services.db.get_state('online_count')}: ждали 1 устройство awg0 + 2 устройства awg1 "
        "из подсети в блоке, без 3 зондов awg0")


def test_an_unreadable_conf_of_one_interface_does_not_switch_the_rule_of_the_other(services, fake_awg,
                                                                                    make_active_client, monkeypatch):
    """Конфиг awg1 не прочитан — правило действует только на awg1; awg0 с
    подсетью в блоке своё правило выключает сам, и его устройства — в онлайне."""
    block_devs = _users_in_block(services, make_active_client, tg_id=7132, n=2)
    now = int(timeutil.now().timestamp())
    _two_ifaces(monkeypatch,
                confs={"awg0": _block_users_conf(block_devs), "awg1": None},
                dumps={"awg0": [(d.public_key, d.address, now - 10, 1, 1) for d in block_devs],
                       "awg1": [(pub, ip, now - 5, 1, 1) for pub, ip in PROBES]})
    services.poll_traffic()
    assert services.db.get_state("online_count") == "2", (
        f"онлайн {services.db.get_state('online_count')}: ждали 2 устройства awg0, зонды awg1 без конфига — не в счёт")
