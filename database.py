import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from flask import current_app
from werkzeug.security import generate_password_hash, check_password_hash



@contextmanager
def get_db_connection():
    db_path = current_app.config["DATABASE"]

    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row

    # Enforce foreign key relationships.
    conn.execute("PRAGMA foreign_keys = ON")

    # Wait up to 30 seconds if the database is temporarily locked.
    conn.execute("PRAGMA busy_timeout = 30000")

    try:
        yield conn
        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def initialize_database():
    db_path = current_app.config["DATABASE"]

    os.makedirs(
        os.path.dirname(db_path) or ".",
        exist_ok=True
    )

    with get_db_connection() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL CHECK(amount > 0),
                transaction_type TEXT NOT NULL
                    CHECK(transaction_type IN ('income', 'expense')),
                category TEXT NOT NULL,
                description TEXT,
                transaction_date TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            monthly_limit REAL NOT NULL
                CHECK(monthly_limit > 0),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            UNIQUE(user_id, category),

            FOREIGN KEY (user_id)
                REFERENCES users(id)
                ON DELETE CASCADE
        );
    """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS salary_settings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL UNIQUE,
                monthly_salary REAL NOT NULL CHECK(monthly_salary > 0),
                next_payday TEXT NOT NULL,
                savings_reserve REAL NOT NULL DEFAULT 0
                    CHECK(savings_reserve >= 0),
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS financial_obligations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                amount REAL NOT NULL CHECK(amount > 0),
                obligation_type TEXT NOT NULL
                    CHECK(obligation_type IN ('EMI', 'Loan', 'Fixed Bill')),
                due_date TEXT NOT NULL,
                is_paid INTEGER NOT NULL DEFAULT 0
                    CHECK(is_paid IN (0, 1)),
                paid_at TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_obligations_user_due
            ON financial_obligations(user_id, due_date, is_paid)
        """)

        # Savings goals
        conn.execute("""
            CREATE TABLE IF NOT EXISTS savings_goals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                target_amount REAL NOT NULL CHECK(target_amount > 0),
                target_date TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        # Individual contributions to savings goals
        conn.execute("""
            CREATE TABLE IF NOT EXISTS savings_goal_contributions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                goal_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL CHECK(amount > 0),
                contribution_date TEXT NOT NULL,
                note TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (goal_id)
                    REFERENCES savings_goals(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_savings_goals_user
            ON savings_goals(user_id, target_date)
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_goal_contributions
            ON savings_goal_contributions(user_id, goal_id)
        """)

        # Separate loan information for EMI payoff projections
        conn.execute("""
            CREATE TABLE IF NOT EXISTS loan_plans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                loan_name TEXT NOT NULL,
                lender TEXT,
                outstanding_principal REAL NOT NULL
                    CHECK(outstanding_principal > 0),
                annual_interest_rate REAL NOT NULL
                    CHECK(annual_interest_rate >= 0),
                monthly_emi REAL NOT NULL
                    CHECK(monthly_emi > 0),
                extra_monthly_payment REAL NOT NULL DEFAULT 0
                    CHECK(extra_monthly_payment >= 0),
                next_due_date TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_loan_plans_user
            ON loan_plans(user_id)
        """)


        # Recurring payment plans
        conn.execute("""
            CREATE TABLE IF NOT EXISTS recurring_payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                payment_type TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Other',
                amount REAL NOT NULL CHECK(amount > 0),
                frequency TEXT NOT NULL
                    CHECK(frequency IN (
                        'weekly',
                        'monthly',
                        'quarterly',
                        'yearly'
                    )),
                next_due_date TEXT NOT NULL,
                reminder_days INTEGER NOT NULL DEFAULT 3
                    CHECK(reminder_days BETWEEN 0 AND 30),
                is_active INTEGER NOT NULL DEFAULT 1
                    CHECK(is_active IN (0, 1)),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_recurring_payments_user_due
            ON recurring_payments(user_id, is_active, next_due_date)
        """)

        # History of completed recurring payments
        conn.execute("""
            CREATE TABLE IF NOT EXISTS recurring_payment_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recurring_payment_id INTEGER,
                user_id INTEGER NOT NULL,
                payment_name TEXT NOT NULL,
                amount REAL NOT NULL CHECK(amount > 0),
                category TEXT NOT NULL,
                paid_date TEXT NOT NULL,
                transaction_id INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (recurring_payment_id)
                    REFERENCES recurring_payments(id)
                    ON DELETE SET NULL,
                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (transaction_id)
                    REFERENCES transactions(id)
                    ON DELETE SET NULL
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_recurring_history_user_date
            ON recurring_payment_history(user_id, paid_date)
        """)

        

        # Improve user-specific transaction queries.
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_transactions_user_date
            ON transactions(user_id, transaction_date DESC, id DESC)
        """)

        # Improve transaction type and category queries.
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_transactions_user_type_category
            ON transactions(user_id, transaction_type, category)
        """)



# USER FUNCTIONS

def register_user(name, email, password):
    password_hash = generate_password_hash(password)

    try:
        with get_db_connection() as conn:
            conn.execute("""
                INSERT INTO users (name, email, password_hash)
                VALUES (?, ?, ?)
            """, (name, email, password_hash))

            conn.commit()

        return True, "Account created successfully!"

    except sqlite3.IntegrityError:
        return False, "An account with this email already exists."


def get_user_by_email(email):
    with get_db_connection() as conn:
        user = conn.execute("""
            SELECT id, name, email, password_hash
            FROM users
            WHERE email = ?
        """, (email,)).fetchone()

    return user


def verify_user(email, password):
    user = get_user_by_email(email)

    if user is None:
        return None

    if check_password_hash(user["password_hash"], password):
        return {
            "id": user["id"],
            "name": user["name"],
            "email": user["email"]
        }

    return None


# TRANSACTION FUNCTIONS

def add_transaction(
    user_id,
    amount,
    transaction_type,
    category,
    description,
    transaction_date
):
    with get_db_connection() as conn:
        conn.execute("""
            INSERT INTO transactions (
                user_id,
                amount,
                transaction_type,
                category,
                description,
                transaction_date
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            user_id,
            amount,
            transaction_type,
            category,
            description,
            transaction_date
        ))

        conn.commit()


def get_user_transactions(user_id):
    with get_db_connection() as conn:
        transactions = conn.execute("""
            SELECT *
            FROM transactions
            WHERE user_id = ?
            ORDER BY transaction_date DESC, id DESC
        """, (user_id,)).fetchall()

    return transactions


def get_transaction_by_id(transaction_id, user_id):
    with get_db_connection() as conn:
        transaction = conn.execute("""
            SELECT *
            FROM transactions
            WHERE id = ? AND user_id = ?
        """, (transaction_id, user_id)).fetchone()

    return transaction


def update_transaction(
    transaction_id,
    user_id,
    amount,
    transaction_type,
    category,
    description,
    transaction_date
):
    with get_db_connection() as conn:
        cursor = conn.execute("""
            UPDATE transactions
            SET
                amount = ?,
                transaction_type = ?,
                category = ?,
                description = ?,
                transaction_date = ?
            WHERE id = ? AND user_id = ?
        """, (
            amount,
            transaction_type,
            category,
            description,
            transaction_date,
            transaction_id,
            user_id
        ))

        conn.commit()

        return cursor.rowcount > 0


def delete_transaction(transaction_id, user_id):
    with get_db_connection() as conn:
        cursor = conn.execute("""
            DELETE FROM transactions
            WHERE id = ? AND user_id = ?
        """, (transaction_id, user_id))

        conn.commit()

        return cursor.rowcount > 0


def get_transaction_summary(user_id):
    with get_db_connection() as conn:
        summary = conn.execute("""
            SELECT
                COALESCE(
                    SUM(
                        CASE
                            WHEN transaction_type = 'income'
                            THEN amount ELSE 0
                        END
                    ), 0
                ) AS total_income,

                COALESCE(
                    SUM(
                        CASE
                            WHEN transaction_type = 'expense'
                            THEN amount ELSE 0
                        END
                    ), 0
                ) AS total_expenses

            FROM transactions
            WHERE user_id = ?
        """, (user_id,)).fetchone()

    total_income = summary["total_income"]
    total_expenses = summary["total_expenses"]

    return {
        "total_income": total_income,
        "total_expenses": total_expenses,
        "balance": total_income - total_expenses
    }


def get_expense_breakdown(user_id):
    with get_db_connection() as conn:
        breakdown = conn.execute("""
            SELECT
                category,
                SUM(amount) AS total
            FROM transactions
            WHERE user_id = ?
              AND transaction_type = 'expense'
            GROUP BY category
            ORDER BY total DESC
        """, (user_id,)).fetchall()

    return breakdown


def backup_database():
    db_path = os.path.abspath(current_app.config["DATABASE"])

    backup_dir = os.path.abspath("backups")
    os.makedirs(backup_dir, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")

    backup_path = os.path.join(
        backup_dir,
        f"spendwise_backup_{timestamp}.db"
    )

    source = sqlite3.connect(db_path, timeout=30)
    destination = sqlite3.connect(backup_path)

    try:
        # Create a consistent SQLite backup.
        source.backup(destination)

        # Verify backup integrity.
        integrity = destination.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0]

        if integrity != "ok":
            raise ValueError("Database backup integrity check failed.")

    except Exception:
        if os.path.exists(backup_path):
            os.remove(backup_path)
        raise

    finally:
        destination.close()
        source.close()

    # Keep only the latest 10 backups.
    cleanup_old_backups()

    return backup_path


def cleanup_old_backups(keep=10):
    backup_dir = os.path.abspath("backups")

    if not os.path.isdir(backup_dir):
        return

    backup_files = [
        os.path.join(backup_dir, filename)
        for filename in os.listdir(backup_dir)
        if filename.startswith("spendwise_backup_")
        and filename.endswith(".db")
        and os.path.isfile(os.path.join(backup_dir, filename))
    ]

    # Sort newest first.
    backup_files.sort(
        key=os.path.getmtime,
        reverse=True
    )

    # Remove backups beyond the retention limit.
    for old_backup in backup_files[keep:]:
        os.remove(old_backup)





def restore_database(backup_path):
    db_path = os.path.abspath(current_app.config["DATABASE"])
    backup_path = os.path.abspath(backup_path)

    if not os.path.isfile(backup_path):
        raise FileNotFoundError("Backup file was not found.")

    if backup_path == db_path:
        raise ValueError("Cannot restore the database from itself.")

    temp_path = db_path + ".restore_tmp"

    # Validate backup database.
    source = sqlite3.connect(backup_path)

    try:
        integrity = source.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0]

        if integrity != "ok":
            raise ValueError("Backup database is corrupted.")

        # Verify required tables exist.
        tables = {
            row[0] for row in source.execute("""
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
            """).fetchall()
        }

        if not {"users", "transactions"}.issubset(tables):
            raise ValueError("Backup database has missing tables.")

        # Create safety backup before restoration.
        safety_backup_path = backup_database()

        # Remove previous temporary database and sidecar files.
        for path in (temp_path, temp_path + "-wal", temp_path + "-shm"):
            if os.path.exists(path):
                os.remove(path)

        # Restore into temporary database.
        destination = sqlite3.connect(temp_path)

        try:
            source.backup(destination)

            restored_integrity = destination.execute(
                "PRAGMA integrity_check"
            ).fetchone()[0]

            if restored_integrity != "ok":
                raise ValueError("Restored database verification failed.")

            destination.execute("PRAGMA journal_mode = DELETE")

        finally:
            destination.close()

    finally:
        source.close()

    # Remove old WAL sidecars after the application is stopped.
    for path in (db_path + "-wal", db_path + "-shm"):
        if os.path.exists(path):
            os.remove(path)

    # Replace original database.
    os.replace(temp_path, db_path)

    return safety_backup_path


def save_user_budget(user_id, category, monthly_limit):
    """Create or update a user's monthly category budget."""
    with get_db_connection() as conn:
        conn.execute("""
            INSERT INTO budgets (user_id, category, monthly_limit)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id, category)
            DO UPDATE SET
                monthly_limit = excluded.monthly_limit,
                updated_at = CURRENT_TIMESTAMP
        """, (user_id, category, monthly_limit))


def delete_user_budget(budget_id, user_id):
    """Delete a budget belonging to the logged-in user only."""
    with get_db_connection() as conn:
        cursor = conn.execute("""
            DELETE FROM budgets
            WHERE id = ? AND user_id = ?
        """, (budget_id, user_id))

        return cursor.rowcount > 0


def get_user_budget_overview(user_id, month_start, next_month_start):
    """Calculate monthly spending against each category budget."""
    with get_db_connection() as conn:
        rows = conn.execute("""
            SELECT
                b.id,
                b.category,
                b.monthly_limit,
                COALESCE(SUM(t.amount), 0) AS spent
            FROM budgets AS b
            LEFT JOIN transactions AS t
                ON t.user_id = b.user_id
                AND t.category = b.category
                AND t.transaction_type = 'expense'
                AND t.transaction_date >= ?
                AND t.transaction_date < ?
            WHERE b.user_id = ?
            GROUP BY b.id, b.category, b.monthly_limit
            ORDER BY b.category COLLATE NOCASE
        """, (month_start, next_month_start, user_id)).fetchall()

    overview = []

    for row in rows:
        limit = float(row["monthly_limit"])
        spent = float(row["spent"])
        percentage = (spent / limit) * 100

        if percentage >= 100:
            status = "exceeded"
        elif percentage >= 90:
            status = "critical"
        elif percentage >= 70:
            status = "warning"
        else:
            status = "good"

        overview.append({
            "id": row["id"],
            "category": row["category"],
            "monthly_limit": limit,
            "spent": spent,
            "percentage": percentage,
            "progress_width": min(percentage, 100),
            "remaining": max(limit - spent, 0),
            "over_by": max(spent - limit, 0),
            "status": status
        })

    return overview

# ==========================================
# SAFE-TO-SPEND AND FINANCIAL OBLIGATIONS
# ==========================================

def save_salary_plan(user_id, monthly_salary, next_payday, savings_reserve):
    with get_db_connection() as conn:
        conn.execute("""
            INSERT INTO salary_settings (
                user_id,
                monthly_salary,
                next_payday,
                savings_reserve
            )
            VALUES (?, ?, ?, ?)

            ON CONFLICT(user_id)
            DO UPDATE SET
                monthly_salary = excluded.monthly_salary,
                next_payday = excluded.next_payday,
                savings_reserve = excluded.savings_reserve,
                updated_at = CURRENT_TIMESTAMP
        """, (
            user_id,
            monthly_salary,
            next_payday,
            savings_reserve
        ))


def get_salary_plan(user_id):
    with get_db_connection() as conn:
        plan = conn.execute("""
            SELECT
                monthly_salary,
                next_payday,
                savings_reserve
            FROM salary_settings
            WHERE user_id = ?
        """, (user_id,)).fetchone()

    return plan


def add_financial_obligation(
    user_id,
    name,
    amount,
    obligation_type,
    due_date
):
    with get_db_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO financial_obligations (
                user_id,
                name,
                amount,
                obligation_type,
                due_date
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            user_id,
            name,
            amount,
            obligation_type,
            due_date
        ))

        return cursor.lastrowid


def get_user_obligations(user_id):
    with get_db_connection() as conn:
        obligations = conn.execute("""
            SELECT
                id,
                name,
                amount,
                obligation_type,
                due_date,
                is_paid,
                paid_at
            FROM financial_obligations
            WHERE user_id = ?
            ORDER BY
                is_paid ASC,
                due_date ASC,
                id DESC
        """, (user_id,)).fetchall()

    return obligations


def mark_financial_obligation_paid(
    obligation_id,
    user_id,
    paid_date
):
    with get_db_connection() as conn:

        obligation = conn.execute("""
            SELECT name, amount, is_paid
            FROM financial_obligations
            WHERE id = ? AND user_id = ?
        """, (
            obligation_id,
            user_id
        )).fetchone()

        if obligation is None or obligation["is_paid"]:
            return False

        cursor = conn.execute("""
            UPDATE financial_obligations
            SET
                is_paid = 1,
                paid_at = ?
            WHERE id = ?
              AND user_id = ?
              AND is_paid = 0
        """, (
            paid_date,
            obligation_id,
            user_id
        ))

        if cursor.rowcount != 1:
            return False

        # Record the payment as an expense automatically.
        # This updates the user's available balance.
        conn.execute("""
            INSERT INTO transactions (
                user_id,
                amount,
                transaction_type,
                category,
                description,
                transaction_date
            )
            VALUES (?, ?, 'expense', 'Other', ?, ?)
        """, (
            user_id,
            obligation["amount"],
            f"Payment: {obligation['name']}",
            paid_date
        ))

        return True


def delete_financial_obligation(obligation_id, user_id):
    with get_db_connection() as conn:
        cursor = conn.execute("""
            DELETE FROM financial_obligations
            WHERE id = ? AND user_id = ?
        """, (
            obligation_id,
            user_id
        ))

        return cursor.rowcount > 0

    # ==========================================
# SAVINGS GOALS
# ==========================================

def create_savings_goal(
    user_id,
    name,
    target_amount,
    target_date
):
    with get_db_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO savings_goals (
                user_id,
                name,
                target_amount,
                target_date
            )
            VALUES (?, ?, ?, ?)
        """, (
            user_id,
            name,
            target_amount,
            target_date
        ))

        return cursor.lastrowid


def get_user_savings_goals(user_id):
    with get_db_connection() as conn:
        goals = conn.execute("""
            SELECT
                g.id,
                g.name,
                g.target_amount,
                g.target_date,
                g.created_at,
                COALESCE(SUM(c.amount), 0) AS saved_amount
            FROM savings_goals AS g
            LEFT JOIN savings_goal_contributions AS c
                ON c.goal_id = g.id
                AND c.user_id = g.user_id
            WHERE g.user_id = ?
            GROUP BY g.id
            ORDER BY g.target_date ASC, g.id DESC
        """, (user_id,)).fetchall()

    return goals


def add_savings_contribution(
    goal_id,
    user_id,
    amount,
    contribution_date,
    note=""
):
    with get_db_connection() as conn:

        goal = conn.execute("""
            SELECT
                g.target_amount,
                COALESCE(SUM(c.amount), 0) AS saved_amount
            FROM savings_goals AS g
            LEFT JOIN savings_goal_contributions AS c
                ON c.goal_id = g.id
                AND c.user_id = g.user_id
            WHERE g.id = ?
              AND g.user_id = ?
            GROUP BY g.id
        """, (
            goal_id,
            user_id
        )).fetchone()

        if goal is None:
            return False

        remaining = (
            float(goal["target_amount"])
            - float(goal["saved_amount"])
        )

        if amount > remaining:
            return False

        conn.execute("""
            INSERT INTO savings_goal_contributions (
                goal_id,
                user_id,
                amount,
                contribution_date,
                note
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            goal_id,
            user_id,
            amount,
            contribution_date,
            note
        ))

        return True


def delete_savings_goal(goal_id, user_id):
    with get_db_connection() as conn:
        cursor = conn.execute("""
            DELETE FROM savings_goals
            WHERE id = ? AND user_id = ?
        """, (
            goal_id,
            user_id
        ))

        return cursor.rowcount > 0


# ==========================================
# EMI FREEDOM PLANNER
# ==========================================

def create_loan_plan(
    user_id,
    loan_name,
    lender,
    outstanding_principal,
    annual_interest_rate,
    monthly_emi,
    extra_monthly_payment,
    next_due_date
):
    with get_db_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO loan_plans (
                user_id,
                loan_name,
                lender,
                outstanding_principal,
                annual_interest_rate,
                monthly_emi,
                extra_monthly_payment,
                next_due_date
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id,
            loan_name,
            lender,
            outstanding_principal,
            annual_interest_rate,
            monthly_emi,
            extra_monthly_payment,
            next_due_date
        ))

        return cursor.lastrowid


def get_user_loan_plans(user_id):
    with get_db_connection() as conn:
        loans = conn.execute("""
            SELECT
                id,
                loan_name,
                lender,
                outstanding_principal,
                annual_interest_rate,
                monthly_emi,
                extra_monthly_payment,
                next_due_date
            FROM loan_plans
            WHERE user_id = ?
            ORDER BY id DESC
        """, (user_id,)).fetchall()

    return loans


def delete_loan_plan(loan_id, user_id):
    with get_db_connection() as conn:
        cursor = conn.execute("""
            DELETE FROM loan_plans
            WHERE id = ? AND user_id = ?
        """, (
            loan_id,
            user_id
        ))

        return cursor.rowcount > 0

    
# ==========================================
# RECURRING PAYMENTS
# ==========================================

def create_recurring_payment(
    user_id,
    name,
    payment_type,
    category,
    amount,
    frequency,
    next_due_date,
    reminder_days
):
    with get_db_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO recurring_payments (
                user_id,
                name,
                payment_type,
                category,
                amount,
                frequency,
                next_due_date,
                reminder_days
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id,
            name,
            payment_type,
            category,
            amount,
            frequency,
            next_due_date,
            reminder_days
        ))

        return cursor.lastrowid


def get_user_recurring_payments(user_id):
    with get_db_connection() as conn:
        payments = conn.execute("""
            SELECT
                rp.*,
                (
                    SELECT COUNT(*)
                    FROM recurring_payment_history h
                    WHERE h.recurring_payment_id = rp.id
                ) AS payment_count,
                (
                    SELECT MAX(h.paid_date)
                    FROM recurring_payment_history h
                    WHERE h.recurring_payment_id = rp.id
                ) AS last_paid_date
            FROM recurring_payments rp
            WHERE rp.user_id = ?
            ORDER BY
                rp.is_active DESC,
                rp.next_due_date ASC,
                rp.id DESC
        """, (user_id,)).fetchall()

    return payments


def get_user_recurring_payment_history(user_id, limit=20):
    with get_db_connection() as conn:
        history = conn.execute("""
            SELECT
                id,
                recurring_payment_id,
                payment_name,
                amount,
                category,
                paid_date,
                transaction_id
            FROM recurring_payment_history
            WHERE user_id = ?
            ORDER BY paid_date DESC, id DESC
            LIMIT ?
        """, (
            user_id,
            limit
        )).fetchall()

    return history


def record_recurring_payment(
    payment_id,
    user_id,
    expected_due_date,
    paid_date,
    next_due_date
):
    with get_db_connection() as conn:

        # Lock the write transaction so duplicate submissions
        # cannot record the same scheduled payment twice.
        conn.execute("BEGIN IMMEDIATE")

        payment = conn.execute("""
            SELECT
                id,
                name,
                amount,
                category,
                next_due_date,
                is_active
            FROM recurring_payments
            WHERE id = ? AND user_id = ?
        """, (
            payment_id,
            user_id
        )).fetchone()

        if (
            payment is None
            or not payment["is_active"]
            or payment["next_due_date"] != expected_due_date
        ):
            return False

        # Record the actual expense.
        transaction_cursor = conn.execute("""
            INSERT INTO transactions (
                user_id,
                amount,
                transaction_type,
                category,
                description,
                transaction_date
            )
            VALUES (?, ?, 'expense', ?, ?, ?)
        """, (
            user_id,
            payment["amount"],
            payment["category"],
            f"Recurring payment: {payment['name']}",
            paid_date
        ))

        transaction_id = transaction_cursor.lastrowid

        # Preserve a separate payment history record.
        conn.execute("""
            INSERT INTO recurring_payment_history (
                recurring_payment_id,
                user_id,
                payment_name,
                amount,
                category,
                paid_date,
                transaction_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            payment_id,
            user_id,
            payment["name"],
            payment["amount"],
            payment["category"],
            paid_date,
            transaction_id
        ))

        # Advance the next scheduled payment.
        cursor = conn.execute("""
            UPDATE recurring_payments
            SET
                next_due_date = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
              AND user_id = ?
              AND next_due_date = ?
              AND is_active = 1
        """, (
            next_due_date,
            payment_id,
            user_id,
            expected_due_date
        ))

        if cursor.rowcount != 1:
            raise RuntimeError(
                "Recurring payment schedule could not be updated."
            )

        return True


def set_recurring_payment_active(
    payment_id,
    user_id,
    is_active
):
    with get_db_connection() as conn:
        cursor = conn.execute("""
            UPDATE recurring_payments
            SET
                is_active = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
        """, (
            1 if is_active else 0,
            payment_id,
            user_id
        ))

        return cursor.rowcount > 0


def delete_recurring_payment(payment_id, user_id):
    with get_db_connection() as conn:
        cursor = conn.execute("""
            DELETE FROM recurring_payments
            WHERE id = ? AND user_id = ?
        """, (
            payment_id,
            user_id
        ))

        return cursor.rowcount > 0
