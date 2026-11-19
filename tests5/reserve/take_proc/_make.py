"""Подъём процесса открытия резерва (`reserve/take/proc`) для тестов.

Договор (`take/proc/api.py`, `model.py`): сборка «вход программы» `Proc(intake, steps, host, dns, boxes, seal, opener,
clock)`; главная функция — `Proc.run(data) -> Exit` (0 — `done`, 1 — `fail`, шаг `fail` уже сказан). Соседи — по своим
протоколам: `Intake`, `Steps`, `ProcHost`, `ProcDns` (этого подпакета), `pair.keys.api.Boxes`, `package.api.Seal`,
`journal.store.api.Opener`; часы — `kernel.clock.Clock` (момент старта — граница `cut`). Все соседи здесь — `fake` их
протоколов: незапрограммированный вызов — провал теста.

Чего договор не называет, а тестам нужно (правится на стыке здесь, в одном месте):

1. Конструктор — `build.build(intake, steps, host, dns, boxes, seal, opener, clock, *, mono, sleep, root)`:
   - `mono` — монотонные часы процесса (сроки `K_WAIT_S`, `TARGET_WAIT_S`, срок провайдера `apply_s`); у теста — над
     теми же стоящими часами (`FakeClock.monotonic`);
   - `sleep(seconds)` — пауза между чтениями факта записи (`FACT_POLL_S`) и повторами; у теста — сдвиг часов без
     настоящего ожидания (договор шва паузы не называет, а без него ожидание факта записи шло бы по настоящим
     часам — до 30 минут);
   - `root` — корень путей хоста: пакет второй стороны `<root>/var/lib/awg-bot/reserve/guest.pkg`, её журнал
     `<root>/var/lib/awg-bot/reserve/jrn/`, хранилище гостя `<root>/var/lib/awg-bot-guest/`, каталог времени работы
     гостя `<root>/run/awg-bot-guest/` (пути — из реестра владения `proto/owners.toml`). Договор шва файлов не
     называет, а процесс читает пакет и пишет хранилище сам.
2. Части пакета, которые открывает `Seal.open_parts` (`wire.pair.pkg.PARTS`): `vpn` — `vpn_encode(VpnPart)`;
   `conf.agent` — словарь «имя файла настроек → текст»; `conf.bot` — `{"token": …}` (токен бота основы одной строкой,
   не длиннее `TOKEN_MAX`); `app_guest`, `lists` — словари; `jrn` — поля `journal.store.model.SnapMarks` словарём
   (есть — база гостя по журналу через `Opener.build`; нет — база из реплики `db`); `db` — двоичная часть
   `Seal.open_blob(blob, k, "db")`.
3. Администратор основы с привязкой Telegram читается по базе гостя (правило шага `store`): тестовая реплика — база
   модуля `identity`, где администратор назначен `admin_put([telegram:1])`; без него — `fail{no_admin}`.
4. `Steps.started()` отдаёт `Started(oid, kind, at)`, где `at` — «сейчас» стоящих часов в момент вызова.
"""
from __future__ import annotations

import base64
import dataclasses
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.reserve.journal.store.api import Opener
from awgbot.agent.reserve.journal.store.model import Opened, SnapMarks
from awgbot.agent.reserve.package.api import Seal
from awgbot.agent.reserve.package.model import PkgFailed
from awgbot.agent.reserve.pair.keys.api import Boxes
from awgbot.agent.reserve.pair.keys.model import KeysError
from awgbot.agent.reserve.record.model import DnsConf, DnsProbed
from awgbot.agent.reserve.take.model import CodeSecret, SharesSecret
from awgbot.agent.reserve.take.proc.api import Intake, ProcDns, ProcHost, Steps
from awgbot.agent.reserve.take.proc.model import OpenData, Started
from awgbot.agent.wire.pair.pkg import VpnIface, VpnPart, VpnPeer, vpn_encode
from awgbot.core.zone.model import WebhookCert
from awgbot.proto.types import Addr4, IfAddr4, IfName, Port, WgKey, WgPriv
from tests5.kit import FakeClock, fake

# ── секреты-заглушки (собраны в коде; ни одно значение не похоже на настоящее) ───────────────────────────────────
M = b"\x5a" * 16                                          # ключ переезда основы
M_OTHER = b"\x5b" * 16                                    # ключ переезда другого поколения
K = b"\x6c" * 32                                          # ключ пакета
K_GIVEN = K.hex()                                         # ключ пакета открытым (ручной запуск)
CODE = "DUMMY-CODE-7Q2M-4K8P-1ZZZ-0A0A"                   # аварийный код как введён
POINT = (b"\x7e" * 33).hex()                              # точка второго сервера на прямой кода
BOX = (b"\x8f" * 48).hex()                                # ящик кода
QBOX = (b"\x9d" * 48).hex()                               # ящик кворума
QPOINTS = ((1, (b"\x31" * 17).hex()), (3, (b"\x33" * 17).hex()), (4, (b"\x34" * 17).hex()))
SEALED = (b"\xc5" * 72).hex()                             # конверт K к разовому ключу (слово `go`)
DNS_TOKEN = "DUMMY-dns-token-4f1c9e"
BOT_TOKEN = "123456:DUMMY-bot-token-AAAAAAAAAAAAAAAA"

OID = "0123456789abcdef"
GEN = 12                                                  # поколение пакета
M_GEN = 3
TARGET = Addr4("203.0.113.10")                            # адрес этого сервера (резерва)
OTHER = Addr4("198.51.100.20")                            # адрес основы в записи до смены
RECORD = "vpn.example.org"
DNS_CONF = DnsConf(provider="cloudflare", name=RECORD, token=DNS_TOKEN)
DNS_MANUAL = DnsConf(provider="manual", name=RECORD)

_PUB = WgKey(base64.b64encode(b"\xab" * 32).decode())
_PRIV = WgPriv(base64.b64encode(b"\xcd" * 32).decode())
VPN = VpnPart(ifaces=(VpnIface(name=IfName("awg0"), addr=IfAddr4("10.8.0.1/24"), port=Port(51820), priv=_PRIV,
                               obf=(), peers=(VpnPeer(pub=_PUB, psk=None, ip=Addr4("10.8.0.2")),)),),
              admin=(Addr4("10.8.0.2"),), dns=(Addr4("10.8.0.1"),), upstreams=(Addr4("192.0.2.53"),),
              tz="Europe/Moscow")
MARKS = SnapMarks(line="L1", e=6, i=140, cs=10, cb=4, month="2026-01", reset=False)


def parts(*, jrn: bool = True, token: str = BOT_TOKEN, drop: tuple[str, ...] = ()) -> dict[str, object]:
    """Части пакета (догадка 2 шапки)."""
    out: dict[str, object] = {"vpn": vpn_encode(VPN), "conf.agent": {"agent.yaml": "app:\n  tz: Europe/Moscow\n"},
                              "conf.bot": {"token": token}, "app_guest": {}, "lists": {}}
    if jrn:
        out["jrn"] = dataclasses.asdict(MARKS)
    for name in drop:
        out.pop(name, None)
    return out


def opened(cut: str | None) -> Opened:
    return Opened(epoch=7, role="holder", fork=140, events=0, guest_events=0, counts=0, lost=0, gap=0, gap_n=0,
                  guest_tail=0, base_tail=0, guest_gap_n=0, cut=cut)


def code_data(**kw: Any) -> OpenData:
    base: dict[str, Any] = dict(oid=OID, kind="code", pkg_gen=GEN, code=CodeSecret(code=CODE, point=POINT, box=BOX),
                                target=TARGET, set_record=True, webhook_port=Port(8443), self_host="203.0.113.10",
                                channel_port=Port(8788))
    base.update(kw)
    return OpenData(**base)


def shares_data(points: tuple[tuple[int, str], ...] = QPOINTS, t: int = 2, **kw: Any) -> OpenData:
    base: dict[str, Any] = dict(oid=OID, kind="dead", pkg_gen=GEN, shares=SharesSecret(points=points, box=QBOX, t=t),
                                target=TARGET, set_record=True, webhook_port=Port(8443), self_host="203.0.113.10",
                                channel_port=Port(8788))
    base.update(kw)
    return OpenData(**base)


def button_data(**kw: Any) -> OpenData:
    base: dict[str, Any] = dict(oid=OID, kind="button", pkg_gen=GEN, await_k=True, target=TARGET, dns=DNS_CONF,
                                set_record=False, ttl=60, webhook_port=Port(8443), self_host="203.0.113.10",
                                channel_port=Port(8788), tg_take=True)
    base.update(kw)
    return OpenData(**base)


def given_data(**kw: Any) -> OpenData:
    base: dict[str, Any] = dict(oid=OID, kind="code", pkg_gen=GEN, k=K_GIVEN, target=TARGET, dns=DNS_CONF,
                                set_record=True, ttl=60, webhook_port=Port(8443), self_host="203.0.113.10",
                                channel_port=Port(8788))
    base.update(kw)
    return OpenData(**base)


# ── база гостя с администратором ─────────────────────────────────────────────
def guest_db(tmp: Path, *, admin: bool = True) -> bytes:
    """Реплика базы основы (догадка 3 шапки): база модуля `identity` с назначенным администратором или без него."""
    from tests5.people.identity._make import identity_stand, tg
    tmp.mkdir(parents=True, exist_ok=True)
    st, _ = identity_stand(tmp)
    if admin:
        st.api.admin_put([tg(1)])
    out = tmp / "replica.db"
    st.kernel.copy_to(out)
    st.kernel.close()
    return out.read_bytes()


# ── стенд ────────────────────────────────────────────────────────────────────
@dataclasses.dataclass
class Rig:
    root: Path
    clock: FakeClock
    intake: Any
    steps: Any
    host: Any
    dns: Any
    boxes: Any
    seal: Any
    opener: Any
    timeline: list[tuple[str, str]]
    slept: list[float]
    db: bytes

    def build(self) -> Any:
        from awgbot.agent.reserve.take.proc import build
        return build.build(self.intake, self.steps, self.host, self.dns, self.boxes, self.seal, self.opener,
                           self.clock.clock, mono=self.clock.monotonic, sleep=self.sleep, root=str(self.root))

    def sleep(self, seconds: float) -> None:
        self.slept.append(float(seconds))
        self.timeline.append(("sleep", str(seconds)))
        self.clock.shift(seconds=float(seconds))

    def run(self, data: OpenData, *, line: str | None = None) -> int:
        """Процесс открытия целиком: вход — `data`; вторая строка (конверт ключа) — `line`, `None` — не пришла."""
        self.intake.answer("data", data)
        self.intake.answer("line", line)
        self.steps.answer_with("started", lambda: Started(oid=data.oid, kind=data.kind, at=self.clock.moment()))
        return int(self.build().run(data))

    # ── чтения итога ──
    def said(self) -> list[Any]:
        """Шаги, сказанные агенту, по порядку."""
        return [c["step"] for c in self.steps.calls_of("step")]

    def kinds(self) -> list[str]:
        return [s.kind for s in self.said()]

    def fail(self) -> Any:
        fails = [s for s in self.said() if s.kind == "fail"]
        assert len(fails) == 1, f"шаг fail сказан не ровно один раз: {self.kinds()}"
        assert self.kinds()[-1] == "fail", f"после fail сказано ещё что-то: {self.kinds()}"
        return fails[0]

    def host_ops(self) -> list[str]:
        return self.host.ops()

    def order(self) -> list[str]:
        """Общий ход: шаги агенту, вызовы службы хоста, провайдера и сборщика базы — по порядку."""
        return [f"{who}:{what}" for who, what in self.timeline if who != "sleep"]

    def secrets(self) -> list[str]:
        out = [CODE, POINT, BOX, QBOX, SEALED, DNS_TOKEN, BOT_TOKEN, K_GIVEN, M.hex(), K.hex(),
               base64.b64encode(M).decode(), base64.b64encode(K).decode(), repr(M), repr(K)]
        out += [y for _, y in QPOINTS]
        return out


def _note(rig: Rig, who: str, what: str, value: Any = None) -> Callable[..., Any]:
    def fn(*_a: Any, **_kw: Any) -> Any:
        rig.timeline.append((who, what))
        return value() if callable(value) else value
    return fn


def make(tmp_path: Path, *, db: bytes | None = None, pkg: bytes | None = b"AWGK" + b"\x00" * 60,
         pkg_parts: dict[str, object] | None = None, header_gen: int = GEN, dns_in_pkg: DnsConf | None = DNS_CONF,
         probe_addrs: tuple[Addr4, ...] = (TARGET,)) -> Rig:
    """Стенд процесса: пакет на месте (`pkg=None` — нет файла), печать открывается `M`/`K` выше, база — с
    администратором, провайдер DNS меняет запись, авторитетный сервер сразу видит `probe_addrs`."""
    root = tmp_path / "root"
    for sub in ("var/lib/awg-bot/reserve/jrn", "var/lib/awg-bot-guest", "run/awg-bot-guest"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    if pkg is not None:
        (root / "var/lib/awg-bot/reserve/guest.pkg").write_bytes(pkg)
    clock = FakeClock()
    rig = Rig(root=root, clock=clock, intake=fake(Intake), steps=fake(Steps), host=fake(ProcHost), dns=fake(ProcDns),
              boxes=fake(Boxes), seal=fake(Seal), opener=fake(Opener), timeline=[], slept=[],
              db=db if db is not None else guest_db(tmp_path / "idb"))
    the_parts = pkg_parts if pkg_parts is not None else parts()

    rig.steps.answer_with("step", lambda step: rig.timeline.append(("step", step.kind)))

    def by_code(code: str, point: bytes, box: bytes) -> bytes:
        if code != CODE:
            raise KeysError("seal")
        if point != bytes.fromhex(POINT) or box != bytes.fromhex(BOX):
            raise KeysError("seal")
        return M

    def by_shares(points: tuple[tuple[int, bytes], ...], box: bytes, t: int | None = None) -> bytes:
        if len(points) < 2 or (t is not None and len(points) < t) or len({x for x, _ in points}) != len(points):
            raise KeysError("form")
        if box != bytes.fromhex(QBOX):
            raise KeysError("seal")
        return M

    rig.boxes.answer_with("by_code", by_code)
    rig.boxes.answer_with("by_shares", by_shares)
    rig.boxes.answer_with("code_ok", lambda text: text == CODE)
    rig.boxes.answer("m_print", "DUMMYmprint00000")

    def need(key: bytes, want: bytes) -> None:
        if key != want:
            raise PkgFailed("seal")

    rig.seal.answer_with("header", lambda blob: (header_gen, M_GEN, "ab" * 32, dns_in_pkg is not None))
    rig.seal.answer_with("open_k", lambda blob, m: (need(m, M), K)[1])
    rig.seal.answer_with("open_dns", lambda blob, m: (need(m, M), dns_in_pkg)[1])
    rig.seal.answer_with("open_parts", lambda blob, k: (need(k, K), the_parts)[1])
    rig.seal.answer_with("open_blob", lambda blob, k, name="db": (need(k, K), rig.db)[1])
    rig.seal.answer_with("open_sealed_k",
                         lambda eph_priv, sealed, gen, oid: (need(sealed, bytes.fromhex(SEALED)), K)[1])

    rig.opener.answer_with("build", lambda db, k, marks, keep_dir, guest_dir, *, button, cut:
                           (rig.timeline.append(("opener", "build")), opened(cut))[1])

    rig.host.answer_with("store_mount", _note(rig, "host", "store_mount"))
    rig.host.answer_with("take", _note(rig, "host", "take"))
    rig.host.answer_with("webhook_cert", _note(rig, "host", "webhook_cert",
                                               WebhookCert(key="/var/lib/awg-bot-guest/webhook.key",
                                                           cert="/var/lib/awg-bot-guest/webhook.pem")))
    rig.host.answer_with("guest_put", lambda name, data: rig.timeline.append(("host", f"guest_put:{name}")))

    rig.dns.answer_with("put", _note(rig, "dns", "put"))
    rig.dns.answer("apply_s", 300)
    rig.dns.answer_with("probe", lambda name, want: (rig.timeline.append(("dns", "probe")),
                                                     DnsProbed(name=name, addrs=probe_addrs, ttl=60,
                                                               at=clock.moment()))[1])
    return rig


def step_of(rig: Rig, kind: str) -> Any:
    found = [s for s in rig.said() if s.kind == kind]
    assert found, f"шаг {kind!r} не сказан: {rig.kinds()}"
    return found[0]


def before(order: list[str], a: str, b: str) -> bool:
    """`a` встречается в ходе раньше первого `b` (оба есть)."""
    assert a in order, f"{a!r} нет в ходе: {order}"
    assert b in order, f"{b!r} нет в ходе: {order}"
    return order.index(a) < order.index(b)


__all__ = ["BOT_TOKEN", "BOX", "CODE", "DNS_CONF", "DNS_MANUAL", "DNS_TOKEN", "GEN", "K", "K_GIVEN", "M", "MARKS",
           "M_GEN", "M_OTHER", "OID", "OTHER", "POINT", "QBOX", "QPOINTS", "RECORD", "Rig", "SEALED", "TARGET", "VPN",
           "before", "button_data", "code_data", "given_data", "guest_db", "make", "opened", "parts", "shares_data",
           "step_of"]
