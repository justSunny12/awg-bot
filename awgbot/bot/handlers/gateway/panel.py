"""panel.py — панель шлюза: одна пачка чтений агента и склейка экрана; прежняя кнопка «🔄 Обновить» и ссылка
«обновлено … 🔄» — замер сейчас (`gw.mon.refresh`) и панель на месте.

Что в прежней версии было решением о предмете, бот не повторяет: жив ли линк — `gw.host.link().alive` по порогу
агента, свеж ли замер монитора и не пора ли снять его живьём — `gw.mon.state`, сколько проблем — `Health.problems`,
имя сервера для показа — `gw.cfg.document().server_name`. Бот считает только показ: порядок строк, какие проверки
назвать в сводке (по правилу счёта проблем из договора монитора), видимость кнопок.
"""
from __future__ import annotations

from datetime import timezone
from typing import Any, Awaitable

from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall.model import Filter
from awgbot.agent.gw.ask import api as ask_api
from awgbot.agent.gw.cfg import api as cfg_api
from awgbot.agent.gw.cfg.model import Document
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server, State
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.host.model import Link as GwLink, Plumbing
from awgbot.agent.gw.lan import api as lan_api
from awgbot.agent.gw.model import Check
from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.gw.mon.model import QUIET_UNKNOWN, Hardware, Health
from awgbot.agent.gw.sshaccess import api as gwssh_api
from awgbot.agent.gw.sshaccess.model import Always
from awgbot.agent.gw.upd import api as upd_api
from awgbot.agent.gw.upd.model import Upd
from awgbot.agent.health import api as health_api
from awgbot.agent.health.model import Resources
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.sshaccess.model import PortFact, SshdOwner
from awgbot.bot import screens, show
from awgbot.bot.agent import Link
from awgbot.bot.keyboards import gateway as kb
from awgbot.bot.store import Db
from awgbot.proto.errors import RemoteError
from awgbot.render import moment as _moment
from awgbot.render.clock import Clock
from awgbot.render.panel import gateway as words

# команда сервера ещё идёт: проверка, приём, установка — строка хода; понижение при откате набора строки не даёт
_UPDATING = ("checking", "accepted", "applying")
# команда кончилась неудачей — строка до следующей удачной; несостоявшийся откат набора — забота сервера
_FAILED = ("failed", "rolled_back", "refused")


def _problem(c: Check) -> bool:
    """Проверка, которую монитор считает проблемой (правило счёта `Health.problems` из договора `gw.mon`): только
    чтобы назвать её в сводке — число берётся у агента."""
    if c.off or c.heal:
        return False
    if c.ok is False:
        return True
    if c.ok is not None or c.group in QUIET_UNKNOWN:
        return False
    # ждёт, а не сломана: первый такт счётчиков; резолвер ждёт адреса шлюза в локальной сети
    return c.note is None or not (c.note.code == "first_tick" or (c.group == "lan" and c.note.code == "pending"))


def _ssh(port: PortFact | RemoteError, owner: SshdOwner | RemoteError, always: Always | RemoteError,
         flt: Filter | RemoteError) -> words.Ssh | None:
    """SSH-доступ строкой панели; чего-то не узнать — строки нет."""
    if isinstance(port, RemoteError) or port.sshd == "unknown":
        return None
    if port.sshd == "stopped":
        return words.Ssh(port=int(port.table), owner="", sshd_down=True, plumbing="new", filter=False, allow=0)
    if isinstance(owner, RemoteError) or isinstance(always, RemoteError) or isinstance(flt, RemoteError):
        return None
    return words.Ssh(port=int(port.table), owner=str(owner.kind), sshd_down=False, plumbing=always.plumbing,
                     filter=flt.enabled, allow=len(flt.allow))


def _strict(got: list[Any], upto: int) -> None:
    for one in got[:upto]:
        if isinstance(one, RemoteError):
            raise one


def _failed(upd: Upd, srv: Server) -> words.UpdFailed | None:
    if upd.state not in _FAILED:
        return None
    return words.UpdFailed(target=upd.target, prev=upd.prev, state=upd.state, why=upd.why, need=upd.need,
                           detail=upd.detail, cause=upd.cause, tries=upd.tries, bot=srv.bot,
                           generation=upd.generation, release_generation=upd.release_generation)


def _age(lk: GwLink) -> int | None:
    """Возраст рукопожатия на момент замера линка — разница двух моментов агента. От «сейчас» считать нельзя: к концу
    периода монитора живой линк выглядел бы старше порога."""
    if lk.handshake_at is None:
        return None
    try:
        return max(0, int((_moment.parse_iso(lk.at, timezone.utc) - _moment.parse_iso(lk.handshake_at, timezone.utc))
                          .total_seconds()))
    except ValueError:
        return None


def _panel(got: list[Any]) -> words.Panel:
    hw: Hardware = got[0]
    res: Resources | None = got[1]
    st: State = got[2]
    srv: Server = got[3]
    lk: GwLink = got[4]
    pl: Plumbing = got[5]
    upd: Upd = got[6]
    doc: Document = got[9]
    health: Health = got[12]
    used = None if res is None or res.ram_total is None or res.ram_available is None \
        else int(res.ram_total) - int(res.ram_available)
    return words.Panel(
        host=hw.hostname, role=str(srv.role or ""), uptime=None if res is None or res.uptime is None else int(res.uptime),
        link_up=lk.up, link_alive=lk.alive, age=_age(lk), server=doc.server_name,
        channel=st.online, mark=pl.mark, updating=upd.target if upd.state in _UPDATING else "",
        failed=_failed(upd, srv),
        ssh=_ssh(got[10], got[13], got[14], got[11]),
        cpu=None if res is None or res.cpu is None else float(res.cpu.shown),
        temp_c=None if hw.temp_mc is None else hw.temp_mc / 1000, ram_used=used,
        ram_total=None if res is None or res.ram_total is None else int(res.ram_total),
        ram_pct=None if res is None or res.ram is None else float(res.ram.shown),
        disks=[] if res is None else [(int(d.used), int(d.total)) for d in res.disks],
        throttled=None if hw.power is None else tuple(hw.power.now), transit=got[7] is not None,
        transit_faults=tuple(c.code for c in health.checks if c.group == "lan" and c.ok is False and not c.off),
        pending=tuple(q.section for q in got[8]),
        problems=tuple(c.code for c in health.checks if _problem(c)), smart_fail=hw.smart == "fail",
        month_rx=int(lk.month_rx), month_tx=int(lk.month_tx), at=health.at)


async def _or_refusal(pending: Awaitable[Any]) -> Any:
    try:
        return await pending
    except RemoteError as e:
        return e


async def render(*, link: Link, clock: Clock, port: Any, **_: Any) -> tuple[str, InlineKeyboardMarkup]:
    """(текст, клавиатура) панели шлюза: простые чтения — одной пачкой, чтения со службой хоста (проверки монитора,
    владелец sshd, откуда SSH открыт всегда) — по одному: в пачку они не идут. Чтения SSH-доступа отказывают, когда
    служба хоста не ответила, — строки SSH тогда нет; остальные отказы — как есть."""
    mon = link.of(mon_api.Api, "gw.mon")
    channel = link.of(channel_api.Api, "gw.channel")
    gwhost = link.of(gwhost_api.Api, "gw.host")
    entry = link.of(sshaccess_api.Api, "sshaccess")
    got = list(await link.batch(
        mon.hardware.call(), link.of(health_api.Api, "health").resources.call(), channel.state.call(),
        channel.server.call(), gwhost.link.call(), gwhost.plumbing.call(), link.of(upd_api.Api, "gw.upd").state.call(),
        link.of(lan_api.Api, "gw.lan").state.call(), link.of(ask_api.Api, "gw.ask").questions.call(),
        link.of(cfg_api.Api, "gw.cfg").document.call(), entry.port.call(),
        link.of(firewall_api.Api, "firewall").filter.call()))
    _strict(got, 10)
    got.append(await mon.state())
    got.append(await _or_refusal(entry.owner()))
    got.append(await _or_refusal(link.of(gwssh_api.Api, "gw.sshaccess").always()))
    p = _panel(got)
    text = words.panel_text(clock, port.identity().username or "", p)
    return text, kb.gateway_panel_kb(transit=p.transit, pending=len(p.pending),
                                     broken=bool(p.problems) or p.smart_fail)


async def refresh(link: Link) -> None:
    """Замер сейчас: всё живьём, факты модулей шлюза сохраняются для следующих показов."""
    await link.of(mon_api.Api, "gw.mon").refresh()


async def on_refresh(cb: CallbackQuery, state: FSMContext, db: Db, **data: Any) -> None:
    """Прежняя кнопка «🔄 Обновить» из старых меню: всплывашка сразу, замер, панель на месте сообщения под кнопкой."""
    await state.clear()
    await cb.answer(words.REFRESHING)
    await refresh(data["link"])
    await show.edit_nav(cb, db, *await render(**screens.context(data, state=state, db=db)))


__all__ = ["on_refresh", "refresh", "render"]
