# -*- coding: utf-8 -*-
"""v7.43 自我学习互通性整改回归（HTTP 层，真实 app + test_client）。

覆盖《自我学习互通性优化方案》A 线新增/扩展的只读口径：
  A1  GET /learning/materials?knowledge_point_id=   节点页按 KP 列本人 active 资料
  A2  GET /learning/today                           todo 逾期置顶 + material_count + 资产概览
  A6  GET /learning/my-knowledge                    卡片反链 in_paths
  A6  GET /learning/wrong-records                   错题卡带规范化知识点 kps
  A7  GET /learning/plans[/<id>]                    任务带 in_paths（路径互认）
  A7  GET /learning/paths/<id>                      linked_tasks（命中本路径 KP 的进行中任务）
全程走 conftest 改指的会话临时库，绝不触碰 instance/exam_system.db。
"""
from datetime import date, timedelta

import pytest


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

    prod._boot_done.set()                 # 跳过 bootstrap：不跑迁移/不起调度
    prod.app.config['TESTING'] = True
    from utils import security as sec
    if sec.limiter is not None:
        sec.limiter.enabled = False       # 限流非被测目标

    with prod.app.app_context():
        import database.models            # noqa: F401
        db.create_all()
        yield {'c': prod.app.test_client(), 'app': prod.app}
        db.session.remove()


def _seed_base(owner_id):
    """专业→课程→章节→知识点×2 + 已发布路径（只挂 kp1），返回命名空间 dict"""
    from database import db
    from database.models import (Chapter, Course, KnowledgePoint, LearningPath,
                                 LearningPathNode, Major)

    major = Major(name='互通专业')
    course = Course(name='互通课程', major=major)
    chapter = Chapter(name='互通章节', course=course)
    kp1 = KnowledgePoint(name='循环结构', chapter=chapter)
    kp2 = KnowledgePoint(name='异常处理', chapter=chapter)
    db.session.add_all([major, course, chapter, kp1, kp2])
    db.session.commit()
    path = LearningPath(title='互通路径', major_id=major.id, creator_id=owner_id,
                        status='published')
    db.session.add(path)
    db.session.commit()
    db.session.add(LearningPathNode(path_id=path.id, node_type='knowledge_point',
                                    knowledge_point_id=kp1.id, order_num=1))
    db.session.commit()
    return {'major': major, 'kp1': kp1, 'kp2': kp2, 'path': path}


def _flat_kps(body):
    out = {}
    for major in body['majors']:
        for course in major['courses']:
            for chapter in course['chapters']:
                for kp in chapter['knowledge_points']:
                    out[kp['knowledge_point_id']] = kp
    return out


# ── A1：资料列表按 KP 过滤，只认本人 active ────────────────────────

def test_materials_kp_filter_isolation(ctx):
    from database import db
    from database.models import StudyMaterial

    c = ctx['c']
    tok, me = _register(c, 'lk42_owner')
    other_tok, other = _register(c, 'lk42_other')
    ns = _seed_base(me['id'])
    db.session.add_all([
        StudyMaterial(user_id=me['id'], kind='lecture', title='我的讲义',
                      content='a', knowledge_point_id=ns['kp1'].id),
        StudyMaterial(user_id=me['id'], kind='summary', title='已下架',
                      content='b', knowledge_point_id=ns['kp1'].id, status='removed'),
        StudyMaterial(user_id=me['id'], kind='quiz', title='另一 KP',
                      content='c', knowledge_point_id=ns['kp2'].id),
        StudyMaterial(user_id=other['id'], kind='lecture', title='他人公开讲义',
                      content='d', knowledge_point_id=ns['kp1'].id, is_public=True),
    ])
    db.session.commit()

    r = c.get('/api/learning/materials', headers=_auth(tok),
              query_string={'knowledge_point_id': ns['kp1'].id})
    assert r.status_code == 200, r.get_json()
    titles = [m['title'] for m in r.get_json()['items']]
    # 下架的、别的 KP 的、他人公开的都不该混进「我的节点页」视图
    assert titles == ['我的讲义'], titles

    r = c.get('/api/learning/materials', query_string={'knowledge_point_id': ns['kp1'].id})
    assert r.status_code == 401


# ── A2：今日页 todo 逾期置顶 + 资料互认 + 资产概览 ─────────────────

def test_today_todo_order_and_material_fields(ctx):
    from database import db
    from database.models import StudyMaterial
    from utils.timeutil import local_today

    c = ctx['c']
    tok, me = _register(c, 'lk42_today')
    ns = _seed_base(me['id'])
    pid = c.post('/api/learning/plans', json={'title': '今日互通计划'},
                 headers=_auth(tok)).get_json()['id']
    today = local_today()   # 时间契约 v5.36：业务日历一律 local_today，不用 date.today
    yesterday = (today - timedelta(days=1)).isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()
    t_ok = c.post(f'/api/learning/plans/{pid}/tasks', json={
        'title': '按期任务', 'task_type': 'knowledge_point',
        'knowledge_point_id': ns['kp1'].id, 'due_date': tomorrow},
        headers=_auth(tok)).get_json()['id']
    t_late = c.post(f'/api/learning/plans/{pid}/tasks', json={
        'title': '逾期任务', 'task_type': 'custom', 'due_date': yesterday},
        headers=_auth(tok)).get_json()['id']
    db.session.add(StudyMaterial(user_id=me['id'], kind='lecture', title='配套讲义',
                                 content='x', task_id=t_ok, plan_id=pid))
    db.session.commit()

    r = c.get('/api/learning/today', headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    todo = d['todo_tasks']
    assert d['todo_total'] == 2
    # 逾期置顶（旧行为：无排序，逾期任务可能被截断看不见）
    assert [t['task_id'] for t in todo] == [t_late, t_ok]
    assert todo[0]['overdue'] is True and todo[1]['overdue'] is False
    # 任务↔资料互认：挂了材料的任务带计数，其余为 0 而非缺字段
    by_id = {t['task_id']: t for t in todo}
    assert by_id[t_ok]['material_count'] == 1
    assert by_id[t_late]['material_count'] == 0
    # 知识资产概览
    assert d['material_stats']['total'] == 1
    assert d['material_stats']['today_new'] == 1
    assert [m['title'] for m in d['recent_materials']] == ['配套讲义']


# ── A6：知识库反链路径 / 错题卡带规范化知识点 ─────────────────────

def test_my_knowledge_in_paths(ctx):
    from database import db
    from database.models import StudyMaterial

    c = ctx['c']
    tok, me = _register(c, 'lk42_mk')
    ns = _seed_base(me['id'])
    db.session.add(StudyMaterial(user_id=me['id'], kind='lesson_plan', title='教案',
                                 content='a', knowledge_point_id=ns['kp1'].id))
    db.session.add(StudyMaterial(user_id=me['id'], kind='summary', title='散装总结',
                                 content='b', knowledge_point_id=ns['kp2'].id))
    db.session.commit()

    r = c.get('/api/learning/my-knowledge', headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    kps = _flat_kps(r.get_json())
    # kp1 挂在「互通路径」节点上 → 反链可见且带 path_id 供前端直达
    assert kps[ns['kp1'].id]['in_paths'] == [{'path_id': ns['path'].id, 'title': '互通路径'}]
    # kp2 不在任何路径 → 空列表而非缺字段
    assert kps[ns['kp2'].id]['in_paths'] == []


def test_wrong_records_carry_kps(ctx):
    from database import db
    from database.models import Question, WrongAnswerRecord, question_knowledge_point

    c = ctx['c']
    tok, me = _register(c, 'lk42_wrong')
    ns = _seed_base(me['id'])
    q = Question(content='while 循环退出条件？', answer='A', type='single',
                 difficulty='easy', major_id=ns['major'].id)
    db.session.add(q)
    db.session.commit()
    db.session.execute(question_knowledge_point.insert().values(
        question_id=q.id, knowledge_point_id=ns['kp1'].id))
    db.session.add(WrongAnswerRecord(user_id=me['id'], question_id=q.id,
                                     source_type='practice'))
    db.session.commit()

    r = c.get('/api/learning/wrong-records', headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    items = r.get_json()['items']
    assert len(items) == 1
    # 旧 knowledge 逗号串保留（历史兜底），新增 kps 结构化映射供「去学」直达
    assert items[0]['kps'] == [{'id': ns['kp1'].id, 'name': '循环结构'}]


# ── A7：路径↔计划互认（只读，零迁移）──────────────────────────────

def test_plan_tasks_in_paths(ctx):
    c = ctx['c']
    tok, me = _register(c, 'lk42_plan7')
    ns = _seed_base(me['id'])
    pid = c.post('/api/learning/plans', json={'title': '互认计划'},
                 headers=_auth(tok)).get_json()['id']
    c.post(f'/api/learning/plans/{pid}/tasks', json={
        'title': '学循环结构', 'task_type': 'knowledge_point',
        'knowledge_point_id': ns['kp1'].id}, headers=_auth(tok))
    c.post(f'/api/learning/plans/{pid}/tasks', json={
        'title': '学异常处理', 'task_type': 'knowledge_point',
        'knowledge_point_id': ns['kp2'].id}, headers=_auth(tok))

    d = c.get(f'/api/learning/plans/{pid}', headers=_auth(tok)).get_json()
    by_title = {t['title']: t for t in d['tasks']}
    assert by_title['学循环结构']['in_paths'] == [
        {'path_id': ns['path'].id, 'title': '互通路径'}]
    assert by_title['学异常处理']['in_paths'] == []

    # 列表端点与详情口径一致（StudyPlan 页主用列表渲染任务卡）
    listed = next(p for p in c.get('/api/learning/plans', headers=_auth(tok)).get_json()
                  if p['id'] == pid)
    assert {t['title']: t['in_paths'] for t in listed['tasks']} == \
           {t['title']: t['in_paths'] for t in d['tasks']}


def test_path_detail_linked_tasks(ctx):
    c = ctx['c']
    tok, me = _register(c, 'lk42_path7')
    other_tok, _ = _register(c, 'lk42_path7b')
    ns = _seed_base(me['id'])
    pid = c.post('/api/learning/plans', json={'title': '命中计划'},
                 headers=_auth(tok)).get_json()['id']
    t_hit = c.post(f'/api/learning/plans/{pid}/tasks', json={
        'title': '本路径 KP 任务', 'task_type': 'knowledge_point',
        'knowledge_point_id': ns['kp1'].id}, headers=_auth(tok)).get_json()['id']
    t_miss = c.post(f'/api/learning/plans/{pid}/tasks', json={
        'title': '无关 KP 任务', 'task_type': 'knowledge_point',
        'knowledge_point_id': ns['kp2'].id}, headers=_auth(tok)).get_json()['id']
    # 已完成任务不进「进行中」互认区
    r = c.put(f'/api/learning/plans/{pid}/tasks/{t_miss}', json={'status': 'done'},
              headers=_auth(tok))
    assert r.status_code == 200, r.get_json()

    r = c.get(f"/api/learning/paths/{ns['path'].id}", headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    linked = r.get_json()['linked_tasks']
    assert [x['task_id'] for x in linked] == [t_hit]
    assert linked[0]['plan_id'] == pid and linked[0]['plan_title'] == '命中计划'

    # 别人的路径不泄漏我的私有计划任务（互认只算访问者本人）
    r = c.get(f"/api/learning/paths/{ns['path'].id}", headers=_auth(other_tok))
    assert r.status_code == 200 and r.get_json()['linked_tasks'] == []
