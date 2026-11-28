"""竞赛计分服务：客观题判定 + 速度加成"""
import json

from database.models import QuestionTypeEnum
from utils.sys_config import cfg

# 竞赛只允许客观题（即时判分，无需人工/AI评分）。口径直接从 `QuestionTypeEnum` 取，
# 不再手抄四个字符串：题型常量改名时这里是唯一不会骗人的来源
COMPETITION_QUESTION_TYPES = {
    QuestionTypeEnum.SINGLE_CHOICE, QuestionTypeEnum.MULTIPLE_CHOICE,
    QuestionTypeEnum.TRUE_FALSE, QuestionTypeEnum.FILL_BLANK,
}

# 默认权重（v7.45 起为「代码默认」：库里设了 contest.weight_* 就以库值为准）
DEFAULT_SCORING_RULE = {'base_ratio': 0.7, 'speed_ratio': 0.3}


def _split_weights(base, speed):
    """权重归一化：非数/负数/全 0 一律回到代码默认，保证两段比例之和恒为 1。

    为什么每条路径都要过这一道：`calc_question_score` 直接拿两个比例当得分系数，
    和不为 1 时每题满分就会偏离题目分值（1.0/1.0 会把满分抬到两倍）。以前只有
    卷面 JSON 那条路归一化，兜底路依赖「默认值 0.7+0.3 恰好为 1」这一运气；v7.45
    起权重可被运营参数覆盖，运气不再可靠。
    """
    try:
        base, speed = float(base), float(speed)
    except (TypeError, ValueError):
        return DEFAULT_SCORING_RULE['base_ratio'], DEFAULT_SCORING_RULE['speed_ratio']
    if base < 0 or speed < 0 or base + speed == 0:
        return DEFAULT_SCORING_RULE['base_ratio'], DEFAULT_SCORING_RULE['speed_ratio']
    total = base + speed
    return base / total, speed / total


def parse_scoring_rule(scoring_rule_text):
    """解析计分规则 JSON：卷面自带规则 > 运营参数 > 代码默认。

    单场竞赛可在 scoring_rule 里写自己的权重，没写才取运营档。
    """
    base_default, speed_default = _split_weights(
        cfg('contest.weight_base', DEFAULT_SCORING_RULE['base_ratio']),
        cfg('contest.weight_speed', DEFAULT_SCORING_RULE['speed_ratio']))
    try:
        rule = json.loads(scoring_rule_text or '')
        base = float(rule.get('base_ratio', base_default))
        speed = float(rule.get('speed_ratio', speed_default))
        if base < 0 or speed < 0 or base + speed == 0:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        return base_default, speed_default
    # 归一化，保证每题满分不超过题目分值
    total = base + speed
    return base / total, speed / total


def grade_objective(q_type, student_ans, correct_ans):
    """客观题判定，与 ai_service/services.py 的比对规则保持一致"""
    student_ans = (student_ans or '').strip()
    correct_ans = (correct_ans or '').strip()
    if q_type == 'multiple_choice':
        return ''.join(sorted(student_ans.upper())) == ''.join(sorted(correct_ans.upper()))
    if q_type == 'fill_blank':
        return student_ans.lower() == correct_ans.lower()
    return student_ans.upper() == correct_ans.upper()


def calc_question_score(full_score, is_correct, time_spent, per_question_seconds,
                        base_ratio, speed_ratio):
    """得分 = 满分 × base_ratio + 满分 × speed_ratio × 剩余时间比；答错 0 分"""
    if not is_correct:
        return 0.0
    ratio = base_ratio
    if speed_ratio > 0 and per_question_seconds > 0:
        remain = max(0.0, 1.0 - (time_spent or 0) / per_question_seconds)
        ratio += speed_ratio * remain
    return round(full_score * ratio, 2)
