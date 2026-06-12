---
name: score-churn-risk
description: 「対象月の解約リスクをスコアリングして」「リスクスコアを出して」と言われたときに発動する。指定月時点のスナップショットで全社の解約リスクを推論で評価し、high/mid/lowの3段階に分類する。仮説生成・並列検証で根拠を集め、Claudeの推論で最終判定する。高リスク上位3社の原因分析まで行い Markdown レポートと JSON サイドカーを生成する。
---

# 解約リスクスコアリング

データ構造・分析哲学・標準ヘルパー・モデル使い分け方針は `CLAUDE.md` を参照。
**このSKILLは CLAUDE.md の原則を全て遵守する。**

## 設計思想

**数値スコアは持たない**。
仮説検証で precision/recall を機械的に計算して重み付き合算する設計は廃止した。
理由:
- 解約サンプル数が少なく統計指標としては弱い
- 「verdict=支持」の閾値判定が恣意的になりノイズを生む
- 過去事例で precision 0.26 の仮説が採用されて誤検出を量産した

代わりに**Claudeが推論で high/mid/low を直接判定**する。
仮説検証は「該当企業と過去解約との重なり」を素材として出すまでで、
**採否はStep 6の統合判断で文脈を踏まえてClaudeが決める**。

## 入力の解釈

- 「2026年4月の…」のような明示指定 → その月を対象月とする
- 月指定なし → `snapshot.latest_month(conn)` の戻り値を使う
- 形式: `YYYY-MM`

### test モード
`test` を引数に指定した場合（例: `/score-churn-risk test`）:
- `test/` フォルダ内で最も新しい `.db` ファイルを自動で使用する
- レポートは `reports/score-{YYYY-MM}-test-{db_stem}.md` / `.json` に出力
- `data/cs_poc.db` の `scoring_results` は**変化しない**

```python
from pathlib import Path
import sqlite3

def get_conn(test_mode: bool = False):
    if test_mode:
        dbs = sorted(Path("test").glob("test-*.db"))
        if not dbs:
            raise FileNotFoundError("test/ に DB がありません。先に /test-data を実行してください。")
        db_path = dbs[-1]  # タイムスタンプ順で最新
        print(f"[test mode] 使用DB: {db_path}")
    else:
        db_path = Path("data/cs_poc.db")
    return sqlite3.connect(str(db_path)), db_path
```

test モード時のレポートファイル名サフィックス: `-test-{db_path.stem}`（例: `score-2026-05-test-test-20260612-120000-seed99.md`）

## 出力

- ターミナル: 結果サマリー（high/mid/low の社数と MRR、高リスク上位3社の所見）
- Markdownファイル: `reports/score-{YYYY-MM}.md`（test モード時は `-test-{db_stem}` サフィックス付き）
- JSONサイドカー: `reports/score-{YYYY-MM}.json`（同上）
- DBへの append: `scoring_results` テーブル（同じ `run_id` で全社1行ずつ）

### JSONサイドカーのスキーマ
```json
{
  "run_id": "abc12345",
  "scored_at": "2026-05-27T10:00:00",
  "target_month": "2026-04",
  "hypotheses": [
    {
      "id": "A",
      "text": "利用率トレンドが負の企業は解約リスクが高い",
      "level": "個別" | "集計",
      "validation": {
        "matched_companies": 12,
        "matched_churned": 5,
        "note": "過去解約29社のうち5社が該当"
      },
      "adopted": true,
      "weight_in_judgment": "重視" | "参考" | "棄却"
    }
  ],
  "scores": [
    {
      "company_id": "C004",
      "risk_level": "high",
      "hypothesis_hits": ["A", "B"],
      "rationale": "Enterprise/monthlyで更新6日後。利用率は上昇中だが未解決エスカレ2件があり更新リスク大",
      "mrr": 400000
    }
  ],
  "aggregate_insights": [
    {"finding": "monthly契約は annual の 1.8倍の解約率", "evidence": {}}
  ]
}
```

## 実行手順

各 Step に「推奨モデル」を明示している。
CLAUDE.md「モデル使い分けの方針」に従い、適切に使い分けること。

### Step 1: スナップショット取得とメトリクス計算

**推奨モデル**: 高速モデル（コード実行のみ）

```python
from data.snapshot import load_snapshot, latest_month
from data.metrics import compute_all_metrics

# test モード判定（引数に "test" が含まれるか）
test_mode = "test" in args_text  # スキル起動時の引数文字列
conn, db_path = get_conn(test_mode)  # 上記の get_conn() を使う

target_month = "2026-04"  # ユーザー指定 or latest_month(conn)
snap = load_snapshot(target_month, conn)
metrics = compute_all_metrics(snap, target_month)

# test モード時のレポートファイル名サフィックス
report_suffix = f"-test-{db_path.stem}" if test_mode else ""
```

`load_snapshot()` を必ず使うこと。自前で SQL を書くと mu/delta リークやスナップショット原則違反のリスクがある。

### Step 2: 過去findingsの参照

**推奨モデル**: 高速モデル

```python
from data.findings import list_findings, stats

# 信頼度の高い過去発見（複数月で再現されたもの）
verified_findings = list_findings(conn, min_support=2, limit=20)
# 全体の統計
finding_stats = stats(conn)
```

過去に複数月で再現された発見は信頼度が高い。Step 4 の仮説生成のヒントにする。
**ただし鵜呑みにせず、今回のEDAで再検証する**こと。

### Step 3: EDA — 解約済み vs 継続中の特徴比較

**推奨モデル**: 高速モデル（集計・分布比較のみ）

`snap['contracts']` の `cancelled_date` が NULL でないものが解約済み、NULL が継続中。
`metrics` DataFrame と結合して両グループの分布を比較する。

**個別レベル指標**（metrics に既に揃っている）
- recent_utilization
- utilization_slope
- recent_inquiry_count, inquiry_growth_ratio
- escalation_rate
- recent_satisfaction
- contract_age_months, days_to_renewal

**集計レベル指標**（追加で集計する）
- billing_type 別の解約率
- plan 別の解約率
- 担当CS別のリスク集中度
- トピック別の解約相関（特定トピックが解約企業に集中していないか）

両グループで分布を比較し、差が大きい指標を Step 4 の仮説候補にする。
**数値サマリを Step 4 への入力として残す**こと。

### Step 4: 仮説生成（2層構造で3つ）

**推奨モデル**: **推論モデル**（メインスレッドで実行）

理由: EDA の数値サマリと過去findingsから「何が解約のシグナルか」を**発見**する推論が必要。

**重要**: 集計レベル仮説を必ず1つ以上含めること。
個別企業の閾値だけ見て構造的洞察を逃す失敗を防ぐ。

**仮説の構成**
- 集計レベル仮説 1つ以上
  - 例: 「monthly契約は annual の N倍解約率が高い」
- 個別レベル仮説 1〜2つ
  - 例: 「utilization_slope が -0.05/月 以下の企業は解約リスク」

**過去の見逃しを踏まえた注意**:
個別仮説で AND 条件を多用すると、シグナルが部分的にしか出ていない企業
（例: μが負の方向に進んでいるが現在地はまだ普通な企業）を見逃す。
**OR や単独条件の仮説も検討**すること。

各仮説に**EDA上の根拠**と、可能なら過去findings(verified)との関連を必ず添える。

### Step 5: 並列検証（Agent tool × 3）

**推奨モデル**: **高速モデル × 3並列**（Agent tool で起動）

理由: 仮説に該当する企業を抽出して過去解約との重なりを示すだけの作業。
推論より速度・並列度が効く。

**重要**:
- 各検証エージェントは**素材（該当企業数・過去解約との重なり等）を出すまで**
- precision/recall の閾値で「採用 / 棄却」を判定しない
- 採否は Step 6 の統合判断で文脈を見てClaudeが決める

**各検証エージェントへの指示テンプレート**
```
仮説: {仮説テキスト}
対象月: {YYYY-MM}（これ以降のデータは使わない）

ヘルパー:
  from data.snapshot import load_snapshot
  from data.metrics import compute_all_metrics
  snap = load_snapshot('{YYYY-MM}', conn)
  metrics = compute_all_metrics(snap, '{YYYY-MM}')

タスク:
1. 仮説の条件を機械的に評価し、該当する企業を全部抽出
2. 該当企業のうち、過去24ヶ月で解約済みになった企業を確認
3. 該当企業の特徴を整理（plan/billing分布、平均値など）

出力 (JSON):
{
  "hypothesis_id": "A",
  "matched_companies": ["C001", "C004", ...],
  "matched_churned": ["C006", "C010"],
  "matched_active": ["C001", "C004", ...],
  "notes": "該当12社中5社が過去解約。残り7社は継続中。
            該当企業の平均utilization=0.45で全体平均より低い。",
  "edge_cases": ["契約開始直後の企業も含まれる"]
}
```

数値は出すが「支持/棄却」のverdictは出さないこと。

### Step 6: リスク評価（推論モデル・統合判断）

**推奨モデル**: **推論モデル**（メインスレッドで実行）

理由: 3つの検証結果を見て、各仮説の信頼度・補完性を読み取り、
全継続中企業を high/mid/low に分類する。これは推論の本領。

**判断の進め方**

1. **仮説の採用判断**:
   - 「該当企業の何割が過去解約しているか」を見る
   - 全体ベースレート（全企業の解約率）と比較する
   - ベースレートを超えない仮説は「棄却」
   - ベースレートを大きく超える仮説は「重視」
   - 微妙なものは「参考」（hits には入れるが判定の主因にしない）

2. **各企業の判定**:
   - 全継続中企業を1社ずつ見る
   - 該当した仮説を hits に列挙
   - **hits の数や種類だけで機械的に決めない**
   - 文脈（契約年齢・更新日近接・MRR規模）を踏まえて推論
   - 反証も同時に検討（オンボーディング期の可能性など）
   - 最終的に high / mid / low を判定し、rationale を1文で書く

3. **判定の目安**:
   - high: 複数の強い仮説に該当し、反証が弱い、または収益インパクト大
   - mid: 仮説に該当するが、反証もある or 単一仮説のみ
   - low: ほぼ該当なし、または該当しても反証が強い

**重要**:
- スコア値は計算しない
- 重み付き合算もしない
- **「Claudeが文脈で判断した」結果が出力になる**
- 判定の rationale は CSマネージャーが読んで納得できる1〜2文で書く

### Step 7: 高リスク上位3社の原因分析

**推奨モデル**: **推論モデル × 3並列**（Agent tool で起動）

理由: 個社別の時系列分析・因果推論・反証検討は深い推論が必要。
個別案件ごとに独立した深掘りなので並列化できる。

**重要な発見は findings として保存する**こと。
これが「使うほど賢くなる」仕組みの中核。

各エージェントは以下を出力:

1. **時系列分析**: いつから変化が起きたか、`service_changes` と照合
   - 重要な変化点を見つけたら save_finding() で永続化
2. **シグナル**: どの仮説に該当しているか、Step 6 の rationale を補強
3. **反証検討**: 「実は問題ない」可能性を最低1つ挙げる
   - オンボーディング期で利用率が低いだけの可能性
   - 季節要因の可能性
   - 統計的ノイズの可能性
4. **推奨アクション**: CSマネージャー向けの具体的な打ち手

### Step 8: 永続化と出力

**推奨モデル**: 高速モデル（整形・書き出しのみ）

**scoring_results への保存**
```python
import uuid, json
from datetime import datetime

run_id = uuid.uuid4().hex[:8]
scored_at = datetime.now().isoformat()

records = [
    (run_id, scored_at, target_month, c['company_id'],
     c['risk_level'], json.dumps(c['hits']), c['rationale'])
    for c in scored_companies
]
conn.executemany(
    "INSERT INTO scoring_results VALUES (?, ?, ?, ?, ?, ?, ?)",
    records
)
conn.commit()
```

**ターミナル表示**
- サマリー（high/mid/low の社数と MRR 合計）
- 高リスク企業の一覧（rationale 付き）
- 高リスク上位3社の所見

**Mermaid グラフの生成**（Markdown に埋め込む）

グラフ1: リスク分布（社数 + MRR）

```python
high_count = sum(1 for c in scored_active if c['risk_level'] == 'high')
mid_count  = sum(1 for c in scored_active if c['risk_level'] == 'mid')
low_count  = sum(1 for c in scored_active if c['risk_level'] == 'low')
high_mrr   = sum(c['mrr'] for c in scored_active if c['risk_level'] == 'high')
mid_mrr    = sum(c['mrr'] for c in scored_active if c['risk_level'] == 'mid')
low_mrr    = sum(c['mrr'] for c in scored_active if c['risk_level'] == 'low')

chart1 = f"""```mermaid
xychart-beta
    title "解約リスク分布 ({target_month})"
    x-axis ["high ({high_count}社)", "mid ({mid_count}社)", "low ({low_count}社)"]
    y-axis "MRR (万円)" 0 --> {int((high_mrr + mid_mrr + low_mrr) / 10000 * 1.2)}
    bar [{int(high_mrr/10000)}, {int(mid_mrr/10000)}, {int(low_mrr/10000)}]
```"""
```

グラフ2: 高リスク企業の更新日カレンダー（Gantt）

```python
high_companies = [c for c in scored_active if c['risk_level'] == 'high']
# renewal_date を snap['contracts'] から取得済みの前提
gantt_items = "\n".join(
    f"    {c['company_id']} ({c['mrr']//10000}万) :crit, {c['renewal_date']}, 1d"
    for c in sorted(high_companies, key=lambda x: x['renewal_date'])[:10]
)
chart2 = f"""```mermaid
gantt
    title 高リスク企業の更新日 ({target_month})
    dateFormat YYYY-MM-DD
    section 更新日
{gantt_items}
```"""
```

両グラフはテーブルの直前に配置する。グラフが描画されない環境でもテーブルで内容が分かるように、グラフの直後に同じ数値のテーブルを並置する。

**Markdown** (`reports/score-{YYYY-MM}{report_suffix}.md`)
CLAUDE.md の出力規約に従う。最低限のセクション構成:
- サマリー（リスク分布グラフ＋テーブル）
- 集計レベルの所見
- 検討した仮説（採用/参考/棄却 と各仮説の検証結果）
- 高リスク企業一覧（更新日カレンダーグラフ＋rationale 付きテーブル）
- 高リスク上位3社の原因分析（反証検討を必ず含める）
- 不確実な点
- メソドロジー（使ったヘルパー関数・使用モデル・新規保存したfindings・使用DB）

**JSONサイドカー** (`reports/score-{YYYY-MM}{report_suffix}.json`)
上記のスキーマに従う。test モード時は `"db_path"` フィールドを追加する。

## このSKILL固有の制約

- `load_snapshot()` と `compute_all_metrics()` を必ず使う（自前 SQL を書かない）
- Agent tool による並列検証を必ず使う（直列実行しない）
- 集計レベル仮説を必ず1つ以上含める
- **数値スコアは絶対に計算しない**（high/mid/low の3段階のみ）
- **precision/recall を判定基準にしない**（参考値としても残さない）
- 各企業に必ず rationale を1〜2文で書く
- 高リスク上位3社には必ず反証を提示する
- スコアリング結果は `scoring_results` テーブルに append する
- JSON サイドカーも必ず出力する
- **Mermaid グラフを必ず2つ以上埋め込む**（リスク分布棒グラフ＋更新日カレンダー）
- グラフの直後に同じ数値のテーブルを並置する（グラフ未描画環境への配慮）
- 各 Step の推奨モデルを尊重する
