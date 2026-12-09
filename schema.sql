-- Student Expense Tracker: SQLite schema
-- One database file, with tables grouped by module (Section 5).

PRAGMA foreign_keys = ON;

-- ---------- Identity and Access ----------
CREATE TABLE IF NOT EXISTS student (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    email            TEXT    NOT NULL UNIQUE,
    name             TEXT    NOT NULL,
    password_hash    TEXT    NOT NULL,
    default_currency TEXT    NOT NULL DEFAULT 'AED',
    status           TEXT    NOT NULL DEFAULT 'active'
                     CHECK (status IN ('active', 'locked', 'deleted')),
    failed_logins    INTEGER NOT NULL DEFAULT 0,
    first_failed_at  TEXT,
    locked_until     TEXT,
    created_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- ---------- Audit Log ----------
CREATE TABLE IF NOT EXISTS audit_event (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id  INTEGER REFERENCES student(id),
    event_type  TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- ---------- Expense Ledger ----------
CREATE TABLE IF NOT EXISTS category (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT    NOT NULL,
    owner_id  INTEGER REFERENCES student(id),      -- NULL = predefined
    UNIQUE (name, owner_id)
);

CREATE TABLE IF NOT EXISTS expense (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id        INTEGER NOT NULL REFERENCES student(id),
    category_id       INTEGER NOT NULL REFERENCES category(id),
    amount            REAL    NOT NULL CHECK (amount > 0),
    currency          TEXT    NOT NULL,
    converted_amount  REAL    NOT NULL,
    exchange_rate     REAL    NOT NULL,
    rate_date         TEXT    NOT NULL,
    is_estimated      INTEGER NOT NULL DEFAULT 0,
    expense_date      TEXT    NOT NULL,
    payment_method    TEXT    NOT NULL,
    note              TEXT,
    submission_token  TEXT    UNIQUE,                 -- makes a retried save idempotent
    created_at        TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS income (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id   INTEGER NOT NULL REFERENCES student(id),
    amount       REAL    NOT NULL CHECK (amount > 0),
    income_date  TEXT    NOT NULL,
    source       TEXT    NOT NULL
);

-- ---------- Budget Management ----------
CREATE TABLE IF NOT EXISTS budget (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id       INTEGER NOT NULL REFERENCES student(id),
    category_id      INTEGER REFERENCES category(id),  -- NULL = overall budget
    period_type      TEXT    NOT NULL
                     CHECK (period_type IN ('weekly', 'monthly', 'semester', 'custom')),
    limit_amount     REAL    NOT NULL CHECK (limit_amount > 0),
    alert_threshold  INTEGER NOT NULL DEFAULT 80
                     CHECK (alert_threshold BETWEEN 1 AND 100),
    status           TEXT    NOT NULL DEFAULT 'active'
                     CHECK (status IN ('active', 'deactivated', 'closed', 'deleted')),
    created_at       TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS budget_period (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    budget_id    INTEGER NOT NULL REFERENCES budget(id) ON DELETE CASCADE,
    start_date   TEXT    NOT NULL,
    end_date     TEXT    NOT NULL,
    is_closed    INTEGER NOT NULL DEFAULT 0,
    last_level   TEXT    NOT NULL DEFAULT 'within'
                 CHECK (last_level IN ('within', 'near', 'exceeded'))
);

CREATE TABLE IF NOT EXISTS budget_alert (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    period_id   INTEGER NOT NULL REFERENCES budget_period(id) ON DELETE CASCADE,
    level       TEXT    NOT NULL CHECK (level IN ('near', 'exceeded')),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- ---------- Notifications (outbox) ----------
CREATE TABLE IF NOT EXISTS notification (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id  INTEGER NOT NULL REFERENCES student(id),
    message     TEXT    NOT NULL,
    channel     TEXT    NOT NULL DEFAULT 'in-app' CHECK (channel IN ('in-app', 'email')),
    status      TEXT    NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'sent', 'failed')),
    attempts    INTEGER NOT NULL DEFAULT 0,
    is_read     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- ---------- Currency Conversion ----------
CREATE TABLE IF NOT EXISTS rate_cache (
    currency_pair  TEXT PRIMARY KEY,           -- e.g. 'USD/AED'
    rate           REAL NOT NULL,
    rate_date      TEXT NOT NULL
);

-- ---------- Shared Expenses ----------
CREATE TABLE IF NOT EXISTS expense_group (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    created_by  INTEGER NOT NULL REFERENCES student(id),
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS group_membership (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id    INTEGER NOT NULL REFERENCES expense_group(id) ON DELETE CASCADE,
    student_id  INTEGER NOT NULL REFERENCES student(id),
    role        TEXT    NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'member')),
    status      TEXT    NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'left')),
    UNIQUE (group_id, student_id)
);

CREATE TABLE IF NOT EXISTS shared_expense (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id      INTEGER NOT NULL REFERENCES expense_group(id) ON DELETE CASCADE,
    paid_by       INTEGER NOT NULL REFERENCES student(id),
    category_id   INTEGER NOT NULL REFERENCES category(id),
    amount        REAL    NOT NULL CHECK (amount > 0),
    expense_date  TEXT    NOT NULL,
    description   TEXT    NOT NULL,
    split_method  TEXT    NOT NULL CHECK (split_method IN ('equal', 'custom')),
    created_at    TEXT    NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS expense_share (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    shared_expense_id  INTEGER NOT NULL REFERENCES shared_expense(id) ON DELETE CASCADE,
    membership_id      INTEGER NOT NULL REFERENCES group_membership(id),
    amount             REAL    NOT NULL CHECK (amount >= 0)
);

CREATE TABLE IF NOT EXISTS settlement (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id         INTEGER NOT NULL REFERENCES expense_group(id) ON DELETE CASCADE,
    from_membership  INTEGER NOT NULL REFERENCES group_membership(id),
    to_membership    INTEGER NOT NULL REFERENCES group_membership(id),
    amount           REAL    NOT NULL CHECK (amount > 0),
    settled_on       TEXT    NOT NULL,
    CHECK (from_membership <> to_membership)
);

-- ---------- Derived view used by Budget and Reporting ----------
-- A student's spending = own expenses + own shares of group expenses (FR-30).
CREATE VIEW IF NOT EXISTS spending AS
    SELECT e.student_id, e.converted_amount AS amount, e.category_id,
           e.expense_date AS spend_date, e.payment_method, 'personal' AS source,
           e.id AS ref_id, COALESCE(e.note, '') AS description
    FROM expense e
    UNION ALL
    SELECT m.student_id, s.amount, se.category_id,
           se.expense_date, 'shared', 'shared', se.id, se.description
    FROM expense_share s
    JOIN shared_expense se   ON se.id = s.shared_expense_id
    JOIN group_membership m  ON m.id = s.membership_id;

CREATE INDEX IF NOT EXISTS idx_expense_student_date ON expense(student_id, expense_date);
CREATE INDEX IF NOT EXISTS idx_budget_student       ON budget(student_id, status);
CREATE INDEX IF NOT EXISTS idx_notification_status  ON notification(status);

-- ---------- Predefined categories ----------
INSERT OR IGNORE INTO category (id, name, owner_id) VALUES
    (1, 'Food', NULL), (2, 'Transport', NULL), (3, 'Rent', NULL),
    (4, 'Utilities', NULL), (5, 'Course Materials', NULL),
    (6, 'Leisure', NULL), (7, 'Health', NULL), (8, 'Other', NULL);
