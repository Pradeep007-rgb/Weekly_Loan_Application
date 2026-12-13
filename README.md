# Weekly_Loan_Application

A responsive loan-management prototype with a Flask server-side API and a local SQLite demo database. The MySQL 8 schema and sample data are in `backend/schema.sql`. The browser never connects directly to a database.

> **Demo mode only:** the included app is for workflow prototyping, not a lending or payment system. It does not process or verify money transfers. Do not enter real customer information. Confirm legal, regulatory, privacy and security requirements and use an authorized lending/payment partner before production use.

## Project structure

```text
student-dashboard/
├── README.md
├── pyproject.toml             Vercel Flask entry point
├── requirements.txt           Root Python dependencies for Vercel
├── backend/
│   ├── app.py                 Flask API, authentication and SQLite/Supabase Postgres persistence
│   ├── requirements.txt       Python dependencies
│   ├── .env.example           Local backend configuration template
│   ├── schema.sql             Normalized MySQL 8 schema, examples and reports
│   ├── test_app.py            Focused API and transaction tests
│   └── weeklyloan_demo.db     Created automatically on first startup
└── frontend/
    ├── api.js                 Same-origin API client and session display state
    ├── dashboard.html         Responsive dashboard shell
    ├── dashboard.js           Navigation, tables, forms, schedule and charts
    ├── login.html             Demo sign-in page
    └── styles.css             Responsive navy / white application theme
```

Without `SUPABASE_DB_URL`, the API stores data in SQLite for a self-contained demo. To use Supabase, the Flask backend connects to its Postgres database; Supabase credentials stay server-side and are never placed in frontend files. The existing MySQL deployment schema is still available in `backend/schema.sql`.

## Run locally

Requirements: Python 3.9 or newer and pip.

From `student-dashboard\backend` in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
py app.py
```

Open `http://127.0.0.1:5000`. The demo database and fictional records are created at first start.

Demo accounts:

| Role | Email | Password |
|---|---|---|
| Admin | `admin@weeklyloan.demo` | `demo1234` |
| Staff | `staff@weeklyloan.demo` | `demo1234` |

Set `WEEKLYLOAN_DEMO_PASSWORD` before the database is first created to seed a different demo password. Set `WEEKLYLOAN_SECRET` to a random secret for local testing. The app binds to loopback by default and has debug mode disabled. A production deployment must use HTTPS, a strong secret manager, hardened cookie settings, rate limiting, CSRF defenses, backups, monitoring and a properly configured MySQL connection.

To reset the demo data, stop the server and remove only `backend\weeklyloan_demo.db`; it will be reseeded at the next startup. Do not use the demo database for real customer data.

## Connect to Supabase Postgres

1. In Supabase, open **Connect** and copy the Postgres connection string. The `https://<project-ref>.supabase.co` project URL by itself is not a database connection string.
2. Fill in `backend\.env` (template: `backend\.env.example`). Set `SUPABASE_DB_URL` to that connection string, including the database password and `sslmode=require`; also set `WEEKLYLOAN_SECRET` to a random secret and set a bootstrap administrator email and a password of at least 12 characters.
3. Keep `backend\.env` private; it is ignored by Git. Never use a Supabase `service_role` or database credential in browser code.
4. Install dependencies and run the backend as above. With `SUPABASE_DB_URL` configured, the backend creates the application tables in the connected Postgres schema. A first administrator is created only when the database has no users and both bootstrap values are configured. Demo records are not seeded into Supabase.

The local SQLite database is not copied to Supabase automatically. Back up the project and confirm the target schema is empty or appropriate before connecting. The application has not been hardened for real lending data or production use.

## Deploy to Vercel

The root `pyproject.toml` configures Vercel to load the Flask app from `backend.app:app` and declares its Python runtime dependencies. The root `requirements.txt` also references the backend dependency list for pip-based environments. Vercel functions do not provide persistent local SQLite storage, so configure Supabase Postgres before deploying. In the Vercel project settings, add `SUPABASE_DB_URL` and a private random `WEEKLYLOAN_SECRET`. If the Supabase database is empty, also set `WEEKLYLOAN_BOOTSTRAP_ADMIN_EMAIL` and `WEEKLYLOAN_BOOTSTRAP_ADMIN_PASSWORD` (at least 12 characters). Redeploy after setting the variables.

## Application features

- Admin and staff sign-in with server-validated role permissions and hashed passwords.
- Public staff account registration; administrator accounts can only be provisioned by the configured bootstrap process or an existing administrator.
- Same-origin session cookies and CSRF-token validation for state-changing API requests; staff queries are limited to assigned customers.
- Admin customer create, view, edit, deactivate and delete (deletion is blocked when loan records exist); customer codes use the `WL-C1416` prefix followed by a sequential number, such as `WL-C1416001`; staff see assigned customers.
- Admin loan creation with a fixed 10-week term, an automatically generated weekly schedule, and separately represented principal and interest. The entered loan start date is stored as a date-only value; installment one is due one week after that date.
- Payment recording with amount/date/reference validation and one consolidated bill for unpaid installments through the selected week. Payments allocate oldest-due-first, while principal, scheduled interest, weekly accrued interest and disclosed late charges remain separately itemized on the bill and receipt.
- Overdue interest accrues at 10% per full overdue week, compounded on the installment's unpaid principal and unpaid accrued interest. Accrual stops when that installment's principal is paid; any unpaid accrued interest remains due until paid or explicitly cancelled by an administrator. Cancellations waive only the remaining accrued interest and are audited.
- Admin payment corrections with before/after audit records; corrections recalculate consolidated installment allocations in a database transaction.
- Optional, manually assessed disclosed late charge. A charge is not applied automatically; duplicate charges are blocked.
- Dashboard totals, weekly collections, pending/overdue counts, monthly collections, loan status, reports and CSV exports.

The prototype includes customer and loan create/delete operations and customer edit/view. Loans with payments and customers with loans are intentionally protected from deletion to preserve financial history. Payment processing, integrations and automatic late-charge application are not implemented.

## MySQL schema

`backend\schema.sql` defines `Admin`, `Staff`, `Customers`, `Loans`, `Installments`, `Payments`, `PaymentAllocations`, `LoanCharges` and `AuditLogs` with InnoDB foreign keys, uniqueness, indexes and checks. `PaymentAllocations` preserves how one consolidated payment is distributed across weeks and between principal, scheduled interest, accrued interest and late charges. The schema includes fictional sample customer/loan/schedule inserts plus customer, collection and overdue report queries. Replace sample password-hash placeholders with server-generated hashes before any deployment. The sample records use reserved `.test` email addresses.

## Test

From the project root:

```powershell
py -m unittest discover -s backend -p "test_*.py" -v
```

The tests cover authentication, role boundaries, weekly schedule calculations, consolidated multi-week payments with separate principal/interest allocation, overdue-interest accrual and cancellation, duplicate late-charge prevention and payment correction audit data.
