"""Copia diaria de office.db en respaldos_db/ (conserva las 10 últimas). La usa el servidor desde cron."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from services.ajustes import backup_db  # noqa: E402

if __name__ == '__main__':
    dest = backup_db(ROOT / 'office.db', ROOT / 'respaldos_db')
    print(dest or 'Sin base de datos todavía.')
