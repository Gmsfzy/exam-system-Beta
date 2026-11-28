# -*- coding: utf-8 -*-
"""主数据作用域校验：专业 → 课程 → 章节 三级级联的单一实现。

六模块共用同一套 Major/Course/Chapter/Question（database/models.py），但各写入口此前
只单独校验「这一层的 id 存不存在」，不校验层间归属：请求里可以同时传来互不相干的
专业和章节，组卷/筛选就会按错的那一层取题。这里把一致性收敛到一处，并反向补全上级
（只选到章节也能拿到所属课程与专业），让下游的按专业过滤不必重复查库。
"""
from database import db
from database.models import Major, Course, Chapter


def _to_id(value, label):
    if value in (None, '', 0, '0'):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f'{label}须为整数或留空')


def normalize_scope(major_id=None, course_id=None, chapter_id=None):
    """校验三级选择是否互相一致，返回补全后的 dict；非法组合抛 ValueError（文案可直接回给前端）。

    规则：
    - 空值（None/''/0/'0'）统一视为「不限」；
    - 给了章节必须存在，且其所属课程与传入课程一致（未传课程则由章节反推）；
    - 给了课程必须存在，且其所属专业与传入专业一致（未传专业则由课程反推）；
    - 只给专业时校验专业存在。
    """
    major_id = _to_id(major_id, '专业')
    course_id = _to_id(course_id, '课程')
    chapter_id = _to_id(chapter_id, '章节')

    if chapter_id is not None:
        chapter = db.session.get(Chapter, chapter_id)
        if not chapter:
            raise ValueError('所选章节不存在')
        if course_id is not None and chapter.course_id != course_id:
            raise ValueError('所选章节不属于该课程，请重新选择')
        course_id = chapter.course_id

    if course_id is not None:
        course = db.session.get(Course, course_id)
        if not course:
            raise ValueError('所选课程不存在')
        if major_id is not None and course.major_id != major_id:
            raise ValueError('所选课程不属于该专业，请重新选择')
        major_id = course.major_id
    elif major_id is not None and not db.session.get(Major, major_id):
        raise ValueError('所选专业不存在')

    return {'major_id': major_id, 'course_id': course_id, 'chapter_id': chapter_id}
