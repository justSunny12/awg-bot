"""
firewall.py — файервол из чата (README §6b).
"""
from __future__ import annotations

import contextlib
import logging

from awgbot.common import config
from awgbot.common import settings
from awgbot.infra import awg
from awgbot.domain.services.types import ServiceError


log = logging.getLogger("awgbot.services")


class FirewallMixin:
    # ── файервол из чата (README §6b) ────────────────────────────────────────
    # Из чата всё применяется сразу: Telegram доступен независимо от того,
    # заперт вход на сервер или нет, и любое действие отменяется здесь же.
    # Проверку входа со сроком начинает команда терминала (`fwtrial`); чат о ней
    # только узнаёт — сообщением о начале и сообщением об исходе.

    def firewall_screen(self) -> dict:
        from awgbot.infra import nftguard, sshd
        st = nftguard.status(self.db.admin_device_addresses(config.ADMIN_ID),
                             transit_links=self.gateway_transit_links())
        spec = st["spec"]
        drift = self.ssh_port_drift()
        try:
            owner = self.ssh_owner()
        except sshd.SshdError as e:
            # экран рисуется и без владельца; смена порта читает его заново и на «не узнать» откажет
            log.warning("firewall: владелец sshd_config не прочитан: %s", e)
            owner = sshd.SshdOwner()
        return {"enabled": st["enabled"], "present": st["present"],
                "trial": st["trial"], "ufw": st["ufw"], "firewalld": st.get("firewalld", False),
                "listening": drift["listening"], "drift": drift["drift"],
                "owner": owner.kind, "owner_where": owner.where, "owner_port": owner.port,
                "owner_detail": owner.detail, "owner_files": list(owner.files),
                # порты не прочитаны (служба хоста не ответила) — не «sshd не запущен»
                "sshd_down": drift["known"] and drift["listening"] is None,
                "ssh_port": spec.ssh_port, "allow": list(spec.ssh_allow4) + list(spec.ssh_allow6),
                "raw_allow": list(settings.get("app.firewall.ssh_allow", []) or []),
                "unresolved": list(spec.unresolved), "held": list(spec.ssh_held),
                "admin_ips": list(spec.tunnel_admin4),
                "nat": spec.nat, "bot_username": self.bot_username or ""}

    @contextlib.contextmanager
    def _own_settings_change(self):
        """Правка firewall.* из сервиса: таблицу он применит сам, хуку
        планировщика (settings.on_change) второй раз её не применять."""
        self.__dict__["_fw_own_change"] = True
        try:
            yield
        finally:
            self.__dict__["_fw_own_change"] = False

    def firewall_settings_changed_externally(self) -> bool:
        """Для хука планировщика: правка не наша (руками в conf, awg-bot
        firewall …) — применить таблицу; свою домен уже применил."""
        return not self.__dict__.get("_fw_own_change", False)

    def firewall_allow_add(self, raw: str) -> list[str]:
        """Добавить адреса в вайтлист SSH. Добавление запереть не может —
        применяем без таймера отката."""
        from awgbot.infra import nftguard
        entries: list[str] = []
        for tok in str(raw).replace(",", " ").split():
            try:
                nftguard.classify(tok)
            except ValueError as e:
                raise ServiceError(f"«{tok}» не адрес, не подсеть и не имя ({e}). Попробуй ещё раз")
            if tok not in entries:
                entries.append(tok)
        if not entries:
            raise ServiceError("пусто: жду адрес, подсеть или имя")
        cur = list(settings.get("app.firewall.ssh_allow", []) or [])
        cur += [e for e in entries if e not in cur]
        with self._own_settings_change():
            settings.set_value("app.firewall.ssh_allow", cur)
        if nftguard.enabled():
            self.reconcile_ssh_access()
        self._channel_touch()                              # ADMIN_IPS — шлюзам сразу
        return cur

    def firewall_allow_remove(self, entry: str) -> list[str]:
        """Убрать адрес — сразу, без таймера: из чата любое действие
        отменяется здесь же, а чат от SSH не зависит. Последний адрес при
        включённом фильтре — отказ: пустой список открывает SSH снаружи всем
        (как и включение без адресов, которого нет)."""
        from awgbot.infra import nftguard
        cur = [v for v in (settings.get("app.firewall.ssh_allow", []) or []) if v != entry]
        if not cur and nftguard.enabled():
            raise ServiceError("это последний адрес: без адресов фильтр открывает SSH наружу всем. "
                               "Сначала выключи «✅ Фильтр снаружи»")
        with self._own_settings_change():
            settings.set_value("app.firewall.ssh_allow", cur)
        if nftguard.enabled():
            self._firewall_apply()
        self._channel_touch()                              # ADMIN_IPS — шлюзам сразу
        return cur

    def _firewall_apply(self) -> None:
        """Таблица по текущим настройкам — принятая (ставит и закрепляет core).
        Проба со сроком — не здесь: её начинает команда терминала (`fwtrial`)."""
        from awgbot.infra import nftguard
        spec = nftguard.build_spec(self.db.admin_device_addresses(config.ADMIN_ID),
                                   channel_extra=self.gwcfg_channel_ports()[1:],
                                   transit_links=self.gateway_transit_links())
        nftguard.apply(spec)

    def firewall_enable(self) -> None:
        """Включить фильтр — сразу, без пробы со сроком (она у команды
        терминала, где кроме терминала другого пути нет; из чата фильтр
        выключается той же кнопкой). Без адресов не включаем: такой фильтр
        открывает SSH всем и не фильтрует ничего — кнопки в разделе тоже нет."""
        from awgbot.infra import nftguard
        if not (settings.get("app.firewall.ssh_allow", []) or []):
            raise ServiceError("сначала добавь хотя бы один адрес для входа снаружи")
        with self._own_settings_change():
            settings.set_value("app.firewall.enabled", True)
        try:
            self._firewall_apply()
        except nftguard.GuardError as e:
            with self._own_settings_change():
                settings.set_value("app.firewall.enabled", False)
            raise ServiceError(str(e))
        self._smb_tunnel_follow()

    def firewall_trial_confirm(self, trial_id: int = 0) -> dict:
        """«✅ Подтвердить» под сообщением проверки входа — то же, что
        `awg-bot firewall confirm`: настройки записаны, таблица принята. Ответ — как у
        `firewall_trial_rollback`: `text` — итог, `toast`, `loud` — итог ещё не сообщался.
        Кнопка без номера проверки (сообщение прежнего выпуска) или с номером не идущей
        проверки ничего не подтверждает: чужая кнопка идущую проверку не трогает."""
        from awgbot.domain import fwtrial
        from awgbot.domain.notices import firewall as notes
        from awgbot.infra import nftguard
        def not_mine() -> dict:
            done = fwtrial.last(self.db) if trial_id else None
            mine = done if done is not None and int(done.get("id") or 0) == int(trial_id) else None
            return {"confirmed": False, "loud": False, "toast": notes.confirm_toast(fwtrial.NONE),
                    "text": notes.trial_outcome(str(mine.get("outcome") or fwtrial.NONE), mine) if mine else ""}

        cur = fwtrial.current(self.db)
        if not trial_id or cur is None or int(cur.get("id") or 0) != int(trial_id):
            return not_mine()
        try:
            with self._own_settings_change():
                # номер — и в само подтверждение: проверка могла смениться, пока ждали замок
                outcome, rec = fwtrial.confirm(self.db, self.db.admin_device_addresses(config.ADMIN_ID),
                                               self.gateway_transit_links(), self.gwcfg_channel_ports()[1:],
                                               trial_id=int(trial_id))
        except nftguard.GuardError as e:
            raise ServiceError(str(e))               # проверка идёт дальше: подтверждение можно повторить
        if outcome == fwtrial.NONE:
            return not_mine()
        if outcome == fwtrial.CONFIRMED:
            self._smb_tunnel_follow()
        return {"confirmed": outcome == fwtrial.CONFIRMED, "loud": True, "toast": notes.confirm_toast(outcome),
                "text": notes.trial_outcome(outcome, rec or {})}

    def firewall_trial_rollback(self, trial_id: int = 0) -> dict:
        """«↩️ Откатить сейчас» под сообщением проверки входа. В ответе: `rolled` —
        проверка шла и сейчас откатана; `text` — её итог; `toast` — всплывашка;
        `loud` — итог ещё не сообщался (проверка кончилась этим нажатием: откатом
        или тем, что срок её уже вышел, а такт об этом ещё не сказал) — ему место
        в новом сообщении со звуком. Проверка с этим номером кончилась раньше —
        `text` — её настоящий итог, и ничего не откатывается: принятый фильтр
        остаётся. Номера нет (кнопка под сообщением прежнего выпуска) — ничего не
        откатывается и текста нет: чужая кнопка идущую проверку не трогает."""
        from awgbot.domain import fwtrial
        from awgbot.domain.notices import firewall as notes
        if not trial_id:
            return {"rolled": False, "loud": False, "toast": notes.rollback_toast(fwtrial.NONE), "text": ""}
        outcome, rec = fwtrial.rollback(self.db, int(trial_id), by={"channel": fwtrial.BOT})
        return {"rolled": outcome == fwtrial.ROLLED, "loud": not fwtrial.announced(rec),
                "toast": notes.rollback_toast(outcome), "text": notes.trial_outcome(outcome, rec or {})}

    def firewall_trial_tick(self) -> dict | None:
        """Такт: проверка входа кончилась без участия человека (срок вышел или её
        сняла другая постановка таблицы). В ответе: `text` — итог для чата, `msg` —
        номер сообщения о её начале (его пора убрать), `variant` — чем кончилась
        (вариант события отката из каталога); иначе None."""
        from awgbot.domain import fwtrial
        from awgbot.domain.notices import firewall as notes
        from awgbot.infra import nftguard
        if config.GUEST:
            return None                              # файервол хоста — не дело гостевого экземпляра
        pending = getattr(self, "_fw_trial_pending", None)
        if pending:
            return pending.pop(0)                    # проверку сняло выключение фильтра из чата
        try:
            got = fwtrial.poll(self.db)
        except nftguard.GuardError as e:
            log.warning("firewall: исход проверки входа не узнан: %s", e)
            return None
        if got is None:
            return None
        outcome, rec = got
        return {"text": notes.trial_outcome(outcome, rec), "msg": int(rec.get("msg") or 0),
                "variant": {fwtrial.EXPIRED: "expired", fwtrial.CUT: "cut"}.get(outcome, "")}

    def firewall_disable(self) -> list[str]:
        """Снять фильтр. NAT пользователей таблица держит дальше: «выключить
        файервол» не обещает «оставить пользователей без интернета»."""
        from awgbot.domain import fwtrial
        from awgbot.infra import nftguard
        # шла проверка входа — она снята: выключают то, что пробовали
        ended = fwtrial.cancel(self.db, by={"channel": fwtrial.BOT})
        if ended is not None:
            # её сообщение в чате уберёт ближайший такт, он же пришлёт итог
            from awgbot.domain.notices import firewall as notes
            self.__dict__.setdefault("_fw_trial_pending", []).append(
                {"text": notes.off_outcome(ended[1]), "msg": int(ended[1].get("msg") or 0), "variant": "cancelled"})
        done = nftguard.remove(transit_links=self.gateway_transit_links())
        with self._own_settings_change():
            settings.set_value("app.firewall.enabled", False)
        self._smb_tunnel_follow()
        return done

    def _smb_tunnel_follow(self) -> None:
        """«SMB в туннеле» держит записи только при фильтре снаружи: без него
        имена увидели бы все пользователи — снять или вернуть сразу, не тактом."""
        sync = getattr(self, "smb_tunnel_sync", None)
        if sync is None:
            return
        try:
            sync()
        except Exception as e:                            # noqa: BLE001
            log.warning("SMB в туннеле: записи за фильтром не подтянуты: %s", e)

    def retire_legacy_ssh_gate(self) -> None:
        """Разово снять прежние ворота (цепочка AWGBOT_SSH + PostUp-страж) —
        но ТОЛЬКО когда новая таблица уже держит SSH. Иначе снятие открыло бы
        SSH из туннеля всем пирам до включения файервола."""
        from awgbot.infra import nftguard
        if not nftguard.enabled() or self.db.get_state("legacy_ssh_gate_removed"):
            return
        try:
            if awg.remove_legacy_ssh_gate():
                log.info("firewall: старые ворота SSH (AWGBOT_SSH, PostUp) сняты")
        except awg.AwgError as e:
            log.warning("firewall: старые ворота не сняты: %s", e)
            return
        self.db.set_state("legacy_ssh_gate_removed", "1")
