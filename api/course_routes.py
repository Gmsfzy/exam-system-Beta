from flask import Blueprint, request, jsonify
from database.models import Course, Major
from database import db

from utils.redis_cache import get_cache, set_cache, invalidate_course_cache, invalidate_chapter_cache, invalidate_question_cache, CacheKey
from utils.security import verify_token
from utils.course_defaults import resolve_course_credit
from utils.namespace import major_origin, ORIGIN_REAL

api_course_bp = Blueprint('api_course', __name__)

# Course / Chapter / Major / Department 四个模型都有 String(50) 名字列；
# 统一常量（major_routes.py 里同名常量也是 50，这里独立避免跨文件 import 循环）。
_NAME_MAX = 50
_SEMESTER_MAX = 20   # db.String(20)
_DESC_SOFT_MAX = 1000   # description 是 db.Text，这里只是展示层软限，非 DB 约束

def _require_teacher():
    """委托 utils.permissions 统一实现（RBAC 收敛）。"""
    from utils.permissions import require_teacher
    return require_teacher(deny_msg='无权操作，仅教师可管理课程')

def _courses_payload(courses):
    """课程列表统一形状：带 origin + major_name，考试侧不再屏蔽自我学习容器。"""
    major_ids = {c.major_id for c in courses if c.major_id}
    mmap = {m.id: m for m in Major.query.filter(Major.id.in_(major_ids)).all()} if major_ids else {}
    rows = []
    for c in courses:
        major = mmap.get(c.major_id)
        rows.append({
            'id': c.id,
            'name': c.name,
            'description': c.description,
            'credit': c.credit,
            'semester': c.semester,
            'major_id': c.major_id,
            'major_name': major.name if major else None,
            'origin': major_origin(major),
        })
    rows.sort(key=lambda r: (0 if r['origin'] == ORIGIN_REAL else 1, r['id']))
    return rows


def _cache_is_current(cached):
    """新字段上线瞬间，旧 TTL 内存的还是无 origin 的旧形状，宁可重算也不回旧体。"""
    if not isinstance(cached, list) or not cached:
        return False
    first = cached[0]
    return isinstance(first, dict) and 'origin' in first


@api_course_bp.route('/courses', methods=['GET'])
def api_list_courses():
    # 登录即可访问（学生端悬赏等场景需要课程列表）
    if not verify_token():
        return jsonify({'message': '请先登录'}), 401
    major_id = request.args.get('major_id')
    
    if major_id:
        cache_key = f"{CacheKey.COURSES_BY_MAJOR}:{major_id}"
    else:
        cache_key = CacheKey.COURSES
    
    cached_data = get_cache(cache_key)
    if _cache_is_current(cached_data):
        return jsonify(cached_data)
    
    query = Course.query
    if major_id:
        query = query.filter(Course.major_id == int(major_id))
    # 不再排除自我学习容器下的课程：六模块共用一套主数据，前端按 origin 分组
    courses = query.all()
    
    result = _courses_payload(courses)
    
    set_cache(cache_key, result, expires=300)
    return jsonify(result)

@api_course_bp.route('/courses', methods=['POST'])
def api_add_course():
    user, err = _require_teacher()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name or data.get('major_id') is None:
        return jsonify({'message': '缺少必要参数（name/major_id）'}), 400
    if len(name) > _NAME_MAX:
        return jsonify({'message': f'课程名称长度不能超过 {_NAME_MAX} 字符'}), 400
    semester = (data.get('semester') or '').strip()
    if semester and len(semester) > _SEMESTER_MAX:
        return jsonify({'message': f'学期字段长度不能超过 {_SEMESTER_MAX} 字符'}), 400
    # FK 前置校验：major_id 不存在直接 400，不然 commit 时才 IntegrityError
    major = Major.query.get(data['major_id'])
    if not major:
        return jsonify({'message': '所属专业不存在'}), 400
    course = Course(
        name=name,
        description=(data.get('description') or '').strip(),
        credit=resolve_course_credit(name, data.get('credit')),
        semester=semester,
        major_id=data['major_id']
    )
    db.session.add(course)
    db.session.commit()
    invalidate_course_cache()
    return jsonify({'message': '添加成功', 'id': course.id})

@api_course_bp.route('/courses/<int:id>', methods=['PUT'])
def api_update_course(id):
    user, err = _require_teacher()
    if err:
        return err
    course = Course.query.get_or_404(id)
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'message': '缺少必要参数（name）'}), 400
    if len(name) > _NAME_MAX:
        return jsonify({'message': f'课程名称长度不能超过 {_NAME_MAX} 字符'}), 400
    course.name = name
    course.description = (data.get('description') or '').strip()
    course.credit = data.get('credit')
    if 'semester' in data:
        semester = (data.get('semester') or '').strip()
        if semester and len(semester) > _SEMESTER_MAX:
            return jsonify({'message': f'学期字段长度不能超过 {_SEMESTER_MAX} 字符'}), 400
        course.semester = semester
    db.session.commit()
    invalidate_course_cache(id)
    return jsonify({'message': '更新成功'})

@api_course_bp.route('/courses/<int:id>', methods=['DELETE'])
def api_delete_course(id):
    user, err = _require_teacher()
    if err:
        return err
    course = Course.query.get_or_404(id)
    # 课程只级联了 chapters/questions(无级联)/grade_schemes，其余模块靠可空外键引用 course.id：
    # 不前置拦截的话，PG 侧直接 IntegrityError 变 500，SQLite 侧则留下静默断链的孤儿引用
    blockers = _course_ref_counts(course)
    if blockers:
        return jsonify({'message': '该课程已被引用，无法删除：' + '、'.join(blockers)}), 400
    db.session.delete(course)
    db.session.commit()
    invalidate_course_cache(id)
    invalidate_chapter_cache(course_id=id)
    invalidate_question_cache(course_id=id)
    return jsonify({'message': '删除成功'})


def _course_ref_counts(course):
    """返回「N个考试」这类可读文案，空列表代表可安全删除。"""
    from database.models import (Question, Chapter, KnowledgePoint, Exam,
                                 StudyPlan, PracticeSession, Notebook, PlanTemplateItem)
    from homework.models import Homework
    checks = (
        ('考试', Exam), ('作业', Homework), ('题目', Question),
        ('学习计划', StudyPlan), ('练习会话', PracticeSession),
        ('笔记本', Notebook), ('规划模板条目', PlanTemplateItem),
    )
    blockers = []
    for label, model in checks:
        n = model.query.filter_by(course_id=course.id).count()
        if n:
            blockers.append(f'{n}个{label}')
    # Course.chapters 带 cascade：章节本身可随课删，但章节下的知识点没有级联
    chapter_ids = [ch.id for ch in Chapter.query.filter_by(course_id=course.id).all()]
    if chapter_ids:
        kp = KnowledgePoint.query.filter(KnowledgePoint.chapter_id.in_(chapter_ids)).count()
        if kp:
            blockers.append(f'{kp}个知识点')
    return blockers