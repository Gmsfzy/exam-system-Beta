# -*- coding: utf-8 -*-
"""v7.65 结课归档回归：「资料空间」新增结课页，双门槛自动判定 + 本程资料随课归集。

AskUserQuestion 四项拍板（全选推荐项）：
  ① 结课判定 = 双门槛：本人有掌握度记录的 KP 原始 level 全 ≥ eng.MASTERED_LEVEL(80)
     算学完；可计入考核（考试已发布 + 作业已批改）平均得分率 ≥ COURSE_PASS_RATIO(0.6)
     算及格。零新表零迁移——结课是既有事实的派生结论，不是新事实。
  ② 入口 = 新页 /learning/completed-courses 挂「资料空间」组；
  ③ 资料归档 = 走 knowledge_point_id → Chapter.course_id 反查自动归集，未挂落「未归类」；
  ④ 档案内容 = 课程卡+摘要 / KP 明细 / 本程资料 / 导出 Markdown 落 StudyMaterial。

掌握度判"学完"用原始 level 而非 decayed_level：结课是历史事实，不因遗忘被退课；
页面另下发衰减后的当前水位。

后端走 conftest 会话临时库（绝不触碰 instance/exam_system.db）；
静态门用 git show 反向验牙，基线钉死本版接线前提交 BASE（不能用浮动 HEAD——
代码提交后 CI 的 HEAD 已含新接线，对 HEAD 验牙必红，CI run #42/#43 即此根因）。
"""
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# v7.64 docs 收尾提交：v7.65 接线前最后一个提交点，验牙基线钉死于此
BASE = 'ae86ed6'


# ── 后端功能（HTTP 层，真实 app + test_client）──────────────────

def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _register(client, username, role='student'):
    r = client.post('/api/register', json={
        'username': username, 'password': 'cc65-pw-123', 'role': role})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    return body['token'], body['user']


@pytest.fixture(scope='module')
def ctx():
    import app as prod
    from database import db

    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    from utils import security as sec
    if sec.limiter is not None:
        sec.limiter.enabled = False

    with prod.app.app_context():
        import database.models  # noqa: F401
        import homework.models  # noqa: F401
        db.create_all()
        yield {'c': prod.app.test_client(), 'app': prod.app}
        db.session.remove()


def _seed_course(tag, kp_n=2):
    """专业→课程→章节→KP×n + 一名教师，返回命名空间 dict（app context 内调用）。"""
    from database import db
    from database.models import Chapter, Course, KnowledgePoint, Major, User

    major = Major(name=f'结课专业{tag}')
    course = Course(name=f'结课课程{tag}', major=major)
    chapter = Chapter(name=f'章节{tag}', course=course)
    kps = [KnowledgePoint(name=f'知识点{tag}{i}', chapter=chapter) for i in range(kp_n)]
    teacher = User(username=f'cc65_t{tag}', role='teacher')
    teacher.set_password('t-pw')
    db.session.add_all([major, course, chapter, teacher] + kps)
    db.session.commit()
    return {'major': major, 'course': course, 'chapter': chapter, 'kps': kps,
            'teacher': teacher}


def _mastery(uid, kp_ids, level, days_ago=0):
    """upsert 写法：同 (user, kp) 只应有一行，二次设定走更新避免唯一约束炸。"""
    from database import db
    from database.models import KnowledgeMastery
    from utils.timeutil import utcnow
    from datetime import timedelta
    now = utcnow() - timedelta(days=days_ago)
    for k in kp_ids:
        m = KnowledgeMastery.query.filter_by(user_id=uid, knowledge_point_id=k).first()
        if m:
            m.level, m.last_verified_at = level, now
        else:
            db.session.add(KnowledgeMastery(user_id=uid, knowledge_point_id=k,
                                            level=level, last_verified_at=now))
    db.session.commit()


def _exam_result(teacher, course, sid, score, total, published=True, status='published'):
    from database import db
    from database.models import Exam, Result
    from utils.timeutil import utcnow
    e = Exam(title=f'{course.name}期末考', start_time=utcnow(), end_time=utcnow(),
             duration=90, status=status, creator_id=teacher.id, course_id=course.id,
             results_published=published)
    db.session.add(e)
    db.session.commit()
    if score is not None:
        db.session.add(Result(exam_id=e.id, student_id=sid, score=score,
                              total_score=total, submitted_at=utcnow()))
        db.session.commit()
    return e


def _homework_grade(teacher, course, sid, total, max_score, graded=True, hw_status='published'):
    from database import db
    from homework.models import Homework, HomeworkSubmission, SubmissionStatusEnum
    from utils.timeutil import utcnow
    hw = Homework(title=f'{course.name}第1次作业', teacher_id=teacher.id,
                  course_id=course.id, status=hw_status)
    db.session.add(hw)
    db.session.commit()
    sub = HomeworkSubmission(homework_id=hw.id, student_id=sid,
                             status=SubmissionStatusEnum.GRADED if graded
                             else SubmissionStatusEnum.SUBMITTED,
                             submitted_at=utcnow())
    if graded:
        sub.total_score, sub.max_score, sub.graded_at = total, max_score, utcnow()
    db.session.add(sub)
    db.session.commit()
    return hw


def _find(body, course_id):
    for c in body['completed'] + body['pending']:
        if c['course_id'] == course_id:
            return c
    return None


def test_dual_gate_completed(ctx):
    """双门槛全过 → completed，指标随行下发。"""
    c = ctx['c']
    tok, me = _register(c, 'cc65_pass')
    ns = _seed_course('P')
    _mastery(me['id'], [k.id for k in ns['kps']], 85.0)
    _exam_result(ns['teacher'], ns['course'], me['id'], 70, 100)
    body = c.get('/api/learning/completed-courses', headers=_auth(tok)).get_json()
    row = _find(body, ns['course'].id)
    assert row, f'课程未出现：{body}'
    assert row['completed'] and row['done_ok'] and row['pass_ok']
    assert row['kp_learned'] == 2 and row['kp_unmet'] == 0
    assert abs(row['pass_ratio'] - 0.7) < 1e-6
    assert body['totals']['completed'] >= 1
    assert body['mastery_line'] == 80 and body['pass_line'] == 0.6


def test_mastery_unmet_goes_pending(ctx):
    """一个 KP 原始 50 < 80 → pending，gaps 指出未达标个数。"""
    c = ctx['c']
    tok, me = _register(c, 'cc65_mastery')
    ns = _seed_course('M')
    _mastery(me['id'], [ns['kps'][0].id], 85.0)
    _mastery(me['id'], [ns['kps'][1].id], 50.0)
    _exam_result(ns['teacher'], ns['course'], me['id'], 90, 100)
    body = c.get('/api/learning/completed-courses', headers=_auth(tok)).get_json()
    row = _find(body, ns['course'].id)
    assert not row['completed'] and not row['done_ok'] and row['pass_ok']
    assert row['kp_unmet'] == 1
    assert any('未达' in g and '掌握' in g for g in row['gaps']), row['gaps']


def test_unpublished_exam_excluded(ctx):
    """成绩未发布（results_published=False）不判及格——不用学生看不到的数据判学生。"""
    c = ctx['c']
    tok, me = _register(c, 'cc65_unpub')
    ns = _seed_course('U')
    _mastery(me['id'], [k.id for k in ns['kps']], 90.0)
    _exam_result(ns['teacher'], ns['course'], me['id'], 95, 100, published=False)
    body = c.get('/api/learning/completed-courses', headers=_auth(tok)).get_json()
    row = _find(body, ns['course'].id)
    assert row['grade_count'] == 0 and row['pass_ratio'] is None
    assert not row['completed']
    assert any('没有可计入' in g for g in row['gaps']), row['gaps']


def test_draft_homework_and_ungraded_excluded(ctx):
    """草稿作业、未批改（submitted）提交都不计入；已批改的照常计入并撑过及格线。"""
    c = ctx['c']
    tok, me = _register(c, 'cc65_hw')
    ns = _seed_course('H')
    _mastery(me['id'], [k.id for k in ns['kps']], 88.0)
    _homework_grade(ns['teacher'], ns['course'], me['id'], 8, 10, hw_status='draft')
    _homework_grade(ns['teacher'], ns['course'], me['id'], 9, 10, graded=False)
    _homework_grade(ns['teacher'], ns['course'], me['id'], 8, 10)   # 唯一可计入：0.8
    body = c.get('/api/learning/completed-courses', headers=_auth(tok)).get_json()
    row = _find(body, ns['course'].id)
    assert row['grade_count'] == 1
    assert abs(row['pass_ratio'] - 0.8) < 1e-6
    assert row['completed']


def test_low_avg_pending(ctx):
    """平均得分率 0.4 < 0.6 → pending 且 gaps 报具体百分比。"""
    c = ctx['c']
    tok, me = _register(c, 'cc65_low')
    ns = _seed_course('L')
    _mastery(me['id'], [k.id for k in ns['kps']], 95.0)
    _exam_result(ns['teacher'], ns['course'], me['id'], 50, 100)
    _homework_grade(ns['teacher'], ns['course'], me['id'], 3, 10)
    body = c.get('/api/learning/completed-courses', headers=_auth(tok)).get_json()
    row = _find(body, ns['course'].id)
    assert row['done_ok'] and not row['pass_ok'] and not row['completed']
    assert any('平均得分率' in g for g in row['gaps']), row['gaps']


def test_decay_keeps_completion(ctx):
    """一年前达标、当前水位已衰减：结课仍成立（历史事实），但 mastery_avg 展示衰减后值。"""
    c = ctx['c']
    tok, me = _register(c, 'cc65_decay')
    ns = _seed_course('D')
    _mastery(me['id'], [k.id for k in ns['kps']], 90.0, days_ago=365)
    _exam_result(ns['teacher'], ns['course'], me['id'], 80, 100)
    body = c.get('/api/learning/completed-courses', headers=_auth(tok)).get_json()
    row = _find(body, ns['course'].id)
    assert row['completed'] and row['done_ok']
    assert row['mastery_avg'] < 90, f'展示水位应已衰减：{row["mastery_avg"]}'


def test_detail_and_material_grouping(ctx):
    """详情四块齐全：资料按 KP 链归集本程份数；未挂 KP 的进 untagged 而非课程。"""
    c = ctx['c']
    tok, me = _register(c, 'cc65_detail')
    ns = _seed_course('X', kp_n=3)
    _mastery(me['id'], [k.id for k in ns['kps']], 85.0)
    _exam_result(ns['teacher'], ns['course'], me['id'], 75, 100)
    from database import db
    from database.models import StudyMaterial
    db.session.add_all([
        StudyMaterial(user_id=me['id'], kind='lecture', title='本程讲义X',
                      content='a', knowledge_point_id=ns['kps'][0].id),
        StudyMaterial(user_id=me['id'], kind='manual', title='散资料X', content='b'),
    ])
    db.session.commit()

    body = c.get('/api/learning/completed-courses', headers=_auth(tok)).get_json()
    assert body['untagged_count'] == 1
    row = _find(body, ns['course'].id)
    assert row['material_count'] == 1

    d = c.get(f"/api/learning/completed-courses/{ns['course'].id}",
              headers=_auth(tok)).get_json()
    assert set(d) == {'course', 'grades', 'kps', 'materials'}
    assert len(d['kps']) == 3 and d['kps'][0]['learned'] is True
    assert d['grades'][0]['type'] == 'exam'
    assert [m['title'] for m in d['materials']] == ['本程讲义X']
    assert d['materials'][0]['kp_name'] == '知识点X0'
    # 与己无关的课程 404（学生隔离）
    assert c.get('/api/learning/completed-courses/999999',
                 headers=_auth(tok)).status_code == 404


def test_archive_gate_idempotent_no_selffeed(ctx):
    """未达门槛 400；导出落库 kind=summary；重复导出幂等更新；份数与未归类都不自喂。"""
    c = ctx['c']
    tok, me = _register(c, 'cc65_arch')
    ns = _seed_course('A')
    _mastery(me['id'], [k.id for k in ns['kps']], 40.0)   # 先造一个不达标的课
    r = c.post(f"/api/learning/completed-courses/{ns['course'].id}/archive-doc",
               headers=_auth(tok))
    assert r.status_code == 400 and r.get_json()['gaps']

    _mastery(me['id'], [k.id for k in ns['kps']], 85.0, days_ago=1)
    _exam_result(ns['teacher'], ns['course'], me['id'], 88, 100)
    r = c.post(f"/api/learning/completed-courses/{ns['course'].id}/archive-doc",
               headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    mid = r.get_json()['material_id']
    assert r.get_json()['created'] is True

    from database.models import StudyMaterial
    m = db_get(StudyMaterial, mid)
    assert m.kind == 'summary' and m.source == 'manual'
    assert m.knowledge_point_id is None
    assert m.title == f'结课档案·{ns["course"].name}'
    assert '# 结课档案' in m.content and '## 考核明细' in m.content

    # 再导一次：幂等更新同一行，不新增
    r2 = c.post(f"/api/learning/completed-courses/{ns['course'].id}/archive-doc",
                headers=_auth(tok))
    assert r2.get_json()['created'] is False and r2.get_json()['material_id'] == mid
    assert StudyMaterial.query.filter_by(user_id=me['id'], title=m.title).count() == 1

    # 自喂回归：档案不挂 KP，本程份数与未归类计数都不因导出而 +1
    body = c.get('/api/learning/completed-courses', headers=_auth(tok)).get_json()
    row = _find(body, ns['course'].id)
    assert row['material_count'] == 0, '结课档案不应计进本程资料（自喂）'
    assert body['untagged_count'] == 0, '结课档案不应进「待补挂」提醒（越导越假）'


def db_get(model, pk):
    from database import db
    return db.session.get(model, pk)


# ── 静态门：前后端接线 + 基线反向验牙 ──────────────────

BK = 'api/learning_routes.py'
CC = 'frontend/src/views/CompletedCourses.vue'
LY = 'frontend/src/views/Layout.vue'
RT = 'frontend/src/router/index.js'


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return f.read()


def _head(rel):
    old = subprocess.run(['git', 'show', f'{BASE}:{rel}'],
                         cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if old.returncode != 0:
        pytest.skip(f'基线 {BASE} 不可达（浅克隆环境），跳过反向验牙')
    return old.stdout


def test_backend_endpoints_wired():
    src = _read(BK)
    assert "COURSE_PASS_RATIO = 0.6" in src, '及格线常量缺位'
    assert "@api_learning_bp.route('/learning/completed-courses', methods=['GET'])" in src
    assert "@api_learning_bp.route('/learning/completed-courses/<int:course_id>', methods=['GET'])" in src
    assert "@api_learning_bp.route('/learning/completed-courses/<int:course_id>/archive-doc', methods=['POST'])" in src
    assert "def _course_completion(" in src and "def _course_bundle(" in src
    assert "@limiter.limit(RateLimitConfig.DATA_WRITE)" in src[src.index('archive-doc'):], \
        '导出端点未挂写限流'


def test_frontend_page_wired():
    src = _read(CC)
    assert "request.get('/api/learning/completed-courses')" in src
    assert 'archive-doc' in src and "openMenu(e, items)" in src
    assert 'import MdView' in src and 'import { openMenu }' in src


def test_sidebar_and_route_wired():
    ly = _read(LY)
    assert "{ path: '/learning/completed-courses', label: '结课归档' }" in ly
    rt = _read(RT)
    assert "path: 'learning/completed-courses'" in rt and "name: 'CompletedCourses'" in rt


@pytest.mark.parametrize('rel,markers', [
    (BK, ['COURSE_PASS_RATIO = 0.6', "def _course_completion(",
          "'/learning/completed-courses'", 'def _course_bundle(']),
    (LY, ["{ path: '/learning/completed-courses', label: '结课归档' }"]),
    (RT, ["path: 'learning/completed-courses'", "name: 'CompletedCourses'"]),
])
def test_head_baseline_red(rel, markers):
    """验牙：接线前基线（ae86ed6）里本版标记全不存在，改前必红。"""
    old = _head(rel)
    for m in markers:
        assert m not in old, f'{rel} 的基线码竟已有「{m}」，验牙失效'


def test_baseline_file_absent():
    """CompletedCourses.vue 在基线里整个不存在——新页而非改版。

    先探基线可达性再判：浅克隆下 git show 的报错码与「路径不存在」同码，
    不先校 commit 可达会把 skip 误读成验牙通过。"""
    reach = subprocess.run(['git', 'cat-file', '-e', f'{BASE}^{{commit}}'],
                           cwd=ROOT, capture_output=True)
    if reach.returncode != 0:
        pytest.skip(f'基线 {BASE} 不可达（浅克隆环境），跳过反向验牙')
    old = subprocess.run(['git', 'show', f'{BASE}:frontend/src/views/CompletedCourses.vue'],
                         cwd=ROOT, capture_output=True, text=True)
    assert old.returncode != 0, '基线里竟已存在 CompletedCourses.vue，验牙失效'
