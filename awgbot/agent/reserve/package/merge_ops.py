"""
merge_ops.py — часть пакета reserve (см. __init__): слияние реплики при возврате
пользователей — выделено из outbound (автомат там, здесь — работа с базами).

`_return_merge`: реплика под K → `rep-<gen>.db`, база слияния `base-<gen>.db`
(финальная реплика передачи или снимок пакета; нет — копия живой базы и
слияние без удалений), трёхстороннее слияние операцией модуля копий
(`backups.merge_return`, портом `_merge_port`), пиры клона и блокировки по
итогу, учёт трафика через резерв, отчёт Т-РУ5б. Меню чатов гостя (поле `ui` снимка) —
хранилищу бота основы файлом приёма (`_return_ui`): прежде таблица меню бралась у реплики
целиком тем же слиянием.

Отказ слияния с причиной договора хранится кодом и данными (`_merge_refusal`),
слова по нему строит текст уведомления; прочий отказ — словами исключения, как
прежде.
"""
from __future__ import annotations

import contextlib
import html
import json
import os

from awgbot.common import config, uihand

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import ORPHANS, PEER_FORMER, UNRULED, LostRow, MergeMark
from awgbot.agent.kernel.transit import ServiceError
from awgbot.proto.errors import ApiError
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
seal: Any = None                                    # awgbot.util.rsvpkg.seal
Database: Any = None                                # awgbot.infra.db.Database — в момент вызова
awg: Any = None                                     # awgbot.infra.awg — в момент вызова
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
ReserveMergeOpsMixin: Any = None                    # прежний класс-примесь: собирает прежний путь


MERGED_KEY = "rsv_merged_gen"      # server_state: поколение пакета, чья реплика уже слита (той же транзакцией)
_REFUSALS = (PEER_FORMER, UNRULED, ORPHANS)              # отказы слияния договора: хранятся кодом и данными


def _e(s) -> str:
    return html.escape(str(s or ""), quote=False)


class ReplicaMerged(Exception):
    """Реплика этого эпизода (поколения пакета) уже слита — второй раз не сливать."""


def _return_merge(self, blob: bytes, gen: int) -> dict:
    snap, snap_db = seal.snapshot_open(self.reserve_k(), blob)
    if not snap_db.size:
        raise ServiceError("реплика не того вида")
    base_dir = os.path.join(str(config.DATA_DIR), "reserve", "out")
    snap_gen = int(snap.get("pkg_gen") or 0)             # поколение пакета, с которого стартовал гость
    # признак «эпизод слит» — поколение пакета, а не отпечаток шифротекста: повторный back_req
    # после COMMIT отдаёт rep.bin с диска под другим nonce — отпечаток другой, слияние шло бы дважды
    episode = snap_gen or int(gen or 0)
    if episode and str(self.db.get_state(MERGED_KEY) or "") == str(episode):
        self._return_ui(snap)                             # слияние легло, а приём меню мог не успеть до краха
        raise ReplicaMerged(episode)
    if snap_gen and (not gen or not os.path.exists(os.path.join(base_dir, f"base-{gen}.db"))):
        gen = snap_gen
    base = os.path.join(base_dir, f"base-{gen}.db")
    no_base = not os.path.exists(base)
    if no_base:
        # снимка нет (основа восстановлена из копии, снимки в неё не входят): база слияния —
        # копия живой базы, удалённое на резерве не выводится, строки реплики — главнее
        log.warning("резерв: снимка base-%s.db нет — слияние без удалений по копии живой базы", gen)
        os.makedirs(base_dir, mode=0o700, exist_ok=True)
        base = os.path.join(base_dir, f"base-{gen}.fallback.db")
        self._copy_db(self._db_path(), base)
    rep = os.path.join(base_dir, f"rep-{gen}.db")
    with contextlib.suppress(FileNotFoundError):
        os.unlink(rep)                                    # остаток прерванного слияния — свой файл заново
    fd = os.open(rep, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)   # права с рождения, без окна по umask
    with os.fdopen(fd, "wb") as f:
        snap_db.write_to(f)                               # потоком: база реплики целиком в памяти не лежит
    try:
        removed = [] if no_base else self._pubkeys_removed(base, rep)
        before = self._merge_watch_snapshot(base)
        # задания решений придержаны вызывающим (шаг merge возврата): слияние пишет живую базу на месте
        rpt = self._merge_port().merge_return(self._db_path(), base, rep, no_base,
                                              MergeMark(MERGED_KEY, str(episode)) if episode else None)
        self._return_ui(snap)
        warnings = self._merge_watch_lines(before)
        if no_base:
            warnings.insert(0, "снимка для слияния не было — удалённое на резерве не выводилось")
        # пиры — до сверки: устройства с резерва должны попасть в конфиг раньше,
        # чем сверка посчитает их пропавшими
        added = 0
        conf_pubs: dict[str, set] = {}                   # пиры по каждому интерфейсу: двойники живут на втором
        for d in self.db.list_all_devices():
            if not d.public_key or getattr(d, "is_gateway", 0):
                continue
            iface = awg.iface_of(d.iface)
            if iface not in conf_pubs:
                try:
                    conf_pubs[iface] = {p["public_key"] for p in awg.show_dump(iface)}
                except Exception as e:                    # noqa: BLE001 — интерфейса нет (окно переезда закрыто)
                    log.info("резерв: пиры %s не прочитаны: %s", iface, e)
                    conf_pubs[iface] = set()
            if d.public_key not in conf_pubs[iface]:
                try:
                    awg.add_peer(d.public_key, d.preshared_key or "", d.address, awg.iface_of(d.iface))
                    added += 1
                except Exception as e:                    # noqa: BLE001
                    log.warning("резерв: пир %s не добавлен: %s", d.name, e)
        for pub in removed:
            try:
                awg.remove_peer(pub)
            except Exception as e:                        # noqa: BLE001
                log.warning("резерв: пир снят с ошибкой: %s", e)
        try:
            self.reconcile_blocks(True)
        except Exception as e:                            # noqa: BLE001
            log.warning("резерв: блокировки после слияния: %s", e)
        self._return_traffic(base, rep)
        report = {"clients": int(rpt.inserted.get("clients", 0)), "devices": int(rpt.inserted.get("devices", 0)),
                  "extensions": int(rpt.updated.get("client_subscription", 0)),
                  "blocks": int(rpt.appended.get("client_block_histories", 0)),   # записи журнала блокировок с резерва
                  "peers_added": added, "peers_removed": len(removed),
                  "lost": [self._lost_line(x) for x in rpt.lost[:5]] + warnings[:5]}
        log.info("резерв: слияние: %s", json.dumps(report, ensure_ascii=False))
        return report
    finally:
        for p in (rep, base if no_base else ""):
            try:
                if p:
                    os.unlink(p)
            except OSError:
                pass


def _return_ui(self, snap: dict) -> None:
    """Меню и служебные сообщения чатов гостя — хранилищу бота основы файлом приёма с
    областью `menus`: меню всех чатов — ровно гостевые, история меню и снимки списков основы
    остаются (прежде слияние брало у реплики таблицу меню целиком, а ключи истории и
    снимков в реплику не ехали). Поля нет (снимок гостя без хранилища бота) — меню основы
    не трогаются, как не трогалось слияние без таблицы меню в реплике. Повтор безвреден:
    тот же приём даёт то же меню."""
    ui = snap.get("ui")
    if not isinstance(ui, dict):
        return
    try:
        uihand.hand_over(self._db_path(), uihand.menus_only(ui), uihand.MENUS)
    except (OSError, ValueError) as e:
        log.warning("резерв: меню чатов с резерва не переданы хранилищу бота: %s", e)


def _merge_port(self) -> backups_api.Api:
    """Модуль копий агента — исполнитель слияния возврата; берётся в момент вызова."""
    return self.agent.backups


def _merge_refusal(e: BaseException) -> tuple[Any, BaseException]:
    """Что хранить об отказе слияния и что писать в журнал. Отказ договора — код и
    данные словарём (слова по коду — у текста уведомления), в журнал — исходный отказ
    тела с его словами. Прочий — первые 200 знаков слов исключения, как прежде; пусто —
    имя класса: иначе первый же срыв совпал бы с «прежней ошибкой» (пустой) и ушёл тихо."""
    if isinstance(e, ApiError) and e.name == "failed" and e.data.get("why") in _REFUSALS:
        return dict(e.data), (e.__cause__ or e)
    return (str(e)[:200] or type(e).__name__), e


def _merged_clear(self) -> None:
    """Сброс отметки слитого эпизода в конце возврата — своей записью, после смены
    состояния возврата (её одной транзакцией с ней не свести: та меняет эпоху журнала
    и готовит хвост). Обрыв между ними безвреден: к этому моменту ключ пары новый,
    резерв прежний пакет снял, а новый отмечен к сборке, и поколение пакета строго
    растёт — гость следующего переезда стартует с пакета старшего поколения, эпизод
    следующего возврата больше оставшейся отметки, и его реплика сливается как обычно."""
    self.db.set_state(MERGED_KEY, "")


def _copy_db(src: str, dst: str) -> None:
    import sqlite3
    s_con = sqlite3.connect(src)
    try:
        d_con = sqlite3.connect(dst)
        try:
            s_con.backup(d_con)
        finally:
            d_con.close()
    finally:
        s_con.close()
    os.chmod(dst, 0o600)

def _merge_watch_snapshot(base: str) -> dict:
    """Что в снимке стоило отдельного взгляда: Telegram у профилей, устройства
    профиля админа — правки этого с резерва не должны пройти незаметно."""
    import sqlite3
    con = sqlite3.connect(base)
    try:
        tg = Database.client_tgs(con)
        dev = {int(r[0]) for r in con.execute("SELECT id FROM devices")}
    except sqlite3.Error:
        return {}
    finally:
        con.close()
    return {"tg": tg, "dev": dev}

def _merge_watch_lines(self, before: dict) -> list[str]:
    """Строки Т-РУ5б: «сменён Telegram у профиля …» (в снимке был непустой),
    «новое устройство у профиля админа …»."""
    if not before:
        return []
    lines: list[str] = []
    try:
        for c in self.db.list_clients() if hasattr(self.db, "list_clients") else []:
            old = before["tg"].get(int(c.id))
            if old and old[0] and c.tg_id != old[0]:
                lines.append(f"⚠️ У профиля «{_e(c.name)}» на «{_e(self.reserve_peer_name())}» сменён Telegram-аккаунт "
                             f"({old[0]} → {c.tg_id}) — проверь, что это сделал ты")
        admin = self.db.get_client_by_tg(int(config.ADMIN_ID)) if hasattr(self.db, "get_client_by_tg") else None
        if admin is not None:
            for d in self.db.list_all_devices():
                if int(getattr(d, "client_id", 0) or 0) == int(admin.id) and int(d.id) not in before["dev"]:
                    lines.append(f"⚠️ У профиля администратора появилось устройство «{_e(d.name)}», заведённое на "
                                 f"«{_e(self.reserve_peer_name())}» — проверь, что это твоё")
    except Exception as e:                                # noqa: BLE001
        log.info("резерв: сверка правок резерва не прошла: %s", e)
    return lines

def _pubkeys_removed(base: str, rep: str) -> list[str]:
    import sqlite3
    def pubs(path):
        con = sqlite3.connect(path)
        try:
            return {r[0] for r in con.execute("SELECT public_key FROM devices WHERE public_key IS NOT NULL")}
        finally:
            con.close()
    return sorted(pubs(base) - pubs(rep))

def _lost_line(self, lost: LostRow) -> str:
    """Строка Т-РУ5б о не вставшей строке — только из того, что несёт отчёт слияния:
    сирота резерва; профиль основы, уступивший аккаунт Telegram; устройство основы,
    уступившее адрес или ключ."""
    reserve = self.reserve_peer_name()
    if lost.kind == "orphan":
        return rn.lost_orphan(lost.name, lost.owner, reserve)
    if lost.table == "clients":
        return rn.lost_profile(lost.name, reserve)
    return rn.lost_device(lost.name, lost.owner, lost.column, reserve)

def _return_traffic(self, base: str, rep: str) -> None:
    """Расход через резерв: сумма дельт счётчиков реплики против снимка."""
    import sqlite3
    try:
        def totals(path):
            con = sqlite3.connect(path)
            try:
                row = con.execute("SELECT COALESCE(SUM(traffic_rx_month),0), COALESCE(SUM(traffic_tx_month),0) "
                                  "FROM device_traffic").fetchone()
                return int(row[0]), int(row[1])
            finally:
                con.close()
        brx, btx = totals(base)
        rrx, rtx = totals(rep)
        self.reserve_traffic_out_add(max(0, rrx - brx), max(0, rtx - btx))
    except Exception as e:                                # noqa: BLE001
        log.info("резерв: расход через резерв не посчитан: %s", e)
