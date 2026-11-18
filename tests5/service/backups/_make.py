"""Как тесты поднимают модуль `backups` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора: `backups/api.py` (порты `Hold`, `Pair`; 12 операций), `backups/model.py`; нужды
от соседей (`identity.admin`, `notify.mail.box/send`, `channels.telegram.adapter/ui_export/ui_put`,
`slots.list/joins/keep_block`, `peers.ifaces`, `updates.installed/install/running`, `blocks.merge/closed`,
`traffic.recheck`, `subscription.recheck`, `configs.server_host`); служба хоста — `files.export("backup", …)`
и `update.restore(copy)`; такты `backups.monthly`, `catchup`, `event`, `restore_wait`, `sweep`; шаг старта
`backups.restore_done`; действия «после доставки» `backups.delivered`, `backups.refused`,
`backups.missed_told`.

Догадки (сверить с `build.py` на стыке — правится здесь):
- `backups/build.py::build(base, *, host, hold, pair, identity, mail, telegram, slots, peers, updates, blocks,
  traffic, subscription, configs)`: строка сборки роли называет всё, кроме `configs`; `configs` добавлен по
  нужде «адрес сервера» (`configs.server_host()` — отпечаток копии по изменению);
- сторона хоста — `backups/_host/core.py::Core(host_client)`;
- каталог копий — `<каталог данных>/backups`, маркеры итога восстановления — `<каталог данных>/restore-done`,
  `restore-failed`; каталог данных берётся из `awgbot.common.config` (`DATA_DIR`, `BACKUP_DIR`) — стенд
  подменяет их временным каталогом теста (иначе копии легли бы в каталог данных дерева);
- маркеры итога восстановления — JSON полей `RestoreReport` / `RestoreFailed` (`dataclasses.asdict`);
- выпуск в метке копии — `proto.release.VERSION`; дерево ветки несёт внутреннюю отметку 4.9.0 (ниже своей
  линии 5.0.0), поэтому стенд ставит выпуск 5.0.0 — на месте имени в `awgbot.proto.release` и в уже
  загруженных модулях пакета `backups`, взявших его импортом (`release_as`);
- исполнения портов «пары нет» — `backups/serves.py::NoHold()`, `NoPair()`; порт `slots.Rider` семейства
  `restore` — `backups/serves.py::Rider(backups_api)`.
"""
from __future__ import annotations

import base64
import dataclasses
import io
import json
import os
import sys
import tarfile
from pathlib import Path
from typing import Any, cast

import pytest

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import Held
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import Adapter, UiPart
from awgbot.agent.configs import api as configs_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Binding, Participant
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import Box
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface
from awgbot.agent.slots import api as slots_api
from awgbot.agent.subscription import api as subscription_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.updates.model import Install, Installed
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Fd, IfName, Moment, Net4
from tests5.kit import FakeHost, Stand, T0, bound, fake, stand

RELEASE = "5.0.0"                                 # выпуск стенда: своя линия
PHRASE = "DUMMY-phrase-of-copies"                 # ключевая фраза-заглушка (не короче 8 знаков)
OTHER_PHRASE = "DUMMY-another-phrase"
ADMIN_TG = "100200300"
OTHER_TG = "100200999"
ADMIN = f"telegram:{ADMIN_TG}"
BOT = "adapter:telegram"
MAIN = IfName("awg0")
BOX = "copies@example.org"
UI_BYTES = b'{"DUMMY": "ui-state"}'
CONF_BYTES = b"[Interface]\nPrivateKey = " + base64.b64encode(b"\xab" * 32) + b"\n"


def at(dt: Any) -> Moment:
    return Moment(dt.isoformat(timespec="seconds"))


# ── дескрипторы ──────────────────────────────────────────────────────────────

def fd_of(data: bytes, tmp: Path, name: str = "blob") -> Fd:
    """Дескриптор на чтение над файлом с этими байтами (как его отдаёт сосед или служба хоста)."""
    tmp.mkdir(parents=True, exist_ok=True)
    n = 0
    while (tmp / f"{name}.{n}").exists():
        n += 1
    path = tmp / f"{name}.{n}"
    path.write_bytes(data)
    return Fd(os.open(path, os.O_RDONLY))


def read_fd(fd: int) -> bytes:
    with os.fdopen(fd, "rb", closefd=True) as f:
        return f.read()


def export_tar() -> bytes:
    """Выгрузка набора `backup` службы хоста: tar с конфигом интерфейса и файлами части бота, права 0600."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, body in (("awg/awg0.conf", CONF_BYTES), ("bot/bot.env", b"BOT_TOKEN=DUMMY\n"),
                           ("bot/display.yaml", b"DUMMY: 1\n")):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(body), 0o600
            tar.addfile(info, io.BytesIO(body))
    return out.getvalue()


# ── выпуск стенда ────────────────────────────────────────────────────────────

def release_as(monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    """Выпуск этой поставки — `version`: в `awgbot.proto.release` и в загруженных модулях пакета `backups`,
    которые взяли `VERSION` импортом."""
    import awgbot.proto.release as release
    old = release.VERSION
    monkeypatch.setattr(release, "VERSION", version)
    for name, mod in list(sys.modules.items()):
        if mod is None or not name.startswith("awgbot.agent.backups"):
            continue
        for attr in ("VERSION", "_VERSION", "RELEASE"):
            if getattr(mod, attr, None) == old:
                monkeypatch.setattr(mod, attr, version)


def data_root(monkeypatch: pytest.MonkeyPatch, root: Path) -> Path:
    """Каталог данных агента — временный каталог теста."""
    from awgbot.common import config
    root.mkdir(parents=True, exist_ok=True)
    (root / "backups").mkdir(exist_ok=True)
    monkeypatch.setenv("AWG_BOT_DATA_DIR", str(root))
    monkeypatch.setattr(config, "DATA_DIR", root)
    monkeypatch.setattr(config, "BACKUP_DIR", root / "backups")
    return root


# ── соседи ───────────────────────────────────────────────────────────────────

def participant(pid: int, subject: str) -> Participant:
    b = Binding(provider="telegram", subject=subject, label="", handle="", seen_at=at(T0),  # type: ignore[arg-type]
                seen_by="telegram:7000000001", created_at=at(T0))                          # type: ignore[arg-type]
    return Participant(id=pid, name="", roles=["admin"], bindings=[b], chat=b)             # type: ignore[arg-type]


class World:
    """Состояние соседей, которое меняет тест: из него отвечают подставные соседи и порты."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.admin: Participant | None = participant(1, ADMIN_TG)
        self.box: Box | None = None
        self.mail_ok = True
        self.adapter_on = True
        self.ui_ok = True
        self.slots: list[Any] = []
        self.joins: list[Any] = []
        self.server_host = "vpn.example.org"
        self.installed = RELEASE
        self.install_busy = False
        self.fleet_running = False
        self.closed: list[str] = []
        self.held: Held | None = None
        self.pair_link: IfName | None = None
        self.invite_live = False
        self.pair_print = ""

        self.identity = fake(identity_api.Api)
        self.identity.answer_with("admin", lambda: self.admin)
        self.mail = fake(mail_api.Api)
        self.mail.answer_with("box", lambda: self.box)
        self.mail.answer_with("send", lambda **kw: self.mail_ok)
        self.telegram = fake(telegram_api.Api)
        self.telegram.answer_with("adapter", lambda: Adapter(on=self.adapter_on, number=7000000001 if self.adapter_on
                                                             else 0))
        self.telegram.answer_with("ui_export", self._ui_export)
        self.telegram.answer_with("ui_put", lambda scope, part: UiPart(scope=scope, print="DUMMYPRINT"))
        self.slots_api = fake(slots_api.Api)
        self.slots_api.answer_with("list", lambda: list(self.slots))
        self.slots_api.answer_with("joins", lambda: list(self.joins))
        self.slots_api.answer_with("keep_block", lambda slot: None)
        self.peers = fake(peers_api.Api)
        self.peers.answer_with("ifaces", lambda: [Iface(name=MAIN, role="main", subnet=Net4("192.0.2.0/24"),
                                                        port=None, declared=None)])
        self.updates = fake(updates_api.Api)
        self.updates.answer_with("installed", lambda: Installed(version=self.installed, digest="",  # type: ignore[arg-type]
                                                                release_build=True, generation=2))
        self.updates.answer_with("install", lambda: Install(busy=self.install_busy, guard=False))
        self.updates.answer_with("running", lambda: self.fleet_running)
        self.blocks = fake(blocks_api.Api)
        self.blocks.answer_with("closed", lambda: list(self.closed))
        self.blocks.answer_with("merge", lambda devices: None)
        self.traffic = fake(traffic_api.Api)
        self.traffic.answer_with("recheck", lambda profiles: None)
        self.subscription = fake(subscription_api.Api)
        self.subscription.answer_with("recheck", lambda profiles: None)
        self.configs = fake(configs_api.Api)
        self.configs.answer_with("server_host", lambda: self.server_host)
        self.hold = fake(backups_api.Hold)
        self.hold.answer_with("held", lambda: self.held)
        self.pair = fake(backups_api.Pair)
        self.pair.answer_with("link", lambda: self.pair_link)
        self.pair.answer_with("invite_live", lambda: self.invite_live)
        self.pair.answer_with("print", lambda: self.pair_print)

        self.host = FakeHost()
        self.host.answer_with("files.export", lambda **kw: fd_of(export_tar(), self.tmp / "export", "tar"))
        self.host.answer("update.restore", None)

    def _ui_export(self, scope: str) -> Fd:
        if not self.ui_ok:
            raise ApiError("failed", {"why": "no_adapter"})
        return fd_of(UI_BYTES, self.tmp / "ui", "ui")

    def mailbox(self) -> None:
        self.box = Box(login=BOX, imap_host="imap.example.org", imap_port=993,  # type: ignore[arg-type]
                       smtp_host="smtp.example.org", smtp_port=465)


def host_core(host: FakeHost) -> Any:
    """Догадка: сторона хоста модуля — `backups/_host/core.py::Core(host_client)`."""
    from awgbot.agent.backups._host import core as backups_host
    return backups_host.Core(host)


def deps(w: World) -> dict[str, Any]:
    """Аргументы сборки сверх `base` (догадка о подписи — в шапке)."""
    return dict(host=host_core(w.host), hold=bound(w.hold, "backups.hold"), pair=bound(w.pair, "backups.pair"),
                identity=w.identity, mail=w.mail, telegram=w.telegram, slots=w.slots_api, peers=w.peers,
                updates=w.updates, blocks=w.blocks, traffic=w.traffic, subscription=w.subscription,
                configs=w.configs)


def build_backups(w: World, tmp: Path, *, role: str = "server", settings: dict[str, object] | None = None,
                  clock: Any = None, full_schema: bool = False) -> Stand:
    from awgbot.agent.backups import build as backups_build
    tmp.mkdir(parents=True, exist_ok=True)
    if full_schema:
        st = stand_full(backups_build.build, tmp, role=role, settings=settings, clock=clock, **deps(w))
    else:
        st = stand(backups_build.build, "backups", tmp, role=role, settings=settings, clock=clock,  # type: ignore[arg-type]
                   **deps(w))
    st.act_as(ADMIN)
    return st


def stand_full(build: Any, tmp: Path, *, role: str, settings: dict[str, object] | None, clock: Any,
               **kw: Any) -> Stand:
    """Стенд `tests5.kit.stand`, но база — схемой всех модулей сервера: слияние возврата пишет в живую базу
    (`cur` — база процесса) и берёт таблицы из реестра; подставные соседи над ней не пишут."""
    from awgbot.agent.kernel.wiring import Base, Built
    from awgbot.agent.roles import SERVER_ORDER
    from tests5.kit import DictConf, EventLog, FakeClock, ManualSched, kernel_db, module_def
    definition = module_def("backups")
    conf = DictConf(tuple(getattr(definition.model, "SETTINGS", ())), settings)
    clock = clock or FakeClock()
    kernel = kernel_db(Path(tmp) / "agent.db", tuple(module_def(n) for n in SERVER_ORDER))
    events = EventLog("backups", kernel=kernel, strict=True)
    sched = ManualSched("backups", role=role, order=SERVER_ORDER)
    actor: list[str | None] = [None]
    base = Base(role=role, kernel=kernel, clock=clock.clock, events=events, conf=conf, timer=sched.timer(),  # type: ignore[arg-type]
                actor=lambda: actor[0], strict=True)
    made = build(base, **kw)
    own = made[0] if isinstance(made, tuple) else made
    assert isinstance(own, Built) and own.name == "backups", "сборка backups отдала не свой Built"
    sched.add_all(own.jobs)
    kernel.on_commit(sched.committed)
    conf.on_change = sched.setting_changed
    return Stand(own, (), base, kernel, clock, events, conf, sched, definition, actor)


class Bk:
    """Стенд модуля: `b.st` — стенд обвязки, `b.w` — соседи, `b.dir` — каталог копий, `b.data` — каталог данных."""

    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch, *, settings: dict[str, object] | None = None,
                 role: str = "server", release: str = RELEASE, clock: Any = None, full_schema: bool = False) -> None:
        self.tmp = tmp
        self.monkeypatch = monkeypatch
        self.data = data_root(monkeypatch, tmp / "data")
        self.dir = self.data / "backups"
        self.w = World(tmp / "scratch")
        self.w.installed = release
        release_as(monkeypatch, release)
        self.st = build_backups(self.w, tmp / "db", role=role, settings=settings, clock=clock,
                                full_schema=full_schema)
        self.db = tmp / "db" / "agent.db"
        release_as(monkeypatch, release)           # модули пакета загружены сборкой: выпуск — и им

    @property
    def api(self) -> Any:
        return self.st.api

    @property
    def events(self) -> Any:
        return self.st.events

    def release(self, version: str) -> None:
        """Установленный выпуск сменился (обновление): метка новых копий и сверка приёма — по нему."""
        self.w.installed = version
        release_as(self.monkeypatch, version)

    def phrase(self, phrase: str = PHRASE) -> None:
        self.api.phrase_set(phrase)

    def files(self) -> set[str]:
        """Все файлы каталога данных (копии, отложенное, подготовленное, маркеры) — путями от него."""
        return {str(p.relative_to(self.data)) for p in self.data.rglob("*") if p.is_file()}

    def copy_bytes(self, name: str) -> bytes:
        return read_fd(self.api.open(name))

    def blob(self, data: bytes, name: str = "sent") -> Fd:
        return fd_of(data, self.tmp / "sent", name)

    def ack(self, name: str, kind: str, fields: dict[str, object]) -> None:
        """Действие «после доставки» `name` над доставленным событием `kind`."""
        from awgbot.agent.kernel.events import Row
        from awgbot.proto.eventq import To
        row = Row(seq=1, eid=1, at=at(T0), kind=kind, variant="", to=To("admin"), urgency="normal",  # type: ignore[arg-type]
                  fields=dict(fields))
        self.st.built.acks[name].run(row)

    def marker(self, name: str, value: Any) -> Path:
        """Маркер итога восстановления, как его пишет сценарий восстановления вне агента."""
        path = self.data / name
        path.write_text(json.dumps(dataclasses.asdict(value)))
        return path


def why(e: ApiError) -> tuple[str, object]:
    return e.name, e.data.get("why")


def held(why_: str, peer: str = "Beta", **kw: Any) -> Held:
    return Held(why=cast(Any, why_), peer=peer, **kw)


__all__ = ["ADMIN", "ADMIN_TG", "BOT", "BOX", "Bk", "CONF_BYTES", "MAIN", "OTHER_PHRASE", "OTHER_TG", "PHRASE",
           "RELEASE", "UI_BYTES", "World", "at", "build_backups", "data_root", "export_tar", "fd_of", "held",
           "host_core", "participant", "read_fd", "release_as", "why"]
