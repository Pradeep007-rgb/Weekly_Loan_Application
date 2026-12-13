import atexit
import os
import tempfile
import unittest
from datetime import date, timedelta

TEST_DIRECTORY = tempfile.mkdtemp(prefix="weeklyloan-tests-")
os.environ["WEEKLYLOAN_DB"] = os.path.join(TEST_DIRECTORY, "test.db")
os.environ["WEEKLYLOAN_SECRET"] = "unit-test-secret"
os.environ["SUPABASE_DB_URL"] = ""

from app import PostgresConnection, app  # noqa: E402


@atexit.register
def cleanup_database():
    import shutil
    shutil.rmtree(TEST_DIRECTORY, ignore_errors=True)


class LoanApiTests(unittest.TestCase):
    def setUp(self):
        app.config["TESTING"] = True
        self.client = app.test_client()

    def login(self, email="admin@weeklyloan.demo"):
        response = self.client.post("/api/login", json={"email": email, "password": "demo1234"})
        self.assertEqual(response.status_code, 200)
        user = response.get_json()
        self.csrf_token = user["csrf_token"]
        return user

    def mutate(self, method, path, payload):
        return self.client.open(path, method=method, json=payload,
                                headers={"X-CSRF-Token": self.csrf_token})

    def test_application_shell_and_static_assets_are_served(self):
        for path in ("/", "/signup.html", "/dashboard.html", "/dashboard.js", "/styles.css"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            response.get_data()
            response.close()
        self.assertEqual(self.client.get("/api/health").get_json()["mode"], "demo")

    def test_public_signup_creates_staff_only_and_rejects_invalid_or_duplicate_accounts(self):
        invalid_password = self.client.post("/api/signup", json={
            "name": "New Staff", "email": "new.staff@example.test", "password": "short",
        })
        self.assertEqual(invalid_password.status_code, 400)
        invalid_email = self.client.post("/api/signup", json={
            "name": "New Staff", "email": "not-an-email", "password": "long-enough-password",
        })
        self.assertEqual(invalid_email.status_code, 400)

        response = self.client.post("/api/signup", json={
            "name": "New Staff", "email": "New.Staff@example.test",
            "password": "long-enough-password", "role": "admin",
        })
        self.assertEqual(response.status_code, 201)
        user = response.get_json()
        self.assertEqual(user["role"], "staff")
        self.assertEqual(user["email"], "new.staff@example.test")
        self.assertEqual(self.client.get("/api/reports").status_code, 403)

        duplicate = self.client.post(
            "/api/signup",
            json={"name": "Another Staff", "email": "new.staff@example.test",
                  "password": "another-long-password"},
            headers={"X-CSRF-Token": user["csrf_token"]},
        )
        self.assertEqual(duplicate.status_code, 409)

    def create_customer(self, mobile="9988776655", assigned_staff_id=None):
        self.login()
        return self.mutate("POST", "/api/customers", {
            "full_name": "Test Customer",
            "mobile": mobile,
            "address": "1 Test Lane",
            "email": "customer@example.test",
            "registration_date": date.today().isoformat(),
            "status": "Active",
            "assigned_staff_id": assigned_staff_id,
        })

    def create_loan(self, customer_id, principal=1000, interest=0, weeks=10, start_date=None, late_fee=0):
        return self.mutate("POST", "/api/loans", {
            "customer_id": customer_id,
            "principal": principal,
            "interest_amount": interest,
            "weeks": weeks,
            "start_date": (start_date or date.today()).isoformat(),
            "late_fee_amount": late_fee,
            "late_fee_disclosed": bool(late_fee),
        })

    def set_loan_due_dates(self, loan_id, due_date):
        with app.app_context():
            from app import db
            db().execute("UPDATE installments SET due_date=? WHERE loan_id=?", (due_date.isoformat(), loan_id))
            db().commit()

    def set_installment_due_date(self, installment_id, due_date):
        with app.app_context():
            from app import db
            db().execute("UPDATE installments SET due_date=? WHERE id=?", (due_date.isoformat(), installment_id))
            db().commit()

    def test_authentication_and_role_boundary(self):
        self.assertEqual(self.client.get("/api/dashboard").status_code, 401)
        self.login("staff@weeklyloan.demo")
        response = self.mutate("POST", "/api/customers", {"full_name": "Unauthorized"})
        self.assertEqual(response.status_code, 403)
    def test_customer_code_is_a_readable_sequence_based_on_database_id(self):
        first = self.create_customer(mobile="9988776659")
        second = self.create_customer(mobile="9988776662")
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        first_id = first.get_json()["id"]
        second_id = second.get_json()["id"]
        self.assertEqual(second_id, first_id + 1)
        expected_first = "WL-C1416" + str(first_id).zfill(3)
        expected_second = "WL-C1416" + str(second_id).zfill(3)
        self.assertEqual(first.get_json()["customer_code"], expected_first)
        self.assertEqual(second.get_json()["customer_code"], expected_second)

        customers = self.client.get("/api/customers").get_json()
        customer_codes = {item["id"]: item["customer_code"] for item in customers}
        self.assertEqual(customer_codes[first_id], expected_first)
        self.assertEqual(customer_codes[second_id], expected_second)

    def test_loan_schedule_and_payment_transaction(self):
        customer_response = self.create_customer()
        self.assertEqual(customer_response.status_code, 201)
        customer_id = customer_response.get_json()["id"]
        provided_start = date.today() - timedelta(days=3)
        rejected_duration = self.create_loan(customer_id, weeks=9)
        self.assertEqual(rejected_duration.status_code, 400)
        loan_response = self.create_loan(customer_id, principal=1000, interest=100, start_date=provided_start)
        self.assertEqual(loan_response.status_code, 201)
        loan_id = loan_response.get_json()["id"]
        self.assertEqual(loan_response.get_json()["weekly_installment"], 110)

        details = self.client.get("/api/loans/" + str(loan_id)).get_json()
        self.assertEqual(len(details["schedule"]), 10)
        self.assertEqual(details["loan"]["start_date"], provided_start.isoformat())
        self.assertEqual(details["loan"]["end_date"], (provided_start + timedelta(days=70)).isoformat())
        self.assertEqual(details["schedule"][0]["due_date"], (provided_start + timedelta(days=7)).isoformat())
        self.assertEqual(sum(row["principal_due"] for row in details["schedule"]), 1000)
        self.assertEqual(sum(row["interest_due"] for row in details["schedule"]), 100)

        first = details["schedule"][0]
        overpayment = self.mutate("POST", "/api/payments", {"installment_id": first["id"], "amount": 111})
        self.assertEqual(overpayment.status_code, 400)
        payment = self.mutate("POST", "/api/payments", {
            "installment_id": first["id"], "amount": 55,
            "payment_date": date.today().isoformat(), "transaction_reference": "TEST-REF-01",
        })
        self.assertEqual(payment.status_code, 201)
        updated = self.client.get("/api/loans/" + str(loan_id)).get_json()
        self.assertEqual(updated["schedule"][0]["status"], "Partially Paid")
        payment_id = payment.get_json()["id"]
        corrected = self.mutate("PUT", "/api/payments/" + str(payment_id), {
            "amount": 60, "payment_date": date.today().isoformat(), "transaction_reference": "TEST-REF-01",
        })
        self.assertEqual(corrected.status_code, 200)
        updated = self.client.get("/api/loans/" + str(loan_id)).get_json()
        self.assertEqual(updated["schedule"][0]["amount_paid"], 60)
        with app.app_context():
            from app import db
            audit = db().execute("SELECT action FROM audit_logs WHERE entity_type='payment' AND entity_id=?",
                                 (payment_id,)).fetchall()
            self.assertIn("correct", [row["action"] for row in audit])

    def test_consolidated_payment_covers_unpaid_weeks_and_keeps_interest_separate(self):
        customer = self.create_customer(mobile="9988776660").get_json()
        loan = self.create_loan(
            customer["id"], principal=1000, interest=100,
            start_date=date.today() - timedelta(days=28),
        ).get_json()
        self.set_loan_due_dates(loan["id"], date.today())
        schedule = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"]

        first_week = self.mutate("POST", "/api/payments", {
            "installment_id": schedule[0]["id"], "amount": 110,
            "payment_date": date.today().isoformat(), "transaction_reference": "CONSOLIDATED-WEEK-1",
        })
        self.assertEqual(first_week.status_code, 201)

        target = schedule[2]
        overpayment = self.mutate("POST", "/api/payments", {
            "installment_id": target["id"], "amount": 221,
        })
        self.assertEqual(overpayment.status_code, 400)

        payment = self.mutate("POST", "/api/payments", {
            "installment_id": target["id"], "amount": 220,
            "payment_date": date.today().isoformat(), "transaction_reference": "CONSOLIDATED-WEEKS-2-3",
        })
        self.assertEqual(payment.status_code, 201)
        details = payment.get_json()
        self.assertEqual(details["covered_weeks"], [2, 3])
        self.assertEqual(details["bill"], {
            "principal": 200, "interest": 20, "accrued_interest": 0, "late_fee": 0, "total": 220,
        })
        self.assertEqual(details["applied"], {
            "principal": 200, "interest": 20, "accrued_interest": 0, "late_fee": 0,
        })

        loan_details = self.client.get("/api/loans/" + str(loan["id"])).get_json()
        self.assertEqual([row["status"] for row in loan_details["schedule"][:3]], ["Paid", "Paid", "Paid"])
        payment_id = details["id"]
        history = self.client.get("/api/payments").get_json()
        recorded = next(row for row in history if row["id"] == payment_id)
        self.assertEqual(recorded["amount"], 220)
        self.assertEqual(recorded["covered_weeks"], [2, 3])

        corrected = self.mutate("PUT", "/api/payments/" + str(payment_id), {
            "amount": 110, "payment_date": date.today().isoformat(),
            "transaction_reference": "CONSOLIDATED-WEEKS-2-3",
        })
        self.assertEqual(corrected.status_code, 200)
        corrected_schedule = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"]
        self.assertEqual(corrected_schedule[1]["status"], "Paid")
        self.assertEqual(corrected_schedule[2]["amount_paid"], 0)
        history = self.client.get("/api/payments").get_json()
        corrected_record = next(row for row in history if row["id"] == payment_id)
        self.assertEqual(corrected_record["covered_weeks"], [2])

    def test_consolidated_payment_through_week_five_covers_all_outstanding_weeks(self):
        customer = self.create_customer(mobile="9988776661").get_json()
        loan = self.create_loan(
            customer["id"], principal=1000, interest=100,
            start_date=date.today() - timedelta(days=42),
        ).get_json()
        self.set_loan_due_dates(loan["id"], date.today())
        schedule = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"]

        payment = self.mutate("POST", "/api/payments", {
            "installment_id": schedule[4]["id"], "amount": 550,
            "payment_date": date.today().isoformat(), "transaction_reference": "CONSOLIDATED-WEEKS-1-5",
        })
        self.assertEqual(payment.status_code, 201)
        self.assertEqual(payment.get_json()["covered_weeks"], [1, 2, 3, 4, 5])
        updated = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"]
        self.assertTrue(all(row["status"] == "Paid" for row in updated[:5]))
        self.assertEqual(updated[5]["amount_paid"], 0)

    def test_overdue_interest_compounds_once_per_full_week_and_is_separate_on_receipt(self):
        customer = self.create_customer(mobile="9988776670").get_json()
        loan = self.create_loan(
            customer["id"], principal=1000, start_date=date.today() - timedelta(days=21),
        ).get_json()
        self.set_loan_due_dates(loan["id"], date.today())
        with app.app_context():
            from app import db
            first_id = db().execute("SELECT id FROM installments WHERE loan_id=? AND installment_number=1",
                                    (loan["id"],)).fetchone()["id"]
            second_id = db().execute("SELECT id FROM installments WHERE loan_id=? AND installment_number=2",
                                     (loan["id"],)).fetchone()["id"]
        self.set_installment_due_date(first_id, date.today() - timedelta(days=14))
        self.set_installment_due_date(second_id, date.today() - timedelta(days=7))

        first_read = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"]
        second_read = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"]
        self.assertEqual(first_read[0]["accrued_interest_due"], 21)
        self.assertEqual(first_read[0]["interest_accrual_week"], 2)
        self.assertEqual(second_read[0]["accrued_interest_due"], 21)
        self.assertEqual(second_read[1]["accrued_interest_due"], 10)
        with app.app_context():
            from app import db
            accrual_count = db().execute(
                "SELECT COUNT(*) FROM audit_logs WHERE action='accrue' AND entity_id=?",
                (first_id,),
            ).fetchone()[0]
        self.assertEqual(accrual_count, 1)

        payment = self.mutate("POST", "/api/payments", {
            "installment_id": second_read[1]["id"], "amount": 231,
            "payment_date": date.today().isoformat(), "transaction_reference": "OVERDUE-INTEREST-RECEIPT",
        })
        self.assertEqual(payment.status_code, 201)
        recorded = payment.get_json()
        self.assertEqual(recorded["bill"]["accrued_interest"], 31)
        self.assertEqual(recorded["applied"]["accrued_interest"], 31)
        self.assertEqual(recorded["covered_weeks"], [1, 2])
        history = self.client.get("/api/payments").get_json()
        receipt = next(row for row in history if row["id"] == recorded["id"])
        self.assertEqual(receipt["applied_accrued_interest"], 31)

        corrected = self.mutate("PUT", "/api/payments/" + str(recorded["id"]), {
            "amount": 220, "payment_date": date.today().isoformat(),
            "transaction_reference": "OVERDUE-INTEREST-RECEIPT",
        })
        self.assertEqual(corrected.status_code, 200)
        corrected_schedule = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"]
        self.assertEqual(corrected_schedule[0]["accrued_interest_paid"], 21)
        self.assertEqual(corrected_schedule[1]["accrued_interest_paid"], 0)
        history = self.client.get("/api/payments").get_json()
        corrected_record = next(row for row in history if row["id"] == recorded["id"])
        self.assertEqual(corrected_record["applied_accrued_interest"], 21)

    def test_accrued_interest_remains_until_admin_cancels_and_principal_paid_stops_accrual(self):
        customer = self.create_customer(mobile="9988776671").get_json()
        loan = self.create_loan(
            customer["id"], principal=1000, start_date=date.today() - timedelta(days=21),
        ).get_json()
        self.set_loan_due_dates(loan["id"], date.today())
        with app.app_context():
            from app import db
            first_id = db().execute("SELECT id FROM installments WHERE loan_id=? AND installment_number=1",
                                    (loan["id"],)).fetchone()["id"]
        self.set_installment_due_date(first_id, date.today() - timedelta(days=14))
        schedule = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"]
        first = schedule[0]

        payment = self.mutate("POST", "/api/payments", {
            "installment_id": first["id"], "amount": 100,
            "payment_date": date.today().isoformat(), "transaction_reference": "PRINCIPAL-ONLY-PAYMENT",
        })
        self.assertEqual(payment.status_code, 201)

        with app.app_context():
            from app import db
            db().execute("UPDATE installments SET due_date=? WHERE id=?",
                         ((date.today() - timedelta(days=21)).isoformat(), first["id"]))
            db().commit()
        after_principal_payment = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"][0]
        self.assertEqual(after_principal_payment["accrued_interest_due"], 21)
        self.assertEqual(after_principal_payment["interest_accrual_week"], 2)
        self.assertEqual(after_principal_payment["accrued_interest_paid"], 0)

        self.login("staff@weeklyloan.demo")
        denied = self.mutate("POST", "/api/installments/" + str(first["id"]) + "/cancel-accrued-interest", {})
        self.assertEqual(denied.status_code, 403)

        self.login()
        cancelled = self.mutate("POST", "/api/installments/" + str(first["id"]) + "/cancel-accrued-interest", {})
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.get_json()["waived_amount"], 21)
        result = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"][0]
        self.assertEqual(result["accrued_interest_waived"], 21)
        self.assertIsNotNone(result["interest_accrual_cancelled_at"])
        self.assertEqual(result["status"], "Paid")

    def test_admin_cancellation_prevents_future_accrual_while_principal_is_unpaid(self):
        customer = self.create_customer(mobile="9988776672").get_json()
        loan = self.create_loan(
            customer["id"], principal=1000, start_date=date.today() - timedelta(days=21),
        ).get_json()
        self.set_loan_due_dates(loan["id"], date.today())
        with app.app_context():
            from app import db
            first_id = db().execute("SELECT id FROM installments WHERE loan_id=? AND installment_number=1",
                                    (loan["id"],)).fetchone()["id"]
        self.set_installment_due_date(first_id, date.today() - timedelta(days=14))

        accrued = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"][0]
        self.assertEqual(accrued["accrued_interest_due"], 21)
        cancelled = self.mutate("POST", "/api/installments/" + str(first_id) + "/cancel-accrued-interest", {})
        self.assertEqual(cancelled.status_code, 200)

        self.set_installment_due_date(first_id, date.today() - timedelta(days=21))
        after = self.client.get("/api/loans/" + str(loan["id"])).get_json()["schedule"][0]
        self.assertEqual(after["principal_paid"], 0)
        self.assertEqual(after["accrued_interest_due"], 21)
        self.assertEqual(after["accrued_interest_waived"], 21)
        self.assertEqual(after["interest_accrual_week"], 2)

    def test_late_charge_requires_disclosure_and_is_not_duplicated(self):
        customer = self.create_customer(mobile="9988776656").get_json()
        loan_response = self.create_loan(customer["id"], principal=1000, weeks=10,
                                         start_date=date.today() - timedelta(days=14), late_fee=100)
        self.assertEqual(loan_response.status_code, 201)
        schedule = self.client.get("/api/loans/" + str(loan_response.get_json()["id"])).get_json()["schedule"]
        first_id = schedule[0]["id"]
        applied = self.mutate("POST", "/api/installments/" + str(first_id) + "/late-charge", {})
        self.assertEqual(applied.status_code, 200)
        duplicate = self.mutate("POST", "/api/installments/" + str(first_id) + "/late-charge", {})
        self.assertEqual(duplicate.status_code, 409)

    def test_loan_terms_are_editable_until_first_payment(self):
        customer = self.create_customer(mobile="9988776658").get_json()
        loan = self.create_loan(customer["id"], principal=1000).get_json()
        loan_id = loan["id"]
        updated = self.mutate("PUT", "/api/loans/" + str(loan_id), {
            "customer_id": customer["id"], "principal": 1200, "interest_amount": 60,
            "weeks": 10, "start_date": date.today().isoformat(),
            "late_fee_amount": 0, "late_fee_disclosed": False,
        })
        self.assertEqual(updated.status_code, 200)
        details = self.client.get("/api/loans/" + str(loan_id)).get_json()
        self.assertEqual(len(details["schedule"]), 10)
        self.assertEqual(sum(row["principal_due"] for row in details["schedule"]), 1200)
        first = details["schedule"][0]
        self.assertEqual(self.mutate("POST", "/api/payments", {
            "installment_id": first["id"], "amount": 100,
            "payment_date": date.today().isoformat(),
        }).status_code, 201)
        blocked = self.mutate("PUT", "/api/loans/" + str(loan_id), {
            "customer_id": customer["id"], "principal": 1400, "interest_amount": 0,
            "weeks": 10, "start_date": date.today().isoformat(),
            "late_fee_amount": 0, "late_fee_disclosed": False,
        })
        self.assertEqual(blocked.status_code, 409)

    def test_mutation_requires_csrf_token(self):
        self.login()
        response = self.client.post("/api/customers", json={"full_name": "Missing token"})
        self.assertEqual(response.status_code, 403)

    def test_staff_only_sees_assigned_customers(self):
        staff = self.login("staff@weeklyloan.demo")
        customer = self.create_customer(mobile="9988776657", assigned_staff_id=staff["id"])
        self.assertEqual(customer.status_code, 201)
        self.login("staff@weeklyloan.demo")
        rows = self.client.get("/api/customers").get_json()
        self.assertTrue(any(row["mobile"] == "9988776657" for row in rows))
        dashboard = self.client.get("/api/dashboard").get_json()
        self.assertEqual(dashboard["customers"], len(rows))
        self.assertEqual(self.client.get("/api/reports").status_code, 403)


class PostgresAdapterTests(unittest.TestCase):
    def test_insert_placeholders_and_generated_id_are_adapted(self):
        class FakeCursor:
            def fetchone(self):
                return {"id": 17}

        class FakeConnection:
            def execute(self, statement, parameters, prepare=None):
                self.statement = statement
                self.parameters = parameters
                self.prepare = prepare
                return FakeCursor()

        raw_connection = FakeConnection()
        cursor = PostgresConnection(raw_connection).execute(
            "INSERT INTO customers(full_name) VALUES(?)", ("Test Customer",))

        self.assertEqual(raw_connection.statement,
                         "INSERT INTO customers(full_name) VALUES(%s) RETURNING id")
        self.assertEqual(raw_connection.parameters, ("Test Customer",))
        self.assertFalse(raw_connection.prepare)
        self.assertEqual(cursor.lastrowid, 17)


if __name__ == "__main__":
    unittest.main()
