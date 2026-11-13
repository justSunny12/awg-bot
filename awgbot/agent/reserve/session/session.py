"""
session.py — часть пакета reserve (см. __init__): что сервисы отдают каналу
пары и что принимают из него.

Роль в линке: пригласивший слушает на своём адресе в /30 (`listener = 1` в
строке пары, в сопряжении — всегда), принявший подключается к адресу
пригласившего. Секрет канала — PSK линка пары после сопряжения, закрытый ключ
стороны принявшего до него. `st` — что сторона говорит о себе: готовность,
имя, версия, возможности, поколение AWG, порты пользователей, собственный
адрес и где вижу вторую сторону, состояния направлений, что знаю о его пакете,
`admin_id` (и описатель администратора `admin` — стороне новой формы), открыл ли
его админ мой бот.
Уходит в начале сессии и по смене любого поля; стороне без `id1` — урезанным.
"""
from __future__ import annotations

import re
import time

from awgbot.common import config, settings
from awgbot.agent.kernel.transit import Notification
from awgbot.common import pairproto


from awgbot.agent.reserve.pair.floor import st_below_floor
from awgbot.agent.reserve.session import hostmem
from awgbot.agent.reserve.pair.state import _LOCK, PAIR_SENT_MEM, PAIR_SENT_NOT_SESSION, PAIR_SENT_VIEW
from awgbot.proto import events as ev
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
compat: Any = None                                  # awgbot.domain.services.reserve.compat
rn: Any = None                                      # awgbot.domain.notices.reserve
rsvjrn: Any = None                                  # awgbot.util.rsvjrn
timeutil: Any = None                                # awgbot.util.timeutil
access_cache: Any = None                            # awgbot.agent.access_cache — в момент вызова
rsvzone: Any = None                                 # awgbot.infra.rsvzone — в момент вызова
hostfiles: Any = None                               # awgbot.infra.hostfiles — в момент вызова
wgconf: Any = None                                  # awgbot.util.wgconf — в момент вызова
ReserveSessionMixin: Any = None                     # прежний класс-примесь: собирает прежний путь

reserve_mem_free_mb = hostmem.reserve_mem_free_mb     # статическим методом примеси: прежний путь берёт имя отсюда
PAIR_CONFIRM_S = 10 * 60          # пара без первой сессии на новых ключах дольше — снимается


def _compat_reason(why: str) -> bool:
    """Причина про версию или возможности, а не про готовность, шлюз или пакет."""
    return any(w in why for w in ("верси", "выпуск", "младше", "обнов", "не умеет", "возможност", "линии совместимости"))


def reserve_link_role(self) -> str:
    """`inviter` — слушаю, `acceptor` — подключаюсь, пусто — пары и сопряжения нет."""
    st = self.reserve_invite()
    if st.get("id") and st.get("state") in ("waiting", "connected", "accepted"):
        return "acceptor" if st.get("role") == "acceptor" else "inviter"
    peer = self.reserve_peer()
    if peer is None:
        return ""
    return "inviter" if int(peer.get("listener") or 0) else "acceptor"

def _pair_cidr(self) -> str:
    peer = self.reserve_peer()
    if peer is not None:
        return str(peer.get("pair_cidr") or "")
    return str(self.reserve_invite().get("cidr") or "")

def reserve_channel_port() -> int:
    return int(settings.get_int("reserve.pair_channel_port", pairproto.DEFAULT_PAIR_PORT) or pairproto.DEFAULT_PAIR_PORT)

def reserve_listen_address(self) -> tuple[str, int] | None:
    _acc, inv = pairproto.pair_hosts(self._pair_cidr())
    return (inv, self.reserve_channel_port()) if inv else None

def reserve_acceptor_address(self) -> str:
    """Адрес принявшего в /30 линка пары: обычная сессия у слушателя — только с него."""
    acc, _inv = pairproto.pair_hosts(self._pair_cidr())
    return acc

def reserve_connect_address(self) -> tuple[str, int] | None:
    _acc, inv = pairproto.pair_hosts(self._pair_cidr())
    return (inv, self.reserve_channel_port()) if inv else None

def reserve_channel_secret(self) -> str:
    """PSK линка пары (после сопряжения) или закрытый ключ стороны принявшего
    (в сопряжении: у принявшего — свой, у пригласившего — из вывода --stage)."""
    try:
        conf = self._pair_conf_text()
    except (OSError, hostfiles.HostFilesRefused) as e:
        # ключа нет — канала нет (слушатель закрывает соединение, клиент ждёт повтора); причина — в журнал
        log.warning("резерв: конфиг линка пары не прочитан (%s) — ключа канала нет", e)
        return ""
    if not conf:
        return ""
    try:
        parsed = wgconf.parse(conf)
        psk = parsed.get("Peer", "PresharedKey")
        if psk:
            return psk
    except Exception as e:                            # noqa: BLE001
        log.info("резерв: конфиг линка пары не разобран (%s) — ключ канала по приглашению", e)
    st = self.reserve_invite()
    if st.get("role") == "acceptor":
        m = re.search(r"^\s*PrivateKey\s*=\s*(\S+)", conf, re.M)
        return m.group(1) if m else ""
    return str(st.get("peer_priv") or "")

def _pair_conf_text(self) -> str:
    """Конфиг линка пары целиком (ключ канала выводится из его общего или
    закрытого ключа) — выгрузкой службы хоста: каталог root. Конфига нет —
    пусто. Не прочитан или служба хоста не ответила — исключение (`OSError`,
    `HostFilesRefused`): «конфига нет» и «не узнать» — разные ответы."""
    env = self._pair_env()
    got = hostfiles.export("pair", env['PAIR_IF'])
    return got[0][1].decode("utf-8") if got else ""

# ── hello и st ──────────────────────────────────────────────────────────

def reserve_hello_body(self) -> dict:
    return {**self._my_hello_fields(), "seen": ""}

def reserve_st_body(self, peer_caps: list | None = None) -> dict:
    """`peer_caps` — возможности второй стороны из `hello` этой сессии, в состояние пары ещё не
    записанные (до её первого слова, подписанного моим нонсом): по ним — урезать ли; пусто — по состоянию."""
    pkg_in = self.reserve_pkg_in_named()                 # и принятый без записи (вторая сторона без id1)
    me = self._my_hello_fields()
    body = {"ready": settings.get_bool("reserve.ready", False), "name": me["name"], "version": me["version"],
            "caps": me["caps"], "gen": me["gen"], "ports": me["ports"], "floor": me["floor"],
            "self": self._own_host_or_empty(),
            "out": self.reserve_out(), "in": self.reserve_in(), "gw": self.reserve_has_gateway(),
            "healthy": bool(self.reserve_away() and self._healthy_safe()), "can_return": bool(self._can_return_safe()),
            "pkg": {"gen": int(pkg_in.get("gen") or 0), "fp": str(pkg_in.get("fp") or "")},
            "in_kind": str(self.rsv_get("rsv_in").get("kind") or ""),
            "admin_id": int(config.ADMIN_ID), "admin_opened": self.reserve_peer_admin_opened_any(),
            **self.reserve_admin_st_part(peer_caps),          # описатель администратора — стороне новой формы
            "mem_free": self.reserve_mem_free_mb(), "online": int(self.__dict__.get("_rsv_guest_online") or 0),
            "in_by": str(self.rsv_get("rsv_in").get("by") or ""), "zone": str(self._my_side().get("zone") or ""),
            **({"in_tg": tg} if (tg := self.reserve_in_tg()) else {}),   # бот основы у меня: forced | wait
            **({"in_keep": kp} if (kp := self.reserve_in_keep()) else {}),   # приём сорвался после смены записи
            **({"jrn": jrn} if (jrn := self._jrn_st_part()) else {}),
            **({"quo": quo} if (quo := self._quo_st_part()) else {}),
            **({"rfp": rfp} if (rfp := self._rfp_st_part()) else {}),
            **({"exposed": ex} if (ex := self.reserve_exposed_st_part()) else {}),
            **({"tg_pult": at} if (at := self.reserve_pult_st()) else {}),   # Telegram моего бота у меня (пульт)
            **({"you": you} if (you := self.reserve_you_st()) else {})}   # где я её вижу (session/endpoint)
    # второй стороне без id1 — урезанное (pair/floor): её матрица сама увидит, что переезда с ней нет
    below = compat.peer_below_floor({"caps": peer_caps}) if peer_caps else self.reserve_peer_below_floor()
    return st_below_floor(body) if below else body

def _rfp_st_part(self) -> dict:
    """РФ-доступ через второй сервер в `st`: согласие и факт пользования (reserve/rfpeer)."""
    try:
        return self.reserve_rfp_st_part() if hasattr(self, "reserve_rfp_st_part") else {}
    except Exception as e:                                # noqa: BLE001
        log.info("резерв: поле rfp в st не собралось: %s", e)
        return {}

def _quo_st_part(self) -> dict:
    """Кворум в `st`: своя линия, поколение состава, включён ли (quorum/members)."""
    try:
        return self.reserve_quorum_st_part() if hasattr(self, "reserve_quorum_st_part") else {}
    except Exception as e:                                # noqa: BLE001
        log.info("резерв: поле quo в st не собралось: %s", e)
        return {}

def _jrn_st_part(self) -> dict:
    """Журнал в `st`: своя линия (эпоха, держатель, применённое, подтверждённое; `c9` —
    какие правки бота на резерве жду, journal/c9) и что храню о линии второй стороны
    (`keep`; с эпохой её бота у меня, если он поднят)."""
    if not self.reserve_jrn_on():
        return {}
    try:
        meta = self.db.jrn_meta()
    except Exception as e:                                # noqa: BLE001
        if rsvjrn.schema_too_old(e):
            return {}
        raise
    out = {"mine": {"line": self.db.jrn_line(), "e": int(meta["epoch"]), "holder": str(meta["holder"]),
                    "applied": int(meta["applied"]), "acked": int(meta["acked"])}}
    c9 = self.reserve_c9_st_part(meta)
    if c9:
        out["mine"]["c9"] = c9                            # жду журнал моего бота у резерва (С9) — он доставит
    elif gj := self.reserve_gj_moved_st_part(meta):
        out["mine"]["gj_moved"] = gj                      # журнал гостя перенесён — резерв снимет его с диска
    keep = self.reserve_keep_view()
    if keep:
        ge = self._keep_guest_int("e")
        if ge:
            keep["guest_e"], keep["guest_fork"] = ge, self._keep_guest_int("fork")
            keep["guest_last"] = self._keep_guest_int("last")
        out["keep"] = keep
    return out

def reserve_guest_online_set(self, n: int) -> None:
    """Число устройств основы на связи у гостя (локальный канал) — в st основе («там M»)."""
    self.__dict__["_rsv_guest_online"] = int(n or 0)

def reserve_st_if_changed(self) -> dict | None:
    """Тело `st`, если оно изменилось с последней отправки (направления,
    здоровье, рычаг, пакет…), иначе None: второй стороне нужна каждая смена,
    а не только начало сессии."""
    body = self.reserve_st_body()
    packed = self._st_packed(body)
    if self.__dict__.get("_rsv_st_sent") == packed:
        return None
    self.__dict__["_rsv_st_sent"] = packed
    return body

def reserve_st_sent_reset(self) -> None:
    """Отправка не прошла: отпечаток обнулить — такт отправит снова."""
    self.__dict__.pop("_rsv_st_sent", None)

def reserve_st_body_sent(self, peer_caps: list | None = None) -> dict:
    """Тело st для отправки сессией — с отметкой отпечатка, чтобы такт не слал дубль."""
    body = self.reserve_st_body(peer_caps)
    self.__dict__["_rsv_st_sent"] = self._st_packed(body)
    return body

def _st_packed(body: dict) -> str:
    """Отпечаток смены `st`: без памяти и онлайна; у журнала — только линии, эпохи,
    снимок и ожидание С9 (номера растут с каждой правкой — st на каждую пачку был бы
    лишним; `c9.upto` растёт только с перенесённой частью журнала бота на резерве)."""
    import json
    out = {k: v for k, v in body.items() if k not in ("mem_free", "online", "jrn")}   # quo — в отпечатке: смена состава нужна второй стороне
    jrn = body.get("jrn") or {}
    out["jrn"] = {"mine": {k: (jrn.get("mine") or {}).get(k) for k in ("line", "e", "holder", "c9")},
                  "keep": {k: (jrn.get("keep") or {}).get(k) for k in ("line", "e", "snap_i", "guest_e")}}
    return json.dumps(out, sort_keys=True)

def _healthy_safe(self) -> bool:
    try:
        return bool(self.reserve_healthy())
    except Exception:                                     # noqa: BLE001
        return False

def _can_return_safe(self) -> bool:
    try:
        if self.reserve_tail_return_why():
            return False                                  # мой хвост ещё переносится — возврат отказал бы
        return bool(self.reserve_can_return())
    except Exception:                                     # noqa: BLE001
        return False

def reserve_st_in(self, body: dict) -> list[Notification]:
    """`st` другой стороны: запомнить, пересчитать готовность, заметить смену
    администратора (описатель `admin` стороны новой формы, иначе `admin_id`) и адреса."""
    notes: list[Notification] = []
    if not self.reserve_paired():
        return notes                                      # позднее st между снятием пары и закрытием канала — не о ком
    with _LOCK:
        prev = self.reserve_peer_state()
        peer = compat.side(name=str(body.get("name") or ""), version=str(body.get("version") or ""),
                           caps=list(body.get("caps") or []), gen=int(body.get("gen") or 0),
                           ports=[int(p) for p in body.get("ports") or [] if isinstance(p, int)],
                           ready=bool(body.get("ready")),
                           has_gateway=bool(body.get("gw")) if "gw" in body else bool(prev.get("gw")),
                           floor=compat.peer_floor(body.get("floor")), zone=str(body.get("zone") or ""))
        peer.update(out=str(body.get("out") or ""), inn=str(body.get("in") or ""), self_host=str(body.get("self") or ""),
                    pkg=dict(body.get("pkg") or {}),
                    admin_opened=bool(body.get("admin_opened")), at=timeutil.now_iso(), at_ts=time.time(),
                    healthy=bool(body.get("healthy")), can_return=bool(body.get("can_return")),
                    in_kind=str(body.get("in_kind") or ""),
                    mem_free=int(body.get("mem_free") or 0), there=int(body.get("online") or 0),
                    in_by=str(body.get("in_by") or ""), in_tg=str(body.get("in_tg") or ""),
                    tg_pult=str(body.get("tg_pult") or ""), st_stale=False)
        # своё о сессии и связи (session, session_at, down_since, linked_msg …) — не из st, не стирать
        self.rsv_put("rsv_peer_state", {**prev, **peer})
        self.reserve_pkg_zone_freed(peer["inn"])         # «зона занята» прошла — пакет без отступа
        self.reserve_pkg_resend_if_stale()               # у резерва не тот пакет (или никакого) — отметка заново
        jrn = body.get("jrn") if isinstance(body.get("jrn"), dict) else {}
        peer_line = str((jrn.get("mine") or {}).get("line") or "") if isinstance(jrn.get("mine"), dict) else ""
        same_base = bool(peer_line and peer_line == self.db.jrn_line())
        if same_base and not self.__dict__.get("_rsv_same_line_told"):
            self.__dict__["_rsv_same_line_told"] = True   # пара сопряжена до сверки линий при сопряжении
            log.error("резерв: линия базы у «%s» та же, что здесь (%s…) — один сервер поднят из копии другого; журнал "
                      "данных пары стороны не различает, правки теряются: пару нужно пересобрать на чистой базе",
                      peer["name"], peer_line[:8])
        # признак — у пары (карточка резерва его показывает); администратору — один раз на пару:
        # отметка в записи пары переживает перезапуск и уходит вместе с парой
        same_told = bool(prev.get("same_base_told"))
        tell_same, same_told = same_base and not same_told, same_told or same_base
        keep = jrn.get("keep") if isinstance(jrn.get("keep"), dict) else None
        mine = jrn.get("mine") if isinstance(jrn.get("mine"), dict) else None
        quo = body.get("quo") if isinstance(body.get("quo"), dict) else {}
        rfp = body.get("rfp") if isinstance(body.get("rfp"), dict) else {}
        self.rsv_update("rsv_peer_state", same_base=same_base, same_base_told=same_told,
                        jrn_keep=dict(keep or {}), jrn_mine=dict(mine or {}), quo=dict(quo or {}),
                        rfp={"offer": bool(rfp.get("offer")), "why": str(rfp.get("why") or "")[:16],
                             "use": str(rfp.get("use") or "")[:32]})
        if tell_same:                                     # после записи отметки: сорвалась — следующий st повторит
            self.reserve_same_base_tell(peer["name"])
        self.reserve_jrn_keep_in(keep)
        self.reserve_keep_mine_in(mine)
        row = self.reserve_peer() or {}
        fields = {}
        if peer["name"] and peer["name"] != row.get("name"):
            fields["name"] = peer["name"]
        if peer["self_host"] and peer["self_host"] != row.get("host"):
            fields["host"] = peer["self_host"]
        said = self._peer_admin_said(body, peer)          # описатель стороны новой формы; None — прежний путь
        new_admin = int(body.get("admin_id") or 0) if said is None else 0   # при описателе число не читается
        old_admin = self.db.reserve_peer_admin_id()
        admin_changed = bool(new_admin) and new_admin != old_admin
        if admin_changed and self.reserve_following():
            # администратор второго сервера — участник с ролью и привязкой: решения, а их сейчас
            # пишет не эта база (мои пользователи у резерва или право записи снято кворумом).
            # Запишу, когда эпоха вернётся: st несёт admin_id каждый раз, смена не теряется
            admin_changed = False
        if admin_changed:
            # прежний путь — номер вместо описателя: запомненный описатель больше не о роли
            self.rsv_update("rsv_peer_admin", admin_id=new_admin, opened=False, bound_at=timeutil.now_iso(),
                            admin=None, print="")
            try:
                access_cache.invalidate_all()
            except Exception:                         # noqa: BLE001
                pass
        if fields or admin_changed:
            with self.db.transaction():                  # строка пары — одной записью, как прежде
                if fields:
                    self.db.reserve_peer_update(**fields)
                if admin_changed:
                    self.db.reserve_peer_admin_set(new_admin)
                    if old_admin:                        # первое значение — привязка, не «смена»
                        # сказано — вместе с записью: сорвалась запись — не сказано, следующий st повторит
                        self.agent.events.emit(ev.evt_reservePair_admin_changed, "",
                                               {"peer": peer["name"] or row.get("name") or "резерв"})
        if said:
            self._peer_admin_take(said, peer["name"] or row.get("name") or "резерв")
        self._reserve_compat_notes(peer)                 # совместимость направлений — событиями
        self.reserve_self_seen_in(body.get("you"), peer["name"] or row.get("name") or "резерв")   # мой адрес её глазами
    # мой ключ мог стать известен второму серверу без моего K (точки, код) — поколение сменить
    notes.extend(self.reserve_exposed_in(body.get("exposed")))
    notes.extend(self.reserve_keep_st_in(body.get("in_keep")))   # у резерва сбой после смены моей записи
    notes.extend(self.reserve_pult_seen_notes())          # Telegram бота второй стороны у неё, её пользователи здесь
    return notes

def _reserve_compat_notes(self, peer: dict) -> list:
    """Т-РУ9: направление выключилось по версии или возможностям — один раз
    на расхождение, в обе стороны; ловит и своё обновление (сравнение с
    последним сосчитанным состоянием, а не с прежним `st`); вернулось —
    «снова совместим» один раз. Расхождение — факт «направление выключено»,
    а не слова причины: сменились слова (номер версии в `st`, другая
    возможность) — текст в отметке обновляется тихо. Сказанное — событиями
    после записи отметки; ответ — пустой перечень."""
    mine = self._my_side()
    out_ok, out_why = compat.direction_ready(mine, peer, named=False)   # имя называет заголовок уведомления
    in_ok, in_why = compat.direction_ready(peer, mine, named=False)
    marks = self.rsv_get("rsv_view").get("compat") or {}
    now = {"out": "" if out_ok or not _compat_reason(out_why) else out_why,
           "in": "" if in_ok or not _compat_reason(in_why) else in_why}
    if marks == now and "out" in marks:
        return []
    self.rsv_update("rsv_view", compat=now)
    name = peer.get("name") or "резерв"
    said: set[str] = set()
    for key in ("out", "in"):
        if now[key] and not marks.get(key) and now[key] not in said:
            said.add(now[key])                            # одна причина на оба направления — одно слово
            self.agent.events.emit(ev.evt_reservePair_direction_off, "",
                                   {"peer": name, "reason": now[key], "direction": key})
    if "out" in marks and (marks.get("out") or marks.get("in")) and not (now["out"] or now["in"]):
        back = "out" if marks.get("out") else "in"        # одно слово на оба; направление — первое выключенное
        self.agent.events.emit(ev.evt_reservePair_direction_on, "", {"peer": name, "direction": back})
        if marks.get("in" if back == "out" else "out"):   # отбой один: ждущее «выключено» второго направления — прочь
            self.agent.events.withdraw(f"pair_direction:{'in' if back == 'out' else 'out'}")
    return []

def _my_side(self) -> dict:
    # память гостю — под базу второй стороны из её пакета (0 — размер не известен), и только пока
    # зона свободна: гость, который уже здесь, свою память уже занял
    db = None
    if self.reserve_zone_free():
        db = rsvzone.db_size_of(self.rsv_get("rsv_pkg_in").get("db_size"))
    return compat.my_side(ready=settings.get_bool("reserve.ready", False),
                          has_gateway=self.reserve_has_gateway(), ports=self._client_ports(), db_bytes=db)

def reserve_directions(self) -> dict:
    """{"out": (готово, причина), "in": (готово, причина)} по последнему st."""
    peer = self.reserve_peer_state()
    if not peer.get("version"):
        return {"out": (False, "второй сервер ещё не вышел на связь"), "in": (False, "второй сервер ещё не вышел на связь")}
    mine = self._my_side()
    sent = self.rsv_get("rsv_pkg_sent")
    fresh = bool(sent.get("at")) and timeutil.elapsed(timeutil.parse_iso(sent["at"])) < 2 * 3600 if sent.get("at") else False
    pkg_here = self.reserve_pkg_in_present()
    inn = compat.direction_ready(peer, mine)
    if inn[0] and not pkg_here:
        inn = (False, f"данных для переезда от «{peer.get('name') or 'резерв'}» ещё нет")
    return {"out": compat.direction_ready(mine, peer, pkg_fresh=fresh or not sent), "in": inn}

# ── сессия ───────────────────────────────────────────────────────────────

def reserve_session_opened(self, hello: dict) -> list[Notification]:
    """Сессия на линке пары открыта: пара подтверждена (первая сессия на новых
    ключах), стороны зоны — заново при каждой сессии (резерв мог быть
    восстановлен из копии без них; `slots` идемпотентен)."""
    self.rsv_update("rsv_peer_state", session=True, session_at=timeutil.now_iso(), confirmed=True)
    self.reserve_pair_sent_reset()                        # слоты, конфиг зонда, состав, ключи кворума, блокировки, хвост — заново
    self.reserve_pkg_retry_clear()                        # отступ отвергнутого пакета — от прежней сессии
    self._jrn_sess_reset()                                # журнал: ничего не слать до сверки по st резерва
    if hasattr(self, "reserve_qkeys_reset"):
        self.reserve_qkeys_reset()                       # и точки с ящиками: резерв мог быть восстановлен из копии
    return self.reserve_liveness_word()

def reserve_pair_confirm_tick(self) -> list[Notification]:
    """Пара записана, а сессии на новых ключах за PAIR_CONFIRM_S не было:
    сопряжение разошлось (pair_admin ушёл в сокет, но не дошёл) — пару
    снять, админу сказать; вторая сторона снимет своё тем же тактом."""
    if not self.reserve_paired():
        return []
    ps = self.reserve_peer_state()
    if ps.get("confirmed", True) or not ps.get("linked_at"):
        return []
    try:
        if timeutil.elapsed(timeutil.parse_iso(str(ps["linked_at"]))) < PAIR_CONFIRM_S:
            return []
    except ValueError:
        return []
    name = self.reserve_peer_name()
    log.warning("резерв: пара с «%s» не подтвердилась сессией за %d с — снимаю", name, PAIR_CONFIRM_S)
    try:
        self.reserve_unpair("unconfirmed")
    except Exception as e:                                # noqa: BLE001
        log.warning("резерв: неподтверждённая пара не снята: %s", e)
        return []
    self.agent.events.emit(ev.evt_reservePair_unconfirmed, "", {"peer": name})
    return []

def reserve_pair_sent_reset(self) -> None:
    """Новая сессия пары: отметки «отправлено» всех сессионных слов (перечень — state.py)
    сняты одним вызовом — прежняя сессия могла умереть с ними в буфере."""
    for kind, keys in PAIR_SENT_MEM.items():
        if kind not in PAIR_SENT_NOT_SESSION:
            for k in keys:
                self.__dict__.pop(k, None)
    view: dict = {}
    for kind, fields in PAIR_SENT_VIEW.items():
        if kind not in PAIR_SENT_NOT_SESSION:
            view.update(fields)
    self.rsv_update("rsv_view", **view)

def reserve_pair_unsent(self, kind: str) -> None:
    """Слово `kind` второй стороне не ушло: его отметка «отправлено» снята — такт соберёт
    его снова (отметка ставится при сборке, до отправки)."""
    for k in PAIR_SENT_MEM.get(kind, ()):
        self.__dict__.pop(k, None)
    if kind in PAIR_SENT_VIEW:
        self.rsv_update("rsv_view", **PAIR_SENT_VIEW[kind])

def reserve_session_closed(self) -> None:
    self.rsv_update("rsv_peer_state", session=False)

def reserve_session_reset(self) -> None:
    """Старт процесса: сеанс канала пары прошлого процесса умер вместе с его сокетом (флаг
    в базе снимал только `finally` сеанса — после краха или перезагрузки он оставался), а
    `st` второй стороны — из прошлого: флаг снят, `st` устаревший до нового (journal/epoch)."""
    if self.rsv_get("rsv_peer_state"):
        self.rsv_update("rsv_peer_state", session=False, st_stale=True)
    out = self.rsv_get("rsv_out")
    if out.get("healthy_mono") or out.get("healthy_since"):
        # отметка здоровья по monotonic прежней загрузки: меньше нынешнего времени она сошла бы за
        # пять минут здоровья подряд (автовозврат «сразу» без пяти минут) — счёт заново
        self.rsv_update("rsv_out", healthy_mono=0, healthy_since="")
    self._pkg_prune_reps()                                # расшифрованная реплика после краха посреди слияния

def reserve_last_word(self) -> list[Notification]:
    return self.reserve_liveness_word()

def reserve_linked_msg(self) -> list:
    """Живое сообщение приглашения ([chat, mid]) — итогу Т-Р8 после сопряжения; одноразово."""
    ps = self.reserve_peer_state()
    msg = list(ps.get("linked_msg") or [])
    if msg:
        self.rsv_update("rsv_peer_state", linked_msg=[])
    return msg

def reserve_online(self) -> bool:
    return bool(self.reserve_peer_state().get("session"))

def reserve_peer_gone(self) -> list[Notification]:
    """`gone` от второй стороны: он удалил пару — снимаю у себя. Посреди переезда — нет: её
    пользователи у меня (приём, обслуживание, отдача) или мои у неё (отъезд, возврат) — снятие
    оставило бы их без автомата и без возврата. Отправитель шлёт `gone` только после своей
    проверки того же, такое слово приходит лишь гонкой с началом переезда."""
    name = self.reserve_peer_name()
    if self.reserve_hosting() or self.reserve_away():
        log.warning("резерв: «%s» удаляет пару посреди переезда (отъезд %s, приём %s) — пару не снимаю",
                    name, self.reserve_out(), self.reserve_in())
        return []
    try:
        self.reserve_unpair("peer")
    except Exception as e:                            # noqa: BLE001
        log.warning("резерв: пара не снята по слову второй стороны: %s", e)
        return []
    self.agent.events.emit(ev.evt_reservePair_unpaired, "", {"peer": name})
    return []

