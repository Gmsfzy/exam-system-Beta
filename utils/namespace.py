# -*- coding: utf-8 -*-
"""跨模块主数据命名空间：自我学习「自由学习空间」容器的唯一事实来源。

背景：KnowledgePoint.chapter_id / LearningPath.major_id 是 NOT NULL 硬约束，自由主题
必须有一个「专业→课程→章节」落点，该容器由自我学习子系统在服务端代建。此前考试侧
用两处硬编码字符串把它从列表里过滤掉，改名即静默失效，故收敛到此。

口径（v7.5 数据互通）：不再屏蔽，改打 origin 标记返回，由前端分组呈现。
"""

SELF_LEARN_MAJOR_NAME = '自由学习空间'

# 容器专业的两种来历描述（主题闭环 / 学习架构模板），匹配时只认 name，描述仅供展示
SELF_LEARN_DESC_TOPIC = '自我学习：用户自定义主题自动生成的学习空间'
SELF_LEARN_DESC_FRAMEWORK = '自我学习：学习架构模板生成的学习空间'

# 容器课程下的统一章节名（知识点落点）
TOPIC_CHAPTER_NAME = '核心知识体系'

# origin 取值：真实专业/课程 vs 自我学习代建容器
ORIGIN_REAL = 'real'
ORIGIN_SELF_LEARN = 'self_learn'


def is_self_learn_major(major):
    """入参可为 Major 实例或专业名字符串。"""
    if major is None:
        return False
    name = getattr(major, 'name', major)
    return (name or '') == SELF_LEARN_MAJOR_NAME


def major_origin(major):
    return ORIGIN_SELF_LEARN if is_self_learn_major(major) else ORIGIN_REAL
