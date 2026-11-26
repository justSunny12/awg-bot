BEGIN TRANSACTION;
CREATE TABLE client_block_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    block_reason        INTEGER NOT NULL,             -- снятая маска (что за биты были)
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE client_grace (
    client_id           INTEGER PRIMARY KEY,
    grace_used          INTEGER NOT NULL DEFAULT 0,   -- 0/1: бралась ли отсрочка в текущем периоде
    grace_pending_cut   INTEGER NOT NULL DEFAULT 0,   -- сек «долга», вычесть из следующего периода
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);
CREATE TABLE client_grace_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    grace_used          INTEGER NOT NULL DEFAULT 0,
    grace_pending_cut   INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE client_pause (
    client_id           INTEGER PRIMARY KEY,
    pause_active_since  TEXT,                         -- ISO входа; NULL = не на паузе (но строка может жить ради used_days)
    pause_reserved_days INTEGER NOT NULL DEFAULT 0,   -- зарезервировано дней вперёд (user/admin_fixed)
    pause_used_days     INTEGER NOT NULL DEFAULT 0,   -- израсходовано дней за период (только user)
    -- Счёт дней паузы (v2.22.0): годовая — 28 за период, ежемесячная — +2 за
    -- каждое своевременное продление (накопление до 12 таких). Вход в паузу
    -- списывает резерв, досрочный выход возвращает неиспользованное.
    pause_balance_days  INTEGER NOT NULL DEFAULT 0,
    pause_mode          TEXT,                         -- user | admin_fixed | admin_open
    pause_saved_end     TEXT,                         -- снимок period_end для admin_open
    resume_code         TEXT,                         -- одноразовый код email-выхода (NULL вне паузы)
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);
INSERT INTO "client_pause" VALUES(3,NULL,0,0,28,NULL,NULL,NULL);
CREATE TABLE client_pause_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    pause_active_since  TEXT,
    pause_reserved_days INTEGER NOT NULL DEFAULT 0,
    pause_used_days     INTEGER NOT NULL DEFAULT 0,
    pause_balance_days  INTEGER NOT NULL DEFAULT 0,
    pause_mode          TEXT,
    pause_saved_end     TEXT,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE client_quota (
    client_id           INTEGER PRIMARY KEY,
    traffic_limit       INTEGER NOT NULL DEFAULT 0,   -- байты, тотал-потолок за месяц; 0 = безлимит
    bonus_bytes         INTEGER NOT NULL DEFAULT 0,   -- разовая доп.квота текущего месяца
    bonus_granted_month INTEGER NOT NULL DEFAULT 0,   -- 0/1: выдавали ли доп.квоту в этом месяце
    traffic_notified    TEXT    NOT NULL DEFAULT '',  -- CSV меток трафик-уведомлений, сброс 1-го числа
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);
INSERT INTO "client_quota" VALUES(1,0,0,0,'');
INSERT INTO "client_quota" VALUES(2,0,0,0,'');
INSERT INTO "client_quota" VALUES(3,0,0,0,'');
CREATE TABLE client_quota_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    traffic_limit       INTEGER NOT NULL DEFAULT 0,
    bonus_bytes         INTEGER NOT NULL DEFAULT 0,
    bonus_granted_month INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE client_routing_domains (
    client_id           INTEGER NOT NULL,
    domain              TEXT    NOT NULL,             -- нормализованный (нижний регистр, без схемы/www)
    added_at            TEXT    NOT NULL,
    PRIMARY KEY (client_id, domain),
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);
CREATE TABLE client_subscription (
    client_id           INTEGER PRIMARY KEY,
    period_start        TEXT,                         -- ISO-8601 UTC+3; NULL у служебного
    period_end          TEXT,                         -- ISO-8601 UTC+3; NULL у служебного/бессрочного
    period_kind         TEXT,                         -- day|week|month|year|never
    status              TEXT    NOT NULL DEFAULT 'active',   -- active | expired
    notified_thresholds TEXT    NOT NULL DEFAULT '',  -- CSV порогов истечения
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE
);
INSERT INTO "client_subscription" VALUES(1,NULL,NULL,NULL,'active','');
INSERT INTO "client_subscription" VALUES(2,'2026-11-05T15:31:16+03:00',NULL,NULL,'active','');
INSERT INTO "client_subscription" VALUES(3,'2026-11-05T15:31:16+03:00','2027-11-05T15:31:16+03:00','year','active','');
CREATE TABLE client_subscription_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    period_start        TEXT,
    period_end          TEXT,                         -- плановый конец (может ≠ archived_at)
    period_kind         TEXT,
    status              TEXT,
    archived_at         TEXT    NOT NULL,             -- фактический момент закрытия
    close_reason        TEXT
);
CREATE TABLE clients (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id               INTEGER UNIQUE,               -- nullable: до активации инвайта NULL
    name                TEXT    NOT NULL,
    device_limit        INTEGER NOT NULL DEFAULT 1,
    block_reason        INTEGER NOT NULL DEFAULT 0,   -- маска ClientBlock; 0 = не заблокирован
    activation_status   TEXT    NOT NULL DEFAULT 'pending',  -- pending | active
    invite_code         TEXT,                         -- гасится (NULL) после активации
    is_service          INTEGER NOT NULL DEFAULT 0,   -- 1 = служебный «Устройства без пользователя»
    created_at          TEXT    NOT NULL,
    -- Тип профиля: owner — со своей подпиской; guest —
    -- гость без подписки, держит переданные ему устройства одного владельца.
    kind                TEXT    NOT NULL DEFAULT 'owner',
    -- Имя Telegram-аккаунта (first + last name) — для ссылок на человека в
    -- текстах; обновляет middleware по каждому сообщению, пусто — ещё не писал.
    tg_name             TEXT    NOT NULL DEFAULT '',
    tg_name_at          TEXT,                         -- когда имя обновлялось; NULL — никогда
    tg_username         TEXT    NOT NULL DEFAULT '',  -- публичный @username, если есть: ссылка t.me/ работает у всех
    -- Условная маршрутизация. Здесь только
    -- РАЗРЕШЕНИЕ админа; само «включено» живёт пер-девайсно (devices.routing_on),
    -- а состояние профиля выводится из него. Снятие разрешения гасит эффект, но
    -- флаги устройств НЕ стирает: вернул разрешение — настройка восстановилась.
    routing_allowed     INTEGER NOT NULL DEFAULT 0    -- 0/1: админ разрешил фичу клиенту
);
INSERT INTO "clients" VALUES(1,NULL,'Устройства без пользователя',0,0,'active',NULL,1,'2026-11-05T15:31:15+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(2,100000001,'Администратор',0,0,'active','C6aUcQO1nxcM',0,'2026-11-05T15:31:16+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(3,200000101,'Анна',2,0,'active',NULL,0,'2026-11-05T15:31:16+03:00','owner','',NULL,'',1);
CREATE TABLE clients_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,             -- исходный id (снимок на момент удаления)
    tg_id               INTEGER,
    name                TEXT,
    device_limit        INTEGER,
    block_reason        INTEGER,
    is_service          INTEGER,
    created_at          TEXT,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE device_friend (
    device_id           INTEGER PRIMARY KEY,
    friend_tg_id        INTEGER,
    friend_code         TEXT,                            -- инвайт-код
    friend_status       TEXT,                            -- pending
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
CREATE TABLE device_friend_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id           INTEGER NOT NULL,
    client_id           INTEGER,                      -- владелец на момент архивации (для сшивки)
    friend_tg_id        INTEGER,
    friend_code         TEXT,
    friend_status       TEXT,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE device_quota_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id           INTEGER NOT NULL,
    client_id           INTEGER,
    traffic_limit       INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE device_traffic (
    device_id           INTEGER PRIMARY KEY,
    traffic_limit       INTEGER NOT NULL DEFAULT 0,      -- байты, лимит устройства за месяц; 0 = безлимит
    traffic_rx_month    INTEGER NOT NULL DEFAULT 0,
    traffic_tx_month    INTEGER NOT NULL DEFAULT 0,
    traffic_rx_period   INTEGER NOT NULL DEFAULT 0,
    traffic_tx_period   INTEGER NOT NULL DEFAULT 0,
    rf_rx_month         INTEGER NOT NULL DEFAULT 0,      -- РФ-часть потребления за месяц (v3.1.0)
    rf_tx_month         INTEGER NOT NULL DEFAULT 0,
    last_handshake      INTEGER,                         -- unix; не затираем пустым
    missing_count       INTEGER NOT NULL DEFAULT 0,      -- сверок подряд без peer в конфиге
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
INSERT INTO "device_traffic" VALUES(1,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(2,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(3,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(4,0,0,0,0,0,0,0,NULL,0);
CREATE TABLE devices (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id           INTEGER NOT NULL,
    name                TEXT    NOT NULL,
    private_key         TEXT,                            -- nullable: NULL у пиров, подхваченных с сервера (карантин)
    public_key          TEXT    NOT NULL UNIQUE,         -- = clientId в терминах awg
    preshared_key       TEXT    NOT NULL,
    address             TEXT    NOT NULL UNIQUE,         -- 10.8.1.X ; UNIQUE = аллокатор
    block_reason        INTEGER NOT NULL DEFAULT 0,      -- маска DeviceBlock; 0 = не заблокирован
    routing_on          INTEGER NOT NULL DEFAULT 0,      -- 0/1: условная маршрутизация НА ЭТОМ устройстве
    -- Интерфейс, на котором живёт пир. ПУСТАЯ строка = интерфейс по умолчанию
    -- (config.AWG_INTERFACE), а не «неизвестно»: так миграция БД обходится без
    -- бэкфилла, а после переезда значение нормализуется обратно в пустое.
    iface               TEXT    NOT NULL DEFAULT '',
    is_gateway          INTEGER NOT NULL DEFAULT 0,      -- УСТАРЕЛО (v2.24.0): слоты шлюзов — таблица gateways; колонка пуста
    -- id старой строки у двойника, рождённого переездом. NULL = обычное
    -- устройство. По имени пару не собрать: name не уникален и его правят
    -- прямо в окне переезда.
    twin_of             INTEGER,
    created_at          TEXT    NOT NULL,
    -- Держатель: кто управляет устройством через бота,
    -- если не владелец. Слот, квота, подписка — у владельца (client_id).
    -- NULL = своё устройство.
    holder_client_id    INTEGER,
    FOREIGN KEY (client_id) REFERENCES clients(id) ON DELETE CASCADE,
    FOREIGN KEY (holder_client_id) REFERENCES clients(id) ON DELETE SET NULL
);
INSERT INTO "devices" VALUES(1,2,'Админ','HDahmRDmEuh8JJhm+BkJpBbKZKF5lpcbi2/6wETh49M=','PycwaYJyMJKx6F9szhlA8PnTy8VB3iTKM80n3Qz0Hg8=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.2',0,0,'',0,NULL,'2026-11-05T15:31:16+03:00',NULL);
INSERT INTO "devices" VALUES(2,3,'Телефон','xNXsjvVGPUuL8yPcdSXfJdP+rKTfFJf4iDBYq6WKaQk=','PMdos42T32TkCeQoVF4zlnED/UGoU97y9GjA+dqw+xM=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.3',0,1,'',0,NULL,'2026-11-05T15:31:16+03:00',NULL);
INSERT INTO "devices" VALUES(3,2,'Шлюз 1','JkmjW+wiBsmBbZ3qBasZcpwitE2JO0Jb267PLbrMusQ=','e+WprvfFczzPD6Diov2AdT7G04sxWAEjw4HuSUzrEHo=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.4',0,0,'',0,NULL,'2026-11-05T15:31:16+03:00',NULL);
INSERT INTO "devices" VALUES(4,2,'Шлюз 2','XZGUuh7WDQdwxbQz6oCPetyayViw/YM4dnJrj6tdTIM=','jw90ynRPiujI0jfGA9TIUKX/YYD1Vp1iwKK2KmC1408=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.5',0,0,'',0,NULL,'2026-11-05T15:31:16+03:00',NULL);
CREATE TABLE devices_histories (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id           INTEGER NOT NULL,
    client_id           INTEGER,
    name                TEXT,
    public_key          TEXT,
    address             TEXT,
    block_reason        INTEGER,
    traffic_limit       INTEGER,                      -- лимит на момент снимка
    created_at          TEXT,
    archived_at         TEXT    NOT NULL,
    close_reason        TEXT
);
CREATE TABLE gateways (
    id            INTEGER PRIMARY KEY,                   -- номер слота: 1, 2 …
    device_id     INTEGER NOT NULL UNIQUE,               -- аплинк шлюза — устройство админа
    link_if       TEXT    NOT NULL UNIQUE,               -- awglink, awglink2
    link_port     INTEGER NOT NULL UNIQUE,               -- 443, 8443
    link_cidr     TEXT    NOT NULL UNIQUE,               -- 10.99.99.0/30
    preferred     INTEGER NOT NULL DEFAULT 0,            -- 0/1: берёт трафик при холодном старте
    lan_subnets   TEXT    NOT NULL DEFAULT '',           -- локальные подсети за шлюзом, через пробел
    label         TEXT    NOT NULL DEFAULT '',           -- подпись места («дача»)
    lan_mode      INTEGER NOT NULL DEFAULT 0,            -- 0/1: «за шлюзом — без VPN»
    created_at    TEXT    NOT NULL,
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
INSERT INTO "gateways" VALUES(1,3,'awglink',443,'10.99.99.0/30',1,'192.168.68.0/24','Офис',0,'2026-11-05T15:31:16+03:00');
INSERT INTO "gateways" VALUES(2,4,'awglink2',8443,'10.99.99.4/30',0,'192.168.70.0/24','Склад',0,'2026-11-05T15:31:16+03:00');
CREATE TABLE jrn_counts (
    s             INTEGER PRIMARY KEY AUTOINCREMENT,     -- номер пачки у получателя (jrn_seen) — только растёт
    month         TEXT    NOT NULL,                      -- 'YYYY-MM' по поясу бота
    device_id     INTEGER NOT NULL,
    rx            INTEGER NOT NULL DEFAULT 0,
    tx            INTEGER NOT NULL DEFAULT 0,
    rf_rx         INTEGER NOT NULL DEFAULT 0,
    rf_tx         INTEGER NOT NULL DEFAULT 0,
    hs            INTEGER                                -- последнее рукопожатие (unix), максимум
);
CREATE TABLE jrn_events (
    i             INTEGER PRIMARY KEY AUTOINCREMENT,     -- сквозной номер линии: не переиспользуется и после удаления
    e             INTEGER NOT NULL,                      -- эпоха
    t             TEXT    NOT NULL,                      -- таблица
    op            TEXT    NOT NULL,                      -- I | U | D | month | period | tmerge
    k             TEXT    NOT NULL,                      -- JSON ключа строки (или аргументов операции)
    c             TEXT,                                  -- JSON: колонки решений → новые значения
    o             TEXT,                                  -- JSON: прежние значения тех же колонок
    at            TEXT    NOT NULL
);
CREATE TABLE jrn_meta (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    epoch         INTEGER NOT NULL DEFAULT 0,            -- номер права записи; растёт на каждой передаче
    holder        TEXT    NOT NULL DEFAULT 'self',       -- self | peer (гость)
    role          TEXT    NOT NULL DEFAULT 'holder',     -- holder | follower: пишет ли решения этот процесс
    capture       INTEGER NOT NULL DEFAULT 0,            -- 1 — пара с журналом: решения пишутся событиями
    applying      INTEGER NOT NULL DEFAULT 0,
    applied       INTEGER NOT NULL DEFAULT 0,            -- последний применённый номер чужого события
    acked         INTEGER NOT NULL DEFAULT 0,            -- последний номер, подтверждённый резервом
    snap_i        INTEGER NOT NULL DEFAULT 0,            -- не используется (снимок — rsv_jrn_out.snap_i); снять при следующей правке схемы
    fork_i        INTEGER NOT NULL DEFAULT 0,            -- точка расхождения последней передачи
    cnt_bn        INTEGER NOT NULL DEFAULT 0,            -- пачки счётчиков этого хоста: последний выданный номер,
    cnt_ack       INTEGER NOT NULL DEFAULT 0,            --   последний подтверждённый,
    cnt_s0        INTEGER NOT NULL DEFAULT 0,            --   строки последней пачки (s0, s1]
    cnt_s1        INTEGER NOT NULL DEFAULT 0,
    changed_at    TEXT    NOT NULL DEFAULT '',           -- момент последней передачи (для диагностики: sqlite3)
    why           TEXT    NOT NULL DEFAULT ''            -- факт передачи (для диагностики: sqlite3)
);
INSERT INTO "jrn_meta" VALUES(1,0,'self','holder',0,0,0,0,0,0,0,0,0,0,'','');
CREATE TABLE jrn_seen (
    host          TEXT    PRIMARY KEY,
    s             INTEGER NOT NULL
);
CREATE TABLE jrn_tail (
    i             INTEGER PRIMARY KEY,
    e             INTEGER NOT NULL,
    t             TEXT    NOT NULL,
    op            TEXT    NOT NULL,
    k             TEXT    NOT NULL,
    c             TEXT,
    o             TEXT,
    at            TEXT    NOT NULL,
    state         TEXT    NOT NULL DEFAULT 'wait'        -- hold (отложен до точки расхождения) | wait (откачен, к отправке)
);
CREATE TABLE migration_cohort (
    device_id           INTEGER PRIMARY KEY,             -- id СТАРОГО устройства
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
CREATE TABLE reserve_peer (
    id            INTEGER PRIMARY KEY,
    name          TEXT    NOT NULL DEFAULT '',           -- имя сервера резерва (его client_config.server_name)
    host          TEXT    NOT NULL,                      -- собственный адрес резерва
    pair_if       TEXT    NOT NULL,                      -- awgpair
    pair_port     INTEGER NOT NULL,                      -- порт линка пары у меня
    peer_port     INTEGER NOT NULL,                      -- порт линка пары у резерва
    pair_cidr     TEXT    NOT NULL,                      -- 10.99.98.0/30
    listener      INTEGER NOT NULL DEFAULT 0,            -- 1: канал пары слушаю я (пригласивший)
    bot_username  TEXT    NOT NULL DEFAULT '',           -- @бот резерва: ссылка в мою роль у него
    peer_admin_id INTEGER NOT NULL DEFAULT 0,            -- ADMIN_ID другой стороны: его роль в моём боте
    created_at    TEXT    NOT NULL
);
CREATE TABLE reserve_traffic_monthly (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    month         TEXT    NOT NULL,                      -- 'YYYY-MM' по поясу бота
    dir           TEXT    NOT NULL,                      -- out | in
    rx            INTEGER NOT NULL DEFAULT 0,
    tx            INTEGER NOT NULL DEFAULT 0,
    archived_at   TEXT    NOT NULL
);
CREATE TABLE rf_samples (
    device_id           INTEGER PRIMARY KEY,
    last_up             INTEGER NOT NULL,
    last_dn             INTEGER NOT NULL,
    last_update         TEXT    NOT NULL,
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
CREATE TABLE server_state (
    key                 TEXT PRIMARY KEY,
    value               TEXT NOT NULL
);
INSERT INTO "server_state" VALUES('db_line','b424594945480e2b');
INSERT INTO "server_state" VALUES('service_started_at','2026-01-01T00:00:00+03:00');
INSERT INTO "server_state" VALUES('last_server_ok','1');
INSERT INTO "server_state" VALUES('admin_bootstrap_device','1');
INSERT INTO "server_state" VALUES('bot_identity','38a6798b000f870d');
INSERT INTO "server_state" VALUES('gw_bot_me_1','{"username": "gw1_example_bot", "name": "Шлюз 1", "token_id": "4d042b93d857"}');
INSERT INTO "server_state" VALUES('gwlink_session_1','since=2026-11-05T15:31:16+03:00 agent=4.2.0 proto=2 caps=cfg1,rsv1,quo1,keep1,own1');
INSERT INTO "server_state" VALUES('gwlink_caps_1','cfg1,rsv1,quo1,keep1,own1');
INSERT INTO "server_state" VALUES('gwlink_seen_1','2026-11-05T15:31:16+03:00');
INSERT INTO "server_state" VALUES('gwlink_error_1','');
INSERT INTO "server_state" VALUES('gwlink_snap_1','{"bundle": {"admin_ips": "10.8.1.2", "lan_subnets": "192.168.68.0/24", "lan_mode": "1", "resolver": "10.9.1.1", "peer_lan_nets": ""}, "link_contract": "1", "mark_status": "confirmed", "agent_version": "4.2.0", "boot_id": "111111111111111111111111111111111111", "ts": "2026-11-05T15:31:16+03:00", "awg_generation": 1, "agent_bot": {"username": "gw1_example_bot", "name": "Шлюз 1"}, "egress_ok": true}');
INSERT INTO "server_state" VALUES('gwlink_snap_rev_1','1');
INSERT INTO "server_state" VALUES('gwlink_snap_at_1','2026-11-05T15:31:16+03:00');
INSERT INTO "server_state" VALUES('gwlink_snap_ts_1','2026-11-05T15:31:16+03:00');
INSERT INTO "server_state" VALUES('gw_bot_me_2','{"username": "gw2_example_bot", "name": "Шлюз 2", "token_id": "d7919b0a7dea"}');
INSERT INTO "server_state" VALUES('gwlink_session_2','since=2026-11-05T15:31:16+03:00 agent=4.2.0 proto=2 caps=cfg1,rsv1,quo1,keep1,own1');
INSERT INTO "server_state" VALUES('gwlink_caps_2','cfg1,rsv1,quo1,keep1,own1');
INSERT INTO "server_state" VALUES('gwlink_seen_2','2026-11-05T15:31:16+03:00');
INSERT INTO "server_state" VALUES('gwlink_error_2','');
INSERT INTO "server_state" VALUES('gwlink_snap_2','{"bundle": {"admin_ips": "10.8.1.2", "lan_subnets": "192.168.70.0/24", "lan_mode": "1", "resolver": "10.9.1.1", "peer_lan_nets": ""}, "link_contract": "1", "mark_status": "confirmed", "agent_version": "4.2.0", "boot_id": "222222222222222222222222222222222222", "ts": "2026-11-05T15:31:16+03:00", "awg_generation": 1, "agent_bot": {"username": "gw2_example_bot", "name": "Шлюз 2"}, "egress_ok": true}');
INSERT INTO "server_state" VALUES('gwlink_snap_rev_2','1');
INSERT INTO "server_state" VALUES('gwlink_snap_at_2','2026-11-05T15:31:16+03:00');
INSERT INTO "server_state" VALUES('gwlink_snap_ts_2','2026-11-05T15:31:16+03:00');
INSERT INTO "server_state" VALUES('gwlink_own_cap_1','1');
INSERT INTO "server_state" VALUES('gwlink_own_cap_2','1');
INSERT INTO "server_state" VALUES('gwlink_own_lists','{"gen": "56eabcce", "ver": 2, "items": {"example.org": ["vpn", 1, "2026-11-05T15:31:16+03:00"], "example.net": ["vpn", 2, "2026-11-05T15:31:16+03:00"]}}');
INSERT INTO "server_state" VALUES('gwlink_own_upto_1','r1 2');
INSERT INTO "server_state" VALUES('gwlink_own_rej_1','[["example.com", "не домен"]]');
INSERT INTO "server_state" VALUES('gwlink_own_upto_2','r2 1');
INSERT INTO "server_state" VALUES('gwlink_own_rej_2','');
INSERT INTO "server_state" VALUES('gwlink_own_ack_2','{"ok": true, "hash": "54355227239170981abd514ccf979ffdb5c6e08c4b6b6f9c5628d3b609d33ba0", "n": 3, "at": "2026-11-05T15:31:16+03:00", "error": ""}');
INSERT INTO "server_state" VALUES('gwkeep_1','{"v": 1, "hash": "3a6f8daa569db210", "at": "2026-11-05T15:31:16+03:00", "got": "2026-11-05T15:31:16+03:00", "agent": "4.2.0", "dev": "e+WprvfFczzPD6Diov2AdT7G04sxWAEjw4HuSUzrEHo=", "items": {"conf": {"quiet_hours.quiet_hours_enabled": false, "quiet_hours.quiet_hours_start": 20, "quiet_hours.quiet_hours_end": 7, "resource_alerts.enabled": true, "resource_alerts.thresholds_percent.cpu": 80, "resource_alerts.thresholds_percent.ram": 80, "resource_alerts.thresholds_percent.disk": 80, "notifications.email_fallback": false, "app.monitoring.alert_streak": 5}, "fw": {"SSH_FILTER": "0", "SSH_ALLOW": ""}, "mail": null}}');
INSERT INTO "server_state" VALUES('rt_infra_bad','');
INSERT INTO "server_state" VALUES('lanmap_text','#!/usr/sbin/nft -f
# awg-bot: адреса в туннеле для локальных сетей шлюзов (таблица awg_lan_map).
# Текст собирает бот из БД и ставит сам — правки руками перезапишутся.
table inet awg_lan_map
delete table inet awg_lan_map
table inet awg_lan_map {
    set real1 { type ipv4_addr; flags interval; elements = { 192.168.68.0/24 } }
    set real2 { type ipv4_addr; flags interval; elements = { 192.168.70.0/24 } }

    chain slot_zone {
        type filter hook prerouting priority raw; policy accept;
        iifname != { "awglink", "awglink2" } ip daddr != 10.240.0.0/12 accept
        fib daddr type local accept
        iifname "awglink" ip saddr @real1 ip daddr 10.241.0.0/16 ct zone set 19 accept
        iifname "awglink2" ip saddr @real2 ip daddr 10.240.0.0/16 ct zone set 19 accept
        iifname "awglink" ip saddr @real1 ct zone set 2 accept
        iifname "awglink2" ip saddr @real2 ct zone set 3 accept
        ip daddr 10.240.0.0/16 ct zone set 2 accept
        ip daddr 10.241.0.0/16 ct zone set 3 accept
    }

    chain slot_mark {
        type filter hook prerouting priority mangle; policy accept;
        ip daddr 10.240.0.0/16 meta mark set meta mark or 0x2
        ip daddr 10.241.0.0/16 meta mark set meta mark or 0x4
    }

    chain twin_dnat {
        type nat hook prerouting priority dstnat - 10; policy accept;
        dnat ip prefix to ip daddr map { 10.240.68.0/24 : 192.168.68.0/24, 10.241.70.0/24 : 192.168.70.0/24 }
    }

    chain twin_snat {
        type nat hook postrouting priority srcnat - 10; policy accept;
        iifname "awglink" snat ip prefix to ip saddr map { 192.168.68.0/24 : 10.240.68.0/24 }
        iifname "awglink2" snat ip prefix to ip saddr map { 192.168.70.0/24 : 10.241.70.0/24 }
    }

    chain twin_guard {
        type filter hook forward priority filter - 10; policy accept;
        ip daddr 10.240.0.0/12 drop
        meta mark and 0x2 == 0x2 oifname != "awglink" drop
        meta mark and 0x4 == 0x4 oifname != "awglink2" drop
    }
}
');
INSERT INTO "server_state" VALUES('routing_gw_1_up_streak','3');
INSERT INTO "server_state" VALUES('routing_gw_2_up_streak','3');
INSERT INTO "server_state" VALUES('routing_link_ok','1');
INSERT INTO "server_state" VALUES('routing_gw_1_down_since','');
INSERT INTO "server_state" VALUES('routing_gw_2_down_since','');
CREATE TABLE server_traffic_monthly (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    month               TEXT    NOT NULL,
    rf_rx               INTEGER NOT NULL DEFAULT 0,
    rf_tx               INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL
);
CREATE TABLE traffic_monthly (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id           INTEGER NOT NULL,
    client_id           INTEGER,
    month               TEXT    NOT NULL,             -- 'YYYY-MM' завершившегося месяца
    rx                  INTEGER NOT NULL DEFAULT 0,
    tx                  INTEGER NOT NULL DEFAULT 0,
    rf_rx               INTEGER NOT NULL DEFAULT 0,      -- РФ-часть месяца (v3.1.0)
    rf_tx               INTEGER NOT NULL DEFAULT 0,
    archived_at         TEXT    NOT NULL
);
CREATE TABLE traffic_samples (
    device_id           INTEGER PRIMARY KEY,
    last_rx             INTEGER NOT NULL,
    last_tx             INTEGER NOT NULL,
    last_update         TEXT    NOT NULL,             -- когда счётчики последний раз менялись
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
);
CREATE TABLE ui_state (
    chat_id             INTEGER PRIMARY KEY,
    nav_message_id      INTEGER,              -- id единственного активного нав-сообщения
    content_msg_ids     TEXT                  -- JSON-список id выданных контент-сообщений (ссылка/QR/файл)
);
CREATE INDEX idx_devices_client   ON devices(client_id);
CREATE INDEX idx_devices_holder   ON devices(holder_client_id) WHERE holder_client_id IS NOT NULL;
CREATE INDEX idx_clients_invite   ON clients(invite_code);
CREATE UNIQUE INDEX idx_devices_gateway ON devices(is_gateway) WHERE is_gateway = 1;
CREATE UNIQUE INDEX idx_gateways_preferred ON gateways(preferred) WHERE preferred = 1;
CREATE UNIQUE INDEX idx_rsv_tm_month_dir ON reserve_traffic_monthly(month, dir);
CREATE INDEX idx_sub_end          ON client_subscription(status, period_end);
CREATE INDEX idx_friend_tg        ON device_friend(friend_tg_id);
CREATE INDEX idx_friend_code      ON device_friend(friend_code);
CREATE INDEX idx_h_pause_at   ON client_pause_histories(archived_at);
CREATE INDEX idx_h_pause_cli  ON client_pause_histories(client_id);
CREATE INDEX idx_h_grace_at   ON client_grace_histories(archived_at);
CREATE INDEX idx_h_grace_cli  ON client_grace_histories(client_id);
CREATE INDEX idx_h_sub_at     ON client_subscription_histories(archived_at);
CREATE INDEX idx_h_sub_cli    ON client_subscription_histories(client_id);
CREATE INDEX idx_h_quota_at   ON client_quota_histories(archived_at);
CREATE INDEX idx_h_quota_cli  ON client_quota_histories(client_id);
CREATE INDEX idx_h_friend_at  ON device_friend_histories(archived_at);
CREATE INDEX idx_h_friend_dev ON device_friend_histories(device_id);
CREATE INDEX idx_h_block_at   ON client_block_histories(archived_at);
CREATE INDEX idx_h_block_cli  ON client_block_histories(client_id);
CREATE INDEX idx_h_clients_at ON clients_histories(archived_at);
CREATE INDEX idx_h_devices_at ON devices_histories(archived_at);
CREATE INDEX idx_h_dquota_at   ON device_quota_histories(archived_at);
CREATE INDEX idx_h_dquota_dev  ON device_quota_histories(device_id);
CREATE INDEX idx_tm_at        ON traffic_monthly(archived_at);
CREATE INDEX idx_tm_dev_month ON traffic_monthly(device_id, month);
CREATE INDEX idx_tm_cli       ON traffic_monthly(client_id);
CREATE UNIQUE INDEX idx_devices_twin_uniq ON devices(twin_of) WHERE twin_of IS NOT NULL;
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('clients',3);
INSERT INTO "sqlite_sequence" VALUES('jrn_events',0);
INSERT INTO "sqlite_sequence" VALUES('devices',4);
COMMIT;
