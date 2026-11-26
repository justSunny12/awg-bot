"""Сценарий снятия фикстур установок 4.2.0 — исполняется КОДОМ тега v4.2.0.

Этот файл не тест текущего дерева: сборщик (build.py рядом) распаковывает тег
во временный каталог, кладёт файл в его tests/integration/ и запускает pytest
тега на нём отдельным интерпретатором. Так установка приводится в нужное
состояние честными путями кода 4.2.0 — сервисы, разбор сообщений канала и
помощники тестов тега (conftest, tests/integration/_reserve_*,
test_gwkeep_channel, test_gw_cfg_apply, tests/lab/pairnode) — а не записью строк
руками. Каждый тест снимает один набор в каталог $DB420_OUT/<набор>/:
bot.db (снимок backup API — вместе с user_version), conf/, env и, где задано,
backup/ — шифрованная копия, собранная make_backup() тега.

Хост подменён фикстурами тега (fake_awg, fake_routing и автоматические
сторожа conftest); ключи устройств — настоящие X25519 из util/wgkeys, токены —
заглушки DUMMY, адреса — документационные диапазоны.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import shutil
import sqlite3
import types
from pathlib import Path

import pytest

from awgbot.core import config, settings
from awgbot.core.blocks import ClientBlock, DeviceBlock
from awgbot.infra import awg
from awgbot.infra import coreclient
from awgbot.util import timeutil, wgkeys
from tests.integration import _reserve_common

rsv = _reserve_common.rsv                       # фикстура пары тега: сервер, готовый к сопряжению

pytestmark = pytest.mark.integration

OUT = Path(os.environ["DB420_OUT"])
ADMIN = config.ADMIN_ID
BOT_TOKEN = os.environ["BOT_TOKEN"]
SLOT_TOKENS = {1: "2222222222:DUMMYDUMMYDUMMYDUMMYDUMMY", 2: "3333333333:DUMMYSLOTTWODUMMYSLOTTWO"}
PHRASE = os.environ["DB420_PHRASE"]
SRV_PRIV, SRV_PUB = wgkeys.keypair()
SRV_PSK = wgkeys.psk()


# ── установка: conf из шаблонов тега, env, ключи ──────────────────────────────

class Install:
    """Каталоги одной установки во временном каталоге теста: conf/ — шаблоны
    тега с тем, что вписывает установщик, env — секреты (BOT_TOKEN, ADMIN_ID);
    кэш настроек и пути config смотрят сюда."""

    def __init__(self, tmp_path: Path, monkeypatch, *, role: str = "client", bot_token: str = BOT_TOKEN):
        self.root = tmp_path / "install"
        self.conf = self.root / "conf"
        self.conf.mkdir(parents=True)
        tree_conf = Path(config.BASE_DIR) / "conf"
        for f in sorted(tree_conf.glob("*.yaml")):
            text = f.read_text(encoding="utf-8")
            if f.name == "app.yaml":
                if role == "gateway":                 # awg-bot.sh: роль шлюза — раскомментированная строка
                    text = re.sub(r'^# (role: "gateway")', r"\1", text, flags=re.M)
                    text = re.sub(r"^# (gateway:)", r"\1", text, flags=re.M)
                else:                                 # установщик сервера: адрес и порт
                    text = re.sub(r'^  server_host: ""', '  server_host: "203.0.113.10"', text, flags=re.M)
                    text = re.sub(r"^  server_port:\s*(#.*)?$", "  server_port: 51820", text, flags=re.M)
            (self.conf / f.name).write_text(text, encoding="utf-8")
        self.env = self.root / "env"
        self.env.write_text(f"BOT_TOKEN={bot_token}\nADMIN_ID={ADMIN}\n", encoding="utf-8")
        os.chmod(self.env, 0o600)
        monkeypatch.setenv("AWG_BOT_ENV", str(self.env))
        monkeypatch.setattr(config, "ENV_PATH", self.env, raising=False)
        monkeypatch.setattr(config, "CONF_DIR", self.conf)
        monkeypatch.setattr(config, "ROLE", role)
        settings.init(self.conf)

    def close(self) -> None:
        from tests.conftest import restore_settings
        restore_settings()


def real_keys(monkeypatch) -> None:
    """Ключи устройств — настоящие X25519 (как `awg genkey`), сервер — свои ключи и PSK."""
    monkeypatch.setattr(awg, "gen_keypair", wgkeys.keypair, raising=False)
    monkeypatch.setattr(awg, "pubkey_of", wgkeys.pubkey_of, raising=False)
    from awgbot.domain import configgen
    obf = {k: str(10 + i) for i, k in enumerate(configgen._OBF_ORDER)}
    monkeypatch.setattr(awg, "read_server_params", lambda force=False, iface=None: {
        "obfuscation": dict(obf), "listen_port": 51820, "server_pubkey": SRV_PUB, "psk": SRV_PSK}, raising=False)


def save(name: str, db_path: str, inst: Install, *, backup: list[str] | None = None) -> None:
    """Набор в $DB420_OUT/<name>: база снимком backup API (WAL внутри, user_version тот же), conf, env, копии."""
    dst = OUT / name
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    src = sqlite3.connect(db_path)
    try:
        out = sqlite3.connect(str(dst / "bot.db"))
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()
    shutil.copytree(inst.conf, dst / "conf")
    shutil.copy2(inst.env, dst / "env")
    if backup:
        (dst / "backup").mkdir()
        for p in backup:
            shutil.copy2(p, dst / "backup" / os.path.basename(p))


# ── первый старт сервера: шаги runtime/main/client.main, которые пишут базу ────

class _IdentityBot:
    """Bot API для _sync_bot_identity: имя и описания уже такие, как в conf."""

    async def get_my_name(self):
        return types.SimpleNamespace(name=config.BOT_NAME)

    async def set_my_name(self, n):
        pass

    async def get_my_description(self):
        return types.SimpleNamespace(description=config.BOT_DESCRIPTION)

    async def set_my_description(self, d):
        pass

    async def get_my_short_description(self):
        return types.SimpleNamespace(short_description=config.BOT_SHORT_DESCRIPTION)

    async def set_my_short_description(self, d):
        pass

    async def delete_my_commands(self):
        pass

    async def set_my_commands(self, cmds):
        pass


def first_start(services) -> None:
    """То, что main() сервера делает с базой до поллинга и в стартовых задачах,
    в том же порядке (сеть и Telegram — подмены conftest тега)."""
    from awgbot.runtime import main as rt
    db = services.db
    services.ensure_admin_client()
    services.normalize_update_schedule()
    services.adopt_installed_digest()
    services.gwlink_sessions_reset()
    services.reserve_session_reset()
    services.reserve_quorum_leader_start()
    services.detect_and_handle_restart()
    db.normalize_default_iface(config.AWG_INTERFACE)
    services.migration_restart_done()
    services.migration_dedup_twins()
    db.set_state("last_server_ok", "1" if services.server_ok() else "0")
    services.bootstrap_admin_device()
    services.reconcile_peers()
    services.reconcile_blocks(services.restore_done_pending())
    asyncio.run(rt._sync_bot_identity(_IdentityBot(), db))


# ── пользователи ─────────────────────────────────────────────────────────────

class _Dump:
    """`awg show dump`: байты туннеля пиров (как в test_rf_traffic тега)."""

    def __init__(self, monkeypatch):
        self.peers: dict[str, dict] = {}
        monkeypatch.setattr(awg, "show_dump", lambda iface=None: [dict(p) for p in self.peers.values()], raising=False)

    def put(self, dev, rx: int, tx: int) -> None:
        self.peers[dev.public_key] = {"public_key": dev.public_key, "endpoint": None,
                                      "allowed_ips": f"{dev.address}/32", "address": dev.address,
                                      "last_handshake": int(timeutil.now().timestamp()) - 60, "rx": rx, "tx": tx}


def active(services, name: str, tg_id: int, *, limit: int = 3, period: str = "year", traffic: int = 0,
           tg_name: str = "", handle: str = ""):
    created = services.create_client(name, limit, period, traffic)
    res = services.activate_client(created.invite_code, tg_id)
    assert res.ok, res.reason
    if tg_name or handle:
        services.db.set_tg_identity(res.client.id, tg_name or name, handle)
    return res.client


def dev(services, client_id: int, name: str):
    return services.db.get_device(services.add_device(client_id, name).device_id)


def populate_users(services, monkeypatch) -> dict:
    """Профили с tg_id и без, устройства, блокировки разных причин, подписки в
    разных состояниях, паузы, отсрочка, лимиты трафика, приглашения профилей и
    устройств (неиспользованные и с истёкшей подпиской), держатели."""
    db = services.db
    dump = _Dump(monkeypatch)
    out: dict = {}
    admin = services.admin_client()
    dev(services, admin.id, "Ноутбук админа")
    db.set_tg_identity(admin.id, "Администратор", "admin_handle")

    # обычные активные с именами Telegram и без
    anna = active(services, "Анна", 200000101, limit=3, tg_name="Анна К.", handle="anna_k")
    a_phone, a_laptop = dev(services, anna.id, "Телефон"), dev(services, anna.id, "Ноутбук")
    boris = active(services, "Борис", 200000102, limit=2, period="month")
    b_phone = dev(services, boris.id, "Телефон")
    vera = active(services, "Вера", 200000103, limit=2, period="never", tg_name="Вера")
    dev(services, vera.id, "Планшет")

    # ручные блокировки: устройство молча, устройство с уведомлением, пользователь с уведомлением
    services.block_device_manual(a_laptop.id, DeviceBlock.ADMIN_SILENT, False)
    services.block_device_manual(b_phone.id, DeviceBlock.ADMIN_NOTIFIED, True)
    gleb = active(services, "Глеб", 200000104, limit=1)
    dev(services, gleb.id, "Телефон")
    services.block_client_manual(gleb.id, ClientBlock.ADMIN_NOTIFIED, True)
    # пользователь сам заблокировал устройство
    services.block_device_manual(a_phone.id, DeviceBlock.USER, False, actor_tg=200000101)

    # лимиты трафика: устройство превысило свой, пользователь — общий
    dina = active(services, "Дина", 200000105, limit=2)
    d_phone, d_tv = dev(services, dina.id, "Телефон"), dev(services, dina.id, "Телевизор")
    services.set_device_traffic_limit(d_tv.id, 1 << 30)
    egor = active(services, "Егор", 200000106, limit=2, traffic=2 << 30)
    e_phone = dev(services, egor.id, "Телефон")
    services.set_device_traffic_limit(d_phone.id, 8 << 30)       # лимит без превышения
    dump.put(d_phone, 1 << 20, 3 << 20)
    dump.put(d_tv, 0, 0)
    dump.put(e_phone, 0, 0)
    services.poll_traffic()                                     # база счётчиков
    dump.put(d_tv, 600 << 20, 700 << 20)
    dump.put(e_phone, 1500 << 20, 1200 << 20)
    dump.put(d_phone, 50 << 20, 90 << 20)
    services.poll_traffic()
    services.check_traffic_limits()                             # Дина: свой лимит; Егор: доп. квота
    dump.put(e_phone, 1500 << 20 | 60 << 30, 1200 << 20 | 50 << 30)
    services.poll_traffic()
    services.check_traffic_limits()                             # Егор: общий лимит и доп. квота исчерпаны

    # подписки: истекшая (блок по истечению), пауза пользователем, пауза админом, отсрочка
    zhanna = active(services, "Жанна", 200000107, limit=1, period="month")
    dev(services, zhanna.id, "Телефон")
    now = timeutil.now()
    services.set_subscription_dates(zhanna.id, timeutil.shift(now, -40 * 86400), timeutil.shift(now, -3 * 86400))
    services.check_expiry()
    zoya = active(services, "Зоя", 200000108, limit=2, period="year")
    dev(services, zoya.id, "Телефон")
    services.enter_pause(zoya.id, 5)
    igor = active(services, "Игорь", 200000109, limit=1, period="month")
    dev(services, igor.id, "Телефон")
    services.enter_admin_pause(igor.id, 10)
    kira = active(services, "Кира", 200000110, limit=1, period="year")
    dev(services, kira.id, "Телефон")
    services.set_subscription_dates(kira.id, timeutil.shift(now, -363 * 86400), timeutil.shift(now, 2 * 86400))
    assert services.activate_grace(kira.id, 14)[0], "отсрочка не взята"

    # приглашения профилей: неиспользованное, перевыпущенное и «протухшее» (подписка истекла до активации)
    out["invite_pending"] = services.create_client("Лев (ждёт)", 2, "year").invite_code
    stale = services.create_client("Мира (не пришла)", 1, "month")
    services.set_subscription_dates(stale.client_id, timeutil.shift(now, -60 * 86400), timeutil.shift(now, -30 * 86400))
    services.check_expiry()
    regen = services.create_client("Нина (перевыпуск)", 1, "year")
    out["invite_regenerated"] = services.regenerate_invite(regen.client_id)
    # профиль без tg_id с устройством, заведённым админом до активации
    oleg = services.create_client("Олег (ждёт, с устройством)", 2, "year")
    dev(services, oleg.client_id, "Роутер")

    # держатели переданных устройств: двое активировали, одно приглашение ждёт
    v_gift = dev(services, vera.id, "Телефон мамы")
    code = services.make_device_friendly(v_gift.id)
    assert services.activate_friend(code, 200000201, "Мама Веры").ok
    b_gift = dev(services, boris.id, "Ноутбук сына")
    code = services.make_device_friendly(b_gift.id)
    assert services.activate_friend(code, 200000202, "Сын Бориса").ok
    z_gift = dev(services, zoya.id, "Приставка")
    out["friend_pending"] = services.make_device_friendly(z_gift.id)

    # домены условной маршрутизации у профиля
    db.update_client_fields(anna.id, routing_allowed=1)
    services.routing_add_domains(anna.id, "example.org\nexample.net")
    return out


def make_backup(services, monkeypatch, db_path: str) -> list[str]:
    """Копия так, как её делает make_backup() 4.2.0 — с боевыми параметрами
    argon2id (MODERATE: conftest тега их удешевляет, а их нет в файле)."""
    from nacl import pwhash
    from awgbot.util import secrets_util
    monkeypatch.setattr(secrets_util, "_OPS", pwhash.argon2id.OPSLIMIT_MODERATE)
    monkeypatch.setattr(secrets_util, "_MEM", pwhash.argon2id.MEMLIMIT_MODERATE)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    services.backup_set_passphrase(PHRASE)
    return services.make_backup()


# ── наборы ───────────────────────────────────────────────────────────────────

def test_clean(services, tmp_path, monkeypatch):
    inst = Install(tmp_path, monkeypatch)
    real_keys(monkeypatch)
    try:
        first_start(services)
        save("clean", services.db.path, inst)
    finally:
        inst.close()


def test_users(services, tmp_path, monkeypatch):
    inst = Install(tmp_path, monkeypatch)
    real_keys(monkeypatch)
    try:
        first_start(services)
        populate_users(services, monkeypatch)
        paths = make_backup(services, monkeypatch, services.db.path)
        save("users", services.db.path, inst, backup=paths)
    finally:
        inst.close()


def test_big(services, tmp_path, monkeypatch):
    """Порядок величин s13_big_base: база больше 30 МБ — домены списка профиля
    админа помощником стенда тега (tests/lab/pairnode.bloat), плюс сотни профилей."""
    inst = Install(tmp_path, monkeypatch)
    real_keys(monkeypatch)
    try:
        first_start(services)
        for i in range(150):                      # адресов в /24 — на ~250 устройств
            c = active(services, f"Пользователь {i:03d}", 210000000 + i, limit=3, period=("month", "year")[i % 2])
            for k in range(1 + i % 2):
                dev(services, c.id, f"Устройство {k + 1}")
        from tests.lab import pairnode
        monkeypatch.setattr(config, "DB_PATH", services.db.path)
        pairnode.bloat(argparse.Namespace(mb=32))
        save("big", services.db.path, inst)
    finally:
        inst.close()


# ── пара резерва ─────────────────────────────────────────────────────────────

def _pair(services, rsv, monkeypatch, tmp_path, peer_admin: int) -> None:
    """Сопряжение пригласившим путём кода (tests/integration/_reserve_common), второй
    сервер на связи; кворум включён путём этапа ключей (_reserve_quorum.enable);
    журнал данных включён и доставлен (_reserve_jrn_duo.Duo)."""
    from awgbot.domain.services.reserve import compat, dns as dnsmod, inbound, inbound_back, inbound_go, \
        inbound_keep, inbound_recwait, inbound_tgwait, outbound, outbound_forced, outbound_health, outbound_keep, \
        outbound_return, package
    from awgbot.domain.services.reserve.pult import primary as pult_primary
    from awgbot.domain.services.reserve.quorum import keys as qkeys_mod, members as qmem_mod
    from awgbot.util import dnsapi, joinsas
    from tests.integration import _reserve_common as rc
    from tests.integration import _reserve_jrn_duo as duo_mod
    from tests.integration import _reserve_move as rm
    from tests.integration import _reserve_quorum as rq
    from tests.integration.test_reserve_package import LIVE

    monkeypatch.setattr(config, "INSTALLED_VERSION", "4.2.0")
    # сопряжение: приглашение, hello второй стороны, код, pair_ok, pair_admin
    _res, acc, _out = rc.invite_and_hello(services, rsv)
    assert services.reserve_pair_code(joinsas.show(acc.code))["result"] == "ok"
    ok = services.reserve_pair_ok_body()
    acc.secrets = joinsas.unseal(acc.kp, ok["sealed"])
    services.reserve_pair_admin_in({"sealed": joinsas.seal(acc.kp, {"admin_id": peer_admin, "self_host": rc.ADDR_B})})
    assert services.reserve_paired(), "пара не записалась"

    # мир пары (как фикстура mv тега, без прямой строки пары): DNS и часы автоматов — подмены
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(awg, "read_local", lambda path: LIVE, raising=False)
    # конфиг интерфейса для пакета резерва выгружает служба хоста: он — у неё (подставной хост)
    coreclient.caller().awg().put(config.AWG_INTERFACE, LIVE, up=False)
    world = rm.DnsWorld()
    for name in ("read_authoritative", "read_system", "provider_for"):
        monkeypatch.setattr(dnsapi, name, getattr(world, name))
    monkeypatch.setattr(dnsapi, "read_authoritative_ttl", world.read_authoritative_ttl, raising=False)
    clock = rm.Clock()
    stub = types.SimpleNamespace(monotonic=clock.monotonic, time=__import__("time").time)
    for mod in (outbound, outbound_return, outbound_forced, outbound_keep, outbound_health, inbound, inbound_back,
                inbound_go, inbound_keep, inbound_recwait, inbound_tgwait, dnsmod, package, pult_primary):
        monkeypatch.setattr(mod, "time", stub)
    if not services.reserve_keys().get("m"):
        services.reserve_keys_init()
    peer = dict(admin_id=peer_admin, version="4.2.0", caps=list(duo_mod.JCAPS))
    rm.st_in(services, **peer)
    services.db.set_state("last_server_ok", "1")

    # кворум: два шлюза с quo1 у админа, состав и ключи подтверждены вторым сервером
    qclock = rq.Clock()
    ns = types.SimpleNamespace(monotonic=qclock.monotonic, time=qclock.time)
    monkeypatch.setattr(qmem_mod, "time", ns)
    monkeypatch.setattr(qkeys_mod, "time", ns)
    monkeypatch.setattr(services, "reserve_probe_peers_sync", lambda m: None)
    monkeypatch.setattr(services, "reserve_probes_apply", lambda *a, **k: None)
    confs: dict[str, str] = {}
    monkeypatch.setattr(services, "reserve_probe_conf",
                        lambda node, target: confs.setdefault(f"{node}:{target}", rq.probe_conf(node)))
    admin = services.admin_client()
    for slot in (1, 2):
        gw = dev(services, admin.id, f"Шлюз {slot}")
        services.db.gateway_add(gw.id, "awglink" if slot == 1 else f"awglink{slot}", 443 + slot,
                                f"10.99.99.{4 * (slot - 1)}/30", preferred=slot == 1, slot_id=slot)
        services.gwlink_session_opened(slot, "4.2.0", 2, rq.CAPS_QUO)

    def applied() -> None:
        for g in services.db.gateways():
            snap = {"agent_version": "4.2.0", "ts": timeutil.now_iso(), **rq.applied_snap(services)}
            services.gwlink_snapshot_in(int(g.id), snap, 1, True)
    rq.enable(services, applied)
    assert services.reserve_quorum_active(), services.reserve_quorum_off_reasons()

    # журнал данных: захват включён, снимок принят резервом, правки ушли хвостом
    d = duo_mod.Duo(types.SimpleNamespace(svc=services, clock=clock), tmp_path, monkeypatch)
    try:
        d.session(admin_id=peer_admin, version="4.2.0")
        services.reserve_jrn_sync()
        assert services.db.jrn_meta()["capture"] == 1, "захват журнала не включился"
        d.edit("Начальный")
        d.snapshot()
        d.edit("После снимка")
        for _ in range(3):
            clock.advance(61)
            d.tick()
        d.edit("Не подтверждено")                     # хвост, который резерв ещё не подтвердил
    finally:
        d.close()
    del compat


@pytest.mark.parametrize("name,same", [("pair_two_admins", False), ("pair_one_admin", True)])
def test_pair(services, rsv, tmp_path, monkeypatch, name, same):
    from tests.integration import _reserve_common as rc
    inst = Install(tmp_path, monkeypatch)
    real_keys(monkeypatch)
    try:
        first_start(services)
        anna = active(services, "Анна", 200000101, limit=2, tg_name="Анна К.", handle="anna_k")
        dev(services, anna.id, "Телефон")
        boris = active(services, "Борис", 200000102, limit=1)
        dev(services, boris.id, "Ноутбук")
        # то, что фикстура rsv тега положила в кэш настроек до установки, — в conf этой установки
        settings.set_value("app.network.server_host", rc.HOST_A)
        settings.set_value("reserve.ready", True)
        _pair(services, rsv, monkeypatch, tmp_path, ADMIN if same else rc.PEER_ADMIN)
        paths = make_backup(services, monkeypatch, services.db.path) if not same else None
        save(name, services.db.path, inst, backup=paths)
    finally:
        inst.close()


# ── шлюзы ────────────────────────────────────────────────────────────────────

_GW_SNAP = {"bundle": {"lan_mode": "1", "lan_subnets": "192.168.68.0/24", "resolver": "10.9.1.1",
                       "peer_lan_nets": "", "admin_ips": "10.8.1.2"},
            "link_contract": "1", "mark_status": "confirmed", "agent_version": "4.2.0", "awg_generation": 1,
            "egress_ok": True}


def test_gateways(services, tmp_path, monkeypatch):
    """Два слота у админа: сессии канала с возможностями 4.2.0, токены ботов слотов в env,
    имена ботов, снимки, свои списки (канон), копия настроек шлюза 1 (keep1 по каналу)."""
    from tests.integration.test_gwkeep_channel import Agent, Wire
    inst = Install(tmp_path, monkeypatch)
    real_keys(monkeypatch)
    try:
        first_start(services)
        anna = active(services, "Анна", 200000101, limit=2)
        a_phone = dev(services, anna.id, "Телефон")
        services.db.update_client_fields(anna.id, routing_allowed=1)
        admin = services.admin_client()
        lan = {1: "192.168.68.0/24", 2: "192.168.70.0/24"}
        for slot in (1, 2):
            gw = dev(services, admin.id, f"Шлюз {slot}")
            services.db.gateway_add(gw.id, "awglink" if slot == 1 else f"awglink{slot}", 443 if slot == 1 else 8443,
                                    f"10.99.99.{4 * (slot - 1)}/30", preferred=slot == 1, slot_id=slot)
            services.db.gateway_update(slot, lan_subnets=lan[slot], label=("Офис", "Склад")[slot - 1])
            services.set_gw_bot_token(SLOT_TOKENS[slot], slot)
            services.set_gw_bot_identity(slot, f"gw{slot}_example_bot", f"Шлюз {slot}")
            services.gwlink_session_opened(slot, "4.2.0", 2, ("cfg1", "rsv1", "quo1", "keep1", "own1"))
            snap = {**_GW_SNAP, "bundle": {**_GW_SNAP["bundle"], "lan_subnets": lan[slot]},
                    "agent_bot": {"username": f"gw{slot}_example_bot", "name": f"Шлюз {slot}"},
                    "boot_id": f"{slot}" * 36, "ts": timeutil.now_iso()}
            assert services.gwlink_snapshot_in(slot, snap, 1, True)
        # свои списки: правки двух слотов слились в канон, слот 2 подтвердил
        services.gwlink_own_hello_in(1, True)
        services.gwlink_own_hello_in(2, True)
        services.gwlink_own_in(1, "r1", [[1, "example.org", "vpn", False], [2, "example.com", "direct", False]])
        services.gwlink_own_in(2, "r2", [[1, "example.net", "vpn", False]])
        digest, _body = services.gwlink_own_for(services.db.gateway(2))
        services.gwlink_own_ack_in(2, {"ok": True, "hash": digest, "n": 3})
        # копия настроек шлюза 1: агент 4.2.0 прислал блок keep по каналу
        services.slot_dev = services.db.gateway(1).device_id
        agent = Agent(tmp_path, monkeypatch, fresh=False)
        try:
            w = Wire(services, 1, agent, monkeypatch)
            assert w.hello()["reply"] == "keep_ok"
            assert services.gwkeep(1).get("hash"), "копия настроек слота 1 не легла"
        finally:
            agent.close()
        # РФ-доступ пользователю через шлюз
        services.db.update_device_fields(a_phone.id, routing_on=1)
        services.reconcile_routing()
        services.routing_cold_start()
        for _ in range(services._RT_UP_STREAK):       # такты живости слотов (как _settled в тестах тега)
            services.routing_liveness_tick()
        assert services.active_gateway() is not None, "активный слот не выбран"
        save("gateways", services.db.path, inst)
    finally:
        inst.close()


def test_gateway_host(services, tmp_path, monkeypatch, fake_bot):
    """База и env агента шлюза 4.2.0: первый старт, первая панель админу, копия
    настроек ушла серверу (keep1), документ канала с почтой: отказ «оставить
    своё» (gwcfg_keep) и висящий вопрос о новом значении (gwcfg_pending, gwcfg_wait).
    Сервер слота — `services` теста, в набор не идёт."""
    from tests.integration.test_gwkeep_channel import Agent, Wire
    from tests.unit import test_gw_cfg_apply as ap
    from tests.unit.test_gw_cfg_decide import OWN
    from awgbot.bot.handlers.gateway import panel
    from awgbot.infra import mail as mailmod
    inst = Install(tmp_path, monkeypatch, role="gateway", bot_token=SLOT_TOKENS[1])
    real_keys(monkeypatch)
    try:
        # сервер AWG этого шлюза (только собеседник канала)
        admin_id = services.ensure_admin_client()
        services.slot_dev = services.add_device(admin_id, "Шлюз 1").device_id
        services.db.gateway_add(services.slot_dev, "awglink", 443, "10.99.99.0/30", slot_id=1)

        host = ap._Host(tmp_path, monkeypatch)
        agent = Agent(tmp_path, monkeypatch, fresh=True)          # первый старт: first_start_note(True)
        try:
            gs = agent.s
            gs.adopt_installed_digest()
            gs.join_finish_start("gw1_example_bot")
            # монитор хоста — подмена, как в test_gateway_handlers тега: линк поднят
            from awgbot.domain.gateway.monitor import GwStatus
            monkeypatch.setattr(gs, "cached_status", lambda max_age: GwStatus(link_up=True, handshake_age=5.0))
            asyncio.run(panel.send_first_panel(fake_bot, gs))
            w = Wire(services, 1, agent, monkeypatch)
            w.hello()
            monkeypatch.setattr(mailmod, "check_imap", lambda acc, timeout=15.0: None)
            monkeypatch.setattr(mailmod, "check_smtp", lambda acc, timeout=15.0: None)
            gs.email_save(OWN["login"], OWN["password"], OWN["imap_host"], OWN["imap_port"],
                          OWN["smtp_host"], OWN["smtp_port"])
            gs.apply_cfg(ap._doc(gen=7, mail=ap.MAIL))
            assert gs.cfg_answer("mail", False)["ok"], "вопрос о почте не был задан"
            gs.apply_cfg(ap._doc(gen=8, mail={**ap.MAIL, "imap_host": "imap2.example.org"}))
            assert gs.cfg_pending() and gs.cfg_wait() and gs.cfg_keep(), \
                (gs.cfg_pending(), gs.cfg_wait(), gs.cfg_keep())
            assert agent.db.get_state("gw_first_panel_sent") == "1", "первая панель не отмечена"
            del host
            save("gateway_host", agent.db.path, inst)
        finally:
            agent.close()
    finally:
        inst.close()
