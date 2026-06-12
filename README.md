# CS分析エージェント

CSマネージャーが解約リスクを早期検知するための Claude Code エージェント。
自然言語で依頼するだけで、スコアリングレポートを生成する。

## セットアップ

**動作要件**: Python 3.10+、Claude Code

```bash
pip install pandas numpy
python3 data/seed_v2.py   # DB生成 (data/cs_poc.db)
```

## 使い方

```
/score-churn-risk          # 最新月の解約リスクをスコアリング
/score-churn-risk 2026-04  # 月指定
/score-churn-risk test     # テストDBで実行（本番DBに書かない）
```

結果は `reports/score-YYYY-MM.md` に出力される。

## テスト

```bash
/test-data seed=42         # テスト用DBを test/ に生成
/score-churn-risk test     # テストDBでスコアリング
/eval                      # スコアリング精度を評価
```

## セルフチェック

```bash
python3 data/snapshot.py   # スナップショット取得の動作確認
python3 data/metrics.py    # メトリクス計算の動作確認
```
