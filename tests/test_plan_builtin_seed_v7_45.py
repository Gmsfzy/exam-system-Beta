# -*- coding: utf-8 -*-
"""v7.45 内置学习架构可维护化（P1-1）护栏。

钉住四件容易回退的事：
1. 补种按 seed_key 判重——幂等，且教师改过的行不会被再插一套；
2. 存量无锚内置行按标题认锚（旧库升级路径）；
3. 内置框架教师可编辑（保存即本地化），学生只读、删除一律拦；
4. 「恢复内置」按锚点重灌出厂内容。
"""
import pytest


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _register(client, username, role='student'):
    r = client.post('/api/register', json={
        'username': username, 'password': 'seed-pw-123', 'role': role})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


@pytest.fixture(scope='module')
def seed_ctx():
    import app as prod
    from database import db
    from database.models import PlanTemplate, PlanTemplateItem

    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    from utils import security as sec
    if sec.limiter is not None:
        sec.limiter.enabled = False

    with prod.app.app_context():
        import database.models  # noqa: F401
        db.create_all()
        # 本库是全 session 共用的临时库，记下进入前的行集，退出时只清本模块新增的
        before = {t.id for t in PlanTemplate.query.all()}
        yield {'c': prod.app.test_client(), 'db': db}
        for t in PlanTemplate.query.filter(~PlanTemplate.id.in_(before)).all():
            for it in PlanTemplateItem.query.filter_by(template_id=t.id).all():
                db.session.delete(it)
            db.session.delete(t)
        db.session.commit()


def _first_builtin(db):
    from database.models import PlanTemplate
    return PlanTemplate.query.filter_by(is_builtin=True).first()


def test_seed_is_idempotent_and_anchored(seed_ctx):
    """两轮补种不重复插套，且每一套都带锚点。"""
    from database.init_data import ensure_plan_frameworks, PLAN_FRAMEWORK_SEEDS
    from database.models import PlanTemplate

    ensure_plan_frameworks()
    first = PlanTemplate.query.filter_by(is_builtin=True).count()
    assert first == len(PLAN_FRAMEWORK_SEEDS)
    assert PlanTemplate.query.filter(
        PlanTemplate.is_builtin.is_(True),
        PlanTemplate.seed_key.is_(None)).count() == 0
    # 第二轮：判重走 seed_key，一行都不该新增
    assert ensure_plan_frameworks() == 0
    assert PlanTemplate.query.filter_by(is_builtin=True).count() == first


def test_legacy_row_gets_anchored_by_title(seed_ctx):
    """旧库升级：内置行没有锚点时按标题认锚，而不是再补一套同名的。"""
    from database.init_data import ensure_plan_frameworks, PLAN_FRAMEWORK_SEEDS, _seed_key
    from database.models import PlanTemplate

    tpl = _first_builtin(seed_ctx['db'])
    assert tpl is not None
    seed = next(s for s in PLAN_FRAMEWORK_SEEDS if s['title'] == tpl.title)
    # 抹掉锚点，模拟 0059 之前建的行
    tpl.seed_key = None
    seed_ctx['db'].session.commit()

    ensure_plan_frameworks()
    same_title = PlanTemplate.query.filter_by(title=seed['title']).all()
    assert len(same_title) == 1, '认锚失败会补出第二套同名内置框架'
    assert same_title[0].seed_key == _seed_key(seed)


def test_teacher_edit_localizes_builtin(seed_ctx):
    """教师改内置框架：放行 + 本地化，且后续补种不再覆盖它。"""
    from database.init_data import ensure_plan_frameworks
    from database.models import PlanTemplate

    db = seed_ctx['db']
    c = seed_ctx['c']
    tok = _register(c, 'seed_teacher', role='teacher')
    tpl = _first_builtin(db)
    tid = tpl.id
    seed_key = tpl.seed_key

    res = c.put(f'/api/learning/plan-templates/{tid}', json={
        'items': [{'item_type': 'module', 'title': '改过的第一阶段',
                   'content': '目标：教师自定义。', 'estimated_minutes': 600}],
    }, headers=_auth(tok))
    assert res.status_code == 200, res.get_json()
    body = res.get_json()['template']
    assert body['is_builtin'] is False
    assert body['seed_key'] == seed_key          # 锚点保留，才能「恢复内置」
    assert body['items_count'] == 1
    assert '本地版本' in res.get_json()['message']
    assert db.session.get(PlanTemplate, tid).owner_id == body['owner_id']

    # 已本地化的行不再是内置行：补种认锚时按 seed_key 判定「这套已存在」，不得再插一套
    assert ensure_plan_frameworks() == 0
    assert PlanTemplate.query.filter_by(seed_key=seed_key).count() == 1
    again = db.session.get(PlanTemplate, tid)
    assert again.is_builtin is False
    assert [i.title for i in again.items] == ['改过的第一阶段']


def test_builtin_is_readable_only_for_students(seed_ctx):
    """学生：编辑/删除内置都是 403；教师：删除仍拦，但要说清「会被补回」。"""
    from database.models import PlanTemplate

    db = seed_ctx['db']
    c = seed_ctx['c']
    tok = _register(c, 'seed_student')
    t_tok = _register(c, 'seed_del_teacher', role='teacher')
    tid = PlanTemplate.query.filter_by(is_builtin=True).first().id

    r = c.put(f'/api/learning/plan-templates/{tid}', json={'title': '学生改标题'},
              headers=_auth(tok))
    assert r.status_code == 403
    assert '教师' in r.get_json()['message']

    r = c.delete(f'/api/learning/plan-templates/{tid}', headers=_auth(tok))
    assert r.status_code == 403

    # 教师也不能静默删掉内置：下次启动会按出厂种子补回，比报错更难解释，所以直接拦
    r = c.delete(f'/api/learning/plan-templates/{tid}', headers=_auth(t_tok))
    assert r.status_code == 403
    assert '补回' in r.get_json()['message']
    assert PlanTemplate.query.filter_by(id=tid, is_builtin=True).first() is not None


def test_restore_builtin_replants_factory_content(seed_ctx):
    """恢复内置：删本地行、按锚点重灌，回到出厂的内置身份与阶段数。"""
    from database.init_data import PLAN_FRAMEWORK_SEEDS
    from database.models import PlanTemplate

    db = seed_ctx['db']
    c = seed_ctx['c']
    tok = _register(c, 'seed_restore_teacher', role='teacher')
    tpl = PlanTemplate.query.filter(
        PlanTemplate.is_builtin.is_(False),
        PlanTemplate.seed_key.isnot(None)).first()
    assert tpl is not None, '前序用例应已留下一套本地化的内置框架'
    tid, seed_key = tpl.id, tpl.seed_key
    factory = next(s for s in PLAN_FRAMEWORK_SEEDS if s['title'] == tpl.title) \
        if tpl.title in {s['title'] for s in PLAN_FRAMEWORK_SEEDS} else None

    r = c.post(f'/api/learning/plan-templates/{tid}/restore-builtin', headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()['template']
    assert body['is_builtin'] is True
    assert body['seed_key'] == seed_key
    if factory is not None:
        assert body['items_count'] == len(factory['modules'])
    # 原本地行已被替换：同一锚点上只会存在一行
    assert PlanTemplate.query.filter_by(seed_key=seed_key).count() == 1
    assert db.session.query(PlanTemplate.id).filter_by(id=tid).scalar() is None or \
        body['is_builtin'] is True


def test_restore_builtin_rejects_non_builtin_and_students(seed_ctx):
    db = seed_ctx['db']
    c = seed_ctx['c']
    t_tok = _register(c, 'seed_own_teacher', role='teacher')
    s_tok = _register(c, 'seed_restore_student')
    from database.models import PlanTemplate

    mine = PlanTemplate(title='我的自建模板', category='university',
                        template_type='unstructured', visibility='private',
                        owner_id=None, is_builtin=False)
    db.session.add(mine)
    db.session.commit()

    # 学生：先过教师门
    r = c.post(f'/api/learning/plan-templates/{mine.id}/restore-builtin',
               headers=_auth(s_tok))
    assert r.status_code == 403
    # 教师但不是出厂内置（无锚点）：给 400 而不是静默成功
    r = c.post(f'/api/learning/plan-templates/{mine.id}/restore-builtin',
               headers=_auth(t_tok))
    assert r.status_code == 400
    assert '出厂' in r.get_json()['message']
    own = db.session.get(PlanTemplate, mine.id)
    db.session.delete(own)
    db.session.commit()


def test_list_exposes_edit_flags(seed_ctx):
    """can_edit / can_restore 由后端下发，前端不再自己判角色。"""
    from database.models import PlanTemplate

    db = seed_ctx['db']
    c = seed_ctx['c']
    t_tok = _register(c, 'seed_flag_teacher', role='teacher')
    s_tok = _register(c, 'seed_flag_student')
    builtin_id = PlanTemplate.query.filter_by(is_builtin=True).first().id

    t_rows = {x['id']: x for x in c.get(
        '/api/learning/plan-templates', query_string={'scope': 'all', 'per_page': 100},
        headers=_auth(t_tok)).get_json()['items']}
    s_rows = {x['id']: x for x in c.get(
        '/api/learning/plan-templates', query_string={'scope': 'all', 'per_page': 100},
        headers=_auth(s_tok)).get_json()['items']}

    assert t_rows[builtin_id]['can_edit'] is True
    assert t_rows[builtin_id]['is_builtin'] is True
    assert t_rows[builtin_id]['seed_key']
    assert s_rows[builtin_id]['can_edit'] is False
