"""
Enum中央管理

findings の metric_type / finding_type / over_type を
ここに集約して、全SKILLが参照する。

新しい値を追加するときはここに追記する。SKILL側で独自に文字列を作らない。
"""


class FindingType:
    """finding の分析タイプ（手書きメモの①②③に対応）"""
    CHANGE = "変化"   # ある時点を境とした変動（折れ線）
    TREND = "傾向"    # 期間全体のトレンド方向（伸びている?）
    RATIO = "比率"    # 全体に対する位置づけ（円グラフ）

    @classmethod
    def all(cls):
        return [cls.CHANGE, cls.TREND, cls.RATIO]


class MetricType:
    """対象とする指標。findingsの rule.metric にも入る。"""
    # 利用率系
    UTILIZATION_RATE = "utilization_rate"
    ACTIVE_USERS = "active_users"
    LICENSES = "licenses"

    # 問合せ系
    INQUIRY_COUNT = "inquiry_count"
    ESCALATION_RATE = "escalation_rate"
    SATISFACTION = "satisfaction"

    # 契約系
    MRR = "mrr"
    DAYS_TO_RENEWAL = "days_to_renewal"
    CONTRACT_AGE = "contract_age_months"

    # 集計系
    CHURN_RATE = "churn_rate"

    @classmethod
    def all(cls):
        return [v for k, v in cls.__dict__.items() if not k.startswith("_") and isinstance(v, str)]


class OverType:
    """比較対象。findingは必ず比較から生まれる。"""
    # 時間軸の比較（過去の自分との比較）
    MOM = "MoM"  # 前月比
    YOY = "YoY"  # 前年同月比
    QOQ = "QoQ"  # 前四半期比
    RECENT_VS_PREV = "recent_vs_prev"  # 直近3ヶ月 vs 前3ヶ月

    # 集合との比較（他者との比較）
    OVERALL_AVG = "overall_avg"        # 全体平均
    PEER_AVG_BY_PLAN = "peer_avg_plan" # 同プラン平均
    PEER_AVG_BY_BILLING = "peer_avg_billing"
    CHURNED_AVG = "churned_avg"        # 解約企業の平均

    # 絶対閾値との比較
    THRESHOLD = "threshold"

    @classmethod
    def all(cls):
        return [v for k, v in cls.__dict__.items() if not k.startswith("_") and isinstance(v, str)]


class Direction:
    """変化の方向"""
    INCREASE = "increase"
    DECREASE = "decrease"
    STABLE = "stable"


# ========== セルフチェック ==========
if __name__ == "__main__":
    print("=== vocab.py セルフチェック ===\n")
    print(f"FindingType: {FindingType.all()}")
    print(f"MetricType:  {MetricType.all()}")
    print(f"OverType:    {OverType.all()}")
