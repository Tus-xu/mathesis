"""情绪规则内核测试（app.kernel.emotion）。

从已退役的 ``app.kernel.precheck`` 测试中迁出：旧预检管线（router/考试/变式/
澄清兜底）随旧编排层删除，但情绪词库与连续情绪轮数仍是 chat 共情链路的真实
能力，必须在新的 ``app.kernel.emotion`` 入口保留覆盖。

覆盖：
- 强痛苦无条件命中；轻度受挫仅在无任务内容时命中（不劫持解题）
- 正向信号（喜悦）同样受任务实质护栏约束
- 合法情绪标签全集
- count_emotion_streak 连续情绪轮数（窗口缺省 / 跳过当前轮 / 封顶）
"""

from app.kernel.emotion import EMOTION_LABELS, count_emotion_streak, detect_emotion


class TestEmotionStage:
    def test_strong_distress_always_wins(self):
        """强痛苦信号：即使带任务内容也优先响应情绪（先处理人再处理题）"""
        assert detect_emotion("我不想学了，压力好大") == "焦虑"
        assert detect_emotion("考砸了，感觉自己没救了") == "挫败"
        assert detect_emotion("崩溃了") == "低落"

    def test_mild_frustration_only_without_task(self):
        """轻度受挫：无任务内容时是情绪求助；带着具体题目时不劫持解题"""
        assert detect_emotion("唉，好烦") == "低落"
        assert detect_emotion("好烦啊，求函数 y=x^2+1 的最小值") is None
        assert detect_emotion("这题好烦，怎么做") is None

    def test_normal_messages_no_emotion(self):
        assert detect_emotion("举一反三") is None
        assert detect_emotion("什么是导数") is None
        assert detect_emotion("") is None

    def test_positive_signal_is_joy(self):
        """B8 正向信号：无任务内容时命中「喜悦」；带题目内容时不劫持"""
        assert detect_emotion("我做对了") == "喜悦"
        assert detect_emotion("谢谢老师") == "喜悦"
        assert detect_emotion("我做对了，再出一道更难的题") is None

    def test_emotion_labels_contract(self):
        assert {"挫败", "焦虑", "厌倦", "低落", "喜悦"} == set(EMOTION_LABELS)


class TestEmotionStreak:
    def test_empty_window_is_first_round(self):
        assert count_emotion_streak(None) == 1
        assert count_emotion_streak([]) == 1

    def test_counts_consecutive_previous_emotion_rounds(self):
        window = [
            {"role": "user", "content": "我不想学了"},
            {"role": "assistant", "content": "先休息一下"},
            {"role": "user", "content": "压力好大"},
            {"role": "user", "content": "我现在很难过"},  # 当前轮（调用方已判定）
        ]
        assert count_emotion_streak(window) == 3

    def test_non_emotion_breaks_streak(self):
        """紧邻当前轮的上一轮不是情绪 → 不再向前累计（只算当前轮 1）。"""
        window = [
            {"role": "user", "content": "学不进去"},
            {"role": "assistant", "content": "先休息一下"},
            {"role": "user", "content": "这题怎么做"},
            {"role": "user", "content": "学不进去"},  # 当前轮
        ]
        assert count_emotion_streak(window) == 1

    def test_streak_is_capped(self):
        window = [{"role": "user", "content": "学不进去"}] * 20
        assert count_emotion_streak(window) == 10
