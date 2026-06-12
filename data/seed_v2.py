"""
CS分析エージェント seed_v2.py
生成モデルベースの Synthetic データ生成

設計思想:
  - 各社に隠れパラメータ (μ, δ) を割り当てる
  - μ : トレンド項（サービスへの期待）∈ ℝ
  - δ : 問合せレート（基準値からの倍率）∈ ℝ＋
  - 利用率・問合せ・エスカレ・満足度はパラメータから確率的に生成
  - 累積ストレスが閾値を超えると解約

特徴:
  - パターン分類を最初に決めない
  - 結果として「利用率低下型」「問合せ急増型」等が自然に現れる
  - 契約開始日も散らすことで契約年齢の効果が出る
"""

import sqlite3
import math
import random
from datetime import date, timedelta
from pathlib import Path

# ========== 設定 ==========
DB_PATH = Path(__file__).parent / "cs_poc.db"
TODAY = date(2026, 5, 26)
N_COMPANIES = 100
MAX_CONTRACT_AGE_DAYS = 365 * 3   # 契約開始は過去3年以内
OBSERVATION_MONTHS = 24            # 履歴の観察期間
SEED = 42

# 解約判定の閾値（このストレス累積を超えると解約）
STRESS_THRESHOLD = 8.0

# プラン別MRR（円）と基準ライセンス数
PLAN_INFO = {
    "Starter":    {"mrr":  50_000, "licenses":  10},
    "Pro":        {"mrr": 150_000, "licenses":  50},
    "Enterprise": {"mrr": 400_000, "licenses": 200},
}

TOPICS = [
    "ログインできない", "機能の使い方", "データエクスポート", "API連携",
    "請求・支払い", "権限設定", "パフォーマンス低下", "解約手続き",
]

CS_OWNERS = ["田中", "佐藤", "鈴木", "高橋", "山田"]

random.seed(SEED)


# ========== ユーティリティ ==========
def month_offset(base_date, months_ago):
    """base_date から months_ago ヶ月前の YYYY-MM を返す"""
    y, m = base_date.year, base_date.month - months_ago
    while m <= 0:
        m += 12
        y -= 1
    while m > 12:
        m -= 12
        y += 1
    return f"{y}-{m:02d}"


def month_to_date(year_month, day=1):
    y, m = year_month.split("-")
    return date(int(y), int(m), day)


def months_between(d1, d2):
    """d1 から d2 までの月数（d2 > d1 の前提）"""
    return (d2.year - d1.year) * 12 + (d2.month - d1.month)


def sigmoid(x):
    return 1 / (1 + math.exp(-x))


def clip(x, lo, hi):
    return max(lo, min(hi, x))


def lognormal(mean_log=0, sd_log=0.5):
    """LogNormal 分布"""
    return math.exp(random.gauss(mean_log, sd_log))


# ========== 会社パラメータの生成 ==========
def generate_company_params(n=N_COMPANIES):
    """各社の隠れパラメータと基本属性を生成"""
    companies = []
    for i in range(1, n + 1):
        # 契約開始日（過去3年以内、最も新しいので30日前）
        days_ago = random.randint(30, MAX_CONTRACT_AGE_DAYS)
        contract_start = TODAY - timedelta(days=days_ago)

        plan = random.choices(
            ["Starter", "Pro", "Enterprise"],
            weights=[2, 4, 2]
        )[0]
        billing = random.choices(["monthly", "annual"], weights=[2, 5])[0]

        # 隠れパラメータ
        mu = random.gauss(0, 0.5)        # トレンド項
        delta = lognormal(0, 0.5)        # 問合せレート倍率

        # 更新日：契約開始から年単位or月単位で計算
        if billing == "annual":
            # 直近の更新タイミングから1年後
            years_since_start = (TODAY - contract_start).days / 365
            next_renewal = contract_start + timedelta(days=int((int(years_since_start) + 1) * 365))
        else:
            # monthlyは月初を更新日扱い
            next_renewal = TODAY + timedelta(days=random.randint(1, 28))

        companies.append({
            "company_id": f"C{i:03d}",
            "company_name": f"企業{i:02d}",
            "contract_start": contract_start,
            "plan": plan,
            "billing_type": billing,
            "renewal_date": next_renewal,
            "cs_owner": random.choice(CS_OWNERS),
            "mu": mu,
            "delta": delta,
        })
    return companies


# ========== 月次データの生成 ==========
def simulate_company(company):
    """1社の月次データを生成（usage と inquiries を返す）

    生成式:
      契約年齢 age（月） に応じて
        - オンボーディング補正（最初の3ヶ月は利用率立ち上がり、問合せ多め）
      利用率 = base + μ × (age/12) + noise
      問合せレート = δ × ライセンス係数 × オンボーディング補正
      エスカレ率は満足度・μと連動
      ストレス = -μ + エスカレ件数の影響 + 満足度低下の影響
      累積ストレス > 閾値 → 解約
    """
    cid = company["company_id"]
    contract_start = company["contract_start"]
    plan = company["plan"]
    mu = company["mu"]
    delta = company["delta"]
    licenses = PLAN_INFO[plan]["licenses"]
    mrr = PLAN_INFO[plan]["mrr"]

    usage_rows = []
    inquiry_rows = []
    cumulative_stress = 0.0
    cancelled_date = None

    # 観察期間の各月をループ（古い→新しい）
    months_list = [month_offset(TODAY, OBSERVATION_MONTHS - 1 - i)
                   for i in range(OBSERVATION_MONTHS)]

    for ym in months_list:
        month_first = month_to_date(ym)
        # 契約開始前の月はスキップ
        if month_first < contract_start.replace(day=1):
            continue
        # 既に解約済みならスキップ
        if cancelled_date is not None:
            continue

        # 契約年齢（月）
        age_months = months_between(contract_start, month_first)
        age_months = max(0, age_months)

        # ----- オンボーディング補正 -----
        if age_months < 3:
            onboard_util = 0.35 + 0.15 * age_months   # 0.35 → 0.65
            onboard_inq_mult = 2.0 - 0.3 * age_months  # 2.0 → 1.4 → 1.1
        else:
            onboard_util = 0.70
            onboard_inq_mult = 1.0

        # ----- 利用率 -----
        # μ が負なら時間とともに低下する形
        # age を年単位に変換して μ を効かせる
        years_in = age_months / 12
        base_util = onboard_util + mu * years_in * 0.4
        noise = random.gauss(0, 0.04)
        utilization = clip(base_util + noise, 0.05, 1.0)

        active_users = int(licenses * utilization)
        utilization = round(active_users / licenses, 3)

        # ----- 問合せ件数 -----
        # δ × オンボーディング補正 × ライセンス係数（規模補正）
        size_factor = math.log10(licenses + 1)  # 1〜2.3
        # μが負だと困っているので問合せも増えやすい
        struggle_factor = 1.0 + max(0, -mu) * 0.8
        lambda_inq = delta * size_factor * onboard_inq_mult * struggle_factor
        # ポアソン分布の代わりに簡易的に
        n_inquiries = max(0, int(random.gauss(lambda_inq, lambda_inq * 0.3)))

        # ----- 各問合せを生成 -----
        # トピック分布: μが負だと「機能の使い方」「パフォーマンス低下」「解約手続き」が増える
        topic_weights = _topic_weights(mu, age_months)
        # エスカレ率: μが負、満足度低下と連動
        escalation_rate = clip(0.10 + max(0, -mu) * 0.25, 0.05, 0.6)
        # 満足度ベース
        sat_base = clip(3.8 + mu * 0.8, 1.5, 5.0)

        month_escalations = 0
        for _ in range(n_inquiries):
            inq_date = month_first + timedelta(days=random.randint(0, 27))
            if inq_date > TODAY:
                continue
            topic = random.choices(TOPICS, weights=topic_weights, k=1)[0]

            # ステータス・エスカレ
            is_escalated = random.random() < escalation_rate
            if is_escalated:
                status = "エスカレーション"
                days_to_resolve = random.randint(5, 14)
                satisfaction = None
                month_escalations += 1
            else:
                r = random.random()
                if r < 0.75:
                    status = "解決済み"
                    days_to_resolve = random.randint(1, 4)
                    satisfaction = round(clip(random.gauss(sat_base, 0.4), 1.0, 5.0), 1)
                else:
                    status = "対応中"
                    days_to_resolve = None
                    satisfaction = None

            priority = _priority(mu, is_escalated)

            inquiry_rows.append({
                "company_id": cid,
                "date": inq_date.isoformat(),
                "description": _description(topic),
                "topic_ai": topic,
                "priority": priority,
                "status": status,
                "escalated": 1 if is_escalated else 0,
                "satisfaction_score": satisfaction,
                "days_to_resolve": days_to_resolve,
            })

        # ----- ストレス累積 -----
        # μが負なら毎月加算、エスカレが多いほど加算、利用率が低いほど加算
        monthly_stress = (
            max(0, -mu) * 1.5
            + month_escalations * 0.4
            + max(0, 0.5 - utilization) * 1.0
        )
        cumulative_stress += monthly_stress

        # ----- usage 行 -----
        usage_rows.append({
            "company_id": cid,
            "year_month": ym,
            "active_users": active_users,
            "licenses": licenses,
            "utilization_rate": utilization,
            "mrr": mrr,
            "plan": plan,
            "cancelled_flag": 0,
        })

        # ----- 解約判定 -----
        if cumulative_stress > STRESS_THRESHOLD:
            # その月の末で解約
            cancelled_date = month_first + timedelta(days=27)
            # 翌月以降の usage は cancelled_flag=1 で埋める
            cancel_idx = months_list.index(ym)
            for ym_after in months_list[cancel_idx + 1:]:
                usage_rows.append({
                    "company_id": cid,
                    "year_month": ym_after,
                    "active_users": 0,
                    "licenses": licenses,
                    "utilization_rate": 0.0,
                    "mrr": 0,
                    "plan": plan,
                    "cancelled_flag": 1,
                })
            break

    return usage_rows, inquiry_rows, cancelled_date, cumulative_stress


def _topic_weights(mu, age_months):
    """μ と契約年齢からトピック分布の重みを決める"""
    # ベース重み: [ログイン, 機能, エクスポ, API, 請求, 権限, パフォ, 解約]
    base = [1.0, 3.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.1]
    if age_months < 3:
        # オンボーディング期は「機能の使い方」「権限設定」が多い
        base[1] *= 2.0
        base[5] *= 2.0
    if mu < -0.3:
        # 困っている：機能・パフォーマンス・解約
        base[1] *= 1.5
        base[6] *= 2.0
        base[7] *= 5.0
    return base


def _priority(mu, is_escalated):
    if is_escalated:
        return random.choices(["高", "中"], weights=[3, 1])[0]
    if mu < -0.3:
        return random.choices(["高", "中", "低"], weights=[2, 4, 2])[0]
    return random.choices(["高", "中", "低"], weights=[1, 4, 3])[0]


def _description(topic):
    samples = {
        "ログインできない":     "ログイン画面でエラーが出てログインできません。",
        "機能の使い方":         "新しい機能の使い方がよくわかりません。",
        "データエクスポート":   "CSVエクスポートで一部のデータが欠けています。",
        "API連携":              "API認証がうまくいきません。",
        "請求・支払い":         "今月の請求額について確認したいです。",
        "権限設定":             "ユーザーの権限設定方法を教えてください。",
        "パフォーマンス低下":   "レポート画面の表示が非常に遅くなっています。",
        "解約手続き":           "解約手続きについて教えてください。",
    }
    return samples.get(topic, "問い合わせ内容")


# ========== service_changes ==========
SERVICE_CHANGES = [
    {"change_id": "SC001", "months_ago": 18, "category": "UIリニューアル",     "description": "ダッシュボードUIを全面刷新"},
    {"change_id": "SC002", "months_ago": 14, "category": "API仕様変更",       "description": "認証方式をOAuth2.0に変更"},
    {"change_id": "SC003", "months_ago":  8, "category": "機能追加",           "description": "データエクスポートCSV形式を変更"},
    {"change_id": "SC004", "months_ago":  6, "category": "パフォーマンス改善", "description": "レポート生成速度を改善"},
    {"change_id": "SC005", "months_ago":  5, "category": "権限設定変更",       "description": "ロール権限の細分化"},
    {"change_id": "SC006", "months_ago":  2, "category": "料金体系変更",       "description": "Starterプランの上限変更"},
]


def generate_service_changes():
    return [{
        "change_id": sc["change_id"],
        "date": (TODAY - timedelta(days=sc["months_ago"] * 30)).isoformat(),
        "category": sc["category"],
        "description": sc["description"],
    } for sc in SERVICE_CHANGES]


# ========== DB 書き込み ==========
def write_to_sqlite(contracts, usage, inquiries, service_changes, db_path=None):
    target = Path(db_path) if db_path else DB_PATH
    if target.exists():
        target.unlink()
    conn = sqlite3.connect(target)
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE contracts (
            company_id     TEXT PRIMARY KEY,
            company_name   TEXT,
            billing_type   TEXT,
            plan           TEXT,
            contract_start DATE,
            renewal_date   DATE,
            cs_owner       TEXT,
            mrr            INTEGER,
            cancelled_date DATE,
            mu             REAL,
            delta          REAL
        )
    """)
    cur.executemany("""
        INSERT INTO contracts VALUES (
            :company_id, :company_name, :billing_type, :plan,
            :contract_start, :renewal_date, :cs_owner, :mrr,
            :cancelled_date, :mu, :delta
        )
    """, contracts)

    cur.execute("""
        CREATE TABLE usage (
            company_id        TEXT,
            year_month        TEXT,
            active_users      INTEGER,
            licenses          INTEGER,
            utilization_rate  REAL,
            mrr               INTEGER,
            plan              TEXT,
            cancelled_flag    INTEGER,
            PRIMARY KEY (company_id, year_month)
        )
    """)
    cur.executemany("""
        INSERT INTO usage VALUES (
            :company_id, :year_month, :active_users, :licenses,
            :utilization_rate, :mrr, :plan, :cancelled_flag
        )
    """, usage)

    # inquiry_id を後付け
    inquiry_rows_with_id = []
    for i, inq in enumerate(inquiries, start=1):
        inq2 = dict(inq)
        inq2["inquiry_id"] = f"I{i:05d}"
        inquiry_rows_with_id.append(inq2)

    cur.execute("""
        CREATE TABLE inquiries (
            inquiry_id          TEXT PRIMARY KEY,
            company_id          TEXT,
            date                DATE,
            description         TEXT,
            topic_ai            TEXT,
            priority            TEXT,
            status              TEXT,
            escalated           INTEGER,
            satisfaction_score  REAL,
            days_to_resolve     INTEGER
        )
    """)
    cur.executemany("""
        INSERT INTO inquiries VALUES (
            :inquiry_id, :company_id, :date, :description, :topic_ai,
            :priority, :status, :escalated, :satisfaction_score, :days_to_resolve
        )
    """, inquiry_rows_with_id)

    cur.execute("""
        CREATE TABLE service_changes (
            change_id    TEXT PRIMARY KEY,
            date         DATE,
            category     TEXT,
            description  TEXT
        )
    """)
    cur.executemany("""
        INSERT INTO service_changes VALUES (
            :change_id, :date, :category, :description
        )
    """, service_changes)

    # === 分析用ビュー（mu/delta を物理的に隔離）===
    # 分析クエリは必ず contracts_analysis を使う。
    # contracts テーブルは評価スクリプトでのみ参照する。
    cur.execute("""
        CREATE VIEW contracts_analysis AS
        SELECT company_id, company_name, billing_type, plan,
               contract_start, renewal_date, cs_owner, mrr, cancelled_date
        FROM contracts
    """)

    # === スコアリング結果テーブル ===
    # usage.risk_score への書き戻しはやめて、結果は別テーブルに append する。
    # 同じ対象月を再スコアリングしても入力データが汚染されない。
    cur.execute("""
        CREATE TABLE scoring_results (
            run_id          TEXT,
            scored_at       TIMESTAMP,
            target_month    TEXT,
            company_id      TEXT,
            risk_level      TEXT,
            hypothesis_hits TEXT,
            rationale       TEXT,
            PRIMARY KEY (run_id, company_id)
        )
    """)

    # === findings テーブル ===
    # 「比較された発見」を永続化する。使うほど賢くなる仕組みの中核。
    # rule_hash で重複検出、support_count で再現性を計測。
    cur.execute("""
        CREATE TABLE findings (
            finding_id      TEXT PRIMARY KEY,
            first_seen      TIMESTAMP,
            last_seen       TIMESTAMP,
            support_count   INTEGER DEFAULT 1,
            type            TEXT,
            metric_type     TEXT,
            description     TEXT,
            rule            TEXT,
            rule_hash       TEXT UNIQUE,
            value_history   TEXT
        )
    """)
    cur.execute("CREATE INDEX idx_findings_metric ON findings(metric_type)")
    cur.execute("CREATE INDEX idx_findings_support ON findings(support_count DESC)")

    conn.commit()
    conn.close()


# ========== 共通生成ロジック ==========
def generate(seed: int = SEED, db_path=None, n_companies: int = N_COMPANIES) -> Path:
    """データを生成して SQLite に書き込む。

    Args:
        seed: 乱数シード
        db_path: 出力先パス（None なら data/cs_poc.db）
        n_companies: 生成企業数

    Returns:
        生成した DB のパス
    """
    random.seed(seed)
    target = Path(db_path) if db_path else DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)

    companies = generate_company_params(n_companies)

    all_usage = []
    all_inquiries = []
    contracts_rows = []

    for c in companies:
        usage_rows, inquiry_rows, cancelled_date, final_stress = simulate_company(c)
        all_usage.extend(usage_rows)
        all_inquiries.extend(inquiry_rows)

        contracts_rows.append({
            "company_id": c["company_id"],
            "company_name": c["company_name"],
            "billing_type": c["billing_type"],
            "plan": c["plan"],
            "contract_start": c["contract_start"].isoformat(),
            "renewal_date": c["renewal_date"].isoformat(),
            "cs_owner": c["cs_owner"],
            "mrr": PLAN_INFO[c["plan"]]["mrr"],
            "cancelled_date": cancelled_date.isoformat() if cancelled_date else None,
            "mu": round(c["mu"], 3),
            "delta": round(c["delta"], 3),
        })

    service_changes = generate_service_changes()
    write_to_sqlite(contracts_rows, all_usage, all_inquiries, service_changes, db_path=target)

    cancelled = [c for c in contracts_rows if c["cancelled_date"]]
    print(f"✓ contracts:        {len(contracts_rows)} 行")
    print(f"✓ usage:            {len(all_usage)} 行")
    print(f"✓ inquiries:        {len(all_inquiries)} 行")
    print(f"✓ service_changes:  {len(service_changes)} 行")
    print(f"解約済み: {len(cancelled)}社 / {n_companies}社")
    print(f"出力: {target}")
    return target


# ========== メイン ==========
def main():
    print(f"=== seed_v2.py: 生成モデルベース ===")
    print(f"基準日: {TODAY}")
    print(f"企業数: {N_COMPANIES}社")
    print(f"観察期間: {OBSERVATION_MONTHS}ヶ月")
    print(f"契約開始: 過去3年以内")
    print(f"解約閾値（累積ストレス）: {STRESS_THRESHOLD}")
    print()
    generate(seed=SEED, db_path=DB_PATH)


if __name__ == "__main__":
    main()
