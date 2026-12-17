PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    login TEXT UNIQUE NOT NULL COLLATE NOCASE,
    password TEXT NOT NULL,
    name TEXT NOT NULL,
    contact BLOB NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('owner','family','tenant')),
    enabled INTEGER NOT NULL DEFAULT 1,
    created TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_owner ON users(role) WHERE role='owner';

CREATE TABLE IF NOT EXISTS sessions (
    digest TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    expires INTEGER NOT NULL
);

-- 상가는 하나만 유지한다. 삭제 후 재등록해도 계약 원문은 별도로 남는다.
CREATE TABLE IF NOT EXISTS unit (
    id INTEGER PRIMARY KEY CHECK(id=1),
    address TEXT NOT NULL, detail TEXT NOT NULL, floor INTEGER NOT NULL,
    area REAL NOT NULL CHECK(area>0),
    deposit INTEGER NOT NULL CHECK(deposit>=0),
    rent INTEGER NOT NULL CHECK(rent>=0),
    fee INTEGER NOT NULL CHECK(fee>=0),
    available TEXT NOT NULL,
    public INTEGER NOT NULL DEFAULT 0 CHECK(public IN (0,1)),
    deleted INTEGER NOT NULL DEFAULT 0 CHECK(deleted IN (0,1)),
    version INTEGER NOT NULL DEFAULT 1,
    CHECK(NOT(deleted AND public))
);
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY,
    unit_id INTEGER NOT NULL DEFAULT 1 REFERENCES unit(id),
    filename TEXT NOT NULL UNIQUE,
    current INTEGER NOT NULL DEFAULT 1,
    created TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS photo_limit BEFORE INSERT ON photos
WHEN NEW.current AND (SELECT count(*) FROM photos WHERE current=1)>=10
BEGIN SELECT RAISE(ABORT, 'photo limit'); END;

CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY,
    unit_id INTEGER NOT NULL DEFAULT 1 REFERENCES unit(id),
    tenant_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL, contact BLOB NOT NULL,
    movein TEXT NOT NULL, months INTEGER NOT NULL CHECK(months>0),
    interview TEXT NOT NULL, created TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT '검토 중' CHECK(status IN
        ('검토 중','면담 예정','승인','거절','계약 연결','모집 마감')),
    reason TEXT, handled_by INTEGER REFERENCES users(id), handled_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS pending_application ON applications(unit_id,tenant_id)
WHERE status IN ('검토 중','면담 예정','승인');

CREATE TABLE IF NOT EXISTS contracts (
    id INTEGER PRIMARY KEY,
    app_id INTEGER NOT NULL REFERENCES applications(id),
    unit_id INTEGER NOT NULL DEFAULT 1 REFERENCES unit(id),
    tenant_id INTEGER NOT NULL REFERENCES users(id), owner_id INTEGER NOT NULL REFERENCES users(id),
    author INTEGER NOT NULL REFERENCES users(id), created TEXT NOT NULL,
    owner TEXT NOT NULL, owner_phone BLOB NOT NULL, tenant TEXT NOT NULL, tenant_phone BLOB NOT NULL,
    address TEXT NOT NULL, area REAL NOT NULL CHECK(area>0),
    deposit INTEGER NOT NULL CHECK(deposit>=0), rent INTEGER NOT NULL CHECK(rent>=0),
    fee INTEGER NOT NULL CHECK(fee>=0),
    start TEXT NOT NULL, end TEXT NOT NULL, movein TEXT NOT NULL,
    termination TEXT NOT NULL, terms TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT '초안' CHECK(status IN ('초안','확정','종료','취소')),
    confirmed TEXT, cancelled TEXT, reason TEXT, actual TEXT,
    handled_by INTEGER REFERENCES users(id), version INTEGER NOT NULL DEFAULT 1,
    CHECK(start <= movein AND movein <= end)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active ON contracts(unit_id) WHERE status='확정';
CREATE UNIQUE INDEX IF NOT EXISTS one_lease ON contracts(app_id) WHERE status!='취소';
CREATE TRIGGER IF NOT EXISTS lease_parties BEFORE INSERT ON contracts
WHEN NOT EXISTS (SELECT 1 FROM applications a JOIN users u ON u.id=NEW.owner_id
    WHERE a.id=NEW.app_id AND a.tenant_id=NEW.tenant_id AND a.unit_id=NEW.unit_id
    AND a.status='승인' AND u.role='owner')
BEGIN SELECT RAISE(ABORT, 'invalid parties'); END;
CREATE TRIGGER IF NOT EXISTS protect_terms BEFORE UPDATE OF
    app_id,unit_id,owner_id,tenant_id,owner,owner_phone,tenant,tenant_phone,
    address,area,deposit,rent,fee,start,end,movein,termination,terms ON contracts
WHEN OLD.status <> '초안'
BEGIN SELECT RAISE(ABORT, 'immutable contract'); END;

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    contract_id INTEGER NOT NULL REFERENCES contracts(id),
    month TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('납부','미납','미등록')),
    paid TEXT, handler INTEGER NOT NULL REFERENCES users(id), changed TEXT NOT NULL,
    reason TEXT, version INTEGER NOT NULL DEFAULT 1,
    UNIQUE(contract_id,month), CHECK((status='납부')=(paid IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS payment_log (
    payment_id INTEGER NOT NULL REFERENCES payments(id), version INTEGER NOT NULL,
    status TEXT NOT NULL, paid TEXT, handler INTEGER NOT NULL REFERENCES users(id),
    changed TEXT NOT NULL, reason TEXT, PRIMARY KEY(payment_id,version)
);
CREATE TABLE IF NOT EXISTS departures (
    id INTEGER PRIMARY KEY, contract_id INTEGER NOT NULL REFERENCES contracts(id),
    applicant INTEGER NOT NULL REFERENCES users(id), planned TEXT NOT NULL,
    reason TEXT NOT NULL, created TEXT NOT NULL, feedback TEXT,
    status TEXT NOT NULL DEFAULT '접수' CHECK(status IN ('접수','반려','승인','완료')),
    handler INTEGER REFERENCES users(id), handled_at TEXT, actual TEXT,
    completed_by INTEGER REFERENCES users(id), completed_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS pending_departure ON departures(contract_id)
WHERE status IN ('접수','승인');
