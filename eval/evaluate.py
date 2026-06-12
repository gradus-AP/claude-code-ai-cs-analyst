"""
スコアリング結果の評価スクリプト

scoring_results に保存された予測と、contracts.mu （正解）を照合して
高リスク命中率・見逃し率・誤検出率を計算する。

このスクリプトのみ contracts.mu / delta を直接参照する。
SKILL からは呼ばない。

使い方:
    python eval/evaluate.py                      # 最新の run を評価
    python eval/evaluate.py {run_id}             # 特定の run を評価
    python eval/evaluate.py --db path/to/test.db # test DB を指定
"""

import json
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).parent.parent / "data" / "cs_poc.db"

# 真のリスク閾値（mu ベース）
TRUE_HIGH_THRESHOLD = -0.20  # mu <= -0.20 を真の高リスク
TRUE_MID_THRESHOLD = -0.05   # mu <= -0.05 を真の中リスク


def evaluate(run_id: str = None, db_path: Path = None) -> dict:
    """スコアリング結果を評価して dict を返す。

    Args:
        run_id: 評価対象の run_id（None なら最新）
        db_path: 使用する DB パス（None なら DEFAULT_DB_PATH）

    Returns:
        評価結果の dict（JSON 出力用）
    """
    target_db = Path(db_path) if db_path else DEFAULT_DB_PATH
    conn = sqlite3.connect(str(target_db))

    # run_id 未指定なら最新を取得
    if run_id is None:
        row = conn.execute(
            "SELECT run_id, scored_at, target_month FROM scoring_results ORDER BY scored_at DESC LIMIT 1"
        ).fetchone()
        if row is None:
            print("scoring_results にデータがありません。先に SKILL を実行してください。")
            conn.close()
            return {}
        run_id, scored_at, target_month = row
    else:
        row = conn.execute(
            "SELECT scored_at, target_month FROM scoring_results WHERE run_id = ? LIMIT 1",
            (run_id,)
        ).fetchone()
        scored_at, target_month = (row[0], row[1]) if row else (None, None)

    # 予測と正解を結合
    cur = conn.execute("""
        SELECT s.company_id, s.risk_level, s.hypothesis_hits, s.rationale,
               c.mu, c.delta, c.mrr, c.cancelled_date
        FROM scoring_results s
        JOIN contracts c ON s.company_id = c.company_id
        WHERE s.run_id = ?
    """, (run_id,))

    rows = cur.fetchall()
    conn.close()

    if not rows:
        print(f"run_id={run_id} のデータが見つかりません")
        return {}

    # 真のリスク分類（解約済みは評価対象外）
    true_high, true_mid, true_low = [], [], []
    for cid, level, hits, rationale, mu, delta, mrr, cancelled in rows:
        if cancelled:
            continue
        if mu <= TRUE_HIGH_THRESHOLD:
            true_high.append({"company_id": cid, "mu": mu, "mrr": mrr, "predicted": level})
        elif mu <= TRUE_MID_THRESHOLD:
            true_mid.append({"company_id": cid, "mu": mu, "mrr": mrr, "predicted": level})
        else:
            true_low.append({"company_id": cid, "mu": mu, "mrr": mrr, "predicted": level})

    pred_high = [r for r in rows if r[1] == "high" and not r[7]]

    pred_high_ids = {r[0] for r in pred_high}
    true_high_ids = {x["company_id"] for x in true_high}
    true_mid_ids = {x["company_id"] for x in true_mid}

    tp_high = pred_high_ids & true_high_ids
    tp_mid = pred_high_ids & true_mid_ids
    fp = pred_high_ids - true_high_ids - true_mid_ids
    missed = true_high_ids - pred_high_ids

    precision_high = len(tp_high) / len(pred_high) if pred_high else None
    recall = len(tp_high) / len(true_high) if true_high else None
    missed_mrr = sum(x["mrr"] for x in true_high if x["company_id"] in missed)
    detected_mrr = sum(x["mrr"] for x in true_high if x["company_id"] in tp_high)

    # ターミナル出力
    print(f"=== run_id: {run_id} の評価 ===")
    print(f"DB: {target_db}  対象月: {target_month}\n")
    print(f"真の分布:")
    print(f"  高リスク（μ ≤ {TRUE_HIGH_THRESHOLD}）: {len(true_high)}社")
    print(f"  中リスク（{TRUE_HIGH_THRESHOLD} < μ ≤ {TRUE_MID_THRESHOLD}）: {len(true_mid)}社")
    print(f"  低リスク: {len(true_low)}社\n")
    print(f"予測 high: {len(pred_high)}社")
    print(f"  ├ 真の高リスク命中: {len(tp_high)}社 → {sorted(tp_high)}")
    print(f"  ├ 真の中リスク命中: {len(tp_mid)}社 → {sorted(tp_mid)}")
    print(f"  └ 低リスクを誤検出: {len(fp)}社 → {sorted(fp)}\n")
    print(f"真の高リスクの見逃し: {len(missed)}社 → {sorted(missed)}")
    if precision_high is not None:
        print(f"\n適合率（high予測のうち真の高リスク）: {precision_high:.1%}")
    if recall is not None:
        print(f"再現率（真の高リスクのうち検出）: {recall:.1%}")
    print(f"\nMRR インパクト:")
    print(f"  検出した高リスクの MRR 合計: ¥{detected_mrr:,}")
    print(f"  見逃した高リスクの MRR 合計: ¥{missed_mrr:,}")

    return {
        "run_id": run_id,
        "scored_at": scored_at,
        "target_month": target_month,
        "db_path": str(target_db),
        "true_distribution": {
            "high": len(true_high),
            "mid": len(true_mid),
            "low": len(true_low),
        },
        "predicted_high": len(pred_high),
        "tp_high": sorted(tp_high),
        "tp_mid": sorted(tp_mid),
        "false_positives": sorted(fp),
        "missed": sorted(missed),
        "precision_high": round(precision_high, 4) if precision_high is not None else None,
        "recall": round(recall, 4) if recall is not None else None,
        "detected_mrr": detected_mrr,
        "missed_mrr": missed_mrr,
    }


if __name__ == "__main__":
    args = sys.argv[1:]
    run_id = None
    db_path = None

    i = 0
    while i < len(args):
        if args[i] == "--db" and i + 1 < len(args):
            db_path = args[i + 1]
            i += 2
        else:
            run_id = args[i]
            i += 1

    result = evaluate(run_id=run_id, db_path=db_path)
    if result:
        out_path = Path("reports") / f"eval-{result['run_id']}.json"
        out_path.parent.mkdir(exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(f"\n出力: {out_path}")
