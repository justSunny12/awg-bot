"""
firewall.py — файервол из чата (README §6b).
"""
from __future__ import annotations

import contextlib
import html
import logging

from awgbot.common import config
from awgbot.common import settings
from awgbot.infra import awg
from awgbot.domain.services.types import ServiceError
from awgbot.proto import events as ev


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

    # ── порт SSH (кнопка «Изменить порт») ────────────────────────────────────
    # Порт живёт в conf (его фильтрует таблица) и в sshd; из чата меняются оба.
    # Порядок: сначала conf — хук on_change пересобирает таблицу, и к моменту
    # рестарта sshd новый порт уже открыт; sshd не принял — conf возвращаем.
    # Таймера отката нет намеренно: текущие SSH-сеансы рестарт не рвёт, а
    # вернуть порт можно этой же кнопкой — чат от SSH не зависит.

    def ssh_port_busy(self, port: int) -> str:
        """Имя процесса, который слушает порт («?» — есть сокет, имя не
        видно); пусто — свободен. Свой текущий порт — тоже «занят»: sshd на
        нём и стоит."""
        from awgbot.infra import sshd
        if not sshd.valid_port(port):
            raise ServiceError("порт — число от 1 до 65535")
        try:
            return sshd.port_busy(int(port))
        except sshd.SshdError as e:
            raise ServiceError(str(e))

    def ssh_owner(self):
        """Кто владеет sshd_config на сервере (OMV здесь не бывает, но
        cloud-образы и конфиг-менеджеры — да). Живьём: дёшево (чтение файлов).
        Не узнать (служба хоста не ответила) — `SshdError`, а не «владельца нет»."""
        from awgbot.infra import sshd
        return sshd.owner()

    def ssh_port_change(self, port: int) -> int:
        """Перевести sshd и фильтр на порт. Возвращает прежний порт. Конфигом
        sshd владеет другая программа — отказ: она перепишет файл при первой
        своей генерации, и порт вернётся."""
        from awgbot.infra import sshd
        port = int(port)
        if not sshd.valid_port(port):
            raise ServiceError("порт — число от 1 до 65535")
        old = int(settings.get_int("app.network.ssh_port", config.SSH_PORT))
        try:
            owner = sshd.owner()
        except sshd.SshdError as e:                       # не узнать владельца — не менять: «нет владельца» не факт
            raise ServiceError(str(e))
        if owner:
            from awgbot.domain.gwssh import SshOwnerRefusal
            try:
                listening = (sshd.listening_ports() or [None])[0]
            except sshd.SshdError:
                listening = None
            raise SshOwnerRefusal(owner, listening)
        if port == old:
            raise ServiceError(f"порт {port} уже выбран текущий")
        busy = self.ssh_port_busy(port)
        if busy:
            raise ServiceError(f"порт {port} уже занят процессом {busy}")
        settings.set_value("app.network.ssh_port", port)
        try:
            for line in sshd.set_port(port):
                log.info("sshd: %s", line)
        except sshd.SshdError as e:
            settings.set_value("app.network.ssh_port", old)
            raise ServiceError(str(e))
        return old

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

    # ── порт как факт на сервере: сверка, не следование ──────────────────────
    # Владелец конфига здесь — бот; расхождение порта sshd с conf почти всегда
    # ошибка человека (правил sshd_config руками при включённом фильтре — и
    # запер себя молча). Поэтому предупреждаем, а не следуем; следуем только
    # при найденном чужом владельце (cloud-init порт не трогает, а конфиг-
    # менеджер — может), как агент шлюза.
    _SSH_DRIFT_KEY = "ssh_port_drift_seen"

    def ssh_port_drift(self) -> dict:
        """{'listening': int|None, 'conf': int, 'ports', 'drift', 'known'} —
        расхождения нет, если sshd слушает порт из conf или не запущен.
        `known` ложь — порты не прочитаны (служба хоста не ответила): это не
        «sshd не запущен», тик по такому ответу ничего не решает."""
        from awgbot.infra import sshd
        conf = int(settings.get_int("app.network.ssh_port", config.SSH_PORT))
        known = True
        try:
            ports = sshd.listening_ports()
        except sshd.SshdError:
            ports, known = [], False
        listening = conf if conf in ports else (ports[0] if ports else None)
        return {"listening": listening, "conf": conf, "ports": ports,
                "drift": listening is not None and listening != conf, "known": known}

    def ssh_port_drift_notes(self) -> list:
        """Тик: порт sshd ≠ conf → при чужом владельце следовать (conf →
        хук пересобирает таблицу), иначе — предупредить один раз на значение."""
        from awgbot.domain.services import Notification
        from awgbot.infra import nftguard, sshd
        d = self.ssh_port_drift()
        if not d["known"]:
            return []                                     # не узнать — не «расхождения нет»: отметку не снимаем
        if not d["drift"] or not nftguard.enabled():
            # фильтр выключен — никакой порт не заперт, предупреждать не о чем
            if self.db.get_state(self._SSH_DRIFT_KEY):
                self.db.set_state(self._SSH_DRIFT_KEY, "")
            return []
        seen = self.db.get_state(self._SSH_DRIFT_KEY) or ""
        if seen == str(d["listening"]):
            return []
        try:
            owner = sshd.owner()
        except sshd.SshdError as e:
            # владелец решает, следовать или предупреждать: не узнали — скажем следующим тактом, отметку не ставим
            log.warning("firewall: владелец sshd_config не прочитан: %s", e)
            return []
        self.db.set_state(self._SSH_DRIFT_KEY, str(d["listening"]))
        if owner:
            settings.set_value("app.network.ssh_port", int(d["listening"]))
            who = "OMV" if owner.kind == "omv" else "другой процесс"
            return [Notification(config.ADMIN_ID,
                                 f"🛡 Порт SSH на сервере изменился: <code>{d['conf']}</code> → <code>{d['listening']}</code> "
                                 f"(задал {who}). Фильтр переведён на новый порт. Если снаружи стоит "
                                 "файервол провайдера — открой в нём новый порт", critical=False,
                                 kind=ev.evt_firewall_ssh_port_followed)]
        return [Notification(config.ADMIN_ID,
                             f"⚠️ <code>sshd</code> слушает порт <code>{d['listening']}</code>, а фильтр держит "
                             f"<code>{d['conf']}</code> — вход снаружи и из туннеля закрыт. Нажми «🅿️ Изменить порт» → "
                             f"<code>{d['listening']}</code> или верни <code>sshd</code> на <code>{d['conf']}</code>", critical=True,
                             kind=ev.evt_firewall_ssh_port_locked)]

    _SSH_OPEN_KEY = "ssh_open_unresolved_seen"

    def firewall_open_notes(self) -> list:
        """Тик: фильтр включён, в списке только имена, ни одно не резолвится,
        и прежних адресов в файле таблицы нет — таблица открыла SSH снаружи
        всем (запереть админа хуже, чем открыть). Сказать один раз на состав
        имён; адреса появились — отметку снять. Резолв — тот же, что у
        сверки таблицы (кэш), остального файервола не собираем."""
        from awgbot.domain.services import Notification
        from awgbot.infra import nftguard
        raw = list(settings.get("app.firewall.ssh_allow", []) or [])
        bad: list[str] = []
        if raw and nftguard.enabled():
            a = nftguard.ssh_allow(raw)
            if not a["v4"] and not a["v6"]:
                bad = list(a["bad"])
        seen = self.db.get_state(self._SSH_OPEN_KEY) or ""
        if not bad:
            if seen:
                self.db.set_state(self._SSH_OPEN_KEY, "")
            return []
        key = ",".join(sorted(bad))
        if seen == key:
            return []
        self.db.set_state(self._SSH_OPEN_KEY, key)
        log.warning("firewall: ни одно имя списка SSH не резолвится (%s), прежних адресов нет — SSH снаружи открыт всем",
                    ", ".join(bad))
        names = ", ".join(f"<code>{html.escape(n)}</code>" for n in bad[:5]) + (f" [+{len(bad) - 5}]" if len(bad) > 5 else "")
        return [Notification(config.ADMIN_ID,
                             f"⚠️ Фильтр снаружи: доменные имена из списка адресов не резолвятся ({names}), сохранённых "
                             "IP-адресов нет.\nSSH-доступ временно открыт для любых адресов (вход только по ключам). "
                             "Проверь DNS сервера или добавь адрес: ⚙️ Настройки → 🛡 SSH-доступ → «➕ Адрес»",
                             critical=False, kind=ev.evt_firewall_ssh_open_to_all)]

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
