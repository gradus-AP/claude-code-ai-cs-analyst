---
name: eval
description: 「/eval」でスコアリング結果を評価する。最新の run_id（または指定 run_id）の予測を contracts.mu と照合し、適合率・再現率・MRR インパクトを JSON で出力する。
---

# スコアリング評価

## 起動キーワード
`/eval` または `/eval run_id=XXXXXXXX`

## 入力の解釈
- 引数なし → `scoring_results` の最新 `scored_at` の `run_id` を自動取得
- `run_id=XXXXXXXX` → 指定の run を評価
- test DB のスコアを評価したい場合 → `db=test/test-*.db` で DB パスを指定

## 出力
- ターミナル: 評価サマリー（命中・見逃し・誤検出・適合率・再現率・MRR インパクト）
- JSONファイル: `reports/eval-{run_id}.json`

## 実行手順

```python
import sys
import re
from pathlib import Path

sys.path.insert(0, str(Path(".").resolve()))

# 引数パース
args_text = ""  # スキル起動時の引数文字列
run_id = None
db_path = None

m = re.search(r'run_id=([a-f0-9]+)', args_text)
if m:
    run_id = m.group(1)

m = re.search(r'db=(\S+)', args_text)
if m:
    db_path = m.group(1)
else:
    # test モードのデフォルト: 引数に "test" が含まれれば最新 test DB
    if "test" in args_text:
        dbs = sorted(Path("test").glob("test-*.db"))
        if dbs:
            db_path = str(dbs[-1])

from eval.evaluate import evaluate
result = evaluate(run_id=run_id, db_path=db_path)
```

`evaluate()` がターミナル出力と JSON 保存を両方行う。

## JSON 出力スキーマ
```json
{
  "run_id": "abc12345",
  "scored_at": "2026-05-27T10:00:00",
  "target_month": "2026-04",
  "db_path": "data/cs_poc.db",
  "true_distribution": { "high": 20, "mid": 15, "low": 36 },
  "predicted_high": 12,
  "tp_high": ["C005", "C012"],
  "tp_mid": ["C031"],
  "false_positives": ["C044"],
  "missed": ["C008", "C019"],
  "precision_high": 0.6667,
  "recall": 0.5000,
  "detected_mrr": 2800000,
  "missed_mrr": 1200000
}
```

## 確認方法
`/eval` を実行後に `reports/eval-{run_id}.json` が生成され、
`precision_high` / `recall` / `missed_mrr` キーが含まれること。

## 制約
- `eval/evaluate.py` を呼ぶだけでよい。ここで SQL を書かない
- `contracts.mu` を参照するのは `evaluate.py` のみ（SKILL.md はリークしない）
- scoring_results が空なら「先に /score-churn-risk を実行してください」と伝える
