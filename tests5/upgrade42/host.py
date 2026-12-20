"""Хост вокруг набора `db420`: код, настройки, окружение, интерфейсы AWG и ответы системы — такой, с которого перенос начинают."""
from __future__ import annotations

import re
import shutil
import sqlite3
from pathlib import Path

from awgbot.upgrade42.admission import common
from awgbot.upgrade42.source import dnsmasq, host, interfaces
from tests5.upgrade42.conftest import DB420, role_of

AWG, FACTS, BUILT = interfaces.CONF_DIR, "/run/u42", "/opt/awg-bot/.venvs/new"
RESOLVER, LAN = "10.8.1.1", "192.0.2.1"                  # адреса, которые слушает 4.2.0: сервера и шлюза
DNSMASQ = 700
KEY = "DUMMYPRIVATE="
TOKEN = "123456789:DUMMY-token-of-the-right-form-00000"    # заглушки наборов короче настоящего


class Host:
    """Корень хоста и правки в нём; `name` — набор, `db` — его база."""

    def __init__(self, root: Path, name: str, base: Path) -> None:
        self.root, self.name, self.role = root, name, role_of(name)
        self.db = root / "var/lib/awg-bot/bot.db"
        self.db.parent.mkdir(parents=True)
        shutil.copy(base, self.db)
        shutil.copytree(DB420 / name / "conf", root / "etc/awg-bot/conf")
        self.put("/etc/awg-bot/env", re.sub(r"^BOT_TOKEN=.*$", f"BOT_TOKEN={TOKEN}",
                                            (DB420 / name / "env").read_text(encoding="utf-8"), flags=re.MULTILINE))
        self.put(host.CODE, '__version__ = "4.2.0"\n')
        self.units = {common.BOT: ("active", "enabled", 600), common.DNS: ("active", "enabled", DNSMASQ),
                      common.PLUMBING: ("active", "enabled", 0), host.FW_TRIAL: ("inactive", "", 0)}
        (self._server if self.role == "server" else self._gateway)()
        self.systemd()

    def put(self, path: str, text: str) -> Path:
        at = self.root / path.lstrip("/")
        at.parent.mkdir(parents=True, exist_ok=True)
        at.write_text(text, encoding="utf-8")
        return at

    def drop(self, path: str) -> None:
        (self.root / path.lstrip("/")).unlink()

    def sql(self, *said: str) -> None:
        con = sqlite3.connect(self.db)
        try:
            for one in said:
                con.execute(one)
            con.commit()
        finally:
            con.close()

    def key(self, name: str, value: str) -> None:
        self.sql(f"INSERT OR REPLACE INTO server_state (key, value) VALUES ('{name}', '{value}')")

    def setting(self, was: str, now: str, stem: str = "app") -> None:
        at = self.root / f"etc/awg-bot/conf/{stem}.yaml"
        text = at.read_text(encoding="utf-8")
        assert text.count(was) == 1, f"в {stem}.yaml не одно «{was}»"
        at.write_text(text.replace(was, now), encoding="utf-8")

    def iface(self, name: str, peers: list[str], port: int = 443, address: str = "10.8.1.1/24", key: str = KEY) -> None:
        self.put(f"{AWG}/{name}.conf", f"[Interface]\nPrivateKey = {key}\nAddress = {address}\nListenPort = {port}\n"
                 + "".join(f"\n[Peer]\nPublicKey = {p}\nAllowedIPs = 10.8.1.{i}/32\n" for i, p in enumerate(peers, 2)))

    def systemd(self, **now: tuple[str, str, int]) -> None:
        """Ответ systemctl; `now` — правка юнита по имени без хвоста."""
        for unit in self.units:
            self.units[unit] = now.get(unit.rpartition(".")[0].replace("-", "_"), self.units[unit])
        self.put(f"{FACTS}/units", "\n\n".join(
            f"Id={n}\nNames={n}\nLoadState=loaded\nActiveState={a}\nUnitFileState={e}\nFragmentPath=/etc/systemd/system/{n}"
            + (f"\nMainPID={pid}" if n.endswith(".service") else "") for n, (a, e, pid) in self.units.items()) + "\n")

    def listen(self, *rows: tuple[str, str, int]) -> None:
        """Ответ ss: (адрес, процесс, номер)."""
        self.put(f"{FACTS}/listen", "".join(f'udp UNCONN 0 0 {a}:53 0.0.0.0:* users:(("{n}",pid={p},fd=4))\n' for a, n, p in rows))

    def _server(self) -> None:
        con = sqlite3.connect(self.db)
        keys = [k for (k,) in con.execute("SELECT public_key FROM devices ORDER BY id")]
        con.close()
        self.iface("awg0", keys)
        self.put(interfaces.AWG_STATE, "AWG_GENERATION_APPLIED=2\nAWG_GENERATION_TARGET=2\n")
        self.put(f"{dnsmasq.D}/awgbot-resolver.conf", f"# свой\nbind-interfaces\nlisten-address={RESOLVER}\n")
        self.listen((RESOLVER, "dnsmasq", DNSMASQ), ("127.0.0.53%lo", "systemd-resolve", 500))
        self.put(f"{FACTS}/resolv", "nameserver 127.0.0.53\nnameserver 198.51.100.1\n")
        self.put(f"{FACTS}/addr", "2: eth0    inet 203.0.113.10/24 brd 203.0.113.255 scope global eth0\n")
        if not self.sql_one("SELECT value FROM server_state WHERE key = 'backup_passphrase' AND value <> ''"):
            self.key("backup_passphrase", "DUMMY phrase")

    def _gateway(self) -> None:
        self.put(f"{AWG}/awglink.conf", f"# awg-bot: контракт линка 1\n[Interface]\nAddress = 10.99.99.2/30\nPrivateKey = {KEY}\n\n"
                 "[Peer]\nPublicKey = DUMMYserver=\nEndpoint = 203.0.113.10:443\nAllowedIPs = 10.8.1.0/24, 10.99.99.0/30\n")
        self.put(f"/etc/systemd/system/{common.PLUMBING}", "[Service]\nEnvironment=LINK_IF=awglink\n"
                 f"ExecStart=/usr/local/sbin/routing-gw-setup.sh --apply {AWG}/awglink.conf\n")
        self.put(f"{dnsmasq.D}/awg-gw.conf", f"bind-interfaces\nlisten-address=127.0.0.1,{LAN}\n")
        self.put("/etc/awg-gw/dnsmasq.installed", "")
        self.put("/etc/dnsmasq.conf", "# всё закомментировано\n")
        self.put(f"{dnsmasq.D}/README", "conf files\n")
        self.listen((LAN, "dnsmasq", DNSMASQ), ("127.0.0.1", "dnsmasq", DNSMASQ))

    def sql_one(self, ask: str) -> tuple | None:
        con = sqlite3.connect(self.db)
        try:
            return con.execute(ask).fetchone()
        finally:
            con.close()
