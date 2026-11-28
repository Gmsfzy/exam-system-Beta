# -*- coding: utf-8 -*-
"""v7.47 主数据跨模块互通（阶段1：考试侧读端不再屏蔽自我学习容器 + 写端护栏）。

被测事实：
- api/major_routes.py / api/course_routes.py 此前用硬编码字符串把「自由学习空间」
  从专业/课程列表里过滤掉，自我学习新增的课程/专业在考试等模块看不见；
- 现改为全量返回 + origin 标记，容器名收敛到 utils.namespace 单一来源；
- 配套护栏：容器专业禁改名/禁删除/禁重名新建（改名会让学习侧重建第二个容器造成
  资产分裂，删除会沿 Major.courses→Course.chapters 级联掉整片知识点）；
- 删除专业/课程前先数引用（此前只在 PG 侧撞 IntegrityError 变 500，SQLite 侧留孤儿）。
"""
import datetime as dt

import jwt
import pytest

from database import db
from database.models import (Major, Course, Chapter, KnowledgePoint, Question,
                             Exam, ExamQuestion, LearningPath, PlanSubject, User)


# ───────────────────── 夹具 ─────────────────────

@pytest.fixture()
def live():
    """真实应用的 test_client（路由已注册），库走 conftest 的会话临时文件。"""
    import app as prod
    from utils import security as sec

    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    if sec.limiter is not None:
        sec.limiter.enabled = False
    with prod.app.app_context():
        db.create_all()
        yield prod.app
        db.session.remove()


@pytest.fixture(autouse=True)
def _isolate_cache(live, monkeypatch):
    """缓存不是被测目标，且 MAJORS/COURSES 是全局 key —— 打桩避免污染在线服务缓存。"""
    import api.major_routes as mr
    import api.course_routes as cr

    for mod in (mr, cr):
        monkeypatch.setattr(mod, 'get_cache', lambda key: None)
        monkeypatch.setattr(mod, 'set_cache', lambda key, value, expires=None: None)


def _headers(user_id):
    from config import Config
    token = jwt.encode({'user_id': user_id,
                        'iat': int(dt.datetime.now(dt.timezone.utc).timestamp())},
                       Config.SECRET_KEY, algorithm='HS256')
    return {'Authorization': f'Bearer {token}'}


def _mk_user(username, role='teacher'):
    u = User(username=username, role=role)
    u.set_password('cat-pw')
    db.session.add(u)
    db.session.commit()
    return u


def _mk_major(name, description=None):
    m = Major(name=name, description=description)
    db.session.add(m)
    db.session.commit()
    return m


def _mk_container():
    """复刻学习侧代建的容器：专业→课程→章节→知识点。"""
    from utils.namespace import SELF_LEARN_MAJOR_NAME, SELF_LEARN_DESC_TOPIC, TOPIC_CHAPTER_NAME
    major = _mk_major(SELF_LEARN_MAJOR_NAME, SELF_LEARN_DESC_TOPIC)
    course = Course(name='数据结构速览', major_id=major.id, credit=2.0)
    db.session.add(course)
    db.session.commit()
    chapter = Chapter(name=TOPIC_CHAPTER_NAME, course_id=course.id, order_num=1)
    db.session.add(chapter)
    db.session.commit()
    db.session.add(KnowledgePoint(chapter_id=chapter.id, name='二叉树遍历'))
    db.session.commit()
    return major, course, chapter


# ───────────────────── A 组：读端互通可见 ─────────────────────

def test_container_major_now_visible_in_exam_catalog(live):
    """核心诉求：自我学习新增的专业/课程要直接出现在考试侧列表里。"""
    u = _mk_user('cat_t1')
    _mk_major('计算机科学与技术')
    _mk_container()

    r = live.test_client().get('/api/majors', headers=_headers(u.id))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    names = [m['name'] for m in body]
    assert '自由学习空间' in names, f'容器专业仍被屏蔽：{names}'
    row = [m for m in body if m['name'] == '自由学习空间'][0]
    assert row['origin'] == 'self_learn'
    assert [m for m in body if m['name'] == '计算机科学与技术'][0]['origin'] == 'real'


def test_majors_sorted_real_first_and_counted(live):
    """分组可见依赖排序：真实专业在前、容器置底，courses/questions 计数一次取齐。"""
    u = _mk_user('cat_t2')
    real = _mk_major('网络工程')
    db.session.add(Question(content='1+1?', answer='2', type='single',
                            difficulty='easy', major_id=real.id))
    db.session.commit()
    _mk_container()

    body = live.test_client().get('/api/majors', headers=_headers(u.id)).get_json()
    assert body[-1]['name'] == '自由学习空间', '容器必须排在末尾，前端才能默认收起'
    net = [m for m in body if m['name'] == '网络工程'][0]
    assert net['courses_count'] == 0 and net['questions_count'] == 1
    # 库是会话级的，前面用例也建过容器，按本次的 id 定位
    box = [m for m in body if m['name'] == '自由学习空间'][-1]
    assert box['courses_count'] == 1


def test_courses_list_carries_origin_and_major_name(live):
    """课程侧同样放开，并带上归属专业名，供前端在考试目录里标注来源。"""
    u = _mk_user('cat_t3')
    real = _mk_major('软件工程')
    db.session.add(Course(name='数据库原理', major_id=real.id, credit=4.0))
    db.session.commit()
    _mk_container()

    body = live.test_client().get('/api/courses', headers=_headers(u.id)).get_json()
    by_name = {c['name']: c for c in body}
    assert '数据结构速览' in by_name, f'容器课程仍被屏蔽：{list(by_name)}'
    assert by_name['数据结构速览']['origin'] == 'self_learn'
    assert by_name['数据结构速览']['major_name'] == '自由学习空间'
    assert by_name['数据库原理']['origin'] == 'real'
    assert by_name['数据库原理']['major_name'] == '软件工程'
    assert [c['name'] for c in body].index('数据库原理') < [c['name'] for c in body].index('数据结构速览')


def test_courses_queryable_by_container_major_id(live):
    """按 major_id 直查一直是通的，锁死这条行为，避免后续为分组又加回过滤。"""
    u = _mk_user('cat_t4')
    container, course, _ = _mk_container()

    body = live.test_client().get(f'/api/courses?major_id={container.id}',
                                  headers=_headers(u.id)).get_json()
    assert [c['id'] for c in body] == [course.id]
    assert body[0]['origin'] == 'self_learn'


def test_stale_cache_shape_is_recomputed(live, monkeypatch):
    """上线瞬间 Redis 里还是无 origin 的旧形状，不能原样吐给前端。"""
    import api.major_routes as mr
    u = _mk_user('cat_t5')
    _mk_major('旧缓存专业')
    monkeypatch.setattr(mr, 'get_cache', lambda key: [{'id': 99, 'name': '旧行', 'description': None}])

    body = live.test_client().get('/api/majors', headers=_headers(u.id)).get_json()
    assert '旧行' not in [m['name'] for m in body]
    assert body and all('origin' in m for m in body)


# ───────────────────── B 组：容器命名收敛与写端护栏 ─────────────────────

def test_guardrail_keys_on_constant_not_literal(live, monkeypatch):
    """改名不再静默失效：护栏认 utils.namespace 的常量，而不是源码里的字面量。"""
    import utils.namespace as ns
    monkeypatch.setattr(ns, 'SELF_LEARN_MAJOR_NAME', '换名后的容器')
    u = _mk_user('cat_t6')
    container = _mk_major('换名后的容器')

    body = live.test_client().get('/api/majors', headers=_headers(u.id)).get_json()
    row = [m for m in body if m['id'] == container.id][0]
    assert row['origin'] == 'self_learn'
    r = live.test_client().delete(f'/api/majors/{container.id}', headers=_headers(u.id))
    assert r.status_code == 400, r.get_json()


def test_container_major_rename_and_delete_blocked(live):
    """改名会让学习侧再建一个新容器（资产分裂），删除会级联掉 4 门课程/知识点。"""
    u = _mk_user('cat_t7')
    container, course, chapter = _mk_container()
    c = live.test_client()

    r = c.put(f'/api/majors/{container.id}', json={'name': '我改名了'}, headers=_headers(u.id))
    assert r.status_code == 400, r.get_json()
    assert db.session.get(Major, container.id).name == '自由学习空间'

    r = c.delete(f'/api/majors/{container.id}', headers=_headers(u.id))
    assert r.status_code == 400, r.get_json()
    # 关键：被拒之后学习资产一条都没少
    assert Course.query.filter_by(major_id=container.id).count() == 1
    assert KnowledgePoint.query.filter_by(chapter_id=chapter.id).count() == 1


def test_manual_major_cannot_collide_with_container_name(live):
    u = _mk_user('cat_t8')
    _mk_container()
    before = Major.query.filter_by(name='自由学习空间').count()

    r = live.test_client().post('/api/majors', json={'name': '自由学习空间'},
                                headers=_headers(u.id))
    assert r.status_code == 400, r.get_json()
    # 会话库会累积历史容器，只断言「没再加进一个」
    assert Major.query.filter_by(name='自由学习空间').count() == before


def test_delete_major_blocked_by_courses_and_paths(live):
    """Major.courses 是 cascade='all, delete-orphan'，只查题目数拦不住级联删课。"""
    u = _mk_user('cat_t9')
    major = _mk_major('数学')
    course = Course(name='高等数学', major_id=major.id, credit=5.0)
    db.session.add(course)
    db.session.commit()
    c = live.test_client()

    r = c.delete(f'/api/majors/{major.id}', headers=_headers(u.id))
    assert r.status_code == 400, r.get_json()
    assert '课程' in r.get_json()['message']
    assert Course.query.get(course.id) is not None, '被拦下却把课程级联删了'

    db.session.delete(course)
    db.session.commit()
    db.session.add(LearningPath(major_id=major.id, title='路径A'))
    db.session.commit()
    r = c.delete(f'/api/majors/{major.id}', headers=_headers(u.id))
    assert r.status_code == 400 and '学习路径' in r.get_json()['message']

    db.session.query(LearningPath).delete()
    db.session.commit()
    assert c.delete(f'/api/majors/{major.id}', headers=_headers(u.id)).status_code == 200
    assert Major.query.get(major.id) is None


def test_delete_course_blocked_by_each_reference_kind(live):
    """此前删课无任何引用检查：PG 撞外键 500，SQLite 留孤儿引用。"""
    from homework.models import Homework
    u = _mk_user('cat_t10')
    major = _mk_major('物理')
    c = live.test_client()
    h = _headers(u.id)

    # 1) 只有章节、章节下有知识点 → 拦
    c1 = Course(name='力学', major_id=major.id, credit=3.0)
    db.session.add(c1)
    db.session.commit()
    ch = Chapter(name='牛顿定律', course_id=c1.id, order_num=1)
    db.session.add(ch)
    db.session.commit()
    db.session.add(KnowledgePoint(chapter_id=ch.id, name='惯性'))
    db.session.commit()
    r = c.delete(f'/api/courses/{c1.id}', headers=h)
    assert r.status_code == 400 and '知识点' in r.get_json()['message']

    # 2) 被考试引用 → 拦
    c2 = Course(name='光学', major_id=major.id, credit=2.0)
    db.session.add(c2)
    db.session.commit()
    db.session.add(Exam(title='期中', creator_id=u.id, duration=60,
                        start_time=dt.datetime(2026, 11, 1, 9, 0),
                        end_time=dt.datetime(2026, 11, 1, 10, 0),
                        course_id=c2.id))
    db.session.commit()
    r = c.delete(f'/api/courses/{c2.id}', headers=h)
    assert r.status_code == 400 and '考试' in r.get_json()['message']

    # 3) 被作业引用 → 拦
    c3 = Course(name='电磁学', major_id=major.id, credit=2.0)
    db.session.add(c3)
    db.session.commit()
    db.session.add(Homework(title='作业1', teacher_id=u.id, course_id=c3.id))
    db.session.commit()
    r = c.delete(f'/api/courses/{c3.id}', headers=h)
    assert r.status_code == 400 and '作业' in r.get_json()['message']

    # 4) 空课程（章节里没有知识点）→ 放行，cascade 删空章节是安全的
    c4 = Course(name='热学', major_id=major.id, credit=1.0)
    db.session.add(c4)
    db.session.commit()
    db.session.add(Chapter(name='热力学定律', course_id=c4.id, order_num=1))
    db.session.commit()
    assert c.delete(f'/api/courses/{c4.id}', headers=h).status_code == 200
    assert Course.query.get(c4.id) is None
    assert Chapter.query.filter_by(course_id=c4.id).count() == 0
    # 被引用的三门仍在
    assert Course.query.filter(Course.id.in_([c1.id, c2.id, c3.id])).count() == 3


# ───────────────────── C 组：专→课→章级联校验 ─────────────────────

def _mk_tree(major_name='数据结构', course_name='图与树'):
    """建一套完整目录（专业→课程→两个章节），返回 (major, course, ch_a, ch_b)。"""
    major = _mk_major(major_name)
    course = Course(name=course_name, major_id=major.id, credit=3.0)
    db.session.add(course)
    db.session.commit()
    ch_a = Chapter(name='遍历', course_id=course.id, order_num=1)
    ch_b = Chapter(name='最短路', course_id=course.id, order_num=2)
    db.session.add_all([ch_a, ch_b])
    db.session.commit()
    return major, course, ch_a, ch_b


def _mk_question(major, course, chapter, content, qtype='single_choice'):
    q = Question(content=content, answer='A', type=qtype, difficulty='easy',
                 major_id=major.id, course_id=course.id, chapter_id=chapter.id)
    db.session.add(q)
    db.session.commit()
    return q


def test_scope_backfills_upstream_levels(live):
    """只选到章节也能拿到所属课程与专业，下游不必重复查库。"""
    from utils.catalog_scope import normalize_scope
    major, course, ch_a, _ = _mk_tree()
    scope = normalize_scope(chapter_id=ch_a.id)
    assert scope == {'major_id': major.id, 'course_id': course.id, 'chapter_id': ch_a.id}


def test_scope_rejects_cross_branch_combination(live):
    """课程与专业、章节与课程互不相干时必须报错，不能默默按错的一层取题。"""
    from utils.catalog_scope import normalize_scope
    m1, c1, ch1, _ = _mk_tree('编译原理', '语法分析')
    m2, c2, _, _ = _mk_tree('操作系统', '进程调度')

    with pytest.raises(ValueError) as e:
        normalize_scope(major_id=m2.id, course_id=c1.id)
    assert '不属于该专业' in str(e.value)

    with pytest.raises(ValueError) as e:
        normalize_scope(course_id=c2.id, chapter_id=ch1.id)
    assert '不属于该课程' in str(e.value)


def test_scope_rejects_missing_rows_and_garbage(live):
    from utils.catalog_scope import normalize_scope
    major, course, _, _ = _mk_tree('计算机网络')
    with pytest.raises(ValueError):
        normalize_scope(course_id=999999)
    with pytest.raises(ValueError):
        normalize_scope(chapter_id=999999)
    with pytest.raises(ValueError):
        normalize_scope(major_id=999999)
    with pytest.raises(ValueError):
        normalize_scope(course_id='abc')


def test_scope_treats_blanks_as_unlimited(live):
    from utils.catalog_scope import normalize_scope
    assert normalize_scope(None, '', None) == {'major_id': None, 'course_id': None, 'chapter_id': None}
    assert normalize_scope(major_id='0') == {'major_id': None, 'course_id': None, 'chapter_id': None}


# ───────────────────── D 组：考试/作业接上级联作用域 ─────────────────────

def _mk_exam(user, title='作域考试'):
    e = Exam(title=title, creator_id=user.id, duration=60,
             start_time=dt.datetime(2026, 12, 1, 9, 0),
             end_time=dt.datetime(2026, 12, 1, 10, 0))
    db.session.add(e)
    db.session.commit()
    return e


def test_smart_composition_scopes_to_chapter_and_course(live):
    """章节/课程选择真正决抽题范围，不再只能按专业。"""
    u = _mk_user('sc_t1')
    major, course, ch_a, ch_b = _mk_tree('数据结构', '线性表')
    for i in range(2):
        _mk_question(major, course, ch_a, f'遍历{i}')
    for i in range(3):
        _mk_question(major, course, ch_b, f'最短路{i}')
    c = live.test_client()
    h = _headers(u.id)

    e1 = _mk_exam(u, '章内卷')
    r = c.post(f'/api/exams/{e1.id}/smart_composition',
               json={'chapter_id': ch_a.id, 'type_single_choice': 5}, headers=h)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['added'] == 2, r.get_json()

    e2 = _mk_exam(u, '课内卷')
    r = c.post(f'/api/exams/{e2.id}/smart_composition',
               json={'course_id': course.id, 'type_single_choice': 9}, headers=h)
    assert r.get_json()['added'] == 5, r.get_json()

    e3 = _mk_exam(u, '反推专业')
    r = c.post(f'/api/exams/{e3.id}/smart_composition',
               json={'chapter_id': ch_b.id, 'type_single_choice': 9}, headers=h)
    assert r.get_json()['added'] == 3, r.get_json()


def test_smart_composition_falls_back_when_scope_has_no_questions(live):
    """存量题目大多只挂专业没挂课程：选了空课程不能直接抽不出题。"""
    u = _mk_user('sc_t2')
    major, course, ch_a, _ = _mk_tree('数据库系统', '事务')
    # 题目只挂专业，不挂课程/章节（复现存量数据形状）
    for i in range(3):
        q = Question(content=f'只挂专业{i}', answer='A', type='single_choice',
                     difficulty='easy', major_id=major.id)
        db.session.add(q)
    db.session.commit()

    e = _mk_exam(u)
    r = live.test_client().post(f'/api/exams/{e.id}/smart_composition',
                                json={'course_id': course.id, 'type_single_choice': 3},
                                headers=_headers(u.id))
    body = r.get_json()
    assert r.status_code == 200, body
    assert body['added'] == 3, body
    assert any('回落到该专业' in w for w in body['warnings']), body['warnings']


def test_smart_composition_rejects_inconsistent_scope(live):
    u = _mk_user('sc_t3')
    m1, c1, _, _ = _mk_tree('人工智能', '搜索')
    m2, c2, _, _ = _mk_tree('软件工程', '需求')
    e = _mk_exam(u)

    r = live.test_client().post(f'/api/exams/{e.id}/smart_composition',
                                json={'major_id': m2.id, 'course_id': c1.id},
                                headers=_headers(u.id))
    assert r.status_code == 400, r.get_json()
    assert '不属于该专业' in r.get_json()['message']
    assert ExamQuestion.query.filter_by(exam_id=e.id).count() == 0


def test_homework_random_questions_uses_shared_scope_check(live):
    """作业抽题同样走统一校验，并按最具体的一级取题。"""
    u = _mk_user('sc_t4')
    major, course, ch_a, ch_b = _mk_tree('离散数学', '图论')
    _mk_question(major, course, ch_a, '章节题A')
    for i in range(2):
        _mk_question(major, course, ch_b, f'另一章{i}')
    c = live.test_client()
    h = _headers(u.id)

    r = c.get(f'/api/homeworks/random_questions?chapter_id={ch_a.id}&count=5', headers=h)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['available'] == 1, r.get_json()
    assert r.get_json()['items'][0]['content'] == '章节题A'

    r = c.get(f'/api/homeworks/random_questions?major_id={major.id}&course_id={ch_b.id}', headers=h)
    assert r.status_code == 400, r.get_json()

    r = c.get('/api/homeworks/random_questions?course_id=999999', headers=h)
    assert r.status_code == 400 and '课程' in r.get_json()['message']


def test_homework_course_field_shares_the_same_validation(live):
    from homework.routes import _apply_common_fields
    from homework.models import Homework
    u = _mk_user('sc_t5')
    major, course, _, _ = _mk_tree('线性代数')
    hw = Homework(title='作用域作业', teacher_id=u.id)

    assert _apply_common_fields(hw, {'course_id': 999999}) == '所选课程不存在'
    assert _apply_common_fields(hw, {'course_id': 'abc'}) == '课程须为整数或留空'
    assert _apply_common_fields(hw, {'course_id': course.id}) is None
    assert hw.course_id == course.id
    assert _apply_common_fields(hw, {'course_id': ''}) is None
    assert hw.course_id is None


# ─────────────────── E 组：规划仓学科 ↔ 教学侧专业映射 ───────────────────

def _mk_subject(name, owner=None, major_id=None, category='university', is_builtin=False):
    s = PlanSubject(name=name, category=category,
                    owner_id=owner.id if owner else None,
                    major_id=major_id, is_builtin=is_builtin)
    db.session.add(s)
    db.session.commit()
    return s


def test_plan_subject_list_exposes_mapping_and_suggestion(live):
    """规划仓要看得见他模块共用的专业：已映射的回显名字/课程数，未映射的给同名建议。"""
    u = _mk_user('map_t1')
    major = _mk_major('物联网工程E1')
    for i in range(2):
        db.session.add(Course(name=f'传感网E1-{i}', major_id=major.id, credit=3.0))
    db.session.commit()
    _mk_subject('嵌入式系统E1', owner=u, major_id=major.id)
    _mk_subject('物联网工程E1', owner=u)

    body = live.test_client().get(
        '/api/learning/plan-templates/subjects?category=university',
        headers=_headers(u.id)).get_json()
    by_name = {s['name']: s for s in body}
    assert by_name['嵌入式系统E1']['major_id'] == major.id
    assert by_name['嵌入式系统E1']['major_name'] == '物联网工程E1'
    assert by_name['嵌入式系统E1']['major_courses'] == 2
    assert by_name['物联网工程E1']['major_id'] is None
    assert by_name['物联网工程E1']['suggested_major_id'] == major.id
    assert by_name['物联网工程E1']['suggested_major_name'] == '物联网工程E1'


def test_plan_subject_create_autolinks_unique_same_name(live):
    """同名就自动接上——这是「自我学习新增的专业课程直接同步到规划仓」的落点。"""
    u = _mk_user('map_t2')
    major = _mk_major('区块链工程E2')
    db.session.add(Course(name='共识机制E2', major_id=major.id, credit=2.0))
    db.session.commit()

    r = live.test_client().post('/api/learning/plan-templates/subjects',
                                json={'name': '区块链工程E2', 'category': 'university'},
                                headers=_headers(u.id))
    body = r.get_json()
    assert r.status_code == 201, body
    assert body['major_id'] == major.id and body['major_name'] == '区块链工程E2'
    assert body['major_courses'] == 1
    assert '已关联专业' in body['message']
    assert db.session.get(PlanSubject, body['id']).major_id == major.id


def test_plan_subject_create_does_not_guess_ambiguous_name(live):
    """major.name 只在 department_id 内唯一：两个同名专业时不猜归属。"""
    u = _mk_user('map_t3')
    _mk_major('编译原理E3')
    _mk_major('编译原理E3')

    r = live.test_client().post('/api/learning/plan-templates/subjects',
                                json={'name': '编译原理E3', 'category': 'university'},
                                headers=_headers(u.id))
    body = r.get_json()
    assert r.status_code == 201, body
    assert body['major_id'] is None, body

    rows = live.test_client().get(
        '/api/learning/plan-templates/subjects?category=university',
        headers=_headers(u.id)).get_json()
    row = [x for x in rows if x['name'] == '编译原理E3'][0]
    assert row['suggested_major_id'] is None and row['suggested_major_name'] is None


def test_bind_major_validates_and_unbinds(live):
    u = _mk_user('map_t4')
    major = _mk_major('软件工程E4')
    db.session.add(Course(name='需求分析E4', major_id=major.id, credit=4.0))
    db.session.commit()
    subj = _mk_subject('软工E4', owner=u)
    c = live.test_client()
    h = _headers(u.id)

    r = c.put(f'/api/learning/plan-templates/subjects/{subj.id}/major', json={'major_id': 999999}, headers=h)
    assert r.status_code == 400 and '专业不存在' in r.get_json()['message']
    r = c.put(f'/api/learning/plan-templates/subjects/{subj.id}/major', json={'major_id': 'abc'}, headers=h)
    assert r.status_code == 400 and r.get_json()['message'] == '专业须为整数或留空'

    r = c.put(f'/api/learning/plan-templates/subjects/{subj.id}/major', json={'major_id': major.id}, headers=h)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['major_name'] == '软件工程E4' and r.get_json()['major_courses'] == 1
    assert db.session.get(PlanSubject, subj.id).major_id == major.id

    r = c.put(f'/api/learning/plan-templates/subjects/{subj.id}/major', json={'major_id': ''}, headers=h)
    assert r.status_code == 200 and r.get_json()['major_id'] is None
    assert db.session.get(PlanSubject, subj.id).major_id is None


def test_bind_major_permission_matrix(live):
    """内置学科只能教师改，自建学科只能本人改。"""
    teacher = _mk_user('map_t5', 'teacher')
    owner = _mk_user('map_t6', 'student')
    other = _mk_user('map_t7', 'student')
    major = _mk_major('网络空间安全E5')
    builtin = _mk_subject('数学E5', is_builtin=True)
    mine = _mk_subject('我的学科E5', owner=owner)
    c = live.test_client()

    r = c.put(f'/api/learning/plan-templates/subjects/{builtin.id}/major',
              json={'major_id': major.id}, headers=_headers(other.id))
    assert r.status_code == 403 and '教师' in r.get_json()['message']
    r = c.put(f'/api/learning/plan-templates/subjects/{builtin.id}/major',
              json={'major_id': major.id}, headers=_headers(teacher.id))
    assert r.status_code == 200, r.get_json()

    assert c.put(f'/api/learning/plan-templates/subjects/{mine.id}/major',
                 json={'major_id': major.id},
                 headers=_headers(other.id)).status_code == 403
    assert c.put(f'/api/learning/plan-templates/subjects/{mine.id}/major',
                 json={'major_id': major.id},
                 headers=_headers(owner.id)).status_code == 200
    assert c.put('/api/learning/plan-templates/subjects/999999/major',
                 json={'major_id': major.id},
                 headers=_headers(teacher.id)).status_code == 404


def test_delete_major_blocked_by_plan_subject(live):
    """新增的引用面必须进护栏：否则删专业在 PG 侧 500、镜像侧留悬挂映射。"""
    u = _mk_user('map_t8')
    major = _mk_major('信息安全E6')
    subj = _mk_subject('安全入门E6', owner=u, major_id=major.id)
    c = live.test_client()
    h = _headers(u.id)

    r = c.delete(f'/api/majors/{major.id}', headers=h)
    assert r.status_code == 400 and '规划学科' in r.get_json()['message']
    assert Major.query.get(major.id) is not None

    assert c.delete(f'/api/learning/plan-templates/subjects/{subj.id}', headers=h).status_code == 200
    assert c.delete(f'/api/majors/{major.id}', headers=h).status_code == 200
    assert Major.query.get(major.id) is None
