"""inbound.py — разбор входящих обычной сессии канала пары (после сопряжения):
`st`, `ping`/`pong`, `gone`; остальное — по этапам (пакет, переезд, возврат)."""
from __future__ import annotations

import asyncio
import contextlib
import time

from awgbot.common import pairid1
from awgbot.util import pairproto

from .common import _Session, below_floor, caps_in, log, send_line

FAULTS_MAX = 5           # сбоев обработчика одного вида за FAULTS_WINDOW_S — разрыв сессии
FAULTS_WINDOW_S = 60.0


class InboundMixin:

    async def _handle_safe(self, sess: _Session, msg: dict) -> bool:
        """Разбор одного слова. Незнакомый вид (слово выпуска новее или снятое) —
        строка в журнал раз на вид за сессию и следующее слово: разрыв рвал бы
        сессию у прежней стороны на каждом переподключении. Не разобралось
        известное (подпись прошла, а тело не то) — разрыв: поломка или чужой.
        Обработчик упал — лог и следующее слово: «ядовитое» слово, рвущее
        сессию, приходило бы снова на каждом переподключении; повторяется —
        разрыв с логом."""
        kind = str(msg.get("t"))[:32]
        try:
            await self._handle(sess, msg)
            return True
        except asyncio.CancelledError:
            raise
        except pairproto.UnknownKind:
            if pairproto.first_unknown(sess.unknown, kind):
                log.info("канал пары: сообщение «%s» этому выпуску незнакомо — пропускаю", kind)
            return True
        except pairproto.ProtocolError as e:
            log.warning("канал пары: сообщение %r не разобрано: %s — сессия разорвана", kind, e)
            return False
        except Exception as e:                            # noqa: BLE001
            log.warning("канал пары: сообщение %r не обработано: %s", kind, e)
            now = time.monotonic()
            seen = [t for t in sess.faults.get(kind, []) if now - t < FAULTS_WINDOW_S] + [now]
            sess.faults[kind] = seen
            if len(seen) >= FAULTS_MAX:
                log.warning("канал пары: %d сбоев на «%s» за минуту — сессия разорвана", len(seen), kind)
                return False
            return True

    def _sender_side(self, sess: _Session) -> str:
        return pairproto.ACCEPTOR if sess.listener else pairproto.INVITER

    async def _handle(self, sess: _Session, msg: dict) -> None:
        kind = str(msg.get("t") or "")
        if below_floor(sess) and pairid1.silent_below_floor(kind):
            await self._below_floor_in(sess, kind, msg)
            return
        body = pairproto.check(pairproto.PAIR_PROTO, kind, msg, self._sender_side(sess))
        if kind == "st":
            caps_in(sess, body.get("caps"))                 # возможности второй стороны — из каждого её st
            notes = await asyncio.to_thread(self.services.reserve_st_in, body)
            await self.notes(notes)
            return
        if kind == "ping":
            await send_line(sess, "pong", {"n": body["n"]})
            return
        if kind == "pong":
            await self.notes(await asyncio.to_thread(self.services.reserve_pong_in, body["n"]))
            return
        if kind == "gone":
            notes = await asyncio.to_thread(self.services.reserve_peer_gone)
            await self.notes(notes)
            with contextlib.suppress(Exception):
                await self.stop()
            return
        if kind in pairproto.JRN_KINDS:                       # журнал данных: разбор по линии — journal/route
            await self._actions(await asyncio.to_thread(self.services.reserve_jrn_in, kind, body))
            return
        handler = getattr(self, f"_in_{kind}", None)
        if handler is None:
            log.info("канал пары: сообщение «%s» — этот выпуск его не ведёт", kind)
            return
        await handler(sess, body)

    async def _in_pkg(self, sess: _Session, body: dict) -> None:
        """Часть пакета: складываем по поколению; целый — сервисам, ответ — основе."""
        gen, i, n = int(body["gen"]), int(body["i"]), int(body["n"])
        if not 0 < n <= pairproto.MAX_CHUNKS or not 0 <= i < n:
            raise pairproto.ProtocolError("часть пакета вне предела")
        for other in [k for k in sess.parts if not isinstance(k, tuple) and k != gen]:
            sess.parts.pop(other, None)                       # одна сборка пакета на сессию: прежнее поколение — прочь
        parts = sess.parts.setdefault(gen, [None] * n)
        if len(parts) != n:
            sess.parts[gen] = parts = [None] * n
        parts[i] = str(body["blob"])
        if any(p is None for p in parts):
            return
        sess.parts.pop(gen, None)
        try:
            blob = bytes.fromhex("".join(parts))
        except ValueError:
            await send_line(sess, "pkg_bad", {"gen": gen, "reason": "части не склеились"})
            return
        extra = {"mf": str(body["mf"])} if body.get("mf") else {}  # прежняя основа отпечатка `M` не шлёт
        if body.get("db_size"):
            extra["db_size"] = int(body["db_size"])          # и размера базы — тоже: потолки зоны по пакету
        reply, why = await asyncio.to_thread(self.services.reserve_pkg_in, gen, str(body["fp"]), blob,
                                             body.get("jrn") or None, **extra)
        if reply == "pkg_ok":
            await send_line(sess, "pkg_ok", {"gen": gen, "fp": str(body["fp"])})
            await send_line(sess, "st", await asyncio.to_thread(self.services.reserve_st_body))
        else:
            await send_line(sess, "pkg_bad", {"gen": gen, "reason": why[:pairproto.MAX_REASON]})

    # ── вторая сторона без id1 ──────────────────────────────────────────────

    async def _below_floor_in(self, sess: _Session, kind: str, msg: dict) -> None:
        """Слово из перечня молчания (`pairid1.BELOW_FLOOR_SILENT`) от второй стороны без
        `id1`. Пакет — принять без записи и подтвердить; начало переезда ко мне (`go_req`,
        `go`, `released` вне возврата) — отказ словом `down`, как на неготовность принять;
        `released` моего возврата — как прежде (эпизод, начатый до обновления, обязан
        закончиться); журнал и голосование — пропуск со строкой журнала раз на вид за сессию.
        Пропущенное тело не разбирается: формы прежнего выпуска здесь не нужны."""
        if kind in pairid1.BELOW_FLOOR_RETURN_WORDS and await asyncio.to_thread(self.services.reserve_out) == "returning":
            await self._in_released(sess, pairproto.check(pairproto.PAIR_PROTO, kind, msg, self._sender_side(sess)))
            return
        if kind in ("pkg", "go_req", "go", "released"):
            body = pairproto.check(pairproto.PAIR_PROTO, kind, msg, self._sender_side(sess))
            if kind == "pkg":
                await self._held_pkg(sess, body)
            elif kind != "released" or body.get("epoch") is not None or int(body["i"]) == 0:
                await self._held_move(sess, kind, body)       # реплика частями — отказ один, на первую часть
            return
        if pairproto.first_unknown(sess.held_in, kind):
            log.info("канал пары: «%s» от второго сервера без новой формы канала (id1) — пропускаю", kind)

    async def _held_pkg(self, sess: _Session, body: dict) -> None:
        """Пакет стороны без `id1`: части не копятся (номера, без содержимого — до 16 МБ в
        памяти ради отметки ни к чему); целый — отметка без записи, `pkg_ok` и `st` с ним."""
        gen, i, n = int(body["gen"]), int(body["i"]), int(body["n"])
        if not 0 < n <= pairproto.MAX_CHUNKS or not 0 <= i < n:
            raise pairproto.ProtocolError("часть пакета вне предела")
        key = ("bare", gen)
        for other in [k for k in sess.parts if isinstance(k, tuple) and k[0] == "bare" and k != key]:
            sess.parts.pop(other, None)                       # одна сборка на сессию: прежнее поколение — прочь
        got = sess.parts.get(key)
        if got is None or got[0] != n:
            got = sess.parts[key] = (n, set())
        got[1].add(i)
        if len(got[1]) < n:
            return
        sess.parts.pop(key, None)
        fp = str(body["fp"])
        reply, why = await asyncio.to_thread(self.services.reserve_pkg_in_bare, gen, fp)
        if reply == "pkg_ok":
            await send_line(sess, "pkg_ok", {"gen": gen, "fp": fp})
            await send_line(sess, "st", await asyncio.to_thread(self.services.reserve_st_body))
        else:
            await send_line(sess, "pkg_bad", {"gen": gen, "reason": why[:pairproto.MAX_REASON]})

    async def _held_move(self, sess: _Session, kind: str, body: dict) -> None:
        why = (await asyncio.to_thread(self.services.reserve_below_floor_refusal))[:pairproto.MAX_REASON]
        log.info("канал пары: «%s» от второго сервера без новой формы канала (id1) — отказ: %s", kind, why)
        if kind == "go":
            await self._actions(await asyncio.to_thread(self.services.reserve_go_refused, why, bool(body.get("sealed"))))
            return
        await send_line(sess, "down", {"reason": why})
        if kind == "go_req":
            # как отказ неготовности (`_in_go_req`): журнал и уведомление моему администратору
            await self._actions(await asyncio.to_thread(self.services.reserve_refused_here, why))

    def _out_sess(self) -> _Session | None:
        """Сессия, в которую уйдёт следующее слово (`send` стороны)."""
        return None

    async def withheld(self, kind: str) -> bool:
        """Слово `kind` второй стороне без `id1` не уходит (перечень молчания). Для
        вызывающего оно «ушло»: иначе исполнитель действий снял бы отметку «отправлено», и
        такт собирал бы его снова. `released` не держится, пока я не отдаю ей бота сам
        (переезд кнопкой): в возврате это реплика или передача права записи — слово идущего
        эпизода."""
        sess = self._out_sess()
        if sess is None or not below_floor(sess) or not pairid1.silent_below_floor(kind):
            return False
        if kind in pairid1.BELOW_FLOOR_RETURN_WORDS and await asyncio.to_thread(self.services.reserve_out) != "leaving":
            return False
        if pairproto.first_unknown(sess.held_out, kind):
            log.info("канал пары: «%s» второму серверу без новой формы канала (id1) не отправляю", kind)
        return True

    async def _actions(self, actions) -> None:
        from awgbot.runtime import rsvactions
        await rsvactions.run(actions)

    async def _in_go_req(self, sess: _Session, body: dict) -> None:
        why = await asyncio.to_thread(self.services.reserve_go_req_in, int(body["gen"]), str(body["kind"]),
                                      int(body.get("ttl") or 0))
        if why:
            await send_line(sess, "down", {"reason": why[:pairproto.MAX_REASON]})
            # отказ виден и здесь: журнал и уведомление моему администратору теми же словами
            await self._actions(await asyncio.to_thread(self.services.reserve_refused_here, why[:pairproto.MAX_REASON]))

    async def _in_open_eph(self, sess: _Session, body: dict) -> None:
        await self._actions(await asyncio.to_thread(self.services.reserve_open_eph_in, int(body["gen"]),
                                                    str(body["eph"]), str(body["oid"])))

    async def _in_go(self, sess: _Session, body: dict) -> None:
        why = await asyncio.to_thread(self.services.reserve_go_in, str(body.get("k") or ""), int(body["gen"]),
                                      str(body["kind"]), int(body.get("ttl") or 0),
                                      str(body.get("sealed") or ""), str(body.get("oid") or ""))
        if why:
            # отказ конверту при ждущем процессе — срыв приёма (down уходит действием)
            await self._actions(await asyncio.to_thread(self.services.reserve_go_refused, why, bool(body.get("sealed"))))

    async def _in_up(self, sess: _Session, body: dict) -> None:
        await self._actions(await asyncio.to_thread(self.services.reserve_up_in, str(body.get("oid") or "")))

    async def _in_down(self, sess: _Session, body: dict) -> None:
        await self._actions(await asyncio.to_thread(self.services.reserve_down_in, str(body["reason"]),
                                                    bool(body.get("rec"))))

    async def _in_released(self, sess: _Session, body: dict) -> None:
        """Реплика частями: у основы (возврат) — слияние; у резерва (кнопка) — гостю.
        С журналом (`epoch`, `last`) реплики нет: передача права записи по номеру."""
        if body.get("epoch") is not None:
            # поле unmoved несёт только released гостя: основе в возврате — и основе дома, чей back остановил
            # живого гостя после сорванного переезда (число — в отметку С9, а не гостю этого сервера)
            if await asyncio.to_thread(self.services.reserve_out) == "returning" or body.get("unmoved") is not None:
                await self._actions(await asyncio.to_thread(self.services.reserve_released_jrn_in, int(body["epoch"]),
                                                            int(body.get("last") or 0), body.get("unmoved")))
            else:
                await self._actions(await asyncio.to_thread(self.services.reserve_released_jrn_store, int(body["epoch"]),
                                                            int(body.get("last") or 0)))
            return
        gen, i, n = int(body["gen"]), int(body["i"]), int(body["n"])
        if not 0 < n <= pairproto.MAX_CHUNKS or not 0 <= i < n:
            raise pairproto.ProtocolError("часть реплики вне предела")
        key = ("released", gen)
        parts = sess.parts.setdefault(key, [None] * n)
        if len(parts) != n:
            sess.parts[key] = parts = [None] * n
        parts[i] = str(body["blob"])
        if any(p is None for p in parts):
            return
        sess.parts.pop(key, None)
        try:
            blob = bytes.fromhex("".join(parts))
        except ValueError:
            log.warning("канал пары: реплика не склеилась")
            return
        if await asyncio.to_thread(self.services.reserve_out) == "returning":
            await self._actions(await asyncio.to_thread(self.services.reserve_released_in, blob))
        else:
            await self._actions(await asyncio.to_thread(self.services.reserve_released_store, blob))

    async def _in_taken(self, sess: _Session, body: dict) -> None:
        await self._actions(await asyncio.to_thread(self.services.reserve_taken_in, str(body.get("oid") or "")))

    async def _in_back_req(self, sess: _Session, body: dict) -> None:
        await self._actions(await asyncio.to_thread(self.services.reserve_back_req_in))

    async def _in_back(self, sess: _Session, body: dict) -> None:
        await self._actions(await asyncio.to_thread(self.services.reserve_back_in))

    async def _in_relay(self, sess: _Session, body: dict) -> None:
        await self._actions(await asyncio.to_thread(self.services.reserve_relay_in, str(body["until"])))

    async def _in_wiped(self, sess: _Session, body: dict) -> None:
        await self._actions(await asyncio.to_thread(self.services.reserve_wiped_in))

    async def _in_evict(self, sess: _Session, body: dict) -> None:
        await self._actions(await asyncio.to_thread(self.services.reserve_evict_in))

    async def _in_resume(self, sess: _Session, body: dict) -> None:
        """Возврат сорвался у основы (слияние): гость, остановленный на back_req, — снова."""
        await self._actions(await asyncio.to_thread(self.services.reserve_resume_in))

    async def _in_pult_back(self, sess: _Session, body: dict) -> None:
        """Основа отдаёт Telegram своего бота (пульт у неё снят её админом): гостю — вебхук снова."""
        await self._actions(await asyncio.to_thread(self.services.reserve_pult_back_in, str(body["at"])))

    async def _in_blocks(self, sess: _Session, body: dict) -> None:
        """`blocks` в обе стороны. Я несу пользователей основы — её блокировки гостю в зону
        (основа 4.0.x решает их сама); мои пользователи у резерва и я следую — блокировки
        держателя (гостя) моим оставшимся сессиям."""
        addrs = [str(a) for a in (body.get("addrs") or [])][:4096]
        if await asyncio.to_thread(self.services.reserve_hosting):
            await self._actions([("guest", "blocks", {"addrs": addrs})])
        else:
            await asyncio.to_thread(self.services.reserve_holder_blocks_in, addrs)

    async def _in_slots(self, sess: _Session, body: dict) -> None:
        """Ключи шлюзовых сторон основы → стороны зоны, ответ slots_ok."""
        ok = await asyncio.to_thread(self.services.reserve_slots_in, list(body.get("slots") or []))
        await send_line(sess, "slots_ok", ok)

    async def _in_slots_ok(self, sess: _Session, body: dict) -> None:
        await asyncio.to_thread(self.services.reserve_slots_ok_in, list(body.get("slots") or []))

    async def _in_ask(self, sess: _Session, body: dict) -> None:
        await self._actions(await asyncio.to_thread(self.services.reserve_ask_in, str(body["case"]), str(body["since"]),
                                                    str(body.get("kind") or "dead")))

    async def _in_ask_no(self, sess: _Session, body: dict) -> None:
        await self._actions(await asyncio.to_thread(self.services.reserve_ask_no_in, str(body["reason"])))

    async def _in_quorum(self, kind: str, body: dict) -> None:
        """Кворум (quo1): qprobe, qview, qstate, qmem, qmem_ok, qkeys, qkeys_ok, qpause — одним входом домена."""
        await self._actions(await asyncio.to_thread(self.services.reserve_quorum_pair_in, kind, body))

    async def _in_qprobe(self, sess: _Session, body: dict) -> None:
        await self._in_quorum("qprobe", body)

    async def _in_qview(self, sess: _Session, body: dict) -> None:
        await self._in_quorum("qview", body)

    async def _in_qstate(self, sess: _Session, body: dict) -> None:
        await self._in_quorum("qstate", body)

    async def _in_qmem(self, sess: _Session, body: dict) -> None:
        await self._in_quorum("qmem", body)

    async def _in_qmem_ok(self, sess: _Session, body: dict) -> None:
        await self._in_quorum("qmem_ok", body)

    async def _in_qkeys(self, sess: _Session, body: dict) -> None:
        await self._in_quorum("qkeys", body)

    async def _in_qkeys_ok(self, sess: _Session, body: dict) -> None:
        await self._in_quorum("qkeys_ok", body)

    async def _in_qpause(self, sess: _Session, body: dict) -> None:
        await self._in_quorum("qpause", body)

    async def _in_pkg_ok(self, sess: _Session, body: dict) -> None:
        await asyncio.to_thread(self.services.reserve_pkg_ok, int(body["gen"]), str(body["fp"]))

    async def _in_pkg_bad(self, sess: _Session, body: dict) -> None:
        await asyncio.to_thread(self.services.reserve_pkg_bad, int(body["gen"]), str(body["reason"]))

    async def flush_outbox(self) -> None:
        from awgbot.runtime import pairlink as pkg
        try:
            await pkg.flush_outbox()
        except Exception as e:                            # noqa: BLE001
            log.warning("канал пары: очередь неушедших слов: %s", e)

    async def notes(self, notes) -> None:
        if not notes:
            return
        from awgbot.runtime import pairlink as pkg
        if pkg._on_notes is None:
            return
        try:
            await pkg._on_notes(list(notes))
        except Exception as e:                            # noqa: BLE001
            log.warning("канал пары: уведомления не ушли: %s", e)

    async def event(self, name: str, st: dict, **extra) -> None:
        """Событие сопряжения — в чат (правка живого сообщения) крючком main."""
        from awgbot.runtime import pairlink as pkg
        if pkg._on_event is None:
            return
        try:
            await pkg._on_event(name, st, extra)
        except Exception as e:                            # noqa: BLE001
            log.warning("канал пары: событие «%s» не показано: %s", name, e)
