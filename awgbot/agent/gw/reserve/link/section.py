"""section.py — раздел `reserve` документа на шлюзе: приём, снятие, подъём линка к резерву и его повтор, отпечаток.

Линк поднимается скриптом вне транзакции (`link.gw_rsv_up`), затем свежее чтение и запись: пока поднимался линк, такт и
слова резерва писали своё. Отказ подъёма раздел не отвергает: раздел принят, отметка `link_pending`, повтор тактом раз
в `LINK_RETRY_S` — иначе сервер считал бы раздел отвергнутым до смены отпечатка. Свои отметки хода (`progress`) новый
документ не стирает. Слово возврата (основа вернула пользователей: `idle` после `away`, номер не меньше номера резерва)
ставит повод перерезолва аплинка на адрес основы сразу, а не через 180 с рукопожатия. Пересылку по новому разделу
решает такт: решение отсюда записало бы «открыта» без открытия.
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.agent.gw.reserve._ctx import Ctx, Parts, log
from awgbot.agent.gw.reserve.model import LINK_RETRY_S, Put, PutNote
from awgbot.agent.gw.reserve.records import PROGRESS, SECTION, TGVIA, Reresolve, Section
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.wire.gwchan.doc import ReserveSection
from awgbot.agent.wire.gwchan.prints import reserve_print
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.agent.wire.gwchan.doc import Print
from awgbot.proto.types import Addr4, sys_text

PENDING_MAX: Final = 200                         # знаков отказа подъёма в отметке
_ALLOWED: Final = re.compile(r"(?m)^\s*AllowedIPs\s*=\s*([0-9.]+)")


def peer_addr(conf: str) -> str:
    """Адрес стороны зоны в /30 — первый AllowedIPs пира (/32)."""
    m = _ALLOWED.search(conf or "")
    return m.group(1) if m else ""


class SectionPart:
    def __init__(self, ctx: Ctx, parts: Parts) -> None:
        self._c: Final = ctx
        self._p: Final = parts
        self._retry_mono: float | None = None              # последний повтор подъёма (монотонные часы)

    # ── подъём линка ─────────────────────────────────────────────────────────
    def _up(self, conf: str, admins: list[str]) -> tuple[str, str]:
        """Поднять линк к резерву: ("", "") — поднят; иначе (код и текст отказа, текст системы)."""
        try:
            lines = wgconf.to_lines(conf, "rsvlink")
        except wgconf.WgConfError as e:
            return f"conf:{e.why}", ""
        try:
            ran = self._c.host.rsv_up(lines, tuple(Addr4(a) for a in admins))
        except HostRefused as e:
            r = e.refusal
            return f"{r.code}:{r.why}" + (f" {r.detail}" if r.detail else ""), r.detail
        if ran.end == "ok":
            return "", ""
        code = str(ran.why or ran.end)
        return code + (f" {ran.text}" if ran.text else ""), ran.text

    def _admins(self) -> list[str] | None:
        """Адреса устройств администратора из юнита обвязки; `None` — служба хоста не ответила."""
        try:
            return [str(a) for a in self._c.gwhost.env().admin_ips]
        except (HostRefused, ApiError) as e:
            log.info("reserve: строки юнита обвязки не прочитаны: %s", e)
            return None

    # ── приём раздела ────────────────────────────────────────────────────────
    def put(self, doc: ReserveSection | None) -> Put:
        cur = self._c.store.section()
        if doc is None:
            if cur is None:
                return Put(changed=False)
            self.remove()
            return Put(changed=True, note="removed")
        conf = doc.link.conf
        known = self._admins()
        # строки юнита не прочитались — адреса администратора считаем прежними: пустой список переподнял бы линк и
        # закрыл администратору вход через него
        admins = (list(cur.admins) if cur is not None else []) if known is None else known
        present = self._p.watch.present()
        # адреса администратора сменились — тоже повод переподнять: набор адресов администратора заполняет подъём;
        # «не узнать», есть ли линк на хосте, — не повод (повтор тактом его доведёт)
        link_changed = cur is None or cur.conf != conf or present is False or cur.admins != admins
        note: PutNote = ""
        err, detail = "", ""
        if link_changed:
            err, detail = self._up(conf, admins)            # скрипт — вне транзакции: до 120 с
            if not err:
                note = "up" if cur is None else "reup"
                log.info("reserve: линк к резерву %s", "поднят" if cur is None else "переподнят")
            else:
                note = "link_failed"
                log.warning("reserve: линк к резерву не поднялся: %s — повтор тактом", err)
            self._p.watch.refresh()                     # линк со слов хоста — после скрипта, а не прочитанный до него
        with self._c.store.tx():
            fresh = self._c.store.section()              # свежая: пока поднимался линк, такт и слова писали своё
            pr = self._c.store.progress()
            new = Section(conf=conf, state=doc.state or "idle", move=int(doc.move), self_host=doc.self, name=doc.name,
                          peer_name=doc.peer_name, slot=int(doc.slot or (fresh.slot if fresh else 0)),
                          record=doc.record, peer_host=doc.peer_host, chan=int(doc.chan), tg=bool(doc.tg),
                          admins=admins, peer_addr=peer_addr(conf),
                          applied_at=fresh.applied_at if fresh is not None and _same(fresh, conf, doc, admins)
                          else self._c.moment())
            changed = fresh is None or any((fresh.conf != new.conf, fresh.state != new.state, fresh.move != new.move,
                                            fresh.self_host != new.self_host, fresh.chan != new.chan,
                                            fresh.tg != new.tg))
            if (new.state == "idle" and fresh is not None and fresh.state == "away"
                    and new.move >= pr.reserve_move and new.self_host and pr.done_back < new.move):
                pr.reresolve = Reresolve(new.record, new.self_host, "back", new.move)
                pr.done_back = new.move
            if link_changed:
                pr.link_pending = err[:PENDING_MAX]
                if err:
                    self._retry_mono = None
            self._c.store.section_put(new)
            self._c.store.progress_put(pr)
        self._p.guest.wake()
        return Put(changed=changed, note=note, detail=sys_text(detail) if detail else "")

    def remove(self) -> None:
        """Раздел снят: с ним кончились и переезд, и обход через резерв — ждущие заметки о них неправда."""
        try:
            ran = self._c.host.rsv_put("remove")
            if ran.end != "ok":
                log.warning("reserve: линк к резерву не снят: %s %s", ran.why or ran.end, ran.text)
        except HostRefused as e:
            log.warning("reserve: линк к резерву не снят: %s", e)
        with self._c.store.tx():
            pr = self._c.store.progress()
            self._p.forward.withdraw_moved(pr)
            mark = self._c.store.tgvia()
            if mark.since:
                self._p.tgvia.withdraw(mark.since)
            self._c.store.drop(SECTION, PROGRESS, TGVIA)
        self._p.guest.drop()
        self._p.watch.forget()
        self._p.tgvia.forget()
        if mark.on:
            # обход был включён: метка снята вместе с линком — боту сказать вернуться на прямой путь (его живые
            # соединения иначе остались бы на снятом)
            self._c.events.signal(ev.sig_gateway_tg_path, {"via": False})

    # ── повтор подъёма ───────────────────────────────────────────────────────
    def retry_tick(self, now: float) -> None:
        """Линк не поднялся при приёме раздела (или пропал с хоста): повтор раз в минуту, пока не встанет."""
        sec = self._c.store.section()
        if sec is None:
            return
        if not self._c.store.progress().link_pending and self._p.watch.present() is not False:
            return
        if self._retry_mono is not None and now - self._retry_mono < LINK_RETRY_S:
            return
        self._retry_mono = now
        known = self._admins()
        err, _detail = self._up(sec.conf, sec.admins if known is None else known)   # скрипт — вне транзакции
        with self._c.store.tx():
            fresh = self._c.store.section()
            if fresh is None:
                return                                    # раздел сняли, пока поднимался линк
            pr = self._c.store.progress()
            pr.link_pending = err[:PENDING_MAX]
            self._c.store.progress_put(pr)
        if err:
            log.info("reserve: линк к резерву всё ещё не поднимается: %s", err)
            return
        self._p.watch.refresh()
        log.info("reserve: линк к резерву поднят повтором")

    # ── отпечаток ────────────────────────────────────────────────────────────
    def print(self) -> Print:
        """Отпечаток стоящего раздела — все поля серверного отпечатка, и имя второго сервера (без него отпечаток не
        сходился бы с серверным никогда)."""
        sec = self._c.store.section()
        return reserve_print(sec.doc() if sec is not None else None)


def _same(cur: Section, conf: str, doc: ReserveSection, admins: list[str]) -> bool:
    return (cur.conf, cur.state, cur.move, cur.self_host, cur.name, cur.peer_name, cur.record, cur.peer_host, cur.chan,
            cur.tg, cur.admins) == (conf, doc.state or "idle", int(doc.move), doc.self, doc.name, doc.peer_name,
                                    doc.record, doc.peer_host, int(doc.chan), bool(doc.tg), admins)


__all__ = ["PENDING_MAX", "SectionPart", "peer_addr"]
