"""WeeklyLoan demo API (Flask + SQLite). MySQL deployment DDL is in schema.sql."""
# $env:PROVIDER_API_KEY = "your-key"
import os
import re
import secrets
import sqlite3
import hmac
import re
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path

from flask import Flask, g, jsonify, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT.parent / "frontend"

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

DATABASE = Path(os.environ.get("WEEKLYLOAN_DB", str(ROOT / "weeklyloan_demo.db")))
SUPABASE_DATABASE_URL = os.environ.get("SUPABASE_DB_URL")
DEMO_LATE_CHARGE = 100.00
OVERDUE_WEEKLY_INTEREST_RATE = 0.10
app = Flask(__name__, static_folder=str(FRONTEND), static_url_path="")
app.secret_key = os.environ.get("WEEKLYLOAN_SECRET", "").strip() or secrets.token_urlsafe(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    psycopg = None
    dict_row = None

INTEGRITY_ERRORS = (sqlite3.IntegrityError,) + ((psycopg.IntegrityError,) if psycopg else ())


class DatabaseRow(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


class PostgresCursor:
    def __init__(self, cursor, lastrowid=None):
        self._cursor = cursor
        self.lastrowid = lastrowid

    def fetchone(self):
        row = self._cursor.fetchone()
        return DatabaseRow(row) if row is not None else None

    def fetchall(self):
        return [DatabaseRow(row) for row in self._cursor.fetchall()]


class PostgresConnection:
    _id_tables = {"users", "customers", "loans", "installments", "payments", "loan_charges", "audit_logs"}

    def __init__(self, connection):
        self._connection = connection
        self._has_pending_writes = False

    def execute(self, sql, parameters=()):
        statement = sql.strip()
        table_match = re.match(r"INSERT\s+INTO\s+([a-z_]+)", statement, re.IGNORECASE)
        returns_id = table_match and table_match.group(1).lower() in self._id_tables
        if returns_id and not re.search(r"\bRETURNING\b", statement, re.IGNORECASE):
            statement += " RETURNING id"
        statement = statement.replace("?", "%s")
        statement = re.sub(
            r"\b(updated_at|corrected_at)=CURRENT_TIMESTAMP\b",
            r"\1=CURRENT_TIMESTAMP::text", statement, flags=re.IGNORECASE)
        cursor = self._connection.execute(statement, parameters, prepare=False)
        if re.match(r"(INSERT|UPDATE|DELETE)\b", statement, re.IGNORECASE):
            self._has_pending_writes = True
        inserted_id = None
        if returns_id:
            row = cursor.fetchone()
            inserted_id = row["id"] if row else None
        return PostgresCursor(cursor, inserted_id)

    @property
    def in_transaction(self):
        return self._has_pending_writes

    def commit(self):
        self._connection.commit()
        self._has_pending_writes = False

    def rollback(self):
        self._connection.rollback()
        self._has_pending_writes = False

    def close(self):
        self._connection.close()

DB_SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT NOT NULL, email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','staff')),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY AUTOINCREMENT, customer_code TEXT NOT NULL UNIQUE,
  full_name TEXT NOT NULL, mobile TEXT NOT NULL UNIQUE, address TEXT NOT NULL,
  email TEXT, registration_date TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Active'
    CHECK(status IN ('Active','Inactive')), assigned_staff_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS loans (
  id INTEGER PRIMARY KEY AUTOINCREMENT, loan_code TEXT NOT NULL UNIQUE,
  customer_id INTEGER NOT NULL REFERENCES customers(id), principal REAL NOT NULL CHECK(principal > 0),
  interest_amount REAL NOT NULL DEFAULT 0 CHECK(interest_amount >= 0),
  weeks INTEGER NOT NULL CHECK(weeks = 10), weekly_installment REAL NOT NULL CHECK(weekly_installment > 0),
  start_date TEXT NOT NULL, end_date TEXT NOT NULL, total_repayment REAL NOT NULL CHECK(total_repayment > 0),
  status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active','Completed','Defaulted','Closed')),
  late_fee_amount REAL NOT NULL DEFAULT 0 CHECK(late_fee_amount >= 0),
  late_fee_disclosed INTEGER NOT NULL DEFAULT 0 CHECK(late_fee_disclosed IN (0,1)),
  created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS installments (
  id INTEGER PRIMARY KEY AUTOINCREMENT, loan_id INTEGER NOT NULL REFERENCES loans(id),
  installment_number INTEGER NOT NULL, due_date TEXT NOT NULL, principal_due REAL NOT NULL,
  interest_due REAL NOT NULL, late_fee REAL NOT NULL DEFAULT 0, amount_paid REAL NOT NULL DEFAULT 0,
  principal_paid REAL NOT NULL DEFAULT 0, interest_paid REAL NOT NULL DEFAULT 0,
  accrued_interest_due REAL NOT NULL DEFAULT 0, accrued_interest_paid REAL NOT NULL DEFAULT 0,
  accrued_interest_waived REAL NOT NULL DEFAULT 0, interest_accrual_week INTEGER NOT NULL DEFAULT 0,
  interest_accrual_cancelled_at TEXT, interest_accrual_cancelled_by INTEGER REFERENCES users(id),
  late_fee_paid REAL NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'Pending'
    CHECK(status IN ('Paid','Pending','Partially Paid','Overdue')),
  UNIQUE(loan_id, installment_number)
);
CREATE TABLE IF NOT EXISTS payments (
  id INTEGER PRIMARY KEY AUTOINCREMENT, installment_id INTEGER NOT NULL REFERENCES installments(id),
  amount REAL NOT NULL CHECK(amount > 0), payment_date TEXT NOT NULL, transaction_reference TEXT UNIQUE,
  applied_principal REAL NOT NULL DEFAULT 0, applied_interest REAL NOT NULL DEFAULT 0,
  applied_accrued_interest REAL NOT NULL DEFAULT 0,
  applied_late_fee REAL NOT NULL DEFAULT 0, recorded_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, corrected_at TEXT
);
CREATE TABLE IF NOT EXISTS payment_allocations (
  payment_id INTEGER NOT NULL REFERENCES payments(id) ON DELETE CASCADE,
  installment_id INTEGER NOT NULL REFERENCES installments(id),
  amount REAL NOT NULL CHECK(amount > 0),
  applied_principal REAL NOT NULL DEFAULT 0, applied_interest REAL NOT NULL DEFAULT 0,
  applied_accrued_interest REAL NOT NULL DEFAULT 0, applied_late_fee REAL NOT NULL DEFAULT 0,
  PRIMARY KEY(payment_id, installment_id)
);
CREATE TABLE IF NOT EXISTS loan_charges (
  id INTEGER PRIMARY KEY AUTOINCREMENT, loan_id INTEGER NOT NULL REFERENCES loans(id),
  installment_id INTEGER REFERENCES installments(id), charge_type TEXT NOT NULL,
  amount REAL NOT NULL CHECK(amount >= 0), description TEXT NOT NULL, disclosed INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(installment_id, charge_type)
);
CREATE TABLE IF NOT EXISTS audit_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER REFERENCES users(id), action TEXT NOT NULL,
  entity_type TEXT NOT NULL, entity_id INTEGER, before_json TEXT, after_json TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def connect_db():
    if SUPABASE_DATABASE_URL:
        if psycopg is None:
            raise RuntimeError("Supabase Postgres support requires installing backend requirements.")
        return PostgresConnection(psycopg.connect(
            SUPABASE_DATABASE_URL, row_factory=dict_row, prepare_threshold=None))
    con = sqlite3.connect(DATABASE, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def ensure_column(con, table, column, definition):
    if isinstance(con, PostgresConnection):
        columns = {row["column_name"] for row in con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=?",
            (table,))}
        definition = re.sub(r"\bINTEGER\b", "BIGINT", definition)
    else:
        columns = {row["name"] for row in con.execute("PRAGMA table_info(" + table + ")")}
    if column not in columns:
        con.execute("ALTER TABLE " + table + " ADD COLUMN " + column + " " + definition)


def db():
    if "db" not in g:
        g.db = connect_db()
    return g.db


def begin_write_transaction(con):
    if isinstance(con, PostgresConnection):
        from psycopg.pq import TransactionStatus
        if con._connection.info.transaction_status == TransactionStatus.IDLE:
            con.execute("BEGIN")
    else:
        con.execute("BEGIN IMMEDIATE")


@app.teardown_appcontext
def close_db(_error):
    con = g.pop("db", None)
    if con is not None:
        con.close()


@app.before_request
def enforce_csrf():
    if request.method not in ("POST", "PUT", "PATCH", "DELETE") or not request.path.startswith("/api/"):
        return None
    if request.path == "/api/login" or not session.get("user_id"):
        return None
    expected = session.get("csrf_token", "")
    supplied = request.headers.get("X-CSRF-Token", "")
    if not expected or not hmac.compare_digest(expected, supplied):
        return jsonify(error="The request security token is missing or expired. Refresh and try again."), 403
    return None


def initialize_db():
    if SUPABASE_DATABASE_URL and not os.environ.get("WEEKLYLOAN_SECRET", "").strip():
        raise RuntimeError("Set WEEKLYLOAN_SECRET to a private random value before using Supabase.")
    if not SUPABASE_DATABASE_URL:
        DATABASE.parent.mkdir(parents=True, exist_ok=True)
    con = connect_db()
    if isinstance(con, PostgresConnection):
        schema = DB_SCHEMA.replace("PRAGMA foreign_keys = ON;", "")
        schema = re.sub(r"INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY", schema)
        schema = re.sub(r"\bINTEGER\b", "BIGINT", schema)
        schema = re.sub(r"\bREAL\b", "DOUBLE PRECISION", schema)
        schema = schema.replace("DEFAULT CURRENT_TIMESTAMP", "DEFAULT CURRENT_TIMESTAMP::text")
        for statement in schema.split(";"):
            if statement.strip():
                con.execute(statement)
    else:
        con.executescript(DB_SCHEMA)
    for table, column, definition in (
        ("installments", "accrued_interest_due", "REAL NOT NULL DEFAULT 0"),
        ("installments", "accrued_interest_paid", "REAL NOT NULL DEFAULT 0"),
        ("installments", "accrued_interest_waived", "REAL NOT NULL DEFAULT 0"),
        ("installments", "interest_accrual_week", "INTEGER NOT NULL DEFAULT 0"),
        ("installments", "interest_accrual_cancelled_at", "TEXT"),
        ("installments", "interest_accrual_cancelled_by", "INTEGER REFERENCES users(id)"),
        ("payments", "applied_accrued_interest", "REAL NOT NULL DEFAULT 0"),
        ("payment_allocations", "applied_accrued_interest", "REAL NOT NULL DEFAULT 0"),
    ):
        ensure_column(con, table, column, definition)
    if isinstance(con, PostgresConnection):
        con.commit()
    if not con.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        if isinstance(con, PostgresConnection):
            admin_email = os.environ.get("WEEKLYLOAN_BOOTSTRAP_ADMIN_EMAIL", "").strip().lower()
            admin_password = os.environ.get("WEEKLYLOAN_BOOTSTRAP_ADMIN_PASSWORD", "")
            if admin_email and admin_password:
                if len(admin_password) < 12:
                    con.close()
                    raise RuntimeError("WEEKLYLOAN_BOOTSTRAP_ADMIN_PASSWORD must be at least 12 characters.")
                con.execute("INSERT INTO users(full_name,email,password_hash,role) VALUES(?,?,?,?)",
                            ("Administrator", admin_email, generate_password_hash(admin_password), "admin"))
            else:
                con.close()
                raise RuntimeError(
                    "The Supabase database has no users. Set WEEKLYLOAN_BOOTSTRAP_ADMIN_EMAIL and "
                    "WEEKLYLOAN_BOOTSTRAP_ADMIN_PASSWORD in backend/.env to create the first administrator.")
            con.commit()
            con.close()
            return
        con.execute("INSERT INTO users(full_name,email,password_hash,role) VALUES(?,?,?,?)",
                    ("Alex Morgan", "admin@weeklyloan.demo",
                     generate_password_hash(os.environ.get("WEEKLYLOAN_DEMO_PASSWORD", "demo1234")), "admin"))
        con.execute("INSERT INTO users(full_name,email,password_hash,role) VALUES(?,?,?,?)",
                    ("Sam Taylor", "staff@weeklyloan.demo",
                     generate_password_hash(os.environ.get("WEEKLYLOAN_DEMO_PASSWORD", "demo1234")), "staff"))
        admin_id = con.execute("SELECT id FROM users WHERE email='admin@weeklyloan.demo'").fetchone()["id"]
        staff_id = con.execute("SELECT id FROM users WHERE email='staff@weeklyloan.demo'").fetchone()["id"]
        sample_customers = [
            ("WL-C1416001", "Ananya Rao", "9876543210", "12 Lake View Road, Bengaluru", "ananya@example.test", staff_id),
            ("WL-C1416002", "Rohan Mehta", "9876543211", "48 Green Park, Bengaluru", "rohan@example.test", staff_id),
            ("WL-C1416003", "Meera Iyer", "9876543212", "7 Palm Street, Mysuru", "meera@example.test", admin_id),
            ("WL-C1416004", "Arjun Nair", "9876543213", "21 Market Road, Bengaluru", None, staff_id),
            ("WL-C1416005", "Kavya Shah", "9876543214", "3 Sunrise Avenue, Tumakuru", "kavya@example.test", admin_id),
        ]
        for code, name, mobile, address, email, assigned in sample_customers:
            con.execute("""INSERT INTO customers(customer_code,full_name,mobile,address,email,registration_date,assigned_staff_id)
                        VALUES(?,?,?,?,?,?,?)""", (code, name, mobile, address, email, date.today().isoformat(), assigned))
        customer_ids = {row["customer_code"]: row["id"] for row in con.execute("SELECT id,customer_code FROM customers")}
        loan_data = [
            ("WL-L1042", "WL-C1416001", 10000, 0, 10, 4, 100, 1),
            ("WL-L1043", "WL-C1416002", 15000, 1500, 10, 10, 100, 1),
            ("WL-L1044", "WL-C1416003", 8000, 800, 10, 2, 0, 0),
            ("WL-L1045", "WL-C1416004", 12000, 0, 10, 1, 100, 1),
        ]
        for code, cust_code, principal, interest, weeks, weeks_ago, late_fee, disclosed in loan_data:
            start = date.today() - timedelta(weeks=weeks_ago)
            total = principal + interest
            weekly = round(total / weeks, 2)
            end = start + timedelta(days=7 * weeks)
            cur = con.execute("""INSERT INTO loans(loan_code,customer_id,principal,interest_amount,weeks,weekly_installment,
                              start_date,end_date,total_repayment,late_fee_amount,late_fee_disclosed,created_by)
                              VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                              (code, customer_ids[cust_code], principal, interest, weeks, weekly, start.isoformat(),
                               end.isoformat(), total, late_fee, disclosed, admin_id))
            loan_id = cur.lastrowid
            remaining_principal, remaining_interest = principal, interest
            paid_weeks = {"WL-L1042": 3, "WL-L1043": 5, "WL-L1044": 2, "WL-L1045": 0}[code]
            for number in range(1, weeks + 1):
                p = round(principal / weeks, 2) if number < weeks else round(remaining_principal, 2)
                i = round(interest / weeks, 2) if number < weeks else round(remaining_interest, 2)
                remaining_principal, remaining_interest = round(remaining_principal - p, 2), round(remaining_interest - i, 2)
                due = start + timedelta(days=7 * number)
                is_paid = number <= paid_weeks
                status = "Paid" if is_paid else ("Overdue" if due < date.today() else "Pending")
                con.execute("""INSERT INTO installments(loan_id,installment_number,due_date,principal_due,interest_due,
                               amount_paid,principal_paid,interest_paid,status) VALUES(?,?,?,?,?,?,?,?,?)""",
                            (loan_id, number, due.isoformat(), p, i, round(p + i, 2) if is_paid else 0,
                             p if is_paid else 0, i if is_paid else 0, status))
                if is_paid:
                    iid = con.execute("SELECT id FROM installments WHERE loan_id=? AND installment_number=?",
                                      (loan_id, number)).fetchone()["id"]
                    con.execute("""INSERT INTO payments(installment_id,amount,payment_date,transaction_reference,
                                   applied_principal,applied_interest,recorded_by) VALUES(?,?,?,?,?,?,?)""",
                                (iid, round(p + i, 2), due.isoformat(), code + "-DEMO-" + str(number), p, i, admin_id))
        con.commit()
    con.close()


def require_auth(*roles):
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            user_id = session.get("user_id")
            if not user_id:
                return jsonify(error="Please sign in to continue."), 401
            user = db().execute("SELECT id,full_name,email,role FROM users WHERE id=?", (user_id,)).fetchone()
            if not user:
                session.clear()
                return jsonify(error="Your session is no longer valid."), 401
            g.user = user
            if roles and user["role"] not in roles:
                return jsonify(error="Your account is not permitted to perform this action."), 403
            return fn(*args, **kwargs)
        return wrapped
    return decorate


def audit(action, entity_type, entity_id=None, before=None, after=None):
    import json
    db().execute("""INSERT INTO audit_logs(user_id,action,entity_type,entity_id,before_json,after_json)
                    VALUES(?,?,?,?,?,?)""",
                 (g.user["id"], action, entity_type, entity_id,
                  json.dumps(before, default=str) if before is not None else None,
                  json.dumps(after, default=str) if after is not None else None))


def response_error(message, status=400):
    return jsonify(error=message), status


def amount(value, field, minimum=0):
    try:
        result = round(float(value), 2)
    except (TypeError, ValueError):
        raise ValueError(field + " must be a valid amount.")
    if result < minimum:
        raise ValueError(field + " must be at least " + str(minimum) + ".")
    return result


def safe_date(value, field):
    try:
        return date.fromisoformat(str(value)).isoformat()
    except (TypeError, ValueError):
        raise ValueError(field + " must be a valid date (YYYY-MM-DD).")


def loan_status(con, loan_id):
    row = con.execute("SELECT COUNT(*) total, SUM(CASE WHEN status='Paid' THEN 1 ELSE 0 END) paid FROM installments WHERE loan_id=?",
                      (loan_id,)).fetchone()
    status = "Completed" if row["total"] and row["total"] == row["paid"] else "Active"
    con.execute("UPDATE loans SET status=? WHERE id=?", (status, loan_id))


def refresh_installment(con, iid):
    row = con.execute("""SELECT i.*, l.status loan_status FROM installments i JOIN loans l ON l.id=i.loan_id WHERE i.id=?""",
                      (iid,)).fetchone()
    if not row:
        return
    due_total = round(row["principal_due"] + row["interest_due"] + row["accrued_interest_due"]
                      - row["accrued_interest_waived"] + row["late_fee"], 2)
    if round(row["amount_paid"], 2) >= due_total:
        status = "Paid"
    elif row["amount_paid"] > 0:
        status = "Partially Paid"
    elif row["due_date"] < date.today().isoformat():
        status = "Overdue"
    else:
        status = "Pending"
    con.execute("UPDATE installments SET status=? WHERE id=?", (status, iid))
    loan_status(con, row["loan_id"])


def accrue_overdue_interest(con, loan_id=None, staff_id=None):
    owns_transaction = not con.in_transaction
    if owns_transaction:
        begin_write_transaction(con)
    sql = """SELECT * FROM installments
             WHERE principal_paid < principal_due AND interest_accrual_cancelled_at IS NULL"""
    params = ()
    if loan_id is not None:
        sql += " AND loan_id=?"
        params = (loan_id,)
    if staff_id is not None:
        sql += """ AND loan_id IN (SELECT l.id FROM loans l JOIN customers c ON c.id=l.customer_id
                                    WHERE c.assigned_staff_id=?)"""
        params += (staff_id,)
    rows = con.execute(sql, params).fetchall()
    today = date.today()
    for row in rows:
        overdue_weeks = max(0, (today - date.fromisoformat(row["due_date"])).days // 7)
        if overdue_weeks <= row["interest_accrual_week"]:
            continue
        principal_balance = max(0, round(row["principal_due"] - row["principal_paid"], 2))
        accrued_due = round(row["accrued_interest_due"], 2)
        accrued_balance = max(0, round(accrued_due - row["accrued_interest_paid"]
                                        - row["accrued_interest_waived"], 2))
        last_week = row["interest_accrual_week"]
        for week in range(last_week + 1, overdue_weeks + 1):
            if principal_balance <= 0:
                break
            weekly_interest = round((principal_balance + accrued_balance) * OVERDUE_WEEKLY_INTEREST_RATE, 2)
            accrued_due = round(accrued_due + weekly_interest, 2)
            accrued_balance = round(accrued_balance + weekly_interest, 2)
            last_week = week
        if last_week == row["interest_accrual_week"]:
            continue
        con.execute("""UPDATE installments SET accrued_interest_due=?,interest_accrual_week=?
                    WHERE id=?""", (accrued_due, last_week, row["id"]))
        refresh_installment(con, row["id"])
        audit("accrue", "interest", row["id"],
              before={"accrued_interest_due": row["accrued_interest_due"]},
              after={"accrued_interest_due": accrued_due, "weeks_accrued": last_week})
    if owns_transaction:
        con.commit()


def row_dict(row):
    return dict(row) if row is not None else None


@app.get("/")
def root():
    return send_from_directory(FRONTEND, "login.html")


@app.get("/api/health")
def health():
    return jsonify(ok=True, mode="supabase" if SUPABASE_DATABASE_URL else "demo")


@app.post("/api/login")
def login():
    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    user = db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not user or not check_password_hash(user["password_hash"], password):
        return response_error("Email or password is incorrect.", 401)
    session.clear()
    session["user_id"] = user["id"]
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify(id=user["id"], name=user["full_name"], email=user["email"], role=user["role"],
                   csrf_token=session["csrf_token"])


@app.post("/api/signup")
def signup():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return response_error("Enter your name, email address and password.")
    name = payload.get("name")
    email = payload.get("email")
    password = payload.get("password")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
        return response_error("Enter your name (up to 120 characters).")
    if not isinstance(email, str):
        return response_error("Enter a valid email address.")
    email = email.strip().lower()
    if len(email) > 160 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return response_error("Enter a valid email address.")
    if not isinstance(password, str) or len(password) < 12 or len(password) > 128:
        return response_error("Your password must be between 12 and 128 characters.")

    con = db()
    try:
        cursor = con.execute(
            "INSERT INTO users(full_name,email,password_hash,role) VALUES(?,?,?,?)",
            (name.strip(), email, generate_password_hash(password), "staff"))
        con.commit()
    except INTEGRITY_ERRORS:
        con.rollback()
        return response_error("An account with this email already exists.", 409)

    session.clear()
    session["user_id"] = cursor.lastrowid
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify(id=cursor.lastrowid, name=name.strip(), email=email, role="staff",
                   csrf_token=session["csrf_token"]), 201


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
@require_auth()
def me():
    if not session.get("csrf_token"):
        session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify(id=g.user["id"], name=g.user["full_name"], email=g.user["email"], role=g.user["role"],
                   csrf_token=session["csrf_token"])


@app.get("/api/dashboard")
@require_auth()
def dashboard():
    con = db()
    staff_user = g.user["role"] == "staff"
    accrue_overdue_interest(con, staff_id=g.user["id"] if staff_user else None)
    staff_condition = " AND c.assigned_staff_id=?" if staff_user else ""
    staff_params = (g.user["id"],) if staff_user else ()
    customers = con.execute("SELECT COUNT(*) FROM customers WHERE (?=0 OR assigned_staff_id=?)",
                            (int(staff_user), g.user["id"])).fetchone()[0]
    loan_count = con.execute("""SELECT COUNT(*) FROM loans l JOIN customers c ON c.id=l.customer_id
                              WHERE 1=1""" + staff_condition, staff_params).fetchone()[0]
    principal = con.execute("""SELECT COALESCE(SUM(l.principal),0) FROM loans l JOIN customers c ON c.id=l.customer_id
                             WHERE 1=1""" + staff_condition, staff_params).fetchone()[0]
    collected = con.execute("""SELECT COALESCE(SUM(p.amount),0) FROM payments p
                             JOIN installments i ON i.id=p.installment_id JOIN loans l ON l.id=i.loan_id
                             JOIN customers c ON c.id=l.customer_id WHERE 1=1""" + staff_condition, staff_params).fetchone()[0]
    outstanding_expression = ("GREATEST(i.principal_due+i.interest_due+i.accrued_interest_due"
                              "-i.accrued_interest_waived+i.late_fee-i.amount_paid,0)" if isinstance(con, PostgresConnection)
                              else "MAX(i.principal_due+i.interest_due+i.accrued_interest_due"
                                   "-i.accrued_interest_waived+i.late_fee-i.amount_paid,0)")
    outstanding = con.execute("""SELECT COALESCE(SUM(""" + outstanding_expression + """),0)
                                FROM installments i JOIN loans l ON l.id=i.loan_id JOIN customers c ON c.id=l.customer_id
                                WHERE l.status='Active'""" + staff_condition, staff_params).fetchone()[0]
    start_week = (date.today() - timedelta(days=date.today().weekday())).isoformat()
    end_week = (date.today() + timedelta(days=6-date.today().weekday())).isoformat()
    week_collected = con.execute("""SELECT COALESCE(SUM(p.amount),0) FROM payments p
                                 JOIN installments i ON i.id=p.installment_id JOIN loans l ON l.id=i.loan_id
                                 JOIN customers c ON c.id=l.customer_id WHERE p.payment_date BETWEEN ? AND ?""" + staff_condition,
                                 (start_week, end_week) + staff_params).fetchone()[0]
    pending = con.execute("""SELECT COUNT(*) FROM installments i JOIN loans l ON l.id=i.loan_id
                           JOIN customers c ON c.id=l.customer_id WHERE i.status IN ('Pending','Partially Paid')""" + staff_condition,
                          staff_params).fetchone()[0]
    overdue = con.execute("""SELECT COUNT(*) FROM installments i JOIN loans l ON l.id=i.loan_id
                           JOIN customers c ON c.id=l.customer_id WHERE i.due_date<? AND i.status!='Paid'""" + staff_condition,
                          (date.today().isoformat(),) + staff_params).fetchone()[0]
    recent = con.execute("""SELECT p.id,p.amount,p.payment_date,p.transaction_reference,c.full_name,c.customer_code,
                          l.loan_code,i.installment_number FROM payments p JOIN installments i ON i.id=p.installment_id
                          JOIN loans l ON l.id=i.loan_id JOIN customers c ON c.id=l.customer_id WHERE 1=1""" + staff_condition + """
                          ORDER BY p.payment_date DESC,p.id DESC LIMIT 6""", staff_params).fetchall()
    upcoming = con.execute("""SELECT i.id,i.installment_number,i.due_date,
                            i.principal_due+i.interest_due+i.accrued_interest_due-i.accrued_interest_waived
                            +i.late_fee-i.amount_paid amount_due,
                            c.full_name,l.loan_code,i.status FROM installments i JOIN loans l ON l.id=i.loan_id
                            JOIN customers c ON c.id=l.customer_id WHERE i.status!='Paid'""" + staff_condition + """
                            ORDER BY i.due_date LIMIT 5""", staff_params).fetchall()
    if isinstance(con, PostgresConnection):
        monthly_period = "round(SUM(p.amount)::numeric,2)::double precision"
        monthly_filter = "p.payment_date >= to_char(date_trunc('month',CURRENT_DATE)-interval '5 months','YYYY-MM-DD')"
        weekly_period = "to_char(date_trunc('week',p.payment_date::date),'YYYY-MM-DD')"
        weekly_filter = "p.payment_date >= (CURRENT_DATE - interval '56 days')::text"
    else:
        monthly_period = "round(SUM(p.amount),2)"
        monthly_filter = "p.payment_date>=date('now','start of month','-5 months')"
        weekly_period = "date(p.payment_date,'-' || ((CAST(strftime('%w',p.payment_date) AS INTEGER)+6)%7) || ' days')"
        weekly_filter = "p.payment_date>=date('now','-56 days')"
    monthly = con.execute("""SELECT substr(p.payment_date,1,7) period,""" + monthly_period + """ total FROM payments p
                          JOIN installments i ON i.id=p.installment_id JOIN loans l ON l.id=i.loan_id
                          JOIN customers c ON c.id=l.customer_id WHERE """ + monthly_filter +
                          staff_condition + " GROUP BY period ORDER BY period", staff_params).fetchall()
    weekly = con.execute("""SELECT """ + weekly_period + """ period,
                          """ + monthly_period + """ total FROM payments p
                          JOIN installments i ON i.id=p.installment_id JOIN loans l ON l.id=i.loan_id
                          JOIN customers c ON c.id=l.customer_id WHERE """ + weekly_filter +
                          staff_condition + " GROUP BY period ORDER BY period", staff_params).fetchall()
    status = con.execute("SELECT l.status,COUNT(*) count FROM loans l JOIN customers c ON c.id=l.customer_id WHERE 1=1" +
                         staff_condition + " GROUP BY l.status", staff_params).fetchall()
    return jsonify(customers=customers, loans=loan_count, principal=principal, collected=round(collected,2),
                   outstanding=round(outstanding,2), week_collected=round(week_collected,2), pending=pending,
                   overdue=overdue, recent=payment_records(con, recent), upcoming=[row_dict(r) for r in upcoming],
                   monthly=[row_dict(r) for r in monthly], weekly=[row_dict(r) for r in weekly],
                   loan_status=[row_dict(r) for r in status])


def rounded_sql(expression, places=2, con=None):
    if isinstance(con, PostgresConnection):
        return "round((" + expression + ")::numeric," + str(places) + ")::double precision"
    return "round(" + expression + "," + str(places) + ")"


def customer_payload(payload, customer_id=None):
    name = str(payload.get("full_name", "")).strip()
    mobile = re.sub(r"[\s()-]", "", str(payload.get("mobile", "")).strip())
    address = str(payload.get("address", "")).strip()
    email = str(payload.get("email", "")).strip() or None
    status = str(payload.get("status", "Active"))
    if not name or len(name) > 120:
        raise ValueError("Full name is required and must be 120 characters or fewer.")
    if not re.fullmatch(r"\+?[0-9]{7,15}", mobile):
        raise ValueError("Enter a valid mobile number with 7 to 15 digits.")
    if not address or len(address) > 500:
        raise ValueError("Address is required and must be 500 characters or fewer.")
    if email and (len(email) > 160 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)):
        raise ValueError("Enter a valid email address.")
    if status not in ("Active", "Inactive"):
        raise ValueError("Customer status is invalid.")
    return name, mobile, address, email, status


def assigned_staff_id(payload):
    value = payload.get("assigned_staff_id")
    if value in (None, ""):
        return None
    try:
        staff_id = int(value)
    except (TypeError, ValueError):
        raise ValueError("Assigned staff selection is invalid.")
    if not db().execute("SELECT 1 FROM users WHERE id=? AND role='staff'", (staff_id,)).fetchone():
        raise ValueError("Selected staff account does not exist.")
    return staff_id


@app.get("/api/staff")
@require_auth("admin")
def staff_list():
    rows = db().execute("SELECT id,full_name,email FROM users WHERE role='staff' ORDER BY full_name").fetchall()
    return jsonify([row_dict(row) for row in rows])


@app.get("/api/customers")
@require_auth()
def customers():
    query = "%" + request.args.get("q", "").strip() + "%"
    if g.user["role"] == "staff":
        rows = db().execute("""SELECT c.*, (SELECT COUNT(*) FROM loans l WHERE l.customer_id=c.id) loan_count
                             FROM customers c WHERE c.assigned_staff_id=? AND (c.full_name LIKE ? OR c.customer_code LIKE ? OR c.mobile LIKE ?)
                             ORDER BY c.id DESC""", (g.user["id"], query, query, query)).fetchall()
    else:
        rows = db().execute("""SELECT c.*, (SELECT COUNT(*) FROM loans l WHERE l.customer_id=c.id) loan_count
                             FROM customers c WHERE c.full_name LIKE ? OR c.customer_code LIKE ? OR c.mobile LIKE ? ORDER BY c.id DESC""",
                            (query, query, query)).fetchall()
    return jsonify([row_dict(r) for r in rows])


@app.get("/api/customers/<int:cid>")
@require_auth()
def customer_detail(cid):
    con = db()
    customer = con.execute("""SELECT c.*, (SELECT COUNT(*) FROM loans WHERE customer_id=c.id) loan_count
                             FROM customers c WHERE c.id=?""", (cid,)).fetchone()
    if not customer:
        return response_error("Customer not found.", 404)
    if g.user["role"] == "staff" and customer["assigned_staff_id"] != g.user["id"]:
        return response_error("Customer is not assigned to your account.", 403)
    loans = con.execute("SELECT * FROM loans WHERE customer_id=? ORDER BY id DESC", (cid,)).fetchall()
    return jsonify(customer=row_dict(customer), loans=[row_dict(r) for r in loans])


@app.post("/api/customers")
@require_auth("admin")
def add_customer():
    payload = request.get_json(silent=True) or {}
    try:
        name, mobile, address, email, status = customer_payload(payload)
        assigned = assigned_staff_id(payload)
        con = db()
        temporary_code = "WL-TMP-" + secrets.token_hex(16)
        cur = con.execute("""INSERT INTO customers(customer_code,full_name,mobile,address,email,registration_date,status,assigned_staff_id)
                          VALUES(?,?,?,?,?,?,?,?)""",
                          (temporary_code, name, mobile, address, email,
                           safe_date(payload.get("registration_date", date.today().isoformat()), "Registration date"),
                           status, assigned))
        customer_code = "WL-C1416" + str(cur.lastrowid).zfill(3)
        con.execute("UPDATE customers SET customer_code=? WHERE id=?", (customer_code, cur.lastrowid))
        audit("create", "customer", cur.lastrowid,
              after={"customer_code": customer_code, "full_name": name, "mobile": mobile})
        con.commit()
        return jsonify(id=cur.lastrowid, customer_code=customer_code), 201
    except ValueError as exc:
        return response_error(str(exc))
    except INTEGRITY_ERRORS:
        db().rollback()
        return response_error("That mobile number is already registered.", 409)


@app.put("/api/customers/<int:cid>")
@require_auth("admin")
def update_customer(cid):
    payload = request.get_json(silent=True) or {}
    try:
        name, mobile, address, email, status = customer_payload(payload, cid)
        assigned = assigned_staff_id(payload)
        con = db()
        before = con.execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
        if not before:
            return response_error("Customer not found.", 404)
        con.execute("""UPDATE customers SET full_name=?,mobile=?,address=?,email=?,status=?,assigned_staff_id=?,
                    updated_at=CURRENT_TIMESTAMP WHERE id=?""", (name, mobile, address, email, status, assigned, cid))
        audit("update", "customer", cid, before=row_dict(before), after=payload)
        con.commit()
        return jsonify(ok=True)
    except ValueError as exc:
        return response_error(str(exc))
    except INTEGRITY_ERRORS:
        db().rollback()
        return response_error("That mobile number is already registered.", 409)


@app.delete("/api/customers/<int:cid>")
@require_auth("admin")
def delete_customer(cid):
    con = db()
    before = con.execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
    if not before:
        return response_error("Customer not found.", 404)
    if con.execute("SELECT 1 FROM loans WHERE customer_id=? LIMIT 1", (cid,)).fetchone():
        return response_error("This customer has loan records and cannot be deleted. Set the customer status to Inactive instead.", 409)
    audit("delete", "customer", cid, before=row_dict(before))
    con.execute("DELETE FROM customers WHERE id=?", (cid,))
    con.commit()
    return jsonify(ok=True)


@app.get("/api/loans")
@require_auth()
def loans():
    con = db()
    accrue_overdue_interest(con, staff_id=g.user["id"] if g.user["role"] == "staff" else None)
    query = "%" + request.args.get("q", "").strip() + "%"
    params = [query, query, query]
    sql = """SELECT l.*,c.full_name,c.customer_code,c.mobile,
             (SELECT COUNT(*) FROM installments i WHERE i.loan_id=l.id AND i.status='Paid') paid_weeks
             FROM loans l JOIN customers c ON c.id=l.customer_id
             WHERE (l.loan_code LIKE ? OR c.full_name LIKE ? OR c.customer_code LIKE ?)"""
    if g.user["role"] == "staff":
        sql += " AND c.assigned_staff_id=?"
        params.append(g.user["id"])
    sql += " ORDER BY l.id DESC"
    return jsonify([row_dict(r) for r in con.execute(sql, params).fetchall()])


@app.get("/api/loans/<int:lid>")
@require_auth()
def loan_detail(lid):
    con = db()
    row = con.execute("""SELECT l.*,c.full_name,c.customer_code,c.mobile,c.address,c.email FROM loans l
                       JOIN customers c ON c.id=l.customer_id WHERE l.id=?""", (lid,)).fetchone()
    if not row:
        return response_error("Loan not found.", 404)
    if g.user["role"] == "staff":
        assigned = con.execute("SELECT assigned_staff_id FROM customers WHERE id=?", (row["customer_id"],)).fetchone()
        if assigned["assigned_staff_id"] != g.user["id"]:
            return response_error("Loan is not assigned to your account.", 403)
    accrue_overdue_interest(con, lid)
    schedule = con.execute("""SELECT i.*, (i.principal_due+i.interest_due+i.accrued_interest_due
                            -i.accrued_interest_waived+i.late_fee-i.amount_paid) balance
                            FROM installments i WHERE i.loan_id=? ORDER BY installment_number""", (lid,)).fetchall()
    history = con.execute("""SELECT p.*,i.installment_number FROM payments p JOIN installments i ON i.id=p.installment_id
                           WHERE i.loan_id=? ORDER BY p.payment_date DESC,p.id DESC""", (lid,)).fetchall()
    charges = con.execute("SELECT * FROM loan_charges WHERE loan_id=? ORDER BY id", (lid,)).fetchall()
    total_paid = con.execute("SELECT COALESCE(SUM(amount),0) FROM payments p JOIN installments i ON i.id=p.installment_id WHERE i.loan_id=?",
                             (lid,)).fetchone()[0]
    remaining_principal = con.execute("SELECT COALESCE(SUM(principal_due-principal_paid),0) FROM installments WHERE loan_id=?", (lid,)).fetchone()[0]
    next_due = con.execute("SELECT due_date FROM installments WHERE loan_id=? AND status!='Paid' ORDER BY installment_number LIMIT 1", (lid,)).fetchone()
    return jsonify(loan=row_dict(row), schedule=[row_dict(r) for r in schedule], payments=payment_records(con, history),
                   charges=[row_dict(r) for r in charges], amount_paid=round(total_paid,2),
                   remaining_principal=round(remaining_principal,2), next_due=next_due["due_date"] if next_due else None)


@app.put("/api/loans/<int:lid>")
@require_auth("admin")
def update_loan(lid):
    payload = request.get_json(silent=True) or {}
    try:
        con = db()
        before = con.execute("SELECT * FROM loans WHERE id=?", (lid,)).fetchone()
        if not before:
            return response_error("Loan not found.", 404)
        accrue_overdue_interest(con, lid)
        if con.execute("""SELECT 1 FROM installments WHERE loan_id=?
                          AND (accrued_interest_due>0 OR interest_accrual_cancelled_at IS NOT NULL) LIMIT 1""",
                       (lid,)).fetchone():
            return response_error("Loan terms cannot be edited after overdue interest has accrued or been cancelled.", 409)
        if con.execute("SELECT 1 FROM payments p JOIN installments i ON i.id=p.installment_id WHERE i.loan_id=? LIMIT 1",
                       (lid,)).fetchone():
            return response_error("Loan terms cannot be edited after a payment has been recorded.", 409)
        if con.execute("SELECT 1 FROM loan_charges WHERE loan_id=? LIMIT 1", (lid,)).fetchone():
            return response_error("Loan terms cannot be edited after a charge has been assessed.", 409)
        customer_id = int(payload.get("customer_id", 0))
        if not con.execute("SELECT 1 FROM customers WHERE id=? AND status='Active'", (customer_id,)).fetchone():
            raise ValueError("Select an active customer.")
        principal = amount(payload.get("principal"), "Principal amount", 0.01)
        interest = amount(payload.get("interest_amount", 0), "Interest / disclosed charges")
        weeks = int(payload.get("weeks", 0))
        if weeks != 10:
            raise ValueError("Loan duration is fixed at 10 weeks.")
        start = safe_date(payload.get("start_date"), "Loan start date")
        fee = amount(payload.get("late_fee_amount", 0), "Late charge")
        disclosed = bool(payload.get("late_fee_disclosed", False))
        if fee and not disclosed:
            raise ValueError("A late charge can only be configured when its disclosure is confirmed.")
        total = round(principal + interest, 2)
        weekly = round(total / weeks, 2)
        start_date = date.fromisoformat(start)
        end = (start_date + timedelta(days=7 * weeks)).isoformat()
        con.execute("""UPDATE loans SET customer_id=?,principal=?,interest_amount=?,weeks=?,weekly_installment=?,
                    start_date=?,end_date=?,total_repayment=?,status='Active',late_fee_amount=?,late_fee_disclosed=?
                    WHERE id=?""",
                    (customer_id,principal,interest,weeks,weekly,start,end,total,fee,int(disclosed),lid))
        con.execute("DELETE FROM installments WHERE loan_id=?", (lid,))
        principal_left, interest_left = principal, interest
        for number in range(1, weeks + 1):
            p = round(principal / weeks, 2) if number < weeks else round(principal_left, 2)
            i = round(interest / weeks, 2) if number < weeks else round(interest_left, 2)
            principal_left, interest_left = round(principal_left-p,2), round(interest_left-i,2)
            due = (start_date + timedelta(days=7 * number)).isoformat()
            con.execute("""INSERT INTO installments(loan_id,installment_number,due_date,principal_due,interest_due,status)
                        VALUES(?,?,?,?,?,?)""",
                        (lid,number,due,p,i,"Overdue" if due < date.today().isoformat() else "Pending"))
        audit("update", "loan", lid, before=row_dict(before), after=payload)
        con.commit()
        return jsonify(id=lid,total_repayment=total,weekly_installment=weekly,end_date=end)
    except ValueError as exc:
        return response_error(str(exc))


@app.post("/api/loans")
@require_auth("admin")
def add_loan():
    payload = request.get_json(silent=True) or {}
    try:
        con = db()
        customer_id = int(payload.get("customer_id", 0))
        customer = con.execute("SELECT * FROM customers WHERE id=? AND status='Active'", (customer_id,)).fetchone()
        if not customer:
            raise ValueError("Select an active customer.")
        principal = amount(payload.get("principal"), "Principal amount", 0.01)
        interest = amount(payload.get("interest_amount", 0), "Interest / disclosed charges")
        weeks = int(payload.get("weeks", 0))
        if weeks != 10:
            raise ValueError("Loan duration is fixed at 10 weeks.")
        start = safe_date(payload.get("start_date"), "Loan start date")
        fee = amount(payload.get("late_fee_amount", 0), "Late charge")
        disclosed = bool(payload.get("late_fee_disclosed", False))
        if fee and not disclosed:
            raise ValueError("A late charge can only be configured when its disclosure is confirmed.")
        total = round(principal + interest, 2)
        weekly = round(total / weeks, 2)
        start_date = date.fromisoformat(start)
        end = (start_date + timedelta(days=7 * weeks)).isoformat()
        cur = con.execute("""INSERT INTO loans(loan_code,customer_id,principal,interest_amount,weeks,weekly_installment,
                          start_date,end_date,total_repayment,late_fee_amount,late_fee_disclosed,created_by)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                          ("WL-L" + datetime.now().strftime("%y%m%d%H%M%S%f")[-10:], customer_id, principal, interest,
                           weeks, weekly, start, end, total, fee, int(disclosed), g.user["id"]))
        loan_id = cur.lastrowid
        principal_left, interest_left = principal, interest
        for number in range(1, weeks + 1):
            p = round(principal / weeks, 2) if number < weeks else round(principal_left, 2)
            i = round(interest / weeks, 2) if number < weeks else round(interest_left, 2)
            principal_left, interest_left = round(principal_left - p, 2), round(interest_left - i, 2)
            due = (start_date + timedelta(days=7 * number)).isoformat()
            con.execute("""INSERT INTO installments(loan_id,installment_number,due_date,principal_due,interest_due,status)
                        VALUES(?,?,?,?,?,?)""",
                        (loan_id, number, due, p, i, "Overdue" if due < date.today().isoformat() else "Pending"))
        audit("create", "loan", loan_id, after={"customer_id": customer_id, "principal": principal,
              "interest_amount": interest, "weeks": weeks, "total_repayment": total})
        con.commit()
        return jsonify(id=loan_id, total_repayment=total, weekly_installment=weekly, end_date=end), 201
    except ValueError as exc:
        return response_error(str(exc))
    except INTEGRITY_ERRORS:
        db().rollback()
        return response_error("The loan could not be saved because of a conflicting record.", 409)


@app.delete("/api/loans/<int:lid>")
@require_auth("admin")
def delete_loan(lid):
    con = db()
    loan = con.execute("SELECT * FROM loans WHERE id=?", (lid,)).fetchone()
    if not loan:
        return response_error("Loan not found.", 404)
    accrue_overdue_interest(con, lid)
    if con.execute("""SELECT 1 FROM installments WHERE loan_id=?
                      AND (accrued_interest_due>0 OR interest_accrual_cancelled_at IS NOT NULL) LIMIT 1""",
                   (lid,)).fetchone():
        return response_error("Loans with accrued or cancelled overdue interest cannot be deleted.", 409)
    if con.execute("SELECT 1 FROM payments p JOIN installments i ON i.id=p.installment_id WHERE i.loan_id=? LIMIT 1",
                   (lid,)).fetchone():
        return response_error("Loans with payment history cannot be deleted.", 409)
    audit("delete", "loan", lid, before=row_dict(loan))
    con.execute("DELETE FROM loan_charges WHERE loan_id=?", (lid,))
    con.execute("DELETE FROM installments WHERE loan_id=?", (lid,))
    con.execute("DELETE FROM loans WHERE id=?", (lid,))
    con.commit()
    return jsonify(ok=True)


@app.get("/api/installments")
@require_auth()
def installments():
    con = db()
    accrue_overdue_interest(con, staff_id=g.user["id"] if g.user["role"] == "staff" else None)
    status = request.args.get("status", "")
    query = "%" + request.args.get("q", "").strip() + "%"
    balance_expression = rounded_sql(
        "i.principal_due+i.interest_due+i.accrued_interest_due-i.accrued_interest_waived"
        "+i.late_fee-i.amount_paid", con=con)
    sql = """SELECT i.*,l.loan_code,l.customer_id,c.customer_code,c.full_name,c.mobile,""" + balance_expression + """ balance
             FROM installments i JOIN loans l ON l.id=i.loan_id JOIN customers c ON c.id=l.customer_id
             WHERE (c.full_name LIKE ? OR l.loan_code LIKE ? OR c.customer_code LIKE ?)"""
    params = [query, query, query]
    if status in ("Paid", "Pending", "Partially Paid", "Overdue"):
        sql += " AND i.status=?"
        params.append(status)
    if g.user["role"] == "staff":
        sql += " AND c.assigned_staff_id=?"
        params.append(g.user["id"])
    sql += " ORDER BY CASE i.status WHEN 'Overdue' THEN 0 WHEN 'Partially Paid' THEN 1 ELSE 2 END,i.due_date"
    return jsonify([row_dict(r) for r in con.execute(sql, params).fetchall()])


def allocation(amount_paid, principal, interest, accrued_interest, fee):
    left = round(amount_paid, 2)
    p = min(left, max(0, round(principal, 2)))
    left = round(left-p, 2)
    i = min(left, max(0, round(interest, 2)))
    left = round(left-i, 2)
    accrued = min(left, max(0, round(accrued_interest, 2)))
    left = round(left-accrued, 2)
    f = min(left, max(0, round(fee, 2)))
    return round(p,2), round(i,2), round(accrued,2), round(f,2)


def installment_balance(row):
    return max(0, round(row["principal_due"] + row["interest_due"] + row["accrued_interest_due"]
                        - row["accrued_interest_waived"] + row["late_fee"] - row["amount_paid"], 2))


def installments_through(con, loan_id, installment_number):
    return con.execute("""SELECT * FROM installments WHERE loan_id=? AND installment_number<=?
                        ORDER BY installment_number""", (loan_id, installment_number)).fetchall()


def allocate_payment_to_installments(rows, amount_paid):
    left = round(amount_paid, 2)
    allocations = []
    for row in rows:
        balance = installment_balance(row)
        if balance <= 0:
            continue
        applied = min(left, balance)
        principal, interest, accrued_interest, late_fee = allocation(
            applied,
            row["principal_due"] - row["principal_paid"],
            row["interest_due"] - row["interest_paid"],
            row["accrued_interest_due"] - row["accrued_interest_paid"] - row["accrued_interest_waived"],
            row["late_fee"] - row["late_fee_paid"],
        )
        applied = round(principal + interest + accrued_interest + late_fee, 2)
        if applied <= 0:
            continue
        allocations.append({
            "installment_id": row["id"],
            "installment_number": row["installment_number"],
            "amount": applied,
            "applied_principal": principal,
            "applied_interest": interest,
            "applied_accrued_interest": accrued_interest,
            "applied_late_fee": late_fee,
        })
        left = round(left - applied, 2)
        if left <= 0:
            break
    if left > 0:
        raise ValueError("Payment could not be allocated to the outstanding installments.")
    return allocations


def save_payment_allocations(con, payment_id, allocations):
    con.execute("DELETE FROM payment_allocations WHERE payment_id=?", (payment_id,))
    for item in allocations:
        con.execute("""INSERT INTO payment_allocations(payment_id,installment_id,amount,applied_principal,
                    applied_interest,applied_accrued_interest,applied_late_fee) VALUES(?,?,?,?,?,?,?)""",
                    (payment_id, item["installment_id"], item["amount"], item["applied_principal"],
                     item["applied_interest"], item["applied_accrued_interest"], item["applied_late_fee"]))


def payment_records(con, rows):
    result = []
    for row in rows:
        payment = row_dict(row)
        covered = con.execute("""SELECT i.installment_number FROM payment_allocations a
                               JOIN installments i ON i.id=a.installment_id
                               WHERE a.payment_id=? ORDER BY i.installment_number""",
                              (payment["id"],)).fetchall()
        payment["covered_weeks"] = [item["installment_number"] for item in covered] or [payment["installment_number"]]
        result.append(payment)
    return result


@app.post("/api/payments")
@require_auth("admin", "staff")
def add_payment():
    payload = request.get_json(silent=True) or {}
    try:
        con = db()
        begin_write_transaction(con)
        installment_id = int(payload.get("installment_id", 0))
        row = con.execute("""SELECT i.*,l.loan_code,c.assigned_staff_id FROM installments i JOIN loans l ON l.id=i.loan_id
                           JOIN customers c ON c.id=l.customer_id WHERE i.id=?""", (installment_id,)).fetchone()
        if not row:
            raise ValueError("Select a valid installment.")
        if g.user["role"] == "staff" and row["assigned_staff_id"] != g.user["id"]:
            con.rollback()
            return response_error("You can only record payments for assigned customers.", 403)
        accrue_overdue_interest(con, row["loan_id"])
        pay = amount(payload.get("amount"), "Payment amount", 0.01)
        payment_date = safe_date(payload.get("payment_date", date.today().isoformat()), "Payment date")
        if date.fromisoformat(payment_date) > date.today():
            raise ValueError("Payment date cannot be in the future.")
        reference = str(payload.get("transaction_reference", "")).strip() or None
        if reference and len(reference) > 100:
            raise ValueError("Transaction reference must be 100 characters or fewer.")
        eligible = installments_through(con, row["loan_id"], row["installment_number"])
        bill = {
            "principal": round(sum(max(0, item["principal_due"] - item["principal_paid"]) for item in eligible), 2),
            "interest": round(sum(max(0, item["interest_due"] - item["interest_paid"]) for item in eligible), 2),
            "accrued_interest": round(sum(max(0, item["accrued_interest_due"] - item["accrued_interest_paid"]
                                               - item["accrued_interest_waived"]) for item in eligible), 2),
            "late_fee": round(sum(max(0, item["late_fee"] - item["late_fee_paid"]) for item in eligible), 2),
        }
        balance = round(bill["principal"] + bill["interest"] + bill["accrued_interest"] + bill["late_fee"], 2)
        if balance <= 0:
            raise ValueError("There are no outstanding installments through Week " + str(row["installment_number"]) + ".")
        if pay > balance:
            raise ValueError("Payment exceeds the consolidated balance of ₹" + format(balance, ".2f") + ".")
        allocations = allocate_payment_to_installments(eligible, pay)
        principal = round(sum(item["applied_principal"] for item in allocations), 2)
        interest = round(sum(item["applied_interest"] for item in allocations), 2)
        accrued_interest = round(sum(item["applied_accrued_interest"] for item in allocations), 2)
        late_fee = round(sum(item["applied_late_fee"] for item in allocations), 2)
        cur = con.execute("""INSERT INTO payments(installment_id,amount,payment_date,transaction_reference,applied_principal,
                          applied_interest,applied_accrued_interest,applied_late_fee,recorded_by)
                          VALUES(?,?,?,?,?,?,?,?,?)""",
                          (installment_id, pay, payment_date, reference, principal, interest, accrued_interest,
                           late_fee, g.user["id"]))
        save_payment_allocations(con, cur.lastrowid, allocations)
        for item in allocations:
            con.execute("""UPDATE installments SET amount_paid=amount_paid+?,principal_paid=principal_paid+?,
                        interest_paid=interest_paid+?,accrued_interest_paid=accrued_interest_paid+?,
                        late_fee_paid=late_fee_paid+? WHERE id=?""",
                        (item["amount"], item["applied_principal"], item["applied_interest"],
                         item["applied_accrued_interest"], item["applied_late_fee"], item["installment_id"]))
            refresh_installment(con, item["installment_id"])
        covered_weeks = [item["installment_number"] for item in allocations]
        audit("record", "payment", cur.lastrowid, after={"amount": pay, "date": payment_date,
              "reference": reference, "installment_id": installment_id, "covered_weeks": covered_weeks})
        con.commit()
        return jsonify(id=cur.lastrowid, status="Recorded", receipt_number="WL-R" + str(cur.lastrowid).zfill(6),
                       covered_weeks=covered_weeks, bill={**bill, "total": balance},
                       applied={"principal": principal, "interest": interest,
                                "accrued_interest": accrued_interest, "late_fee": late_fee}), 201
    except ValueError as exc:
        db().rollback()
        return response_error(str(exc))
    except INTEGRITY_ERRORS:
        db().rollback()
        return response_error("The transaction reference is already in use.", 409)


@app.put("/api/payments/<int:payment_id>")
@require_auth("admin")
def correct_payment(payment_id):
    payload = request.get_json(silent=True) or {}
    try:
        con = db()
        begin_write_transaction(con)
        old = con.execute("""SELECT p.*,i.principal_due,i.interest_due,i.late_fee,i.loan_id,i.id iid
                           FROM payments p JOIN installments i ON i.id=p.installment_id WHERE p.id=?""",
                          (payment_id,)).fetchone()
        if not old:
            return response_error("Payment not found.", 404)
        accrue_overdue_interest(con, old["loan_id"])
        pay = amount(payload.get("amount"), "Payment amount", 0.01)
        payment_date = safe_date(payload.get("payment_date"), "Payment date")
        if date.fromisoformat(payment_date) > date.today():
            raise ValueError("Payment date cannot be in the future.")
        reference = str(payload.get("transaction_reference", "")).strip() or None
        target = con.execute("SELECT * FROM installments WHERE id=?", (old["iid"],)).fetchone()
        previous = con.execute("""SELECT * FROM payment_allocations WHERE payment_id=?
                                ORDER BY installment_id""", (payment_id,)).fetchall()
        if previous:
            previous_allocations = [row_dict(item) for item in previous]
        else:
            previous_allocations = [{
                "installment_id": old["iid"],
                "amount": old["amount"],
                "applied_principal": old["applied_principal"],
                "applied_interest": old["applied_interest"],
                "applied_accrued_interest": old["applied_accrued_interest"],
                "applied_late_fee": old["applied_late_fee"],
            }]
        for item in previous_allocations:
            con.execute("""UPDATE installments SET amount_paid=amount_paid-?,principal_paid=principal_paid-?,
                        interest_paid=interest_paid-?,accrued_interest_paid=accrued_interest_paid-?,
                        late_fee_paid=late_fee_paid-? WHERE id=?""",
                        (item["amount"], item["applied_principal"], item["applied_interest"],
                         item["applied_accrued_interest"], item["applied_late_fee"], item["installment_id"]))
        eligible = installments_through(con, old["loan_id"], target["installment_number"])
        available = round(sum(installment_balance(item) for item in eligible), 2)
        if pay > available:
            raise ValueError("Corrected payment exceeds the consolidated installment balance.")
        allocations = allocate_payment_to_installments(eligible, pay)
        principal = round(sum(item["applied_principal"] for item in allocations), 2)
        interest = round(sum(item["applied_interest"] for item in allocations), 2)
        accrued_interest = round(sum(item["applied_accrued_interest"] for item in allocations), 2)
        late_fee = round(sum(item["applied_late_fee"] for item in allocations), 2)
        for item in allocations:
            con.execute("""UPDATE installments SET amount_paid=amount_paid+?,principal_paid=principal_paid+?,
                        interest_paid=interest_paid+?,accrued_interest_paid=accrued_interest_paid+?,
                        late_fee_paid=late_fee_paid+? WHERE id=?""",
                        (item["amount"], item["applied_principal"], item["applied_interest"],
                         item["applied_accrued_interest"], item["applied_late_fee"], item["installment_id"]))
        save_payment_allocations(con, payment_id, allocations)
        con.execute("""UPDATE payments SET amount=?,payment_date=?,transaction_reference=?,applied_principal=?,
                    applied_interest=?,applied_accrued_interest=?,applied_late_fee=?,corrected_at=CURRENT_TIMESTAMP WHERE id=?""",
                    (pay,payment_date,reference,principal,interest,accrued_interest,late_fee,payment_id))
        changed_ids = {item["installment_id"] for item in previous_allocations + allocations}
        for installment_id in changed_ids:
            refresh_installment(con, installment_id)
        audit("correct", "payment", payment_id, before=row_dict(old),
              after={**payload, "covered_weeks": [item["installment_number"] for item in allocations]})
        con.commit()
        return jsonify(ok=True)
    except ValueError as exc:
        db().rollback()
        return response_error(str(exc))
    except INTEGRITY_ERRORS:
        db().rollback()
        return response_error("The transaction reference is already in use.", 409)


@app.post("/api/installments/<int:iid>/late-charge")
@require_auth("admin")
def assess_late_charge(iid):
    con = db()
    begin_write_transaction(con)
    row = con.execute("""SELECT i.*,l.id loan_id,l.late_fee_amount,l.late_fee_disclosed,l.loan_code
                       FROM installments i JOIN loans l ON l.id=i.loan_id WHERE i.id=?""", (iid,)).fetchone()
    if not row:
        return response_error("Installment not found.", 404)
    accrue_overdue_interest(con, row["loan_id"])
    row = con.execute("""SELECT i.*,l.id loan_id,l.late_fee_amount,l.late_fee_disclosed,l.loan_code
                       FROM installments i JOIN loans l ON l.id=i.loan_id WHERE i.id=?""", (iid,)).fetchone()
    if row["due_date"] >= date.today().isoformat():
        return response_error("A late charge can only be assessed after the installment due date.")
    if not row["late_fee_disclosed"] or row["late_fee_amount"] <= 0:
        return response_error("No disclosed late charge is configured for this loan.")
    if con.execute("SELECT 1 FROM loan_charges WHERE installment_id=? AND charge_type='late_fee'", (iid,)).fetchone():
        return response_error("A late charge has already been assessed for this installment.", 409)
    description = "Disclosed late charge for missed installment " + str(row["installment_number"])
    con.execute("INSERT INTO loan_charges(loan_id,installment_id,charge_type,amount,description,disclosed) VALUES(?,?,?,?,?,1)",
                (row["loan_id"],iid,"late_fee",row["late_fee_amount"],description))
    con.execute("UPDATE installments SET late_fee=? WHERE id=?", (row["late_fee_amount"],iid))
    refresh_installment(con, iid)
    audit("assess", "late_charge", iid, after={"amount": row["late_fee_amount"], "description": description})
    con.commit()
    return jsonify(ok=True, amount=row["late_fee_amount"])


@app.post("/api/installments/<int:iid>/cancel-accrued-interest")
@require_auth("admin")
def cancel_accrued_interest(iid):
    con = db()
    begin_write_transaction(con)
    row = con.execute("SELECT * FROM installments WHERE id=?", (iid,)).fetchone()
    if not row:
        return response_error("Installment not found.", 404)
    accrue_overdue_interest(con, row["loan_id"])
    row = con.execute("SELECT * FROM installments WHERE id=?", (iid,)).fetchone()
    outstanding = max(0, round(row["accrued_interest_due"] - row["accrued_interest_paid"]
                               - row["accrued_interest_waived"], 2))
    if outstanding <= 0:
        return response_error("There is no outstanding accrued interest to cancel.", 409)
    cancelled_at = datetime.now().isoformat(timespec="seconds")
    con.execute("""UPDATE installments SET accrued_interest_waived=accrued_interest_waived+?,
                interest_accrual_cancelled_at=?,interest_accrual_cancelled_by=? WHERE id=?""",
                (outstanding, cancelled_at, g.user["id"], iid))
    refresh_installment(con, iid)
    audit("cancel", "interest", iid,
          before={"accrued_interest_outstanding": outstanding},
          after={"waived_amount": outstanding, "cancelled_at": cancelled_at})
    con.commit()
    return jsonify(ok=True, waived_amount=outstanding, cancelled_at=cancelled_at)


@app.get("/api/payments")
@require_auth()
def payments():
    sql = """SELECT p.*,i.installment_number,l.loan_code,c.full_name,c.customer_code
             FROM payments p JOIN installments i ON i.id=p.installment_id JOIN loans l ON l.id=i.loan_id
             JOIN customers c ON c.id=l.customer_id"""
    params = []
    if g.user["role"] == "staff":
        sql += " WHERE c.assigned_staff_id=?"
        params.append(g.user["id"])
    sql += " ORDER BY p.payment_date DESC,p.id DESC LIMIT 200"
    con = db()
    return jsonify(payment_records(con, con.execute(sql, params).fetchall()))


@app.get("/api/reports")
@require_auth("admin")
def reports():
    con = db()
    accrue_overdue_interest(con)
    collected_expression = rounded_sql("SUM(amount)", con=con)
    month = con.execute("""SELECT substr(payment_date,1,7) period,""" + collected_expression + """ collected,COUNT(*) payment_count
                         FROM payments GROUP BY period ORDER BY period DESC LIMIT 12""").fetchall()
    status = con.execute("SELECT status,COUNT(*) count FROM loans GROUP BY status").fetchall()
    customer = con.execute("""SELECT c.customer_code,c.full_name,COUNT(DISTINCT l.id) loans,
                            COALESCE(SUM(p.amount),0) collected
                            FROM customers c LEFT JOIN loans l ON l.customer_id=c.id
                            LEFT JOIN installments i ON i.loan_id=l.id LEFT JOIN payments p ON p.installment_id=i.id
                            GROUP BY c.id ORDER BY collected DESC LIMIT 20""").fetchall()
    overdue = con.execute("""SELECT COUNT(*) installments,
                           COALESCE(SUM(i.principal_due+i.interest_due+i.accrued_interest_due
                           -i.accrued_interest_waived+i.late_fee-i.amount_paid),0) amount
                           FROM installments i WHERE i.status!='Paid' AND i.due_date<?""", (date.today().isoformat(),)).fetchone()
    return jsonify(monthly=[row_dict(r) for r in month], loan_status=[row_dict(r) for r in status],
                   customers=[row_dict(r) for r in customer], overdue=row_dict(overdue))


@app.errorhandler(500)
def internal_error(_error):
    return jsonify(error="An unexpected server error occurred. Please try again."), 500


initialize_db()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False)
