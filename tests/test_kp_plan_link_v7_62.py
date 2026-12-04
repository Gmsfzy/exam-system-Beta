# -*- coding: utf-8 -*-
"""v7.62 「我的知识点」↔「学习计划」联动回归。

用户原话「『我的知识点』与『学习计划』要结合、联动起来」，AskUserQuestion 拍板四项全选：
  ① KP 卡显示相关进行中计划任务（后端 my-knowledge 扩 in_plans 反查）
  ② KP 一键生成计划任务（复用 POST /plans/<id>/tasks，后端早支持 knowledge_point_id）
  ③ 计划任务行显示 KP 名可点回知识库（_task_to_dict 已回 knowledge_point_name，前端接线）
  ④ 新建任务时可挂知识点（行内加任务补 KP 下拉）

后端走 conftest 会话临时库（绝不触碰 instance/exam_system.db）；
前端与后端新符号用 git show 反向验牙（基线钉在接线前最后一个提交点 BASE，本版标记全 0，改前必红）。
验牙不能用浮动 HEAD——代码提交推送后 CI 的 HEAD 已含新接线，对 HEAD 反向验牙必红（CI run #42/#43）。
"""
import os
import re
import subprocess
from datetime import timedelta

import pytest

from utils.timeutil import local_today

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# v7.57 提交：v7.58～v7.63 接线前最后一个提交点，验牙基线钉死于此
BASE = '5dff3d6'


# ── 后端功能（HTTP 层，真实 app + test_client）──────────────────

def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _register(client, username):
    r = client.post('/api/register', json={
        'username': username, 'password': 'link-pw-123', 'role': 'student'})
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
        db.create_all()
        yield {'c': prod.app.test_client(), 'app': prod.app}
        db.session.remove()


def _seed_base(owner_id):
    """专业→课程→章节→知识点×2，返回命名空间 dict"""
    from database import db
    from database.models import Chapter, Course, KnowledgePoint, Major

    major = Major(name='联动专业62')
    course = Course(name='联动课程62', major=major)
    chapter = Chapter(name='联动章节62', course=course)
    kp1 = KnowledgePoint(name='循环结构62', chapter=chapter)
    kp2 = KnowledgePoint(name='异常处理62', chapter=chapter)
    db.session.add_all([major, course, chapter, kp1, kp2])
    db.session.commit()
    return {'major': major, 'kp1': kp1, 'kp2': kp2}


def _make_visible(c, tok, owner, ns):
    """给 kp1/kp2 各建一份本人资料，使其进入 my-knowledge 收录（掌握度∪笔记∪资料）"""
    from database import db
    from database.models import StudyMaterial
    db.session.add_all([
        StudyMaterial(user_id=owner['id'], kind='summary', title='t1',
                      content='a', knowledge_point_id=ns['kp1'].id),
        StudyMaterial(user_id=owner['id'], kind='summary', title='t2',
                      content='b', knowledge_point_id=ns['kp2'].id),
    ])
    db.session.commit()


def _flat_kps(body):
    out = {}
    for major in body['majors']:
        for course in major['courses']:
            for chapter in course['chapters']:
                for kp in chapter['knowledge_points']:
                    out[kp['knowledge_point_id']] = kp
    return out


def _new_plan(c, tok, title):
    return c.post('/api/learning/plans', json={'title': title}, headers=_auth(tok)).get_json()['id']


def _add_task(c, tok, pid, kp_id, **kw):
    body = {'title': kw.get('title', f'掌握「{kp_id}」'), 'task_type': 'knowledge_point',
            'knowledge_point_id': kp_id}
    if kw.get('due_date'):
        body['due_date'] = kw['due_date']
    r = c.post(f'/api/learning/plans/{pid}/tasks', json=body, headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    return r.get_json()['id']


def test_my_knowledge_in_plans(ctx):
    c = ctx['c']
    tok, me = _register(c, 'lk62_a')
    ns = _seed_base(me['id'])
    _make_visible(c, tok, me, ns)
    pid = _new_plan(c, tok, '联动计划A')
    tid = _add_task(c, tok, pid, ns['kp1'].id, title='掌握循环结构')

    kps = _flat_kps(c.get('/api/learning/my-knowledge', headers=_auth(tok)).get_json())
    plans = kps[ns['kp1'].id]['in_plans']
    assert len(plans) == 1, plans
    p = plans[0]
    assert p['task_id'] == tid and p['plan_id'] == pid
    assert p['plan_title'] == '联动计划A'
    assert p['title'] == '掌握循环结构'
    assert p['due_date'] is None and p['overdue'] is False
    # kp2 没有任何计划任务 → 空列表而非缺字段
    assert kps[ns['kp2'].id]['in_plans'] == []


def test_in_plans_excludes_done_and_overdue(ctx):
    c = ctx['c']
    tok, me = _register(c, 'lk62_b')
    ns = _seed_base(me['id'])
    _make_visible(c, tok, me, ns)
    pid = _new_plan(c, tok, '联动计划B')
    # kp1：一个未完成任务（逾期）+ 一个已完成任务（应被 status!=done 过滤掉）
    # 时间契约（v5.36 静态门）：用户日历日走 local_today()，不读机器墙钟
    late = (local_today() - timedelta(days=3)).isoformat()
    tid_live = _add_task(c, tok, pid, ns['kp1'].id, title='活的逾期任务', due_date=late)
    tid_done = _add_task(c, tok, pid, ns['kp1'].id, title='已完成任务')
    c.put(f'/api/learning/plans/{pid}/tasks/{tid_done}', json={'status': 'done'}, headers=_auth(tok))

    kps = _flat_kps(c.get('/api/learning/my-knowledge', headers=_auth(tok)).get_json())
    plans = {p['task_id']: p for p in kps[ns['kp1'].id]['in_plans']}
    assert tid_done not in plans, '已完成任务不应出现在 KP 计划反链里'
    assert plans[tid_live]['overdue'] is True
    assert plans[tid_live]['due_date'] == late


def test_in_plans_single_kp_truncated_to_3(ctx):
    c = ctx['c']
    tok, me = _register(c, 'lk62_c')
    ns = _seed_base(me['id'])
    _make_visible(c, tok, me, ns)
    pid = _new_plan(c, tok, '联动计划C')
    for i in range(4):
        _add_task(c, tok, pid, ns['kp1'].id, title=f'任务{i}')
    kps = _flat_kps(c.get('/api/learning/my-knowledge', headers=_auth(tok)).get_json())
    assert len(kps[ns['kp1'].id]['in_plans']) == 3, '单 KP 计划反链应截 3 条防卡面长列表'


def test_task_dict_carries_kp_name(ctx):
    # 功能③前端依赖 knowledge_point_name，后端 _task_to_dict 必须回该字段
    c = ctx['c']
    tok, me = _register(c, 'lk62_d')
    ns = _seed_base(me['id'])
    pid = _new_plan(c, tok, '联动计划D')
    _add_task(c, tok, pid, ns['kp1'].id, title='看循环结构')
    d = c.get(f'/api/learning/plans/{pid}', headers=_auth(tok)).get_json()
    t = d['tasks'][0]
    assert t['knowledge_point_id'] == ns['kp1'].id
    assert t['knowledge_point_name'] == '循环结构62'


# ── 静态门：前后端接线 + 基线反向验牙 ──────────────────

def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return f.read()


def _head(rel):
    old = subprocess.run(['git', 'show', f'{BASE}:{rel}'],
                         cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if old.returncode != 0:
        pytest.skip(f'基线 {BASE} 不可达（浅克隆环境），跳过反向验牙')
    return old.stdout


BK = 'api/learning_routes.py'
MK = 'frontend/src/views/MyKnowledge.vue'
SP = 'frontend/src/views/StudyPlan.vue'


def test_backend_plan_reverse_lookup_wired():
    src = _read(BK)
    assert 'def _kp_plan_map(user_id, kp_ids):' in src, '缺 _kp_plan_map 反查函数'
    assert "StudyPlan.status.in_(('active', 'paused'))" in src and "StudyPlanTask.status != 'done'" in src
    assert "plans_map = _kp_plan_map(user.id, kp_ids)" in src, 'my-knowledge 未调用反查'
    assert "'in_plans': plans_map.get(kp.id, [])" in src, '卡片未输出 in_plans 字段'


def test_frontend_myknowledge_wired():
    src = _read(MK)
    assert 'class="kp-plans"' in src and 'kp.in_plans' in src, 'KP 卡未渲染计划反链'
    assert 'function openPlanPick(' in src and 'async function addKpToPlan(' in src
    assert '/tasks`' in src and 'knowledge_point_id: kp.knowledge_point_id' in src, '一键挂计划未接 POST'
    assert "label: '加入学习计划'" in src, '右键菜单缺加入计划入口'


def test_frontend_studyplan_wired():
    src = _read(SP)
    assert 't.knowledge_point_name' in src and '/learning/my-knowledge?kp=' in src, '任务行缺可点回链'
    assert 'v-model="newTaskKp"' in src and 'function loadKps(' in src, '新建行缺 KP 下拉'
    assert "knowledge_point_id: newTaskKp.value || undefined" in src


@pytest.mark.parametrize('rel,markers', [
    (BK, ['def _kp_plan_map(user_id, kp_ids):', "'in_plans': plans_map.get(kp.id, [])"]),
    (MK, ['class="kp-plans"', 'async function addKpToPlan(', "label: '加入学习计划'"]),
    (SP, ['task-kp-tag', 'v-model="newTaskKp"', 'function loadKps(']),
])
def test_head_baseline_red(rel, markers):
    """验牙：接线前基线旧码里本版新增标记全不存在，改前必红。"""
    old = _head(rel)
    for m in markers:
        assert m not in old, f'{rel} 的基线码竟已有「{m}」，验牙失效'
