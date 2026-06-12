"""
分析メトリクス標準実装

トレンド傾き・前期比較などの計算ロジックを集約する。
SKILL は自前で計算せず、必ずこのモジュールを呼ぶ。
これにより SKILL 間でメトリクスの流派が変わるのを防ぐ。

定義:
    - 直近3ヶ月: target_month から遡って3ヶ月（target_month を含む）
    - 前期: 直近3ヶ月のさらに直前3ヶ月
    - トレンド傾き: 直近6ヶ月の線形回帰の傾き（月次データ）
"""

import pandas as pd
import numpy as np
from datetime import date


def _months_back(target_month: str, n: int) -> list[str]:
    """target_month から遡って n ヶ月分の YYYY-MM リスト（古い順）"""
    y, m = map(int, target_month.split("-"))
    result = []
    for i in range(n - 1, -1, -1):
        mm = m - i
        yy = y
        while mm <= 0:
            mm += 12
            yy -= 1
        result.append(f"{yy}-{mm:02d}")
    return result


def _month_end(year_month: str) -> str:
    """YYYY-MM の月末日を YYYY-MM-DD で返す"""
    from calendar import monthrange
    y, m = map(int, year_month.split("-"))
    return f"{year_month}-{monthrange(y, m)[1]:02d}"


# ========== 利用率系 ==========
def recent_utilization(
    df_usage: pd.DataFrame,
    target_month: str,
    months: int = 3,
) -> pd.DataFrame:
    """直近 N ヶ月の平均利用率を企業ごとに返す。

    解約後（cancelled_flag=1）の月は集計対象から除外する。

    Returns:
        DataFrame[company_id, recent_utilization]
    """
    target_months = _months_back(target_month, months)
    df = df_usage[
        df_usage["year_month"].isin(target_months) & (df_usage["cancelled_flag"] == 0)
    ]
    result = (
        df.groupby("company_id")["utilization_rate"]
        .mean()
        .reset_index()
        .rename(columns={"utilization_rate": "recent_utilization"})
    )
    return result


def utilization_trend_slope(
    df_usage: pd.DataFrame,
    target_month: str,
    months: int = 6,
) -> pd.DataFrame:
    """直近 N ヶ月の利用率の線形回帰の傾きを企業ごとに返す。

    傾きの単位: 利用率変化量 / 月
    例: -0.05 なら「月あたり利用率が5%ポイント低下」

    Returns:
        DataFrame[company_id, utilization_slope]
    """
    target_months = _months_back(target_month, months)
    df = df_usage[
        df_usage["year_month"].isin(target_months) & (df_usage["cancelled_flag"] == 0)
    ].copy()
    # 月インデックスに変換
    month_to_idx = {ym: i for i, ym in enumerate(target_months)}
    df["t"] = df["year_month"].map(month_to_idx)

    def _slope(group):
        if len(group) < 2:
            return np.nan
        x = group["t"].values
        y = group["utilization_rate"].values
        slope = np.polyfit(x, y, 1)[0]
        return slope

    result = (
        df.groupby("company_id")
        .apply(_slope, include_groups=False)
        .reset_index()
        .rename(columns={0: "utilization_slope"})
    )
    return result


# ========== 問い合わせ系 ==========
def recent_inquiry_count(
    df_inquiries: pd.DataFrame,
    target_month: str,
    months: int = 3,
) -> pd.DataFrame:
    """直近 N ヶ月の問い合わせ件数を企業ごとに返す。

    Returns:
        DataFrame[company_id, recent_inquiry_count]
    """
    target_months = _months_back(target_month, months)
    df = df_inquiries[df_inquiries["date"].str[:7].isin(target_months)]
    result = (
        df.groupby("company_id")
        .size()
        .reset_index(name="recent_inquiry_count")
    )
    return result


def inquiry_growth_ratio(
    df_inquiries: pd.DataFrame,
    target_month: str,
    months: int = 3,
) -> pd.DataFrame:
    """直近 N ヶ月 vs 前 N ヶ月の問い合わせ件数比を企業ごとに返す。

    前期件数が 0 の場合は np.inf になるので注意。

    Returns:
        DataFrame[company_id, recent_count, prev_count, growth_ratio]
    """
    recent_months = _months_back(target_month, months)
    prev_months = _months_back(_months_back(target_month, months + 1)[0], months)

    df = df_inquiries.copy()
    df["ym"] = df["date"].str[:7]

    recent = df[df["ym"].isin(recent_months)].groupby("company_id").size()
    prev = df[df["ym"].isin(prev_months)].groupby("company_id").size()

    all_companies = set(recent.index) | set(prev.index)
    result = pd.DataFrame({
        "company_id": list(all_companies),
        "recent_count": [recent.get(c, 0) for c in all_companies],
        "prev_count": [prev.get(c, 0) for c in all_companies],
    })
    result["growth_ratio"] = result["recent_count"] / result["prev_count"].replace(0, np.nan)
    return result


def recent_escalation_rate(
    df_inquiries: pd.DataFrame,
    target_month: str,
    months: int = 3,
) -> pd.DataFrame:
    """直近 N ヶ月のエスカレ率（件数ベース）を企業ごとに返す。

    Returns:
        DataFrame[company_id, escalation_rate, total_inquiries]
    """
    target_months = _months_back(target_month, months)
    df = df_inquiries[df_inquiries["date"].str[:7].isin(target_months)]
    grp = df.groupby("company_id").agg(
        total_inquiries=("inquiry_id", "count"),
        escalated_count=("escalated", "sum"),
    ).reset_index()
    grp["escalation_rate"] = grp["escalated_count"] / grp["total_inquiries"]
    return grp[["company_id", "escalation_rate", "total_inquiries"]]


def recent_satisfaction(
    df_inquiries: pd.DataFrame,
    target_month: str,
    months: int = 3,
) -> pd.DataFrame:
    """直近 N ヶ月の平均満足度（解決済みのみ）を企業ごとに返す。

    Returns:
        DataFrame[company_id, recent_satisfaction]
    """
    target_months = _months_back(target_month, months)
    df = df_inquiries[
        df_inquiries["date"].str[:7].isin(target_months)
        & df_inquiries["satisfaction_score"].notna()
    ]
    result = (
        df.groupby("company_id")["satisfaction_score"]
        .mean()
        .reset_index()
        .rename(columns={"satisfaction_score": "recent_satisfaction"})
    )
    return result


# ========== 契約属性 ==========
def contract_age_months(
    df_contracts: pd.DataFrame,
    target_month: str,
) -> pd.DataFrame:
    """対象月時点の契約年齢（月）を企業ごとに返す。

    Returns:
        DataFrame[company_id, contract_age_months]
    """
    target_date = pd.Timestamp(_month_end(target_month))
    df = df_contracts.copy()
    df["contract_start_dt"] = pd.to_datetime(df["contract_start"])
    df["contract_age_months"] = (
        (target_date - df["contract_start_dt"]).dt.days / 30
    ).round().astype(int)
    return df[["company_id", "contract_age_months"]]


def days_to_renewal(
    df_contracts: pd.DataFrame,
    target_month: str,
) -> pd.DataFrame:
    """対象月時点の更新までの日数を企業ごとに返す。負の値は更新期限超過。

    Returns:
        DataFrame[company_id, days_to_renewal]
    """
    target_date = pd.Timestamp(_month_end(target_month))
    df = df_contracts.copy()
    df["renewal_dt"] = pd.to_datetime(df["renewal_date"])
    df["days_to_renewal"] = (df["renewal_dt"] - target_date).dt.days
    return df[["company_id", "days_to_renewal"]]


# ========== 包括的メトリクス ==========
def compute_all_metrics(
    snapshot: dict[str, pd.DataFrame],
    target_month: str,
) -> pd.DataFrame:
    """スナップショットから全企業の標準メトリクスをまとめて返す。

    Returns:
        DataFrame[company_id, 各種メトリクス]
    """
    df_c = snapshot["contracts"]
    df_u = snapshot["usage"]
    df_i = snapshot["inquiries"]

    base = df_c[["company_id"]].copy()

    metrics = [
        recent_utilization(df_u, target_month),
        utilization_trend_slope(df_u, target_month),
        recent_inquiry_count(df_i, target_month),
        inquiry_growth_ratio(df_i, target_month)[
            ["company_id", "growth_ratio"]
        ].rename(columns={"growth_ratio": "inquiry_growth_ratio"}),
        recent_escalation_rate(df_i, target_month),
        recent_satisfaction(df_i, target_month),
        contract_age_months(df_c, target_month),
        days_to_renewal(df_c, target_month),
    ]

    result = base
    for m in metrics:
        result = result.merge(m, on="company_id", how="left")

    return result


# ========== セルフチェック ==========
if __name__ == "__main__":
    import sqlite3
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from data.snapshot import load_snapshot

    db_path = Path(__file__).parent / "cs_poc.db"
    conn = sqlite3.connect(db_path)

    target = "2026-04"
    snap = load_snapshot(target, conn)
    metrics = compute_all_metrics(snap, target)

    print(f"=== compute_all_metrics('{target}') セルフチェック ===\n")
    print(f"列: {list(metrics.columns)}")
    print(f"行数: {len(metrics)}社")
    print()
    print("先頭5行:")
    print(metrics.head().to_string(index=False))
    print()
    print("欠損値の数:")
    print(metrics.isna().sum())

    conn.close()
