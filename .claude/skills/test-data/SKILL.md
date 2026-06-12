---
name: test-data
description: 「/test-data seed=N」でテスト用 DB を生成する。test/ フォルダに test-{timestamp}-{seed}.db を作成する。
---

# テストデータ生成

## 起動キーワード
`/test-data` または `/test-data seed=N`

## 入力の解釈
- `seed=N` 指定 → N を乱数シードとして使用
- 引数なし → seed=42 をデフォルト値とする

## 出力
- `test/test-{YYYYMMDD-HHMMSS}-seed{N}.db` を生成
- ターミナルにパスと件数サマリを表示

## 実行手順

```python
import sys
import re
from datetime import datetime
from pathlib import Path

# 引数からseedを取得
# ユーザー入力例: "/test-data seed=99" または "/test-data"
args_text = ""  # スキル起動時の引数文字列を入れる
m = re.search(r'seed=(\d+)', args_text)
seed = int(m.group(1)) if m else 42

# 出力パス
timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
db_path = Path(f"test/test-{timestamp}-seed{seed}.db")

# 生成
sys.path.insert(0, str(Path(".").resolve()))
from data.seed_v2 import generate

print(f"テストデータ生成中... seed={seed}")
out = generate(seed=seed, db_path=db_path)
print(f"\n生成完了: {out}")
```

## 確認方法
生成後に以下で検証する:

```python
import sqlite3
conn = sqlite3.connect(str(db_path))
tables = ["contracts", "usage", "inquiries", "scoring_results", "findings"]
for t in tables:
    n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    print(f"  {t}: {n} 行")
conn.close()
```

## 制約
- `test/` フォルダ以外には書き込まない
- 本番 `data/cs_poc.db` を上書きしない
- 同じ seed なら毎回同じデータが生成される（再現性保証）
