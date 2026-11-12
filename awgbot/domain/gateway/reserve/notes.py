"""
notes.py — часть пакета reserve агента (см. __init__): уведомления агента о
резерве с доставкой (Т-РА3, Т-РА5, обход Telegram). Telegram агента идёт по
аплинку, а в момент события он может молчать — уведомление не должно
потеряться. `reserve_note` кладёт текст в очередь `pending_notes` reserve.json
(`store`), доставка снимает его, такт повторяет недоставленное раз в минуту
(первая попытка — сразу, повтор — не раньше минуты), пока оно ещё верно
(`cond`: пересылка открыта — проверяется в момент повтора) и не старше суток;
Т-РА3 со звуком — ещё и почтой (`critical`). Файл правится под замком
`STORE_LOCK` раздела.
"""
from __future__ import annotations

from awgbot.infra.gwguard import rsv as rsvlink
from awgbot.util import livestep, timeutil

from .store import NOTE_RETRY_S, NOTE_TTL_S, STORE_LOCK, _write


class ReserveNotesMixin:
    # ── уведомления с доставкой ─────────────────────────────────────────────
    def reserve_note(self, cur: dict, text: str, *, sound: bool = False, silent: bool = False, cond: dict | None = None,
                     critical: bool = False, kind: str = "", variant: str = ""):
        """Уведомление админу шлюза, которое не теряется: Telegram агента идёт по
        аплинку, а в момент события (основа мертва) аплинк как раз мёртв. Запись
        в очередь, Notification с on_sent — доставлено, снято; такт повторяет
        недоставленные, пока условие (`cond`) верно и не вышли сутки. kind и
        variant — событие из каталога: его знает вызывающий."""
        import secrets as _s
        import time as _t
        from awgbot.common import config
        from awgbot.domain.services import Notification
        nid = _s.token_hex(4)
        notes = [n for n in (cur.get("pending_notes") or []) if isinstance(n, dict)]
        # первая попытка — возвращаемое уведомление (уходит сейчас): повтор — не раньше NOTE_RETRY_S,
        # иначе такт слал бы второе, пока первое ещё в пути
        notes.append({"id": nid, "text": text, "sound": bool(sound), "silent": bool(silent), "critical": bool(critical),
                      "cond": dict(cond or {}), "at": timeutil.now_iso(), "tried": _t.monotonic(),
                      "kind": str(kind or ""), "variant": str(variant or "")})   # повтор — то же событие каталога
        cur["pending_notes"] = notes[-32:]
        return Notification(tg_id=int(config.ADMIN_ID), text=text, force_sound=sound, silent=silent, critical=critical,
                            on_sent=lambda nid=nid: self.reserve_note_sent(nid), kind=kind, variant=variant)

    def reserve_note_sent(self, nid: str) -> None:
        with STORE_LOCK:
            cur = self.reserve_section()
            notes = [n for n in (cur.get("pending_notes") or []) if isinstance(n, dict) and n.get("id") != nid]
            if len(notes) != len(cur.get("pending_notes") or []):
                cur["pending_notes"] = notes
                _write(cur, self._RSV_STORE)

    def reserve_notes_retry(self, now: float | None = None) -> list[tuple]:
        """Недоставленные уведомления — снова, раз в минуту, пока верны."""
        import time as _t
        from awgbot.common import config
        from awgbot.domain.services import Notification
        with STORE_LOCK:
            return self._notes_retry(_t.monotonic() if now is None else now, config, Notification)

    def _notes_retry(self, now: float, config, Notification) -> list[tuple]:
        cur = self.reserve_section()
        notes = [n for n in (cur.get("pending_notes") or []) if isinstance(n, dict)]
        if not notes:
            return []
        keep, out, changed = [], [], False
        for n in notes:
            try:
                age = timeutil.elapsed(timeutil.parse_iso(str(n.get("at") or "")))
            except ValueError:
                age = NOTE_TTL_S + 1
            if age > NOTE_TTL_S:
                changed = True
                continue                                      # устарело — не слать
            if not livestep.mono_due(n.get("tried"), now, NOTE_RETRY_S):
                keep.append(n)
                continue
            # условие — только при попытке: Т-РА3 ставится в очередь до того, как runtime
            # откроет пересылку, — проверка в том же такте выбросила бы его до доставки
            if not self._note_still_true(cur, n.get("cond") or {}):
                changed = True
                continue                                      # уже не так — не слать
            keep.append(n)
            n["tried"] = now                                  # отметка попытки — в файл: иначе повтор каждый такт
            changed = True
            # запись прежней сборки имени события не несёт — повтор уходит без него, как прежде
            kind, variant = str(n.get("kind") or ""), str(n.get("variant") or "")
            out.append(Notification(tg_id=int(config.ADMIN_ID), text=str(n["text"]), force_sound=bool(n.get("sound")),
                                    silent=bool(n.get("silent")), critical=bool(n.get("critical")),
                                    on_sent=lambda nid=str(n["id"]): self.reserve_note_sent(nid),
                                    kind=kind, variant=variant))
        if changed:
            cur["pending_notes"] = keep
            _write(cur, self._RSV_STORE)
        return [("notify", out)] if out else []

    @staticmethod
    def _note_still_true(cur: dict, cond: dict) -> bool:
        if cond.get("open") and not rsvlink.is_open():
            return False                                      # Т-РА3: пересылка уже закрыта — переезд кончился
        if cond.get("tg_via") and (not cur.get("tg_via") or str(cur.get("tg_since") or "") != str(cond["tg_via"])):
            return False                                      # Т-К24: эпизод обхода кончился
        return True
