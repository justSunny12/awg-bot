"""
build.py — сборщик эталонов провода: сообщения межхостовых протоколов в том
виде, как их строит код данного дерева.

Запуск — отдельным интерпретатором на дереве исходников (текущем или
распакованном теге выпуска):

    python tests/wire/build.py --tree <корень дерева> [--out <каталог>]

Без --out печатает весь набор одним JSON {имя файла: содержимое}; с --out
пишет файлы эталонов (нормализованный JSON) в каталог.

Сборщик самодостаточен: он не импортирует ничего из tests/ — дерево тега не
знает нынешних путей, а нынешние помощники тестов не знают путей тега. Модули
конфигурации пробуются по обоим путям (awgbot.common — нынешний,
awgbot.core — выпуск 4.2.x). Всё, что зависит от хоста, подменено здесь же:
ключи — заглушки DUMMY, нонсы и номера — постоянные, часы заморожены, имя
хоста, файлы конфигов и чтения юнита — подставные. Сеть закрыта.

Каждое сообщение строит боевой код: отправитель канала (runtime/linkserver,
runtime/linkclient, runtime/guestlink) поверх подставных сервисов, а тело —
настоящий домен (domain/gwcfg, domain/gwsnapshot, domain/gwkeep,
domain/gwownlists, domain/gwservices, примеси сервисов на заглушке базы),
где он есть без поднятия всего приложения. Где тело собирает автомат,
которому нужна живая пара или резерв, — тело заполняется по словарю видов
самого кода (util/pairproto), а не руками (см. README).
"""
from __future__ import annotations

import argparse
import ast
import atexit
import asyncio
import base64
import contextlib
import importlib
import json
import os
import shutil
import sys
import tempfile
import types
from pathlib import Path

NOW = 1_700_000_000                                   # «сейчас» конверта и домена: 14.11.2023 22:13:20 UTC
CLIENT_NONCE = bytes(range(16))                       # нонс шлюза в hello
SERVER_NONCE = bytes(range(16, 32))                   # нонс сервера — первым его словом
# Заглушки ключей: 32 байта, ни одного настоящего секрета.
DUMMY_LINK_PRIV = base64.b64encode(b"DUMMY-WIRE-LINK-PRIVATE-KEY-32B!").decode()
DUMMY_LINK_PUB = base64.b64encode(b"DUMMY-WIRE-LINK-PUBLIC-KEY-32B!!").decode()
DUMMY_LINK_PSK = base64.b64encode(b"DUMMY-WIRE-LINK-PRESHARED-32B!!!").decode()
DUMMY_NEXT_PRIV = base64.b64encode(b"DUMMY-WIRE-NEXT-PRIVATE-KEY-32B!").decode()
DUMMY_NEXT_PUB = base64.b64encode(b"DUMMY-WIRE-NEXT-PUBLIC-KEY-32B!!").decode()
DUMMY_VPS_NEXT_PUB = base64.b64encode(b"DUMMY-WIRE-VPS-NEXT-PUBKEY-32B!!").decode()
DUMMY_DEV_PRIV = base64.b64encode(b"DUMMY-WIRE-DEVICE-PRIVATE-32B!!!").decode()
DUMMY_DEV_PUB = base64.b64encode(b"DUMMY-WIRE-DEVICE-PUBLIC-KEY-32B").decode()
DUMMY_SRV_PUB = base64.b64encode(b"DUMMY-WIRE-SERVER-PUBLIC-KEY-32B").decode()
DUMMY_ZONE_PUB = base64.b64encode(b"DUMMY-WIRE-ZONE-PUBLIC-KEY-32B!!").decode()
DUMMY_RSV_PRIV = base64.b64encode(b"DUMMY-WIRE-RSV-PRIVATE-KEY-32B!!").decode()
DUMMY_RSV_PSK = base64.b64encode(b"DUMMY-WIRE-RSV-PRESHARED-32B!!!!").decode()
DUMMY_PAIR_SECRET = base64.b64encode(b"DUMMY-WIRE-PAIR-SECRET-KEY-32B!!").decode()
DUMMY_JOIN_EPH_PRIV = (b"DUMMY-WIRE-JOIN-EPH-PRIVATE-32B!").hex()
DUMMY_BOT_TOKEN = "123456789:DUMMYdummyDUMMYdummyDUMMYdummyDUMM"
VERSION = "4.2.0"                                     # версия на проводе — вход, а не форма (README)
NEW_FORM_CAP = "id1"                                  # возможность новой формы канала ВПС ↔ шлюз: у выпуска 4.2.x её нет
SLOT = 1
LINK_CIDR = "10.99.1.0/30"


# ── окружение до первого импорта awgbot ──────────────────────────────────────

def _prepare(tree: Path) -> None:
    # conf — только шаблоны самого дерева: на хосте с установкой бота config взял бы /etc/awg-bot
    os.environ["AWG_BOT_CONF_DIR"] = str(tree / "conf")
    data = tempfile.mkdtemp(prefix="awg-wire-data-")
    atexit.register(shutil.rmtree, data, True)
    os.environ["AWG_BOT_DATA_DIR"] = data
    os.environ["AWG_BOT_ENV"] = os.devnull
    os.environ["BOT_TOKEN"] = "12345:test-token"
    os.environ["ADMIN_ID"] = "1"
    for name in ("AWG_BOT_GUEST",):
        os.environ.pop(name, None)
    os.environ["TZ"] = "Asia/Yekaterinburg"
    import time
    time.tzset()
    here = str(Path(__file__).resolve().parent)
    sys.path[:] = [p for p in sys.path if p and os.path.abspath(p) != here]
    sys.path.insert(0, str(tree))
    import socket

    def _no_net(*_a, **_k):
        raise OSError("сборщик эталонов: сеть закрыта")
    socket.socket.connect = _no_net                   # type: ignore[method-assign]
    socket.getaddrinfo = _no_net                      # type: ignore[assignment]
    socket.create_connection = _no_net                # type: ignore[assignment]


def _first(*names: str):
    """Первый импортируемый модуль из списка — пути выпуска 4.2.x и нынешние."""
    err = None
    for name in names:
        try:
            return importlib.import_module(name)
        except ModuleNotFoundError as e:
            err = e
    raise err  # type: ignore[misc]


# ── подставные объекты ───────────────────────────────────────────────────────

class _MemDb:
    """Заглушка базы для примесей сервисов: ключи state и пара таблиц слотов."""

    def __init__(self, gateways=(), devices=()):
        self.state: dict[str, str] = {}
        self._gws = list(gateways)
        self._devs = {d.id: d for d in devices}

    def get_state(self, key):
        return self.state.get(key)

    def set_state(self, key, value):
        self.state[key] = value

    def get_state_json(self, key, default):
        try:
            data = json.loads(self.get_state(key) or "null")
        except ValueError:
            data = None
        return data if isinstance(data, type(default)) else json.loads(json.dumps(default))

    @contextlib.contextmanager
    def transaction(self):
        yield

    def gateways(self):
        return list(self._gws)

    def gateway(self, slot_id):
        return next((g for g in self._gws if g.id == slot_id), None)

    def get_device(self, dev_id):
        return self._devs.get(dev_id)

    def twin_of_device(self, dev_id):
        return None


class _Writer:
    """Сокет на том конце: копит строки."""

    def __init__(self):
        self.lines: list[bytes] = []
        self.transport = types.SimpleNamespace(abort=lambda: None)

    def write(self, data: bytes) -> None:
        self.lines.append(bytes(data))

    async def drain(self) -> None:
        pass

    def get_extra_info(self, _name, default=None):
        return default

    def close(self) -> None:
        pass

    async def wait_closed(self) -> None:
        pass


class _Reader:
    async def readline(self) -> bytes:
        return b""                                    # ответа нет: сессия кончается после hello


class _Channel:
    def __init__(self):
        self.online = False
        self.last_word = 0.0

    def account(self, *_a, **_k) -> None:
        pass


def _mixin(cls, **attrs):
    """Объект примеси сервиса на заглушке: настоящие методы, подставные соседи."""
    return type("_On" + cls.__name__, (cls,), attrs)()


def _gw_voter(sect: dict, store: Path):
    """Голосующий шлюза с подставным разделом `quorum` и без записи на диск. В дереве выпуска —
    примесь прежнего слоя; в нынешнем — сторона резерва агента шлюза (хост и соседи взгляду
    голосующего не нужны: порты не названы)."""
    from awgbot.domain.gateway.reserve import quorum as gq
    if hasattr(gq, "GatewayQuorumMixin"):
        obj = _mixin(gq.GatewayQuorumMixin, quorum_section=lambda s: dict(sect), _QUO_STORE=str(store),
                     _pledge_store=lambda s, name, rec: None)
        gq._write = lambda cur, path: None
        return obj
    from awgbot.agent.gw.reserve.ops import GwReserve
    obj = GwReserve(ports=None, events=None)
    obj.quorum_section = lambda: dict(sect)
    obj._QUO_STORE = str(store)
    obj._pledge_store = lambda name, rec: None
    obj._write = lambda cur, path: None
    return obj


def _sub(kind: str, rec: dict) -> dict:
    """Одна запись эталона: разобранное тело (без добивки «_») и строка провода."""
    return {"kind": kind, **rec}


class Wire:
    """Сборка набора кодом дерева. Модули — из дерева после _prepare."""

    def __init__(self, tree: Path):
        self.tree = tree
        self.tmp = Path(tempfile.mkdtemp(prefix="awg-wire-"))
        atexit.register(shutil.rmtree, str(self.tmp), True)
        self.config = _first("awgbot.common.config", "awgbot.core.config")
        self.settings = _first("awgbot.common.settings", "awgbot.core.settings")
        from awgbot.util import gwlink, pairproto, timeutil
        self.gwlink, self.pairproto, self.timeutil = gwlink, pairproto, timeutil
        self._freeze()
        self.key = gwlink.channel_key(DUMMY_LINK_PRIV)
        # ключ признания аплинка обязан выводиться из закрытого ключа устройства (check_uplink)
        global DUMMY_DEV_PUB
        from awgbot.util import wgconf
        DUMMY_DEV_PUB = wgconf.pubkey_of(DUMMY_DEV_PRIV)

    # ── заморозка ──

    def _freeze(self) -> None:
        from datetime import datetime
        cfg, tu, gwlink = self.config, self.timeutil, self.gwlink
        cfg.INSTALLED_VERSION = VERSION
        cfg.SERVER_NAME = "awg-srv"
        moment = datetime.fromtimestamp(NOW, tu.STORE_TZ)
        tu.now = lambda: moment                       # type: ignore[assignment]
        tu.now_iso = lambda: tu.to_iso(moment)        # type: ignore[assignment]
        gwlink.time = types.SimpleNamespace(time=lambda: float(NOW))   # время конверта
        gwlink.new_nonce = lambda: CLIENT_NONCE       # нонс шлюза при подключении (свой сервер задаёт сам)
        import secrets
        secrets.token_hex = lambda n=None: "d0" * int(n or 16)          # поколения и метки запуска
        secrets.token_bytes = lambda n=None: b"\xd0" * int(n or 16)

    # ── конверт ──

    def entry(self, kind: str, line: bytes, nonce: bytes) -> dict:
        """Разобрать ушедшую строку тем же кодом, что приёмник: подпись обязана сойтись."""
        msg = self.gwlink.unpack(self.key, line, nonce=nonce)
        assert msg.get("t") == kind, (kind, msg.get("t"))
        return {"raw": msg, "line": line.decode()}

    # ══ сервер → шлюз (runtime/linkserver) ═══════════════════════════════════

    def _gw(self, **extra):
        base = dict(id=SLOT, device_id=7, link_cidr=LINK_CIDR, link_if="awggw1", link_port=51821,
                    lan_mode=True, label="")
        base.update(extra)
        return types.SimpleNamespace(**base)

    def _dev(self):
        return types.SimpleNamespace(id=7, name="gw-one", public_key=DUMMY_DEV_PUB, twin_of=None,
                                     last_handshake="")

    def _server(self, services):
        from awgbot.runtime import linkserver
        from awgbot.runtime.linkserver.common import _Session
        srv = linkserver.LinkServer(services)
        writer = _Writer()
        sess = _Session(writer, self.key)
        sess.hello = True
        sess.sn, sess.cn = SERVER_NONCE, CLIENT_NONCE
        srv._sessions[SLOT] = sess
        return srv, sess, writer

    def _srv_lines(self, writer: _Writer, start: int = 0) -> list[dict]:
        out = []
        for line in writer.lines[start:]:
            head = json.loads(base64.urlsafe_b64decode(line.decode()[4:].split(".")[0] + "=="))
            out.append(_sub(head["t"], self.entry(head["t"], line, CLIENT_NONCE)))
        return out

    def _keep_server(self, block: dict | None):
        """Примесь сервера keep поверх заглушки базы: блок слота (или нет)."""
        from awgbot.domain.services.gwchannel.keep import KeepMixin
        db = _MemDb([self._gw()], [self._dev()])
        # шлюз эталона — с ботом: вопрос о копии настроек человек видит в его чате, события сервера нет
        obj = _mixin(KeepMixin, db=db, gateway_bot_is_off=lambda self, slot: False,
                     gwlink_agent_caps=lambda self, slot: [], gwlink_snapshot=lambda self, slot: {"cfg": {}})
        if block is not None:
            obj._gwkeep_save(SLOT, block)
        return obj

    def keep_items(self) -> dict:
        from awgbot.domain import gwkeep
        return gwkeep.clean({"conf": {"quiet_hours.quiet_hours_enabled": True},
                             "fw": {"SSH_FILTER": "1", "SSH_ALLOW": "10.8.1.2"},
                             "mail": None})

    def server_services(self):
        """Подставные сервисы сервера: ровно то, что спрашивает слушатель."""
        w = self
        gw, dev = self._gw(), self._dev()

        class S:
            bot_username = "awg_srv_bot"
            channel = _Channel()
            db = _MemDb([gw], [dev])

            def gwlink_session_opened(self, *a):
                pass

            def gwlink_own_hello_in(self, *a):
                pass

            def gateway_rekey_hello(self, *a):
                return {}

            def active_gateway(self):
                return gw

            def lan_twins(self, g, slots):
                return [("192.168.10.0/24", "10.250.1.0/24")]

            def gwkeep_hello(self, slot, keep_hash, keep_new, keep_fresh):
                return w._keep_server(None).gwkeep_hello(slot, keep_hash, keep_new, keep_fresh)

            def gwlink_lan_feeds_digest(self):
                return w.feeds()["hash"]

            def gwlink_lan_feeds_checked(self):
                return "2023-11-15T01:13:20+03:00"

            def gwlink_lan_feeds(self):
                return w.feeds()

            def gwlink_snapshot(self, slot):
                return {"cfg": {}}

            def gwlink_peer_services_for(self, g):
                return w.peer_services()

            def gwlink_peer_services_hello_ack(self, *a):
                pass

            def gwlink_own_for(self, g):
                return w.own_for()

            def gwlink_own_hello_ack(self, *a):
                pass

            def gateway_rekey_cancel_peek(self, slot):
                return ""

            def gateway_rekey_next_body(self, slot):
                return None

            def gwcfg_due(self, g):
                return w.cfg_doc()
        return S()

    def feeds(self) -> dict:
        domains, nets = "gosuslugi.ru\nnalog.gov.ru\n", "95.167.0.0/16\n213.59.0.0/16\n"
        return {"hash": self.gwlink.feeds_hash(domains, nets), "domains": domains, "nets": nets}

    def peer_services(self):
        """Записи соседа: разбор настоящего вывода avahi-browse соседом, чистка — на сервере."""
        from awgbot.domain import gwservices
        avahi = ("=;eth0;IPv4;NAS;_smb._tcp;local;nas.local;192.168.20.10;445;\"\"\n"
                 "=;eth0;IPv4;Backup box;_smb._tcp;local;backup.local;192.168.20.11;445;\"\"\n")
        items = gwservices.parse_avahi(avahi, ["192.168.20.0/24"])
        items = gwservices.clean(items, ["192.168.20.0/24"], gwservices.MAX_PEER)
        return gwservices.feed_hash(items), items

    def own_canon_server(self):
        """Примесь своих списков сервера: канон из правок шлюза (настоящее слияние)."""
        from awgbot.domain.services.gwchannel.own import OwnListsMixin
        obj = _mixin(OwnListsMixin, db=_MemDb([self._gw()], [self._dev()]),
                     _gwlink_key=lambda s, k, slot: f"{k}_{slot}")
        run, events = self.own_events()
        obj.gwlink_own_in(SLOT, run, events)
        return obj

    def own_for(self):
        return self.own_canon_server().gwlink_own_for(self._gw())

    def server_flow(self) -> list[dict]:
        """hello шлюза → то, что сервер шлёт в ответ: role (первым, с нонсом),
        копия настроек, фиды, сервисы соседей, свои списки — боевым разбором hello."""
        srv, sess, writer = self._server(self.server_services())
        sess.hello = False
        hello = dict(self.gateway_hello(bare=True)["raw"])
        # эталон — слова сервера шлюзу прежнего выпуска: новую форму канала такой шлюз не называет
        # (шлюзу, назвавшему её, сервер отвечает новой формой — её сверяют свои тесты)
        if isinstance(hello.get("caps"), list):
            hello["caps"] = [c for c in hello["caps"] if c != NEW_FORM_CAP]
        asyncio.run(srv._handle(self._gw(), sess, hello))
        return self._srv_lines(writer)

    def server_messages(self) -> dict:
        out: dict[str, list] = {}

        def add(rows):
            for r in rows:
                out.setdefault(r["kind"], []).append(r)

        add(self.server_flow())
        # копия настроек: все три ответа на hello — настоящим решением сервера
        from awgbot.domain import gwkeep
        items = self.keep_items()
        block = {"v": gwkeep.V, "hash": gwkeep.print_(items), "at": "2023-11-14T20:00:00+03:00",
                 "got": "2023-11-14T20:00:05+03:00", "agent": VERSION, "dev": DUMMY_DEV_PUB, "items": items,
                 "traffic": {"month": "2023-11", "rx": 1048576, "tx": 2097152}}
        cases = [("keep_none", None, ("", True, True)),
                 ("keep_back", block, ("", True, False)),
                 ("keep_back", dict(block, dev="DUMMY-other-device"), ("", True, False)),
                 ("keep_ok", block, (block["hash"], False, False))]
        for want, blk, (have, new, fresh) in cases:
            reply = self._keep_server(blk).gwkeep_hello(SLOT, have, new, fresh)
            assert reply[0] == want, (want, reply)
            srv, sess, writer = self._server(self.server_services())
            sess.sn_sent = True
            sess.caps = ["keep1"]
            body = reply[1]

            async def _go(kind=want, body=body, srv=srv):
                await srv.send(SLOT, kind, body)
            asyncio.run(_go())
            add(self._srv_lines(writer))
        # restore — тоже keep_back, но с «other»
        rb = dict(block, offer="restore", offer_from="2023-11-01T10:00:00+03:00")
        reply = self._keep_server(rb).gwkeep_hello(SLOT, "", False, False)
        srv, sess, writer = self._server(self.server_services())
        sess.sn_sent = True
        asyncio.run(srv.send(SLOT, reply[0], reply[1]))
        add(self._srv_lines(writer))
        # фиды: подтверждение «у тебя те же» и доставка частями (часть уменьшена — README)
        srv, sess, writer = self._server(self.server_services())
        sess.sn_sent = True
        sess.lists_have = self.feeds()["hash"]
        asyncio.run(srv.deliver_lists(SLOT))
        old = self.gwlink.CHUNK
        self.gwlink.CHUNK = 48
        try:
            srv2, sess2, writer2 = self._server(self.server_services())
            sess2.sn_sent = True
            asyncio.run(srv2.deliver_lists(SLOT))
        finally:
            self.gwlink.CHUNK = old
        add(self._srv_lines(writer))
        add(self._srv_lines(writer2))
        # документ конфигурации
        srv, sess, writer = self._server(self.server_services())
        sess.sn_sent = True
        asyncio.run(srv.deliver_cfg(SLOT))
        add(self._srv_lines(writer))
        # просьба о полном снимке — разрыв нумерации дельт
        srv, sess, writer = self._server(self.server_services())
        sess.sn_sent = True
        srv.services.gwlink_snapshot_in = lambda *a: False
        asyncio.run(srv._handle(self._gw(), sess, {"t": "delta", "rev": 5, "seq": 2, "ts": NOW}))
        add(self._srv_lines(writer))
        # смена ключей линка
        add(self.server_rekey())
        # набор обновлений
        add(self.server_upd())
        # слова кворума
        add(self.server_quorum())
        # ответ на свои правки — канон с upto (после own_ev) уже в hello-потоке; keep → keep_ok
        srv, sess, writer = self._server(self.server_services())
        sess.sn_sent = True
        srv.services.gwkeep_in = lambda slot, body: self._keep_server(None).gwkeep_in(slot, body)
        asyncio.run(srv._handle(self._gw(), sess, {"t": "keep", **self.keep_block()}))
        add(self._srv_lines(writer))
        return out

    def server_rekey(self) -> list[dict]:
        from awgbot.domain.services.gateway_link.rekey import RekeyMixin as SrvRekey
        d = self.tmp
        (d / "gw.next").write_text(self.link_conf_text(DUMMY_NEXT_PRIV, DUMMY_VPS_NEXT_PUB), encoding="utf-8")
        (d / "vps.next").write_text(self.link_conf_text(DUMMY_LINK_PRIV, DUMMY_NEXT_PUB), encoding="utf-8")
        rows: list[dict] = []
        for st in ({"id": "a1b2c3d4e5f6", "state": "staged"},
                   {"id": "a1b2c3d4e5f7", "state": "staged", "auto": "i1"},
                   {"id": "a1b2c3d4e5f8", "state": "staged", "auto": "join"}):
            obj = _mixin(SrvRekey, db=_MemDb([self._gw()], [self._dev()]),
                         _gw_slot=lambda s, slot: self._gw(),
                         gateway_rekey=lambda s, slot, st=st: dict(st),
                         _rekey_paths=lambda s, gw: (str(d / "vps.next"), str(d / "gw.next")),
                         gwlink_agent_caps=lambda s, slot: ["cfg1", "rekey2"])
            body = obj.gateway_rekey_next_body(SLOT)
            services = self.server_services()
            services.gateway_rekey_next_body = lambda slot, body=body: body
            srv, sess, writer = self._server(services)
            sess.sn_sent = True
            asyncio.run(srv.deliver_rekey(SLOT))
            rows += self._srv_lines(writer)
        # отзыв, ждавший сессии, и link_go по ответу ready
        services = self.server_services()
        services.gateway_rekey_cancel_peek = lambda slot: "a1b2c3d4e5f6"
        services.gateway_rekey_cancel_done = lambda *a: None
        srv, sess, writer = self._server(services)
        sess.sn_sent = True
        asyncio.run(srv.deliver_rekey(SLOT))
        services = self.server_services()
        services.gateway_rekey_ack_in = lambda slot, msg: ("go", [])
        services.gateway_rekey_go = lambda slot: None
        services.gateway_rekey_commit = lambda slot: (False, [])
        srv2, sess2, writer2 = self._server(services)
        sess2.sn_sent = True

        async def _ack():
            await srv2.rekey_ack_in(SLOT, {"t": "link_ack", "id": "a1b2c3d4e5f6", "state": "ready", "error": ""})
            for t in asyncio.all_tasks() - {asyncio.current_task()}:
                t.cancel()
        asyncio.run(_ack())
        return rows + self._srv_lines(writer) + self._srv_lines(writer2)

    def server_upd(self) -> list[dict]:
        from awgbot.domain.fleet.order import _upd_body
        from awgbot.runtime.linkserver import upd as lsupd
        rows: list[dict] = []
        sends = [
            (SLOT, "upd", _upd_body({"id": "a1b2c3d4", "target": "v4.2.1", "digest": "sha256:" + "ab" * 32,
                                     "why": "fleet", "hold": True, "tries": 0})),
            (SLOT, "upd", _upd_body({"id": "a1b2c3d5", "target": "v4.2.1", "why": "catchup", "tries": 2})),
            (SLOT, "upd_commit", {"id": "a1b2c3d4"}),
            (SLOT, "upd_revert", {"id": "a1b2c3d4", "to": "v4.2.0"}),
        ]
        for slot, what, body in sends:
            srv, sess, writer = self._server(self.server_services())
            sess.sn_sent = True
            asyncio.run(lsupd._send(srv, slot, what, body))
            rows += self._srv_lines(writer)
        return rows

    def schema_body(self, kind: str, kinds: dict, **over) -> dict:
        """Тело вида по словарю кода (util/pairproto): каждое поле вида с
        постоянным значением своего типа. Форма — из кода, значения — вход."""
        fill = {str: "a", int: 3, list: [], dict: {}, bool: True}
        _who, fields = kinds[kind]
        body = {}
        for name, (typ, _cap) in fields.items():
            body[name] = fill[typ] if not isinstance(fill[typ], (list, dict)) else type(fill[typ])()
        body.update(over)
        return body

    def server_quorum(self) -> list[dict]:
        """Слова кворума своему шлюзу по каналу конфигурации: тело — по словарю
        гостевого канала (те же слова), «tgt» — добавка самого сервера
        (reserve/quorum/returns._quorum_to_own_gw), отправка — send_quorum."""
        from awgbot.domain.services.reserve.quorum.returns import ReserveQuorumReturnsMixin
        gk = self.pairproto.GUEST_KINDS
        own = _mixin(ReserveQuorumReturnsMixin)
        rows: list[dict] = []
        bodies = {"qask": {"l": "a", "g": 4}, "qtake": {"l": "a", "e": 12}, "qrel": {"l": "a", "e": 12},
                  "qneed": {"l": "a", "q_gen": 3, "since": "2023-11-14T20:00:00+03:00", "qf": "0123456789abcdef"},
                  "qpause": {"l": "a", "until": "2023-11-14T20:05:00+03:00", "dur": 300},
                  "qstate": {"l": "a", "e": 12, "holder": "self", "r": "lead"}}
        from awgbot.domain.services.reserve.quorum.fence import ReserveQuorumFenceMixin
        from awgbot.util.quorum.members import Members
        from awgbot.util.quorum.timing import Timing
        m = Members.make("a", 4, ["a", "b", f"a{SLOT}"])
        fence = _mixin(ReserveQuorumFenceMixin, reserve_quorum_mine=lambda s: m,
                       reserve_quorum_active=lambda s: True, reserve_online=lambda s: False,
                       reserve_quorum_timing=lambda s: Timing.from_settings({}, 15))
        for kind in ("qask", "qtake", "qrel", "qneed", "qpause", "qstate"):
            body = self.schema_body(kind, gk, **bodies[kind])
            assert self.pairproto.check(self.pairproto.GUEST_PROTO, kind, body, self.pairproto.RESERVE) == body
            if kind == "qpause":
                # плановая пауза — настоящим ограждением (reserve/quorum/fence): срок и длительность — его
                acts = [a for a in fence.reserve_quorum_pause_actions() if a[0] == "gwlink"]
            elif kind in ("qask", "qtake", "qrel"):
                # своему шлюзу о своём клоне — с «tgt» самого сервера (reserve/quorum/returns)
                acts = own._quorum_to_own_gw(f"a{SLOT}", kind, body)
            else:
                # qneed и qstate шлюз 4.2.0 по каналу конфигурации принимает (dispatch), а сервер
                # 4.2.0 туда их не шлёт (только по гостевому каналу) — форма из словаря, без «tgt»
                acts = [("gwlink", SLOT, kind, body)]
            assert acts and acts[0][0] == "gwlink", acts
            _what, slot, k, b = acts[0]
            srv, sess, writer = self._server(self.server_services())
            sess.sn_sent = True
            asyncio.run(srv.send_quorum(slot, k, b))
            rows += self._srv_lines(writer)
        return rows

    # ── документ конфигурации ──

    def link_conf_text(self, priv: str, peer_pub: str) -> str:
        return ("[Interface]\nAddress = 10.99.1.2/30\nPrivateKey = " + priv + "\n"
                "Jc = 4\nJmin = 40\nJmax = 70\nS1 = 11\nS2 = 22\nH1 = 101\nH2 = 202\nH3 = 303\nH4 = 404\n"
                "\n[Peer]\nPublicKey = " + peer_pub + "\nPresharedKey = " + DUMMY_LINK_PSK + "\n"
                "Endpoint = 203.0.113.10:51821\nAllowedIPs = 10.99.1.1/32\nPersistentKeepalive = 25\n")

    def probe_conf_text(self) -> str:
        return ("[Interface]\nAddress = 169.254.88.11/32\nPrivateKey = " + DUMMY_RSV_PRIV + "\n"
                "\n[Peer]\nPublicKey = " + DUMMY_ZONE_PUB + "\nEndpoint = 198.51.100.20:51990\n"
                "AllowedIPs = 169.254.88.1/32\nPersistentKeepalive = 25\n")

    def uplink_conf_text(self) -> str:
        return ("[Interface]\nPrivateKey = " + DUMMY_DEV_PRIV + "\nAddress = 10.8.1.50/32\n"
                "Jc = 4\nJmin = 40\nJmax = 70\nS1 = 11\nS2 = 22\nH1 = 101\nH2 = 202\nH3 = 303\nH4 = 404\n"
                "Table = off\n\n[Peer]\nPublicKey = " + DUMMY_SRV_PUB + "\nPresharedKey = " + DUMMY_LINK_PSK + "\n"
                "Endpoint = vpn.example.net:43125\nAllowedIPs = 0.0.0.0/0\nPersistentKeepalive = 25\n")

    def cfg_mixin(self, *, tg: bool = True):
        """Примесь документа сервера (gwchannel/cfg) с разделами резерва и кворума
        (reserve/gwside, reserve/quorum/probes) — на заглушках соседей."""
        from awgbot.domain.services.gwchannel import cfg as cfgmod
        from awgbot.domain.services.reserve import gwside
        from awgbot.domain.services.reserve.quorum import probes
        from awgbot.domain.services import selfhost
        from awgbot.infra import nftguard
        from awgbot.util.quorum.members import Members
        from awgbot.util.quorum.timing import Timing
        src = self.tmp / "gw-awggw1.conf"
        src.write_text(self.link_conf_text(DUMMY_LINK_PRIV, DUMMY_SRV_PUB), encoding="utf-8")
        live = self.tmp / "awggw1.conf"
        live.write_text("[Interface]\nListenPort = 51821\n", encoding="utf-8")
        real_open = open

        def _open(path, *a, **k):
            p = str(path)
            if p == "/root/gw-awggw1.conf":
                p = str(src)
            elif p.endswith("/awggw1.conf"):
                p = str(live)
            return real_open(p, *a, **k)
        cfgmod.open = _open                            # type: ignore[attr-defined]
        try:                                           # дерево со службой хоста: конфиги линка отдаёт она
            from awgbot.infra import hostfiles
        except ImportError:                            # дерево 4.2.0: читает сам процесс (`open` выше)
            hostfiles = None

        def _text(path):
            with _open(path, encoding="utf-8") as f:
                return f.read()
        if hostfiles is not None:
            hostfiles.side = lambda link, stage="live": _text(f"/root/gw-{link}.conf")
            hostfiles.open_text = lambda iface, stage="live": _text(f"/etc/amnezia/amneziawg/{iface}.conf")
        cfgmod.own_host = lambda: "vpn.example.net"
        cfgmod.socket = types.SimpleNamespace(gethostname=lambda: "awg-srv")
        selfhost.own_host = lambda: "vpn.example.net"
        nftguard.tunnel_nets = lambda: ["95.167.0.0/16"]
        w = self
        gw = self._gw()
        acc = types.SimpleNamespace(login="gw@example.net", password="DUMMY-mail-password",
                                    imap_host="imap.example.net", imap_port=993,
                                    smtp_host="smtp.example.net", smtp_port=465)
        m = Members.make("a", 4, ["a", "b", f"a{SLOT}", "a2"])

        class C(cfgmod.CfgMixin, gwside.ReserveGwSideMixin, probes.ReserveQuorumProbesMixin):
            db = _MemDb([gw], [w._dev()])

            def _gwlink_key(self, k, slot):
                return f"{k}_{slot}"

            def _lan_env(self, g):
                return {"LAN_MODE": "1", "LAN_SUBNETS": "192.168.10.0/24", "RESOLVER": "",
                        "PEER_LAN_NETS": "192.168.20.0/24"}

            def _gw_ssh_allow(self):
                return ["10.8.1.2"]

            def gateway_uplink_conf(self, dev):
                return w.uplink_conf_text()

            def gw_bot_token(self, slot):
                return DUMMY_BOT_TOKEN

            def gateway_token_pushed(self, slot, token):
                return True

            def email_account(self):
                return acc

            # резерв
            def reserve_paired(self):
                return True

            def reserve_gw_links(self):
                return {str(SLOT): {"priv": DUMMY_RSV_PRIV, "psk": DUMMY_RSV_PSK,
                                    "zone": {"pub": DUMMY_ZONE_PUB, "port": 51900, "cidr": "10.98.1.0/30",
                                             "host": "198.51.100.20", "chan": 8789,
                                             "obf": {"Jc": "4", "Jmin": "40", "Jmax": "70"}}}}

            def gwlink_agent_caps(self, slot):
                return ["cfg1", "rsv1", "quo1"] + (["rsvtg1"] if tg else [])

            def reserve_peer_state(self):
                return {"caps": ["rsvtg1"]}

            def reserve_peer_name(self):
                return "awg-beta"

            def reserve_gw_state(self):
                return "idle"

            def reserve_move_gen(self):
                return 2

            def reserve_dns_name(self):
                return "vpn.example.net"

            def reserve_peer_ip(self):
                return "198.51.100.20"

            # кворум
            def reserve_quorum_mine(self):
                return m

            def reserve_quorum_proposed(self):
                return None

            def reserve_probe_conf(self, node, target):
                return w.probe_conf_text() if target == "h" else ""

            def reserve_quorum_gw_point(self, slot):
                return {"x": 2, "y": "ab" * 16, "q_gen": 3, "qf": "0123456789abcdef"}

            def reserve_probes(self):
                return {"a": {"port": 51990}}

            def reserve_quorum_epoch(self):
                return 12

            def reserve_quorum_timing(self):
                return Timing.from_settings({}, 15)
        return C()

    def cfg_doc(self, *, tg: bool = True) -> dict:
        from awgbot.domain import gwcfg
        obj = self.cfg_mixin(tg=tg)
        doc = obj.gwcfg_doc(self._gw())
        missing = [s for s in gwcfg.SECTIONS if doc["sections"].get(s) is None]
        assert not missing, f"разделы не собрались: {missing}"
        return gwcfg.build(doc["gen"], doc["hash"], doc["sections"])

    # ══ шлюз → сервер (runtime/linkclient) ═══════════════════════════════════

    def _client(self, services):
        from awgbot.runtime import linkclient
        c = linkclient.LinkClient(services)
        writer = _Writer()
        c._writer = writer
        c._key = self.key
        c._sn = SERVER_NONCE
        return c, writer

    def _cli_lines(self, writer: _Writer, *, hello: bool = False) -> list[dict]:
        out = []
        for line in writer.lines:
            head = json.loads(base64.urlsafe_b64decode(line.decode()[4:].split(".")[0] + "=="))
            nonce = b"" if head["t"] == "hello" else SERVER_NONCE
            out.append(_sub(head["t"], self.entry(head["t"], line, nonce)))
        return out

    def keep_gateway(self, *, fresh: bool = False):
        """Примесь копии настроек шлюза: сбор подменён (он читает conf и юнит хоста),
        отпечаток, чистота установки и блок — настоящие."""
        from awgbot.domain.gateway.keep import KeepMixin as GwKeep
        from awgbot.domain import gwkeep
        w = self
        db = _MemDb()
        db.set_state("gw_traffic", json.dumps({"month": "2023-11", "rx": 1048576, "tx": 2097152}))
        obj = _mixin(GwKeep, db=db, keep_collect=lambda s: gwkeep.clean(w.keep_items()))
        if fresh:
            db.set_state("agent_first_start_at", "2023-11-14T20:00:00+03:00")
            obj.keep_base_note()
        return obj

    def keep_block(self) -> dict:
        return self.keep_gateway().keep_block()

    def own_gateway(self):
        from awgbot.domain.gateway.ownlists import OwnListsMixin as GwOwn
        cls = type("_OnGwOwn", (GwOwn,), {"db": _MemDb(), "_own_run": ""})
        return cls()

    def own_events(self):
        obj = self.own_gateway()
        obj._own_add_events([("example.org", "vpn"), ("example.ru", "ru")], init=True)
        obj._own_add_events([("old.example.net", "del")])
        return obj.own_pending_events()

    def client_services(self, *, joining: dict | None = None, keep_fresh: bool = False, bare: bool = False):
        """bare — шлюз без фидов и записей соседей (hello с пустыми отпечатками)."""
        w = self
        keep = self.keep_gateway(fresh=keep_fresh)

        class G:
            channel = _Channel()

            def lan_feeds_applied_hash(self):
                return "" if bare else w.feeds()["hash"]

            def services_applied_hash(self):
                return "" if bare else w.peer_services()[0]

            def own_applied_hash(self):
                return "ef" * 32

            def keep_hello(self):
                return keep.keep_hello()

            def join_hello(self):
                return dict(joining or {})

            def join_active(self):
                return bool(joining)
        return G()

    def gateway_hello(self, *, joining: dict | None = None, keep_fresh: bool = False, bare: bool = False) -> dict:
        """hello шлюза — настоящим подключением клиента до первого ответа сервера."""
        from awgbot.runtime import linkclient
        c = linkclient.LinkClient(self.client_services(joining=joining, keep_fresh=keep_fresh, bare=bare))
        c._key = self.key
        writer = _Writer()

        async def _open(*_a, **_k):
            return _Reader(), writer
        old = (linkclient.server_address, linkclient.server_port, asyncio.open_connection)
        linkclient.server_address = lambda: "10.99.1.1"
        linkclient.server_port = lambda: 8787
        asyncio.open_connection = _open               # type: ignore[assignment]
        c._channel_key = lambda: self.key             # type: ignore[method-assign]
        try:
            asyncio.run(c._connect_once())
        finally:
            linkclient.server_address, linkclient.server_port, asyncio.open_connection = old
        assert len(writer.lines) == 1, "hello — одна строка до ответа сервера"
        return self.entry("hello", writer.lines[0], b"")

    def join_hello_fields(self) -> dict:
        """Поля hello сопряжения — настоящим доменом шлюза (domain/gateway/join)."""
        from awgbot.domain.gateway import join as gjoin
        gjoin.socket = types.SimpleNamespace(gethostname=lambda: "gw-one")
        st = {"id": "0123456789abcdef", "state": "pairing", "eph_priv": DUMMY_JOIN_EPH_PRIV}
        obj = _mixin(gjoin.GatewayJoinMixin, join_state=lambda s: dict(st), _join_save=lambda s, x: None)
        return obj.join_hello()

    def snapshot(self) -> dict:
        """Снимок шлюза — настоящим сбором (domain/gateway/monitor → gwsnapshot.collect)
        на подставном юните, конфиге линка и поколении AWG."""
        from awgbot.domain.gateway.monitor import MonitorMixin
        from awgbot.infra import awglock, bootid, gwguard
        env = {"ADMIN_IPS": "10.8.1.2", "LAN_SUBNETS": "192.168.10.0/24", "LAN_MODE": "1", "RESOLVER": "",
               "PEER_LAN_NETS": "192.168.20.0/24"}
        gwguard.unit_env = lambda k: env.get(k, "")
        gwguard.script_status = lambda: {"LAN_ADDR": "192.168.10.2"}
        gwguard.lan_mode = lambda: True
        awglock.generation = lambda: 2
        bootid.read_boot_id = lambda: "0b0b0b0b-0000-4000-8000-000000000001"
        conf = self.tmp / "awggw.conf"
        conf.write_text("# awg-bot: контракт линка 1\n" + self.link_conf_text(DUMMY_LINK_PRIV, DUMMY_SRV_PUB),
                        encoding="utf-8")
        self.config.GW_LINK_CONF = str(conf)
        status = types.SimpleNamespace(egress_ok=True)
        prints = {"gen": 18, "env": "0123456789abcdef", "link": "1123456789abcdef", "uplink": "2123456789abcdef",
                  "mail": "3123456789abcdef", "token": "4123456789abcdef", "server": "5123456789abcdef",
                  "reserve": "6123456789abcdef", "quorum": "7123456789abcdef"}
        obj = _mixin(MonitorMixin, cached_status=lambda s, age: status,
                     peer_nets_missing=lambda s, info: ["192.168.30.0/24"], _guard_info=None,
                     gateway_mark_status=lambda s: "ok", bot_username="awg_gw_one_bot", bot_name="Шлюз один",
                     cfg_fingerprints=lambda s: dict(prints))
        return obj.gw_snapshot()

    def client_messages(self) -> dict:
        out: dict[str, list] = {}

        def add(rows):
            for r in rows:
                out.setdefault(r["kind"], []).append(r)

        hello = self.gateway_hello()
        out["hello"] = [_sub("hello", hello), _sub("hello", self.gateway_hello(keep_fresh=True))]
        G = self.client_services
        # снимок и дельта
        snap = self.snapshot()
        svc = G()
        svc.gw_snapshot = lambda: dict(snap)
        c, writer = self._client(svc)
        asyncio.run(c.push(full=True))
        changed = dict(snap, egress_ok=False, peer_nets=None)
        svc.gw_snapshot = lambda: dict(changed)
        svc.gateway_claim_if_needed = lambda: None
        asyncio.run(c.push())
        add(self._cli_lines(writer))
        # свои SMB и ответы на доставки
        svc = G()
        from awgbot.domain import gwservices
        svc.services_local = lambda: gwservices.parse_avahi(
            "=;eth0;IPv4;NAS;_smb._tcp;local;nas.local;192.168.10.10;445;\"\"\n", ["192.168.10.0/24"])
        digest, items = self.peer_services()
        svc.apply_peer_services = lambda d, it: {"ok": True, "hash": d, "n": len(it), "error": ""}
        svc.apply_lan_feeds = lambda d, z: {"ok": True}
        c, writer = self._client(svc)
        asyncio.run(c.push_services())
        asyncio.run(c._apply_peer_services({"t": "peer_svc", "hash": digest, "items": items}))
        asyncio.run(c._apply_lists(self.feeds()["hash"], "eJwDAAAAAAE="))
        svc.apply_lan_feeds = lambda d, z: {"ok": False, "error": "режим без VPN выключен"}
        asyncio.run(c._apply_lists(self.feeds()["hash"], "eJwDAAAAAAE="))
        add(self._cli_lines(writer))
        # свои списки: правки и ответ на канон
        run, events = self.own_events()
        svc = G()
        svc.own_pending_events = lambda: (run, events)
        _digest, own_body = self.own_for()
        svc.apply_own_lists = lambda body: {"ok": True, "hash": body.get("hash"), "n": len(body.get("items") or []),
                                            "error": ""}
        svc.own_fill = lambda path: (True, "")
        c, writer = self._client(svc)
        asyncio.run(c.push_own())
        asyncio.run(c._apply_own({"t": "own_set", **own_body}))
        add(self._cli_lines(writer))
        # документ: ответы во всех исходах
        add(self.client_cfg_acks())
        # копия настроек
        svc = G()
        keep = self.keep_gateway()
        svc.keep_section = lambda: ""
        svc.keep_due = lambda: True
        svc.keep_block = keep.keep_block
        svc.keep_sent = lambda b: None
        svc.keep_ask_drop = lambda: False
        svc.keep_acked = lambda d: None
        c, writer = self._client(svc)
        asyncio.run(c._keep_reply({"t": "keep_none"}))
        add(self._cli_lines(writer))
        # смена ключей линка
        add(self.client_rekey())
        # набор обновлений
        add(self.client_upd())
        # взгляд голосующего
        add(self.client_qview())
        return out

    def client_cfg_acks(self) -> list[dict]:
        """cfg_ack — настоящим применением документа (domain/gateway/cfg/apply) там, где
        оно не трогает хост, и ответом человека на вопрос (cfg_answer_ack)."""
        from awgbot.domain import gwcfg
        from awgbot.domain.gateway.cfg.apply import CfgApplyMixin
        doc = self.cfg_doc()
        acks = []
        # документ не прошёл проверку — ответ «*»
        apply = _mixin(CfgApplyMixin, cfg_link_cidr=lambda s: LINK_CIDR, cfg_link_address=lambda s: "10.99.1.2/30",
                       cfg_link_fixed=lambda s: None, _cfg_iface_nets=lambda s: [])
        bad = dict(doc, env=dict(doc["env"], CLIENT_SUBNET="not-a-subnet"))
        acks.append(apply.apply_cfg(bad)["ack"])
        # юнит обвязки ещё работает — временный отказ (retry)
        apply2 = _mixin(CfgApplyMixin, db=_MemDb(), _SERVER_NAME_KEY="gw_server_name",
                        cfg_link_cidr=lambda s: LINK_CIDR, cfg_link_address=lambda s: "10.99.1.2/30",
                        cfg_link_fixed=lambda s: None, _cfg_iface_nets=lambda s: [],
                        cfg_apply_env_link=lambda s, env, link: {"retry": True, "error": "юнит обвязки ещё работает"})
        acks.append(apply2.apply_cfg(doc)["ack"])
        # обычные исходы: применено, ждёт человека (wait), отклонено, не применилось
        prints = {s: (getattr(gwcfg, f"{s}_print", None)) for s in gwcfg.SECTIONS}
        assert prints
        from awgbot.domain.services.gwchannel.cfg import CfgMixin
        sp = CfgMixin.gwcfg_prints({s: doc.get(s) for s in gwcfg.SECTIONS})
        acks.append(gwcfg.ack_build(doc["gen"], doc["hash"],
                                    applied=["server", "env", "link", "token", "reserve", "quorum"],
                                    wait={"mail": sp["mail"], "uplink": sp["uplink"]}))
        acks.append(gwcfg.ack_build(doc["gen"], doc["hash"], applied=["server", "env", "link"],
                                    failed={"token": "Telegram не принял токен"}))
        # ответы человека — тем же доменом
        for answer in ({"ok": True, "section": "mail", "gen": doc["gen"], "hash": doc["hash"], "accepted": True},
                       {"ok": True, "section": "uplink", "gen": doc["gen"], "hash": doc["hash"], "accepted": False,
                        "print": sp["uplink"]},
                       {"ok": True, "section": "uplink", "gen": doc["gen"], "hash": doc["hash"], "accepted": True,
                        "failed": "аплинк не поднялся"}):
            acks.append(CfgApplyMixin.cfg_answer_ack(apply, answer))
        queue = [{**a, "at": "2023-11-14T22:13:20+03:00"} for a in acks]
        svc = self.client_services()
        svc.cfg_ack_pending_get = lambda: queue[0] if queue else {}
        svc.cfg_ack_pending_clear = lambda: queue.pop(0)
        c, writer = self._client(svc)
        asyncio.run(c.flush_cfg_ack())
        return self._cli_lines(writer)

    def client_rekey(self) -> list[dict]:
        svc = self.client_services()
        replies = [{"reply": {"id": "a1b2c3d4e5f6", "state": "asked", "error": ""}},
                   {"reply": {"id": "a1b2c3d4e5f6", "state": "ready", "error": ""}},
                   {"reply": {"id": "a1b2c3d4e5f6", "state": "declined", "error": "идёт другая смена ключей"}}]
        # ответы домена шлюза — настоящими ветками rekey_next_in там, где они не трогают хост
        rows: list[dict] = []
        c, writer = self._client(svc)
        for r in replies:
            svc.rekey_next_in = lambda msg, r=r: r
            asyncio.run(c._rekey_next({"t": "link_next", "id": "a1b2c3d4e5f6"}))
        svc.rekey_go = lambda msg: {"ok": False, "error": "линк на новых ключах не поднялся", "quiet": True}
        asyncio.run(c._rekey_go({"t": "link_go", "id": "a1b2c3d4e5f6"}))
        for done in ({"id": "a1b2c3d4e5f6", "ok": True, "keys": "new"},
                     {"id": "a1b2c3d4e5f6", "ok": False, "keys": "old"}):
            svc.rekey_server_answered = lambda done=done: {"done": done, "note": "", "msg": None}
            asyncio.run(c._rekey_answered())
        rows += self._cli_lines(writer)
        return rows

    def client_upd(self) -> list[dict]:
        from awgbot.domain.gateway.upd import GatewayUpdMixin
        rows = []
        obj = _mixin(GatewayUpdMixin, db=_MemDb())
        assert obj.upd_in({"t": "upd", "id": "a1b2c3d4", "target": "v4.2.1", "digest": "sha256:" + "ab" * 32,
                           "why": "fleet", "hold": True, "tries": 0}) == "new"
        acks = [obj._upd_state("done", step="v4.2.1")]
        obj._upd_state("applying", step="v4.2.1")
        assert obj.upd_in({"t": "upd", "id": "a1b2c3d5", "target": "v4.2.2"}) == "busy"
        acks.append(obj.upd_ack_pending())
        acks.append(obj._upd_state("failed", error="проверка подписи не прошла"))
        svc = self.client_services()
        pending = list(acks)
        svc.upd_ack_pending = lambda: pending[0] if pending else {}
        svc.upd_ack_clear = lambda: pending.pop(0)
        c, writer = self._client(svc)
        while pending:
            asyncio.run(c.flush_upd_ack())
        rows += self._cli_lines(writer)
        return rows

    def client_qview(self) -> list[dict]:
        """qview — настоящим взглядом голосующего шлюза (domain/gateway/reserve/quorum)
        и отправкой гостевого такта в канал конфигурации (runtime/guestlink)."""
        from awgbot.util.quorum.probe import Info
        store = self.tmp / "quo.json"
        rows: list[dict] = []
        info = Info.from_dict({"hs": 37, "flow": True, "at": "2023-11-14T22:13:00+03:00"}) \
            if hasattr(Info, "from_dict") else None
        for w, inf in (("see", info), ("uns", None)):
            # le — эпоха последнего ответа сервера: её несёт только гостевой канал, сюда она не идёт
            voter = types.SimpleNamespace(epoch=12, info=lambda inf=inf: inf, said_no=lambda now: None, le=None)
            sect = {"g": 4, "views": {}}
            obj = _gw_voter(sect, store)
            acts = obj._quorum_view_changed("awgqah", {"l": "a", "target": "h"}, voter, w)
            body = next(a[2] for a in acts if a[0] == "link")
            svc = self.client_services()
            c, writer = self._client(svc)
            from awgbot.runtime import guestlink, linkclient
            old = linkclient.ensure
            linkclient.ensure = lambda services, c=c: c     # клиент уже «на связи», без своего цикла
            try:
                asyncio.run(guestlink.run_actions(svc, [("link", "qview", body)]))
            finally:
                linkclient.ensure = old
            rows += self._cli_lines(writer)
        return rows

    # ══ сопряжение (join1) ═════════════════════════════════════════════════════

    def join_messages(self) -> dict:
        fields = self.join_hello_fields()
        hello = self.gateway_hello(joining=fields)
        rows = []
        from awgbot.runtime import linkserver
        from awgbot.runtime.linkserver.common import _Session
        # отказы до кода — ответом на hello сопряжения (gwjoin_hello), после — закрытием сопряжения
        for why in ("gone", "bad", "sessions"):
            services = self.server_services()
            services.gwjoin_hello = lambda slot, msg, why=why: {"ok": False, "why": why}
            srv = linkserver.LinkServer(services)
            writer = _Writer()
            sess = _Session(writer, self.key)
            sess.sn, sess.cn = SERVER_NONCE, CLIENT_NONCE
            asyncio.run(srv._serve_join(_Reader(), SLOT, sess, hello["raw"], 1))
            rows += self._srv_lines(writer)
        for why in ("code", "cancel", "expired"):
            services = self.server_services()
            services.gwjoin_revert = lambda slot, reason: ""
            srv = linkserver.LinkServer(services)
            srv.ensure = lambda: asyncio.sleep(0)       # type: ignore[method-assign]
            writer = _Writer()
            sess = _Session(writer, self.key)
            sess.sn, sess.cn = SERVER_NONCE, CLIENT_NONCE
            srv._join_sessions[SLOT] = sess
            asyncio.run(srv.join_close(SLOT, why))
            rows += self._srv_lines(writer)
        return {"hello": [_sub("hello", hello)], "join_refused": rows}

    # ══ пара и гостевой канал ══════════════════════════════════════════════════

    PAIR_STABLE = ("hello", "ping", "pong", "slots", "slots_ok", "qmem", "qmem_ok", "qprobe", "qkeys",
                   "qkeys_ok", "qview", "qstate", "qpause")
    PAIR_HELLO_IDENTITY = ("pair", "eph", "name", "version", "caps", "gen", "ports", "bot", "gw", "floor")

    def _spec(self, kinds: dict, names, *, drop=()) -> dict:
        pp = self.pairproto
        out = {}
        for k in names:
            who, fields = kinds[k]
            out[k] = {"from": who,
                      "fields": {n: [t.__name__, cap] for n, (t, cap) in fields.items() if n not in drop},
                      "optional": sorted(f for f in pp.OPTIONAL.get(k, ()) if f not in drop)}
        return out

    def pair_slots_body(self) -> dict:
        """`slots` резерву — настоящей сборкой основы (reserve/gwside) по готовым ключам слота."""
        from awgbot.domain.services.reserve.gwside import ReserveGwSideMixin
        obj = _mixin(ReserveGwSideMixin, db=_MemDb([self._gw()], [self._dev()]), reserve_paired=lambda s: True,
                     reserve_gw_links=lambda s: {str(SLOT): {"priv": DUMMY_RSV_PRIV, "pub": DUMMY_ZONE_PUB,
                                                             "psk": DUMMY_RSV_PSK}},
                     gwlink_agent_caps=lambda s, slot: ["cfg1", "rsv1"], rsv_get=lambda s, k: {},
                     rsv_put=lambda s, k, v: None)
        body = obj.reserve_slots_body()
        assert body, "slots не собрался"
        return body

    def pair_messages(self) -> dict:
        pp, gl = self.pairproto, self.gwlink
        spec = self._spec(pp.PAIR_KINDS, self.PAIR_STABLE)
        # hello обычной сессии — без полей сопряжения (идентичность меняется в следующем выпуске)
        spec["hello"] = self._spec(pp.PAIR_KINDS, ["hello"], drop=self.PAIR_HELLO_IDENTITY)["hello"]
        gspec = self._spec(pp.GUEST_KINDS, list(pp.GUEST_KINDS))
        pkey, gkey = pp.pair_key(DUMMY_PAIR_SECRET), pp.guest_key(DUMMY_RSV_PSK)
        lines = {}
        over = {"hello": {"nonce": gl.nonce_b64(CLIENT_NONCE), "seen": "198.51.100.20"},
                "ping": {"n": "0123456789abcdef"}, "pong": {"n": "0123456789abcdef"},
                "slots": self.pair_slots_body(),
                "slots_ok": {"slots": []}, "qmem": {"l": "a", "g": 4, "members": ["a", "b", "a1", "a2"]},
                "qmem_ok": {"l": "a", "g": 4}, "qview": {"l": "a", "g": 4, "w": "see",
                                                          "since": "2023-11-14T22:13:20+03:00", "e": 12}}
        for k in self.PAIR_STABLE:
            fields = {n: v for n, v in spec[k]["fields"].items()}
            body = {}
            for n, (t, _cap) in fields.items():
                body[n] = {"str": "a", "int": 3, "bool": True, "list": [], "dict": {}}[t]
            if k == "hello":
                body = {}
            body.update(over.get(k, {}))
            sender = pp.ACCEPTOR if pp.PAIR_KINDS[k][0] == pp.ACCEPTOR else pp.INVITER
            pp.check(pp.PAIR_PROTO, k, body, sender)
            nonce = b"" if k == "hello" else SERVER_NONCE
            line = gl.pack(pkey, k, body, seq=3, pad=gl.PAD_DELTA, now=NOW, nonce=nonce)
            lines[k] = {"raw": gl.unpack(pkey, line, nonce=nonce), "line": line.decode()}
        glines = {}
        for k in pp.GUEST_KINDS:
            who = pp.GUEST_KINDS[k][0]
            body = self.schema_body(k, pp.GUEST_KINDS)
            if k == "hello":
                body = {"slot": SLOT, "caps": ["rsv1", "quo1"], "nonce": gl.nonce_b64(CLIENT_NONCE)}
            body.update({kk: vv for kk, vv in over.get(k, {}).items() if kk in pp.GUEST_KINDS[k][1]})
            sender = pp.GATEWAY if who in (pp.GATEWAY, pp.BOTH) else pp.RESERVE
            pp.check(pp.GUEST_PROTO, k, body, sender)
            nonce = b"" if k == "hello" else SERVER_NONCE
            line = gl.pack(gkey, k, body, seq=3, pad=gl.PAD_DELTA, now=NOW, nonce=nonce)
            glines[k] = {"raw": gl.unpack(gkey, line, nonce=nonce), "line": line.decode()}
        return {"pair": {"spec": spec, "packed": lines},
                "guest": {"spec": gspec, "packed": glines}}

    def guest_extra(self) -> dict | None:
        """Гостевой канал сверх словаря 4.2.0 (`pairproto.GUEST_EXTRA`): поля и `qview` шлюза
        резерву без поля `le` (сервер ещё не отвечал) и с ним — настоящим взглядом голосующего
        шлюза (domain/gateway/reserve/quorum), строка — тем же конвертом, что у гостевого
        клиента; и виды сверх того же словаря (`GUEST_EXTRA_KINDS`): `addr` резерва шлюзу.
        Только текущим деревом: у выпуска 4.2.0 этих полей и видов нет — None (README,
        current-only.json)."""
        pp, gl = self.pairproto, self.gwlink
        extra = getattr(pp, "GUEST_EXTRA", None)
        if extra is None:
            return None
        from awgbot.util.quorum.probe import Info
        gkey = pp.guest_key(DUMMY_RSV_PSK)
        info = Info.from_dict({"hs": 37, "flow": True, "at": "2023-11-14T22:13:00+03:00"})
        rows: list[dict] = []
        for le in (None, 13):
            voter = types.SimpleNamespace(epoch=12, info=lambda: info, said_no=lambda now: None, le=le)
            sect = {"g": 4, "views": {}}
            obj = _gw_voter(sect, self.tmp / "quo.json")
            acts = obj._quorum_view_changed("awgqah", {"l": "a", "target": "h"}, voter, "see")
            body = next(a[2] for a in acts if a[0] == "guest")
            assert ("le" in body) == (le is not None), body
            pp.check(pp.GUEST_PROTO, "qview", body, pp.GATEWAY)
            line = gl.pack(gkey, "qview", body, seq=3, pad=gl.PAD_DELTA, now=NOW, nonce=SERVER_NONCE)
            rows.append({"raw": gl.unpack(gkey, line, nonce=SERVER_NONCE), "line": line.decode()})
        fields = {k: {n: [t.__name__, cap] for n, (t, cap) in f.items()} for k, f in extra.items()}
        out = {"fields": fields, "qview": rows}
        # виды сверх словаря 4.2.0 (`GUEST_EXTRA_KINDS`): словарь и строка каждого — `addr` резерва шлюзу
        kinds = getattr(pp, "GUEST_EXTRA_KINDS", None)
        if kinds:
            out["kinds"] = {k: [who, {n: [t.__name__, cap] for n, (t, cap) in f.items()}]
                            for k, (who, f) in kinds.items()}
            body = {"ip": "203.0.113.7"}
            pp.check(pp.GUEST_PROTO, "addr", body, pp.RESERVE)
            line = gl.pack(gkey, "addr", body, seq=3, pad=gl.PAD_DELTA, now=NOW, nonce=SERVER_NONCE)
            out["addr"] = [{"raw": gl.unpack(gkey, line, nonce=SERVER_NONCE), "line": line.decode()}]
        return out

    def pair_prior_st(self) -> dict | None:
        """`st` второй стороне без новой формы канала пары (`id1`) — урезанной сборкой
        (agent/reserve/pair/floor.st_below_floor) из полного тела по словарю кода: без эпизода
        и в идущем эпизоде (её пользователи у меня). Только текущим деревом: у выпуска 4.2.0
        урезанной формы нет — None (README, current-only.json)."""
        try:
            from awgbot.agent.reserve.pair import compat, floor
        except ImportError:                               # выпуск без частей агента
            return None
        if not hasattr(floor, "st_below_floor"):
            return None
        pp, gl = self.pairproto, self.gwlink
        pkey = pp.pair_key(DUMMY_PAIR_SECRET)
        full = self.schema_body("st", pp.PAIR_KINDS)
        full.update(caps=list(compat.CAPS) + list(compat.JOURNAL_CAPS) + ["rsvtg1"], version=VERSION, name="awg-srv",
                    ports=[47999], self="198.51.100.20", out="home", pkg={"gen": 3, "fp": "DUMMY-fp"},
                    admin_id=1000, admin=[{"p": "telegram", "s": "1000"}], in_kind="code", in_by="quorum",
                    in_tg="forced", in_keep={"k": "record", "why": "a", "at": "a"},
                    jrn={"mine": {"line": "a", "e": 3}}, quo={"l": "a", "g": 3, "members": []},
                    rfp={"offer": True, "why": "", "use": ""}, exposed={"code": 3}, tg_pult="a", floor=VERSION)
        rows = []
        for inn in ("idle", "serving"):
            body = floor.st_below_floor({**full, "in": inn})
            pp.check(pp.PAIR_PROTO, "st", body, pp.INVITER)
            line = gl.pack(pkey, "st", body, seq=3, pad=gl.PAD_DELTA, now=NOW, nonce=SERVER_NONCE)
            rows.append({"raw": gl.unpack(pkey, line, nonce=SERVER_NONCE), "line": line.decode()})
        return {"st": rows}

    # ══ закрытые списки ════════════════════════════════════════════════════════

    def kinds(self) -> dict:
        root = self.tree / "awgbot" / "runtime"

        def _str(node):
            return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None

        def sent(paths, senders):
            out = set()
            for path in paths:
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                            and node.func.attr in senders:
                        out.update(k for k in map(_str, node.args[:2]) if k)
            return sorted(out)

        def parsed(paths):
            out = set()

            def is_kind(e):
                if isinstance(e, ast.Name) and e.id == "kind":
                    return True
                return (isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "get"
                        and len(e.args) == 1 and _str(e.args[0]) == "t")
            for path in paths:
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Compare) and is_kind(node.left):
                        for right in node.comparators:
                            vals = right.elts if isinstance(right, ast.Tuple) else [right]
                            out.update(k for k in map(_str, vals) if k)
            return sorted(out)
        # части слушателя сервера — в agent/slots/channel (у тега их нет), на прежнем пути — его сборка
        server = sorted((root / "linkserver").glob("*.py")) + sorted(
            (self.tree / "awgbot" / "agent" / "slots" / "channel").glob("*.py"))
        # части клиента шлюза — в agent/gw/channel (у тега их нет), на прежнем пути — его сборка
        client = sorted((root / "linkclient").glob("*.py")) + sorted(
            (self.tree / "awgbot" / "agent" / "gw" / "channel").glob("*.py"))
        from awgbot.runtime.linkclient import common as lcc
        from awgbot.runtime.linkclient import dispatch
        from awgbot.runtime.linkserver import common as lsc
        from awgbot.domain import gwcfg, gwsnapshot
        pp = self.pairproto
        return {
            "link": {"server_sends": sent(server, ("send", "_join_send")),
                     # проба кворума (qview) уходит в канал из такта гостевого канала шлюза
                     "gateway_sends": sorted(set(sent(client, ("_send", "_send_result", "pack")))
                                             | set(sent([root / "guestlink.py"], ("_send",)))),
                     "server_parses": parsed(server), "gateway_parses": parsed(client),
                     "gateway_quorum_words": list(dispatch.QUORUM_WORDS)},
            # возможности прежней формы; новую шлюз называет сверх них (сторож границы шлюза)
            "caps": {"gateway_hello": [c for c in lcc.CAPS if c != NEW_FORM_CAP],
                     "server_role": list(lsc.SERVER_CAPS)},
            "cfg": {"sections": list(gwcfg.SECTIONS), "env_keys": list(gwcfg.ENV_KEYS),
                    "mail_keys": list(gwcfg.MAIL_KEYS), "cap": gwcfg.CAP, "link_contract": gwcfg.LINK_CONTRACT},
            "snapshot": {"fact_fields": list(gwsnapshot.FACT_FIELDS), "fields": list(gwsnapshot.FIELDS),
                         "bundle_fields": list(gwsnapshot.BUNDLE_FIELDS)},
            "envelope": {"prefix": self.gwlink.PREFIX, "proto": self.gwlink.PROTO,
                         "pad_snap": self.gwlink.PAD_SNAP, "pad_delta": self.gwlink.PAD_DELTA,
                         "nonce_bytes": self.gwlink.NONCE_BYTES, "max_line": self.gwlink.MAX_LINE,
                         "chunk": self.gwlink.CHUNK, "max_chunks": self.gwlink.MAX_CHUNKS},
            "pair": {"proto": pp.PAIR_PROTO, "all_kinds": sorted(pp.PAIR_KINDS),
                     "stable_kinds": list(self.PAIR_STABLE)},
            "guest": {"proto": pp.GUEST_PROTO, "kinds": sorted(pp.GUEST_KINDS)},
        }

    # ══ набор ══════════════════════════════════════════════════════════════════

    def build(self) -> dict[str, object]:
        server = self.server_messages()
        client = self.client_messages()
        cfg = {"cfg": server.pop("cfg"), "cfg_ack": client.pop("cfg_ack"),
               "cfg_without_rsvtg1": [_sub("cfg", self._cfg_line(tg=False))]}
        join = self.join_messages()
        pair = self.pair_messages()
        snap = {"snap": client.pop("snap"), "delta": client.pop("delta")}
        out = {
            "kinds.json": self.kinds(),
            "link-cfg.json": cfg,
            "link-server.json": server,
            "link-gateway.json": client,
            "link-snapshot.json": snap,
            "join.json": join,
            "pair.json": pair["pair"],
            "guest.json": pair["guest"],
        }
        prior_st = self.pair_prior_st()                   # только текущим деревом (current-only.json)
        if prior_st is not None:
            out["pair-prior-st.json"] = prior_st
        guest_extra = self.guest_extra()                  # только текущим деревом (current-only.json)
        if guest_extra is not None:
            out["guest-extra.json"] = guest_extra
        return out

    def _cfg_line(self, *, tg: bool) -> dict:
        services = self.server_services()
        services.gwcfg_due = lambda g: self.cfg_doc(tg=tg)
        srv, sess, writer = self._server(services)
        sess.sn_sent = True
        asyncio.run(srv.deliver_cfg(SLOT))
        rows = self._srv_lines(writer)
        assert len(rows) == 1
        return {k: v for k, v in rows[0].items() if k != "kind"}


def render(content) -> str:
    """Нормализованный JSON эталона: ключи по порядку, UTF-8 как есть, отступ 1."""
    return json.dumps(content, sort_keys=True, ensure_ascii=False, indent=1) + "\n"


def build(tree: Path) -> dict[str, str]:
    """Весь набор кодом дерева: {имя файла: текст эталона}."""
    _prepare(tree)
    import logging
    logging.disable(logging.CRITICAL)
    import awgbot
    origin = Path(awgbot.__file__).resolve()
    assert str(origin).startswith(str(tree.resolve())), f"awgbot взят не из дерева: {origin}"
    return {name: render(content) for name, content in Wire(tree).build().items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tree", required=True, type=Path)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    files = build(args.tree.resolve())
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (args.out / name).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(json.dumps(files, ensure_ascii=False, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
