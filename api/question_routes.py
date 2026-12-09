from flask import Blueprint, request, jsonify, send_from_directory, Response
from database.models import Question, Major, Course, Department, QuestionTypeEnum, QUESTION_TYPE_LABELS, DifficultyEnum
from database import db
from config import Config
import os
import re
import uuid
import io
import csv
import json

from utils.timeutil import iso_local
from utils.course_defaults import resolve_course_credit

# 与 app.py 的 UPLOAD_FOLDER 保持同源：统一使用 Config.APP_DIR（frozen = exe 旁；dev = 项目根）
UPLOAD_FOLDER = os.path.join(Config.APP_DIR, 'uploads')
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'mp4', 'webm', 'avi', 'mov'}

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

HAS_OPENPYXL = False
try:
    from openpyxl import Workbook
    HAS_OPENPYXL = True
except ImportError:
    pass

HAS_DOCX = False
try:
    from docx import Document
    HAS_DOCX = True
except ImportError:
    pass

from utils.redis_cache import get_cache, set_cache, invalidate_question_cache, CacheKey
from utils.security import limiter, RateLimitConfig, verify_token
from utils.logger import logger

def _require_teacher():
    """写操作鉴权：委托 utils.permissions 统一实现（RBAC 收敛）。"""
    from utils.permissions import require_teacher
    return require_teacher(deny_msg='无权操作，仅教师可管理题库')

def _normalize_cases(value):
    """OJ 用例列表（v4.7）：仅保留含 input/expected 的 dict 元素，归一为字符串；空 → None。

    兼容前端传 JSON 字符串或数组；非法输入一律降级为无用例（回落 AI/人工评分）。"""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return None
    if not isinstance(value, list):
        return None
    out = [{'input': str(c.get('input') or ''), 'expected': str(c.get('expected') or '')}
           for c in value if isinstance(c, dict)]
    return out or None

def _normalize_language(value):
    """OJ 题目语言（v6.9）：以适配器注册表为单一事实源校验，非法/缺省回落 python。"""
    lang = (value or 'python').strip().lower()
    from oj.adapters import get_adapter
    return lang if get_adapter(lang) is not None else 'python'

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def _normalize_options(value):
    """统一 options 存储为 JSON 数组字符串（前端所有展示处均 JSON.parse）。

    列表 → json.dumps；JSON 数组字符串 → 原样保留；其余 → None。"""
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False) if value else None
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return value
        except (ValueError, TypeError):
            pass
        return json.dumps([value], ensure_ascii=False)
    return None

TAG_MAX_LEN = 20
TAG_MAX_COUNT = 10

def _clean_tag(raw, allow_empty=False):
    """单个标签清洗（v5.23）：strip 后非空（allow_empty 时空→''）、≤20字、不含斜杠（保证 URL path 安全）。非法抛 ValueError。"""
    s = str(raw if raw is not None else '').strip()
    if not s:
        if allow_empty:
            return ''
        raise ValueError('标签不能为空')
    if len(s) > TAG_MAX_LEN:
        raise ValueError(f'单个标签长度不能超过{TAG_MAX_LEN}字')
    if '/' in s or '\\' in s:
        raise ValueError('标签不能包含斜杠')
    return s

def _normalize_tags(value):
    """标签数组归一（v5.23）：兼容 JSON 字符串或数组；逐项清洗、去空、去重、数量上限；非法抛 ValueError。
    与 knowledge（知识点）正交，仅组织/检索用途，不参与掌握度/判分/推荐。空数组返回 []。"""
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else []
        except (ValueError, TypeError):
            raise ValueError('tags 必须为标签数组')
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError('tags 必须为标签数组')
    seen = []
    for t in value:
        s = _clean_tag(t, allow_empty=True)
        if s and s not in seen:
            seen.append(s)
    if len(seen) > TAG_MAX_COUNT:
        raise ValueError(f'标签数量不能超过{TAG_MAX_COUNT}个')
    return seen


def _normalize_knowledge(value):
    """知识点自由字符串归一（v7.56）：兼容字符串与数组，洗成半角逗号拼接的去重串。

    只负责把 `Question.knowledge`（旧字符串列，检索与展示兜底）洗干净；切分直接
    复用 `learning_engine.split_knowledge_tags`——口径只能有一份，这里自己再切
    一遍等于埋两套规则（v7.55 候选恒为 0 就是口径分散查出来的）。
    真正让题进学习闭环的是下面的 `link_question_kps_by_names` 写关联表。
    """
    from api.learning_engine import split_knowledge_tags
    if value is None:
        parts = []
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        parts = [value]
    tags = []
    for p in parts:
        for s in split_knowledge_tags(p):
            if s not in tags:
                tags.append(s)
    return ','.join(tags)


api_question_bp = Blueprint('api_question', __name__)

# ── 同源常量（database/models.py String(N) 必须同步） ──────────────
_TYPE_MAX = 20          # Question.type          String(20)
_DIFF_MAX = 20          # Question.difficulty    String(20)
_SOURCE_MAX = 20        # Question.source        String(20)
_MG_MAX = 50            # Question.material_group String(50)

_TYPE_ALLOWED = frozenset((
    QuestionTypeEnum.SINGLE_CHOICE, QuestionTypeEnum.MULTIPLE_CHOICE,
    QuestionTypeEnum.FILL_BLANK, QuestionTypeEnum.TRUE_FALSE,
    QuestionTypeEnum.SHORT_ANSWER, QuestionTypeEnum.PROGRAMMING,
    QuestionTypeEnum.APPLICATION, QuestionTypeEnum.CALCULATION,
))
_DIFF_ALLOWED = frozenset((DifficultyEnum.EASY, DifficultyEnum.MEDIUM, DifficultyEnum.HARD))


def _blank_int_to_none(data, *keys):
    """把下拉框「未选」回传的空串洗成 None（v7.56 浏览器实测撞到的既有缺陷）。

    前端课程下拉初始值是 `''`，直接进 Integer 列在 PostgreSQL 上会整请求 500
    （`无效的类型 integer 输入语法: ""`），SQLite 则默默存下空串不管列约束。
    洗完 None 后，必填校验按原语义回 400，可选列正常落 NULL。
    """
    for k in keys:
        if data.get(k) == '':
            data[k] = None


def _validate_question_strings(data):
    """校验 POST/PUT Question 端点的 String 字段（长度 + 白名单），返回错误消息或 None。"""
    qtype = (data.get('type') or '').strip()
    if qtype not in _TYPE_ALLOWED:
        return '无效的题型（须为 single_choice/multiple_choice/fill_blank/true_false/short_answer/programming/application/calculation）'
    if len(qtype) > _TYPE_MAX:
        return f'题型长度不能超过 {_TYPE_MAX} 字符'
    diff = (data.get('difficulty') or '').strip()
    if diff not in _DIFF_ALLOWED:
        return '无效的难度（须为 easy/medium/hard）'
    if len(diff) > _DIFF_MAX:
        return f'难度长度不能超过 {_DIFF_MAX} 字符'
    src = (data.get('source') or '').strip()
    if src and len(src) > _SOURCE_MAX:
        return f'题目来源长度不能超过 {_SOURCE_MAX} 字符'
    mg = (data.get('material_group') or '').strip()
    if mg and len(mg) > _MG_MAX:
        return f'材料分组长度不能超过 {_MG_MAX} 字符'
    return None


def _serialize_question(q, is_teacher, uid):
    """题目序列化单一真值：列表与单题详情共用，字段与脱敏口径完全一致。
    答案/解析/OJ 用例仅教师可见（学生视角剔除，防考前拖库）。"""
    return {
        'id': q.id,
        'content': q.content,
        'type': q.type,
        'difficulty': q.difficulty,
        'source': q.source,
        'major_id': q.major_id,
        'major_name': q.major.name if q.major else '',
        'course_id': q.course_id,
        'course_name': q.course.name if q.course else '',
        'options': q.options,
        # 答案与解析仅教师可见；学生端（如悬赏发布）只需要题干/选项
        'answer': q.answer if is_teacher else '',
        'analysis': q.analysis if is_teacher else '',
        'knowledge': q.knowledge,
        'tags': q.tags or [],                     # v5.23 自由标签数组（与知识点正交）
        'material': q.material,                  # v4.3 材料题共享材料
        'material_group': q.material_group,      # v4.3 同组题共享同一材料
        # v4.7 OJ 用例含预期输出，仅教师可见
        'test_cases': (q.test_cases if is_teacher else None),
        'language': q.language or 'python',       # v6.9 OJ 多语言（非敏感，两端可见）
        'creator_id': q.creator_id,
        'creator_name': q.creator.username if q.creator else '',
        'is_public': q.is_public,
        'is_owner': q.creator_id == uid if is_teacher else False,
        'created_at': iso_local(q.created_at)
    }


@api_question_bp.route('/questions', methods=['GET'])
@limiter.limit(RateLimitConfig.QUESTION_QUERY)
def api_list_questions():
    # 鉴权：题库仅登录用户可见；学生视角剔除答案/解析，防止考前拖库
    user = verify_token()
    if not user:
        return jsonify({'message': '请先登录'}), 401
    is_teacher = user.is_teacher()

    major_id = request.args.get('major_id')
    course_id = request.args.get('course_id')
    q_type = request.args.get('type')
    scope = request.args.get('scope')  # all / mine / public（仅教师有意义）
    tag = request.args.get('tag')  # v5.23 按标签筛选（对 JSON 数组按 "标签" 包含匹配）

    # scope 仅教师可用；学生始终看全部（传统行为）
    if not is_teacher:
        scope = None

    # 缓存按角色+scope隔离
    cache_key = CacheKey.questions_key(major_id, course_id, q_type) + (':t' if is_teacher else ':s')
    if scope:
        cache_key += f':{scope}'
    if tag:
        cache_key += f':tag={tag}'
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return jsonify(cached_data)

    query = Question.query
    if major_id:
        query = query.filter(Question.major_id == int(major_id))
    if course_id:
        query = query.filter(Question.course_id == int(course_id))
    if q_type:
        query = query.filter(Question.type == q_type)
    if tag:
        # tags 底层为 JSON TEXT（如 ["易错","高频"]），按带引号的 "标签" 精确包含匹配，避免子串误命中
        query = query.filter(Question.tags.like('%."{}"%.'.replace('.', '%').format(tag)))

    if scope == 'mine':
        query = query.filter(Question.creator_id == user.id)
    elif scope == 'public':
        query = query.filter(Question.is_public.is_(True), Question.creator_id != user.id)

    questions = query.all()

    result = [_serialize_question(q, is_teacher, user.id) for q in questions]

    set_cache(cache_key, result, expires=300)
    return jsonify(result)

@api_question_bp.route('/questions/<int:id>', methods=['GET'])
@limiter.limit(RateLimitConfig.QUESTION_QUERY)
def api_get_question(id):
    """v6.1 单题详情：供「题目关联」一步直达。角色脱敏与列表同源（学生不见答案/解析/用例）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '请先登录'}), 401
    q = db.session.get(Question, id)
    if not q:
        return jsonify({'message': '题目不存在'}), 404
    return jsonify(_serialize_question(q, user.is_teacher(), user.id))


@api_question_bp.route('/questions', methods=['POST'])
def api_add_question():
    user, err = _require_teacher()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    _blank_int_to_none(data, 'major_id', 'course_id')
    if not data.get('content') or not data.get('type') or not data.get('difficulty') or data.get('major_id') is None:
        return jsonify({'message': '缺少必要参数（content/type/difficulty/major_id）'}), 400
    try:
        tags_val = _normalize_tags(data.get('tags'))
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    str_err = _validate_question_strings(data)
    if str_err:
        return jsonify({'message': str_err}), 400
    q = Question(
        content=data['content'],
        options=_normalize_options(data.get('options')),
        answer=data.get('answer', ''),
        analysis=data.get('analysis', ''),
        knowledge=_normalize_knowledge(data.get('knowledge')),   # v7.56 手动建题接知识点
        major_id=data['major_id'],
        course_id=data.get('course_id'),
        type=data['type'],
        difficulty=data['difficulty'],
        source=data.get('source', 'manual'),
        creator_id=user.id,
        is_public=bool(data.get('is_public', False)),
        material=(data.get('material') or None),           # v4.3 材料题
        material_group=(data.get('material_group') or None),
        test_cases=_normalize_cases(data.get('test_cases')),  # v4.7 OJ 用例
        language=_normalize_language(data.get('language')),    # v6.9 OJ 多语言
        tags=tags_val or None,                                # v5.23 自由标签
    )
    db.session.add(q)
    db.session.commit()
    # v7.56 补 v7.55 文档登记的「第三处缺口」：手动建题过去连 knowledge 列都不写，
    # 更不写 question_knowledge_point，而掌握度/图谱/节点练习/知识点抽题全从关联表取题
    # ——教师手建的题看着在题库里，实际永远进不了学习闭环。挂接口径与 AI 出题完全复用
    # 同一函数（只认同专业 active 知识点、单题上限 5、匹配不到绝不自动建 KP）。
    # 题目已 commit，挂接属附带收益：单独兜异常 + rollback，不能把「建题成功」误报成失败。
    kp_linked = None
    if q.knowledge:
        try:
            from api.learning_engine import link_question_kps_by_names
            kp_linked = len(link_question_kps_by_names(
                db.session, q, q.knowledge, major_id=q.major_id))
            db.session.commit()
        except Exception:
            db.session.rollback()
            kp_linked = None
            logger.exception("手动建题自动挂知识点失败（题目已正常入库）question=%s", q.id)
    invalidate_question_cache(major_id=data['major_id'], course_id=data.get('course_id'))
    return jsonify({'message': '添加成功', 'id': q.id, 'kp_linked': kp_linked})

@api_question_bp.route('/questions/<int:id>', methods=['PUT'])
def api_update_question(id):
    user, err = _require_teacher()
    if err:
        return err
    q = Question.query.get_or_404(id)
    # 仅创建者可编辑自己的题目；公共题库中他人的题目只读
    if q.creator_id is not None and q.creator_id != user.id:
        return jsonify({'message': '只能编辑自己创建的题目'}), 403
    old_major_id = q.major_id
    old_course_id = q.course_id
    data = request.get_json(silent=True) or {}
    _blank_int_to_none(data, 'major_id', 'course_id')
    if not data.get('content') or not data.get('type') or not data.get('difficulty') or data.get('major_id') is None:
        return jsonify({'message': '缺少必要参数（content/type/difficulty/major_id）'}), 400
    try:
        tags_val = _normalize_tags(data.get('tags')) if 'tags' in data else None
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    str_err = _validate_question_strings(data)
    if str_err:
        return jsonify({'message': str_err}), 400
    q.content = data['content']
    q.options = _normalize_options(data.get('options'))
    q.answer = data.get('answer', '')
    q.analysis = data.get('analysis', '')
    if 'knowledge' in data:                       # v7.56 编辑题接知识点（与建题同一归一口径）
        q.knowledge = _normalize_knowledge(data.get('knowledge'))
    q.major_id = data['major_id']
    q.course_id = data.get('course_id')
    q.type = data['type']
    q.difficulty = data['difficulty']
    q.source = data.get('source', q.source)
    if 'tags' in data:                            # v5.23 自由标签（创建者可整体替换）
        q.tags = tags_val or None
    if 'material' in data:                       # v4.3 材料题
        q.material = data.get('material') or None
        q.material_group = (data.get('material_group') or None) if q.material else None
    if 'test_cases' in data:                     # v4.7 OJ 用例
        q.test_cases = _normalize_cases(data.get('test_cases'))
    if 'language' in data:                       # v6.9 OJ 多语言
        q.language = _normalize_language(data.get('language'))
    if 'is_public' in data:
        q.is_public = bool(data['is_public'])
    db.session.commit()
    # v7.56 编辑后补挂关联：判定只看 q.knowledge 而不看 payload 是否带了该字段——
    # 老题的字符串列里本就有值（AI 出题写的），改题干/换课程时顺手自愈补挂一次，
    # 挂接口径与建题完全相同（同专业 active、上限 5、不建 KP）。
    # 只补挂不解挂：教师在图谱/知识点弹窗手工挂的关联，不该被一次改文案悄悄删掉，
    # 解挂一律走知识点侧接口；因此清空 knowledge 字符串也不会带走已有关联（如实边界）。
    # 题目已 commit，挂接异常单独吞掉 + rollback，仍如实回 200。
    kp_linked = None
    if q.knowledge:
        try:
            from api.learning_engine import link_question_kps_by_names
            kp_linked = len(link_question_kps_by_names(
                db.session, q, q.knowledge, major_id=q.major_id))
            db.session.commit()
        except Exception:
            db.session.rollback()
            kp_linked = None
            logger.exception("编辑题目自动挂知识点失败（题目已正常更新）question=%s", q.id)
    invalidate_question_cache(major_id=data['major_id'], course_id=data.get('course_id'))
    if old_major_id != data['major_id']:
        invalidate_question_cache(major_id=old_major_id)
    if old_course_id != data.get('course_id'):
        invalidate_question_cache(course_id=old_course_id)
    return jsonify({'message': '更新成功', 'kp_linked': kp_linked})

@api_question_bp.route('/questions/<int:id>/oj_run', methods=['POST'])
@limiter.limit('10 per minute')
def api_question_oj_run(id):
    """v4.7 编程题 OJ 试跑：教师提交代码按本题用例评测（验用例/自测答案）。"""
    user, err = _require_teacher()
    if err:
        return err
    q = Question.query.get_or_404(id)
    if q.type != QuestionTypeEnum.PROGRAMMING:
        return jsonify({'message': '仅编程题支持 OJ 试跑'}), 400
    if not q.test_cases:
        return jsonify({'message': '本题未配置评测用例，请先在题库编辑中添加'}), 400
    from oj.services import grade as oj_grade
    data = request.get_json(silent=True) or {}
    result = oj_grade(str(data.get('code') or ''), (data.get('language') or q.language), q.test_cases)
    return jsonify(result)

@api_question_bp.route('/questions/<int:id>', methods=['DELETE'])
def api_delete_question(id):
    user, err = _require_teacher()
    if err:
        return err
    q = Question.query.get_or_404(id)
    # 仅创建者可删除自己的题目
    if q.creator_id is not None and q.creator_id != user.id:
        return jsonify({'message': '只能删除自己创建的题目'}), 403

    # 删除守卫：ExamQuestion 直接引用 Question，删除会破坏关联考试的答题与判分
    from database.models import ExamQuestion
    if ExamQuestion.query.filter_by(question_id=q.id).count():
        return jsonify({'message': '该题目已被考试引用，禁止删除。请先在相应考试的组题中移除该题'}), 400

    major_id = q.major_id
    course_id = q.course_id
    db.session.delete(q)
    db.session.commit()
    invalidate_question_cache(major_id=major_id, course_id=course_id)
    return jsonify({'message': '删除成功'})

@api_question_bp.route('/questions/<int:id>/toggle_public', methods=['POST'])
def api_toggle_public(id):
    """切换题目的公开状态（加入/移出公共题库）"""
    user, err = _require_teacher()
    if err:
        return err
    q = Question.query.get_or_404(id)
    if q.creator_id is not None and q.creator_id != user.id:
        return jsonify({'message': '只能操作自己创建的题目'}), 403
    q.is_public = not q.is_public
    db.session.commit()
    invalidate_question_cache(major_id=q.major_id, course_id=q.course_id)
    return jsonify({'message': '已加入公共题库' if q.is_public else '已移出公共题库', 'is_public': q.is_public})

@api_question_bp.route('/questions/<int:id>/tags', methods=['POST'])
def api_add_question_tag(id):
    """v5.23 协同贴标签：创建者可为自己的题加标签；非创建教师仅可为公共题库(is_public)题加标签。幂等去重。"""
    user, err = _require_teacher()
    if err:
        return err
    q = Question.query.get_or_404(id)
    is_creator = q.creator_id is None or q.creator_id == user.id
    if not is_creator and not q.is_public:
        return jsonify({'message': '只能为自己创建或公共题库的题目贴标签'}), 403
    data = request.get_json(silent=True) or {}
    try:
        tag = _clean_tag(data.get('tag'))
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    cur = list(q.tags or [])
    if tag not in cur:
        if len(cur) >= TAG_MAX_COUNT:
            return jsonify({'message': f'标签数量已达上限（{TAG_MAX_COUNT} 个）'}), 400
        cur.append(tag)
        q.tags = cur
        db.session.commit()
        invalidate_question_cache(major_id=q.major_id, course_id=q.course_id)
    return jsonify({'message': '标签已添加', 'tags': q.tags or []})

@api_question_bp.route('/questions/<int:id>/tags/<string:tag>', methods=['DELETE'])
def api_remove_question_tag(id, tag):
    """v5.23 移除标签：仅创建者（或历史无主 NULL creator）可删。"""
    user, err = _require_teacher()
    if err:
        return err
    q = Question.query.get_or_404(id)
    if q.creator_id is not None and q.creator_id != user.id:
        return jsonify({'message': '只能移除自己创建的题目的标签'}), 403
    cur = list(q.tags or [])
    tag = (tag or '').strip()
    if tag in cur:
        cur.remove(tag)
        q.tags = cur or None
        db.session.commit()
        invalidate_question_cache(major_id=q.major_id, course_id=q.course_id)
    return jsonify({'message': '标签已移除', 'tags': q.tags or []})

@api_question_bp.route('/questions/tags', methods=['GET'])
def api_question_tag_cloud():
    """v5.23 标签云：聚合当前题库全部标签及题数，按题数降序。"""
    user, err = _require_teacher()
    if err:
        return err
    from collections import Counter
    counter = Counter()
    for (tags,) in db.session.query(Question.tags).all():
        for t in (tags or []):
            counter[t] += 1
    cloud = [{'tag': t, 'count': c} for t, c in counter.most_common()]
    return jsonify({'tags': cloud})

MAX_FILE_SIZE = 50 * 1024 * 1024

@api_question_bp.route('/upload', methods=['POST'])
def api_upload_file():
    user, err = _require_teacher()
    if err:
        return err
    if 'file' not in request.files:
        return jsonify({'error': '没有选择文件'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': '文件名不能为空'}), 400

    if not allowed_file(file.filename):
        return jsonify({'error': '文件格式不支持'}), 400

    # multipart 下 file.content_length 常为 None，用 stream 实际探测大小
    try:
        file.stream.seek(0, os.SEEK_END)
        file_size = file.stream.tell()
        file.stream.seek(0)
    except Exception:
        file_size = file.content_length or 0
    if file_size and file_size > MAX_FILE_SIZE:
        return jsonify({'error': '文件大小超过限制（最大50MB）'}), 400

    try:
        ext = file.filename.rsplit('.', 1)[1].lower()
        new_filename = str(uuid.uuid4()) + '.' + ext
        file_path = os.path.join(UPLOAD_FOLDER, new_filename)
        file.save(file_path)

        return jsonify({
            'success': True,
            'url': '/uploads/' + new_filename,
            'filename': file.filename,
            'size': file_size
        })
    except Exception:
        logger.exception("文件上传失败 filename=%s", file.filename)
        return jsonify({'error': '文件保存失败，请稍后重试'}), 500

def _clean_question_line(raw):
    """行首装饰清洗（v7.67）：剥掉 markdown 标题/引用/列表符号与成对加粗标记。

    Word 段落本就没有这些符号（空操作），但 AI 生成的练习题集是 markdown，
    不加清洗则 `**第1题【单选题】**`、`- A. 选项` 这类行匹配不上题号/选项正则。
    """
    s = str(raw if raw is not None else '').strip()
    s = re.sub(r'^(?:#{1,6}\s+|>\s*|[-*+]\s+|[*_]{1,2})+', '', s)
    s = re.sub(r'[*_]{1,2}$', '', s)
    return s.strip()


def _parse_question_lines(lines):
    """按行解析「题号/选项/答案/解析/知识点」固定格式为题块 dict 列表（v7.67 单源）。

    接收任意文本行可迭代对象：Word 导入传段落文本，练习题集→题库同步传
    markdown 行。口径只能有一份——同步端侧另写一套正则，等于把 Word 导入
    已踩过的格式坑再踩一遍。
    """
    questions = []
    current_major = ''
    current_question = {'content': '', 'options': [], 'answer': '', 'analysis': '', 'type': 'single_choice', 'difficulty': 'medium', 'major': '', 'knowledge': ''}

    for raw in lines:
        text = _clean_question_line(raw)
        if not text:
            continue

        major_match = re.match(r'【(.+?)】', text)
        if major_match:
            current_major = major_match.group(1)
            continue

        q_num_match = re.match(r'第(\d+)题', text)
        q_num_match2 = re.match(r'(\d+)\.', text)

        if q_num_match or q_num_match2:
            if current_question['content']:
                questions.append(current_question)

            current_question = {'content': '', 'options': [], 'answer': '', 'analysis': '', 'type': 'single_choice', 'difficulty': 'medium', 'major': current_major, 'knowledge': ''}

            type_match = re.search(r'【(.+?)】', text)
            if type_match:
                type_text = type_match.group(1)
                # 中文→枚举键：由事实源 LABELS 反转生成（v4.7 收敛，不再独立维护字典）
                type_map = {label: key for key, label in QUESTION_TYPE_LABELS.items()}
                current_question['type'] = type_map.get(type_text, 'single_choice')

            diff_match = re.search(r'难度[:：](.+)', text)
            if diff_match:
                diff_text = diff_match.group(1)
                diff_map = {label: key for key, label in DifficultyEnum.LABELS.items()}
                current_question['difficulty'] = diff_map.get(diff_text, 'medium')
            continue

        if text.startswith(('A.', 'B.', 'C.', 'D.', 'E.', 'F.', 'G.', 'H.', 'A、', 'B、', 'C、', 'D、')):
            option_text = re.sub(r'^[A-H][.、]', '', text).strip()
            current_question['options'].append(option_text)
            continue

        if text.startswith('答案：') or text.startswith('答案:'):
            current_question['answer'] = text.replace('答案：', '').replace('答案:', '').strip()
            continue

        if text.startswith('解析：') or text.startswith('解析:'):
            current_question['analysis'] = text.replace('解析：', '').replace('解析:', '').strip()
            continue

        # v7.56 Word 导入接知识点行（与 CSV/Excel 的「知识点」列同义，不写则留空）
        if text.startswith('知识点：') or text.startswith('知识点:'):
            current_question['knowledge'] = text.replace('知识点：', '').replace('知识点:', '').strip()
            continue

        if current_question['content']:
            current_question['content'] += '\n' + text
        else:
            current_question['content'] = text

    if current_question['content']:
        questions.append(current_question)

    return questions


def _parse_word_questions(file_storage):
    """从Word文件中提取题目数据（行解析口径见 `_parse_question_lines`）"""
    doc = Document(file_storage)
    return _parse_question_lines(para.text for para in doc.paragraphs)

def _get_or_create_major(major_name):
    """获取或创建专业"""
    major = Major.query.filter_by(name=major_name).first()
    if not major:
        major = Major(name=major_name, description=f'自动创建：{major_name}')
        db.session.add(major)
        db.session.commit()
    return major

def _get_or_create_course(course_name, major_id):
    """获取或创建课程"""
    if not course_name:
        return None
    course = Course.query.filter_by(name=course_name, major_id=major_id).first()
    if not course:
        course = Course(name=course_name, major_id=major_id,
                        description=f'自动创建：{course_name}',
                        credit=resolve_course_credit(course_name, None))
        db.session.add(course)
        db.session.commit()
    return course

@api_question_bp.route('/questions/import', methods=['POST'])
def api_import_questions():
    """导入题目API"""
    user, err = _require_teacher()
    if err:
        return err
    if 'file' not in request.files:
        return jsonify({'success': False, 'message': '请选择文件'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'success': False, 'message': '文件名不能为空'}), 400
    
    filename = file.filename
    is_word = filename.endswith(('.doc', '.docx'))
    is_excel = filename.endswith(('.xlsx', '.xls'))
    is_csv = filename.endswith('.csv')
    
    if not (is_word or is_excel or is_csv):
        return jsonify({'success': False, 'message': '不支持的文件格式，请上传CSV、Excel或Word文件'}), 400
    
    questions_data = []
    
    try:
        if is_word:
            if not HAS_DOCX:
                return jsonify({'success': False, 'message': '服务器未安装python-docx，请使用CSV或Excel格式'}), 500
            questions_data = _parse_word_questions(file)
        elif is_excel:
            if not HAS_OPENPYXL:
                return jsonify({'success': False, 'message': '服务器未安装openpyxl，请使用CSV格式'}), 500
            from openpyxl import load_workbook
            wb = load_workbook(file)
            ws = wb.active
            headers = [cell.value for cell in ws[1]]
            for row in ws.iter_rows(min_row=2):
                row_data = {}
                for i, cell in enumerate(row):
                    if i < len(headers):
                        row_data[headers[i]] = cell.value
                questions_data.append(row_data)
        else:
            file_content = file.read().decode('utf-8-sig')
            reader = csv.DictReader(file_content.splitlines())
            for row in reader:
                questions_data.append(row)
        
        success_count = 0
        failed_count = 0
        imported = []           # v7.56 记下导入的题，commit 后才能按 id 挂知识点关联
        
        for q_data in questions_data:
            try:
                content = q_data.get('content') or q_data.get('题目内容') or q_data.get('题目')
                if not content:
                    failed_count += 1
                    continue
                
                major_name = q_data.get('major') or q_data.get('专业') or q_data.get('专业名称') or '未分类'
                major = _get_or_create_major(major_name)
                
                q_type = q_data.get('type') or q_data.get('题型') or 'single_choice'
                difficulty = q_data.get('difficulty') or q_data.get('难度') or 'medium'
                answer = q_data.get('answer') or q_data.get('答案') or ''
                analysis = q_data.get('analysis') or q_data.get('解析') or ''
                options = q_data.get('options', [])
                
                if isinstance(options, list):
                    options_json = json.dumps(options, ensure_ascii=False)
                else:
                    options_json = str(options or '')
                
                course_name = q_data.get('course') or q_data.get('课程')
                course = _get_or_create_course(course_name, major.id)
                
                # v7.56 导入接知识点列：表头认 knowledge / 知识点 / 知识点标签（兼容历史模板
                # 大小写与叫法差异），Word 认「知识点：」行；没这列就是空串，旧模板不受影响。
                knowledge_val = _normalize_knowledge(
                    q_data.get('knowledge') or q_data.get('知识点') or q_data.get('知识点标签'))
                
                question = Question(
                    content=content,
                    options=options_json,
                    answer=answer,
                    analysis=analysis,
                    knowledge=knowledge_val,
                    type=q_type,
                    difficulty=difficulty,
                    major_id=major.id,
                    course_id=course.id if course else None,
                    source='manual'
                )
                db.session.add(question)
                imported.append(question)
                success_count += 1
            except Exception as e:
                failed_count += 1
        
        db.session.commit()
        
        # v7.56 导入的题同样补挂 question_knowledge_point，否则批量导的题依旧进不了
        # 掌握度/图谱/知识点抽题闭环。逐题挂、逐题 commit：批量导入里一题的脏数据
        # 不能废掉整批，异常只回滚该题那一笔挂接，已导入的题与已挂上的关联都保住。
        from api.learning_engine import (kp_linked_question_count,
                                        link_question_kps_by_names)
        for question in imported:
            if not question.knowledge:
                continue
            try:
                if link_question_kps_by_names(db.session, question, question.knowledge,
                                              major_id=question.major_id):
                    db.session.commit()
            except Exception:
                db.session.rollback()
                logger.exception("导入题目自动挂知识点失败（题目已正常导入）question=%s", question.id)
        # 口径与 AI 出题一致：报「挂上的题数」而非关联条数，只统计本次导入这批。
        # 统计失败不能把已成功的导入报成 500，回 null 与「统计过且为 0」区分开。
        try:
            kp_linked = kp_linked_question_count(db.session, [q.id for q in imported])
        except Exception:
            db.session.rollback()
            logger.exception("导入题目知识点挂接统计失败（题目已正常导入）")
            kp_linked = None
        
        invalidate_question_cache()
        
        return jsonify({
            'success': True,
            'count': success_count,
            'failed': failed_count,
            'kp_linked': kp_linked,
            'message': f'成功导入 {success_count} 道题目'
        })
    
    except Exception:
        db.session.rollback()
        logger.exception("题目导入失败 filename=%s", file.filename)
        return jsonify({'success': False, 'message': '导入失败：文件解析出错，请检查文件格式是否符合模板'}), 500

@api_question_bp.route('/questions/template/<format>')
def api_download_template(format):
    """下载题目导入模板"""
    user, err = _require_teacher()
    if err:
        return err
    fmt = format.lower()
    
    if fmt == 'word':
        if not HAS_DOCX:
            return jsonify({'success': False, 'message': '服务器未安装python-docx'}), 500
        
        doc = Document()
        
        doc.add_heading('题库导入模板', level=1)
        
        doc.add_paragraph('使用说明：')
        doc.add_paragraph('1. 每题格式：题号+题目内容（换行）选项A（换行）选项B（换行）选项C（换行）选项D（换行）答案：XXX（换行）解析：XXX')
        doc.add_paragraph('2. 题号格式：第1题、第2题、第3题... 或 1.、2.、3.')
        doc.add_paragraph('3. 选项格式：A.、B.、C.、D. 开头')
        doc.add_paragraph('4. 答案格式：答案：选项字母（如：答案：B 或 答案：AB）')
        doc.add_paragraph('5. 解析格式：解析：XXX')
        doc.add_paragraph('6. 题目类型默认：单选题（如需其他类型，请在题号后注明，如：第1题【多选题】）')
        doc.add_paragraph('7. 难度默认：中等（如需其他难度，请注明，如：难度：简单/中等/困难）')
        doc.add_paragraph('8. 专业名称：在题目前一行注明，如：【Python编程】')
        doc.add_paragraph('9. 知识点（v7.56）：在答案/解析后加一行「知识点：XXX,YYY」，名称能对上本专业已有知识点时会自动挂进知识图谱（单题最多 5 个，对不上不自动新建）')
        
        doc.add_heading('示例题目', level=2)
        
        doc.add_paragraph('【Python编程】')
        doc.add_paragraph('第1题')
        doc.add_paragraph('Python中哪个关键字用于定义函数？')
        doc.add_paragraph('A. class')
        doc.add_paragraph('B. def')
        doc.add_paragraph('C. function')
        doc.add_paragraph('D. define')
        doc.add_paragraph('答案：B')
        doc.add_paragraph('解析：def是Python中定义函数的关键字')
        doc.add_paragraph('知识点：函数定义')
        
        buf = io.BytesIO()
        doc.save(buf)
        buf.seek(0)
        
        return Response(
            buf.getvalue(),
            mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            headers={'Content-Disposition': 'attachment; filename=question_template.docx'}
        )
    
    if fmt == 'excel':
        if not HAS_OPENPYXL:
            return jsonify({'success': False, 'message': '服务器未安装openpyxl'}), 500
        
        wb = Workbook()
        ws = wb.active
        ws.append(['题目内容', '专业', '题型', '难度', '选项(JSON格式)', '答案', '解析', '课程', '知识点'])
        ws.append([
            'Python中哪个关键字用于定义函数？',
            'Python编程',
            'single_choice',
            'easy',
            '["A. class", "B. def", "C. function", "D. define"]',
            'B',
            'def是Python中定义函数的关键字',
            'Python基础',
            '函数定义,关键字'
        ])
        ws.append([
            '以下哪些是Python的内置数据类型？',
            'Python编程',
            'multiple_choice',
            'medium',
            '["A. list", "B. dict", "C. array", "D. tuple"]',
            'ABD',
            'list、dict、tuple都是Python内置数据类型',
            'Python基础'
        ])
        
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        
        return Response(
            buf.getvalue(),
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            headers={'Content-Disposition': 'attachment; filename=question_template.xlsx'}
        )
    
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['题目内容', '专业', '题型', '难度', '选项(JSON格式)', '答案', '解析', '课程', '知识点'])
    writer.writerow([
        'Python中哪个关键字用于定义函数？',
        'Python编程',
        'single_choice',
        'easy',
        '["A. class", "B. def", "C. function", "D. define"]',
        'B',
        'def是Python中定义函数的关键字',
        'Python基础',
        '函数定义,关键字'
    ])
    writer.writerow([
        '以下哪些是Python的内置数据类型？',
        'Python编程',
        'multiple_choice',
        'medium',
        '["A. list", "B. dict", "C. array", "D. tuple"]',
        'ABD',
        'list、dict、tuple都是Python内置数据类型',
        'Python基础'
    ])
    
    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype='text/csv; charset=utf-8-sig',
        headers={'Content-Disposition': 'attachment; filename=question_template.csv'}
    )