"""adminaccess.py — аккаунты администратора и код администратора из чата.

Администратор — участник с ролью и привязками Telegram (их может быть несколько).
Код администратора выпускает терминал сервера, предъявляют его боту сообщением:
бот предъявляет его агенту от имени приславшего аккаунта (файл окружения за новой
основной привязкой сводит сам агент), а здесь — слова ответа и уведомления остальным
аккаунтам (и письмом, если почта настроена): о смене доступа должны узнать все, кто
его имел.
"""
from __future__ import annotations

import html
import logging

from awgbot.agent.access import api as access_api
from awgbot.domain import accessmemo
from awgbot.domain.notices import adminaccess as texts
from awgbot.domain.services.types import Notification
from awgbot.proto import events as ev

log = logging.getLogger("awgbot.services")

_accounts = accessmemo.Memo()            # аккаунты администратора: короткий срок, сброс — с любой записью в базу
# причина отказа кода: решения базы пишет второй сервер — код жив, его можно предъявить после возврата
FOLLOWING = "following"


def _telegram(bindings) -> list[int]:
    return [int(b.subject) for b in bindings if b.provider == "telegram" and str(b.subject).isdigit()]


class AdminAccountsMixin:
    """Кто администратор в чате бота — общее у сервера и шлюза: на шлюзе администратор —
    участник с привязками, которые шлюз принял от сервера, а не одна основная."""

    def admin_accounts(self) -> frozenset[int]:
        """Аккаунты Telegram администратора (все его привязки) — с короткой памятью, которую
        сбрасывает любая запись в базу; администратора нет — пусто."""
        hit = _accounts.get()
        if hit is not accessmemo.MISS:
            return hit
        admin = self.agent.identity.admin()
        got = frozenset(_telegram(admin.bindings)) if admin is not None else frozenset()
        _accounts.put(got)
        return got


class AdminAccessMixin(AdminAccountsMixin):

    @staticmethod
    def admin_code_shaped(text: str) -> bool:
        """Текст по форме кода администратора (назначение видно по коду до базы)."""
        from awgbot.agent.identity import codes
        return codes.purpose_of(str(text or "").strip()) == "admin"

    def admin_code_claim(self, tg_id: int, code: str, *, name: str = "", handle: str = "") -> dict:
        """Код администратора от аккаунта `tg_id`. {"ok", "text": ответ приславшему, "why": причина
        отказа, "variant": first | added | replaced, "notes": уведомления остальным аккаунтам}.
        Бот предъявляет код сам, с провода, и зовёт отсюда только слова и уведомления
        (`admin_code_refused`, `admin_code_accepted`)."""
        from awgbot.domain.services import agentwire
        from awgbot.proto.errors import ApiError
        before = set(self.admin_accounts())
        try:
            with agentwire.acting(f"telegram:{int(tg_id)}"):
                got = self.agent.identity.claim(str(code).strip())
        except ApiError as e:
            if e.name != "failed":
                raise
            return self.admin_code_refused(tg_id, e)
        except Exception as e:                               # noqa: BLE001 — отказ журнала приходит IntegrityError
            # Решения этой базы сейчас пишет второй сервер: привязки — решение, их запись отвергнута,
            # а код жив (транзакция откатилась) — отказ словами следования, а не «внутренняя ошибка».
            said = self._following_refusal(e)
            if said is None:
                raise
            log.warning("администратор: код от аккаунта %s не принят — решения базы пишет второй сервер", int(tg_id))
            return {"ok": False, "why": FOLLOWING, "text": said, "notes": []}
        return self.admin_code_accepted(tg_id, before, got, name=name, handle=handle)

    def admin_code_refused(self, tg_id: int, e) -> dict:
        """Отказ идентичности коду администратора от аккаунта `tg_id` — словами ответа (ответ — как у
        `admin_code_claim`). Решения базы пишет второй сервер пары — слова следования: код жив, и
        неверным его не считают."""
        from awgbot.agent.identity.model import AWAY, BOUND_ELSEWHERE, TELEGRAM_MAX
        why = str(e.data.get("why") or "")
        if why == AWAY:
            from awgbot.agent.reserve.move.away import AWAY_REFUSED
            log.warning("администратор: код от аккаунта %s не принят — решения базы пишет второй сервер", int(tg_id))
            said = html.escape(AWAY_REFUSED.format(name=e.data.get("peer") or ""), quote=False)
            return {"ok": False, "why": FOLLOWING, "text": f"⚠️ {said}", "notes": []}
        profile = ""
        if why == BOUND_ELSEWHERE:
            own = self.db.get_client_by_tg(int(tg_id))
            profile = str(getattr(own, "name", "") or "")
        log.warning("администратор: код от аккаунта %s не принят (%s)", int(tg_id), why or "failed")
        return {"ok": False, "why": why, "text": texts.refused(why, profile, TELEGRAM_MAX), "notes": []}

    def admin_code_accepted(self, tg_id: int, before: set[int], got, *, name: str = "", handle: str = "") -> dict:
        """Код администратора от аккаунта `tg_id` принят (`got` — ответ идентичности, `before` — аккаунты
        администратора до него): ответ приславшему и уведомления остальным, как у `admin_code_claim`.
        Файл окружения за новой основной привязкой сводит сам агент после записи кода."""
        access_api.changes().changed()
        dropped = [x for x in _telegram(got.dropped) if x != int(tg_id)]
        if not dropped and int(tg_id) in before:
            # аккаунт и так администратор, привязки не изменились («добавить» от своего аккаунта, «заменить»
            # от единственного): код погашен, тревожить остальных нечем
            log.info("администратор: код от аккаунта %s ничего не изменил — он уже администратор", int(tg_id))
            return {"ok": True, "why": "", "variant": "same", "text": texts.ALREADY, "notes": []}
        variant = "replaced" if dropped else ("added" if before else "first")
        log.warning("администратор: код принят от аккаунта %s (%s)%s", int(tg_id), variant,
                    f", отвязаны: {', '.join(str(x) for x in dropped)}" if dropped else "")
        who = texts.account(int(tg_id), name, handle)
        notes = [Notification(x, texts.changed(variant, who), force_sound=True,
                              kind=ev.evt_service_admin_access_changed, variant=variant)
                 for x in sorted(set(self.admin_accounts()) - {int(tg_id)})]
        notes += [Notification(x, texts.changed(variant, who, dropped=True), force_sound=True,
                               kind=ev.evt_service_admin_access_changed, variant="dropped") for x in sorted(dropped)]
        if variant != "first":
            self._admin_access_mail(texts.changed(variant, who))
        return {"ok": True, "why": "", "variant": variant, "text": texts.claimed(variant), "notes": notes}

    def _following_refusal(self, exc: BaseException) -> str | None:
        """Отказ журнала пары в записи решения — строкой «⚠️ …» отказа действий, пока решения пишет
        второй сервер; не он — None."""
        refusal = getattr(self, "reserve_refusal", None)
        err = refusal(exc) if refusal is not None else None
        if err is None:
            return None
        text = str(err).strip()
        return f"⚠️ {text if getattr(err, 'html', False) else html.escape(text, quote=False)}"

    def _admin_access_mail(self, text: str) -> None:
        """О смене доступа — и письмом, если почта настроена: прежний аккаунт могли потерять."""
        send = getattr(self, "email_send_alert", None)
        if send is None or not getattr(self, "email_configured", lambda: False)():
            return
        try:
            from awgbot.domain.notices.backup import plain
            send(plain(text))
        except Exception as e:                               # noqa: BLE001 — письмо — вторая линия, отказ не отменяет смену
            log.warning("администратор: письмо о смене доступа не ушло: %s", e)
