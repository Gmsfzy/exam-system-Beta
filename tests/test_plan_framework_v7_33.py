# -*- coding: utf-8 -*-
"""v7.33 学习架构增强：阶段预览 / 分类口径 / 复制副本 / 带周投入的排期。

这些用例守的是「帮不会规划的人生成可执行计划」这条主链路上最容易出偏差的地方：
- 学习架构页的分类/学科计数必须只算框架，否则标签数字与列表对不上；
- 列表卡片要能看到阶段骨架，而不是只有「4 个阶段」；
- 内置架构不可改，复制副本必须连同阶段条目一起深拷贝；
- 生成计划带「开始日期 + 每周投入」时，起止日期与阶段周区间要能对上。
"""
import pytest

from api.learning_routes import _framework_schedule


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _register(client, username):
    r = client.post('/api/register', json={
        'username': username, 'password': 'plan-pw-123', 'role': 'student'})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    return body['token'], body['user']


@pytest.fixture(scope='module')
def plan_ctx():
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
        yield {'c': prod.app.test_client(), 'app': prod.app, 'db': db}
        db.session.remove()


def _mk_template(db, owner_id=None, *, title, category='university',
                 is_framework=True, visibility='public', is_builtin=False,
                 module_count=3, minutes=1200):
    from database.models import PlanTemplate, PlanTemplateItem

    tpl = PlanTemplate(
        title=title, description='测试学习架构', category=category,
        is_framework=is_framework, is_builtin=is_builtin,
        template_type='structured', visibility=visibility,
        difficulty='medium', owner_id=owner_id,
    )
    db.session.add(tpl)
    db.session.flush()
    for i in range(1, module_count + 1):
        db.session.add(PlanTemplateItem(
            template_id=tpl.id, item_type='module' if is_framework else 'text',
            title=f'阶段{i}', content=f'阶段{i}的目标与产出',
            required=True, estimated_minutes=minutes, order_num=i,
        ))
    db.session.commit()
    return tpl


# ── 纯函数：排期算法 ───────────────────────────────────────────────

def test_framework_schedule_weeks_and_boundaries(plan_ctx):
    from datetime import date

    class _It:
        def __init__(self, title, minutes):
            self.title = title
            self.estimated_minutes = minutes
            self.required = True
            self.course = self.chapter = self.knowledge_point = None
            self.url = self.file_name = None

    items = [_It('阶段1', 1200), _It('阶段2', 1200), _It('阶段3', 1200)]
    s = _framework_schedule(items, date(2026, 3, 2), 10)
    # 每周 10 小时 = 600 分钟，每阶段 1200 分钟 → 每阶段 2 周，共 6 周
    assert s['weeks'] == 6 and s['total_hours'] == 60.0
    assert s['start_date'] == '2026-03-02'
    assert s['end_date'] == '2026-04-12'
    assert [(x['start_week'], x['end_week']) for x in s['stages']] == [(1, 2), (3, 4), (5, 6)]
    assert s['stages'][0]['start_date'] == '2026-03-02'
    assert s['stages'][0]['end_date'] == '2026-03-15'


# ── 分类/学科计数口径 ─────────────────────────────────────────────

def test_category_counts_follow_framework_filter(plan_ctx):
    c, db = plan_ctx['c'], plan_ctx['db']
    token, _ = _register(c, 'plan-cat-user')

    base_fw = c.get('/api/learning/plan-templates/categories',
                    query_string={'framework': '1'}, headers=_auth(token)).get_json()
    base_all = c.get('/api/learning/plan-templates/categories',
                     headers=_auth(token)).get_json()
    fw_before = {x['key']: x['count'] for x in base_fw}['university']
    all_before = {x['key']: x['count'] for x in base_all}['university']

    _mk_template(db, title='计数测试-框架', is_framework=True)
    _mk_template(db, title='计数测试-素材', is_framework=False)

    fw_after = {x['key']: x['count'] for x in c.get(
        '/api/learning/plan-templates/categories',
        query_string={'framework': '1'}, headers=_auth(token)).get_json()}['university']
    all_after = {x['key']: x['count'] for x in c.get(
        '/api/learning/plan-templates/categories',
        headers=_auth(token)).get_json()}['university']

    assert fw_after == fw_before + 1
    assert all_after == all_before + 2


def test_subject_counts_follow_framework_filter(plan_ctx):
    c, db = plan_ctx['c'], plan_ctx['db']
    token, _ = _register(c, 'plan-subj-user')
    from database.models import PlanSubject

    subj = PlanSubject(name='计数学科', category='middle', owner_id=None)
    db.session.add(subj)
    db.session.commit()
    _mk_template(db, title='学科计数-框架', category='middle', is_framework=True)
    _mk_template(db, title='学科计数-素材', category='middle', is_framework=False)
    # 直接给两个模板挂同一学科
    from database.models import PlanTemplate
    for t in PlanTemplate.query.filter(PlanTemplate.title.in_(
            ['学科计数-框架', '学科计数-素材'])).all():
        t.subject_id = subj.id
    db.session.commit()

    fw = c.get('/api/learning/plan-templates/subjects',
               query_string={'category': 'middle', 'framework': '1'},
               headers=_auth(token)).get_json()
    all_ = c.get('/api/learning/plan-templates/subjects',
                 query_string={'category': 'middle'}, headers=_auth(token)).get_json()
    fw_cnt = next(x['templates_count'] for x in fw if x['id'] == subj.id)
    all_cnt = next(x['templates_count'] for x in all_ if x['id'] == subj.id)
    assert fw_cnt == 1 and all_cnt == 2


# ── 列表阶段预览 / 复制副本 ────────────────────────────────────────

def test_list_returns_stage_preview(plan_ctx):
    c, db = plan_ctx['c'], plan_ctx['db']
    token, _ = _register(c, 'plan-list-user')
    tpl = _mk_template(db, title='列表阶段预览架构', module_count=4)

    res = c.get('/api/learning/plan-templates',
                query_string={'scope': 'all', 'framework': '1', 'q': '列表阶段预览'},
                headers=_auth(token))
    assert res.status_code == 200
    item = next(x for x in res.get_json()['items'] if x['id'] == tpl.id)
    assert [s['title'] for s in item['stages']] == ['阶段1', '阶段2', '阶段3', '阶段4']
    assert item['stages_more'] == 0


def test_fork_copies_items_and_is_private(plan_ctx):
    c, db = plan_ctx['c'], plan_ctx['db']
    token, user = _register(c, 'plan-fork-user')
    tpl = _mk_template(db, owner_id=None, title='内置可复制架构',
                       is_builtin=True, module_count=3)

    res = c.post(f'/api/learning/plan-templates/{tpl.id}/fork', headers=_auth(token))
    assert res.status_code == 201, res.get_json()
    body = res.get_json()
    assert body['template']['is_builtin'] is False
    assert body['template']['is_mine'] is True
    assert body['template']['visibility'] == 'private'
    assert body['template']['items_count'] == 3
    assert body['template']['title'].endswith('（副本）')


# ── 生成计划排期 ──────────────────────────────────────────────────

def test_use_framework_with_schedule(plan_ctx):
    c, db = plan_ctx['c'], plan_ctx['db']
    token, _ = _register(c, 'plan-use-user')
    tpl = _mk_template(db, title='带排期的架构', module_count=3, minutes=1200)

    res = c.post(f'/api/learning/plan-templates/{tpl.id}/use', json={
        'title': '我的排期计划', 'start_date': '2026-03-02', 'weekly_hours': 10,
    }, headers=_auth(token))
    assert res.status_code == 201, res.get_json()
    body = res.get_json()
    s = body['schedule']
    assert s['weeks'] == 6 and s['end_date'] == '2026-04-12'

    from database.models import LearningPath
    path = db.session.get(LearningPath, body['path_id'])
    assert path is not None
    assert path.start_date.isoformat() == '2026-03-02'
    assert path.target_end_date.isoformat() == '2026-04-12'
    assert path.target_hours == 60
    assert '每周 10 小时' in (path.description or '')


def test_use_framework_rejects_bad_weekly_hours(plan_ctx):
    c, db = plan_ctx['c'], plan_ctx['db']
    token, _ = _register(c, 'plan-use-bad')
    tpl = _mk_template(db, title='坏周投入架构')
    res = c.post(f'/api/learning/plan-templates/{tpl.id}/use', json={
        'weekly_hours': 0,
    }, headers=_auth(token))
    assert res.status_code == 400


# ── v7.36 只排必修 / 选修跳过 ─────────────────────────────────────

def _add_item(db, tpl, title, minutes, required, order):
    from database.models import PlanTemplateItem
    db.session.add(PlanTemplateItem(
        template_id=tpl.id, item_type='module', title=title,
        content='目标与产出', required=required,
        estimated_minutes=minutes, order_num=order,
    ))
    db.session.commit()


def test_use_can_skip_optional_stages(plan_ctx):
    c, db = plan_ctx['c'], plan_ctx['db']
    token, _ = _register(c, 'plan-opt-user')
    tpl = _mk_template(db, title='含选修的架构', module_count=2, minutes=600)
    _add_item(db, tpl, '选修阶段', 600, False, 3)

    # 关闭「包含选修」：排期与节点都只应有必修的两段
    body = c.post(f'/api/learning/plan-templates/{tpl.id}/use', json={
        'title': '只排必修', 'start_date': '2026-03-02', 'weekly_hours': 10,
        'include_optional': False,
    }, headers=_auth(token)).get_json()
    assert body['nodes_count'] == 2
    assert [s['title'] for s in body['schedule']['stages']] == ['阶段1', '阶段2']
    assert body['schedule']['total_hours'] == 20.0

    from database.models import LearningPathNode
    nodes = LearningPathNode.query.filter_by(path_id=body['path_id']) \
        .order_by(LearningPathNode.order_num).all()
    assert [n.title for n in nodes] == ['阶段1', '阶段2']

    # 缺省仍保持旧行为：包含选修
    body2 = c.post(f'/api/learning/plan-templates/{tpl.id}/use', json={
        'title': '含选修', 'start_date': '2026-03-02', 'weekly_hours': 10,
    }, headers=_auth(token)).get_json()
    assert body2['nodes_count'] == 3


def test_use_rejects_all_optional_when_skipped(plan_ctx):
    c, db = plan_ctx['c'], plan_ctx['db']
    token, _ = _register(c, 'plan-opt-only')
    tpl = _mk_template(db, title='纯选修架构', module_count=0)
    _add_item(db, tpl, '选修甲', 300, False, 1)
    _add_item(db, tpl, '选修乙', 300, False, 2)

    res = c.post(f'/api/learning/plan-templates/{tpl.id}/use', json={
        'include_optional': False,
    }, headers=_auth(token))
    assert res.status_code == 400
    assert '选修' in res.get_json()['message']
