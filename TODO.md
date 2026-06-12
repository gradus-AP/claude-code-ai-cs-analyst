# TODO

## アーキテクチャ整備

### 1. `evaluate.py` を `eval/` に移動
- **作業**: `data/evaluate.py` → `eval/evaluate.py` に移動。`CLAUDE.md` のパス記述を修正。
- **確認**: `python eval/evaluate.py` が "scoring_results にデータがありません" と出力して正常終了する（DB接続・インポートエラーなし）。

### 2. `metrics.py` セルフチェックの壊れたインポートを修正
- **作業**: `metrics.py` 末尾の `from v0.snapshot import load_snapshot` を `from data.snapshot import load_snapshot` に修正。
- **確認**: `python data/metrics.py` が最後まで正常実行され、欠損値サマリが表示される。

### 3. `reports/` ディレクトリを作成
- **作業**: `reports/` を作成し、`.gitkeep` を置く。
- **確認**: `ls reports/` が通る。

---

## test / 本番切り替え

### 4. `/test-data` スキルを作成
- **作業**: `.claude/skills/test-data/SKILL.md` を作成。`seed_v2.py` をラップして `test/test-{timestamp}-{seed}.db` を生成する。`test/` フォルダも作成。
- **確認**: `/test-data seed=99` を実行すると `test/test-{timestamp}-99.db` が生成され、`contracts` / `usage` / `inquiries` テーブルが存在する。

### 5. `score-churn-risk` に `test` モードを追加
- **作業**: SKILL.md の「入力の解釈」セクションに `test` 引数の挙動を追記。`test` 指定時は `test/` フォルダの最新 DB を自動で使用する。レポートも `reports/score-{YYYY-MM}-test.md` として分離。
- **確認**: `/score-churn-risk test` を実行すると test DB の `scoring_results` に行が追加され、`reports/score-*-test.md` が生成される。`data/cs_poc.db` の `scoring_results` は変化しない。

### 6. `/eval` スキルを作成
- **作業**: `.claude/skills/eval/SKILL.md` を作成。`eval/evaluate.py` を呼び出し、最新 `run_id`（または指定 `run_id`）を評価して JSON を `reports/eval-{run_id}.json` に出力する。
- **確認**: `/score-churn-risk test` 実行後に `/eval` を実行すると `reports/eval-{run_id}.json` が生成され、`precision` / `recall` / `missed_mrr` キーが含まれる。

---

## レポートリッチ化

### 7. レポートに Mermaid グラフを追加
- **作業**: `score-churn-risk` SKILL.md の Step 8（出力）に Mermaid ブロックの生成を追記。最低2種：リスク分布棒グラフ（high/mid/low 社数と MRR）、更新日カレンダー（高リスク企業の renewal_date）。
- **確認**: `/score-churn-risk test` 実行後に `reports/score-*-test.md` を開き、` ```mermaid ` ブロックが2つ以上含まれる。VS Code のプレビューでグラフが描画される。
