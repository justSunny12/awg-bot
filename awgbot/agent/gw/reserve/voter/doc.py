"""doc.py — раздел `quorum` документа на шлюзе: приём и снятие, интерфейсы зондов, цифры голосующего.

Зонд к своему серверу (`awgq<l>h`) стоит всегда, пока есть раздел; зонд к клону (`awgq<l>r`) — пока пользователи основы
у резерва (слово `away` своего сервера или `serving` резерва). Конфиг зонда к серверу — из документа; пока идёт проба
адреса сервера по подсказке резерва или адрес выучен — с этим адресом в `Endpoint` (здесь, а не разовым подъёмом:
повтор подъёма вернул бы текст документа). Свои отметки голосующего (`votes`) новый документ не стирает; точка прежнего
поколения живёт до следующей смены. Цифры голосующего — только цифры лидера из раздела: их нет (ключа нет, лишний
ключ, не целое) или они не сходятся (`Timing.fault`) — раздел принят и зонды стоят, а шлюз не голосует; умолчаний
вместо цифр лидера нет.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Final, Literal, Mapping

from awgbot.agent.gw.reserve._ctx import Ctx, Parts, log
from awgbot.agent.gw.reserve.model import Put
from awgbot.agent.gw.reserve.records import QUORUM, VOTES, Point, Quorum
from awgbot.agent.gw.reserve.voter.point import prev_of
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.quorum.model import Timing
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.wire.gwchan.doc import QuorumSection
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.agent.wire.quorum.words import DEFAULT_PORT
from awgbot.core.iface.model import Opt
from awgbot.core.zone.model import Probe
from awgbot.proto.types import Addr4, IfName, Port, WgKey, WgPriv, sys_text

APPLY_EVERY_S: Final = 300                       # зонды по разделу — заново не реже (перезапуск хоста, руками сняты)
_SKIP_OPTS: Final = frozenset({"address", "privatekey", "listenport", "mtu", "dns", "table"})

Target = Literal["h", "r"]


@dataclass(frozen=True)
class Iface:
    name: str
    conf: str
    l: str
    target: Target
    node_addr: str                               # свой адрес зонда
    resp: str                                    # адрес ответчика
    port: int                                    # порт ответчика линии


class ProbeConfError(ValueError):
    """Конфиг зонда не по форме (`where` — чего нет)."""


def probe_of(conf: str) -> Probe:
    """Зонд параметрами службы хоста из текста конфига (как его собирает сервер)."""
    try:
        parsed = wgconf.parse(conf)
    except wgconf.WgConfError as e:
        raise ProbeConfError(e.why) from None
    iface = parsed.section("Interface")
    opts = tuple(Opt(k, v) for k, v in iface if k.lower() not in _SKIP_OPTS)
    need = {"Address": parsed.get("Interface", "Address"), "PrivateKey": parsed.get("Interface", "PrivateKey"),
            "PublicKey": parsed.get("Peer", "PublicKey"), "AllowedIPs": parsed.get("Peer", "AllowedIPs"),
            "Endpoint": parsed.get("Peer", "Endpoint")}
    for key, val in need.items():
        if not val:
            raise ProbeConfError(key)
    psk = parsed.get("Peer", "PresharedKey")
    return Probe(addr=Addr4(need["Address"].split("/", 1)[0]), priv=WgPriv(need["PrivateKey"]), opts=opts,
                 peer_pub=WgKey(need["PublicKey"]), psk=WgPriv(psk) if psk else None,
                 allowed=Addr4(need["AllowedIPs"].split(",", 1)[0].strip().split("/", 1)[0]),
                 endpoint=need["Endpoint"])


def _first(conf: str, section: str, key: str) -> str:
    try:
        val = wgconf.parse(conf).get(section, key)
    except wgconf.WgConfError:
        return ""
    return val.split(",", 1)[0].strip().split("/", 1)[0]


def _digits(timing: Mapping[str, object]) -> dict[str, int]:
    """Цифры раздела как пришли: не целое не округляется, а выпадает — без этого ключа шлюз не голосует."""
    return {str(k): v for k, v in timing.items() if isinstance(v, int) and not isinstance(v, bool)}


class Doc:
    def __init__(self, ctx: Ctx, parts: Parts) -> None:
        self._c: Final = ctx
        self._p: Final = parts
        self._digest: str | None = None              # что ушло в подъём зондов в прошлый раз
        self._apply_mono: float | None = None        # и когда

    # ── приём раздела ────────────────────────────────────────────────────────
    def put(self, doc: QuorumSection | None) -> Put:
        if doc is None:
            if self._c.store.quorum() is None:
                return Put(changed=False)
            self.remove()
            return Put(changed=True, note="removed")
        new_point = Point(x=doc.point.x, y=doc.point.y, q_gen=doc.point.q_gen, qf=doc.point.qf)
        with self._c.store.tx():
            cur = self._c.store.quorum()
            new = Quorum(l=doc.l, g=int(doc.g), members=list(doc.members), t=int(doc.t), port=int(doc.port),
                         e=int(doc.e), probes={str(k): v for k, v in doc.probes.items() if v}, point=new_point,
                         point_prev=prev_of(cur.point if cur else None, cur.point_prev if cur else None, new_point),
                         timing=_digits(doc.timing),
                         applied_at=cur.applied_at if cur is not None else self._c.moment())
            changed = cur is None or any((cur.l != new.l, cur.g != new.g, cur.members != new.members, cur.t != new.t,
                                          cur.port != new.port, cur.probes != new.probes, cur.point != new.point))
            if cur is not None and (changed or cur.e != new.e or cur.timing != new.timing):
                new.applied_at = self._c.moment()
            self._c.store.quorum_put(new)
        if cur is None or cur.e < new.e:
            self._p.voters.epoch_in(new.e)
        if self.timing() is None:
            self._p.voters.clear()                         # цифр лидера больше нет — не голосую с этого мига, не с такта
            if cur is None or cur.timing != new.timing:
                log.warning("quorum: в разделе нет годных цифр лидера — шлюз не голосует")
        note: Literal["", "up", "probes_failed"] = "up" if cur is None else ""
        failed = self.apply(force=True)[1]                 # скрипт — вне транзакции
        if failed:
            return Put(changed=changed, note="probes_failed", detail=sys_text(failed))
        return Put(changed=changed, note=note)

    def remove(self) -> None:
        try:
            ran = self._c.host.quo_wipe()
            if ran.end != "ok":
                log.warning("quorum: зонды не сняты: %s %s", ran.why or ran.end, ran.text)
        except HostRefused as e:
            log.warning("quorum: зонды не сняты: %s", e)
        # сокеты зондов привязаны к снятому пространству: новый раздел с теми же адресами должен открыть их заново,
        # даже если придёт раньше такта голосующего
        self._p.socks.ensure({})
        with self._c.store.tx():
            self._c.store.drop(QUORUM, VOTES)
        self._digest = self._apply_mono = None
        self._p.voters.clear()

    # ── зонды ────────────────────────────────────────────────────────────────
    def ifaces(self) -> dict[str, Iface]:
        q = self._c.store.quorum()
        if q is None or not q.probes.get("h"):
            return {}
        port = q.port or DEFAULT_PORT
        conf_h = self._p.srvaddr.probe_conf(q.probes["h"])
        out = {f"awgq{q.l}h": Iface(f"awgq{q.l}h", conf_h, q.l, "h", _first(conf_h, "Interface", "Address"),
                                    _first(conf_h, "Peer", "AllowedIPs"), port)}
        conf_r = q.probes.get("r", "")
        if conf_r and self.primary_away():
            out[f"awgq{q.l}r"] = Iface(f"awgq{q.l}r", conf_r, q.l, "r", _first(conf_r, "Interface", "Address"),
                                       _first(conf_r, "Peer", "AllowedIPs"), port)
        return out

    def primary_away(self) -> bool:
        """Пользователи основы у резерва: слово своего сервера `away` или резерва `serving`."""
        sec = self._c.store.section()
        if sec is None:
            return False
        return sec.state == "away" or self._c.store.progress().reserve_state == "serving"

    def apply(self, force: bool = False) -> tuple[dict[str, Iface], str]:
        """Интерфейсы зондов по разделу: лишние сняты, нужные подняты. Ответ — нужные и текст отказа подъёма
        (пусто — всё встало). Без смены и не по сроку — ничего."""
        want = self.ifaces()
        digest = json.dumps(sorted((k, v.conf) for k, v in want.items()))
        now = self._c.mono()
        due = self._apply_mono is None or now - self._apply_mono >= APPLY_EVERY_S
        if not force and self._digest == digest and not due:
            return want, ""
        self._digest, self._apply_mono = digest, now
        failed = ""
        try:
            standing = [i.name for i in self._c.host.quo_state().ifaces if i.conf]
        except HostRefused as e:
            log.info("quorum: зонды не прочитаны: %s", e)
            standing = []
        for gone in sorted(set(standing) - set(want)):
            name = str(gone)
            try:
                ran = self._c.host.quo_down(IfName(name))
                if ran.end == "ok":
                    log.info("quorum: зонд %s снят", name)
                else:
                    log.warning("quorum: зонд %s не снят: %s %s", name, ran.why or ran.end, ran.text)
            except HostRefused as e:
                log.warning("quorum: зонд %s не снят: %s", name, e)
        for name, rec in want.items():
            try:
                ran2 = self._c.host.quo_up(IfName(name), probe_of(rec.conf), Port(rec.port) if rec.port else None)
            except (HostRefused, ProbeConfError) as e:
                log.warning("quorum: зонд %s не поднялся: %s", name, e)
                failed = failed or str(e)
                continue
            if ran2.end != "ok":
                log.warning("quorum: зонд %s не поднялся: %s %s", name, ran2.why or ran2.end, ran2.text)
                failed = failed or (f"{ran2.why or ran2.end} {ran2.text}").strip()
            elif ran2.how == "up":
                log.info("quorum: зонд %s поднят", name)
        return want, failed

    # ── цифры и узел ─────────────────────────────────────────────────────────
    def timing(self) -> Timing | None:
        """Цифры лидера из раздела (те же, что у сервера); раздела или цифр нет, цифры не сходятся — `None`: шлюз
        не голосует. Не сходятся — тоже «нет цифр»: провод отдаёт не целое нулём, а голосующий с интервалом пробы 0
        слал бы пробы без паузы, со сроком обязательства 0 — сказал бы лидеру «вижу» сразу после «нет» кандидату."""
        q = self._c.store.quorum()
        if q is None:
            return None
        digits = TimingDigits.from_dict(q.timing)
        if digits is None:
            return None
        timing = Timing.of(digits, port=q.port or DEFAULT_PORT)
        return timing if timing.fault() is None else None

    def my_node(self) -> str:
        """Своё имя узла: линия и слот; раздела резерва или линии нет — пусто."""
        q = self._c.store.quorum()
        sec = self._c.store.section()
        return f"{q.l}{sec.slot}" if q is not None and q.l and sec is not None and sec.slot else ""


__all__ = ["APPLY_EVERY_S", "Doc", "Iface", "ProbeConfError", "Target", "probe_of"]
