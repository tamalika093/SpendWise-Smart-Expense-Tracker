import sqlite3
import os

backup_path = "backups/spendwise_backup.db"
test_path = "instance/spendwise_test.db"

if not os.path.exists(backup_path):
    print("Backup file not found!")
    exit()

source = sqlite3.connect(backup_path)
target = sqlite3.connect(test_path)

source.backup(target)

result = target.execute(
    "PRAGMA integrity_check"
).fetchone()[0]

print("Restore completed!")
print("Integrity check:", result)

source.close()
target.close()