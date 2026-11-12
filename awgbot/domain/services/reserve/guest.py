"""
guest.py — часть пакета reserve (см. __init__): гость
(гостевой режим, `config.GUEST`).

- шифрованные снимки `rep.bin`: тот же крючок коммита базы, что ставит
  отметку пакета у основы, здесь ставит отметку «снимок устарел» — любая
  запись, и счётчики тоже; такт пишет снимок базы под `K` из хранилища гостя
  (ключ в памяти, на диске — только шифротекст);
- состояние основы глазами резерва — из локального канала с ботом резерва
  (`runtime/pairlink/guestctl`): для Т-РГ1, Т-РГ3 и кнопки возврата;
- отказы хостовых сервисов: файервол хоста, SSH-доступ, резолвер админа,
  адреса в туннеле, шлюзы, бэкапы, обновления, переезд профилей — методы из
  HOST_ONLY в гостевом режиме отвечают ServiceError (сторож-тест по списку).
"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import time

from awgbot.common import config
from awgbot.util import timeutil

from ..types import Notification

from ..types import ServiceError
from ..gateway_link.common import log
from awgbot.proto import events as ev

SNAPSHOT_BATCH_SECONDS = 30
GUEST_REFUSED = "На резерве это недоступно — вернётся вместе с пользователями"
DEVICE_CONFIG_LATER = ("📄 Конфигурацию этого устройства покажу, когда сервер вернётся в строй. VPN на нём "
                       "работает, как прежде")

# методы Services, которые действуют на хост и в гостевом режиме отказывают
HOST_ONLY: tuple[str, ...] = (
    "reconcile_ssh_access", "ssh_port_change", "ssh_port_drift_notes", "firewall_open_notes", "firewall_enable", "firewall_disable",
    "firewall_trial_confirm", "firewall_trial_rollback", "firewall_allow_add", "firewall_allow_remove", "retire_legacy_ssh_gate",
    "routing_provision", "routing_update_lists", "check_resource_alerts", "private_dns_decision",
    "gwcfg_doc", "gwlink_lan_feeds_update",
    "make_backup", "backup_set_passphrase", "restore_wait_start",
    "fleet_start", "fleet_run", "fleet_gw_retry", "apply_update", "migration_prepare", "migration_start",
    "migration_finish", "reserve_invite_issue", "reserve_accept_go", "reserve_unpair", "reserve_new_generation",
    "reserve_record_return",
)


def _stream_from(path: str):
    """Наполнитель для rsvzone.write_private_with: содержимое файла кусками по мегабайту —
    прежняя база в `.prev` без её полной копии в памяти гостя."""
    def fill(out) -> None:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                out.write(chunk)
    return fill


class ReserveGuestMixin:
    @property
    def guest(self) -> bool:
        return bool(config.GUEST)

    # ── отказы хостовых сервисов ────────────────────────────────────────────
    def guest_install_refusals(self) -> list[str]:
        """Подменить методы HOST_ONLY отказом; вернуть имена, которых у класса
        нет (сторож-тест ждёт пустой список)."""
        missing = []
        for name in HOST_ONLY:
            if not hasattr(type(self), name):
                missing.append(name)
                continue
            self.__dict__[name] = self._guest_refuser(name)
        return missing

    @staticmethod
    def _guest_refuser(name: str):
        def refuse(*_a, **_k):
            raise ServiceError(GUEST_REFUSED)
        refuse.__name__ = name
        return refuse

    # ── снимки ──────────────────────────────────────────────────────────────
    def guest_snapshot_hook_install(self) -> None:
        self.db.set_commit_hook(self._guest_snapshot_touch)
        self.__dict__["_guest_snap_due"] = time.monotonic()

    def _guest_snapshot_touch(self, kind: str) -> None:
        if self.__dict__.get("_guest_snap_due") is None:   # первая запись после снимка — начало пачки
            self.__dict__["_guest_snap_due"] = time.monotonic()

    def guest_snapshot_due(self) -> bool:
        due = self.__dict__.get("_guest_snap_due")
        return due is not None and time.monotonic() - due >= SNAPSHOT_BATCH_SECONDS

    def guest_snapshot_tick(self, force: bool = False) -> bool:
        """Снимок базы под `K` в `rep.bin`, если отметка старше такта (или force). С журналом
        снимков нет: на диске — журнал данных гостя."""
        if self.guest_jrn_on():
            return False
        if not force and not self.guest_snapshot_due():
            return False
        try:
            blob = self.guest_snapshot_bytes()
        except (OSError, ValueError, sqlite3.Error) as e:
            log.warning("гость: снимок не собрался: %s", e)
            return False
        from awgbot.infra import rsvzone
        try:
            rsvzone.write_private(rsvzone.REP_PATH, blob)
        except OSError as e:
            log.warning("гость: снимок не записан: %s", e)
            return False
        self.__dict__["_guest_snap_due"] = None
        self.__dict__["_guest_snap_at"] = timeutil.now_iso()
        return True

    def guest_snapshot_bytes(self) -> bytes:
        """Шифротекст снимка: вся база гостя (с историей с момента переезда)
        под `K` из хранилища; `pkg_gen` — из отметки процесса открытия."""
        from awgbot.infra import rsvzone
        from awgbot.util.rsvpkg import seal
        k = bytes.fromhex(rsvzone.K_FILE.read_text(encoding="utf-8").strip())
        meta = rsvzone.read_json(rsvzone.RUN_DIR / "pkg.json")
        return seal.snapshot_seal(k, {"pkg_gen": int(meta.get("pkg_gen") or 0), "at": timeutil.now_iso()},
                                  self._guest_db_bytes())

    def _guest_db_bytes(self) -> bytes:
        fd, tmp = tempfile.mkstemp(prefix="rsv-snap-", suffix=".db", dir=str(config.DATA_DIR))
        os.close(fd)
        try:
            src = sqlite3.connect(str(config.DB_PATH))
            try:
                dst = sqlite3.connect(tmp)
                try:
                    src.backup(dst)
                    dst.execute("PRAGMA journal_mode = DELETE")
                    dst.commit()
                finally:
                    dst.close()
            finally:
                src.close()
            with open(tmp, "rb") as f:
                return f.read()
        finally:
            for suffix in ("", "-wal", "-shm", "-journal"):
                try:
                    os.unlink(tmp + suffix)
                except OSError:
                    pass

    def guest_snapshot_at(self) -> str:
        return str(self.__dict__.get("_guest_snap_at") or "")

    # ── состояние от бота резерва ───────────────────────────────────────────
    def guest_state_in(self, body: dict) -> None:
        """`state` из локального канала: имя резерва, с какого момента несёт
        нагрузку, причина, состояние основы, рычаг возврата."""
        data = {k: body.get(k) for k in ("name", "since", "reason", "primary", "return", "self_host", "own_name",
                                          "rf_via", "rf_cidr", "tg_hold")
                if k in body}
        data["at"] = timeutil.now_iso()
        self.__dict__["_guest_state"] = data

    def guest_tg_hold_clear(self) -> None:
        """Слово `tg_retake` бота резерва: запрет вебхука по пульту основы снят им самим (основа
        отдала Telegram) — не ждать следующего `state`."""
        data = self.__dict__.get("_guest_state")
        if isinstance(data, dict):
            data.pop("tg_hold", None)

    def guest_state(self) -> dict:
        data = dict(self.__dict__.get("_guest_state") or {})
        if not data.get("own_name"):
            data["own_name"] = str(config.SERVER_NAME or "")
        return data

    def guest_devices_online(self) -> int:
        try:
            return len(self.online_devices())
        except Exception:                                     # noqa: BLE001
            return 0

    def guest_screen_data(self) -> dict:
        d = self.guest_state()
        d["online"] = self.guest_devices_online()
        d["snapshot_at"] = self.guest_snapshot_at()
        d["quorum"] = self.reserve_quorum_count() if hasattr(self, "reserve_quorum_count") else {}   # Т-К1 о боте здесь
        d["quorum_phase"] = self.reserve_quorum_guest_phase() if hasattr(self, "reserve_quorum_guest_phase") else ""
        # запись и адрес основы — из её же настроек (гость — бот основы): Т-Р11 называет, куда вернётся запись
        try:
            d["record"] = self.reserve_dns_name()
            d["own_ip"] = self.reserve_own_ip() if d["record"] else ""
        except Exception:                                     # noqa: BLE001
            d["record"], d["own_ip"] = "", ""
        return d

    # ── сторона бота резерва: что сказать гостю ─────────────────────────────
    def reserve_guest_state_view(self) -> dict:
        """Состояние основы глазами резерва — гостю по локальному каналу:
        имя резерва и его адрес, с какого момента и почему несу нагрузку,
        основа жива или нет, рычаг возврата."""
        from ..selfhost import own_host
        from .away import return_mode
        inn = self.rsv_get("rsv_in")
        seen = self.reserve_peer_seen()
        ps = self.reserve_peer_state()
        primary = {"status": "dead" if seen == "down" else ("alive" if seen == "ok" else "suspect"),
                   "since": self.reserve_down_since() if seen == "down" else "",
                   "healthy": bool(ps.get("healthy")), "can_return": bool(ps.get("can_return"))}
        rf = self.reserve_rf_via_view() if hasattr(self, "reserve_rf_via_view") else {}
        return {"name": str(config.SERVER_NAME or ""), "self_host": own_host(),
                "since": str(inn.get("since") or ""), "reason": str(inn.get("why") or inn.get("reason") or "dead"),
                "primary": primary, "return": return_mode(),
                "own_name": self.reserve_peer_name(), "rf_via": bool(rf.get("rf_via")), "rf_cidr": str(rf.get("rf_cidr") or ""),
                "tg_hold": self.reserve_pult_hold_why(inn)}    # Telegram у основы (пульт) — вебхук не ставить

    def reserve_guest_webhook_in(self, body: dict) -> list[tuple]:
        """Слово гостя о надзоре вебхука: застой доставки — Т-РУ19 админу резерва
        (один раз на расхождение), восстановление — 🟢; «не здесь» — отметка `webhook_foreign`
        (гостю вебхук не ставить, inbound_tgwait), «снова мой» — снята."""
        from awgbot.domain.notices import reserve as rn
        from awgbot.infra import rsvzone
        cur = self.rsv_get("rsv_in")
        if body.get("ours"):
            back = str(cur.get("pult_back") or "")
            if back and back != str(cur.get("pult_retaken") or ""):
                self.rsv_update("rsv_in", pult_retaken=back)  # повторная постановка после пульта подтверждена
            if cur.get("webhook_foreign"):
                self.rsv_update("rsv_in", webhook_foreign=False)
                log.info("резерв: вебхук бота «%s» снова у гостя", self.reserve_peer_name())
            return []
        if body.get("foreign"):
            if cur.get("webhook_foreign"):
                return []                                     # гость повторяет на каждом надзоре — сказано
            pult = str(self.reserve_peer_state().get("tg_pult") or "")
            if pult and str(cur.get("pult_back") or "") == pult:
                return []                                     # основа отдала Telegram после пульта — вебхук гость ставит снова
            self.rsv_update("rsv_in", webhook_foreign=True)
            if self.reserve_pult_hold_why(cur):
                return []                                     # пульт у основы — о нём админу уже сказано (pult/peer)
            name = self.reserve_peer_name()
            log.warning("резерв: вебхук бота «%s» не у гостя — Telegram у основы, гость решений не пишет", name)
            return [("notify", [Notification(tg_id=int(config.ADMIN_ID), force_sound=True,
                                             text=rn.webhook_foreign_reserve(name),
                                             kind=ev.evt_channel_foreign_owner)])]
        stalled = bool(body.get("stalled"))
        if stalled == bool(cur.get("webhook_stalled")):
            return []
        self.rsv_update("rsv_in", webhook_stalled=stalled)
        name = self.reserve_peer_name()
        if stalled:
            try:
                port = int(rsvzone.read_json(rsvzone.WEBHOOK_FILE).get("port") or 0)
            except Exception:                                 # noqa: BLE001
                port = 0
            text = rn.webhook_stalled_reserve(name, str(body.get("since") or ""), str(body.get("error") or ""), port)
        else:
            text = rn.webhook_restored_reserve(name)
        kind = ev.evt_channel_webhook_stalled if stalled else ev.evt_channel_webhook_restored
        return [("notify", [Notification(tg_id=int(config.ADMIN_ID), text=text, silent=True, kind=kind)])]

    def guest_webhook_foreign(self) -> None:
        """Гость: вебхук указывает не сюда (основа забрала Telegram) — решений больше не пишу:
        ограждение базы (держатель без права записи, эпоха та же, как у кворума) — задания
        решений выходят, правки отказывают; свои неподтверждённые события основе досылаются.
        Правило лидера кворума ограждение не снимает, пока отметка стоит (quorum/fence)."""
        from awgbot.util.rsvjrn import schema_too_old
        first = not self.__dict__.get("_guest_hook_foreign")
        self.__dict__["_guest_hook_foreign"] = True
        if first:
            self._guest_hook_mark_write()
        try:
            got = self.db.jrn_fence(why="вебхук не здесь — Telegram у основы")
        except Exception as e:                                # noqa: BLE001
            if not schema_too_old(e):
                raise
            got = None
        if first or got is not None:
            log.warning("гость: вебхук не здесь — решений больше не пишу%s", " (ограждение базы)" if got else "")

    def guest_webhook_ours(self) -> bool:
        """Гость: адрес вебхука снова мой (прошлое «не здесь» не подтвердилось) — решения снова здесь,
        отметка в хранилище снята. True — отметка была (боту резерва — слово «снова мой»)."""
        if not self.__dict__.pop("_guest_hook_foreign", None):
            return False
        from awgbot.infra import rsvzone
        try:
            rsvzone.HOOK_FOREIGN_FILE.unlink(missing_ok=True)
        except OSError as e:
            log.warning("гость: отметка «вебхук не здесь» не снята: %s", e)
        try:
            got = self.db.jrn_unfence(why="вебхук снова здесь")
        except Exception:                                     # noqa: BLE001
            got = None
        log.warning("гость: вебхук снова здесь — решения снова пишу%s", "" if got is None else " (ограждение снято)")
        return True

    def _guest_hook_mark_write(self) -> None:
        """Отметка «вебхук не здесь» — в хранилище гостя (tmpfs зоны): переживает рестарт юнита,
        снимается вместе с хранилищем на возврате; в памяти она жила бы до первого рестарта."""
        from awgbot.infra import rsvzone
        try:
            rsvzone.write_private(rsvzone.HOOK_FOREIGN_FILE, timeutil.now_iso())
        except OSError as e:
            log.warning("гость: отметка «вебхук не здесь» не записана в хранилище: %s", e)

    def guest_hook_foreign_load(self) -> bool:
        """На старте гостя: отметка «вебхук не здесь» прошлого запуска — снова в силе (ограждение
        решений и запрет вебхука без явного слова бота резерва)."""
        from awgbot.infra import rsvzone
        if not rsvzone.HOOK_FOREIGN_FILE.exists():
            return False
        self.__dict__["_guest_hook_foreign"] = True
        log.warning("гость: с прошлого запуска вебхук не здесь (Telegram у основы) — решений не пишу, "
                    "вебхук без явного слова бота резерва не ставлю")
        return True

    def guest_hook_foreign(self) -> bool:
        return bool(self.__dict__.get("_guest_hook_foreign"))

    def guest_hook_set_mark(self) -> None:
        """Вебхук поставлен — отметка в хранилище гостя (tmpfs зоны, уходит с ним на возврате).
        Перезапуск гостя с отметкой перед новой постановкой спрашивает Telegram, где вебхук сейчас
        (`guest_hook_was_set`): основа могла забрать бота, пока линка с ней нет и бот резерва о том
        не знает. Не записалась — следующий старт ставит не спрашивая, как первый."""
        from awgbot.infra import rsvzone
        try:
            rsvzone.write_private(rsvzone.HOOK_SET_FILE, timeutil.now_iso())
        except OSError as e:
            log.warning("гость: отметка «вебхук ставил» не записана в хранилище: %s", e)

    def guest_hook_was_set(self) -> bool:
        """Вебхук в этом переезде уже ставился (прошлым запуском гостя)."""
        from awgbot.infra import rsvzone
        return rsvzone.HOOK_SET_FILE.exists()

    def guest_hook_watch_fast(self) -> bool:
        """Надзору вебхука — частый такт: право записи у гостя по решению о переезде, большинства
        «да» под эпохой ещё не было — о том, что основа забрала бота, кроме Telegram сказать некому."""
        fn = getattr(self, "_quorum_guest_unarmed", None)
        return bool(fn and fn())

    def guest_tg_may_take(self, go: bool, foreign_ack: bool = False) -> bool:
        """Ставить ли вебхук сейчас. Главное правило — слово бота резерва по локальному каналу
        (`tg{go}`): пользователи ещё у него, основа Telegram не забирала. Отметка «вебхук не
        здесь» (Telegram у основы) — подстраховка: при ней обычного слова мало, нужно явное —
        бот резерва знает об отметке (`tg{go, foreign}`) и всё же отдаёт Telegram сюда.
        С журналом — ещё и только держателем (guest_can_take_tg)."""
        why = ""
        if not go:
            why = "жду слова бота резерва"
        elif self.guest_hook_foreign() and not foreign_ack:
            why = "вебхук был не здесь — без явного слова бота резерва не ставлю"
        if why:
            if self.__dict__.get("_guest_tg_wait_why") != why:
                self.__dict__["_guest_tg_wait_why"] = why
                log.info("гость: вебхук пока не ставлю — %s", why)
            return False
        self.__dict__.pop("_guest_tg_wait_why", None)
        # отметка «вебхук не здесь» сама ограждает базу (держатель без права записи), а снимает ограждение
        # только вебхук, снова поставленный здесь: по явному слову ограждённому этой отметкой ставить можно
        return self.guest_can_take_tg(fenced_ok=bool(foreign_ack and self.guest_hook_foreign()))

    GUEST_BLOCKS_RESEND_S = 120

    def guest_blocks_to_send(self) -> list[str] | None:
        """Адреса заблокированных устройств — основе (её оставшимся сессиям, пока она следует):
        при изменении и раз в GUEST_BLOCKS_RESEND_S (сессия пары могла потерять прошлое);
        None — слать нечего. С журналом не шлются: блокировки едут основе событиями."""
        import time
        if self.guest_jrn_on():
            return None
        addrs = sorted({str(d.address) for d in self.db.list_all_devices() if getattr(d, "block_reason", 0) and d.address})
        sent = self.__dict__.get("_guest_blocks_sent")
        if sent is not None and sent[0] == addrs and time.monotonic() - sent[1] < self.GUEST_BLOCKS_RESEND_S:
            return None
        return addrs

    def guest_blocks_sent(self, addrs: list[str]) -> None:
        import time
        self.__dict__["_guest_blocks_sent"] = (list(addrs), time.monotonic())

    def guest_apply_blocks(self, addrs: list[str]) -> None:
        """Блокировки основы (её живые сессии): DROP в зоне тем же механизмом."""
        from awgbot.infra import awg
        mine = {str(d.address) for d in self.db.list_all_devices() if getattr(d, "block_reason", 0)}
        for a in addrs:
            if a not in mine:
                try:
                    awg.block_ip(str(a))
                except Exception as e:                        # noqa: BLE001
                    log.info("гость: блокировка %s не наложена: %s", a, e)

    def guest_adopt_snapshot(self) -> bool:
        """На старте: `rep.bin` новее базы хранилища (реплика при передаче
        бота или снимок до перезагрузки резерва) — база из него."""
        from awgbot.infra import rsvzone
        from awgbot.util.rsvpkg import seal
        if self.guest_jrn_on():
            return False                                      # база собрана процессом открытия по журналу
        try:
            blob = rsvzone.REP_PATH.read_bytes()
            k = bytes.fromhex(rsvzone.K_FILE.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return False
        try:
            snap, snap_db = seal.snapshot_open(k, blob)
        except seal.PackageError as e:
            log.warning("гость: rep.bin не открылся: %s", e)
            return False
        del blob
        meta = rsvzone.read_json(rsvzone.RUN_DIR / "pkg.json")
        if str(snap.get("at") or "") <= str(meta.get("db_at") or ""):
            return False
        # живая база в хранилище новее снимка (перезапуск гостя юнитом, не возврат) — снимок
        # откатил бы правки последних секунд; сравнение по времени записи файла базы
        try:
            from datetime import datetime, timezone
            db_mtime = datetime.fromtimestamp(os.path.getmtime(str(config.DB_PATH)), tz=timezone.utc)
            snap_at = timeutil.parse_iso(str(snap.get("at") or ""))
            older = snap_at < db_mtime
        except (OSError, ValueError, TypeError):
            older = False
        if older and str(meta.get("db_at") or ""):
            log.info("гость: rep.bin от %s старее живой базы — не подхватываю", snap.get("at"))
            return False
        if not snap_db.size:
            return False
        path = str(config.DB_PATH)
        try:
            rsvzone.write_private_with(rsvzone.RUN_DIR / "data" / "bot.db.prev", _stream_from(path))
            # база снимка — потоком прямо в файл: ни hex, ни полной копии в памяти гостя
            rsvzone.write_private_with(rsvzone.RUN_DIR / "data" / "bot.db", snap_db.write_to)
            for suffix in ("-wal", "-shm"):
                try:
                    os.unlink(path + suffix)
                except OSError:
                    pass
            meta["db_at"] = str(snap.get("at") or "")
            rsvzone.write_private(rsvzone.RUN_DIR / "pkg.json", json.dumps(meta))
        except (OSError, seal.PackageError) as e:
            log.warning("гость: база из rep.bin не подменена: %s", e)
            return False
        log.info("гость: база взята из снимка rep.bin от %s", snap.get("at"))
        return True

    def guest_can_return(self) -> bool:
        """«↩️ Вернуть пользователей» — когда основа сама сказала резерву, что здорова
        и ждёт кнопки (рычаг «по кнопке»): признак идёт в `st` и дальше гостю."""
        d = self.guest_state()
        return bool((d.get("primary") or {}).get("can_return"))
