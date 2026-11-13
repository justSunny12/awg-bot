"""
«SMB в туннеле» на сервере AWG: какой DNS получают конфиги устройств,
файл записей резолвера админа из SMB всех слотов, тумблер и его отказы,
монитор резолвера админа, старт бота и приём `svc` каналом.

БД настоящая, awg-слой фейковый; скрипт резолвера админа подменён
`_AdminDns` — он ведёт «конфиг» (по нему бот решает, поставлен ли резолвер);
файл записей пишет core в том же процессе (`core_inproc`) над подставным
хостом — что встало, видно по файлу хоста.

Цена ошибки: адрес резолвера админа в конфиге пользователя — пользователь без DNS (его
:53 закрыт файерволом); у шлюзового устройства — DNS всей локальной сети за
шлюзом идёт в резолвер, которому шлюз не админ; записи замолчавшего слота —
Finder ведёт на сервер, до которого маршрута нет; записи в core на каждом
такте — рестарт экземпляра и сброшенный кэш у админа раз в минуту.
"""
from __future__ import annotations

import datetime

import pytest

from awgbot.common import config, settings
from awgbot.core.dns.records import ADMIN_CONF, RECORDS
from awgbot.core.os.host import Done
from awgbot.domain import gwservices
from awgbot.domain.services import ServiceError
from awgbot.infra import admindns, resolver
from awgbot.util import timeutil
from tests.corekit import File
from awgbot.proto import events as ev
from tests import eventkit, eventto
from awgbot.domain.services.gwchannel.common import chan

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID
ADDR = "10.255.53.53"
LAN1, LAN2 = "192.168.1.0/24", "192.168.68.0/24"
NAS = {"t": "_smb._tcp", "n": "NASPi5", "h": "naspi5", "p": 445, "a": "192.168.1.10"}
NAS2 = {"t": "_smb._tcp", "n": "Backup", "h": "backup", "p": 445, "a": "192.168.68.20"}
SPLIT = "10.8.1.0/24"


class _AdminDns:
    """Резолвер админа на подставном хосте. Скрипт (install, status) —
    подмена `admindns.run`: install пишет конфиг бота (по нему бот решает,
    поставлен ли резолвер) и конфиг экземпляра на хосте core. Файл записей
    пишет core (`core_inproc` — настоящий модуль над подставным хостом):
    `records` — что лежит в файле записей хоста, `puts()` — сколько раз бот
    отдал записи core, `restarts()` — сколько раз core перезапускал
    экземпляр. `fail` — что откажет: `install` — скрипт, `records` — проверка
    конфига экземпляра резолвером у core."""

    def __init__(self, monkeypatch, tmp_path, core, installed=True):
        self.core = core
        self.conf = tmp_path / "admin-dns.conf"
        self.calls: list[tuple[str, str]] = []
        self._fail = ""
        self.alive = True
        monkeypatch.setattr(admindns, "CONF_PATH", self.conf)
        monkeypatch.setattr(admindns, "run", self._run)
        monkeypatch.setattr(admindns, "probe", lambda timeout=2.0: self.alive)
        monkeypatch.setattr(admindns, "service_active", lambda: self.alive)
        # свой резолвер пользователей стоит (по умолчанию); тест может убрать
        monkeypatch.setattr(resolver, "installed", lambda: True)
        monkeypatch.setattr(resolver, "listen_addrs", lambda path=None: ["10.8.1.1"])
        if installed:
            self._install("10.8.1.1")

    def _install(self, upstream):
        self.conf.write_text(f"listen-address={ADDR}\nserver={upstream}\n", encoding="utf-8")
        self.core.host.files[ADMIN_CONF] = File(self.conf.read_bytes(), 0o644)

    def _run(self, mode, arg=""):
        assert mode != "records", "файл записей пишет core, а не скрипт"
        self.calls.append((mode, arg))
        if self._fail == mode:
            raise admindns.AdminDnsError("подставной отказ")
        if mode == "install":
            self._install(arg)
        return ""

    @property
    def fail(self):
        return self._fail

    @fail.setter
    def fail(self, mode):
        self._fail = mode
        self.core.host.on(("dnsmasq", "--test"), Done(1, "", "dnsmasq: bad option at line 3")
                          if mode == "records" else Done(0, "dnsmasq: syntax check OK.", ""))

    @property
    def records(self) -> str | None:
        f = self.core.host.files.get(RECORDS)
        return None if f is None else f.data.decode()

    def puts(self) -> int:
        return self.core.calls.count("dns.records_put")

    def restarts(self) -> int:
        return self.core.host.commands().count(("systemctl", "restart", "awgbot-admin-dns"))

    def modes(self) -> list[str]:
        return [m for m, _ in self.calls]


@pytest.fixture()
def adm(monkeypatch, tmp_path, core_inproc):
    return _AdminDns(monkeypatch, tmp_path, core_inproc)


@pytest.fixture()
def toggle(monkeypatch):
    """Тумблер «SMB в туннеле» — словарь; прочие настройки — настоящие."""
    store = {"on": False}
    real_get, real_set = settings.get, settings.set_value

    def get(k, d=None):
        return store["on"] if k == "app.routing.smb_tunnel" else real_get(k, d)

    def set_value(k, v):
        if k == "app.routing.smb_tunnel":
            store["on"] = v
            return [k]
        return real_set(k, v)
    monkeypatch.setattr(settings, "get", get)
    monkeypatch.setattr(settings, "set_value", set_value)
    return store


@pytest.fixture()
def host(monkeypatch):
    monkeypatch.setattr(config, "SUBNET_PREFIX", "10.8.1")
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "")


@pytest.fixture()
def two_slots(services, make_active_client, host):
    """Админ с двумя шлюзами: у NASPi сеть 192.168.1.0/24, у Pi2 — 192.168.68.0/24."""
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    pi2 = services.add_device(admin.id, "Pi2")
    services.db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    services.db.gateway_add(pi2.device_id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)
    services.agent.mark.set_lan_subnets(1, LAN1)
    services.agent.mark.set_lan_subnets(2, LAN2)
    return admin


def _seen(services, slot: int, hours: float) -> None:
    at = timeutil.now() - datetime.timedelta(hours=hours)
    services.db.set_state(services._gwlink_key(services._GWLINK_SEEN_KEY, slot), timeutil.to_iso(at))


def _lines(conf: str, key: str) -> list[str]:
    return [ln.split("=", 1)[1].strip() for ln in conf.splitlines() if ln.startswith(f"{key} =")]


# ── конфиги устройств ────────────────────────────────────────────────────────

def test_a_new_admin_device_gets_the_admin_resolver_and_the_space(services, make_active_client, adm, host,
                                                                   monkeypatch):
    """Раздельный туннель: DNS — резолвер админа в оба поля, в AllowedIPs —
    пространство адресов в туннеле (10.240.0.0/12): оно ведёт в туннель и
    адреса сетей шлюзов, и резолвер админа (он в служебной /16 пространства) —
    отдельный /32 не нужен. Тумблер выключен — всё равно: конфиг, выданный до
    включения, увидит имена сразу после него."""
    monkeypatch.setattr(config, "CLIENT_ALLOWED_IPS", SPLIT)
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    created = services.add_device(admin.id, "MacBook")
    for conf in (created.conf, services.generate_config(created.device_id)["conf"]):
        assert _lines(conf, "DNS") == [f"{ADDR}, {ADDR}"], conf
        assert _lines(conf, "AllowedIPs") == [f"{SPLIT}, 10.240.0.0/12"], conf


def test_a_broken_space_leaves_the_admin_device_only_the_resolver_32(services, make_active_client, adm, host,
                                                                       monkeypatch):
    """Адреса в туннеле выключены неисправным пространством — строки
    пространства в конфиге нет, резолверу админа — свой /32."""
    monkeypatch.setattr(config, "CLIENT_ALLOWED_IPS", SPLIT)
    monkeypatch.setattr(config, "ROUTING_LAN_SPACE", "10.0.0.0/12")
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    created = services.add_device(admin.id, "MacBook")
    assert _lines(created.conf, "AllowedIPs") == [f"{SPLIT}, {ADDR}/32"], created.conf


def test_a_client_device_keeps_the_common_dns(services, make_active_client, adm, host, monkeypatch):
    """:53 резолвера админа пользователям закрыт файерволом — с его адресом в конфиге
    пользователь остался бы без DNS."""
    monkeypatch.setattr(config, "CLIENT_ALLOWED_IPS", SPLIT)
    make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    client = make_active_client(name="Ксюша", tg_id=2001)
    created = services.add_device(client.id, "Телефон")
    for conf in (created.conf, services.generate_config(created.device_id)["conf"]):
        assert ADDR not in conf, conf
        assert _lines(conf, "AllowedIPs") == [SPLIT]


def test_the_gateway_device_of_the_admin_keeps_the_common_dns(services, two_slots, adm, monkeypatch):
    """DNS шлюзового устройства — апстрим dnsmasq шлюза для всей его локальной
    сети: шлюз не в наборе admin4 по смыслу, и имена SMB ему ни к чему."""
    monkeypatch.setattr(config, "CLIENT_ALLOWED_IPS", SPLIT)
    gw = services.db.gateway(1)
    conf = services.generate_config(gw.device_id, for_bundle=True)["conf"]
    assert ADDR not in conf, "шлюзовому устройству — резолвер администратора"
    assert _lines(conf, "AllowedIPs") == [SPLIT]


def test_without_the_admin_resolver_the_admin_device_still_gets_the_space(services, make_active_client, host,
                                                                  monkeypatch, tmp_path, core_inproc):
    """Резолвер пользователей не свой — резолвера админа нет:
    DNS прежний, а строка пространства адресов в туннеле от резолвера не
    зависит — она есть."""
    _AdminDns(monkeypatch, tmp_path, core_inproc, installed=False)
    monkeypatch.setattr(config, "CLIENT_ALLOWED_IPS", SPLIT)
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    created = services.add_device(admin.id, "MacBook")
    assert ADDR not in created.conf and _lines(created.conf, "AllowedIPs") == [f"{SPLIT}, 10.240.0.0/12"]


# ── файл записей ─────────────────────────────────────────────────────────────

def test_records_of_both_slots_reach_the_admin_resolver_through_the_line_whitelist(services, two_slots,
                                                                                   adm, toggle):
    """Тумблер включён — записи SMB обеих сетей под awg.internal в адресах в
    туннеле (слот 1 — 10.240.x.x, слот 2 — 10.241.x.x), обратная зона —
    подсеть пользователей (по ней Mac находит домен обзора); каждая строка — из
    белого списка шлюза."""
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    services.gwlink_services_in(2, [NAS2]); _seen(services, 2, 1)
    toggle["on"] = True
    assert services.smb_tunnel_sync() is True
    text = adm.records
    assert text and gwservices.lines_ok(text), text
    assert "host-record=naspi5.awg.internal,10.240.1.10" in text
    assert "host-record=backup.awg.internal,10.241.68.20" in text
    assert "192.168." not in text, "настоящий адрес сети шлюза через туннель не открывается"
    assert "ptr-record=b._dns-sd._udp.0.1.8.10.in-addr.arpa,awg.internal" in text, \
        "нет обратной зоны подсети пользователей — Finder не найдёт домен обзора"
    assert text.splitlines()[0].startswith("# awg-bot (сервер AWG)")
    # пользователь на macOS ставит туннелю /32 — Mac ищет домен обзора в зоне своего
    # адреса; зона встаёт сразу при добавлении устройства, не с ближайшего такта
    services.ensure_admin_client()      # как служба на старте: агент знает профиль администратора
    mac = services.add_device(services.db.get_client_by_tg(ADMIN).id, "MacBook")
    zone = ".".join(reversed(mac.address.split("/")[0].split("."))) + ".in-addr.arpa"
    assert f"ptr-record=b._dns-sd._udp.{zone},awg.internal" in adm.records, adm.records
    assert gwservices.lines_ok(adm.records)
    assert chan(services).smb.slot(services.db.gateway(1)) and chan(services).smb.slot(services.db.gateway(2))


def test_the_digest_of_the_records_fits_the_contract_of_core(services, two_slots, adm, toggle, caplog):
    """Отпечаток источника, который бот отдаёт core, укладывается в предел
    договора `dns.records_put` (16 знаков hex): иначе заглушка клиента
    отвергает каждый вызов до core, и записи SMB не встают никогда — на любом
    сервере, при любом списке."""
    import logging
    from awgbot.core.dns.model import DIGEST
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    toggle["on"] = True
    with caplog.at_level(logging.WARNING):
        ok = services.smb_tunnel_sync()
    assert ok is True and adm.records, caplog.text
    digest = adm.records.splitlines()[1].removeprefix("# hash=")
    assert 0 < len(digest) <= DIGEST and all(c in "0123456789abcdef" for c in digest), digest


def test_the_same_address_behind_two_slots_gives_two_records(services, two_slots, adm, toggle):
    """Одинаковые подсети и одинаковые адреса за двумя шлюзами больше не
    сливаются при чистке: у каждого свой адрес в туннеле, видны оба."""
    services.agent.mark.set_lan_subnets(2, LAN1)
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    services.gwlink_services_in(2, [{**NAS, "n": "Other", "h": "other"}]); _seen(services, 2, 1)
    toggle["on"] = True
    assert [(r["h"], r["a"]) for r in services.smb_tunnel_items()] == [
        ("naspi5", "10.240.1.10"), ("other", "10.241.1.10")]
    assert services.smb_tunnel_sync() is True
    assert "host-record=other.awg.internal,10.241.1.10" in adm.records


def test_the_same_list_again_does_not_touch_core(services, two_slots, adm, toggle):
    """Отпечаток: такт монитора и повторный `svc` без изменений — к core не
    ходят вовсе, ни рестарта экземпляра, ни записи на диск; новый сервер —
    один вызов и один рестарт."""
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    toggle["on"] = True
    services.smb_tunnel_sync()
    n, r = adm.puts(), adm.restarts()
    assert (n, r) == (1, 1), (n, r)
    assert services.smb_tunnel_sync() is True
    assert (adm.puts(), adm.restarts()) == (n, r), "повтор дёрнул core"
    services.gwlink_services_in(1, [NAS, {**NAS, "n": "Media", "h": "media", "a": "192.168.1.11"}])
    services.smb_tunnel_sync()
    assert (adm.puts(), adm.restarts()) == (n + 1, r + 1) and "media.awg.internal" in adm.records


def test_a_forced_sync_of_the_same_records_does_not_restart_the_resolver(services, two_slots, adm, toggle):
    """Принудительная сверка (старт бота, переезд) отдаёт записи core заново —
    тот же образ core не трогает: рестарт уронил бы кэш имён у админа."""
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    toggle["on"] = True
    services.smb_tunnel_sync()
    r = adm.restarts()
    assert services.smb_tunnel_sync(force=True) is True
    assert adm.puts() == 2 and adm.restarts() == r, "те же записи перезапустили резолвер админа"


def test_a_slot_silent_for_over_a_day_falls_out_of_the_records(services, two_slots, adm, toggle):
    """Слот молчит больше суток — его серверы выпадают: Finder иначе вёл бы на
    машину за шлюзом, которого, может, уже нет."""
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 23)
    services.gwlink_services_in(2, [NAS2]); _seen(services, 2, 1)
    toggle["on"] = True
    services.smb_tunnel_sync()
    assert "naspi5.awg.internal" in adm.records
    _seen(services, 1, 25)
    services.smb_tunnel_sync()
    assert "naspi5.awg.internal" not in adm.records and "backup.awg.internal" in adm.records


def test_nothing_to_publish_takes_the_records_down(services, two_slots, adm, toggle):
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    toggle["on"] = True
    services.smb_tunnel_sync()
    assert adm.records
    services.gwlink_services_in(1, [])
    r = adm.restarts()
    assert services.smb_tunnel_sync() is True
    assert adm.records is None, "записей нет, а файл на месте"
    assert adm.restarts() == r + 1, "файл снят, а экземпляр ещё отдаёт прежние имена"


@pytest.mark.parametrize("bad", [
    {"n": 'x",\nserver=/awg.internal/203.0.113.66\n#'},
    {"n": "NA  S"},
    {"h": "NASPi5.evil.com"},
    {"p": 0},
    {"a": "fe80::1"},
], ids=["directive-in-name", "double-space", "foreign-host", "port-0", "ipv6"])
def test_a_record_out_of_shape_from_a_gateway_never_reaches_the_admin_resolver(services, two_slots, adm, toggle,
                                                                                 bad):
    """Записи шлюза недоверенные: негодная отсеивается чисткой до core, её
    соседи живут. Ни директивы, ни чужого имени в файле резолвера админа."""
    services.gwlink_services_in(1, [{**NAS, "n": "Evil", "h": "evil", "a": "192.168.1.66", **bad}, NAS])
    _seen(services, 1, 1)
    toggle["on"] = True
    assert services.smb_tunnel_sync() is True
    text = adm.records
    assert text and "naspi5.awg.internal" in text, text
    assert "evil" not in text.lower() and "server=" not in text and "203.0.113.66" not in text, text
    assert gwservices.lines_ok(text), text


def test_a_record_that_slipped_past_the_cleaning_is_refused_by_core_and_lands_nowhere(services, two_slots, adm,
                                                                                       toggle, monkeypatch,
                                                                                       caplog):
    """Последний рубеж — core: запись не по форме, дошедшая до него в обход
    чистки, — отказ `invalid`, файл не пишется, резолвер не перезапускается;
    отказ — строкой в журнал словами core."""
    import logging
    toggle["on"] = True
    monkeypatch.setattr(services, "smb_tunnel_items",
                        lambda: [{"t": "_smb._tcp", "n": "NAS", "h": "Evil.Host", "p": 445, "a": "10.240.1.10"}])
    with caplog.at_level(logging.WARNING):
        assert services.smb_tunnel_sync(force=True) is False
    assert adm.records is None and adm.restarts() == 0, adm.records
    said = [r.getMessage() for r in caplog.records if "записи не поставлены" in r.getMessage()]
    assert len(said) == 1 and "invalid" in said[0], caplog.text


def test_a_refused_records_file_is_retried_after_a_pause(services, two_slots, adm, toggle, monkeypatch):
    """Скрипт отказал — отпечаток не записан; тот же файл не пробуется каждый
    такт (пауза), а после паузы — снова. Отказ в журнале — один раз на текст."""
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    toggle["on"] = True
    adm.fail = "records"
    assert services.smb_tunnel_sync() is False
    assert adm.records is None, "непринятый резолвером файл остался"
    n = adm.puts()
    assert services.smb_tunnel_sync() is False and adm.puts() == n, "в паузе core не зовётся"
    adm.fail = ""
    assert services.smb_tunnel_sync() is False and adm.puts() == n, "пауза держит и после починки"
    monkeypatch.setattr("awgbot.domain.services.gwchannel.smbtunnel._FAIL_PAUSE_S", 0)
    assert services.smb_tunnel_sync() is True and adm.records and "naspi5" in adm.records


def test_without_the_admin_resolver_sync_does_nothing(services, two_slots, toggle, monkeypatch, tmp_path, core_inproc):
    a = _AdminDns(monkeypatch, tmp_path, core_inproc, installed=False)
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    toggle["on"] = True
    assert services.smb_tunnel_sync(force=True) is False and a.calls == [] and a.puts() == 0


# ── тумблер ──────────────────────────────────────────────────────────────────

def test_turning_on_writes_the_setting_and_the_records_at_once(services, two_slots, adm, toggle):
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    assert chan(services).smb.unavailable() == ""
    assert chan(services).smb.put(True) is True
    assert toggle["on"] is True and "naspi5.awg.internal" in adm.records
    assert chan(services).smb.put(False) is True
    assert toggle["on"] is False and adm.records is None, "выключили — имена остались"


def test_a_failed_records_file_is_reported_by_the_toggle(services, two_slots, adm, toggle):
    """Тумблер переставлен, а записи не встали — итог об этом говорит (False),
    а не «включён»."""
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    adm.fail = "records"
    assert chan(services).smb.put(True) is False and toggle["on"] is True
    assert adm.records is None


_WHY = {
    "no_client_resolver": "Нужен свой резолвер: ⚙️ → 🖥 Сервер AWG → «🔒 Свой резолвер»",
    "no_resolver": "Резолвер администратора не поднят — на сервере: awg-bot resolver admin status",
    "dead_resolver": "Резолвер администратора не поднят — на сервере: awg-bot resolver admin status",
    "no_firewall": "Нужен фильтр снаружи: ⚙️ → 🛡 SSH-доступ → «☑️ Фильтр снаружи» — без него имена увидят все пользователи",
}


@pytest.mark.parametrize("why", list(_WHY))
def test_turning_on_is_refused_where_names_would_leak_or_not_resolve(services, two_slots, toggle,
                                                                       monkeypatch, tmp_path, why, core_inproc):
    """Без резолвера админа (или лежащего) включать нечего; без фильтра
    снаружи имена увидели бы все пользователи — отказ с причиной, настройка и
    записи не тронуты."""
    from awgbot.infra import nftguard
    a = _AdminDns(monkeypatch, tmp_path, core_inproc, installed=(why != "no_resolver"))
    if why == "no_client_resolver":
        monkeypatch.setattr(resolver, "installed", lambda: False)
    if why == "dead_resolver":
        a.alive = False
    if why == "no_firewall":
        monkeypatch.setattr(nftguard, "enabled", lambda: False)
    assert chan(services).smb.unavailable() == _WHY[why]
    with pytest.raises(ServiceError) as e:
        chan(services).smb.put(True)
    assert str(e.value) == _WHY[why]
    assert toggle["on"] is False and a.calls == [] and a.puts() == 0


def test_turning_off_is_never_refused(services, two_slots, toggle, monkeypatch, tmp_path, core_inproc):
    """Выключить можно всегда — даже когда включить уже нельзя."""
    from awgbot.infra import nftguard
    _AdminDns(monkeypatch, tmp_path, core_inproc)
    toggle["on"] = True
    monkeypatch.setattr(nftguard, "enabled", lambda: False)
    chan(services).smb.put(False)
    assert toggle["on"] is False


def test_the_card_says_in_the_tunnel_only_where_the_names_really_are(services, two_slots, adm, toggle,
                                                                     monkeypatch):
    """«в туннеле ✅» — только когда записи слота действительно в резолвере
    админа: тумблер, фильтр, резолвер поставлен и слот на связи."""
    from awgbot.infra import nftguard
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    gw = services.db.gateway(1)
    assert services.gwlink_services_card(gw)["tunnel"] is False
    toggle["on"] = True
    assert services.gwlink_services_card(gw)["tunnel"] is True
    _seen(services, 1, 25)
    assert services.gwlink_services_card(gw)["tunnel"] is False, "слот молчит сутки — его записей нет"
    _seen(services, 1, 1)
    monkeypatch.setattr(nftguard, "enabled", lambda: False)
    assert services.gwlink_services_card(gw)["tunnel"] is False, "фильтр выключен — записей нет"


def test_turning_the_filter_off_takes_the_records_down_at_once(services, two_slots, adm, toggle, monkeypatch):
    """Без фильтра снаружи :53 резолвера админа открыт всем — записи снимаются
    сразу при выключении фильтра, а не тактом монитора."""
    from awgbot.infra import nftguard
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    toggle["on"] = True
    services.smb_tunnel_sync()
    assert adm.records
    monkeypatch.setattr(nftguard, "enabled", lambda: False)
    services._smb_tunnel_follow()
    assert adm.records is None, "фильтр выключен — имена видны всем пользователям"


# ── монитор ──────────────────────────────────────────────────────────────────

_ADMIN_DNS = (ev.evt_dns_admin_resolver_down, ev.evt_dns_admin_resolver_restored)


def _said(services) -> list:
    """Такт монитора резолвера админа: сказанное — событиями очереди (ждущие о нём)."""
    assert services.admin_dns_health_tick() == [], "о резолвере — событием очереди, не уведомлением"
    return [e for e in eventkit.queued(services) if e.kind in _ADMIN_DNS]


def _deliver(services, events):
    for e in events:
        assert eventkit.ack(services, e)


def test_the_monitor_says_once_when_the_admin_resolver_dies_and_once_when_back(services, two_slots, adm, monkeypatch):
    """От резолвера админа — DNS всех новых конфигов админа, тумблер тут ни при
    чём. Тревога — со второго тика молчания подряд. Отметка «сказано» — по
    доставке: недоставленное ждёт в очереди (одно), доставленное не повторяется."""
    assert _said(services) == []
    adm.alive = False
    assert _said(services) == [], "один тик молчания — ещё не тревога"
    adm.alive = True
    assert _said(services) == [], "ответил — тревоги не было"
    adm.alive = False
    assert _said(services) == []
    # резолвер сняли и поставили заново — счёт молчания с нуля
    services.db.set_state("admin_dns_failed_once", "1")
    from awgbot.infra import admindns
    with monkeypatch.context() as m:
        m.setattr(admindns, "installed", lambda: False)
        assert _said(services) == []
    assert services.db.get_state("admin_dns_failed_once") == "0"
    assert _said(services) == [], "после переустановки первый отказ — не тревога"
    notes = _said(services)
    assert [(e.kind, e.fields) for e in notes] == [(ev.evt_dns_admin_resolver_down, {"address": ADDR})], notes
    assert eventto.accounts(services, notes[0]) == [ADMIN] and notes[0].urgency == "normal", \
        "ломает DNS только устройствам администратора — без звука, не авария для всех"
    assert eventkit.ack(services, notes[0], "failed_network")
    again = _said(services)
    assert [e.kind for e in again] == [ev.evt_dns_admin_resolver_down], "не доставленное уведомление потеряно"
    _deliver(services, again)
    assert _said(services) == [], "повторный отказ — повторное уведомление"
    adm.alive = True
    back = _said(services)
    assert [e.kind for e in back] == [ev.evt_dns_admin_resolver_restored], back
    _deliver(services, back)
    assert _said(services) == []


def test_the_monitor_is_silent_without_the_admin_resolver(services, two_slots, toggle, monkeypatch, tmp_path, core_inproc):
    a = _AdminDns(monkeypatch, tmp_path, core_inproc, installed=False)
    a.alive = False
    toggle["on"] = True
    assert services.admin_dns_health_tick() == [] and a.calls == [] and a.puts() == 0


def test_the_monitor_tick_drops_a_slot_that_went_silent(services, two_slots, adm, toggle):
    """Слот замолчал без единого `svc` — выпадает по такту монитора."""
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 23)
    toggle["on"] = True
    services.admin_dns_health_tick()
    assert "naspi5" in adm.records
    _seen(services, 1, 25)
    services.admin_dns_health_tick()
    assert adm.records is None, "замолчавший слот остался в записях"


# ── старт бота ───────────────────────────────────────────────────────────────

def _client_resolver(monkeypatch, addrs):
    monkeypatch.setattr(resolver, "listen_addrs", lambda path=None: list(addrs))
    monkeypatch.setattr(resolver, "installed", lambda: bool(addrs))


def test_start_installs_the_admin_resolver_and_redraws_the_firewall_once(services, two_slots, toggle,
                                                                         monkeypatch, tmp_path, core_inproc):
    """Живой хост установщик заново не проходит — ставит бот; правило :53 в
    таблицу сразу: до перерисовки общее «:53 из туннеля» пускало бы всех."""
    a = _AdminDns(monkeypatch, tmp_path, core_inproc, installed=False)
    _client_resolver(monkeypatch, ["10.8.1.1"])
    redraws = []
    monkeypatch.setattr(services, "_gw_firewall_refresh", lambda: redraws.append(1))
    services.admin_dns_ensure()
    assert a.calls[0] == ("install", "10.8.1.1") and redraws == [1]
    services.admin_dns_ensure()
    assert redraws == [1], "уже стоящий резолвер администратора перерисовывал файервол на каждом старте"


def test_start_does_nothing_without_the_client_resolver(services, two_slots, monkeypatch, tmp_path, core_inproc):
    a = _AdminDns(monkeypatch, tmp_path, core_inproc, installed=False)
    _client_resolver(monkeypatch, [])
    services.admin_dns_ensure()
    assert a.calls == []


def test_a_failed_install_on_start_does_not_break_the_start(services, two_slots, monkeypatch, tmp_path, core_inproc):
    a = _AdminDns(monkeypatch, tmp_path, core_inproc, installed=False)
    a.fail = "install"
    _client_resolver(monkeypatch, ["10.8.1.1"])
    monkeypatch.setattr(services, "_gw_firewall_refresh", lambda: pytest.fail("перерисовка без резолвера"))
    services.admin_dns_ensure()
    assert a.modes() == ["install"]


@pytest.mark.parametrize("how", ["ok", "script", "busy", "unreachable"])
def test_start_asks_the_host_service_and_its_refusal_is_a_warning(services, two_slots, monkeypatch, tmp_path,
                                                                  core_inproc, caplog, how):
    """Тот же старт без подмены `admindns.run`: скрипт резолвера администратора
    запускает служба хоста (подставной хост). Отказ скрипта, «занята» и
    «недоступна» — предупреждение в журнал, старт идёт дальше, файервол без
    резолвера не перерисовывается."""
    import logging
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    conf = tmp_path / "admin-dns.conf"
    monkeypatch.setattr(admindns, "CONF_PATH", conf)
    _client_resolver(monkeypatch, ["10.8.1.1"])
    redraws = []
    monkeypatch.setattr(services, "_gw_firewall_refresh", lambda: redraws.append(1))
    core_inproc.setup.on_admin = lambda upstream, env: conf.write_text(f"server={upstream}\n", encoding="utf-8")
    words = ""
    if how == "script":
        core_inproc.setup.on_admin = None
        core_inproc.setup.admin_answer = Done(1, "", "[admin-dns:ОШИБКА] нет dnsmasq\n")
        words = "[admin-dns:ОШИБКА] нет dnsmasq"
    elif how in ("busy", "unreachable"):
        refusal = RemoteError("busy", {"why": "lock"}, via="core") if how == "busy" else \
            RemoteError("unavailable", {"why": "connect"}, via="core")
        real = coreclient.dns

        class Refusing:
            def __getattr__(self, attr):
                return getattr(real(), attr)

            def admin_ensure(self, upstream, addr):
                raise refusal
        monkeypatch.setattr(coreclient, "dns", lambda: Refusing())
        words = "резолвер администратора: служба хоста " + ("занята (lock)" if how == "busy"
                                                             else "отказала (unavailable, connect)")
    with caplog.at_level(logging.WARNING):
        services.admin_dns_ensure()
    if how == "ok":
        assert core_inproc.setup.admin == [("10.8.1.1", {"ADMIN_ADDR": admindns.addr(), "ADMIN_DIR": "/etc/awgbot-admin-dns"})]
        assert redraws == [1] and "резолвер админа не поставлен" not in caplog.text
    else:
        assert f"резолвер админа не поставлен: {words}" in caplog.text and redraws == []


# перехват DNS пользователей (с исключением адреса резолвера админа) — таблица
# у core; core — в том же процессе (`core_inproc`), таблица — `DnsKernel`;
# закреплена ли обвязка маршрутизации — файл её юнита на подставном хосте

def _dns_log(caplog):
    return [r for r in caplog.records if "перехват DNS пользователей" in r.getMessage()]


def test_start_puts_the_dns_interception_table_anew_where_routing_is_deployed(services, two_slots, monkeypatch,
                                                                             tmp_path, core_inproc, caplog):
    """Обвязка закреплена — каждый старт бота ставит таблицу заново, и когда
    она уже стоит: адрес резолвера пользователей мог смениться (dummy →
    резолвер бота), а таблица называет его прямо — прежняя вела бы :53 туда,
    где никто не слушает. Дальше старт идёт как прежде; предупреждений нет."""
    import logging
    a = _AdminDns(monkeypatch, tmp_path, core_inproc, installed=False)
    _client_resolver(monkeypatch, ["10.8.1.1"])
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    monkeypatch.setattr(services, "_gw_firewall_refresh", lambda: None)
    core_inproc.dns.deploy()
    with caplog.at_level(logging.INFO):
        services.admin_dns_ensure()
        assert core_inproc.dns.present and core_inproc.dns.runs == 1, core_inproc.calls
        services.admin_dns_ensure()                       # следующий старт: таблица уже стоит
    assert core_inproc.dns.runs == 2, "стоящая таблица не поставлена заново по текущим настройкам"
    assert a.calls[0] == ("install", "10.8.1.1"), a.calls
    assert not [r for r in _dns_log(caplog) if r.levelno >= logging.WARNING], caplog.text


def test_start_where_routing_is_not_deployed_is_quiet(services, two_slots, adm, monkeypatch, core_inproc, caplog):
    """Обвязку не разворачивали или откатили — core таблицу не ставит, а старт
    молчит: ни предупреждения, ни строки «поставлена» (ложная тревога на
    каждом старте такого хоста). Остальное — как обычно."""
    import logging
    _client_resolver(monkeypatch, ["10.8.1.1"])
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    with caplog.at_level(logging.DEBUG):
        services.admin_dns_ensure()
    assert core_inproc.dns.runs == 0 and not core_inproc.dns.present, core_inproc.calls
    asked = [c for c in core_inproc.calls if c.startswith("dns.intercept")]
    assert asked == ["dns.intercept_apply"], core_inproc.calls
    assert _dns_log(caplog) == [], caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING], caplog.text


def test_start_without_routing_does_not_ask_core_about_dns(services, two_slots, adm, monkeypatch, core_inproc):
    """Без условной маршрутизации к core за перехватом не ходят вовсе — даже
    если юнит обвязки остался на хосте: перехват на резолвер, которого нет,
    оставил бы без DNS всех."""
    _client_resolver(monkeypatch, ["10.8.1.1"])
    monkeypatch.setattr(config, "ROUTING_ENABLED", False)
    core_inproc.dns.deploy()
    services.admin_dns_ensure()
    assert not [c for c in core_inproc.calls if c.startswith("dns.intercept")], core_inproc.calls
    assert core_inproc.dns.runs == 0
    assert adm.modes()[0] == "install", "без маршрутизации резолвер админа всё равно ставится"


@pytest.mark.parametrize("fail", ["rejected", "core-down"])
def test_a_refused_dns_interception_warns_once_and_the_start_goes_on(services, two_slots, toggle, monkeypatch,
                                                                    tmp_path, core_inproc, caplog, fail):
    """core отказал (nft отверг таблицу) или не отвечает — одна строка
    WARNING с причиной, а резолвер админа, перерисовка файервола и файл
    записей — как обычно: старт бота из-за перехвата не срывается."""
    import logging
    from awgbot.core.os.host import Done
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    a = _AdminDns(monkeypatch, tmp_path, core_inproc, installed=False)
    _client_resolver(monkeypatch, ["10.8.1.1"])
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    core_inproc.dns.deploy()
    if fail == "rejected":
        core_inproc.dns.fail = Done(1, "", "nft отверг таблицу inet awg_bot_dns")
    else:
        live = coreclient.dns()

        class _Down:
            """Перехват core не ставит (не отвечает на него), записи — как обычно."""
            def intercept_apply(self):
                raise RemoteError("unavailable", {"why": "down"}, via="core")

            def records_put(self, *a):
                return live.records_put(*a)
        monkeypatch.setattr(coreclient, "dns", lambda: _Down())
    redraws = []
    monkeypatch.setattr(services, "_gw_firewall_refresh", lambda: redraws.append(1))
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    toggle["on"] = True
    with caplog.at_level(logging.WARNING):
        services.admin_dns_ensure()
    assert a.calls[0] == ("install", "10.8.1.1") and redraws == [1], (a.calls, redraws)
    assert a.records and "naspi5" in a.records, "после отказа перехвата файл записей не поставлен"
    warned = [r.getMessage() for r in _dns_log(caplog) if r.levelno == logging.WARNING]
    want = "failed" if fail == "rejected" else "unavailable, down"
    assert len(warned) == 1 and want in warned[0], caplog.text


def test_dns_interception_comes_before_the_client_resolver_check(services, two_slots, monkeypatch, tmp_path,
                                                                 core_inproc):
    """Перехват — раньше проверки «резолвер пользователей свой»: таблица нужна
    и хосту без своего резолвера (перехват ведёт на dnsmasq обвязки), а там
    старт дальше этой проверки не идёт."""
    a = _AdminDns(monkeypatch, tmp_path, core_inproc, installed=False)
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    core_inproc.dns.deploy()
    asked = []
    monkeypatch.setattr(resolver, "installed", lambda: asked.append(core_inproc.dns.present) or False)
    services.admin_dns_ensure()
    assert asked == [True], f"проверка резолвера раньше перехвата (таблица к ней: {asked})"
    assert a.calls == []


def test_start_puts_back_the_records_of_a_toggle_left_on(services, two_slots, adm, toggle, monkeypatch):
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    toggle["on"] = True
    _client_resolver(monkeypatch, ["10.8.1.1"])
    adm.conf.write_text(f"listen-address={ADDR}\nserver=10.8.1.1\n", encoding="utf-8")
    services.admin_dns_ensure()
    assert adm.records and "naspi5" in adm.records


# ── приём `svc` каналом ──────────────────────────────────────────────────────

from tests.integration import test_gwlink_services as _svc_pair  # noqa: E402
from tests.integration.test_gwlink_channel import _until  # noqa: E402

pair = _svc_pair.pair            # фикстура: два слота на боевом LinkServer
_hello = _svc_pair._hello


async def test_a_changed_svc_from_a_gateway_reaches_the_admin_resolver_once(pair, adm, toggle, host):
    """Новый SMB-сервер за шлюзом — в резолвер админа сразу по `svc`, без
    ожидания такта; тот же список повторно — скрипт не трогается."""
    toggle["on"] = True
    x = await _hello(pair, 1)
    await x.send("svc", {"items": [NAS]})
    assert await _until(lambda: adm.records and "naspi5.awg.internal" in adm.records), \
        f"svc не дошёл до резолвера администратора: {adm.core.calls}"
    n = adm.puts()
    await x.send("svc", {"items": [NAS]})
    await x.send("svc", {"items": [NAS, {**NAS, "n": "Media", "h": "media", "a": "192.168.1.11"}]})
    assert await _until(lambda: adm.records and "media.awg.internal" in adm.records)
    assert adm.puts() == n + 1, "тот же список дёрнул core"
    await x.close()


# ── снятие шлюза ─────────────────────────────────────────────────────────────

@pytest.fixture()
def removal(services, two_slots, adm, monkeypatch):
    """Снятие слота без хоста: скрипт линка — пустышка; все записи настроек —
    в словарь (снятие последнего выключает маршрутизацию, в conf писать нельзя)."""
    store = {"app.routing.smb_tunnel": True}
    real_get, real_bool = settings.get, settings.get_bool
    monkeypatch.setattr(settings, "get", lambda k, d=None: store[k] if k in store else real_get(k, d))
    monkeypatch.setattr(settings, "get_bool",
                        lambda k, d=False: bool(store[k]) if k in store else real_bool(k, d))
    monkeypatch.setattr(settings, "set_value", lambda k, v: store.__setitem__(k, v) or [k])
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: None)
    monkeypatch.setattr(services, "_gw_firewall_refresh", lambda: None)
    services.gwlink_services_in(1, [NAS]); _seen(services, 1, 1)
    services.gwlink_services_in(2, [NAS2]); _seen(services, 2, 1)
    services.smb_tunnel_sync()
    assert "naspi5" in adm.records and "backup" in adm.records, "сцена собрана не так"
    return store


def test_removing_one_of_two_slots_takes_its_smb_out_at_once(services, removal, adm):
    """Снятый шлюз уносит свои имена сразу, а не через сутки молчания: Finder
    иначе вёл бы на машину, до которой маршрута больше нет. Тумблер остаётся —
    второй шлюз на месте."""
    n = adm.puts()
    services.agent.mark.remove_slot(2)
    assert removal["app.routing.smb_tunnel"] is True, "снятие одного из двух выключило SMB в туннеле"
    assert adm.puts() > n, "снятие шлюза не отдало записи core"
    assert adm.records and "naspi5.awg.internal" in adm.records and "backup" not in adm.records, adm.records


def test_removing_the_last_slot_switches_the_toggle_off_silently(services, removal, adm):
    """Шлюзов нет — показывать нечего: тумблер выключается молча, записи
    снимаются, уведомлений нет (монитор после этого тоже молчит о записях)."""
    services.agent.mark.remove_slot(2)
    out = services.agent.mark.remove_slot(1)
    assert out is not None
    assert removal["app.routing.smb_tunnel"] is False, "без шлюзов «SMB в туннеле» остался включённым"
    assert adm.records is None, "шлюзов нет, а записи на месте"
    assert services.admin_dns_health_tick() == [], "снятие шлюза породило уведомление"


def test_a_refusing_admin_resolver_does_not_break_the_removal(services, removal, adm):
    """Core отказал в записях (резолвер их не принял) — шлюз всё равно снят
    (иначе слот не убрать вовсе из-за побочной функции)."""
    adm.fail = "records"
    services.agent.mark.remove_slot(2)
    assert services.db.gateway(2) is None
    assert [g.id for g in services.db.gateways()] == [1]


def test_an_exception_in_sync_does_not_break_the_removal(services, removal, monkeypatch):
    def boom(force=False):
        raise RuntimeError("подставной сбой")
    monkeypatch.setattr(services, "smb_tunnel_sync", boom)
    services.agent.mark.remove_slot(1)
    assert services.db.gateway(1) is None
