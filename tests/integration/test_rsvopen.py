"""Процесс открытия на резерве (tools/rsvopen.py): пакет основы + точки ключа
кворума с ящиком, или код с точкой и ящиком кода, или K → хранилище гостя, клон, запись DNS, ожидание факта, отметка «ставь
вебхук».

Скрипт зоны и провайдер DNS подменены (`rsvzone.store/take`, `dnsapi`);
хранилище и каталог состояния — временные. Входной JSON — через подставной
stdin, строки хода — через stdout, ход для бота резерва — `open.status`.

Цена ошибки: процесс, оставивший ключ, точку, ящик или токен основы в stdout или в
`open.status`, — журнал юнита и чат бота резерва читает чужой администратор;
отметка «ставь вебхук» раньше факта записи — гость отвечает в
Telegram, пока записью DNS всё ещё владеет основа (два бота на один токен);
процесс, повисший без ответа или завершённый «успешно» после отказа, — человек
в аварию смотрит на крутящийся экран; открытие из старого пакета поверх
свежего `rep.bin` — профили, заведённые на резерве за время обслуживания,
пропадают после перезагрузки резерва.
"""
from __future__ import annotations

import io
import json
import os
import sqlite3
import stat
import sys
import types
from pathlib import Path

import pytest

from awgbot.common import config
from awgbot.infra import rsvzone
from awgbot.infra.rsvproc import record as rsvrecord
from awgbot.util import dnsapi, rsvkeys
from awgbot.util.rsvpkg import bot as pkgbot, seal, vpn as pkgvpn
from tests import pkg4kit
from tools import rsvopen

pytestmark = pytest.mark.integration

TOKEN = pkg4kit.TOKEN
ADMIN = 77                                                    # администратор реплики — участник с этой привязкой
PRIV = "DUMMY-private-key-not-printed"


def _b64(n: int) -> str:
    import base64
    return base64.b64encode(bytes([n]) * 32).decode()


LIVE = f"""[Interface]
PrivateKey = {_b64(1)}
Address = 10.8.1.1/24
ListenPort = 51820
MTU = 1376
Jc = 4
Jmin = 10
Jmax = 50
S1 = 20
S2 = 30
H1 = 100-200
H2 = 500000100-500000900
H3 = 1000000100-1000090000
H4 = 1500000100-1999999999

[Peer]
PublicKey = {_b64(2)}
AllowedIPs = 10.8.1.2/32
"""
DNS = {"provider": "cloudflare", "name": "vpn.example.net", "token": "DUMMY-cf-token", "zone": "example.net"}


def _replica(tmp_path: Path, names=("Аня",)) -> bytes:
    from awgbot.infra.db import Database
    db = Database(str(tmp_path / "src.db"))
    db.init_schema()
    for i, name in enumerate(names):
        cid = db.create_client(name, 3, "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00", f"INV{i}")
        db.activate_client(cid, 9000 + i)
    pkg4kit.with_admin(db, ADMIN)
    path = db.path
    db.close()
    return pkgbot.replica(path)


class Box:
    """Всё окружение процесса открытия: ключи, пакет, хранилище, подмены."""

    def __init__(self, tmp_path, monkeypatch, capsys):
        self.tmp, self.mp, self.capsys = tmp_path, monkeypatch, capsys
        self.m_gen = 2
        self.m, self.k = rsvkeys.new_master(), seal.new_k()
        self.q = rsvkeys.QuorumGen.new(1, 2)                  # многочлен ключа кворума (порог 2)
        self.c = rsvkeys.CodeGen.new(1)                       # прямая аварийного ключа
        self.replica = _replica(tmp_path)
        self.run_dir, self.var_dir, self.state_dir = tmp_path / "run", tmp_path / "var", tmp_path / "state"
        self.calls: list[tuple] = []
        self.fact = True
        self.record_error: Exception | None = None
        self.take_error: Exception | None = None
        self.store_error: Exception | None = None
        self.store_sizes: list[int] = []
        self.at_fact_wait: dict = {}
        mp = monkeypatch
        mp.setattr(config, "DATA_DIR", tmp_path / "data")
        for name, val in (("RUN_DIR", self.run_dir), ("VAR_DIR", self.var_dir), ("STATE_DIR", self.state_dir),
                          ("OPEN_STATUS", self.state_dir / "open.status"), ("REP_PATH", self.var_dir / "rep.bin"),
                          ("K_FILE", self.run_dir / "k"), ("WEBHOOK_FILE", self.run_dir / "webhook.json"),
                          ("TG_POOL_FILE", self.run_dir / "tg_pool.json"), ("TG_TAKE_FILE", self.run_dir / "tg_take"),
                          ("HOOK_FOREIGN_FILE", self.run_dir / "hook_foreign"),
                          ("HOOK_SET_FILE", self.run_dir / "hook_set")):
            mp.setattr(rsvzone, name, val)
        mp.setattr(rsvzone, "store", self._store)
        mp.setattr(rsvzone, "take", self._take)
        mp.setattr(rsvopen, "_make_cert", self._cert)
        mp.setattr(rsvopen, "set_record", self._set_record)
        mp.setattr(rsvopen, "wait_fact", self._wait_fact)
        # исход смены записи неизвестен: авторитетный сервер и часы процесса — подставные
        self.t = 0.0
        self.sleeps: list[float] = []
        self.auth: list[str] = []                             # что отдаёт авторитетный сервер
        self.auth_from: float | None = None                   # с этой секунды часов процесса — адрес цели
        self.auth_reads: list[float] = []
        self.applied_on_error = False                         # провайдер принял правку, а ответ не дошёл
        clock = types.SimpleNamespace(monotonic=lambda: self.t, sleep=self._sleep)
        mp.setattr(rsvopen, "time", clock)
        mp.setattr(rsvrecord, "time", clock)
        mp.setattr(dnsapi, "read_authoritative", self._read_auth)
        self.write_package()

    # подмены
    def _store(self, size_mb: int = 0):
        if self.store_error:
            raise self.store_error
        self.run_dir.mkdir(parents=True, exist_ok=True)
        for sub in ("data", "conf", "awg"):
            (self.run_dir / sub).mkdir(exist_ok=True)
        self.calls.append(("store",))
        self.store_sizes.append(size_mb)

    def _take(self, conf, **kw):
        if self.take_error:
            raise self.take_error
        self.calls.append(("take", conf, kw))
        return "take: ok"

    @staticmethod
    def _cert(self_host, out_dir):
        key, crt = os.path.join(out_dir, "webhook.key"), os.path.join(out_dir, "webhook.crt")
        for p in (key, crt):
            Path(p).write_text("DUMMY-cert-file")
        return key, crt

    def _set_record(self, dns, ip):
        self.calls.append(("set_record", dict(dns), ip))
        self.at_set_record = rsvzone.open_status().get("step")
        if self.record_error:
            if self.applied_on_error:
                self.auth = [ip]
            raise self.record_error

    def _sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t += s

    def _read_auth(self, name, timeout=3.0):
        self.auth_reads.append(self.t)
        if self.auth_from is not None and self.t >= self.auth_from:
            return ["203.0.113.20"]
        return list(self.auth)

    def _wait_fact(self, name, ip, budget_s=0):
        self.at_fact_wait = {"tg_take": rsvzone.TG_TAKE_FILE.exists(), "step": rsvzone.open_status().get("step")}
        self.calls.append(("wait_fact", name, ip))
        return self.fact

    # пакет
    def write_package(self, *, pkg_gen=5, parts=None, token=TOKEN, dns=DNS, k=None, m=None, lists=None, db=None,
                      no_db=False):
        """Пакет в reserve/guest.pkg; реплика — двоичной частью `db` (по умолчанию — своя;
        no_db — пакет без этой части)."""
        iface = pkgvpn.build([("awg0", LIVE)], admin=["10.8.1.2"], dns=["10.8.1.1"], upstreams=["198.51.100.53"],
                             tz="Asia/Yekaterinburg")
        db = self.replica if db is None else db
        parts = parts or pkg4kit.parts(iface, conf={"limits": {"limits": {"default_days": 5}},
                                                    "app": {"client_config": {"server_name": "Альфа"}}},
                                       app_guest={"network": {"server_host": "203.0.113.7", "server_port": 51820},
                                                  "awg": {"protocol_id": 2}}, token=token, lists=lists)
        blob = seal.seal(parts, k=k or self.k, m=m or self.m, pkg_gen=pkg_gen,
                         m_gen=self.m_gen, dns=dns, blobs=None if no_db else {seal.DB_PART: db})
        path = config.DATA_DIR / "reserve" / "guest.pkg"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(blob)
        self.blob = blob
        return blob

    # вход
    def points(self, *slots) -> dict:
        """Вход по точкам: точка резерва многочлена + точки шлюзов слотов, ящик кворума."""
        pts = [self.q.reserve_point()] + [self.q.gateway_point(s) for s in slots]
        return {"qpoints": [[x, y.hex()] for x, y in pts], "qbox": self.q.qbox(self.m).hex()}

    def by_code(self, code: str | None = None) -> dict:
        """Вход по коду: код, точка резерва прямой `Mc`, ящик кода."""
        x, y = self.c.reserve_point()
        return {"code": self.c.code() if code is None else code, "cpoint": [x, y.hex()], "cbox": self.c.cbox(self.m).hex()}

    def open(self, **data) -> int:
        data.setdefault("target_ip", "203.0.113.20")
        data.setdefault("webhook_port", 443)
        data.setdefault("self_host", "203.0.113.20")
        self.mp.setattr(sys, "stdin", io.StringIO(json.dumps(data)))
        self.capsys.readouterr()
        rc = rsvopen.main()
        self.out = self.capsys.readouterr().out
        return rc

    def open_awaiting(self, second, *, budget_s: float = 5.0, **data) -> int:
        """Переезд кнопкой: вход `await_k` первой строкой в трубу, как пишет бот
        резерва; `second(eph_pub, oid)` — что бот пишет второй строкой, когда
        процесс дал разовый ключ: (строка | None, закрыть ли трубу). Срок
        ожидания конверта — `budget_s` (в жизни K_WAIT_S)."""
        import threading
        import time
        data.setdefault("target_ip", "203.0.113.20")
        data.setdefault("webhook_port", 443)
        data.setdefault("self_host", "203.0.113.20")
        data["await_k"] = True
        r, w = os.pipe()
        reader = os.fdopen(r, "r")
        self.mp.setattr(sys, "stdin", reader)
        os.write(w, (json.dumps(data) + "\n").encode())
        real = rsvopen.await_sealed_k
        self.mp.setattr(rsvopen, "await_sealed_k", lambda gen, budget_s=budget_s: real(gen, budget_s=budget_s))
        self.eph_status: dict = {}
        state = {"open": True}

        def feed():
            deadline = time.monotonic() + 5
            st: dict = {}
            while time.monotonic() < deadline:
                st = rsvzone.open_status()
                if st.get("step") == "eph" or st.get("step") == "fail":
                    break
                time.sleep(0.01)
            self.eph_status = dict(st)
            if st.get("step") != "eph":
                return
            line, close = second(bytes.fromhex(str(st.get("eph") or "")), str(st.get("oid") or ""))
            if line is not None:
                os.write(w, (line + "\n").encode())
            if close:
                state["open"] = False
                os.close(w)
        t = threading.Thread(target=feed, daemon=True)
        t.start()
        self.capsys.readouterr()
        try:
            rc = rsvopen.main()
        finally:
            t.join(5)
            if state["open"]:
                os.close(w)
            reader.close()
        self.out = self.capsys.readouterr().out
        return rc

    @property
    def steps(self) -> list[str]:
        return [ln.split()[0] for ln in self.out.splitlines() if ln.strip()]

    def kinds(self) -> list[str]:
        return [c[0] for c in self.calls]


@pytest.fixture()
def box(tmp_path, monkeypatch, capsys):
    return Box(tmp_path, monkeypatch, capsys)


STEPS_OK = ["m", "k", "parts", "store", "clone_up", "record_try", "record_set", "record_fact", "done"]


# ── успех ────────────────────────────────────────────────────────────────────

def test_quorum_points_open_the_package_set_the_record_wait_for_the_fact_and_only_then_mark_the_webhook(box):
    assert box.open(**box.points(1), dns=None) == 0, box.out
    assert box.steps == STEPS_OK, box.out
    assert box.kinds() == ["store", "take", "set_record", "wait_fact"]
    assert box.at_fact_wait["tg_take"] is False, "вебхук отмечен раньше факта записи"
    assert rsvzone.TG_TAKE_FILE.exists(), "после факта записи вебхук не отмечен"
    st = rsvzone.open_status()
    assert st["step"] == "done"
    rec = [c for c in box.calls if c[0] == "set_record"][0]
    assert rec[2] == "203.0.113.20" and rec[1]["provider"] == "cloudflare" and rec[1]["token"] == "DUMMY-cf-token", \
        "конверт DNS не раскрыт ключом M"


def test_the_emergency_code_with_the_code_point_and_box_opens_the_package_too(box):
    assert box.open(**box.by_code()) == 0, box.out
    assert box.steps == STEPS_OK


def test_a_given_k_opens_without_m_and_needs_the_dns_from_the_input(box):
    assert box.open(k=box.k.hex(), dns=DNS) == 0, box.out
    assert box.steps == ["k_given", "parts", "store", "clone_up", "record_try", "record_set", "record_fact", "done"]
    assert [c for c in box.calls if c[0] == "set_record"][0][1]["name"] == "vpn.example.net"


def test_a_given_k_without_dns_in_the_input_changes_no_record_and_still_opens(box):
    assert box.open(k=box.k.hex()) == 0, box.out
    assert "set_record" not in box.kinds() and box.steps[-1] == "done"
    st = rsvzone.open_status()
    assert st["step"] == "done" and st.get("record") == "skipped"


@pytest.mark.parametrize("extra", [{"set_record": False}, {"target_ip": ""}])
def test_when_the_record_is_not_ours_to_change_the_process_ends_without_dns_and_without_webhook_mark(box, extra):
    assert box.open(**box.points(1), **extra) == 0, box.out
    assert "set_record" not in box.kinds() and not rsvzone.TG_TAKE_FILE.exists()
    assert box.steps[-1] == "done"


def test_the_webhook_mark_for_a_button_move_is_put_without_waiting_for_a_record(box):
    assert box.open(k=box.k.hex(), tg_take=True) == 0, box.out
    assert rsvzone.TG_TAKE_FILE.exists()


# ── что легло в хранилище ────────────────────────────────────────────────────

def test_the_store_gets_env_conf_base_key_webhook_and_pool_with_private_rights(box):
    assert box.open(**box.points(1), tg_pool=["198.51.100.0/24"], set_record=False) == 0, box.out
    run = box.run_dir
    assert (run / "env").read_text() == f"BOT_TOKEN={TOKEN}\nADMIN_ID={ADMIN}\n"
    assert (run / "data" / "bot.db").read_bytes() == box.replica
    assert rsvzone.K_FILE.read_text() == box.k.hex()
    import yaml
    app = yaml.safe_load((run / "conf" / "app.yaml").read_text())
    assert app["guest"] is True and app["role"] == "client"
    assert app["awg"]["interface"] == "awg0" and app["awg"]["conf_dir"] == str(run / "awg") and app["awg"]["protocol_id"] == 2
    assert app["network"]["server_host"] == "203.0.113.7" and app["network"]["server_port"] == 51820, "адрес основы для ссылок пользователей — из пакета"
    assert app["client_config"]["server_name"] == "Альфа"
    assert app["routing"]["dnsmasq_conf"] == str(run / "dnsmasq-rf.conf") and app["routing"]["dnsmasq_service"] == "awg-bot-guest-dns"
    assert app["timezone"] == "Asia/Yekaterinburg"
    assert yaml.safe_load((run / "conf" / "limits.yaml").read_text()) == {"limits": {"default_days": 5}}
    wh = json.loads(rsvzone.WEBHOOK_FILE.read_text())
    assert wh["port"] == 443 and wh["host"] == "203.0.113.20" and len(wh["path"]) >= 20 and len(wh["secret"]) >= 30
    assert json.loads(rsvzone.TG_POOL_FILE.read_text()) == {"pool": ["198.51.100.0/24"]}
    for p in (run / "env", run / "data" / "bot.db", rsvzone.K_FILE, rsvzone.WEBHOOK_FILE, run / "conf" / "app.yaml"):
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600, f"{p.name}: права {oct(os.stat(p).st_mode)}"


def test_the_store_is_sized_by_the_base_before_it_is_written_and_again_at_take(box, monkeypatch):
    """Бот резерва знает только размер сжатого пакета: хранилище под настоящую базу растит
    процесс открытия — до записи базы и при --take по базе после журнала (скрипт
    перемонтирует tmpfs). Размер в 32 МБ на любой базе — база основы больше ~30 МБ в
    хранилище не влезала, аварийный переезд срывался «нет места»."""
    seen = []
    real = box._store
    monkeypatch.setattr(rsvzone, "store_mb", lambda n: 1000 + n)     # видно, от какого размера посчитано
    monkeypatch.setattr(rsvzone, "store", lambda size_mb=0: seen.append(
        (size_mb, (box.run_dir / "data" / "bot.db").exists())) or real(size_mb))
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    assert seen == [(1000 + len(box.replica), False)], "хранилище не выросло под базу до её записи"
    kw = [c for c in box.calls if c[0] == "take"][0][2]
    db_size = (box.run_dir / "data" / "bot.db").stat().st_size
    assert kw["store_size_mb"] == 1000 + db_size, kw
    assert kw["memory_mb"] == rsvzone.guest_memory_mb(db_size), "потолок гостя не покрывает его хранилище"


def test_the_webhook_path_and_secret_are_new_each_time(box):
    box.open(**box.points(1))
    first = json.loads(rsvzone.WEBHOOK_FILE.read_text())
    box.open(**box.points(1))
    second = json.loads(rsvzone.WEBHOOK_FILE.read_text())
    assert (first["path"], first["secret"]) != (second["path"], second["secret"])


def test_the_pool_of_the_store_is_the_hosts_firewall_pool_when_the_input_has_none(box, monkeypatch):
    """Слушатель вебхука и DNAT хоста обязаны пускать одни и те же адреса: пул
    хранилища — тот, что рисует файервол хоста резерва."""
    from awgbot.infra import nftguard
    monkeypatch.setattr(nftguard, "tg_pool", lambda: ["149.154.160.0/20", "91.108.4.0/22", "198.51.100.0/24"])
    box.open(**box.points(1), set_record=False)
    assert json.loads(rsvzone.TG_POOL_FILE.read_text())["pool"] == ["149.154.160.0/20", "91.108.4.0/22", "198.51.100.0/24"]


def test_without_any_pool_the_core_of_telegram_is_used(box, monkeypatch):
    from awgbot.infra import nftguard
    monkeypatch.setattr(nftguard, "tg_pool", lambda: (_ for _ in ()).throw(OSError("нет")))
    box.open(**box.points(1), set_record=False)
    assert json.loads(rsvzone.TG_POOL_FILE.read_text())["pool"] == list(rsvopen.DEFAULT_TG_POOL)


def test_the_clone_is_started_from_the_checked_part_without_hooks_and_with_the_zone_fields(box):
    box.open(**box.points(1), channel_port=8789)
    _kind, clone, kw = [c for c in box.calls if c[0] == "take"][0]
    from awgbot.core.zone.ops import render_clone
    conf = render_clone(clone)                            # тот текст, что core отдаст скрипту вводом
    assert "PostUp" not in conf and "DNS =" not in conf and f"PrivateKey = {_b64(1)}" in conf, conf
    assert "MTU = 1376" in conf and "H4 = 1500000100-1999999999" in conf and "AllowedIPs = 10.8.1.2/32" in conf, conf
    assert (clone.name, clone.addr, kw["dns"], kw["upstreams"], kw["admin"], kw["channel_port"]) == (
        "awg0", "10.8.1.1/24", ["10.8.1.1"], ["198.51.100.53"], ["10.8.1.2"], 8789)
    assert list(kw["extras"]) == [], "у основы с одним интерфейсом — без вторых клонов"


def test_a_stale_webhook_mark_from_an_earlier_opening_is_removed_before_the_new_one(box):
    box.run_dir.mkdir(parents=True)
    rsvzone.TG_TAKE_FILE.write_text("1")
    box.open(**box.points(1), set_record=False)
    assert not rsvzone.TG_TAKE_FILE.exists(), "отметка прежнего открытия разрешила бы вебхук до факта"


def test_a_foreign_webhook_mark_of_an_earlier_episode_is_removed_with_the_new_storage(box):
    """Отметка «вебхук не здесь» прошлого эпизода в новом держала бы гость немым."""
    box.run_dir.mkdir(parents=True)
    rsvzone.HOOK_FOREIGN_FILE.write_text("2026-11-01T10:00:00+05:00")
    box.open(**box.points(1), set_record=False)
    assert not rsvzone.HOOK_FOREIGN_FILE.exists()


def test_the_webhook_was_set_mark_of_an_earlier_episode_is_removed_with_the_new_storage(box):
    """Отметка «вебхук ставил» прошлого эпизода: новый гость спросил бы Telegram, увидел вебхук
    не у себя (он у основы — переезд только начат) и не взял бы бота вовсе."""
    box.run_dir.mkdir(parents=True)
    rsvzone.HOOK_SET_FILE.write_text("2026-11-01T10:00:00+05:00")
    box.open(**box.points(1), set_record=False)
    assert not rsvzone.HOOK_SET_FILE.exists()


# ── ничего открытого наружу ──────────────────────────────────────────────────

def test_neither_stdout_nor_the_status_file_carries_keys_points_boxes_tokens_or_the_code(box):
    pts, bc = box.points(1), box.by_code()
    secrets_ = [box.k.hex(), box.m.hex(), TOKEN, _b64(1), "DUMMY-cf-token", bc["code"], bc["cpoint"][1], bc["cbox"],
                pts["qpoints"][0][1], pts["qpoints"][1][1], pts["qbox"], box.q.mq.hex(), box.c.mc.hex()]
    variants = [dict(**pts, dns=None), dict(**bc), dict(k=box.k.hex(), dns=DNS),
                dict(qpoints=[[1, "00" * 16], [2, "11" * 16]], qbox=pts["qbox"])]
    for data in variants:
        box.open(**data)
        status = (box.state_dir / "open.status").read_text()
        for text in (box.out, status):
            leaked = [x for x in secrets_ if x in text]
            assert not leaked, f"в выводе {sorted(data)}: {leaked}\n{text}"


def test_every_fail_line_is_one_line_without_a_stack_trace(box):
    box.open(qpoints=[[1, "00" * 16], [2, "00" * 16]], qbox="00" * rsvkeys.BOX_LEN)
    lines = box.out.splitlines()
    assert len(lines) == 1 and lines[0].startswith("fail ") and "Traceback" not in box.out


# ── отказы ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("data, word", [
    ({}, "нет ни точек"),
    ({"qpoints": [[1, "00" * 16]], "qbox": "00" * 56}, "мало или они одной точки"),
    ({"qpoints": [[1, "zz"], [2, "00" * 16]], "qbox": "00" * 56}, "точка не того вида"),
    ({"qpoints": [[0, "00" * 16], [2, "00" * 16]], "qbox": "00" * 56}, "точка не того вида"),
    ({"qpoints": [[300, "00" * 16], [2, "00" * 16]], "qbox": "00" * 56}, "точка не того вида"),
    ({"qpoints": [[1, "00" * 16], [1, "11" * 16]], "qbox": "00" * 56}, "одной точки"),
    ({"qpoints": [[1, "00" * 16], [2, "00" * 15]], "qbox": "00" * 56}, "ключ кворума не собрался"),
    ({"qpoints": [[1, "00" * 16], [2, "11" * 16]], "qbox": "00" * 56}, "ключ кворума не собрался"),
    ({"code": "не код", "cpoint": [1, "00" * 16], "cbox": "00" * 56}, "аварийный код"),
    ({"shares": [[1, "00" * 16], [2, "11" * 16]]}, "нет ни точек"),
    ({"share": [1, "00" * 16], "code": "AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA"}, "нет ни точек"),
    ({"code": "AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA", "cpoint": [1, "00" * 16]}, "нет ни точек"),
    ({"k": "zz"}, "не hex"),
    ({"k": "11" * 5}, "не той длины"),
])
def test_unusable_key_material_is_a_clean_failure_before_anything_is_touched(box, data, word):
    assert box.open(**data) == 1
    assert box.steps == ["fail"] and word in box.out, box.out
    assert box.calls == [], "до разбора ключей зона уже тронута"
    assert not box.run_dir.exists() and not rsvzone.TG_TAKE_FILE.exists()
    st = rsvzone.open_status()
    assert st["step"] == "fail" and word in st["reason"]
    assert st.get("pre_m") == "1", f"отказ до сборки M без признака pre_m в итоге: {st}"


def test_boxes_of_another_m_do_not_open_the_package(box):
    """Ящики прежнего поколения `M` (резерв не получил новые qkeys): `M` собирается, но не
    тот — пакет нового поколения не открыт, зона не тронута. `M` при этом собран —
    признака `pre_m` в итоге нет: резерв скажет основе о возможно известном ключе."""
    old_m = rsvkeys.new_master()
    pts = box.points(1)
    assert box.open(qpoints=pts["qpoints"], qbox=box.q.qbox(old_m).hex()) == 1
    assert "ключ пакета" in box.out and box.calls == []
    assert rsvzone.open_status().get("pre_m") == "", rsvzone.open_status()
    x, y = box.c.reserve_point()
    assert box.open(code=box.c.code(), cpoint=[x, y.hex()], cbox=box.c.cbox(old_m).hex()) == 1
    assert "ключ пакета" in box.out and box.calls == []
    assert rsvzone.open_status().get("pre_m") == "", rsvzone.open_status()


def test_a_code_of_another_generation_does_not_open_the_package(box):
    """Код прежней прямой `Mc` (сменённый) с точкой и ящиком текущей — отказ, зона не тронута."""
    other = rsvkeys.CodeGen.new(9)
    assert box.open(**box.by_code(other.code())) == 1
    assert "аварийный код" in box.out and box.calls == []


def test_a_mistyped_code_is_refused_with_its_own_message(box):
    code = box.c.code()
    bad = code[:-1] + ("0" if code[-1] != "0" else "1")
    assert box.open(**box.by_code(bad)) == 1
    assert "аварийный код" in box.out
    assert rsvzone.open_status().get("pre_m") == "1", "код не подошёл — M не собран, а признака pre_m нет"


def test_a_k_that_is_not_the_key_of_the_package_fails_on_the_parts(box):
    assert box.open(k=seal.new_k().hex()) == 1
    assert "часть" in box.out and box.calls == []


def test_a_missing_package_fails_without_a_trace(box):
    (config.DATA_DIR / "reserve" / "guest.pkg").unlink()
    assert box.open(**box.points(1)) == 1
    assert "пакета нет" in box.out


def test_a_damaged_package_fails_on_the_header(box):
    path = config.DATA_DIR / "reserve" / "guest.pkg"
    blob = bytearray(path.read_bytes())
    blob[200] ^= 1
    path.write_bytes(bytes(blob))
    assert box.open(**box.points(1)) == 1
    assert "пакет:" in box.out and box.calls == []


@pytest.mark.parametrize("raw", ["", "{oops", "[1, 2]", "null"])
def test_a_garbage_input_is_a_clean_failure(box, monkeypatch, raw):
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw))
    box.capsys.readouterr()
    rc = rsvopen.main()
    out = box.capsys.readouterr().out
    assert rc == 1 and out.startswith("fail "), out


def test_a_package_without_the_settings_parts_fails(box):
    box.write_package(parts={"vpn": pkgvpn.build([("awg0", LIVE)], admin=[], dns=[], upstreams=[], tz="")})
    assert box.open(**box.points(1)) == 1 and "нет части conf.agent" in box.out and box.calls == []


def test_a_package_with_a_vpn_part_that_does_not_pass_the_check_fails_before_the_zone(box):
    bad = pkgvpn.build([("awg0", LIVE)], admin=[], dns=[], upstreams=[], tz="")
    bad["ifaces"][0]["obf"] = {"PostUp": "rm -rf /"}
    box.write_package(parts=pkg4kit.parts(bad))
    assert box.open(**box.points(1)) == 1 and box.calls == []


@pytest.mark.parametrize("token", ["", None], ids=["empty", "absent"])
def test_a_package_without_a_token_fails_and_the_clone_is_not_started(box, token):
    if token is None:
        iface = pkgvpn.build([("awg0", LIVE)], admin=[], dns=[], upstreams=[], tz="")
        box.write_package(parts={**pkg4kit.parts(iface), "conf.bot": {}})
    else:
        box.write_package(token=token)
    assert box.open(**box.points(1)) == 1
    assert "токена" in box.out and "take" not in box.kinds()
    assert not rsvzone.TG_TAKE_FILE.exists()


def test_a_package_without_the_base_part_fails_before_the_zone(box):
    """Формат 2: база — двоичная часть `db`; её нет (в том числе пакет, где база ехала бы
    внутри части бота) — отказ до хранилища, а не гость без базы."""
    box.write_package(no_db=True)
    assert box.open(**box.points(1)) == 1 and "нет части db" in box.out and box.calls == [], box.out


def test_an_empty_replica_fails(box):
    box.replica = b""
    box.write_package()
    assert box.open(**box.points(1)) == 1 and "реплика пуста" in box.out


@pytest.mark.parametrize("which", ["store_error", "take_error"])
def test_a_zone_failure_is_reported_with_its_reason_and_no_record_is_touched(box, which):
    setattr(box, which, rsvzone.ZoneError("клон не создался"))
    assert box.open(**box.points(1)) == 1
    assert box.out.strip().splitlines()[-1] == "fail зона: клон не создался"
    assert "set_record" not in box.kinds() and not rsvzone.TG_TAKE_FILE.exists()
    assert rsvzone.open_status()["step"] == "fail"


def test_a_failed_record_update_is_a_failure_and_the_webhook_is_not_marked(box):
    """Явный отказ провайдера — исход известен: срыв сразу, без ожидания факта."""
    box.record_error = dnsapi.Refused("токен не принят")
    assert box.open(**box.points(1)) == 1
    assert rsvzone.open_status()["reason"] == "ошибка DNS-провайдера: токен не принят" and "record" not in rsvzone.open_status()
    assert box.auth_reads == [] and box.sleeps == [], "явный отказ ждёт предел"
    assert "wait_fact" not in box.kinds() and not rsvzone.TG_TAKE_FILE.exists()


def test_an_unclear_failure_waits_for_the_fact_until_the_limit(box):
    """Ошибка без явного отказа (DnsError: 5xx, ответ не разобран) — исход неизвестен: факта нет за предел — срыв."""
    box.record_error = dnsapi.DnsError("Cloudflare ответил не JSON (код 502)")
    assert box.open(**box.points(1)) == 1
    assert "обновление DNS-записи не подтвердилось за 5 мин" in box.out and "код 502" in box.out
    assert sum(box.sleeps) == pytest.approx(300) and not rsvzone.TG_TAKE_FILE.exists()


# настоящий set_record (Box подменяет его) — для явных отказов провайдеров через их http
_REAL_SET_RECORD = rsvopen.set_record
_DUCK = {"provider": "duckdns", "name": "myvpn.duckdns.org", "token": "DUMMY-duck"}
_DYN = {"provider": "dyndns2", "name": "vpn.example.net", "server": "dyn.example.net", "user": "me", "token": "DUMMY-dyn"}
_DPL = {"provider": "digitalplat", "name": "vpn.example.net", "token": "DUMMY-dp_live"}
_CF401 = (401, json.dumps({"success": False, "errors": [{"code": 10000, "message": "Authentication error"}]}))
_DP401 = (401, json.dumps({"success": False, "error": {"code": "unauthorized", "message": "Invalid API key"}}))


@pytest.mark.parametrize("cfg, resp, refused", [
    (DNS, _CF401, True),                                      # Cloudflare: 401 с телом API
    (DNS, (404, json.dumps({"success": False, "errors": [{"message": "Not found"}]})), True),
    (DNS, (502, "<html>Bad gateway</html>"), False),          # 5xx без тела API — исход неизвестен
    (_DPL, _DP401, True),                                     # DigitalPlat: неверный ключ
    (_DPL, (503, json.dumps({"success": False, "error": {"message": "busy"}})), False),
    (_DUCK, (200, "KO"), True),                               # DuckDNS: «KO»
    (_DUCK, (500, ""), False),
    (_DYN, (200, "badauth"), True),                           # DynDNS2: коды отказа протокола
    (_DYN, (200, "nohost"), True),
    (_DYN, (200, "abuse"), True),
    (_DYN, (200, "911"), False),                              # сбой у провайдера — исход неизвестен
], ids=["cf-401", "cf-404", "cf-502", "dp-401", "dp-503", "duck-KO", "duck-500", "dyn-badauth", "dyn-nohost",
        "dyn-abuse", "dyn-911"])
def test_an_explicit_provider_refusal_fails_at_once_and_an_unclear_one_waits(box, monkeypatch, cfg, resp, refused):
    from awgbot.util.dnsapi import common
    monkeypatch.setattr(rsvopen, "set_record", _REAL_SET_RECORD)
    mod = dnsapi.PROVIDERS[cfg["provider"]]
    monkeypatch.setattr(mod, "http", lambda *a, **k: resp)
    monkeypatch.setattr(common, "http", lambda *a, **k: resp)
    box.write_package(dns=dict(cfg))
    assert box.open(**box.points(1)) == 1
    st = rsvzone.open_status()
    assert st["step"] == "fail" and "record" not in st, st
    if refused:
        assert st["reason"].startswith("ошибка DNS-провайдера: ") and box.sleeps == [] and box.auth_reads == [], \
            f"явный отказ ждал предел: {st}"
    else:
        assert st["reason"].startswith("обновление DNS-записи не подтвердилось за 5 мин") and sum(box.sleeps) == pytest.approx(300), st


# ── исход смены записи неизвестен (record_try → record_wait) ────────────────
# Провайдер мог принять правку, а ответ не дошёл (таймаут 10 с) или процесс погиб между
# запросом и шагом record_set. «Запись не сменена» тогда — ложь: бот резерва снял бы зону, а
# пользователи по новой записи шли бы на адрес без клона. Шаг-намерение до запроса и факт у
# авторитетного сервера до предела провайдера (dnsapi.apply_wait_s).

def test_the_intent_is_written_before_the_provider_is_asked(box):
    assert box.open(**box.points(1)) == 0, box.out
    assert box.at_set_record == "record_try", "намерения нет до запроса — гибель после ответа неотличима от «не сменена»"
    assert box.steps[-5:] == ["clone_up", "record_try", "record_set", "record_fact", "done"], box.steps
    assert box.auth_reads == [], "успешный ответ провайдера — факт ждёт wait_fact, как прежде"


@pytest.mark.parametrize("provider, limit", [("cloudflare", 300), ("digitalplat", 300), ("duckdns", 300),
                                             ("dyndns2", 300), ("manual", 1800)])
def test_the_intent_carries_the_providers_limit(box, provider, limit):
    box.write_package(dns={**DNS, "provider": provider})
    box.record_error = TimeoutError("timed out")
    assert box.open(**box.points(1)) == 1
    assert dnsapi.apply_wait_s({"provider": provider}) == limit
    st = rsvzone.open_status()
    assert st["step"] == "fail" and f"за {limit // 60} мин" in st["reason"], st
    assert box.auth_reads[-1] == limit, "последнее чтение — не на пределе провайдера"


def test_a_timeout_with_the_record_applied_is_a_record_change(box):
    """Таймаут ответа, а правка у провайдера легла: первое же чтение авторитетного ответа — моё."""
    box.record_error = dnsapi.DnsError("провайдер DNS не ответил: timed out")
    box.applied_on_error = True
    assert box.open(**box.points(1)) == 0, box.out
    assert box.steps[-4:] == ["record_try", "record_set", "record_fact", "done"], box.steps
    assert box.auth_reads == [0.0] and box.sleeps == [], "факт — сразу, без ожидания"
    assert "wait_fact" not in box.kinds(), "факт уже прочитан — второе ожидание не нужно"
    assert rsvzone.TG_TAKE_FILE.read_text() == "1"


def test_a_timeout_with_a_late_record_waits_for_the_fact_once_a_minute(box, monkeypatch):
    from awgbot.util import backoff
    monkeypatch.setattr(backoff.random, "uniform", lambda a, b: 1.0)
    box.record_error = dnsapi.DnsError("провайдер DNS не ответил: timed out")
    box.auth_from = 150                                       # правка дошла до авторитетного сервера на 150-й с
    assert box.open(**box.points(1)) == 0, box.out
    assert box.steps[-5:] == ["record_try", "record_wait", "record_set", "record_fact", "done"], box.steps
    assert box.sleeps == [60, 60, 60] and box.auth_reads == [0, 60, 120, 180], (box.sleeps, box.auth_reads)
    assert rsvzone.TG_TAKE_FILE.exists()


def test_the_wait_step_says_what_is_waited_for(box, monkeypatch):
    seen = {}
    real = rsvopen.wait_unknown

    def spy(name, ip, deadline):
        seen.update(rsvzone.open_status())
        return real(name, ip, deadline)
    monkeypatch.setattr(rsvopen, "wait_unknown", spy)
    box.record_error = dnsapi.DnsError("провайдер DNS не ответил: timed out")
    box.auth_from = 10
    assert box.open(**box.points(1)) == 0
    assert (seen["step"], seen["name"], seen["ip"], seen["limit"]) == \
        ("record_wait", "vpn.example.net", "203.0.113.20", "300"), seen
    assert "timed out" in seen["why"] and "DUMMY-cf-token" not in json.dumps(seen), seen


def test_a_timeout_with_a_record_not_applied_fails_at_the_limit(box, monkeypatch):
    """Факта нет за предел — прежний срыв: итог без поля record (бот снимет зону), последнее чтение — на пределе."""
    from awgbot.util import backoff
    monkeypatch.setattr(backoff.random, "uniform", lambda a, b: 1.4)
    box.record_error = dnsapi.DnsError("провайдер DNS не ответил: timed out")
    assert box.open(**box.points(1)) == 1
    st = rsvzone.open_status()
    assert st["step"] == "fail" and st["reason"].startswith("обновление DNS-записи не подтвердилось за 5 мин: провайдер DNS"), st
    assert "record" not in st, "исход стал известен — поле record=try бот принял бы за неизвестный"
    assert sum(box.sleeps) == pytest.approx(300) and box.auth_reads[-1] == pytest.approx(300), (box.sleeps, box.auth_reads)
    assert max(box.sleeps) <= 84, "чтения реже раза в минуту с разбросом"
    assert not rsvzone.TG_TAKE_FILE.exists() and "record_set" not in box.steps


def test_a_crash_inside_the_unknown_says_record_try(box, monkeypatch):
    """Сбой посреди неизвестного — итог с record=try, именем, адресом и пределом: ожидание доводит бот резерва."""
    def boom(name, ip, deadline):
        raise OSError("сокет не создан")
    monkeypatch.setattr(rsvopen, "wait_unknown", boom)
    box.record_error = dnsapi.DnsError("провайдер DNS не ответил: timed out")
    assert box.open(**box.points(1)) == 1
    st = rsvzone.open_status()
    assert (st["step"], st.get("record"), st.get("name"), st.get("ip"), st.get("limit")) == \
        ("fail", "try", "vpn.example.net", "203.0.113.20", "300"), st


def test_a_manual_provider_refusal_is_known_and_not_waited(box):
    """«Вручную»: провайдер запроса не принимает вовсе (NotSupported) — исход известен, ждать нечего."""
    box.write_package(dns={**DNS, "provider": "manual"})
    box.record_error = dnsapi.NotSupported("запись меняется вручную у провайдера")
    assert box.open(**box.points(1)) == 1
    st = rsvzone.open_status()
    assert st["reason"] == "DNS-запись меняется вручную — автоматическая смена невозможна" and "record" not in st, st
    assert box.auth_reads == [] and box.sleeps == []


def test_a_manual_record_with_an_unknown_outcome_waits_30_minutes(box, monkeypatch):
    from awgbot.util import backoff
    monkeypatch.setattr(backoff.random, "uniform", lambda a, b: 1.0)
    box.write_package(dns={**DNS, "provider": "manual"})
    box.record_error = TimeoutError("timed out")
    box.auth_from = 1700                                      # человек сменил запись на 28-й минуте
    assert box.open(**box.points(1)) == 0, box.out
    assert box.auth_reads[-1] == 1740 and "record_wait" in box.steps
    box.auth_from = None
    assert box.open(**box.points(1)) == 1
    assert sum(box.sleeps[-30:]) == 1800 and "за 30 мин" in rsvzone.open_status()["reason"]


def test_a_record_that_never_shows_up_is_a_failure_and_the_webhook_is_not_marked(box):
    box.fact = False
    assert box.open(**box.points(1)) == 1
    assert "факт записи" in box.out and box.steps[-1] == "fail"
    assert "record_fact" not in box.steps and not rsvzone.TG_TAKE_FILE.exists()


def test_a_failure_after_the_record_change_says_the_record_is_moved(box):
    """Факт не наступил за 30 минут — запись уже сменена: итог несёт record=set, имя и адрес —
    по ним бот резерва зону не снимает и ждёт факт сам (без них — снимал бы рабочий клон)."""
    box.fact = False
    assert box.open(**box.points(1)) == 1
    st = rsvzone.open_status()
    assert (st["step"], st.get("record"), st.get("name"), st.get("ip")) == \
        ("fail", "set", "vpn.example.net", "203.0.113.20"), st


def test_a_crash_after_the_record_change_also_says_the_record_is_moved(box, monkeypatch):
    def wait(name, ip, budget_s=0):
        raise OSError("связь пропала")
    monkeypatch.setattr(rsvopen, "wait_fact", wait)
    assert box.open(**box.points(1)) == 1
    st = rsvzone.open_status()
    assert st["step"] == "fail" and "OSError" in st["reason"] and st.get("record") == "set", st


def test_a_failure_before_the_record_change_has_no_record_field(box):
    box.record_error = dnsapi.DnsError("токен не принят")
    assert box.open(**box.points(1)) == 1
    assert "record" not in rsvzone.open_status(), "запись не менялась — бот снял бы зону как прежде"
    box.record_error = None
    box.fact = False
    assert box.open(**box.points(1)) == 1                     # смена в прошлом запуске не тянется в следующий
    box.record_error = dnsapi.DnsError("снова")
    assert box.open(**box.points(1)) == 1
    assert "record" not in rsvzone.open_status(), "отметка прошлого запуска дожила до нового"


def test_a_crash_inside_the_process_is_a_failure_line_not_a_traceback(box, monkeypatch):
    monkeypatch.setattr(rsvopen, "fill_store", lambda *a, **k: (_ for _ in ()).throw(KeyError("неожиданно")))
    assert box.open(**box.points(1)) == 1
    assert box.out.startswith("m\nk\nparts\n") and "fail KeyError" in box.out and "Traceback" not in box.out


# ── rep.bin новее пакета ─────────────────────────────────────────────────────

def _snapshot(box, *, pkg_gen, names, key=None):
    snapdir = box.tmp / "snap"
    snapdir.mkdir(exist_ok=True)
    db = _replica(snapdir, names=names)
    blob = seal.snapshot_seal(key or box.k, {"pkg_gen": pkg_gen, "at": "x"}, db)
    box.var_dir.mkdir(parents=True, exist_ok=True)
    rsvzone.REP_PATH.write_bytes(blob)
    return db


def _bot_db(box) -> list[str]:
    con = sqlite3.connect(box.run_dir / "data" / "bot.db")
    try:
        return sorted(r[0] for r in con.execute("SELECT name FROM clients WHERE is_service = 0"))
    finally:
        con.close()


def test_a_snapshot_taken_after_the_package_is_the_base_of_the_guest_after_a_reboot(box):
    _snapshot(box, pkg_gen=5, names=("Аня", "Вера-за-время-обслуживания"))
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    assert "Вера-за-время-обслуживания" in _bot_db(box), "профиль, заведённый на резерве, потерян после перезагрузки"
    assert rsvzone.open_status()["step"] == "done"
    store_line = [ln for ln in box.out.splitlines() if ln.startswith("store")]
    assert store_line, box.out


def test_a_snapshot_older_than_the_package_is_ignored(box):
    _snapshot(box, pkg_gen=4, names=("Аня", "Старый-снимок"))
    assert box.open(**box.points(1), set_record=False) == 0
    assert _bot_db(box) == ["Аня"]


def test_a_snapshot_under_another_key_is_ignored(box):
    _snapshot(box, pkg_gen=9, names=("Аня", "Чужой-снимок"), key=seal.new_k())
    assert box.open(**box.points(1), set_record=False) == 0
    assert _bot_db(box) == ["Аня"]


def test_a_corrupt_snapshot_is_ignored(box):
    box.var_dir.mkdir(parents=True)
    rsvzone.REP_PATH.write_bytes(b"\x00" * 100)
    assert box.open(**box.points(1), set_record=False) == 0
    assert _bot_db(box) == ["Аня"]


def test_a_snapshot_with_the_same_generation_as_the_package_wins(box):
    _snapshot(box, pkg_gen=5, names=("Аня", "Из-снимка-того-же-поколения"))
    box.open(**box.points(1), set_record=False)
    assert "Из-снимка-того-же-поколения" in _bot_db(box)


# ── сертификат вебхука — у службы хоста ──────────────────────────────────────
# настоящий openssl — tests/unit/test_core_zone_open.py: его запускает служба хоста

def _as_open_process(monkeypatch, core_inproc, *, code=0, err=""):
    """Процесс открытия у подставной службы хоста: его класс по юниту, `openssl` — ответ хоста."""
    from awgbot.core import callers
    from awgbot.core.os.host import Done
    from tests.corekit import File
    monkeypatch.setattr(callers, "unit_of", lambda pid, **kw: "awg-bot-rsvopen.service")
    core_inproc.client = "open"
    seen = []

    def answer(argv, stdin):
        seen.append(argv)
        if code == 0:
            core_inproc.host.files[argv[argv.index("-keyout") + 1]] = File(b"DUMMY-KEY", 0o600)
            core_inproc.host.files[argv[argv.index("-out") + 1]] = File(b"DUMMY-CERT", 0o644)
        return Done(code, "", err)
    core_inproc.host.on(("openssl",), answer)
    return seen


@pytest.mark.parametrize("host, san", [("203.0.113.20", "subjectAltName=IP:203.0.113.20"),
                                       ("reserve.example.org", "subjectAltName=DNS:reserve.example.org"),
                                       ("", "subjectAltName=DNS:awg-bot")])
def test_the_webhook_certificate_is_made_by_the_host_service_for_the_reserve_address(monkeypatch, core_inproc, tmp_path,
                                                                                    host, san):
    seen = _as_open_process(monkeypatch, core_inproc)
    key, crt = rsvopen._make_cert(host, str(tmp_path))
    assert core_inproc.calls == ["zone.webhook_cert"], "сертификат не у службы хоста"
    assert seen and seen[0][0] == "openssl" and san in seen[0], seen
    assert core_inproc.host.files[key].mode == 0o600 and key.endswith("/webhook.key") and crt.endswith("/webhook.crt")


def test_a_certificate_that_does_not_build_is_a_clean_error(monkeypatch, core_inproc, tmp_path):
    _as_open_process(monkeypatch, core_inproc, code=1, err="openssl: нет")
    with pytest.raises(rsvopen.OpenError, match="сертификат") as ei:
        rsvopen._make_cert("203.0.113.20", str(tmp_path))
    assert "openssl: нет" in str(ei.value), "хвоста openssl нет в причине"


# ── ожидание факта ───────────────────────────────────────────────────────────

def test_the_wait_for_the_fact_polls_until_the_authoritative_answer_has_the_address(monkeypatch):
    answers = iter([[], ["198.51.100.1"], dnsapi.DnsError("сервер молчит"), ["203.0.113.20"]])

    def fake(name):
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(dnsapi, "read_authoritative", fake)
    monkeypatch.setattr(rsvopen.time, "sleep", lambda s: None)
    assert rsvopen.wait_fact("vpn.example.net", "203.0.113.20", budget_s=60) is True


def test_the_wait_for_the_fact_gives_up_at_the_budget(monkeypatch):
    monkeypatch.setattr(dnsapi, "read_authoritative", lambda name: ["198.51.100.1"])
    clock = {"t": 0.0}
    monkeypatch.setattr(rsvopen.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(rsvopen.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    assert rsvopen.wait_fact("vpn.example.net", "203.0.113.20", budget_s=100) is False
    assert 100 <= clock["t"] < 100 + max(rsvopen.FACT_POLL_S), "ожидание вышло за бюджет"


def test_the_record_is_set_through_the_provider_chosen_by_the_config(monkeypatch):
    seen = []

    class Prov:
        def set(self, cfg, ip):
            seen.append((cfg["name"], ip))
    monkeypatch.setattr(dnsapi, "provider_for", lambda cfg: Prov())
    rsvopen.set_record({"provider": "cloudflare", "name": "vpn.example.net"}, "203.0.113.20")
    assert seen == [("vpn.example.net", "203.0.113.20")]


# ── лежащий в основе контракт со скриптом зоны ───────────────────────────────

def test_the_clone_config_has_only_keys_that_awg_setconf_accepts_or_the_script_strips_the_rest():
    """`awg setconf` (как `wg setconf`) принимает только [Interface] с PrivateKey, ListenPort и
    ключами обфускации и [Peer]; Address, MTU, DNS, Table — расширения awg-quick, на них setconf
    отвечает «Line unrecognized». Конфиг клона от rsvopen несёт Address и MTU: скрипт зоны обязан
    снять их перед setconf (awg-quick strip или своя фильтрация)."""
    iface = pkgvpn.check(pkgvpn.build([("awg0", LIVE)], admin=[], dns=[], upstreams=[], tz=""))["ifaces"][0]
    conf = pkgvpn.clone_conf(iface)
    quick_only = {"Address", "MTU", "DNS", "Table", "PostUp", "PostDown", "PreUp", "PreDown", "SaveConfig"}
    present = sorted({ln.split("=")[0].strip() for ln in conf.splitlines() if "=" in ln} & quick_only)
    script = (Path(__file__).resolve().parents[2] / "install" / "reserve-zone-setup.sh").read_text()
    take = script[script.index("cmd_take() {"):script.index("cmd_restart_clone() {")]
    # снятие — в общей функции write_setconf (её зовут take и restart-clone)
    setconf = script[script.index("write_setconf() {"):script.index("cmd_take() {")] if "write_setconf \"$iface\"" in take else ""
    strips = any(w in body for body in (take, setconf) for w in ("awg-quick strip", "grep -v", "sed ", "quick_strip"))
    assert not present or strips, f"в конфиге клона {present}, а перед `awg setconf` скрипт зоны их не снимает"


# ── кэш списков РФ-доступа — гостю ──────────────────────────────────────────

def test_the_routing_lists_of_the_package_land_in_the_guest_data_with_private_rights(box):
    """Источники списков гостю недоступны: без кэша из пакета маршрутизация
    в зоне шла бы с пустым базовым списком — РФ-доступа у пользователей основы нет."""
    box.write_package(lists={"tun_domains": ["gosuslugi.ru", "nalog.ru"], "tun_subnets": ["198.51.100.0/24"]})
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    data = box.run_dir / "data"
    assert (data / "routing-tun_domains.lst").read_text() == "gosuslugi.ru\nnalog.ru\n"
    assert (data / "routing-tun_subnets.lst").read_text() == "198.51.100.0/24\n"
    for name in ("routing-tun_domains.lst", "routing-tun_subnets.lst"):
        assert stat.S_IMODE(os.stat(data / name).st_mode) == 0o600


def test_a_list_kind_that_is_not_a_plain_name_is_not_written(box):
    """Вид списка — часть имени файла: «../x» и прочее — мимо каталога данных гостя."""
    box.write_package(lists={"../../etc/x": ["a"], "a b": ["b"], "ok_1": ["c"], "bad": "не список"})
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    names = sorted(p.name for p in (box.run_dir / "data").iterdir() if p.name.startswith("routing-"))
    assert names == ["routing-ok_1.lst"], names
    assert not (box.tmp / "etc").exists()


def test_a_package_without_lists_opens_as_before(box):
    """Пакет прежней версии без части списков — открывается, файлов списков нет."""
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    assert not [p for p in (box.run_dir / "data").iterdir() if p.name.startswith("routing-")]


# ── имена наборов настроек и секреты в памяти процесса (ревью зоны) ─────────

@pytest.mark.parametrize("name", ["../x", "../../etc/cron.d/x", "conf/limits", "evil", "app_guest", ""])
def test_a_settings_set_with_an_unknown_name_is_not_written_anywhere(box, name):
    """Имя набора приходит из пакета второй стороны: не из pkgbot.CONF_FILES —
    не пишется вовсе (ни в хранилище, ни путём наружу)."""
    iface = pkgvpn.build([("awg0", LIVE)], admin=["10.8.1.2"], dns=["10.8.1.1"], upstreams=["198.51.100.53"], tz="")
    parts = pkg4kit.parts(iface, conf={"limits": {"limits": {"default_days": 5}}})
    for part in ("conf.agent", "conf.bot"):
        parts[part].update({name: {"x": 1}, f"agent/{name}.yaml": {"x": 1}, f"{name}.yaml": {"x": 1}})
    box.write_package(parts=parts)
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    conf = box.run_dir / "conf"
    assert sorted(p.name for p in conf.iterdir()) == ["app.yaml", "limits.yaml", "reserve.yaml"], \
        f"в хранилище набор с именем {name!r}: {sorted(p.name for p in conf.iterdir())}"
    written = [p for p in box.tmp.rglob("*.yaml") if p.read_text(errors="replace").strip() == "x: 1"]
    assert not written, f"набор {name!r} записан вне хранилища: {written}"


def test_every_known_settings_set_is_written(box):
    iface = pkgvpn.build([("awg0", LIVE)], admin=["10.8.1.2"], dns=["10.8.1.1"], upstreams=["198.51.100.53"], tz="")
    box.write_package(parts=pkg4kit.parts(iface, conf={n: {n: {"on": True}} for n in pkgbot.CONF_FILES}))
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    names = {p.stem for p in (box.run_dir / "conf").iterdir()} - {"app", "reserve"}
    assert names == set(pkgbot.CONF_FILES), f"белый список отсёк известные наборы: {set(pkgbot.CONF_FILES) - names}"


@pytest.mark.parametrize("sent", [None, "мусор", {"quorum": {"probe_seconds": 5, "no_seconds": 15, "port": 8790,
                                                             "evil": "/etc/x", "up_seconds": "много"},
                                                  "rf_block_minutes": 2, "ready": True}],
                         ids=["absent", "junk", "digits"])
def test_the_guest_gets_the_primary_quorum_digits_and_nothing_else(box, sent):
    """Цифры кворума основы (часть app_guest) — в reserve.yaml гостя: на резерве он ведёт её
    линию; разбор заново через Timing — чужие ключи и не числа не проходят, без цифр — умолчания."""
    import yaml
    from awgbot.util.quorum.timing import Timing
    iface = pkgvpn.build([("awg0", LIVE)], admin=["10.8.1.2"], dns=["10.8.1.1"], upstreams=["198.51.100.53"], tz="")
    parts = pkg4kit.parts(iface)
    parts["app_guest"] = {} if sent is None else {"agent/reserve.yaml": sent}      # часть как есть — разбор на приёме
    box.write_package(parts=parts)
    assert box.open(**box.points(1), set_record=False) == 0, box.out
    got = yaml.safe_load((box.run_dir / "conf" / "reserve.yaml").read_text(encoding="utf-8"))
    assert set(got) == {"quorum", "rf_block_minutes"}, got
    assert "reserve" not in yaml.safe_load((box.run_dir / "conf" / "app.yaml").read_text(encoding="utf-8"))
    t = Timing.from_settings(got["quorum"], got["rf_block_minutes"])
    if isinstance(sent, dict):
        assert (t.probe_s, t.no_s, t.port, t.up_s, t.rf_block_s) == (5, 15, 8790, Timing().up_s, 120), got
        assert "evil" not in got["quorum"]
    else:
        assert t == Timing(), got


def _frame_of_run() -> dict:
    """Локальные переменные rsvopen.run в момент вызова подмены (её вызывающий кадр выше по стеку)."""
    f = sys._getframe(1)
    while f is not None and not (f.f_code.co_name == "run" and f.f_code.co_filename == rsvopen.__file__):
        f = f.f_back
    assert f is not None, "подмену позвали не из rsvopen.run"
    return dict(f.f_locals)


def test_m_is_dropped_before_the_zone_and_the_dns_token_after_the_record(box):
    """M (ключ всех будущих пакетов) нужен только для K и конверта DNS; токен
    провайдера — только для записи: дальше процесс ждёт до 30 минут, и всё
    это время ни M, ни токена в его памяти быть не должно."""
    seen = {}
    real_take, real_wait = box._take, box._wait_fact

    def take(conf, **kw):
        seen["take"] = _frame_of_run()
        return real_take(conf, **kw)

    def wait(name, ip, budget_s=0):
        seen["wait"] = _frame_of_run()
        seen["status"] = rsvzone.open_status()
        return real_wait(name, ip, budget_s)
    box.mp.setattr(rsvzone, "take", take)
    box.mp.setattr(rsvopen, "wait_fact", wait)
    assert box.open(**box.points(1), dns=None) == 0, box.out
    assert [c for c in box.calls if c[0] == "set_record"][0][1]["token"] == "DUMMY-cf-token", "конверт DNS не раскрыт"
    assert seen["take"].get("m") is None, "M жив в памяти процесса при подъёме клона"
    assert seen["wait"].get("m") is None
    assert seen["wait"].get("dns") == {}, f"токен провайдера жив, пока ждём факт записи: {seen['wait'].get('dns')}"
    assert seen["wait"].get("name") == "vpn.example.net", "имя записи для ожидания факта потеряно"
    assert (seen["status"].get("step"), seen["status"].get("name")) == ("record_set", "vpn.example.net"), seen["status"]


# ── переезд кнопкой: ключ пакета конвертом к разовому ключу процесса ────────

OID_LEN_HEX = seal.OID_LEN


def _envelope(box, gen=None, oid=None, k=None):
    """Что бот резерва пишет второй строкой: конверт с K от основы."""
    def second(eph_pub: bytes, real_oid: str):
        sealed = seal.seal_k_to(eph_pub, k or box.k, box.gen_of_package if gen is None else gen,
                                real_oid if oid is None else oid)
        return json.dumps({"sealed": sealed.hex()}), True
    return second


@pytest.fixture()
def abox(box):
    box.gen_of_package = 5                                    # pkg_gen у write_package по умолчанию
    return box


def test_await_k_publishes_the_ephemeral_key_and_the_opening_id_and_opens_with_the_envelope(abox):
    """Процесс выпускает разовую пару, кладёт публичную часть и oid в
    open.status (шаг `eph`), ждёт конверт второй строкой и дальше идёт как по
    готовому K — с шагом `k_sealed` вместо `k_given`."""
    assert abox.open_awaiting(_envelope(abox)) == 0, abox.out
    assert abox.steps == ["eph", "k_sealed", "parts", "store", "clone_up", "done"], abox.out
    st = abox.eph_status
    assert st["step"] == "eph" and len(st["eph"]) == seal.EPH_LEN * 2 and len(st["oid"]) == OID_LEN_HEX, st
    bytes.fromhex(st["eph"]), bytes.fromhex(st["oid"])
    assert "set_record" not in abox.kinds() and rsvzone.open_status()["step"] == "done"
    assert rsvzone.K_FILE.read_text() == abox.k.hex(), "ключ из конверта не дошёл до хранилища гостя"


def test_two_openings_give_different_ephemeral_keys_and_ids(abox):
    abox.open_awaiting(_envelope(abox))
    first = dict(abox.eph_status)
    abox.open_awaiting(_envelope(abox))
    second = abox.eph_status
    assert first["eph"] != second["eph"] and first["oid"] != second["oid"], \
        "разовый ключ повторился — конверт прежнего открытия подойдёт новому"


def test_neither_stdout_nor_the_status_file_carries_the_key_or_the_envelope_on_the_sealed_path(abox):
    """На пути конверта наружу уходят только публичная часть и oid: ни K, ни
    конверт, ни токен основы — ни в stdout, ни в open.status."""
    seen = []
    real_write = rsvzone.open_status_write

    def write(step, **fields):
        real_write(step, **fields)
        seen.append((abox.state_dir / "open.status").read_text())
    abox.mp.setattr(rsvzone, "open_status_write", write)
    envelopes = []

    def second(eph_pub, oid):
        line, close = _envelope(abox)(eph_pub, oid)
        envelopes.append(json.loads(line)["sealed"])
        return line, close
    assert abox.open_awaiting(second) == 0, abox.out
    secrets_ = [abox.k.hex(), abox.m.hex(), TOKEN, _b64(1)] + envelopes
    for text in [abox.out] + seen:
        leaked = [x for x in secrets_ if x in text]
        assert not leaked, f"{leaked}\n{text}"


@pytest.mark.parametrize("case, word", [
    ("eof", "ключ пакета от основы не пришёл за 2 минуты"),
    ("timeout", "ключ пакета от основы не пришёл за 2 минуты"),
    ("foreign_gen", "поколения"),
    ("foreign_oid", "не к этому процессу открытия"),
    ("foreign_key", "не тот ключ"),
    ("garbage", "не того вида"),
    ("empty", "пуст"),
])
def test_an_envelope_that_does_not_arrive_or_does_not_fit_this_opening_is_a_clean_failure(abox, case, word):
    """EOF (бот резерва перезапустился), срок, конверт к другому пакету,
    открытию или ключу — `fail` одной строкой, зона не тронута."""
    if case == "eof":
        second, budget = (lambda pub, oid: (None, True)), 5.0
    elif case == "timeout":
        second, budget = (lambda pub, oid: (None, False)), 0.3
    elif case == "foreign_gen":
        second, budget = _envelope(abox, gen=6), 5.0
    elif case == "foreign_oid":
        second, budget = _envelope(abox, oid="f" * OID_LEN_HEX), 5.0
    elif case == "foreign_key":
        def second(pub, oid):
            _p, other = seal.new_eph()
            return _envelope(abox)(other, oid)
        budget = 5.0
    elif case == "garbage":
        second, budget = (lambda pub, oid: ("не json", True)), 5.0
    else:
        second, budget = (lambda pub, oid: (json.dumps({"sealed": ""}), True)), 5.0
    assert abox.open_awaiting(second, budget_s=budget) == 1
    assert abox.steps == ["eph", "fail"] and word in abox.out, abox.out
    assert abox.calls == [], "зона тронута до получения ключа"
    assert not rsvzone.K_FILE.exists() and not rsvzone.TG_TAKE_FILE.exists()
    st = rsvzone.open_status()
    assert st["step"] == "fail" and word in st["reason"], st
    assert "Traceback" not in abox.out


def test_an_envelope_with_a_key_that_is_not_the_package_key_fails_on_the_parts(abox):
    assert abox.open_awaiting(_envelope(abox, k=seal.new_k())) == 1
    assert abox.steps == ["eph", "k_sealed", "fail"] and "часть" in abox.out, abox.out
    assert abox.calls == []


def test_the_manual_run_still_reads_a_multi_line_json_input(box):
    """Ручной `awg-bot reserve open` подаёт JSON с переводами строк: первая
    строка не разбирается сама по себе — вход дочитывается до конца."""
    data = {"k": box.k.hex(), "target_ip": "203.0.113.20", "webhook_port": 443, "self_host": "203.0.113.20"}
    box.mp.setattr(sys, "stdin", io.StringIO(json.dumps(data, indent=2) + "\n"))
    box.capsys.readouterr()
    rc = rsvopen.main()
    box.out = box.capsys.readouterr().out
    assert rc == 0 and box.steps[0] == "k_given", box.out


# ── вход и конверт — файлами от службы хоста ────────────────────────────────

def _no_stdin(box):
    """stdin процесса под юнитом — /dev/null: прочитать его — значит не взять файл службы хоста."""
    class _Closed(io.StringIO):
        def readline(self, *a):
            raise AssertionError("процесс читает stdin, хотя служба хоста назвала файл")
        read = readline
    box.mp.setattr(sys, "stdin", _Closed())


def test_the_input_file_of_the_host_service_is_read_and_removed(box, tmp_path):
    entry = tmp_path / "in-01.json"
    entry.write_text(json.dumps({**box.points(1), "target_ip": "203.0.113.20", "webhook_port": 443,
                                 "self_host": "203.0.113.20", "set_record": False}), encoding="utf-8")
    _no_stdin(box)
    box.capsys.readouterr()
    rc = rsvopen.main(["--input", str(entry)])
    box.out = box.capsys.readouterr().out
    assert rc == 0 and box.steps[-1] == "done", box.out
    assert not entry.exists(), "вход с секретами остался после чтения"


def test_a_missing_or_broken_input_file_is_a_clean_failure(box, tmp_path):
    _no_stdin(box)
    for name, body in (("absent.json", None), ("broken.json", "{oops")):
        path = tmp_path / name
        if body is not None:
            path.write_text(body, encoding="utf-8")
        box.capsys.readouterr()
        assert rsvopen.main(["--input", str(path)]) == 1
        out = box.capsys.readouterr().out
        assert out.startswith("fail ") and rsvzone.open_status()["step"] == "fail", out
        assert not path.exists()


@pytest.mark.parametrize("argv", [["--bogus", "x"], ["--input"], ["--input", "a", "--input", "b"]])
def test_arguments_out_of_shape_are_a_clean_failure(box, argv):
    _no_stdin(box)
    box.capsys.readouterr()
    assert rsvopen.main(argv) == 1 and box.capsys.readouterr().out.startswith("fail ")


def test_the_envelope_comes_as_a_file_next_to_the_input(abox, tmp_path, monkeypatch):
    """Переезд кнопкой под службой хоста: процесс выпускает разовый ключ и ждёт файла
    второй строки; он появился — прочитан, удалён, пакет открыт по ключу из конверта."""
    from awgbot.infra.rsvproc import intake
    entry, line = tmp_path / "in-02.json", tmp_path / "in-02.line"
    entry.write_text(json.dumps({"await_k": True, "target_ip": "203.0.113.20", "webhook_port": 443,
                                 "self_host": "203.0.113.20", "set_record": False}), encoding="utf-8")
    waited = []

    def sleep(_s):                       # процесс ждёт файла: служба хоста кладёт его, как только агент передал
        waited.append(_s)
        st = rsvzone.open_status()
        text, _close = _envelope(abox)(bytes.fromhex(st["eph"]), st["oid"])
        line.write_text(text, encoding="utf-8")
    monkeypatch.setattr(intake, "time", types.SimpleNamespace(monotonic=lambda: 0.0, sleep=sleep))
    _no_stdin(abox)
    abox.capsys.readouterr()
    rc = rsvopen.main(["--input", str(entry), "--line", str(line)])
    abox.out = abox.capsys.readouterr().out
    assert rc == 0 and abox.steps == ["eph", "k_sealed", "parts", "store", "clone_up", "done"], abox.out
    assert waited and not line.exists() and not entry.exists()
    assert rsvzone.K_FILE.read_text() == abox.k.hex()


def test_no_envelope_file_within_the_wait_is_the_former_failure(abox, tmp_path, monkeypatch):
    from awgbot.infra.rsvproc import intake
    entry = tmp_path / "in-03.json"
    entry.write_text(json.dumps({"await_k": True, "self_host": "203.0.113.20"}), encoding="utf-8")
    clock = {"t": 0.0}

    def sleep(s):
        clock["t"] += s
    monkeypatch.setattr(intake, "time", types.SimpleNamespace(monotonic=lambda: clock["t"], sleep=sleep))
    _no_stdin(abox)
    abox.capsys.readouterr()
    rc = rsvopen.main(["--input", str(entry), "--line", str(tmp_path / "in-03.line")])
    abox.out = abox.capsys.readouterr().out
    assert rc == 1 and abox.steps == ["eph", "fail"], abox.out
    assert clock["t"] >= rsvopen.K_WAIT_S, "ждал меньше прежнего срока"
    assert abox.calls == []
