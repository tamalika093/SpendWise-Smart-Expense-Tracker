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
    db_path = current_app.config["DATABASE"]

    backup_dir = os.path.abspath("backups")
    os.makedirs(backup_dir, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join(
        backup_dir,
        f"spendwise_backup_{timestamp}.db"
    )

    source = sqlite3.connect(db_path)
    destination = sqlite3.connect(backup_path)

    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()

    return backup_path


def restore_database(backup_path):
    db_path = current_app.config["DATABASE"]

    backup_path = os.path.abspath(backup_path)
    db_path = os.path.abspath(db_path)

    if not os.path.isfile(backup_path):
        raise FileNotFoundError("Backup file was not found.")

    if backup_path == db_path:
        raise ValueError("Cannot restore the database from itself.")

    # Check that the backup database is valid.
    source = sqlite3.connect(backup_path)

    try:
        result = source.execute("PRAGMA integrity_check").fetchone()[0]

        if result != "ok":
            raise ValueError("The backup database failed its integrity check.")

        # Create a safety backup before restoring.
        safety_backup_path = backup_database()

        destination = sqlite3.connect(db_path)

        try:
            source.backup(destination)
        finally:
            destination.close()

    finally:
        source.close()

    return safety_backup_path