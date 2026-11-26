# -*- coding: utf-8 -*-
"""v7.37 规划仓库 AI：生成架构草稿 + 架构体检。

AI 网络调用全部 monkeypatch 掉，只验证接口契约：
- 草稿只回填给前端，不落库；
- 体检既能收前端 stages，也能按 template_id 读库；
- 参数校验与降级来源标记（source=ai/rule）正确。
"""
import pytest


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _register(client, username):
    r = client.post('/api/register', json={
        'username': username, 'password': 'plan-ai-123', 'role': 'student'})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


@pytest.fixture(scope='module')
def ai_ctx():
    import app as prod
    from database import db

    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    from utils import security as sec
    if sec.limiter is not None:
        sec.limiter.enabled = False

    with prod.app.app_context():
        import database.models        # noqa: F401
        import competition.models     # noqa: F401
        db.create_all()
        yield {'c': prod.app.test_client(), 'db': db}
        db.session.remove()


DRAFT = {
    'title': '考研数学学习架构',
    'description': '16 周、每周 10 小时的阶段骨架。',
    'target_hours': 160,
    'stages': [
        {'title': '第1阶段 · 基础梳理', 'content': '目标：建立知识地图。',
         'estimated_minutes': 1800, 'required': True},
        {'title': '第2阶段 · 真题冲刺', 'content': '目标：限时训练。',
         'estimated_minutes': 1800, 'required': True},
        {'title': '第3阶段 · 查漏复盘', 'content': '目标：回炉错题。',
         'estimated_minutes': 1200, 'required': False},
    ],
}

REVIEW = {
    'summary': '结构完整，但练习阶段偏少。',
    'score': 78,
    'suggestions': [{'level': 'warn', 'text': '第2阶段建议再拆出一次综合训练。'}],
    'risks': ['按每周 10 小时预计 8 周，注意期中考试冲突。'],
}


def test_ai_draft_returns_editable_skeleton(ai_ctx, monkeypatch):
    c = ai_ctx['c']
    tok = _register(c, 'plan_ai_draft')
    import ai_service.services as svc
    monkeypatch.setattr(svc, 'ai_draft_framework',
                        lambda *a, **kw: (DRAFT, 'ai'))
    r = c.post('/api/learning/plan-templates/ai-draft', json={
        'subject': '考研数学', 'category': 'university', 'weeks': 16,
        'weekly_hours': 10, 'level': '学过一遍', 'goal': '通过初试',
    }, headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['source'] == 'ai'
    assert len(body['draft']['stages']) == 3
    # 只给草稿，不建模板
    assert c.get('/api/learning/plan-templates?category=university',
                 headers=_auth(tok)).get_json()['items'] == []


def test_ai_draft_validates_inputs(ai_ctx):
    c = ai_ctx['c']
    tok = _register(c, 'plan_ai_bad')
    r = c.post('/api/learning/plan-templates/ai-draft', json={'subject': ''},
               headers=_auth(tok))
    assert r.status_code == 400
    r2 = c.post('/api/learning/plan-templates/ai-draft', json={
        'subject': '数学', 'weeks': 0}, headers=_auth(tok))
    assert r2.status_code == 400


def test_ai_review_accepts_inline_stages(ai_ctx, monkeypatch):
    c = ai_ctx['c']
    tok = _register(c, 'plan_ai_review')
    import ai_service.services as svc
    monkeypatch.setattr(svc, 'ai_review_framework',
                        lambda *a, **kw: (REVIEW, 'ai'))
    r = c.post('/api/learning/plan-templates/ai-review', json={
        'subject': '考研数学', 'weekly_hours': 10,
        'stages': [{'title': '基础', 'estimated_minutes': 600},
                   {'title': '真题', 'estimated_minutes': 600}],
    }, headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['source'] == 'ai'
    assert body['review']['score'] == 78
    assert body['review']['suggestions'][0]['level'] == 'warn'


def test_ai_items_generates_into_editor(ai_ctx, monkeypatch):
    c = ai_ctx['c']
    tok = _register(c, 'plan_ai_items')
    import ai_service.services as svc
    monkeypatch.setattr(svc, 'ai_draft_template_items', lambda *a, **kw: ({
        'items': [
            {'title': '基础概念', 'content': '学习要点：定义', 'estimated_minutes': 600, 'required': True},
            {'title': '专项练习', 'content': '学习要点：刷题', 'estimated_minutes': 900, 'required': True},
            {'title': '复盘', 'content': '学习要点：错题', 'estimated_minutes': 300, 'required': False},
        ],
    }, 'ai'))
    r = c.post('/api/learning/plan-templates/ai-items', json={
        'title': '数据库原理', 'subject': '数据库原理', 'is_framework': False,
        'count': 4, 'weekly_hours': 8,
    }, headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['source'] == 'ai'
    assert [it['title'] for it in body['items']] == ['基础概念', '专项练习', '复盘']
    # 仍然只给编辑器用，不落库
    assert c.get('/api/learning/plan-templates?category=university',
                 headers=_auth(tok)).get_json()['items'] == []


def test_ai_items_validates_inputs(ai_ctx):
    c = ai_ctx['c']
    tok = _register(c, 'plan_ai_items_bad')
    r = c.post('/api/learning/plan-templates/ai-items', json={'title': ''},
               headers=_auth(tok))
    assert r.status_code == 400
    r2 = c.post('/api/learning/plan-templates/ai-items', json={
        'title': '数据库', 'count': 2}, headers=_auth(tok))
    assert r2.status_code == 400


def test_ai_refine_returns_one_item(ai_ctx, monkeypatch):
    c = ai_ctx['c']
    tok = _register(c, 'plan_ai_refine')
    import ai_service.services as svc
    monkeypatch.setattr(svc, 'ai_refine_item', lambda *a, **kw: ({
        'item': {'title': '基础梳理（细化）', 'content': '目标：按章节过一遍。\n产出：框架笔记。',
                 'estimated_minutes': 900, 'required': True},
    }, 'ai'))
    r = c.post('/api/learning/plan-templates/ai-refine', json={
        'subject': '数据库', 'instruction': '更具体一些',
        'item': {'title': '基础梳理', 'content': '目标：通读', 'estimated_minutes': 600},
    }, headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['source'] == 'ai'
    assert body['item']['title'] == '基础梳理（细化）'
    assert body['item']['estimated_minutes'] == 900


def test_ai_refine_validates(ai_ctx):
    c = ai_ctx['c']
    tok = _register(c, 'plan_ai_refine_bad')
    r = c.post('/api/learning/plan-templates/ai-refine', json={
        'item': {'title': '基础'}, 'instruction': ''}, headers=_auth(tok))
    assert r.status_code == 400
    r2 = c.post('/api/learning/plan-templates/ai-refine', json={
        'instruction': '更具体'}, headers=_auth(tok))
    assert r2.status_code == 400


def test_ai_revise_returns_full_list(ai_ctx, monkeypatch):
    c = ai_ctx['c']
    tok = _register(c, 'plan_ai_revise')
    import ai_service.services as svc
    monkeypatch.setattr(svc, 'ai_revise_items', lambda *a, **kw: ({
        'items': [
            {'title': '第1阶段 · 基础', 'content': '目标：通读', 'estimated_minutes': 600, 'required': True},
            {'title': '第2阶段 · 练习', 'content': '目标：刷题', 'estimated_minutes': 900, 'required': True},
            {'title': '第3阶段 · 复盘', 'content': '目标：错题', 'estimated_minutes': 300, 'required': False},
        ],
    }, 'ai'))
    r = c.post('/api/learning/plan-templates/ai-revise', json={
        'subject': '数据库', 'instruction': '压缩到一半时间',
        'items': [{'title': '基础', 'estimated_minutes': 600},
                  {'title': '练习', 'estimated_minutes': 900}],
    }, headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['source'] == 'ai'
    assert len(body['items']) == 3


def test_ai_review_reads_template_items(ai_ctx, monkeypatch):
    c, db = ai_ctx['c'], ai_ctx['db']
    tok = _register(c, 'plan_ai_tpl')
    from database.models import PlanTemplate, PlanTemplateItem, User
    owner = User.query.filter_by(username='plan_ai_tpl').first()
    tpl = PlanTemplate(owner_id=owner.id, title='数据库架构', category='university',
                       is_framework=True, visibility='public', template_type='structured',
                       difficulty='medium', description='')
    db.session.add(tpl)
    db.session.flush()
    db.session.add_all([
        PlanTemplateItem(template_id=tpl.id, item_type='module', title='基础',
                         content='目标：通读', estimated_minutes=600, required=True, order_num=1),
        PlanTemplateItem(template_id=tpl.id, item_type='module', title='冲刺',
                         content='目标：真题', estimated_minutes=900, required=True, order_num=2),
    ])
    db.session.commit()

    import ai_service.services as svc
    seen = {}

    def fake(session, **kw):
        seen.update(kw)
        return REVIEW, 'rule'
    monkeypatch.setattr(svc, 'ai_review_framework', fake)

    r = c.post('/api/learning/plan-templates/ai-review',
               json={'template_id': tpl.id}, headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['source'] == 'rule'
    assert [s['title'] for s in seen['stages']] == ['基础', '冲刺']
    assert seen['subject'] == '数据库架构'
