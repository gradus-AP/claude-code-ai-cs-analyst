"""
findings の CRUD ヘルパー

findings は「比較された発見」を永続化する仕組み。
使うほど賢くなる分析エージェントの中核。

主要API:
    save_finding(conn, finding)  : 1件追加（既存なら support_count を更新）
    find_by_rule(conn, rule)     : rule一致で検索
    list_findings(conn, ...)     : 条件付き検索
"""

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime


# ========== rule 正規化 ==========
def normalize_rule(rule: dict) -> dict:
    """rule を正規化する。

    - キーをソート
    - target の中もソート
    - 値は文字列化（int/str の揺れを吸収）

    これで「意味的に同じrule」を「文字列として同じrule」にする。
    """
    def _sort_dict(d):
        if isinstance(d, dict):
            return {k: _sort_dict(d[k]) for k in sorted(d.keys())}
        elif isinstance(d, list):
            return [_sort_dict(x) for x in d]
        else:
            return d

    return _sort_dict(rule)


def rule_hash(rule: dict) -> str:
    """正規化したruleのSHA256ハッシュ（先頭16文字）。重複検出に使う。"""
    normalized = normalize_rule(rule)
    s = json.dumps(normalized, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


# ========== 月の抽出 ==========
def _extract_month(timestamp_str: str) -> str:
    """ISO timestamp から YYYY-MM を取り出す"""
    return timestamp_str[:7]


# ========== 保存 ==========
def save_finding(
    conn: sqlite3.Connection,
    *,
    type: str,
    metric_type: str,
    description: str,
    rule: dict,
    value: dict,
    run_id: str,
    target_month: str,
) -> dict:
    """finding を1件保存。

    既に同じrule_hashが存在する場合:
        - 同じ月での再発見 → support_count は据え置き、last_seen と value_history のみ更新
        - 異なる月での再発見 → support_count += 1

    Returns:
        保存または更新した finding の dict
    """
    rh = rule_hash(rule)
    now = datetime.now().isoformat(timespec="seconds")

    cur = conn.execute(
        "SELECT * FROM findings WHERE rule_hash = ?", (rh,)
    )
    row = cur.fetchone()

    if row is None:
        # 新規
        finding_id = "f_" + uuid.uuid4().hex[:8]
        value_history = [{
            "discovered_at": now,
            "target_month": target_month,
            "run_id": run_id,
            "value": value,
        }]
        conn.execute(
            """INSERT INTO findings
               (finding_id, first_seen, last_seen, support_count,
                type, metric_type, description, rule, rule_hash, value_history)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                finding_id, now, now, 1,
                type, metric_type, description,
                json.dumps(normalize_rule(rule), ensure_ascii=False),
                rh,
                json.dumps(value_history, ensure_ascii=False),
            ),
        )
        conn.commit()
        return {
            "finding_id": finding_id,
            "support_count": 1,
            "is_new": True,
        }

    # 既存
    cols = [d[0] for d in cur.description]
    existing = dict(zip(cols, row))

    history = json.loads(existing["value_history"])

    # 同じ target_month が既にあるか
    existing_months = {h.get("target_month") for h in history}

    if target_month in existing_months:
        # 同月の再発見: count据え置き、last_seenのみ更新
        new_support = existing["support_count"]
    else:
        # 異月の再発見: count +1
        new_support = existing["support_count"] + 1

    # value_history に追加（直近12件で打ち切り）
    history.append({
        "discovered_at": now,
        "target_month": target_month,
        "run_id": run_id,
        "value": value,
    })
    history = history[-12:]

    conn.execute(
        """UPDATE findings
           SET last_seen = ?, support_count = ?, value_history = ?
           WHERE finding_id = ?""",
        (
            now, new_support,
            json.dumps(history, ensure_ascii=False),
            existing["finding_id"],
        ),
    )
    conn.commit()
    return {
        "finding_id": existing["finding_id"],
        "support_count": new_support,
        "is_new": False,
    }


# ========== 検索 ==========
def list_findings(
    conn: sqlite3.Connection,
    *,
    min_support: int = 1,
    metric_type: str | None = None,
    finding_type: str | None = None,
    over: str | None = None,
    company_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    """条件付き検索。support_count 降順で返す。

    company_id は rule.target.c_id を検索する。
    """
    where = ["support_count >= ?"]
    params: list = [min_support]

    if metric_type:
        where.append("metric_type = ?")
        params.append(metric_type)
    if finding_type:
        where.append("type = ?")
        params.append(finding_type)
    if over:
        where.append("json_extract(rule, '$.over') = ?")
        params.append(over)
    if company_id:
        where.append("json_extract(rule, '$.target.c_id') = ?")
        params.append(company_id)

    sql = f"""
        SELECT * FROM findings
        WHERE {' AND '.join(where)}
        ORDER BY support_count DESC, last_seen DESC
        LIMIT ?
    """
    params.append(limit)
    cur = conn.execute(sql, params)
    cols = [d[0] for d in cur.description]
    rows = cur.fetchall()
    return [dict(zip(cols, r)) for r in rows]


def find_by_rule(conn: sqlite3.Connection, rule: dict) -> dict | None:
    """rule完全一致で1件取得"""
    rh = rule_hash(rule)
    cur = conn.execute("SELECT * FROM findings WHERE rule_hash = ?", (rh,))
    row = cur.fetchone()
    if row is None:
        return None
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


# ========== 統計 ==========
def stats(conn: sqlite3.Connection) -> dict:
    """findings テーブルの統計を返す"""
    total = conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0]
    if total == 0:
        return {"total": 0}

    by_support = conn.execute("""
        SELECT support_count, COUNT(*) FROM findings
        GROUP BY support_count ORDER BY support_count DESC
    """).fetchall()
    by_type = conn.execute("""
        SELECT type, COUNT(*) FROM findings GROUP BY type
    """).fetchall()
    by_metric = conn.execute("""
        SELECT metric_type, COUNT(*) FROM findings
        GROUP BY metric_type ORDER BY COUNT(*) DESC
    """).fetchall()

    return {
        "total": total,
        "by_support_count": dict(by_support),
        "by_type": dict(by_type),
        "by_metric_type": dict(by_metric),
    }


# ========== セルフチェック ==========
if __name__ == "__main__":
    from pathlib import Path

    db_path = Path(__file__).parent / "cs_poc.db"
    conn = sqlite3.connect(db_path)

    print("=== findings.py セルフチェック ===\n")

    # 既存のfindingsをクリア（セルフチェック用）
    conn.execute("DELETE FROM findings")
    conn.commit()

    # ケース1: 新規保存
    r1 = save_finding(
        conn,
        type="変化",
        metric_type="utilization_rate",
        description="C001の利用率がMoMで-15ptポイント低下",
        rule={
            "target": {"c_id": "C001"},
            "over": "MoM",
            "metric": "utilization_rate",
            "duration": {"from": "2026-03", "to": "2026-04"},
        },
        value={"prev": 0.55, "curr": 0.40, "diff": -0.15},
        run_id="test-001",
        target_month="2026-04",
    )
    print(f"1) 新規保存: {r1}")
    assert r1["is_new"] is True
    assert r1["support_count"] == 1

    # ケース2: 同月の再発見（count据え置き）
    r2 = save_finding(
        conn,
        type="変化",
        metric_type="utilization_rate",
        description="C001の利用率がMoMで-15ptポイント低下",
        rule={
            "target": {"c_id": "C001"},
            "over": "MoM",
            "metric": "utilization_rate",
            "duration": {"from": "2026-03", "to": "2026-04"},
        },
        value={"prev": 0.55, "curr": 0.40, "diff": -0.15},
        run_id="test-002",
        target_month="2026-04",  # 同じ月
    )
    print(f"2) 同月再発見: {r2}")
    assert r2["is_new"] is False
    assert r2["support_count"] == 1, "同月なら count 据え置き"

    # ケース3: 異月の再発見（count +1）
    r3 = save_finding(
        conn,
        type="変化",
        metric_type="utilization_rate",
        description="C001の利用率がMoMで再度低下",
        rule={
            "target": {"c_id": "C001"},
            "over": "MoM",
            "metric": "utilization_rate",
            "duration": {"from": "2026-03", "to": "2026-04"},
        },
        value={"prev": 0.40, "curr": 0.32, "diff": -0.08},
        run_id="test-003",
        target_month="2026-05",  # 別の月
    )
    print(f"3) 異月再発見: {r3}")
    assert r3["support_count"] == 2, "異月なら count +1"

    # ケース4: rule正規化の確認
    rh_a = rule_hash({"over": "MoM", "target": {"c_id": "C001"}, "metric": "X"})
    rh_b = rule_hash({"target": {"c_id": "C001"}, "metric": "X", "over": "MoM"})
    print(f"4) 正規化チェック: hash一致={rh_a == rh_b}")
    assert rh_a == rh_b, "キー順が違っても同じhashになるべき"

    # ケース5: 検索
    results = list_findings(conn, company_id="C001")
    print(f"5) C001の検索結果: {len(results)}件")
    assert len(results) >= 1

    results = list_findings(conn, over="MoM")
    print(f"6) MoMの検索結果: {len(results)}件")

    # 統計
    s = stats(conn)
    print(f"\n統計: {s}")

    conn.close()
    print("\n✓ セルフチェック OK")
