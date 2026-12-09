# -*- coding: utf-8 -*-
"""v7.67 练习题集→题库同步 + 规划应用跨模块只读联动回归。

用户原话：「"自我学习"中的一些习题和练习可以同步发到"在线考试"模块内的题库中，
以及"作业练习"模块内；"规划仓"的学习规划一旦点击确定应用后，相关的学习规划自动
同步进入其他模块下」。AskUserQuestion 四项拍板（全选推荐项）：
  ① 同步范围 = 仅 kind=quiz 练习题集（讲义课后习题想入库先另存为练习题集）；
  ② 解析方式 = 结构化模板 + 规则解析（quiz 模板定死「第N题【题型】难度：X/
     A. 选项/答案：/解析：/知识点：」格式，与 Word 导入共用同一解析器，单源）；
  ③ 同步落点 = 只入共享 Question 表（creator=本人/私有/source='ai'），考试/作业
     靠既有「选题」流程自然可用，不越权自动建考试/建作业；
  ④ 规划同步 = 只读联动引导条（各页页顶展示当前 active 计划摘要；答题→
     auto_complete_tasks 自动核销链路已存在，本版不重建不算第二套账）。

专业推导：资料自身 KP→章→课→专业，退来源计划；都推不出 → 400 need_major，
前端补专业下拉重发。重复点击按题干去重（幂等）。零迁移零新表。

后端走 conftest 会话临时库；静态门用 git show 反向验牙，基线钉死本版接线前
提交 BASE=596393b（v7.66 功能提交），不能用浮动 HEAD，也不许复用 ea3dfaa。
"""
import os
import subprocess
from datetime import timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# v7.66 主文件成组提交：v7.67 接线前最后一个提交点，验牙基线钉死于此
BASE = '596393b'

QUIZ_MD = """第1题【单选题】难度：简单
下列哪项属于栈的操作特性？
A. 先进先出
B. 后进先出
C. 随机访问
D. 双端进出
答案：B
解析：栈是限定仅在表尾进行插入和删除的线性表，后进先出。
知识点：{kp}

第2题【问答题】难度：中等
简述队列与栈在操作限制上的区别。
答案：栈仅允许一端插入删除（后进先出），队列一端插入另一端删除（先进先出）。
解析：两者都是受限线性表，差别在插入删除端点的约束。
知识点：{kp}
"""


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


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


def _register(c, name):
    r = c.post('/api/register', json={'username': name, 'password': 'mq67-pw-123',
                                      'role': 'student'})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _chain(tag):
    """专业→课程→章节→知识点全链，返回 (major_id, kp_id, kp_name)。"""
    from database import db
    from database.models import Chapter, Course, KnowledgePoint, Major
    major = Major(name=f'mq67专业{tag}')
    course = Course(name=f'mq67课程{tag}', major=major)
    chapter = Chapter(name=f'mq67章节{tag}', course=course)
    kp = KnowledgePoint(name=f'mq67知识点{tag}', chapter=chapter)
    db.session.add_all([major, course, chapter, kp])
    db.session.commit()
    return major.id, kp.id, kp.name


def _mk_mat(user_id, kind, title, kp_id=None, plan_id=None, content='# 正文'):
    from database import db
    from database.models import StudyMaterial
    m = StudyMaterial(user_id=user_id, kind=kind, title=title, content=content,
                      knowledge_point_id=kp_id, plan_id=plan_id, source='ai',
                      status='active')
    db.session.add(m)
    db.session.commit()
    return m.id


def _uid(c, name):
    from database.models import User
    return User.query.filter_by(username=name).first().id


def _sync(c, tok, mid, body=None):
    return c.post(f'/api/learning/materials/{mid}/to-questions',
                  json=body if body is not None else {}, headers=_auth(tok))


def _qcount(c, tok, major_id):
    r = c.get('/api/questions', headers=_auth(tok), query_string={'major_id': major_id})
    assert r.status_code == 200, r.get_json()
    return len(r.get_json())


# ── 线一：练习题集 → 题库同步 ────────────────────────────────────

def test_sync_creates_private_questions(ctx):
    """主路：quiz 资料按规则解析入共享题库，本人/私有/source=ai，专业从 KP 链推导。"""
    with ctx['app'].app_context():
        tok = _register(ctx['c'], 'mq67_a')
        uid = _uid(ctx['c'], 'mq67_a')
        major_id, kp_id, kp_name = _chain('A')
        mid = _mk_mat(uid, 'quiz', '题集A', kp_id=kp_id,
                      content=QUIZ_MD.format(kp=kp_name))
        r = _sync(ctx['c'], tok, mid)
        assert r.status_code == 200, r.get_json()
        body = r.get_json()
        assert body['created'] == 2 and body['skipped'] == 0
        assert body['major_id'] == major_id
        from database import db
        from database.models import Question
        qs = [db.session.get(Question, qid) for qid in body['question_ids']]
        q1 = next(q for q in qs if q.type == 'single_choice')
        assert q1.creator_id == uid and q1.is_public is False and q1.source == 'ai'
        assert q1.major_id == major_id
        assert q1.answer == 'B'
        assert '后进先出' in q1.analysis
        # JSONType 读出即 Python 对象（底层 TEXT 存 JSON 串，无需再 loads）
        assert q1.options == ['先进先出', '后进先出', '随机访问', '双端进出']
        q2 = next(q for q in qs if q.type == 'short_answer')
        assert q2.difficulty == 'medium'
        assert '受限线性表' in q2.analysis
    # 学生创建的题在自己视角题库列表可见（三模块共用单一题库的架构红利）
    assert _qcount(ctx['c'], tok, major_id) == 2


def test_sync_is_idempotent_by_content(ctx):
    """重复点击按题干去重：第二次 created=0 skipped=2，题库不堆题。"""
    with ctx['app'].app_context():
        tok = _register(ctx['c'], 'mq67_b')
        uid = _uid(ctx['c'], 'mq67_b')
        major_id, kp_id, kp_name = _chain('B')
        mid = _mk_mat(uid, 'quiz', '题集B', kp_id=kp_id,
                      content=QUIZ_MD.format(kp=kp_name))
    r1 = _sync(ctx['c'], tok, mid)
    assert r1.get_json()['created'] == 2
    r2 = _sync(ctx['c'], tok, mid)
    b2 = r2.get_json()
    assert r2.status_code == 200 and b2['created'] == 0 and b2['skipped'] == 2
    assert _qcount(ctx['c'], tok, major_id) == 2


def test_sync_links_knowledge_points(ctx):
    """知识点行按名称挂进关联表（与手动建题/AI 出题同源），进学习闭环。"""
    from database import db
    from database.models import Question
    with ctx['app'].app_context():
        tok = _register(ctx['c'], 'mq67_c')
        uid = _uid(ctx['c'], 'mq67_c')
        major_id, kp_id, kp_name = _chain('C')
        mid = _mk_mat(uid, 'quiz', '题集C', kp_id=kp_id,
                      content=QUIZ_MD.format(kp=kp_name))
        body = _sync(ctx['c'], tok, mid).get_json()
        assert body['kp_linked'] == 2, '两题各挂上同专业同名知识点'
        q = db.session.get(Question, body['question_ids'][0])
        assert {k.id for k in q.knowledge_points} == {kp_id}


def test_sync_rejects_non_quiz_and_foreign(ctx):
    """仅 kind=quiz 可同步（400）；他人资料 404 不暴露存在性。"""
    with ctx['app'].app_context():
        tok = _register(ctx['c'], 'mq67_d')
        uid = _uid(ctx['c'], 'mq67_d')
        tok_o = _register(ctx['c'], 'mq67_d2')
        _major_id, kp_id, kp_name = _chain('D')
        lec = _mk_mat(uid, 'lecture', '讲义D', kp_id=kp_id,
                      content=QUIZ_MD.format(kp=kp_name))
    r = _sync(ctx['c'], tok, lec)
    assert r.status_code == 400 and '练习题集' in r.get_json()['message']
    r2 = _sync(ctx['c'], tok_o, lec)
    assert r2.status_code == 404
    r3 = _sync(ctx['c'], None, lec)
    assert r3.status_code == 401


def test_sync_unparseable_keeps_honest_400(ctx):
    """旧模板/散文正文解析不出题目 → 400 引导重新生成，绝不静默入 0 题报成功。"""
    with ctx['app'].app_context():
        tok = _register(ctx['c'], 'mq67_e')
        uid = _uid(ctx['c'], 'mq67_e')
        mid = _mk_mat(uid, 'quiz', '旧题集E', content='这套题请大家课后自行完成。')
    r = _sync(ctx['c'], tok, mid)
    assert r.status_code == 400 and '未解析出题目' in r.get_json()['message']


def test_sync_need_major_then_explicit(ctx):
    """未挂 KP 且无计划来源：先 400 need_major，手选专业后重发成功；非法专业 400。"""
    with ctx['app'].app_context():
        tok = _register(ctx['c'], 'mq67_f')
        uid = _uid(ctx['c'], 'mq67_f')
        major_id, kp_id, kp_name = _chain('F')
        mid = _mk_mat(uid, 'quiz', '散题集F', content=QUIZ_MD.format(kp='未知知识点'))
    r = _sync(ctx['c'], tok, mid)
    assert r.status_code == 400 and r.get_json().get('need_major') is True
    bad = _sync(ctx['c'], tok, mid, {'major_id': 999999})
    assert bad.status_code == 400 and '专业不存在' in bad.get_json()['message']
    r2 = _sync(ctx['c'], tok, mid, {'major_id': major_id})
    assert r2.status_code == 200, r2.get_json()
    assert r2.get_json()['created'] == 2


def test_sync_drops_item_without_answer(ctx):
    """缺答案行的题块被丢弃：题本身入库信息不完整不如不入，主路不造假题。"""
    md = ('第1题【判断题】难度：简单\n栈是先进先出的结构。\nA. 对\nB. 错\n'
          '答案：B\n解析：栈是后进先出。\n知识点：栈\n\n'
          '第2题【单选题】难度：中等\n这道题忘了给答案。\nA. 甲\nB. 乙\n')
    with ctx['app'].app_context():
        tok = _register(ctx['c'], 'mq67_g')
        uid = _uid(ctx['c'], 'mq67_g')
        _major_id, kp_id, _kp_name = _chain('G')
        mid = _mk_mat(uid, 'quiz', '残题集G', kp_id=kp_id, content=md)
    body = _sync(ctx['c'], tok, mid).get_json()
    assert body['created'] == 1 and body['skipped'] == 0


def test_markdown_decor_lines_still_parse(ctx):
    """AI 偶尔带 markdown 装饰（加粗/列表符号）：清洗后仍按同一正则解析入库。"""
    md = ('**第1题【单选题】** 难度：困难\n栈是哪种数据结构？\n- A. 选项一\n- B. 选项二\n'
          '答案：B\n解析：测试清洗。\n知识点：清洗\n')
    with ctx['app'].app_context():
        tok = _register(ctx['c'], 'mq67_h')
        uid = _uid(ctx['c'], 'mq67_h')
        _major_id, kp_id, _kp_name = _chain('H')
        mid = _mk_mat(uid, 'quiz', '装饰题集H', kp_id=kp_id, content=md)
    body = _sync(ctx['c'], tok, mid).get_json()
    assert body['created'] == 1
    from database import db
    from database.models import Question
    q = db.session.get(Question, body['question_ids'][0])
    assert q.difficulty == 'hard' and q.type == 'single_choice'
    assert q.options == ['选项一', '选项二']


# ── 线二：规划应用只读联动上下文 ─────────────────────────────────

def _plan(user_id, title, tasks, days_ago=0):
    """tasks: [(task_type, kp_id, done)]，app context 内调用。"""
    from database import db
    from database.models import StudyPlan, StudyPlanTask, utcnow
    p = StudyPlan(user_id=user_id, title=title, target_count=50, status='active',
                  start_date=(utcnow() - timedelta(days=days_ago)).date())
    db.session.add(p)
    db.session.flush()
    for i, (ttype, kp_id, done) in enumerate(tasks):
        t = StudyPlanTask(plan_id=p.id, title=f'任务{i}-{ttype}', task_type=ttype,
                          knowledge_point_id=kp_id, order_num=i,
                          status='done' if done else 'pending')
        db.session.add(t)
    db.session.commit()
    return p.id


def test_plan_context_requires_login_and_empty_state(ctx):
    r = ctx['c'].get('/api/learning/active-plan-context')
    assert r.status_code == 401
    tok = _register(ctx['c'], 'mq67_i')
    r2 = ctx['c'].get('/api/learning/active-plan-context', headers=_auth(tok))
    assert r2.status_code == 200
    assert r2.get_json() == {'has_plan': False}


def test_plan_context_reads_latest_active_summary(ctx):
    """多 active 取最近一份；kp/practice 计数如实，done 状态参与核销数。"""
    with ctx['app'].app_context():
        tok = _register(ctx['c'], 'mq67_j')
        uid = _uid(ctx['c'], 'mq67_j')
        _major_id, kp_id, _name = _chain('J')
        _plan(uid, '老计划J', [('knowledge_point', kp_id, True)])
        pid = _plan(uid, '新计划J', [
            ('knowledge_point', kp_id, False),
            ('practice', kp_id, True),
            ('practice', None, False),
            ('custom', None, False),
        ])
    body = ctx['c'].get('/api/learning/active-plan-context',
                        headers=_auth(tok)).get_json()
    assert body['has_plan'] is True and body['plan_id'] == pid
    assert body['title'] == '新计划J'
    assert body['task_total'] == 4 and body['task_done'] == 1
    assert body['practice_total'] == 2 and body['practice_done'] == 1
    assert body['kp_count'] == 1 and body['kps'][0]['id'] == kp_id


# ── 静态门：接线标记 + 基线反向验牙 ──────────────────────────────

LR = 'api/learning_routes.py'
QR = 'api/question_routes.py'
AI = 'ai_service/services.py'
ML = 'frontend/src/views/MaterialLibrary.vue'
PCB = 'frontend/src/components/PlanContextBar.vue'
PAGES = ('frontend/src/views/ExamDashboard.vue',
         'frontend/src/views/StudentDashboard.vue',
         'frontend/src/views/HomeworkStudent.vue',
         'frontend/src/views/WrongNotebook.vue')


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return f.read()


def _head(rel):
    old = subprocess.run(['git', 'show', f'{BASE}:{rel}'],
                         cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if old.returncode != 0:
        pytest.skip(f'基线 {BASE} 不可达（浅克隆环境），跳过反向验牙')
    return old.stdout


def test_backend_wired():
    src = _read(LR)
    assert "@api_learning_bp.route('/learning/materials/<int:mid>/to-questions', methods=['POST'])" in src
    assert "@api_learning_bp.route('/learning/active-plan-context', methods=['GET'])" in src
    assert 'def _material_sync_chain(' in src
    # 拍板落点：私有 + creator=本人 + source=ai，不许顺手公开
    assert "source='ai', creator_id=user.id, is_public=False" in src
    seg = src[src.index("'/learning/materials/<int:mid>/to-questions'"):]
    assert '@limiter.limit(RateLimitConfig.DATA_WRITE)' in seg[:400], '同步端点未挂写限流'
    # 解析口径必须单源：复用 question_routes 的公共解析器，不许复制正则
    assert 'from api.question_routes import (_parse_question_lines' in src
    qsrc = _read(QR)
    assert 'def _parse_question_lines(lines):' in qsrc
    assert 'def _parse_word_questions(file_storage):' in qsrc
    assert '_parse_question_lines(para.text for para in doc.paragraphs)' in qsrc


def test_quiz_template_is_machine_parseable():
    from ai_service.services import MATERIAL_TEMPLATES
    quiz = MATERIAL_TEMPLATES['quiz']
    for seg in ('第N题【题型】', '答案：', '解析：', '知识点：', 'A. B. C. D.'):
        assert seg in quiz
    # 题型名单必须对齐题库中文单源（short_answer 的 LABEL 是 问答题 不是 简答题）
    assert '问答题' in quiz and '简答题' not in quiz
    assert '不得输出「答题说明/学习建议」这类元内容' in quiz


def test_frontend_wired():
    src = _read(ML)
    assert '`/api/learning/materials/${m.id}/to-questions`' in src
    assert '同步到题库' in src and "m.kind === 'quiz'" in src
    assert 'need_major' in src and 'majorPicker' in src
    pcb = _read(PCB)
    assert '/api/learning/active-plan-context' in pcb
    for p in PAGES:
        assert "import PlanContextBar from '../components/PlanContextBar.vue'" in _read(p)
        assert '<PlanContextBar />' in _read(p)


@pytest.mark.parametrize('rel,markers', [
    (LR, ["'/learning/materials/<int:mid>/to-questions'",
          "'/learning/active-plan-context'",
          'def _material_sync_chain(']),
    (QR, ['def _parse_question_lines(', 'def _clean_question_line(']),
    (AI, ['第N题【题型】难度：简单|中等|困难']),
    (ML, ['同步到题库', 'openMajorPicker']),
])
def test_head_baseline_red(rel, markers):
    """验牙：接线前基线（596393b）里本版标记全不存在，改前必红。"""
    old = _head(rel)
    for m in markers:
        assert m not in old, f'{rel} 的基线码竟已有「{m}」，验牙失效'


def test_baseline_plan_context_absent():
    """引导条组件在基线里是全新文件（git show 应失败）。先探可达性再判。"""
    reach = subprocess.run(['git', 'cat-file', '-e', f'{BASE}^{{commit}}'],
                           cwd=ROOT, capture_output=True)
    if reach.returncode != 0:
        pytest.skip(f'基线 {BASE} 不可达（浅克隆环境），跳过反向验牙')
    old = subprocess.run(['git', 'show', f'{BASE}:{PCB}'],
                         cwd=ROOT, capture_output=True, text=True)
    assert old.returncode != 0, '基线里竟已存在 PlanContextBar.vue，验牙失效'
