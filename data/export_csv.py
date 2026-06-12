"""
SQLite の各テーブルを CSV にエクスポートする

使い方:
  python export_csv.py

出力先: ./csv/<table_name>.csv
"""

import sqlite3
import csv
from pathlib import Path

DB_PATH = Path(__file__).parent / "cs_poc.db"
OUT_DIR = Path(__file__).parent / "csv"

TABLES = ["contracts", "usage", "inquiries", "service_changes"]


def export_table(conn, table_name, out_path):
    """1テーブルをCSVに書き出す"""
    cur = conn.cursor()
    cur.execute(f"SELECT * FROM {table_name}")
    rows = cur.fetchall()
    headers = [d[0] for d in cur.description]

    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)

    return len(rows)


def main():
    if not DB_PATH.exists():
        print(f"DB が見つかりません: {DB_PATH}")
        print("先に python seed.py を実行してください")
        return

    OUT_DIR.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH)

    print(f"=== CSV エクスポート ===")
    print(f"出力先: {OUT_DIR}")
    print()

    for table in TABLES:
        out_path = OUT_DIR / f"{table}.csv"
        count = export_table(conn, table, out_path)
        print(f"  ✓ {table:20s} {count:5} 行 → {out_path.name}")

    conn.close()
    print(f"\n完了")


if __name__ == "__main__":
    main()
