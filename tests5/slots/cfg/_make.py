"""Стенд порций S4 (документ конфигурации шлюза) и S5 (снимок, копия настроек, свои списки, службы, фиды,
доверенные адреса) поверх общего стенда слотов (`tests5/slots/_make.py`) — все догадки этих порций в одном месте.

Из договора (`agent/slots/api.py`, `model/**`; провод — `agent/wire/gwchan/**`; соседи — их `api.py`):
- разделы документа и их порядок — `doc.SECTIONS`; отпечатки — `prints` (раздел — `section_print`, документ —
  `doc_print`); тело и разбор — `doc.build`/`doc.parse`, ответ шлюза — `doc.ack_build`;
- нужды от нижних (`slots.md` II.5.1): `configs.of_gateway(device)` (текст уже в форме аплинка),
  `configs.own_host/server_name/keepalive`, `resolver.users()`, `peers.params(iface)`, `peers.ifaces()`,
  `identity.admin()`, `notify.mail.secret()`, `devices.admin_addresses()`;
- разделы резерва — порт `Sections.of(slot)` (тело по форме `doc`, отпечаток — от резерва);
- снимок — слова `snap`/`delta` (`snapshot.sanitize`: `null` — «поле исчезло»), разрыв нумерации — `ask{snap}`;
- копия настроек — поля `keep_*` в `hello`, слова `keep`, `keep_ok`, `keep_none`, `keep_back`; свои списки —
  `own_ev`/`own_set`; службы — `svc`/`peer_svc`; фиды — `lists`, `lists_part`, `lists_ok` (`link.feeds_hash`).

Догадки (правятся здесь на стыке; что стоит перенести в общий стенд — в отчёте порции):
1. Транспорт канала. Слушатель `slots.channel` (S8) сам владеет сокетами; как стенд подаёт ему соединение, договор
   не называет. Место — `Gw.transport` общего стенда: объект с `connect() -> Conn`, у соединения `send(line)`,
   `recv(timeout_s) -> bytes | None` (`None` — за срок ничего или сессия закрыта), `close()`. Пока автор S8 его не
   поставил, `Sess` валит тест словами «транспорт не подключён» — это место стыка, а не дефект модуля.
2. Слова одной сессии сервер обрабатывает по порядку: ответ на слово уходит раньше, чем разбирается следующее.
   Отсюда «точка сверки» `Sess.settle()`: слово `upd_ack`, на которое исполнитель `Rider` семейства `upd` отвечает
   словом `upd_commit` с меткой (`RiderStub.replies`) — всё, что сервер послал до ответа, вызвано предыдущими
   словами. Так тест говорит «документ не ушёл», не ожидая по часам.
3. Путь файла фидов (`/var/lib/awg-bot/lan-feeds.json` на хосте) — параметр сборки `feeds_file` (общий стенд его не
   передаёт: сборка подменяется на время `_seal`, остальное — как у общего стенда).
4. Ответы нижних по умолчанию: `configs.of_gateway` — конфиг аплинка устройства (ключ устройства — `key(0x60 +
   номер устройства)`), `resolver.users` — свой резолвер `10.8.0.1`, `peers.params` — параметры интерфейса без I1.
"""
from __future__ import annotations

import base64
import dataclasses
import json
import os
import zlib
from pathlib import Path
from typing import Any, Mapping, Sequence

import pytest

from awgbot.agent.configs.model import Config
from awgbot.agent.notify.mail.model import Draft
from awgbot.agent.peers.model import Params
from awgbot.agent.resolver.model import Users
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import doc, kinds, prints
from awgbot.agent.wire.gwchan.reasons import Reason
from awgbot.agent.wire.keys import pubkey_of
from awgbot.proto.release import VERSION
from awgbot.proto.types import Addr4, IfName, Port

from .. import _make as common
from .._make import SERVER_HOST, Slots, key, link_of, sides

WAIT_S = 10.0                                   # срок ожидания слова сервера (событие, а не пауза: приходит раньше)
BARRIER = "0badc0de"                            # метка точки сверки (форма `upd_id` — 8 hex)
CLIENT_SUBNET = "10.8.0.0/24"
OWN_RESOLVER = "10.8.0.1"
ADAPTERS = [{"p": "telegram", "handle": "gw_one_bot", "name": "Gw one"}]
MAIL = Draft(login="box@example.org", password="DUMMY-mail-password", imap_host="imap.example.org", imap_port=993,
             smtp_host="smtp.example.org", smtp_port=465)
STITCH = "транспорт канала не подключён: место — Gw.transport общего стенда (порция S8)"


def device_priv(device: Any) -> str:
    """Закрытый ключ устройства в конфиге, который отдаёт подставной `configs.of_gateway` (сборка в коде)."""
    return key(0x60 + int(device) % 0x40)


def uplink_text(device: Any) -> str:
    """Конфиг устройства слота в форме аплинка (без `DNS`, `Table = off`) — так его отдаёт `configs.of_gateway`."""
    return ("[Interface]\nPrivateKey = " + device_priv(device) + "\nAddress = 10.8.0.9/32\nTable = off\n"
            "Jc = 4\nH1 = 1234\n\n[Peer]\nPublicKey = " + key(0x20) + "\nPresharedKey = " + key(0x21)
            + "\nAllowedIPs = 0.0.0.0/0\nEndpoint = " + SERVER_HOST + ":51820\nPersistentKeepalive = 25\n")


def program_lower(w: Slots) -> None:
    """Ответы нижних, которые нужны документу и снимку (общий стенд их не задаёт)."""
    low = w.low
    low.configs.answer_with("of_gateway", lambda device: Config(device=device, conf=uplink_text(device),
                                                               vpn="vpn://DUMMY"))
    low.users_state = Users(dns1=Addr4(OWN_RESOLVER), dns2=None, own=Addr4(OWN_RESOLVER), mode="private",
                            decision="none", installed=True, listen=[Addr4(OWN_RESOLVER)], active=True)
    low.resolver.answer_with("users", lambda: low.users_state)
    low.peers.answer_with("params", lambda iface: Params(iface=IfName(iface), pub=key(0x20), psk=key(0x21),
                                                         port=Port(51820), opts=()))


def build_with_feeds(w: "Stand") -> Any:
    """Догадка 3: сборка общего стенда и путь файла фидов (`feeds_file`)."""
    from awgbot.agent.slots import build as slots_build
    from awgbot.agent.slots._host import core as slots_host
    return slots_build.build(
        w.base("slots"), host=slots_host.Core(w.host), secrets=w.secrets(), identity=w.identity, mail=w.low.mail,
        telegram=w.low.telegram, health=w.low.health, users=w.users, devices=w.devices, peers=w.low.peers,
        resolver=w.low.resolver, configs=w.low.configs, traffic=w.bind("slots.traffic"),
        policy=w.bind("slots.policy"), filter=w.bind("slots.filter"), releases=w.bind("slots.releases"),
        sections=w.bind("slots.sections"), riders=w.bind("slots.riders"),
        foreign_hello=w.bind("slots.foreign_hello"), foreign_update=w.bind("slots.foreign_update"),
        feeds_file=w.feeds_file)


class Stand(Slots):
    """Общий стенд слотов с ответами нижних для документа и снимка и с файлом фидов во временном каталоге."""

    def __init__(self, tmp_path: str | Path, **kw: Any) -> None:
        self.feeds_dir = Path(tmp_path) / "data"
        self.feeds_dir.mkdir(exist_ok=True)
        self.feeds_file = self.feeds_dir / "lan-feeds.json"
        super().__init__(tmp_path, **kw)

    def _seal(self) -> None:
        program_lower(self)
        real = common.build_slots
        common.build_slots = build_with_feeds          # type: ignore[assignment]
        try:
            super()._seal()
        finally:
            common.build_slots = real                  # type: ignore[assignment]

    def gw_addr(self, n: int) -> str:
        """Адрес шлюзовой стороны линка слота `n` с длиной префикса (как в `Address` его конфига)."""
        _, _, cidr = link_of(n)
        return sides(cidr)[1] + "/30"

    def device_of(self, n: int) -> Any:
        return self.slots.get(n).device


# ── сессия канала глазами шлюза ──────────────────────────────────────────────

class Sess:
    """Сессия подставного шлюза `n` над транспортом канала (догадка 1): `hello` с полями частей `fields`, первое
    слово сервера — `first`; всё, что сервер прислал, — `got` по порядку."""

    def __init__(self, w: Slots, n: int, **fields: Any) -> None:
        self.w, self.n = w, n
        self.gw = w.gws[n]
        # новая сессия — новый нонс шлюза и счёт `seq` с нуля (повтор нонса сервер вправе отвергнуть)
        self.gw.first, self.gw.last_in, self.gw.server_nonce, self.gw.seq = None, None, b"", -1
        self.gw.nonce = os.urandom(envelope.NONCE_BYTES)
        transport = self.gw.transport
        if transport is None:
            pytest.fail(STITCH)
        self.conn = transport.connect()
        self.rev = 0
        self.got: list[kinds.Message] = []
        barrier = w.up.rider("upd").replies["word"]
        if not barrier:
            barrier.append(("upd_commit", {"id": BARRIER}))
        self.conn.send(self.gw.hello(**fields))
        self.first = self.next()

    # ── чтение ───────────────────────────────────────────────────────────────
    def next(self, timeout_s: float = WAIT_S) -> kinds.Message:
        line = self.conn.recv(timeout_s)
        if line is None:
            raise AssertionError(f"сервер молчит; пришло: {[m.kind for m in self.got]}")
        msg = self.gw.take(line)
        self.got.append(msg)
        return msg

    def until(self, kind: str) -> kinds.Message:
        """Следующее слово вида `kind` (прочие — в `got`)."""
        while True:
            msg = self.next()
            if msg.kind == kind:
                return msg

    def settle(self) -> list[kinds.Message]:
        """Точка сверки (догадка 2): слова сервера, пришедшие до ответа на неё."""
        start = len(self.got)
        self.send("upd_ack", {"id": BARRIER, "state": "accepted", "step": "", "version": VERSION})
        while True:
            msg = self.next()
            if msg.kind == "upd_commit" and msg.body.get("id") == BARRIER:
                return [m for m in self.got[start:-1]]

    def kinds_since(self, start: int) -> list[str]:
        return [m.kind for m in self.got[start:]]

    def all(self, kind: str) -> list[kinds.Message]:
        return [m for m in self.got if m.kind == kind]

    def closed(self, timeout_s: float = WAIT_S) -> bool:
        """Сервер закрыл сессию (ни одного слова больше)."""
        return self.conn.recv(timeout_s) is None

    # ── слова шлюза ──────────────────────────────────────────────────────────
    def send(self, kind: str, body: Mapping[str, Any] | None = None) -> None:
        self.conn.send(self.gw.word(kind, body or {}))

    def raw(self, kind: str, body: Mapping[str, Any]) -> None:
        """Слово мимо словаря (тело как есть) — подписано, как настоящее: проверка формы — на сервере."""
        self.conn.send(envelope.pack(self.gw.key, kind, dict(body), now=self.gw._now(), seq=self.gw._seq(),
                                     pad=kinds.WORDS[kind].pad, nonce=self.gw.server_nonce))  # type: ignore[index]

    def snap(self, **fields: Any) -> None:
        """Полный снимок (`rev` — следующий); поля — `snapshot.FIELDS`."""
        self.rev += 1
        self.raw("snap", {"agent_version": self.gw.agent, "rev": self.rev, **fields})

    def delta(self, *, rev: int | None = None, **fields: Any) -> None:
        """Дельта снимка: `None` у поля — «поле исчезло»; `rev` — следующий, если не назван."""
        self.rev = self.rev + 1 if rev is None else rev
        self.raw("delta", {**fields, "rev": self.rev})

    def ack(self, d: doc.Doc, *, applied: Sequence[str] = (), wait: Mapping[str, str] | None = None,
            declined: Mapping[str, str] | None = None, failed: Mapping[str, Reason] | None = None,
            retry: bool = False) -> None:
        """Ответ шлюза на документ `d` (`cfg_ack`)."""
        body = doc.ack_build(doc.Ack(gen=d.gen, hash=d.hash, applied=tuple(applied),  # type: ignore[arg-type]
                                     wait=dict(wait or {}), declined=dict(declined or {}),  # type: ignore[arg-type]
                                     failed=dict(failed or {}), retry=retry))  # type: ignore[arg-type]
        self.send("cfg_ack", body)

    def close(self) -> None:
        self.conn.close()


def knock(w: Slots, n: int, line: str = "9.0.0") -> list[kinds.Message]:
    """Шлюз слота `n` приходит с `hello` формы 5.x другой линии `line`: что сервер ответил до закрытия сессии."""
    gw = w.gws[n]
    if gw.transport is None:
        pytest.fail(STITCH)
    gw.first, gw.last_in, gw.server_nonce, gw.seq = None, None, b"", -1
    gw.nonce = os.urandom(envelope.NONCE_BYTES)
    agent, own = gw.agent, gw.line
    conn = gw.transport.connect()
    try:
        conn.send(gw.hello_other(line))
        out: list[kinds.Message] = []
        while (got := conn.recv(WAIT_S)) is not None:
            out.append(gw.take(got))
        return out
    finally:
        gw.agent, gw.line = agent, own
        conn.close()


# ── документ ─────────────────────────────────────────────────────────────────

def doc_of(msg: kinds.Message) -> doc.Doc:
    assert msg.kind == "cfg", msg.kind
    return doc.parse(msg.body)


def section_prints(d: doc.Doc, given: Mapping[str, str] | None = None) -> dict[str, str]:
    """Отпечатки разделов документа так, как их считает шлюз после применения (`prints`); `given` — отпечатки
    разделов резерва, которые назвал порт `Sections` (их тело шлюз отпечатком не пересчитывает)."""
    out: dict[str, str] = {}
    if d.server is not None:
        out["server"] = prints.server_print(d.server.name)
    if d.env is not None:
        out["env"] = prints.env_print(d.env)
    if d.link is not None:
        out["link"] = prints.link_print(d.link.conf)
    if d.mail is not None:
        out["mail"] = prints.mail_print(d.mail)
    if d.admin is not None:
        out["admin"] = prints.admin_print(d.admin)
    if d.bot is not None:
        out["bot"] = prints.bot_print(d.bot)
    if d.uplink is not None:
        out["uplink"] = prints.uplink_print(d.uplink)
    if d.reserve is not None:
        out["reserve"] = (given or {}).get("reserve") or prints.reserve_print(d.reserve)
    if d.quorum is not None:
        out["quorum"] = (given or {}).get("quorum") or prints.quorum_print(d.quorum)
    return out


def applied_cfg(d: doc.Doc, given: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Поле `cfg` снимка шлюза, у которого стоит ровно документ `d`."""
    return {"gen": d.gen, **section_prints(d, given)}


def bundle_of(d: doc.Doc) -> dict[str, str]:
    """Блок `bundle` снимка шлюза, у которого стоит раздел `env` документа `d`."""
    assert d.env is not None
    return {"admin_ips": d.env["ADMIN_IPS"], "lan_subnets": d.env["LAN_SUBNETS"], "lan_mode": d.env["LAN_MODE"],
            "resolver": d.env["RESOLVER"], "peer_lan_nets": d.env["PEER_LAN_NETS"]}


def first_doc(s: Sess) -> doc.Doc:
    """Снимок шлюза без отпечатков (поколение 0) — и документ, который сервер на него присылает."""
    s.snap(cfg={"gen": 0})
    return doc_of(s.until("cfg"))


def settled(s: Sess, d: doc.Doc, given: Mapping[str, str] | None = None, **fields: Any) -> None:
    """Шлюз применил документ `d`: ответ «применено» и снимок с его отпечатками."""
    s.ack(d, applied=[name for name in doc.SECTIONS if getattr(d, name) is not None])
    s.delta(cfg=applied_cfg(d, given), **fields)
    s.settle()


def reserve_section(state: str = "idle") -> tuple[dict[str, Any], str, doc.ReserveSection]:
    """Раздел `reserve` от резерва: тело по форме `doc`, его отпечаток и он же типом."""
    from tests5.wire.gwchan import _make as words
    base = words.full_doc().reserve
    assert base is not None
    sec = dataclasses.replace(base, state=state)
    body = doc.build(doc.Doc(gen=0, hash="", reserve=sec))["reserve"]
    assert isinstance(body, dict)
    return body, prints.reserve_print(sec), sec


def zblob_of(z: str) -> dict[str, str]:
    """Тело `lists.z`: zlib + base64 от JSON `{domains, nets}`."""
    return json.loads(zlib.decompress(base64.b64decode(z)).decode())


def device_pub(device: Any) -> str:
    return pubkey_of(device_priv(device))


def mail_on(w: Slots) -> None:
    w.low.mail.reset("secret").answer("secret", MAIL)


__all__ = ["ADAPTERS", "BARRIER", "CLIENT_SUBNET", "MAIL", "OWN_RESOLVER", "Sess", "Stand", "applied_cfg",
           "bundle_of", "device_priv", "device_pub", "doc_of", "first_doc", "knock", "mail_on", "program_lower",
           "reserve_section", "section_prints", "settled", "uplink_text", "zblob_of"]
