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
INSERT INTO "client_pause" VALUES(4,NULL,0,0,28,NULL,NULL,NULL);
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
INSERT INTO "client_quota" VALUES(4,0,0,0,'');
INSERT INTO "client_quota" VALUES(5,0,0,0,'');
INSERT INTO "client_quota" VALUES(6,0,0,0,'');
INSERT INTO "client_quota" VALUES(7,0,0,0,'');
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
INSERT INTO "client_subscription" VALUES(2,'2026-11-05T15:31:13+03:00',NULL,NULL,'active','');
INSERT INTO "client_subscription" VALUES(3,'2026-11-05T15:31:13+03:00','2027-11-05T15:31:13+03:00','year','active','');
INSERT INTO "client_subscription" VALUES(4,'2026-11-05T15:31:13+03:00','2027-11-05T15:31:13+03:00','year','active','');
INSERT INTO "client_subscription" VALUES(5,'2026-01-01T00:00:00+03:00','2099-01-01T00:00:00+03:00',NULL,'active','');
INSERT INTO "client_subscription" VALUES(6,'2026-01-01T00:00:00+03:00','2099-01-01T00:00:00+03:00',NULL,'active','');
INSERT INTO "client_subscription" VALUES(7,'2026-01-01T00:00:00+03:00','2099-01-01T00:00:00+03:00',NULL,'active','');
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
INSERT INTO "clients" VALUES(1,NULL,'Устройства без пользователя',0,0,'active',NULL,1,'2026-11-05T15:31:13+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(2,100000001,'Администратор',0,0,'active','CPgxbTxKhOeI',0,'2026-11-05T15:31:13+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(3,200000101,'Анна',2,0,'active',NULL,0,'2026-11-05T15:31:13+03:00','owner','Анна К.','2026-11-05T15:31:13+03:00','anna_k',0);
INSERT INTO "clients" VALUES(4,200000102,'Борис',1,0,'active',NULL,0,'2026-11-05T15:31:13+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(5,NULL,'Начальный',3,0,'pending','INV-DUMMY-Начальный',0,'2026-11-05T15:31:13+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(6,NULL,'После снимка',3,0,'pending','INV-DUMMY-После снимка',0,'2026-11-05T15:31:13+03:00','owner','',NULL,'',0);
INSERT INTO "clients" VALUES(7,NULL,'Не подтверждено',3,0,'pending','INV-DUMMY-Не подтверждено',0,'2026-11-05T15:31:13+03:00','owner','',NULL,'',0);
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
INSERT INTO "device_traffic" VALUES(5,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(6,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(7,0,0,0,0,0,0,0,NULL,0);
INSERT INTO "device_traffic" VALUES(8,0,0,0,0,0,0,0,NULL,0);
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
INSERT INTO "devices" VALUES(1,2,'Админ','Pms9dGyJA/y23dDlsD4G2XYqwfJPaFt3C90/201KYcI=','arSmWMbrvX2WeSw4prJpjswiA66IbSoX8XY1b/UWz38=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.2',0,0,'',0,NULL,'2026-11-05T15:31:13+03:00',NULL);
INSERT INTO "devices" VALUES(2,3,'Телефон','80gXdsJd2rHFz6Dd96cvK/eFAUiNthjFSZ2et8vS89I=','gmX1aygkBrADBPCeCMWWELVOY2mSjBtcGDTb0fWw+UY=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.3',0,0,'',0,NULL,'2026-11-05T15:31:13+03:00',NULL);
INSERT INTO "devices" VALUES(3,4,'Ноутбук','rHN5jzVZutWd0ghCiUweOD4Z1gxcs7ZiiiUwRg9ssDc=','el+bp/FGUWs8nIX7yK1SWD+dgu9JP8qM/sTd1n2YPBk=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.4',0,0,'',0,NULL,'2026-11-05T15:31:13+03:00',NULL);
INSERT INTO "devices" VALUES(4,2,'Шлюз 1','h8k8UtifieXoh+nD5AuF8Faxknhf4CDX8hR2jaffMmo=','6qmJd58HfJazyIRNwwwab0zQZ6pWVzyTKz/CkwpW6HU=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.5',0,0,'',0,NULL,'2026-11-05T15:31:13+03:00',NULL);
INSERT INTO "devices" VALUES(5,2,'Шлюз 2','FZ1eNKfZhXRcphV0YkRWknvsnl7BrrliEtC/eGSPcL0=','zeRaGXWJRgbSTV9El0XzLXc2filnVU8AxSkJYzfAx24=','Fzhuzf7aIlScV7e19+EbzJvKJ6e2F50YkP+l55x1Wfc=','10.8.1.6',0,0,'',0,NULL,'2026-11-05T15:31:13+03:00',NULL);
INSERT INTO "devices" VALUES(6,5,'Телефон',NULL,'DUMMY-pub-Начальный','DUMMY-psk','10.8.1.105',0,0,'',0,NULL,'2026-11-05T15:31:13+03:00',NULL);
INSERT INTO "devices" VALUES(7,6,'Телефон',NULL,'DUMMY-pub-После снимка','DUMMY-psk','10.8.1.106',0,0,'',0,NULL,'2026-11-05T15:31:13+03:00',NULL);
INSERT INTO "devices" VALUES(8,7,'Телефон',NULL,'DUMMY-pub-Не подтверждено','DUMMY-psk','10.8.1.107',0,0,'',0,NULL,'2026-11-05T15:31:13+03:00',NULL);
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
INSERT INTO "gateways" VALUES(1,4,'awglink',444,'10.99.99.0/30',1,'','',0,'2026-11-05T15:31:13+03:00');
INSERT INTO "gateways" VALUES(2,5,'awglink2',445,'10.99.99.4/30',0,'','',0,'2026-11-05T15:31:13+03:00');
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
INSERT INTO "jrn_events" VALUES(11,0,'clients','I','{"id":7}','{"id":7,"tg_id":null,"name":"Не подтверждено","device_limit":3,"block_reason":0,"activation_status":"pending","invite_code":"INV-DUMMY-Не подтверждено","is_service":0,"created_at":"2026-11-05T15:31:13+03:00","kind":"owner","tg_name":"","tg_name_at":null,"tg_username":"","routing_allowed":0}',NULL,'2026-11-05T12:31:13.991+00:00');
INSERT INTO "jrn_events" VALUES(12,0,'client_subscription','I','{"client_id":7}','{"client_id":7,"period_start":"2026-01-01T00:00:00+03:00","period_end":"2099-01-01T00:00:00+03:00","period_kind":null,"status":"active","notified_thresholds":""}',NULL,'2026-11-05T12:31:13.991+00:00');
INSERT INTO "jrn_events" VALUES(13,0,'client_quota','I','{"client_id":7}','{"client_id":7,"traffic_limit":0,"bonus_bytes":0,"bonus_granted_month":0,"traffic_notified":""}',NULL,'2026-11-05T12:31:13.991+00:00');
INSERT INTO "jrn_events" VALUES(14,0,'devices','I','{"id":8}','{"id":8,"client_id":7,"name":"Телефон","public_key":"DUMMY-pub-Не подтверждено","preshared_key":"DUMMY-psk","address":"10.8.1.107","block_reason":0,"routing_on":0,"iface":"","is_gateway":0,"twin_of":null,"created_at":"2026-11-05T15:31:13+03:00","holder_client_id":null}',NULL,'2026-11-05T12:31:13.991+00:00');
INSERT INTO "jrn_events" VALUES(15,0,'device_traffic','I','{"device_id":8}','{"traffic_limit":0}',NULL,'2026-11-05T12:31:13.991+00:00');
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
INSERT INTO "jrn_meta" VALUES(1,0,'self','holder',1,0,0,10,0,0,0,0,0,0,'','');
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
INSERT INTO "reserve_peer" VALUES(1,'Beta','198.51.100.7','awgpair',47101,0,'10.99.98.0/30',1,'beta_vpn_bot',424242,'2026-11-05T15:31:13+03:00');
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
INSERT INTO "server_state" VALUES('db_line','5766b8787e81a4e2');
INSERT INTO "server_state" VALUES('service_started_at','2026-01-01T00:00:00+03:00');
INSERT INTO "server_state" VALUES('last_server_ok','1');
INSERT INTO "server_state" VALUES('admin_bootstrap_device','1');
INSERT INTO "server_state" VALUES('bot_identity','986526cc812d7a1c');
INSERT INTO "server_state" VALUES('rsv_invite','');
INSERT INTO "server_state" VALUES('rsv_peer_state','{"name": "Beta", "version": "4.2.0", "caps": ["pair1", "pkg2", "zone1", "guest1", "keys1", "peer1", "hook1", "seal1", "quo1", "ret1", "pult1", "pkg3", "jrn1"], "gen": 0, "ports": [45871], "ready": true, "gw": true, "floor": "4.0.0", "zone": "", "at": "2026-11-05T15:31:13+03:00", "linked_at": "2026-11-05T15:31:13+03:00", "confirmed": true, "linked_msg": [], "out": "home", "inn": "idle", "self_host": "198.51.100.7", "pkg": {"gen": 0, "fp": ""}, "admin_opened": false, "at_ts": 1793881873.967798, "healthy": false, "can_return": false, "in_kind": "", "mem_free": 0, "there": 0, "in_by": "", "in_tg": "", "tg_pult": "", "st_stale": false, "jrn_keep": {}, "jrn_mine": {}, "quo": {}, "rfp": {"offer": false, "why": "", "use": ""}, "session": true, "session_at": "2026-11-05T15:31:13+03:00"}');
INSERT INTO "server_state" VALUES('rsv_peer_admin','{"admin_id": 424242, "opened": false, "bound_at": "2026-11-05T15:31:13+03:00"}');
INSERT INTO "server_state" VALUES('rsv_keys','{"m": "6b4dd464ecafd38558b1ef96d3eef570", "m_gen": 1, "k": "8c8657ce9574eb671bd96068471211edd0beb175eb08de7fb71f0663b7162227", "k_gen": 1, "compromised": false, "created_at": "2026-11-05T15:31:13+03:00"}');
INSERT INTO "server_state" VALUES('rsv_qkeys','{"on": true, "enabled_at": "2026-11-05T15:31:13+03:00", "c_gen": 1, "mc": "7eb52ff07ae0463f29db0ef881374684", "ma": "41c4b8c5f31dcaa77715d73102b9cff4", "code_at": "2026-11-05T15:31:13+03:00", "q_gen": 1, "t": 2, "poly": ["2c47c8ce0078193cd846369b4787698d", "059a6c6cf403182ef3a1f52e3aebb958"], "acked": {}, "poly_at": "2026-11-05T15:31:13+03:00", "poly_m_gen": 1, "m_q_gen": 1, "m_qfs": ["38e2963b8e355169"], "m_qfs_full": true, "holders": {"m_gen": 1, "nodes": ["a1", "a2"]}, "confirmed": true}');
INSERT INTO "server_state" VALUES('rsv_out','{"state": "home", "since": "2026-11-05T15:31:13+03:00", "at_ts": 1793881873.957887, "pult_at": "", "pult_bad": {}, "pult_give_mono": 0}');
INSERT INTO "server_state" VALUES('rsv_in','{"state": "idle", "since": "2026-11-05T15:31:13+03:00"}');
INSERT INTO "server_state" VALUES('rsv_jrn_out','{"snap_i": 5, "reset": false, "snap_next": "2026-11-06T13:06:05+03:00"}');
INSERT INTO "server_state" VALUES('rsv_view','{"compat": {"out": "", "in": ""}, "qprobe_sent": "", "slots_sent": [], "slots_at": ""}');
INSERT INTO "server_state" VALUES('gwlink_session_1','since=2026-11-05T15:31:13+03:00 agent=4.2.0 proto=2 caps=cfg1,rsv1,quo1');
INSERT INTO "server_state" VALUES('gwlink_caps_1','cfg1,rsv1,quo1');
INSERT INTO "server_state" VALUES('gwlink_seen_1','2026-11-05T15:31:13+03:00');
INSERT INTO "server_state" VALUES('gwlink_error_1','');
INSERT INTO "server_state" VALUES('gwlink_session_2','since=2026-11-05T15:31:13+03:00 agent=4.2.0 proto=2 caps=cfg1,rsv1,quo1');
INSERT INTO "server_state" VALUES('gwlink_caps_2','cfg1,rsv1,quo1');
INSERT INTO "server_state" VALUES('gwlink_seen_2','2026-11-05T15:31:13+03:00');
INSERT INTO "server_state" VALUES('gwlink_error_2','');
INSERT INTO "server_state" VALUES('rsv_quorum','{"mine": {"l": "a", "g": 1, "members": ["a", "b", "a1", "a2"], "since": "2026-11-05T15:31:13+03:00"}, "active": {"l": "a", "g": 1, "members": ["a", "b", "a1", "a2"], "acked_at": "2026-11-05T15:31:13+03:00"}}');
INSERT INTO "server_state" VALUES('gwlink_snap_1','{"agent_version": "4.2.0", "ts": "2026-11-05T15:31:13+03:00", "quo": {"w": "see", "since": "", "g": 1, "e": 0, "q": 1}}');
INSERT INTO "server_state" VALUES('gwlink_snap_rev_1','1');
INSERT INTO "server_state" VALUES('gwlink_snap_at_1','2026-11-05T15:31:13+03:00');
INSERT INTO "server_state" VALUES('gwlink_snap_ts_1','2026-11-05T15:31:13+03:00');
INSERT INTO "server_state" VALUES('gwlink_snap_2','{"agent_version": "4.2.0", "ts": "2026-11-05T15:31:13+03:00", "quo": {"w": "see", "since": "", "g": 1, "e": 0, "q": 1}}');
INSERT INTO "server_state" VALUES('gwlink_snap_rev_2','1');
INSERT INTO "server_state" VALUES('gwlink_snap_at_2','2026-11-05T15:31:13+03:00');
INSERT INTO "server_state" VALUES('gwlink_snap_ts_2','2026-11-05T15:31:13+03:00');
INSERT INTO "server_state" VALUES('rsv_pkg_sent','{"gen": 1, "fp": "b9eb47a654f93c721f0b13ba6bcf2a780851da43139b7b9c190bd67350930442", "logical": "1552a59be028ba5771514d3d1f50dad6", "at": "2026-11-05T15:31:13+03:00", "prev_gen": 0, "jrn": {"v": 1, "line": "5766b8787e81a4e2", "e": 0, "i": 5, "cs": 0, "month": "", "cb": 0, "reset": false}}');
INSERT INTO "server_state" VALUES('backup_passphrase','DUMMY db420 fixture phrase');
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
INSERT INTO "sqlite_sequence" VALUES('clients',7);
INSERT INTO "sqlite_sequence" VALUES('jrn_events',15);
INSERT INTO "sqlite_sequence" VALUES('devices',8);
COMMIT;
