"""_accept.py — верный код, секреты живой сессии сопряжения, фиксация и конец сопряжения.

Верный код: строка слота на новом устройстве «Шлюз N» или своём (новый слот; история номера у маршрутизации —
прочь той же транзакцией: новый шлюз начинает с чистого листа), другое устройство в слоте (замена),
то же устройство заново; признак «устройство — шлюз» — той же транзакцией, что строка; снимок, сессия и документ
прежней установки — прочь (ключи слота «о стоящем на шлюзе»); решение о боте шлюза (отметка «введён» по токену
заявки, после коммита — перенос его в секрет слота); затем смена ключей без вопроса
(`auto = join`). Живой сессии сопряжения — `join_ok` (секреты под ключом сопряжения) и `link_next` (конфиг новых
ключей тоже под ним: ключ канала этой сессии выводится из закрытого ключа токена, и держатель токена, перетянувший
адрес пира на себя, иначе прочёл бы постоянный ключ слота). После кода — только тот шлюз, чей код ввели (его
эфемерный ключ). Фиксация — `hello` новым ключом в обычной сессии: карантин снят, отложенное прочь. Итог —
`join_done` или `installed` шлюза.
"""
from __future__ import annotations

import logging
from functools import partial

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _keylink, _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.join import _close, _rec
from awgbot.agent.slots.model import DEVICE, NO_ADMIN, SlotId
from awgbot.agent.wire import ident, sas
from awgbot.agent.wire.gwchan import check
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.slots")


def accept(ctx: Ctx, mem: _rec.Mem, slot: int) -> None:
    """Строка слота и устройство — по виду заявки; затем смена ключей без вопроса. Под замком переходов."""
    rec = _rec.get(ctx, slot)
    admin = ctx.users.admin()
    if not rec.get("id") or admin is None:
        raise ApiError("failed", {"why": NO_ADMIN})
    kind = rec.get("kind")
    row = ctx.store.rows.get(int(slot))
    dev_id = rec.get("device")
    made = 0
    # секреты — до устройства: файл не читается — отказ, а заведённого устройства и потраченной попытки нет
    token, joined = ctx.parts.bot.code_token(SlotId(int(slot)))
    if kind in ("new", "replace") and dev_id in ("new", None):
        name = str(rec.get("name") or "") if kind == "new" else ""
        dev_id = made = int(ctx.devices.add(admin.id, name or _rec.new_name(slot)).id)
    try:
        dev = ctx.devices.get(DeviceId(int(str(dev_id))))
    except (ApiError, ValueError):
        raise ApiError("failed", {"why": DEVICE, "device": "foreign"}) from None
    live = mem.live.get(int(slot)) or {}
    with ctx.store.tx():
        if kind == "new":
            ctx.traffic.get().forget(SlotId(int(slot)))
            # первый слот вовсе — предпочтительный сам: при равном выборе трафик идёт на него и после перезагрузки
            ctx.store.rows.insert(slot=int(slot), device=int(dev.id), link_if=str(rec.get("link_if") or ""),
                                  link_port=_rec.num(rec, "port"), link_cidr=str(rec.get("cidr") or ""),
                                  at=str(ctx.clock.moment()), preferred=not ctx.store.rows.all())
            ctx.devices.gateway_put(dev.id, True)
        elif row is not None and row.device != int(dev.id):
            ctx.store.state.forget_device(row.id)
            ctx.store.rows.device_put(row.id, int(dev.id))
            ctx.devices.gateway_put(DeviceId(row.device), False)
            ctx.devices.gateway_put(dev.id, True)
        elif row is not None:
            ctx.store.state.forget_device(row.id)         # снимок, сессия, документ прежней установки — прочь
        rec.update(state="accepted", device=int(dev.id), eph=str(live.get("eph") or ""),
                   accepted_at=str(ctx.clock.moment()))
        if made:
            rec["made"] = made                            # заведено кодом — возврат его снимет
        ctx.parts.bot.after_code(SlotId(int(slot)), token, rec.get("bot_me"))
        _rec.put(ctx, slot, rec)
        _rec.progress(ctx, "accepted", rec)
    # токен заявки — секретом слота только после коммита кода; не вышло — доведут шаг старта и такт хвостов, а до
    # тех пор раздел `bot` не уходит (отметка о токене заявки, секрет слота — прежний). Переносится ровно прочитанное
    # до кода: под тем же замком его никто не сменил, а перечитывать файл незачем
    if joined:
        ctx.parts.bot.carry(SlotId(int(slot)), token)
    try:
        ctx.parts.rekey.join_stage(SlotId(int(slot)))
    except (HostRefused, ApiError) as e:
        log.warning("slots: сопряжение слота %s — смена ключей после кода не начата: %s", slot, e)
    log.info("slots: сопряжение слота %s — код верный (%s)", slot, kind)


def _descriptor(ctx: Ctx) -> list[Json]:
    """Привязки администратора описателем: основная первой, не больше `ident.MAX`."""
    admin = ctx.identity.admin()
    if admin is None:
        return []
    order = ([admin.chat] if admin.chat is not None else []) + [b for b in admin.bindings if b != admin.chat]
    out: list[Json] = []
    seen: set[str] = set()
    for b in order:
        subject = str(b.subject)
        if b.provider != ident.PROVIDER or subject in seen:
            continue
        seen.add(subject)
        entry: dict[str, Json] = {"p": ident.PROVIDER, "s": subject}
        if b.handle:
            entry["h"] = str(b.handle)
        out.append(entry)
    return out[:ident.MAX]


def _adapters(ctx: Ctx) -> list[Json]:
    a = ctx.telegram.adapter()
    if not a.on or not a.handle:
        return []
    return [{"p": "telegram", "handle": str(a.handle)[:32], "name": str(a.name)[:64]}]


def ok_body(ctx: Ctx, mem: _rec.Mem, slot: int) -> dict[str, Json] | None:
    """Тело `join_ok` живой сессии: администратор сервера описателем (шлюз применяет его сразу — сопряжение и есть
    момент доверия), адаптеры сервера, номер и имя слота. Описатель не по форме — ответа нет: шлюз без
    администратора хуже несостоявшегося сопряжения. Сессии нет — `None`."""
    kp = (mem.live.get(int(slot)) or {}).get("kp")
    rec = _rec.get(ctx, slot)
    if not isinstance(kp, bytes) or not rec.get("id"):
        return None
    box: dict[str, Json] = {"admin": _descriptor(ctx), "server_adapters": _adapters(ctx), "slot": int(slot),
                            "name": str(rec.get("name") or "")[:64]}
    try:
        check.check_join_box(box)
    except check.CfgRefused as e:
        log.warning("slots: сопряжение слота %s — ответ не собран: %s", slot, e.code)
        return None
    return {"box": sas.seal(kp, box)}


def next_body(ctx: Ctx, mem: _rec.Mem, slot: int) -> dict[str, Json] | None:
    """`link_next` сессии сопряжения после верного кода — под ключом сопряжения. Смены нет (снята сроком
    переключения или перезапуском сервера посреди неё) — заводится заново: иначе сопряжение ждало бы отката."""
    kp = (mem.live.get(int(slot)) or {}).get("kp")
    if not isinstance(kp, bytes):
        return None
    rekey = ctx.parts.rekey
    body = rekey.join_next(SlotId(int(slot)))
    if body is None and _rec.get(ctx, slot).get("state") == "accepted" and not rekey.recorded(SlotId(int(slot))):
        try:
            rekey.join_stage(SlotId(int(slot)))
        except (HostRefused, ApiError) as e:
            log.warning("slots: сопряжение слота %s — смена ключей после кода не начата заново: %s", slot, e)
            return None
        body = rekey.join_next(SlotId(int(slot)))
    if body is None:
        return None
    out = {k: v for k, v in body.items() if k != "conf"}
    out["box"] = sas.seal(kp, {"conf": body.get("conf")})
    return out


def secrets_out(ctx: Ctx, mem: _rec.Mem, slot: int) -> list[Out]:
    """Слова живой сессии сопряжения после верного кода: секреты и новые ключи."""
    out: list[Out] = []
    ok = ok_body(ctx, mem, slot)
    if ok is not None:
        out.append(("join_ok", ok))
    nxt = next_body(ctx, mem, slot)
    if nxt is not None:
        out.append(("link_next", nxt))
    return out


def linked(ctx: Ctx, slot: int) -> None:
    """Смена ключей после кода зафиксирована (`hello` новым ключом): штампа нет — карантин снят; прежние конфиги
    замены прочь; таблица слота и документы соседей (подсети соседей) — сейчас; карантин в файерволе снимает его
    такт по коммиту записи. Документ самого слота уходит его открывающейся сессией (её первое слово — `role`)."""
    with ctx.live.lock:
        rec = _rec.get(ctx, slot)
        if rec.get("state") != "accepted":
            return
        row = ctx.store.rows.get(int(slot))
        if row is not None and rec.get("kind") != "new":
            try:
                link = _keylink.slot_link(ctx, slot, row.link_if, row.link_port, row.link_cidr)
                _keylink.ran_ok("link.slot_join", ctx.host.slot_join(link, "drop"))
            except (HostRefused, ApiError) as e:
                log.warning("slots: сопряжение слота %s — отложенные конфиги не убраны: %s", slot, e)
        rec.update(state="linked", linked_at=str(ctx.clock.moment()))
        with ctx.store.tx():
            _rec.put(ctx, slot, rec)
            _rec.progress(ctx, "linked", rec)
    _slot.later("адреса в туннеле и таблица слота", lambda: ctx.parts.lan.ensure())
    for other in [r.id for r in ctx.store.rows.all() if r.id != int(slot)]:
        _slot.later("документ соседа", partial(_close.touch, ctx, SlotId(other)))
    _slot.later("документ слота", lambda: ctx.parts.cfg.settle(SlotId(int(slot))))
    log.info("slots: сопряжение слота %s — линк на постоянных ключах, карантин снят", slot)


def finish(ctx: Ctx, mem: _rec.Mem, slot: int, join: str = "") -> bool:
    """Шлюз сказал «доведено» (`join_done` своей заявки или `installed`): запись снимается, ход — «подключён».
    Ответ — сопряжение было и закончено этим вызовом."""
    with ctx.live.lock:
        rec = _rec.get(ctx, slot)
        if rec.get("state") not in ("linked", "accepted") or (join and rec.get("id") != join):
            return False
        with ctx.store.tx():
            _rec.put(ctx, slot, None)
            _rec.progress(ctx, "done", rec)
        mem.done.add(int(slot))
    _slot.later("слушатель канала", ctx.parts.channel.relisten)    # заявки больше нет — состав слушателей заново
    log.info("slots: сопряжение слота %s доведено", slot)
    return True


def installed(ctx: Ctx, mem: _rec.Mem, slot: int) -> None:
    """`installed` шлюза: сопряжение идёт — его конец; иначе — «шлюз настроен» (кто его бот — из снимка, принятого
    до этого слова), если этим процессом сопряжение слота ещё не доводилось."""
    if finish(ctx, mem, slot) or int(slot) in mem.done:
        return
    if ctx.store.rows.get(int(slot)) is None:
        return
    who = ctx.parts.bot.bot(SlotId(int(slot))).identity
    fields: dict[str, object] = {"slot": _slot.ref_of(ctx, slot)}
    if who is not None:
        fields["gateway_bot"] = who.handle
        if who.name:
            fields["gateway_bot_name"] = who.name
    with ctx.store.tx():
        ctx.events.emit(ev.evt_gateway_installed, "", fields)
    mem.done.add(int(slot))


__all__ = ["accept", "finish", "installed", "linked", "next_body", "ok_body", "secrets_out"]
