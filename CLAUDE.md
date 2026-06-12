# CS分析エージェント

## プロジェクトの目的

カスタマーサポートマネージャーが**収益最大化のためのアクション**を洗い出すための分析エージェント。

- ユーザー: CSマネージャー
- 解決したい問題: 解約リスクの早期検知と対処
- 使い方: Claude Code に自然言語で依頼する

## アーキテクチャ

| Layer | 役割 | 実装方針 | 対象ファイル |
|:---|:---|:---|:---|
| データ層 | データを取得する | データ取得コード(`.py`)の実行 | `data/snapshot.py` |
| 集計層 | 仕組みが事実を出す | 経営俯瞰レポート + 個社カテゴリ評価 | `data/metrics.py` |
| 検証層 | シグナルの予測力を測る | 仮説×過去解約のクロス集計（該当企業・重なり件数）| `skills/score-churn-risk/SKILL.md` Step 5 |
| 分析・判定層 | Claudeが推論で alert と risk_level を判定 | 集計→検証→分析判定 の順序 | `skills/score-churn-risk/SKILL.md` Step 6 |
| 出力層 | レポート整形 | Markdown 出力 + scoring_results に永続化 | `reports/`・`data/findings.py` |

UI なし。FastAPI なし。CLI のみ。

### 実運用メモ: データソース変更時の修正範囲

| 変更内容 | 修正層 | 修正箇所 |
|:---|:---|:---|
| 取得方法の変更（file → MCP など） | データ層 | `data/snapshot.py` |
| スキーマ・カラム変更 | データ層 + 集計層 | `data/snapshot.py`・`data/metrics.py` |

## ディレクトリ構成

```
.
├── CLAUDE.md           ← このファイル（プロジェクト全体）
├── TODO.md             ← 開発タスク管理
├── .claude/
│   └── skills/
│       ├── score-churn-risk/
│       │   └── SKILL.md
│       ├── test-data/
│       │   └── SKILL.md   ← /test-data seed=N でテスト DB 生成
│       └── eval/
│           └── SKILL.md   ← /eval でスコアリング評価
├── data/
│   ├── cs_poc.db       ← SQLite（本番）
│   ├── seed_v2.py      ← Synthetic データ生成（generate() 関数を公開）
│   ├── snapshot.py     ← load_snapshot()
│   ├── metrics.py      ← 標準メトリクス
│   ├── findings.py     ← 発見の永続化
│   ├── vocab.py        ← Enum 中央管理
│   └── export_csv.py
├── test/
│   └── test-{timestamp}-seed{N}.db  ← テスト用 DB（/test-data で生成）
├── reports/
│   ├── score-{YYYY-MM}.md           ← 本番レポート
│   ├── score-{YYYY-MM}.json         ← 本番 JSON サイドカー
│   ├── score-{YYYY-MM}-test-{stem}.md   ← test モードレポート
│   └── eval-{run_id}.json           ← /eval の出力
└── eval/
    └── evaluate.py     ← 答え合わせ用（mu/delta を参照する・JSON 出力対応）
```

## データ構造

### contracts（企業マスタ・物理テーブル）
分析クエリは**直接使わない**。`contracts_analysis` ビュー経由で読む。
| カラム | 型 | 説明 |
|--------|-----|------|
| company_id | str | 主キー |
| company_name | str | 企業名 |
| billing_type | str | monthly / annual |
| plan | str | Starter / Pro / Enterprise |
| contract_start | date | 契約開始日 |
| renewal_date | date | 次回更新日 |
| cs_owner | str | CS担当者 |
| mrr | int | 月次収益（円） |
| cancelled_date | date | 解約日（NULL = 継続中） |
| **mu** | float | **評価用パラメータ。分析クエリから物理的に隔離されている** |
| **delta** | float | **評価用パラメータ。分析クエリから物理的に隔離されている** |

### contracts_analysis（分析用ビュー）
`contracts` から mu/delta を除いたもの。分析クエリは必ずこちらを使う。
`load_snapshot()` 内部でこのビュー経由でデータ取得している。

### usage（月次利用率履歴）
| カラム | 型 | 説明 |
|--------|-----|------|
| company_id | str | contracts と結合 |
| year_month | str | YYYY-MM |
| active_users | int | 当月アクティブユーザー数 |
| licenses | int | 契約ライセンス数 |
| utilization_rate | float | active_users / licenses |
| mrr | int | その月の収益 |
| plan | str | その月のプラン |
| cancelled_flag | int | その月時点で解約済みか（0/1） |

### inquiries（問い合わせ履歴）
| カラム | 型 | 説明 |
|--------|-----|------|
| inquiry_id | str | 主キー |
| company_id | str | contracts と結合 |
| date | date | 問い合わせ日 |
| description | str | 本文 |
| topic_ai | str | トピック8カテゴリ（下記参照） |
| priority | str | 高 / 中 / 低 |
| status | str | 解決済み / 対応中 / エスカレーション |
| escalated | int | 0 / 1 |
| satisfaction_score | float | 1〜5（解決済みのみ） |
| days_to_resolve | int | 解決までの日数 |

### service_changes（サービス変更ログ）
| カラム | 説明 |
|--------|------|
| change_id | 主キー |
| date | 変更日 |
| category | カテゴリ |
| description | 変更内容 |

### scoring_results（スコアリング結果・append-only）
| カラム | 説明 |
|--------|------|
| run_id | 実行ID（uuid8桁） |
| scored_at | 実行時刻 |
| target_month | 対象月（YYYY-MM） |
| company_id | 企業ID |
| risk_level | high / mid / low |
| hypothesis_hits | 該当した仮説（JSON配列） |
| rationale | 判定理由（自由文、Claudeの推論を残す） |

主キー: `(run_id, company_id)`。
同じ対象月を何度スコアリングしても上書きしない。

**数値スコアは持たない**。Claudeの推論で high/mid/low を直接判定する。

### findings（発見の永続化・使うほど賢くなる仕組みの中核）
分析中に得られた「比較された発見」を保存する。
**finding は必ず比較から生まれる**（前月比・全体平均比・閾値との比較など）。

| カラム | 説明 |
|--------|------|
| finding_id | 主キー（f_xxxxxxxx）|
| first_seen | 初回発見日時 |
| last_seen | 最終発見日時 |
| support_count | 異なる月で再現された回数（1から増える）|
| type | 分析タイプ（変化/傾向/比率）|
| metric_type | 対象指標（vocab.MetricTypeのenum）|
| description | 自然言語の発見内容 |
| rule | JSON: { duration, target, over, metric } |
| rule_hash | rule正規化後のSHA256（重複検出用、UNIQUE）|
| value_history | JSON配列: 各発見時の値（直近12件）|

**rule の構造**
```json
{
  "duration": { "from": "2026-03", "to": "2026-04" },
  "target":   { "c_id": "C001" },
  "over":     "MoM",
  "metric":   "utilization_rate"
}
```

**カウント規則**
- 同じrule_hashで同じ月の再発見 → support_count据え置き、last_seenとvalue_historyのみ更新
- 同じrule_hashで異なる月の再発見 → support_count += 1
- 異なるrule_hash → 新規INSERT、support_count = 1

これにより：
- 1回しか出ないノイズは support_count=1 のまま沈む
- 何度も再現される本物のシグナルが上位に浮上
- 検索時は support_count >= 2 でフィルタすれば信頼度の高い発見だけが得られる

## 用語定義

### トピック8カテゴリ（topic_ai）
1. ログインできない
2. 機能の使い方
3. データエクスポート
4. API連携
5. 請求・支払い
6. 権限設定
7. パフォーマンス低下
8. 解約手続き

集計時は **この8カテゴリ以外を作らない**。Synthetic 生成側もこれ以外を出さない。

### active_users の定義
当月中に1回以上ログインしたユーザー数（仕様上の定義）。

### 「直近」と「前期」の標準
| 用語 | 定義 |
|------|------|
| 直近3ヶ月 | 対象月から遡って3ヶ月（対象月を含む） |
| 前期 | 直近3ヶ月のさらに直前3ヶ月 |
| 直近6ヶ月 | 対象月から遡って6ヶ月（トレンド傾きの算出窓） |

### トレンド傾きの算出方法
直近6ヶ月の `utilization_rate` を月次データとして線形回帰し、その傾きを使う。
単位: 利用率変化 / 月。例: -0.05 は「月あたり利用率が5%ポイント低下」。

実装は `data/metrics.utilization_trend_slope()` に集約。
**分析側で自前で傾きを計算しない**。

## 標準DB接続とスナップショット取得

### DB接続
```python
import sqlite3
conn = sqlite3.connect('data/cs_poc.db')
```

### スナップショット取得（必ず経由する）
```python
from data.snapshot import load_snapshot

snapshot = load_snapshot('2026-04', conn)
df_contracts = snapshot['contracts']        # mu/delta なし
df_usage = snapshot['usage']                # year_month <= '2026-04'
df_inquiries = snapshot['inquiries']        # date <= '2026-04-30'
df_service_changes = snapshot['service_changes']
```

`load_snapshot()` は対象月より未来のデータを物理的に返さない。
`contracts.cancelled_date` も対象月以降の解約は NULL に正規化される。

### 標準メトリクス計算
```python
from data.metrics import compute_all_metrics

metrics = compute_all_metrics(snapshot, '2026-04')
# DataFrame[company_id, recent_utilization, utilization_slope,
#           recent_inquiry_count, inquiry_growth_ratio,
#           escalation_rate, recent_satisfaction,
#           contract_age_months, days_to_renewal]
```

個別メトリクスのみも呼べる:
- `recent_utilization(df_usage, target_month, months=3)`
- `utilization_trend_slope(df_usage, target_month, months=6)`
- `recent_inquiry_count(df_inquiries, target_month, months=3)`
- `inquiry_growth_ratio(df_inquiries, target_month, months=3)`
- `recent_escalation_rate(df_inquiries, target_month, months=3)`
- `recent_satisfaction(df_inquiries, target_month, months=3)`

### findings の保存と参照
```python
from data.findings import save_finding, list_findings, find_by_rule
from data.vocab import FindingType, MetricType, OverType

# 発見を保存（既存なら support_count を自動更新）
save_finding(
    conn,
    type=FindingType.CHANGE,
    metric_type=MetricType.UTILIZATION_RATE,
    description="C001の利用率がMoMで-15ptポイント低下",
    rule={
        "duration": {"from": "2026-03", "to": "2026-04"},
        "target": {"c_id": "C001"},
        "over": OverType.MOM,
        "metric": MetricType.UTILIZATION_RATE,
    },
    value={"prev": 0.55, "curr": 0.40, "diff": -0.15},
    run_id=run_id,
    target_month="2026-04",
)

# 過去の信頼できる発見を検索（support_count >= 2 のみ）
past = list_findings(conn, min_support=2, company_id="C001")
```

**vocab.py を必ず使う**こと。`metric_type="util"` のような独自文字列を作るとfindings検索が壊れる。

## 出力規約

- 出力先: `reports/` ディレクトリ
- 形式: Markdown（`.md`）＋ JSONサイドカー（`.json`）
- ファイル名: SKILLごとに規約（例: `score-{YYYY-MM}.md`）
- ターミナルにもサマリーを表示
- スタンドアロンで読める内容にすること

### Markdownの最低限のセクション構成
```markdown
# {タイトル}: {対象月}

## サマリー
（数値の総覧）

## 集計レベルの所見
（全体傾向）

## 個別企業の結果
（テーブル＋必要なら個社別の所見）

## 不確実な点 / 注記

## メソドロジー
（採用した仮説・閾値・依拠したヘルパー関数）
```

### JSONサイドカー
後続SKILLや評価スクリプトから機械可読に参照するための副産物。
スキーマは各SKILLが定義する。

## 分析哲学（全SKILL共通の原則）

### 1. スナップショット原則
分析の対象月より**未来のデータを絶対に使わない**。
過去の意思決定を再現できる状態を保つ。
→ 構造的に `load_snapshot()` で防いでいる。自前で SQL を書く前にこのヘルパーを使うこと。

### 2. 評価用パラメータ（mu, delta）非使用
`contracts.mu` / `contracts.delta` は Synthetic データの正解パラメータ。
分析クエリは `contracts_analysis` ビュー経由で取得するので物理的に見えない。
**自前で `SELECT * FROM contracts` を書かない**。書くとリークする。

### 3. 相関と因果の区別
「A が増えた」と「A が原因で B が起きた」は別物。
データから言えるのは相関まで。因果は必ず「不確実」と注記する。

### 4. service_changes と必ず照合
シグナルの変化点を見つけたら、必ず `service_changes` テーブルの日付と照合する。
時期が重なるだけで「原因」と断定しない。

### 5. 不確実性の明示
| 状況 | 表現 |
|------|------|
| サンプル n < 5 | 「サンプル数不足のため保留」 |
| 因果が不明 | 「相関あり（因果は不確実）」 |
| 時期が重なるが他要因あり | 「単独要因とは断定できない」 |

### 6. 集計レベルと個別レベルの両方を出す
- 集計レベル: 全体傾向（月次vs年次・担当者別・プラン別など）
- 個別レベル: 各企業のスコア・原因
両方を提示することで意思決定の解像度が上がる。
過去事例で「個別企業の閾値だけ見て構造的洞察を逃す」失敗があった。

### 7. メトリクスは標準実装を使う
利用率・トレンド・問合せ件数などは `data/metrics.py` に集約。
SKILL 側で自前計算しない。流派が分裂するのを防ぐ。

## サブエージェントによる並列検証

仮説検証など互いに独立したタスクは Agent tool で並列起動する。
直列でも動くが、設計の意図（並列化・役割分離）が活きない。

### 並列を使う典型ケース
1. **複数仮説の独立検証**
   - 仮説A/B/C をそれぞれ別エージェントが検証
   - 各エージェントへの入力: 仮説テキスト・対象月・閾値候補
2. **個社別の深掘り**
   - 高リスク上位N社それぞれを別エージェントが時系列分析
   - 各エージェントへの入力: 企業ID・対象月
3. **複数粒度の集計**
   - billing_type別・plan別・担当者別を同時集計

### 並列を使わないケース
- 各ステップが前ステップの結果に依存している（仮説生成は EDA の結果が必要）
- データ取得が同じなのに分割する意味がない
- 単発のシンプルなクエリ

## モデル使い分けの方針

タスクの性質ごとに**推論モデル**と**高速モデル**を使い分ける。
全部を推論モデルで処理するのはコスト・速度の無駄、
全部を高速モデルで処理すると深い洞察が出ない。

### 推論モデルを使う場面（Opus 系）
- **新しいパターンの発見**（仮説生成・集計データからの洞察抽出）
- **統合判断**（複数の検証結果からルールを構築）
- **因果推論・反証検討**（個社別深掘り、「実は問題ない」可能性の検討）

### 高速モデルを使う場面（Haiku 系）
- **既知のルール適用**（仮説の閾値で企業を分類）
- **集計・統計計算**（EDA、件数集計）
- **機械的な整形**（レポート出力、テーブル生成）
- **並列度を上げたい処理**（個別仮説検証・個別企業のメトリクス取得）

### 実装パターン
- **メインスレッド**: 設計判断・統合・推論が必要 → 推論モデル
- **Agent tool 並列起動**: 独立した処理を並列 → 高速モデルで多並列
- **Agent tool 深掘り起動**: 深い因果推論が必要な個社分析 → 推論モデル

各 SKILL の各 Step に「推奨モデル」を明示すること。
モデルが指定されていない処理は推論モデル前提とみなす。

## 評価フロー

`mu` / `delta` は本番では存在しない評価用パラメータ。
分析の精度を測るには `eval/evaluate.py` を使う:

- 入力: `scoring_results` の特定 `run_id` と `contracts` の `mu/delta`
- 出力: 高リスク命中率・見逃し率・誤検出率
- 用途: SKILL の改善前後の比較、複数モデルの比較

**評価スクリプトは `eval/` 配下に閉じ込め**、SKILL からは参照しない。

## 利用可能なSKILL

| 名前 | 起動キーワード | 機能 |
|------|---------------|------|
| score-churn-risk | 「解約リスクをスコアリング」 | 対象月時点で全社のリスクスコアを算出 |

## 起動コマンド

```bash
python data/seed_v2.py       # データ生成
python data/snapshot.py      # スナップショットセルフチェック
python data/metrics.py       # メトリクスセルフチェック
```
