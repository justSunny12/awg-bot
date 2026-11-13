"""gwbot.py — экраны бота шлюза над клиентом агента: панель, «🩺 Здоровье», «🛡 SSH-доступ»,
«🔀 VPN-транзит» и вопрос с сервера AWG.

Чтения — договор шлюза (`agent.gw`); тексты и клавиатуры — прежние, поэтому вид договора здесь
переводится в ту форму, которую они читали: снимок панели с дробными замерами, словари раздела
SSH, своих списков, строки обновления, канала и вопроса. Доли, которыми замер идёт по проводу
(десятые доли процента и гигабайта, тысячные доли градуса, миллисекунды рукопожатия), — обратно в
дробь. Снимок панели в пачку не идёт (живой снимок сохраняется для следующих показов), вопросы —
тоже (их чтение снимает вопросы, потерявшие смысл); прочие чтения экрана — одной пачкой.
"""
from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any

from awgbot.agent.gw.model import Channel, OwnState, Question, Status, UpdPanel
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts
from awgbot.common import config
from awgbot.common.gwchan import gwchecks

KEEP = ("keep", "keep_dev", "keep_same")           # разделы вопроса о копии настроек
MARKED = ("link",) + KEEP                          # вопросы, чьё сообщение помнит хранилище бота


# ── вид договора → форма текстов ─────────────────────────────────────────────

def _frac(n: int | None, by: int) -> float | None:
    return None if n is None else n / by


def _lan_shape(v: Status) -> dict[str, Any]:
    """VPN-транзит снимка словарём прежнего снимка: поля — под своими именами; вложенный раздел
    (SMB в туннеле, синхронизация своих списков) — словарём, списки — списками; раздела нет —
    ключа нет."""
    if v.lan is None:
        return {}
    out: dict[str, Any] = {}
    for f in dataclasses.fields(v.lan):
        value = getattr(v.lan, f.name)
        if value is None:
            continue
        if isinstance(value, OwnState):
            out[f.name] = own_shape(value)
        elif dataclasses.is_dataclass(value):
            out[f.name] = {k: list(x) if isinstance(x, tuple) else x for k, x in dataclasses.asdict(value).items()}
        else:
            out[f.name] = value
    return out


def status_shape(v: Status) -> SimpleNamespace:
    """Снимок панели в форме прежнего снимка: те же имена полей, замеры — дробью; раздела нет —
    пустой словарь (текст отличает его так же, как прежде)."""
    return SimpleNamespace(
        link_up=v.link_up, handshake_age=_frac(v.handshake_age_ms, 1000),
        checks=[SimpleNamespace(**dataclasses.asdict(c)) for c in v.checks],
        temp=_frac(v.temp_milli, 1000),
        throttled=None if v.throttled is None else {"now": list(v.throttled.now), "ever": list(v.throttled.ever)},
        cpu=_frac(v.cpu_deci, 10), ram=_frac(v.ram_deci, 10), ram_free_mb=v.ram_free_mb,
        ram_used_mb=v.ram_used_mb, ram_total_mb=v.ram_total_mb, disk_free_gb=_frac(v.disk_free_deci, 10),
        disks=[[d.used_deci / 10, d.total_deci / 10, d.mount] for d in v.disks], smart=v.smart,
        uptime_seconds=v.uptime_seconds, hostname=v.hostname, server_name=v.server_name,
        module_version=v.module_version, srcversion=v.srcversion, kernels_missing=list(v.kernels_missing),
        kernels_total=v.kernels_total, month_rx=v.month_rx, month_tx=v.month_tx, mark_status=v.mark_status,
        lan=_lan_shape(v), ssh=dataclasses.asdict(v.ssh) if v.ssh else {}, rsv=dataclasses.asdict(v.rsv) if v.rsv else {},
        quo=dataclasses.asdict(v.quo) if v.quo else {}, ts=v.ts)


def own_shape(o: OwnState) -> dict[str, Any]:
    """Синхронизация своих списков — словарём, как её отдавал прежний слой."""
    return {"active": o.active, "state": o.state, "pending": o.pending, "err": o.err, "err_os": o.err_os,
            "rej": [[r.domain, r.why] for r in o.rej]}


def upd_shape(u: UpdPanel) -> dict[str, Any]:
    """Строка команды обновления: нет — пусто; не удалась — с ботом сервера для ссылки."""
    if not u.state:
        return {}
    out: dict[str, Any] = {"state": u.state, "target": u.target, "prev": u.prev, "error": u.error, "how": u.how,
                           "why": u.why, "tries": u.tries}
    if u.state == "failed":
        out["server_bot"] = dict(u.server_bot)
    return out


def chan_shape(c: Channel) -> dict[str, Any]:
    return {"online": c.online, "role": c.role}


def has_problems(st: Any) -> bool:
    """Есть ли на панели что чинить: те же 🔴, что в «🩺 Здоровье», и сбой SMART."""
    smart = getattr(st, "smart", "") or ""
    return bool(gwchecks.health_problems(getattr(st, "checks", []) or [])) or bool(smart and smart != "OK")


_MAIL_WORDS = {"box": "ящик", "servers": "серверы IMAP/SMTP"}


def question_shape(q: Question) -> dict[str, Any]:
    """Вопрос с сервера — словарём, который читает текст вопроса: отпечаток ключей, начало ключа
    устройства, аккаунты администратора, что отличается в почте, копия настроек."""
    if q.section == "link":
        return {"section": "link", "fp": q.server_print, "carries": q.carries}
    if q.section == "uplink":
        return {"section": "uplink", "fp": q.key_print, "device": q.device}
    if q.section == "admin":
        return {"section": "admin", "adds": [{"s": b.subject, "h": b.handle} for b in q.adds],
                "drops": [{"s": b.subject, "h": b.handle} for b in q.drops]}
    if q.section in KEEP:
        return {"section": q.section, "why": q.keep_why, "other": q.keep_other, "from": q.keep_from,
                "at": q.keep_at or "", "groups": list(q.keep_groups)}
    return {"section": "mail", "differs": [_MAIL_WORDS[p] for p in q.mail]}


def question_parts(q: Question) -> tuple[str, Any]:
    return texts.cfg_question_text(question_shape(q)), kb.gateway_cfg_question_kb(q.section)


# ── чтения экранов ───────────────────────────────────────────────────────────

async def bot_name(bot: Any) -> str:
    """Имя бота для ссылок `/start …` в текстах; не узнать — тексты без ссылок, как прежде до getMe."""
    if bot is None:
        return ""
    try:
        me = await bot.me()
    except Exception:                                  # noqa: BLE001 — имени нет: текст без ссылки
        return ""
    return str(getattr(me, "username", "") or "")


async def status(agent: Any, fresh: bool = False) -> SimpleNamespace:
    """Снимок панели: `fresh` — живой с пробами заново; иначе снимок такта, пока он свежий."""
    return status_shape(await agent.gw.status(fresh))


async def questions(agent: Any) -> list[Question]:
    return list(await agent.gw.questions())


async def panel_parts(agent: Any, bot: Any, *, fresh: bool = False) -> tuple[str, Any]:
    """(текст, клавиатура) панели: снимок, вопросы с сервера, строка обновления и канал."""
    st = await status(agent, fresh)
    pending = [q.section for q in await questions(agent)]
    upd, chan = await agent.batch(agent.gw.upd_panel.call(), agent.gw.channel.call())
    text = texts.gateway_panel(st, upd_shape(upd), chan_shape(chan), pending, await bot_name(bot))
    return text, kb.gateway_panel_kb(bool(getattr(st, "lan", None)), pending=len(pending), broken=has_problems(st))


async def health_parts(agent: Any) -> tuple[str, Any]:
    """«🩺 Здоровье» — живым снимком (он же сохраняется: панель и здоровье из одного момента)."""
    return texts.gateway_health(await status(agent, True)), kb.gateway_health_kb()


async def ssh_view(agent: Any) -> dict[str, Any]:
    """Раздел «🛡 SSH-доступ» словарём прежнего экрана."""
    return dataclasses.asdict(await agent.gw.ssh_screen())


def ssh_parts_of(st: dict[str, Any], name: str) -> tuple[str, Any]:
    return (texts.gateway_ssh_text(st, name),
            kb.gateway_ssh_kb(st, page=paging.page_of(config.ADMIN_ID, "gwssh")))


async def ssh_parts(agent: Any, bot: Any) -> tuple[str, Any]:
    return ssh_parts_of(await ssh_view(agent), await bot_name(bot))


async def own_items(agent: Any) -> list[tuple[str, str]]:
    """Свои домены VPN-транзита парами (вид, домен) — как их отдавал скрипт списков."""
    return [(i.kind, i.domain) for i in await agent.gw.lan()]


async def transit_parts(agent: Any, bot: Any, chat_id: int) -> tuple[str, Any]:
    """(текст, клавиатура) «🔀 VPN-транзит»: факты, списки, свои домены кнопками."""
    st = await status(agent, False)
    lan, own, link = await agent.batch(agent.gw.lan.call(), agent.gw.own.call(), agent.gw.link.call())
    items = [(i.kind, i.domain) for i in lan]
    return (texts.gateway_transit_text(st, items, own_shape(own), virtual=list(link.lan_virtual),
                                       bot=await bot_name(bot)),
            kb.gateway_transit_kb(items, page=paging.page_of(chat_id, "lanlist")))


__all__ = ["KEEP", "MARKED", "bot_name", "chan_shape", "has_problems", "health_parts", "own_items", "own_shape",
           "panel_parts", "question_parts", "question_shape", "questions", "ssh_parts", "ssh_parts_of", "ssh_view",
           "status", "status_shape", "transit_parts", "upd_shape"]
