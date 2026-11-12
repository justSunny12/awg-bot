"""deliver.py — доставки на шлюз по расхождению: документ конфигурации, фиды, записи соседей, канон своих списков, роль."""
from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

from awgbot.agent.slots.channel._ports import host
from awgbot.agent.slots.channel.common import SERVER_CAPS, log
from awgbot.common import idwire
from awgbot.common.gwchan import id1

if TYPE_CHECKING:
    from awgbot.agent.slots.channel._server import Server


class DeliverMixin:
    async def send_quorum(self: Server, slot_id: int, kind: str, body: dict[str, Any] | None = None) -> bool:
        """Слова кворума своему шлюзу (runtime/rsvactions, действие «gwlink») — каждый вид
        своей отправкой: сторож видов канала (tests/unit/test_gwlink_kinds) читает литералы,
        а шлюз разбирает ровно эти шесть."""
        senders = {"qask": lambda: self.send(slot_id, "qask", body), "qtake": lambda: self.send(slot_id, "qtake", body),
                   "qrel": lambda: self.send(slot_id, "qrel", body), "qneed": lambda: self.send(slot_id, "qneed", body),
                   "qpause": lambda: self.send(slot_id, "qpause", body), "qstate": lambda: self.send(slot_id, "qstate", body)}
        fn = senders.get(kind)
        if fn is None:
            log.warning("канал конфигурации: слово кворума «%s» неизвестно — не ушло", kind)
            return False
        return await fn()

    async def send(self: Server, slot_id: int, kind: str, body: dict[str, Any] | None = None,
                   pad: int | None = None) -> bool:
        # добивка по умолчанию — дельты; конверт отдаёт сборка, поэтому не в подписи
        gwlink = host().gwlink
        if pad is None:
            pad = gwlink.PAD_DELTA
        sess = self._sessions.get(slot_id)
        if sess is None or not sess.hello:
            # до hello нонса шлюза нет: подписать нечем, а такт живости или
            # доставка между коннектом и hello подсунули бы клиенту первое
            # слово с пустой подписью — он порвал бы сессию
            return False
        sess.seq += 1
        body = dict(body or {})
        if not sess.sn_sent:
            body["nonce"] = gwlink.nonce_b64(sess.sn)     # наш нонс — первым сообщением
            sess.sn_sent = True
        line = gwlink.pack(sess.key, kind, body, seq=sess.seq, pad=pad, nonce=sess.cn)
        try:
            sess.writer.write(line)
            # drain без предела ждал TCP-сдачи обесточенного шлюза ~15 минут
            # внутри такта живости — автомат переключения стоял
            await asyncio.wait_for(sess.writer.drain(), self.SEND_TIMEOUT)
            self._io(slot_id, tx=len(line))
            return True
        except (ConnectionError, OSError, asyncio.TimeoutError) as e:
            why = f"не принял за {self.SEND_TIMEOUT} с" if isinstance(e, asyncio.TimeoutError) else str(e)
            log.info("канал линка: слот %s не принял «%s» (%s)", slot_id, kind, why)
            if self._sessions.get(slot_id) is sess:      # не снять новую сессию вместо этой
                await self._drop(slot_id, record=True)
            else:
                await self._close_session(sess)
            return False

    def online(self: Server, slot_id: int) -> bool:
        return slot_id in self._sessions

    async def deliver(self: Server, slot_id: int) -> bool:
        """Отправить слоту то, чем снимок расходится с желаемым: документ
        конфигурации (deliver_cfg). Возвращает, ушло ли сообщение."""
        return await self.deliver_cfg(slot_id)

    async def deliver_lists(self: Server, slot_id: int) -> bool:
        """Отвезти фиды локальной сети, если у шлюза включён режим без VPN, а
        его отпечаток фидов не совпадает с нашим. Один раз за сессию на набор:
        отвергнутый шлюзом фид не шлём снова до новой сессии или новых фидов."""
        import base64
        import zlib
        gwlink = host().gwlink
        sess = self._sessions.get(slot_id)
        if sess is None or not sess.hello:
            return False
        gw = await asyncio.to_thread(self.services.db.gateway, slot_id)
        if gw is None or not gw.lan_mode:
            return False
        digest = await asyncio.to_thread(self.services.gwlink_lan_feeds_digest)
        if not digest:
            return False
        # Метка отправленного — отпечаток и момент сверки сервера с источниками:
        # подтверждение «у тебя те же» уходит при подключении и после каждой
        # удачной сверки; сами фиды — один раз на отпечаток (отвергнутые не шлём
        # снова до новой сессии или новых фидов), и доставка тех же фидов уже
        # подтверждает текущую сверку — лишнего lists_ok следом не нужно.
        checked = await asyncio.to_thread(self.services.gwlink_lan_feeds_checked)
        mark = f"{digest}@{checked}"
        if sess.lists_have == digest:
            # Без подтверждения в долгой сессии шлюз показывал бы дату последнего
            # изменения фидов как «обновлены», будто списки застыли, а его запас
            # на своё скачивание протухал бы через 12 часов неизменных фидов.
            if sess.lists_sent == mark:
                return False
            sess.lists_sent = mark                # метка ДО отправки: такт и снимок не шлют дважды
            return await self.send(slot_id, "lists_ok", {"hash": digest})
        if sess.lists_sent.split("@", 1)[0] == digest:
            return False
        sess.lists_sent = mark                    # метка ДО отправки
        feeds = await asyncio.to_thread(self.services.gwlink_lan_feeds)
        if feeds.get("hash") != digest:
            return False
        packed = zlib.compress(json.dumps({"domains": feeds["domains"], "nets": feeds["nets"]},
                                          ensure_ascii=False).encode(), 9)
        z = base64.b64encode(packed).decode()
        parts = [z[i:i + gwlink.CHUNK] for i in range(0, len(z), gwlink.CHUNK)] or [""]
        if len(parts) > gwlink.MAX_CHUNKS:
            log.warning("канал линка: фиды слишком велики (%s частей) — не шлю, шлюз качает сам",
                        len(parts))
            return False
        log.info("канал линка: слоту %s уходят фиды локальной сети (%s ч.)", slot_id, len(parts))
        if len(parts) == 1:
            return await self.send(slot_id, "lists", {"hash": digest, "z": z})
        for i, part in enumerate(parts):
            if not await self.send(slot_id, "lists_part",
                                   {"hash": digest, "i": i, "n": len(parts), "z": part}):
                return False
        return True

    async def deliver_peer_services(self: Server, slot_id: int) -> bool:
        """Сервисы соседних сетей: отвезти слоту записи соседей, если их
        отпечаток не совпал ни с тем, что шлюз назвал своим, ни с уже ушедшим в
        этой сессии. Пустое к пустому не едет: отпечаток пустого списка — пустая
        строка, а «ещё не слали» — None."""
        gwlink = host().gwlink
        sess = self._sessions.get(slot_id)
        if sess is None or not sess.hello:
            return False
        fn = self.services.gwlink_peer_services_for
        gw = await asyncio.to_thread(self.services.db.gateway, slot_id)
        if gw is None:
            return False
        # снимка слота ещё нет (первая сессия, снят слот): что применено на
        # шлюзе — неизвестно, а пустой список следом за полным — два рестарта
        # dnsmasq; снимок придёт сразу после hello и позовёт нас сам
        if not await asyncio.to_thread(self.services.gwlink_snapshot, gw.id):
            return False
        digest, items = await asyncio.to_thread(fn, gw)
        if digest and digest == sess.svc_have:      # у шлюза уже это — считается подтверждением
            await asyncio.to_thread(self.services.gwlink_peer_services_hello_ack, gw.id, digest)
            return False
        if digest == sess.svc_have or digest == sess.svc_sent:
            return False
        sess.svc_sent = digest                     # метка ДО отправки
        log.info("канал линка: слоту %s уходят сервисы соседей (%s)", slot_id, len(items))
        return await self.send(slot_id, "peer_svc", {"hash": digest, "items": items},
                               pad=gwlink.PAD_SNAP)

    async def deliver_own(self: Server, slot_id: int) -> bool:
        """Канон своих списков — слоту с режимом без VPN и агентом, назвавшим
        own_hash в hello: отпечаток (свой у каждого слота — в нём upto его правок)
        не совпал ни с названным шлюзом, ни с ушедшим в этой сессии."""
        gwlink = host().gwlink
        sess = self._sessions.get(slot_id)
        if sess is None or not sess.hello or sess.own_have is None:
            return False
        fn = self.services.gwlink_own_for
        gw = await asyncio.to_thread(self.services.db.gateway, slot_id)
        if gw is None or not gw.lan_mode:
            return False
        digest, body = await asyncio.to_thread(fn, gw)
        if digest == sess.own_have:                 # у шлюза уже этот канон — считается подтверждением
            await asyncio.to_thread(self.services.gwlink_own_hello_ack, gw.id, digest)
            return False
        if digest == sess.own_sent:
            return False
        sess.own_sent = digest
        log.info("канал линка: слоту %s уходят свои списки (%s)", slot_id, len(body.get("items") or []))
        return await self.send(slot_id, "own_set", body, pad=gwlink.PAD_SNAP)

    def _slot_words(self: Server, slot_id: int) -> dict[str, Any]:
        """(standby, name, lan_virtual) по базе, без опроса интерфейсов:
        приветствие не должно ждать exec на каждый слот. lan_virtual — адреса в
        туннеле сети слота (агент только показывает); пространство неисправно
        или подсетей нет — пусто."""
        standby, name, virtual = False, "", []
        slots = self.services.db.gateways()
        for g in slots:
            dev = self.services.db.get_device(g.device_id) if g.device_id else None
            if g.id == slot_id:
                if dev is not None:
                    name = dev.name + (f" ({g.label})" if getattr(g, "label", "") else "")
                try:
                    # пространство — по уже загруженным слотам, один раз на вызов
                    virtual = [twin for _real, twin in self.services.lan_twins(g, slots)]
                except Exception as e:                    # noqa: BLE001 — роль важнее показа
                    # такт живости зовёт это каждые две минуты: одно предупреждение на текст
                    if self.__dict__.get("_twins_warned") != str(e):
                        self.__dict__["_twins_warned"] = str(e)
                        log.warning("канал линка: адреса в туннеле слота %s: %s", slot_id, e)
            elif dev is not None:
                standby = True
        return {"standby": standby, "name": name, "lan_virtual": virtual}

    async def deliver_cfg(self: Server, slot_id: int) -> bool:
        """Документ конфигурации слоту: по расхождению отпечатков снимка с
        желаемым, один раз за сессию на отпечаток документа (временный отказ
        агента снимает метку — см. cfg_ack). Снимка с отпечатками нет (агент
        до 3.3.0) — нечего сверять, документ не уходит."""
        gwlink = host().gwlink
        sess = self._sessions.get(slot_id)
        if sess is None or not sess.hello:
            return False
        gw = await asyncio.to_thread(self.services.db.gateway, slot_id)
        if gw is None:
            return False
        doc = await asyncio.to_thread(self.services.gwcfg_due, gw)
        if not doc:
            return False
        if sess.cfg_sent == doc["hash"]:
            return False
        sess.cfg_sent = doc["hash"]
        log.info("канал линка: слоту %s уходит документ конфигурации №%s", slot_id, doc["gen"])
        return await self.send(slot_id, "cfg", doc, pad=gwlink.PAD_SNAP)

    def _server_adapters(self: Server, handle: str) -> list[dict[str, str]]:
        """Адаптеры сервера для новой формы канала: его бот — если он поднят."""
        if not handle:
            return []
        name = str(getattr(self.services, "bot_name", "") or "")[:64]
        return [{"p": idwire.PROVIDER, "handle": handle[:32], "name": name}]

    async def send_role(self: Server, slot_id: int) -> bool:
        """Сказать агенту, активный он или резерв, — только при смене. Сам он
        этого знать не может: решает автомат переключения здесь, на ВПС."""
        config = host().config
        sess = self._sessions.get(slot_id)
        if sess is None or not sess.hello:
            return False                      # до hello не отправится — и пометить нельзя
        active = await asyncio.to_thread(self.services.active_gateway)
        is_active = active is not None and active.id == slot_id
        # вместе с ролью — есть ли другой шлюз и как слот назван у сервера:
        # агенту это нужно для честных хвостов и заголовка рецепта роутера
        # и версию сервера: по ней агент выбирает цель обновления (roles.gw.needs_main);
        # адреса в туннеле сети слота меняются с подсетями — role уходит заново сам
        payload = {"active": is_active, **await asyncio.to_thread(self._slot_words, slot_id),
                   "caps": list(SERVER_CAPS), "server": config.INSTALLED_VERSION,
                   # бот сервера — ссылкой в чате шлюза («вопрос о восстановлении — в чате …»)
                   "bot": str(getattr(self.services, "bot_username", "") or "")[:64]}
        if id1.CAP in sess.caps:
            # шлюз назвал новую форму канала: сервер называет её в ответ и вместо имени
            # одного бота шлёт перечень своих адаптеров; шлюзу без неё — прежнее слово
            payload["caps"] = list(id1.server_caps(sess.caps))
            payload["adapters"] = self._server_adapters(payload.pop("bot"))
        if sess.role_sent == payload:
            return False
        sess.role_sent = payload
        return await self.send(slot_id, "role", payload)

    async def deliver_all(self: Server) -> None:
        """Такт живости: у каждой живой сессии проверить, нечего ли доставить.
        Локальная сверка в БД; по сети уходит только то, что разошлось."""
        for slot_id in list(self._sessions):
            try:
                await self.deliver(slot_id)
                await self.deliver_lists(slot_id)
                await self.deliver_peer_services(slot_id)
                await self.deliver_own(slot_id)
                await self.deliver_rekey(slot_id)
                await self.send_role(slot_id)
            except Exception as e:                        # noqa: BLE001
                log.warning("канал линка: доставка слоту %s: %s", slot_id, e)
