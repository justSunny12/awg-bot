"""part.py — часть сопряжения (`_ports.JoinPart`): подключение шлюза командой, замена устройства, карантин до кода,
код подтверждения, отмена, сроки; слова конца сопряжения в обычной сессии (`_ports.Words`).

Карантин держат три рубежа: строки нового слота нет до верного кода; файервол сервера пускает с линка заявки только
канал (штамп сопряжения в конфиге линка, `LinkFact.quarantined`); канал разбирает в сессии сопряжения только её слова.
Ввод кода — только к заявке нажатой кнопки: формат не тот — попытка не тратится; не совпал — попытка; третья —
заявка закрыта сразу. Срок — час от выдачи; вышел — линк назад сразу. Перезапуск агента посреди сопряжения: заявка и
команда живы (запись в базе), код — новый с новой сессией.
"""
from __future__ import annotations

import logging
from typing import Final, Sequence

from awgbot.agent.access.model import DeviceId
from awgbot.agent.kernel.host import HostRefused, unsure
from awgbot.agent.slots import _keylink, _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out, Words
from awgbot.agent.slots._ports_join import Pairing
from awgbot.agent.slots.join import _accept, _close, _issue, _rec
from awgbot.agent.slots.join._pairing import Pairing as PairingPart
from awgbot.agent.slots.model import (DEVICE, FILTER, JOIN_TRIES, JOINED, NO_ADMIN, NO_SLOT, RELEASE,
                                      Candidate, Code, Issued, Join as JoinView, JoinClosed, JoinId, JoinKind,
                                      JoinPeek, JoinResult, JoinVerdict, JoinWait, SlotId)
from awgbot.agent.wire import sas
from awgbot.agent.wire.gwchan.kinds import Json, Message
from awgbot.core.link.model import SlotLink
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.agent.slots")

KINDS: Final = frozenset({"join_done", "installed"})


def _need_bot(c: Ctx, n: int, rec: _rec.Rec) -> None:
    """Токен бота шлюза к номеру есть (`BotPart.join_ready`): введённый к заявке номера при отметке ввода в сроке
    или стоящий у слота; нет — `failed{why: bot, bot: absent}`. Ничего не меняет."""
    at = rec.get("bot_at")
    c.parts.bot.join_ready(SlotId(n), bool(at) and not _rec.older(c, at, _rec.JOIN_TTL))


def _failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


class Join:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._mem: Final = _rec.Mem()
        self._pairing: Final = PairingPart(ctx, self._mem)
        self._words: Final = _Words(ctx, self._mem)

    # ── чтения ───────────────────────────────────────────────────────────────
    def joins(self) -> list[JoinView]:
        c = self._ctx
        with c.store.snapshot():
            return [v for v in (_rec.view(c, r) for r in _rec.all_recs(c)) if v is not None]

    def join(self, slot: SlotId) -> JoinView | None:
        c = self._ctx
        with c.store.snapshot():
            return _rec.view(c, _rec.get(c, slot))

    def join_wait(self, slot: SlotId, join: JoinId) -> JoinWait:
        rec = _rec.get(self._ctx, slot)
        if rec.get("id") != join or rec.get("state") not in _rec.OPEN or _rec.expired(self._ctx, rec):
            return "gone"
        return "ask" if (self._mem.live.get(int(slot)) or {}).get("code") else "wait"

    def join_command(self, slot: SlotId, join: JoinId) -> str | None:
        """Команда — только до кода и до срока: после переключения стороны сервера «живая» шлюзовая сторона линка —
        уже постоянные ключи слота, и токен из неё нёс бы их, а не выданные."""
        rec = _rec.get(self._ctx, slot)
        repo = str(rec.get("repo") or "")
        if rec.get("id") != join or not repo or rec.get("state") not in _rec.OPEN or _rec.expired(self._ctx, rec):
            return None
        try:
            return _issue.command(_issue.token(self._ctx, rec), repo)
        except HostRefused as e:
            log.info("slots: команда подключения слота %s не собралась: %s", slot, e)
            return None

    def join_peek(self) -> JoinPeek:
        return _issue.peek(self._ctx)

    def candidates(self, slot: SlotId | None = None) -> list[Candidate]:
        return _issue.candidates(self._ctx, slot)

    # ── действия ─────────────────────────────────────────────────────────────
    def join_issue(self, kind: JoinKind, slot: SlotId | None, device: DeviceId | None,
                   carry_keep: bool | None = None) -> Issued:
        c, mem = self._ctx, self._mem
        if c.users.admin() is None:
            raise _failed(NO_ADMIN)
        if kind != "new" and slot is None:
            raise _failed(NO_SLOT)
        if kind == "replace" and carry_keep is None:
            # переносить ли SSH-доступ прежнего устройства — решает человек, умолчания нет нарочно
            raise invalid("$.carry_keep", "type", "bool")
        _issue.check_fleet(c)
        _issue.check_installing(c)
        release = c.releases.get().for_join()
        if release is None or not release.repo:
            raise _failed(RELEASE)                        # выпуск или репозиторий установщика не назван
        with c.live.lock:
            row = _slot.row_of(c, slot) if kind != "new" and slot is not None else None
            if kind == "same" and row is not None:
                device = DeviceId(row.device)
            if device is not None:
                bad = _issue.device_bad(c, int(device), row.id if row is not None else None)
                if bad is not None:
                    raise _failed(DEVICE, device=bad)
            if row is None:
                spot = _issue.next_spot(c)
                n, iface, port, cidr, real = spot.slot, spot.link_if, spot.port, spot.cidr, "new"
            else:
                n, iface, port, cidr, real = row.id, row.link_if, row.link_port, row.link_cidr, kind
            old = _rec.get(c, n)
            _need_bot(c, n, old)                          # шлюз без бота не подключается: до линка и записи
            replaced = str(old["id"]) if old.get("id") else None
            jid = _issue.new_id()
            if real != "new":
                c.parts.rekey.abort(SlotId(n))            # смена ключей каналом, если шла, — снята
            mem.live.pop(n, None)                         # сессия прежней команды больше ничего не значит
            link = _keylink.slot_link(c, n, iface, port, cidr)
            try:
                ran = c.host.slot_join(link, "stage", jid, real != "new")
            except HostRefused as e:
                if unsure(e.refusal):
                    # вызов ушёл, ответа нет: шаг мог исполниться — линк назад, иначе штамп без заявки ждал бы такта
                    self._unstage(real, n, link)
                raise                                     # прочие отказы: шаг не исполнялся — возвращать нечего
            except BaseException:
                self._unstage(real, n, link)              # исход шага не узнан — линк назад, как при отмене
                raise
            if ran.end != "ok":
                self._unstage(real, n, link)              # отказ на полпути — линк назад, как при отмене
                _keylink.ran_ok("link.slot_join", ran)
            try:
                now = c.clock.now()
                rec: _rec.Rec = {
                    "id": jid, "kind": real, "slot": n, "link_if": iface, "port": int(port), "cidr": cidr,
                    "device": int(device) if device is not None else "new",
                    "prev_device": row.device if row is not None else 0,
                    "name": _issue.name_of(c, n, row.device if row is not None else None,
                                           int(device) if device is not None else None),
                    "version": str(release.version), "kit": bool(release.kit), "repo": str(release.repo),
                    "issued": str(c.clock.moment(now)),
                    "expires": str(c.clock.after(_rec.JOIN_TTL)), "sessions": 0, "attempts": 0, "endpoints": [],
                    "hosts": {}, "state": "waiting"}
                if real == "replace":
                    rec["carry_keep"] = bool(carry_keep)  # исполняется верным кодом: «нет» — настройки блока прочь
                if old.get("bot_at"):
                    # токен, введённый до команды или к прежней заявке номера (команда выдана заново): отметка и
                    # память о его боте живут с заявкой — иначе код взял бы токен слота или отказал «нет токена»
                    rec.update({k: old[k] for k in ("bot_at", "bot_me") if k in old})
                token = _issue.token(c, rec)              # выпуск в токене — тот же, что в записи
                _rec.put(c, n, rec)
            except BaseException:
                # линк на ключах токена без записи заявки такт сроков не видит — назад сейчас, что бы ни прервало
                self._unstage(real, n, link)
                raise
        # слушатель на адресе линка заявки — сейчас: шлюз, выполнивший команду сразу, не должен получить отказ
        _slot.later("слушатель канала", c.parts.channel.relisten)
        try:
            c.filter.get().refresh()                      # карантин линка и порт канала — сразу и строго
        except (ApiError, HostRefused) as e:
            log.warning("slots: сопряжение слота %s — файервол не обновлён, команда не выдана: %s", n, e)
            _close.revert(c, mem, n, "firewall")
            raise _failed(FILTER) from None
        with c.store.tx():
            _rec.progress(c, "issued", rec, left=JOIN_TRIES)
        if real != "new":
            # подсети слота уходят из подсетей соседей
            _slot.later("документы слотов", lambda: _close.touch(c, None))
        log.info("slots: сопряжение слота %s — команда выпущена (%s, заявка %s…)", n, real, jid[:4])
        view = _rec.view(c, rec)
        assert view is not None                           # запись только что записана
        return Issued(command=_issue.command(token, str(release.repo)), join=view, replaced=replaced)

    def _unstage(self, kind: str, slot: int, link: SlotLink) -> None:
        """Линк — назад после отказа на выдаче: замена — прежние ключи; новый первый слот — новые случайные; новый
        следующий — снят. Отказ и здесь — строка журнала: записи нет, повтора нет."""
        c = self._ctx
        try:
            if kind != "new":
                _keylink.ran_ok("link.slot_join", c.host.slot_join(link, "revert"))
            elif str(link.iface) == _slot.base_link(c):
                _keylink.ran_ok("link.slot_reset", c.host.slot_reset(link))
            else:
                _keylink.ran_ok("link.slot_rollback", c.host.slot_rollback(link))
        except HostRefused as e:
            log.warning("slots: сопряжение слота %s — линк после отказа не возвращён: %s", slot, e)

    def join_code(self, slot: SlotId, join: JoinId, code: Code) -> JoinVerdict:
        c, mem = self._ctx, self._mem
        got = sas.normalize(code)
        result: JoinResult
        with c.live.lock:
            rec = _rec.get(c, slot)
            mine = rec.get("id") == join
            if got is None:
                return JoinVerdict(result="format", left=_rec.left(rec) if mine else 0,
                                   join=_rec.view(c, rec) if mine else None, revert=None)
            if not mine:
                # заявки нажатой кнопки нет (закрыта, заменена новой командой) — её и не называем
                return JoinVerdict(result="gone", left=0, join=None, revert=None)
            if rec.get("state") not in _rec.OPEN:
                return JoinVerdict(result="gone", left=_rec.left(rec), join=_rec.view(c, rec), revert=None)
            if _rec.expired(c, rec):
                rec.update(state="closing", why="expired")
                _rec.put(c, slot, rec)
                result = "expired"
            else:
                live = mem.live.get(int(slot)) or {}
                want = live.get("code")
                if not isinstance(want, str) or not want:
                    return JoinVerdict(result="wait", left=_rec.left(rec), join=_rec.view(c, rec), revert=None)
                if sas.same(got, want):
                    _accept.accept(c, mem, slot)
                    rec = _rec.get(c, slot)
                    result = "ok"
                else:
                    rec["attempts"] = _rec.num(rec, "attempts") + 1
                    if _rec.left(rec) <= 0:
                        rec.update(state="closing", why="code")
                        _rec.put(c, slot, rec)
                        result = "refused"
                        log.info("slots: сопряжение слота %s — код не подтверждён трижды, закрываю", slot)
                    else:
                        with c.store.tx():
                            _rec.put(c, slot, rec)
                            _rec.progress(c, "wrong_code", rec, left=_rec.left(rec))
                        result = "wrong"
            view = _rec.view(c, rec)                      # строка слота — до возврата, как её видел человек
        left = _rec.left(rec) if result != "refused" else 0
        if result == "wrong":
            c.parts.channel.send(slot, "join_wrong", {"left": left})
            return JoinVerdict(result="wrong", left=left, join=view, revert=None)
        if result == "ok":
            for kind, body in _accept.secrets_out(c, mem, slot):
                c.parts.channel.send(slot, kind, body)    # секреты и новые ключи — живой сессии сопряжения
            return JoinVerdict(result="ok", left=left, join=view, revert=None)
        back = _close.close(c, mem, slot, "code" if result == "refused" else "expired")
        _close.told(c, slot, join, back, event=False)     # сказано ответом — такт не повторит
        return JoinVerdict(result=result, left=0, join=view, revert=_close.revert_view(back))

    def join_cancel(self, slot: SlotId, join: JoinId) -> JoinClosed | None:
        c = self._ctx
        with c.live.lock:
            rec = _rec.get(c, slot)
            if rec.get("id") != join or rec.get("state") not in _rec.OPEN_OR_CLOSING:
                if rec.get("id") == join and rec.get("state") in ("accepted", "linked"):
                    raise _failed(JOINED)
                return None
            rec.update(state="closing", why="cancel")
            _rec.put(c, slot, rec)
            view = _rec.view(c, rec)
        assert view is not None
        back = _close.close(c, self._mem, slot, "cancel")
        _close.told(c, slot, join, back, event=False)
        return JoinClosed(join=view, revert=_close.revert_view(back))

    # ── токен бота, введённый к заявке номера ────────────────────────────────
    def bot_hold(self, slot: SlotId, me: Json) -> None:
        """`join_bot_put` записал секрет заявки номера (в транзакции и под замком вызывающего): отметка (номер и
        момент) и память о боте токена (`me`; `None` — мессенджер не ответил, прежняя память прочь) — в записи
        выданной заявки либо на месте записи, пока заявки нет (выданная команда возьмёт их в свою запись)."""
        c = self._ctx
        rec = _rec.get(c, slot)
        cur: _rec.Rec = dict(rec) if rec.get("id") else {"slot": int(slot)}
        cur["bot_at"] = str(c.clock.moment())
        cur.pop("bot_me", None)
        if isinstance(me, dict):
            cur["bot_me"] = me
        _rec.put(c, slot, cur)

    def bot_unhold(self, slot: SlotId) -> bool:
        """Ввод токена слота (`bot_put`, в транзакции и под замком вызывающего): заявка номера, код по которой не
        принят (до кода, закрывается) или одна отметка без заявки, — отметка ввода и память о боте токена заявки
        прочь: последний ввод побеждает, иначе верный код увёз бы шлюзу прежний. Ответ — секрет заявки больше ничего
        не значит (код принят — `False`: его токен уже токен слота или ждёт переноса)."""
        c = self._ctx
        rec = _rec.get(c, slot)
        if rec.get("id") and rec.get("state") in ("accepted", "linked"):
            return False
        if "bot_at" in rec or "bot_me" in rec:
            cur: _rec.Rec = {k: v for k, v in rec.items() if k not in ("bot_at", "bot_me")}
            _rec.put(c, slot, cur if rec.get("id") else None)
        return True

    def bot_held(self, slot: SlotId) -> bool:
        rec = _rec.get(self._ctx, slot)
        if rec.get("id") and rec.get("state") in _rec.OPEN:
            return True
        at = rec.get("bot_at")
        return bool(at) and not _rec.older(self._ctx, at, _rec.JOIN_TTL)

    # ── шаги основы, канала и тактов ─────────────────────────────────────────
    def forget(self, slot: SlotId) -> None:
        self._mem.live.pop(int(slot), None)
        self._mem.done.discard(int(slot))

    def linked(self, slot: SlotId) -> None:
        _accept.linked(self._ctx, slot)

    def tick(self) -> None:
        _close.tick(self._ctx, self._mem)

    def pairing(self) -> Pairing:
        return self._pairing

    def words(self) -> Words:
        return self._words


class _Words:
    """Конец сопряжения своим словом шлюза в обычной сессии: `join_done` (ответ — `join_done_ok`) и `installed`."""

    def __init__(self, ctx: Ctx, mem: _rec.Mem) -> None:
        self._ctx: Final = ctx
        self._mem: Final = mem

    def kinds(self) -> frozenset[str]:
        return KINDS

    def opened(self, slot: SlotId, hello: Message) -> Sequence[Out]:
        return ()

    def word(self, slot: SlotId, msg: Message) -> Sequence[Out]:
        if msg.kind == "join_done":
            join = str(msg.body.get("id") or "")
            _accept.done(self._ctx, self._mem, slot, join)
            return [("join_done_ok", {"id": join})]
        if msg.kind == "installed":
            _accept.installed(self._ctx, self._mem, slot)
        return ()

    def closed(self, slot: SlotId) -> None:
        return None


__all__ = ["KINDS", "Join"]
