"""apply.py — документ целиком: проверка до первого действия, разделы по порядку, итог и ответ `cfg_ack`.

Сервер — источник желаемого, шлюз — источник фактов: агент называет в снимке отпечатки стоящего, получает документ
целиком, проверяет его до первого действия (одно значение не прошло — отвергается всё, шлюз не тронут) и применяет
по разделам: имя сервера; env + link одной транзакцией; почта; наблюдение; администратор (раньше бота: новый бот поднимается
уже при принятых привязках); бот; аплинк. Шлюз, подключённый командой, без аплинка: токен бота — после
аплинка (бот называет себя у Telegram через аплинк). Что применено, что ждёт человека, что отклонено и что не
применилось — в ответе; временный отказ транзакции — ответ с `retry` и без события: сервер повторит.

До полной обвязки сопряжения (фазы `gw.join` `pairing`, `accepted`, `keyed`) документ не применяется вовсе: ответ
«занято сопряжением» с `retry`, хост не читается и не трогается, памятка не пишется. Правило — по фазе, а не по
наличию юнита: юнита ещё нет, и любая запись в него отказала бы окончательным отказом. Документ вернёт снимок,
который будит коммит фазы `linked`; фазу не прочитать — тоже `retry` («не узнать» — не «можно»). Ответ по фазе
мгновенный — ждать на замке применения нельзя: поток сессии стоял бы минуты установки обвязки.
"""
from __future__ import annotations

import ipaddress
import logging
from typing import Final, Mapping, Sequence

from awgbot.agent.gw.cfg import owed, reply, sections, uplink
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.model import SectionState
from awgbot.agent.gw.cfg.reply import Outcome
from awgbot.agent.gw.join.model import BARE, OPEN
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import check, check_conf, doc
from awgbot.agent.wire.gwchan.check_conf import AllowedCheck
from awgbot.agent.wire.gwchan.doc import EnvPut, LinkConf
from awgbot.agent.wire.gwchan.kinds import Body
from awgbot.agent.wire.gwchan.reasons import CfgWhy
from awgbot.agent.wire.gwchan.wgconf import WgConfError, parse
from awgbot.common.allowedips import ALLOWED_MAX, entry_fits
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.cfg")

# ключи, PSK и обфускация стоящего линка — документ менять не вправе (меняются только сменой ключей)
_FIXED: Final = (("Interface", "PrivateKey"), ("Peer", "PublicKey"), ("Peer", "PresharedKey"),
                 *(("Interface", k) for k in ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4",
                                              "I1", "I2", "I3", "I4", "I5")))


def apply(ctx: Ctx, body: Body) -> None:
    """Слово `cfg`: применить и поставить ответ в очередь канала. Досказ такта за прежний документ (`owed.py`) не
    встаёт между: замок порядка ответов — на всё применение."""
    with ctx.memory.answering:
        out = run(ctx, body)
        reply.queue(ctx, out.ack())


def run(ctx: Ctx, body: Body) -> Outcome:
    raw = doc.parse(body)
    owed.drop_other(ctx, str(raw.hash))
    out = Outcome(gen=raw.gen, digest=raw.hash)
    try:
        bare = ctx.join.phase() in BARE
    except Exception as e:                                # noqa: BLE001 — фаза не узнана (и отказ базы) — не «можно»
        out.failed["*"] = reply.refused(e) if isinstance(e, (HostRefused, ApiError)) else reply.reason("unknown")
        out.retry = True
        return out
    if bare:
        out.failed["env"] = reply.reason("busy", k="join")
        out.retry = True
        return out
    try:
        link = ctx.host.link_conf()
    except (HostRefused, ApiError) as e:
        # стоящий линк не прочитан — сверять не с чем; ничего не тронуто, сервер повторит
        out.failed["*"] = reply.refused(e)
        out.retry = True
        return out
    cidr, address, fixed = _standing(link)
    try:
        got = check_conf.check_doc(raw, link_cidr=cidr, address=address, fixed=fixed,
                                   allowed=_allowed(raw.env, cidr, _iface_nets(ctx)))
    except check.CfgRefused as e:
        _rejected(ctx, out, e)
        owed.drop_same(ctx, str(raw.hash))                # окончательный ответ без долга
        return out
    env = got.env
    assert env is not None                                # проверка документа без раздела env не пропускает
    joining = _joining(ctx)
    name = sections.server(ctx, out, got.server.name if got.server is not None else None)
    if not sections.env_link(ctx, out, env, got.link):
        # временный отказ: в ответе — только он, остальное сервер пришлёт тем же документом
        owed.pending(ctx, out, got.link is not None)
        return Outcome(gen=out.gen, digest=out.digest, failed=dict(out.failed), retry=True, owed=out.owed)
    sections.mail(ctx, out, got.mail)
    sections.watch(ctx, out, got.watch)
    sections.admin(ctx, out, got.admin)
    late = got.bot is not None and got.uplink is not None and _no_uplink(ctx) and ctx.join.fresh_uplink()
    if got.bot is not None and not late:
        sections.bot(ctx, out, got.bot, joining)
    uplink.section(ctx, out, got.uplink)
    if got.bot is not None and late:
        sections.bot(ctx, out, got.bot, joining)          # аплинк уже стоит — бот назовёт себя

    if "env" in out.applied:
        # документ применён на постоянных ключах (env есть в каждом, конфиг линка едет, только если расходится)
        out.finished = _doc_applied(ctx)
    _commit(ctx, out, name, got)
    return out


def _rejected(ctx: Ctx, out: Outcome, e: check.CfgRefused) -> None:
    key = e.key
    log.warning("шлюз: документ конфигурации №%s не прошёл проверку: %s %s %s", out.gen, e.section, e.code, key)
    fields: dict[str, object] = {"reason": e.code, "section": e.section}
    if key:
        fields["key"] = key
    ctx.events.emit(ev.evt_gateway_cfg_rejected, "", fields)
    out.failed["*"] = reply.reason(e.code, k=key)


def _joining(ctx: Ctx) -> bool:
    try:
        return ctx.join.phase() in OPEN
    except (HostRefused, ApiError):
        return False


def _no_uplink(ctx: Ctx) -> bool:
    try:
        return ctx.host.uplink_conf() is None
    except (HostRefused, ApiError):
        return False


def _doc_applied(ctx: Ctx) -> bool:
    try:
        return ctx.join.doc_applied()
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: конец сопряжения не отмечен: %s", e)
        return False


def _commit(ctx: Ctx, out: Outcome, name: str | None, got: doc.Doc) -> None:
    """Памятка документа и его итог — одной записью. Итог — только если что-то сменилось или есть пояснения; только
    бот сменён (или документ довёл сопряжение) — итог слал бы ещё прежний бот: его заменит слово нового."""
    changed = list(out.changed) if out.changed and not out.failed else []
    quiet = (out.switched or out.finished) and set(out.changed) <= {"bot"}
    states = _states(out, got)
    with ctx.store.tx():
        rec = ctx.store.doc()
        if not out.failed:
            rec.update({"gen": int(out.gen), "hash": str(out.digest), "at": str(ctx.clock.moment())})
        if name is not None:
            rec["server"] = name
        rec["sections"] = [[s, st] for s, st in states]
        if out.bot_memo is not None:
            rec["bot"] = dict(out.bot_memo)
        owed.decided(rec, out, got.link is not None)
        ctx.store.doc_put(rec)
        if (changed or out.notes) and not quiet:
            notes = [reply.note_fields(n) for n in out.notes]
            ctx.events.emit(ev.evt_gateway_cfg_applied, "", {"sections": changed, "notes": notes})


def _states(out: Outcome, got: doc.Doc) -> list[tuple[str, SectionState]]:
    res: list[tuple[str, SectionState]] = []
    for s in doc.SECTIONS:
        if getattr(got, s) is None:
            continue
        if s in out.failed:
            res.append((s, "failed"))
        elif s in out.wait:
            res.append((s, "waiting"))
        elif s in out.declined:
            res.append((s, "declined"))
        elif s in out.applied:
            res.append((s, "applied"))
    return res


# ── стоящий линк и правило AllowedIPs стороны шлюза ─────────────────────────
def _standing(link: LinkConf | None) -> tuple[str, str, Mapping[str, str]]:
    """/30 линка, свой адрес в нём и ключи, которые документ менять не вправе, — по установленному конфигу. Конфига
    нет — пусто: конфиг линка из документа тогда не пройдёт проверку (адрес вне /30, ключи не те)."""
    if link is None:
        return "", "", {}
    try:
        conf = parse(link.conf)
    except WgConfError:
        return "", "", {}
    address = conf.get("Interface", "Address")
    try:
        cidr = str(ipaddress.ip_interface(address).network) if address else ""
    except ValueError:
        cidr = ""
    fixed = {key: conf.get(section, key) for section, key in _FIXED if conf.get(section, key)}
    return cidr, address, fixed


def _net(tok: str) -> ipaddress.IPv4Network | None:
    try:
        net = ipaddress.ip_network(tok, strict=True)
    except ValueError:
        return None
    return net if isinstance(net, ipaddress.IPv4Network) else None


def _iface_nets(ctx: Ctx) -> tuple[str, ...]:
    """Подсети интерфейса шлюза по умолчанию по обходу последнего такта (`gw.host.plumbing().lan_nets`). Не узнать —
    пусто: эта часть правила проходит мимо, пересечение тогда ловит второй рубеж — скрипт линка при постановке
    (ему `gw.host.apply` отдаёт подсети, прочитанные живьём)."""
    try:
        got = ctx.host.plumbing().lan_nets
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: подсети интерфейса для проверки документа не прочитаны: %s", e)
        return ()
    return tuple(str(n) for n in got or ())


def _allowed(env: EnvPut | None, cidr: str, iface_nets: Sequence[str] = ()) -> AllowedCheck:
    """`AllowedIPs` линка строго из того же документа: подсеть пользователей и /30 линка обязательны, подсети
    соседей и /32 резолвера — только из документа; пределы записей (частные, префикс не короче, не больше записей) —
    `common.allowedips`; без пересечений с локальными подсетями шлюза (`LAN_SUBNETS` документа) и с подсетями его
    интерфейса по умолчанию (`iface_nets`; не узнаны — эту часть сверяет только второй рубеж, скрипт линка)."""
    src: Mapping[str, str] = {str(k): v for k, v in (env or {}).items()}

    def norm(key: str) -> str:
        return " ".join(str(src.get(key, "")).split())

    def rule(entries: Sequence[str]) -> CfgWhy | None:
        if len(entries) > ALLOWED_MAX:
            return "link_allowed_ips"
        nets: list[ipaddress.IPv4Network] = []
        for tok in entries:
            net = _net(tok)
            if net is None or not entry_fits(net):
                return "link_allowed_ips"
            nets.append(net)
        resolver = norm("RESOLVER")
        want = [norm("CLIENT_SUBNET"), cidr, *norm("PEER_LAN_NETS").split(), *([f"{resolver}/32"] if resolver else [])]
        want_nets = [n for n in (_net(t) for t in want) if n is not None]
        if any(req is None or req not in nets for req in (_net(want[0]), _net(want[1]))):
            return "link_allowed_ips"
        if any(n not in want_nets for n in nets):
            return "link_allowed_ips"
        for other in [*norm("LAN_SUBNETS").split(), *iface_nets]:
            try:
                o = ipaddress.ip_network(other, strict=False)
            except ValueError:
                continue
            if any(n.version == o.version and n.overlaps(o) for n in nets):
                return "link_allowed_ips"
        return None

    return rule


__all__ = ["apply", "run"]
