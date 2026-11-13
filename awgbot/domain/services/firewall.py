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

    # ── модуль файервола агента ──────────────────────────────────────────────
    # Таблицу, пробу и её запись ведёт модуль агента; здесь — прежние имена,
    # прежние тексты и прежние исключения: отказ службы хоста модуль отдаёт кодом
    # с её операцией, а прежний слой говорил словами «что не вышло: почему»
    # (`GuardError`). Действие из чата — от имени администратора: модуль ставит его
    # сразу, без пробы.

    def _fw_module(self):
        """Модуль файервола; гостевой экземпляр файерволом хоста не управляет —
        прежний отказ гостя (`GuardError`), раньше обращения к службе хоста."""
        from awgbot.infra import nftguard
        from awgbot.infra.nftguard.apply import GUEST_REFUSED
        fw = None if config.GUEST else self.agent.firewall
        if fw is None:
            raise nftguard.GuardError(GUEST_REFUSED)
        return fw

    @contextlib.contextmanager
    def _fw_words(self, chat: bool = False):
        """Отказ службы хоста внутри — `GuardError` прежними словами; `chat` — от
        имени администратора в чате. В ответе — что отвечала служба хоста."""
        from awgbot.domain.services import agentports_firewall as fwports
        from awgbot.domain.services import agentwire
        from awgbot.proto.errors import ApiError
        with fwports.watch() as calls, agentwire.acting(f"telegram:{config.ADMIN_ID}" if chat else None):
            try:
                yield calls
            except ApiError as e:
                if fwports.is_refusal(e):
                    raise fwports.guard_error(e) from None
                raise

    def _fw_sync(self) -> str:
        """Сверка таблицы модулем: 'ok' | 'applied' | 'nat'; отказ — `GuardError`."""
        fw = self._fw_module()
        with self._fw_words():
            return str(fw.sync())

    def firewall_allow_add(self, raw: str) -> list[str]:
        """Добавить адреса в вайтлист SSH. Добавление запереть не может —
        применяем без таймера отката."""
        from awgbot.infra import nftguard
        from awgbot.domain.services import agentports_firewall as fwports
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
        fw = self._fw_module()
        with self._fw_words(chat=True) as calls:
            added = fw.allow_add(entries)
        if added.refused is not None:
            # как сверка: отказ — строкой в журнал, таблицу вернёт следующая
            r = added.refused
            log.warning("firewall: %s", fwports.words(r.op, r.code, r.why, r.detail))
        elif fwports.changed(calls):
            log.info("firewall: таблица awg_bot_guard — %s", "applied")
        self._channel_touch()                              # ADMIN_IPS — шлюзам сразу
        return list(settings.get("app.firewall.ssh_allow", []) or [])

    def firewall_allow_remove(self, entry: str) -> list[str]:
        """Убрать адрес — сразу, без таймера: из чата любое действие
        отменяется здесь же, а чат от SSH не зависит. Последний адрес при
        включённом фильтре — отказ: пустой список открывает SSH снаружи всем
        (как и включение без адресов, которого нет)."""
        from awgbot.agent.firewall.model import ABSENT
        from awgbot.infra import nftguard
        from awgbot.proto.errors import ApiError
        cur = [v for v in (settings.get("app.firewall.ssh_allow", []) or []) if v != entry]
        if not cur and nftguard.enabled():
            raise ServiceError("это последний адрес: без адресов фильтр открывает SSH наружу всем. "
                               "Сначала выключи «✅ Фильтр снаружи»")
        fw = self._fw_module()
        try:
            with self._fw_words(chat=True):
                fw.allow_remove([entry])
        except ApiError as e:
            if (e.data or {}).get("why") != ABSENT:
                raise
            if nftguard.enabled():                       # такого адреса нет — таблица по настройкам, как была
                self._firewall_apply()
        self._channel_touch()                              # ADMIN_IPS — шлюзам сразу
        return cur

    def _firewall_apply(self) -> None:
        """Таблица по текущим настройкам — принятая (ставит модуль, закрепляет служба
        хоста). Проба со сроком — не здесь: её начинает команда терминала."""
        from awgbot.agent.firewall import _put
        fw = self._fw_module()
        with self._fw_words():
            _put.put_or_refuse(fw, fw.spec().host)

    def firewall_enable(self) -> None:
        """Включить фильтр — сразу, без пробы со сроком (она у команды
        терминала, где кроме терминала другого пути нет; из чата фильтр
        выключается той же кнопкой). Без адресов не включаем: такой фильтр
        открывает SSH всем и не фильтрует ничего — кнопки в разделе тоже нет."""
        from awgbot.infra import nftguard
        if not (settings.get("app.firewall.ssh_allow", []) or []):
            raise ServiceError("сначала добавь хотя бы один адрес для входа снаружи")
        try:
            fw = self._fw_module()
            with self._fw_words(chat=True):
                fw.enable()
        except nftguard.GuardError as e:
            raise ServiceError(str(e))
        self._smb_tunnel_follow()

    def firewall_trial_confirm(self, trial_id: int = 0) -> dict:
        """«✅ Подтвердить» под сообщением проверки входа — то же, что
        `awg-bot firewall confirm`: настройки записаны, таблица принята. Ответ — как у
        `firewall_trial_rollback`: `text` — итог, `toast`, `loud` — итог ещё не сообщался.
        Кнопка без номера проверки (сообщение прежнего выпуска) или с номером не идущей
        проверки ничего не подтверждает: чужая кнопка идущую проверку не трогает."""
        from awgbot.agent.firewall.model import TRIAL_GONE
        from awgbot.domain import fwtrial
        from awgbot.domain.notices import firewall as notes
        from awgbot.infra import nftguard
        from awgbot.proto.errors import ApiError
        fw = self._fw_module()

        def not_mine() -> dict:
            done = fw.store.last() if trial_id else None
            mine = done if done is not None and int(done.get("id") or 0) == int(trial_id) else None
            return {"confirmed": False, "loud": False, "toast": notes.confirm_toast(fwtrial.NONE),
                    "text": notes.trial_outcome(str(mine.get("outcome") or fwtrial.NONE), mine) if mine else ""}

        cur = fw.store.trial()
        if not trial_id or cur is None or int(cur.get("id") or 0) != int(trial_id):
            return not_mine()
        try:
            with self._own_settings_change(), self._fw_words(chat=True):
                # номер — и в само подтверждение: проверка могла смениться, пока ждали замок
                end = fw.confirm(int(trial_id))
        except nftguard.GuardError as e:
            raise ServiceError(str(e))               # проверка идёт дальше: подтверждение можно повторить
        except ApiError as e:
            if (e.data or {}).get("why") == TRIAL_GONE:
                return not_mine()
            raise
        if end.outcome == fwtrial.CONFIRMED:
            self._smb_tunnel_follow()
        # итог — в ответе этой кнопки: модуль закрыл его сообщённым, такт его не повторит
        return {"confirmed": end.outcome == fwtrial.CONFIRMED, "loud": True, "toast": notes.confirm_toast(end.outcome),
                "text": notes.trial_outcome(end.outcome, fwtrial.record(fw, end))}

    def firewall_trial_rollback(self, trial_id: int = 0) -> dict:
        """«↩️ Откатить сейчас» под сообщением проверки входа. В ответе: `rolled` —
        проверка шла и сейчас откатана; `text` — её итог; `toast` — всплывашка;
        `loud` — итог ещё не сообщался (проверка кончилась этим нажатием: откатом
        или тем, что срок её уже вышел, а такт об этом ещё не сказал) — ему место
        в новом сообщении со звуком. Проверка с этим номером кончилась раньше —
        `text` — её настоящий итог, и ничего не откатывается: принятый фильтр
        остаётся. Номера нет (кнопка под сообщением прежнего выпуска) — ничего не
        откатывается и текста нет: чужая кнопка идущую проверку не трогает."""
        from awgbot.agent.firewall.model import TRIAL_GONE
        from awgbot.domain import fwtrial
        from awgbot.domain.notices import firewall as notes
        from awgbot.proto.errors import ApiError
        if not trial_id:
            return {"rolled": False, "loud": False, "toast": notes.rollback_toast(fwtrial.NONE), "text": ""}
        fw = self._fw_module()
        try:
            with self._fw_words(chat=True):
                rb = fw.rollback(int(trial_id))
        except ApiError as e:
            if (e.data or {}).get("why") != TRIAL_GONE:
                raise
            return {"rolled": False, "loud": False, "toast": notes.rollback_toast(fwtrial.NONE),
                    "text": notes.trial_outcome(fwtrial.NONE, {})}
        return {"rolled": rb.end.outcome == fwtrial.ROLLED, "loud": bool(rb.fresh),
                "toast": notes.rollback_toast(rb.end.outcome),
                "text": notes.trial_outcome(rb.end.outcome, fwtrial.record(fw, rb.end))}

    def firewall_trial_tick(self) -> dict | None:
        """Такт: итог проверки входа, ещё не сообщённый в чат, — проверка кончилась
        без участия человека (срок вышел, её сняла другая постановка таблицы) или её
        сняло выключение фильтра из чата. Итог — событием в очередь (со звуком: правка
        сообщения в Telegram беззвучна); в ответе — `msg`, номер сообщения о её начале
        (его пора убрать); иначе None. Сказанным итог отмечает доставка события
        (`firewall.trial_told`): не дошёл — такт отдаёт его снова, а склейка по номеру
        проверки второго события не даёт. Итог выключения фильтра держит память
        процесса: выпущен — из неё уходит. Итогов несколько — по одному за такт."""
        from awgbot.domain import fwtrial
        from awgbot.domain.services import agentports_firewall as fwports
        if config.GUEST:
            return None                              # файервол хоста — не дело гостевого экземпляра
        off = self.__dict__.get("_fw_off_outcomes")
        if off:
            # проверку сняло выключение фильтра из чата; по одному за такт
            outcome = off[0]
            self.agent.events.emit(ev.evt_firewall_rolled_back, "cancelled", outcome["fields"])
            self._fw_off_told(outcome)
            return {"msg": outcome["msg"]}
        fw = self._fw_module()
        with fwports.watch() as calls:
            ends = fw.tick()
        got = fwports.refused(calls)
        if got is not None:
            log.warning("firewall: исход проверки входа не узнан: %s",
                        fwports.words(got.op, got.code, got.why, got.detail))
        if not ends:
            return None
        end = ends[0]
        rec = fwtrial.record(fw, end)
        if end.outcome == fwtrial.CONFIRMED:
            # подтверждение начато, и настройки уже его (процесс упал до постановки) — итог «подтверждено»
            self.agent.events.emit(ev.evt_firewall_change_confirmed, "", _confirmed_fields(rec))
        else:
            variant = {fwtrial.EXPIRED: "expired", fwtrial.ROLLED: "cancelled"}.get(end.outcome, "cut")
            self.agent.events.emit(ev.evt_firewall_rolled_back, variant, _rolled_fields(rec))
        return {"msg": int(rec.get("msg") or 0)}

    def firewall_trial_due(self):
        """Когда будить такт пробы: срок идущей пробы и ещё немного (дата с поясом);
        пробы нет или это гостевой экземпляр — None."""
        if config.GUEST:
            return None
        fw = self.agent.firewall
        if fw is None:
            return None
        due = fw.due()
        return None if due is None else fw.clock.parse(due)

    def firewall_disable(self) -> list[str]:
        """Снять фильтр. NAT пользователей таблица держит дальше: «выключить
        файервол» не обещает «оставить пользователей без интернета»."""
        from awgbot.domain import fwtrial
        from awgbot.domain.services import agentports_firewall as fwports
        fw = self._fw_module()
        # шла проверка входа — она снята: выключают то, что пробовали
        with self._fw_words(chat=True):
            off = fw.disable()
        if off.trial is not None:
            # её сообщение в чате уберёт ближайший такт, он же выпустит итог; выпущенный уходит из памяти
            rec = fwtrial.record(fw, off.trial)
            # после выключения вход открыт со всех адресов, каким бы ни был прежний список
            outcome: dict = {"fields": _rolled_fields({**rec, "was": None, "now": None}),
                             "msg": int(rec.get("msg") or 0)}
            self.__dict__.setdefault("_fw_off_outcomes", []).append(outcome)
        r = off.refused
        if r is not None:
            done = [f"NAT-only форма не применена: {fwports.words(r.op, r.code, r.why, r.detail)}"]
        else:
            done = ["фильтр снят, выход пользователей в интернет (NAT) оставлен"]
        self._smb_tunnel_follow()
        return done

    def _fw_off_told(self, outcome: dict) -> None:
        """Итог проверки, снятой выключением фильтра, выпущен — такт его больше не отдаёт."""
        queue = self.__dict__.get("_fw_off_outcomes") or []
        self.__dict__["_fw_off_outcomes"] = [o for o in queue if o is not outcome]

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


def _rolled_fields(rec: dict) -> dict:
    """Поля итога «изменения не применены» из записи проверки: номер, к чему вернулись
    (`now` — факт на конец проверки, иначе прежний список; пусто — доступ со всех адресов),
    откуда пришла отмена."""
    fields: dict = {"trial": int(rec.get("id") or 0)}
    back = rec["now"] if "now" in rec else rec.get("was")
    if back:
        fields["returned"] = [str(a) for a in back]
    channel = (rec.get("ended_by") or {}).get("channel")
    if channel:
        fields["ended_by"] = str(channel)
    return fields


def _confirmed_fields(rec: dict) -> dict:
    """Поля итога «изменения подтверждены»: номер, кто начал, новый список и прежний
    (`was` нет — фильтр включался впервые)."""
    by = rec.get("by") or {}
    fields: dict = {"trial": int(rec.get("id") or 0), "allow": [str(a) for a in rec.get("allow") or []]}
    if rec.get("was") is not None:
        fields["was"] = [str(a) for a in rec["was"]]
    if by.get("channel"):
        fields["by_channel"] = str(by["channel"])
    if by.get("user"):
        fields["by_user"] = str(by["user"])
    return fields
