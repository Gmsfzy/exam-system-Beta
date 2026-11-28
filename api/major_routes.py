from flask import Blueprint, request, jsonify
from database.models import Major, Question, Course, LearningPath
from database import db

from utils.redis_cache import get_cache, set_cache, invalidate_major_cache, invalidate_question_cache, CacheKey
from utils.security import verify_token
from utils.namespace import (is_self_learn_major, major_origin, ORIGIN_REAL,
                             SELF_LEARN_MAJOR_NAME)

api_major_bp = Blueprint('api_major', __name__)

# Major / Department / Course / Chapter 四个模型都有 String(50) 名字列；
# 统一常量，改数据库迁移时这里必须同步。
_NAME_MAX = 50
_DESC_MAX = 500   # description 是 db.Text 所以实际上无上限；此处是"展示长度"的软提示，非 DB 约束

def _require_teacher():
    """委托 utils.permissions 统一实现（RBAC 收敛）。"""
    from utils.permissions import require_teacher
    return require_teacher(deny_msg='无权操作，仅教师可管理专业')

def _majors_payload():
    """专业列表统一形状：六模块共用一套主数据，容器专业不屏蔽只打 origin 标记。

    courses_count / questions_count 走 group by 一次取齐，避免逐行 count 的 N+1。"""
    from sqlalchemy import func
    course_counts = dict(db.session.query(Course.major_id, func.count(Course.id))
                         .group_by(Course.major_id).all())
    question_counts = dict(db.session.query(Question.major_id, func.count(Question.id))
                           .group_by(Question.major_id).all())
    rows = []
    for m in Major.query.all():
        origin = major_origin(m)
        rows.append({
            'id': m.id,
            'name': m.name,
            'description': m.description,
            'origin': origin,
            'courses_count': course_counts.get(m.id, 0) or 0,
            'questions_count': question_counts.get(m.id, 0) or 0,
        })
    # 真实专业在前（按 id 升序保持稳定），自我学习容器置底，前端天然可分组渲染
    rows.sort(key=lambda r: (0 if r['origin'] == ORIGIN_REAL else 1, r['id']))
    return rows


def _cache_is_current(cached):
    """接口加了 origin 等新字段后，部署瞬间命中的可存是旧形状缓存，宁可重算也不回旧体。"""
    if not isinstance(cached, list) or not cached:
        return False
    first = cached[0]
    return isinstance(first, dict) and 'origin' in first


@api_major_bp.route('/majors', methods=['GET'])
def api_list_majors():
    # 登录即可访问（学生端悬赏等场景需要专业列表）
    if not verify_token():
        return jsonify({'message': '请先登录'}), 401
    cached_data = get_cache(CacheKey.MAJORS)
    if _cache_is_current(cached_data):
        return jsonify(cached_data)

    # 六模块数据串联：自我学习代建的容器专业也返回，只靠 origin 区分，不再屏蔽
    result = _majors_payload()
    set_cache(CacheKey.MAJORS, result, expires=600)
    return jsonify(result)

@api_major_bp.route('/majors/<int:id>', methods=['GET'])
def api_get_major(id):
    if not verify_token():
        return jsonify({'message': '请先登录'}), 401
    cache_key = f"{CacheKey.MAJOR}:{id}"
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return jsonify(cached_data)

    m = Major.query.get_or_404(id)
    result = {'id': m.id, 'name': m.name, 'description': m.description,
              'origin': major_origin(m)}
    set_cache(cache_key, result, expires=300)
    return jsonify(result)

@api_major_bp.route('/majors', methods=['POST'])
def api_add_major():
    user, err = _require_teacher()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    description = (data.get('description') or '').strip() or None
    if not name:
        return jsonify({'message': '缺少必要参数（name）'}), 400
    if len(name) > _NAME_MAX:
        return jsonify({'message': f'专业名称长度不能超过 {_NAME_MAX} 字符'}), 400
    if Major.query.filter_by(name=name).first():
        return jsonify({'message': '专业已存在'}), 400
    if is_self_learn_major(name):
        # 容器由自我学习按名字定位，重名会让两套目录混成一团
        return jsonify({'message': f'「{name}」是自我学习自动生成的命名容器，请换一个名称'}), 400
    m = Major(name=name, description=description)
    db.session.add(m)
    db.session.commit()
    invalidate_major_cache()
    return jsonify({'message': '添加成功', 'id': m.id})

@api_major_bp.route('/majors/<int:id>', methods=['PUT'])
def api_update_major(id):
    user, err = _require_teacher()
    if err:
        return err
    m = Major.query.get_or_404(id)
    if is_self_learn_major(m):
        # 容器专业被服务端按名字定位：改名会让自我学习再建一个新容器（学习资产分裂），
        # 删除会沿 Major.courses→Course.chapters 级联掉整片知识点/章节，故写端一律拒绝
        return jsonify({'message': f'「{SELF_LEARN_MAJOR_NAME}」是自我学习自动生成的命名容器，不支持改名'}), 400
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    description = (data.get('description') or '').strip() or None
    if not name:
        return jsonify({'message': '缺少必要参数（name）'}), 400
    if len(name) > _NAME_MAX:
        return jsonify({'message': f'专业名称长度不能超过 {_NAME_MAX} 字符'}), 400
    if Major.query.filter(Major.name == name, Major.id != id).first():
        return jsonify({'message': '专业已存在'}), 400
    m.name = name
    m.description = description
    db.session.commit()
    invalidate_major_cache(id)
    return jsonify({'message': '更新成功'})


def _major_ref_blockers(major_id):
    """列出还挂在这个专业上的外键引用。

    六模块共用一套主数据，专业被 9 张表引用；此前只查题目/课程/路径三项，剩下的
    挂在上面直接删——PG 侧撞约束变 500，SQLite 侧留一堆指向不存在专业的孤儿行。
    课程单独给文案：Major.courses 带 cascade='all, delete-orphan'，不拦就顺着
    课程→章节→知识点 一路删干净，比悬挂更危险。"""
    from database.models import (StudyPlan, PracticeSession, Notebook,
                                 PlanSubject, PlanTemplate)
    from bounty.models import Bounty

    blockers = []
    named = (
        ('道题目', Question),
        ('门课程（含章节/知识点）', Course),
        ('条学习路径', LearningPath),
        ('个学习计划', StudyPlan),
        ('次练习会话', PracticeSession),
        ('本笔记本', Notebook),
        ('个规划学科', PlanSubject),
        ('个规划模板', PlanTemplate),
        ('个悬赏', Bounty),
    )
    for suffix, model in named:
        n = model.query.filter_by(major_id=major_id).count()
        if n:
            blockers.append(f'{n}{suffix}')
    return blockers


@api_major_bp.route('/majors/<int:id>', methods=['DELETE'])
def api_delete_major(id):
    user, err = _require_teacher()
    if err:
        return err
    m = Major.query.get_or_404(id)
    if is_self_learn_major(m):
        return jsonify({'message': f'「{SELF_LEARN_MAJOR_NAME}」是自我学习自动生成的命名容器，不支持删除'}), 400
    blockers = _major_ref_blockers(id)
    if blockers:
        return jsonify({'message': '该专业下还有%s，无法删除' % '、'.join(blockers)}), 400
    db.session.delete(m)
    db.session.commit()
    invalidate_major_cache(id)
    invalidate_question_cache(major_id=id)
    return jsonify({'message': '删除成功'})
