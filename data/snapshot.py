"""
スナップショット取得ヘルパー

対象月時点のデータを返す。それより未来のデータは物理的に見せない。
分析クエリは必ずこの関数を経由する。

使い方:
    from data.snapshot import load_snapshot
    
    snapshot = load_snapshot('2026-04', conn)
    df_contracts = snapshot['contracts']
    df_usage = snapshot['usage']
    df_inquiries = snapshot['inquiries']
    df_service_changes = snapshot['service_changes']
"""

import sqlite3
from calendar import monthrange
import pandas as pd


def _last_day_of_month(year_month: str) -> str:
    """YYYY-MM から その月の月末日を YYYY-MM-DD で返す"""
    y, m = map(int, year_month.split("-"))
    last_day = monthrange(y, m)[1]
    return f"{year_month}-{last_day:02d}"


def load_snapshot(target_month: str, conn: sqlite3.Connection) -> dict[str, pd.DataFrame]:
    """対象月時点のスナップショットを返す。

    Args:
        target_month: 'YYYY-MM' 形式
        conn: SQLite 接続

    Returns:
        {
            'contracts': DataFrame,
                # contracts_analysis ビュー経由（mu/delta なし）
                # cancelled_date が target_month より未来なら NULL に正規化
            'usage': DataFrame,
                # year_month <= target_month
            'inquiries': DataFrame,
                # date <= target_month 末日
            'service_changes': DataFrame,
                # date <= target_month 末日
        }

    重要:
        - mu/delta は contracts_analysis ビューに含まれないので
          このスナップショットからは絶対に見えない（リーク防止）
        - 「target_month より未来に解約した企業」も「未解約」として返る
          → 過去月の意思決定を再現できる
    """
    target_date = _last_day_of_month(target_month)

    # contracts は分析用ビュー（mu/delta なし）
    # cancelled_date は target_date 以前のものだけ残す
    contracts = pd.read_sql(
        """
        SELECT company_id, company_name, billing_type, plan,
               contract_start, renewal_date, cs_owner, mrr,
               CASE
                 WHEN cancelled_date IS NOT NULL AND date(cancelled_date) <= date(?)
                 THEN cancelled_date
                 ELSE NULL
               END AS cancelled_date
        FROM contracts_analysis
        """,
        conn, params=[target_date]
    )

    usage = pd.read_sql(
        "SELECT * FROM usage WHERE year_month <= ?",
        conn, params=[target_month]
    )

    inquiries = pd.read_sql(
        "SELECT * FROM inquiries WHERE date(date) <= date(?)",
        conn, params=[target_date]
    )

    service_changes = pd.read_sql(
        "SELECT * FROM service_changes WHERE date(date) <= date(?)",
        conn, params=[target_date]
    )

    return {
        "contracts": contracts,
        "usage": usage,
        "inquiries": inquiries,
        "service_changes": service_changes,
    }


def latest_month(conn: sqlite3.Connection) -> str:
    """usage テーブルの最新 year_month を返す"""
    row = conn.execute("SELECT MAX(year_month) FROM usage").fetchone()
    return row[0]


# ========== セルフチェック ==========
if __name__ == "__main__":
    from pathlib import Path

    db_path = Path(__file__).parent / "cs_poc.db"
    conn = sqlite3.connect(db_path)

    target = "2026-04"
    snapshot = load_snapshot(target, conn)

    print(f"=== load_snapshot('{target}') セルフチェック ===\n")
    for name, df in snapshot.items():
        print(f"  {name:20s}: {len(df):5} 行  columns={list(df.columns)}")

    # mu/delta がリークしていないことを確認
    contracts = snapshot["contracts"]
    assert "mu" not in contracts.columns, "mu がリークしている！"
    assert "delta" not in contracts.columns, "delta がリークしている！"
    print("\n  ✓ mu/delta リークなし")

    # 対象月より未来のデータが入っていないことを確認
    if "year_month" in snapshot["usage"].columns:
        max_ym = snapshot["usage"]["year_month"].max()
        assert max_ym <= target, f"usage に未来データ: {max_ym}"
        print(f"  ✓ usage 最大月 = {max_ym}")

    # cancelled_date のスナップショット正規化を確認
    cancelled_in_snapshot = contracts["cancelled_date"].notna().sum()
    # 全期間で解約した企業数
    total_cancelled = conn.execute(
        "SELECT COUNT(*) FROM contracts WHERE cancelled_date IS NOT NULL"
    ).fetchone()[0]
    print(f"  ✓ 全期間解約: {total_cancelled}社 → 対象月時点で解約済み: {cancelled_in_snapshot}社")

    conn.close()
    print("\n  セルフチェック OK")
