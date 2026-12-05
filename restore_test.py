import sqlite3
import os

backup_path = "backups/spendwise_backup_20261205_144433.db"
test_path = "instance/spendwise_test.db"

if not os.path.exists(backup_path):
    print("Backup file not found!")
    exit()

# Connect to backup database
source = sqlite3.connect(backup_path)

# Connect to temporary test database
target = sqlite3.connect(test_path)

try:
    # Restore backup into test database
    source.backup(target)

    print("Restore completed!")

    # Check database integrity
    integrity = target.execute(
        "PRAGMA integrity_check"
    ).fetchone()[0]

    print("Integrity check:", integrity)

    # Verify restored records
    users = target.execute(
        "SELECT COUNT(*) FROM users"
    ).fetchone()[0]

    transactions = target.execute(
        "SELECT COUNT(*) FROM transactions"
    ).fetchone()[0]

    print("Restored users:", users)
    print("Restored transactions:", transactions)

finally:
    source.close()
    target.close()
