# -*- coding: utf-8 -*-
"""v7.45 运营参数入库（P1-2 sys_config）护栏。

这个功能最容易回退的地方不是取值代码，而是**「页面上能改、业务读的还是常量」**——
那等于新造一类静默失效（方案 5.2 第 3 条与风险第 2 条点名的就是这个）。所以本文件
把四件事钉死：
1. 登记的每个参数：代码默认能被反射到（默认值不抄数、不会和常量漂），
   且登记过的接线文件里真的出现了 `cfg('key')`（不许有假开关）；
2. 每条参数逐条验「库值优先于代码默认」，撤掉覆盖回落默认，坏值回退且不抛；
3. 抽几个真实调用点（复习排期 / OJ 用例截断 / 竞赛权重）证明业务跟着库值走；
4. 管理接口只有教师能用，未登记参数改不了，改完立刻生效且能追到改动人。
"""
import json
import os

import pytest

from utils.sys_config import CONFIG_DEFAULTS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _auth(token):
    return {'Authorization': 'Bearer %s' % token}


def _register(client, username, role='student'):
    r = client.post('/api/register', json={
        'username': username, 'password': 'cfg-pw-123', 'role': role})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


@pytest.fixture(scope='module')
def cfg_ctx():
    import app as prod
    from database import db
    from database.models import SysConfig
    from utils.sys_config import invalidate, reset_table_cache

    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    from utils import security as sec
    if sec.limiter is not None:
        sec.limiter.enabled = False

    with prod.app.app_context():
        import database.models  # noqa: F401
        db.create_all()
        reset_table_cache()      # 取值层按进程缓存「表在不在」，建表后必须重探
        before = {r.key for r in SysConfig.query.all()}
        yield {'c': prod.app.test_client(), 'db': db}
        for row in SysConfig.query.filter(~SysConfig.key.in_(before or [''])).all():
            db.session.delete(row)
        db.session.commit()
        # 缓存与真实服务共用一个 Redis，收尾必须清干净，别让测试值误导线上取值
        invalidate()
        reset_table_cache()


def _reset(db):
    """清掉登记参数的覆盖行并失效缓存，避免跨用例串味（不动非本模块的 key）。"""
    from database.models import SysConfig
    from utils.sys_config import invalidate
    for row in SysConfig.query.filter(SysConfig.key.in_(list(CONFIG_DEFAULTS))).all():
        db.session.delete(row)
    db.session.commit()
    db.session.remove()
    invalidate()


def _set(db, key, value, user=None):
    from utils.sys_config import invalidate, set_cfg
    set_cfg(key, value, user=user)
    db.session.commit()
    db.session.remove()
    invalidate()


def _alt_value(vtype, default):
    """造一个与代码默认一定不同的合法覆盖值（按登记类型）。"""
    if vtype == 'int':
        base = default if isinstance(default, int) and not isinstance(default, bool) else 5
        return base + 7
    if vtype == 'float':
        base = default if isinstance(default, (int, float)) and not isinstance(default, bool) else 0.25
        return round(float(base) + 0.13, 4)
    if vtype == 'bool':
        return not bool(default)
    if vtype == 'json':
        return [99, 98] if isinstance(default, list) else {'alt': 1}
    return ('%s-alt' % default)[:96]


def _row_of(key):
    from utils.sys_config import effective_rows
    return next(r for r in effective_rows() if r['key'] == key)


# ═══════════════════ 1. 登记表与代码同源 ═══════════════════

def test_every_registered_key_resolves_code_default():
    """默认值靠反射常量、不抄数：source 解析不了说明常量被搬走或改名了。"""
    from utils.sys_config import resolve_dotted

    broken = []
    for key, meta in CONFIG_DEFAULTS.items():
        try:
            value = resolve_dotted(meta['source'])
        except Exception as e:
            broken.append('%s -> %s（%s）' % (key, meta['source'], e))
            continue
        if value is None:
            broken.append('%s -> %s 取到 None' % (key, meta['source']))
    assert not broken, '代码默认值解析失败：\n' + '\n'.join(broken)


def test_registered_key_is_actually_wired():
    """登记的前提是真接了线：接线文件里必须出现 cfg('key')，否则管理页改了也没人读。"""
    for key, meta in CONFIG_DEFAULTS.items():
        path = os.path.join(ROOT, *meta['wired'].split('/'))
        assert os.path.exists(path), '%s 的接线文件不存在：%s' % (key, meta['wired'])
        with open(path, encoding='utf-8') as f:
            text = f.read()
        assert "cfg('%s'" % key in text, (
            '%s 登记为可运营调整，但 %s 里没有 cfg() 调用（假开关）'
            % (key, meta['wired']))


def test_declared_type_is_parseable():
    """登记的 type 必须是取值层认识的类型，否则写进去的值永远读不出来。"""
    from utils.sys_config import _VALUE_TYPES

    bad = {k: m['type'] for k, m in CONFIG_DEFAULTS.items() if m['type'] not in _VALUE_TYPES}
    assert not bad, '未知参数类型：%s' % bad


# ═══════════════════ 2. 库值 > 代码默认 ═══════════════════

def test_no_override_uses_code_default(cfg_ctx):
    """库里一行都没有时，每条参数都取代码常量（新库开箱能跑）。"""
    from utils.sys_config import cfg, code_default

    _reset(cfg_ctx['db'])
    for key in CONFIG_DEFAULTS:
        assert cfg(key) == code_default(key), key
        assert _row_of(key)['source'] == 'default', key


@pytest.mark.parametrize('key', sorted(CONFIG_DEFAULTS))
def test_db_value_beats_code_default(cfg_ctx, key):
    """逐条参数验证「库值优先」，并验证撤掉覆盖后回到默认（方案第六节回归门）。"""
    from utils.sys_config import cfg, code_default, unset_cfg

    _reset(cfg_ctx['db'])
    meta = CONFIG_DEFAULTS[key]
    default = code_default(key)
    alt = _alt_value(meta['type'], default)

    _set(cfg_ctx['db'], key, alt)
    got = cfg(key)
    assert got != default, '%s 写了库值却没生效' % key
    assert got == alt, '%s 生效值 %r != 覆盖值 %r' % (key, got, alt)

    row = _row_of(key)
    assert row['source'] == 'db'
    assert row['default'] == default            # 来源面板同时给出代码默认，便于比对
    if meta['type'] == 'json':
        assert json.loads(row['effective_text']) == alt
    else:
        assert row['effective_text'] == str(alt)

    assert unset_cfg(key) is True
    cfg_ctx['db'].session.commit()
    cfg_ctx['db'].session.remove()
    from utils.sys_config import invalidate
    invalidate()
    assert cfg(key) == default
    assert _row_of(key)['source'] == 'default'
    assert unset_cfg(key) is False              # 已经没有覆盖行


def test_bad_db_value_falls_back_and_is_visible(cfg_ctx):
    """库里写了个不是数的值：业务不能被打断，但来源必须显示 broken，别装作生效了。"""
    from database.models import SysConfig
    from utils.sys_config import cfg, code_default, invalidate

    db = cfg_ctx['db']
    _reset(db)
    key = next(k for k, m in CONFIG_DEFAULTS.items() if m['type'] == 'int')
    db.session.add(SysConfig(key=key, value='不是数字', value_type='int', scope='global'))
    db.session.commit()
    db.session.remove()
    invalidate()

    assert cfg(key) == code_default(key)
    row = _row_of(key)
    assert row['source'] == 'broken'
    assert row['override'] == '不是数字'
    assert row['effective'] == code_default(key)
    _reset(db)


def test_unregistered_key_cannot_be_written(cfg_ctx):
    """没登记的参数写不进库（取值层与接口两道都拦，接口那条见第 4 节）。"""
    from utils.sys_config import set_cfg

    with pytest.raises(ValueError):
        set_cfg('upload.allowed_extensions', 'html')


# ═══════════════════ 3. 调用点跟着库值走 ═══════════════════

def test_review_schedule_follows_db_intervals(cfg_ctx):
    """复习间隔序列改成 [2,99]：排期天数来自库值，而不是代码里的 [1,3,7,16,35]。"""
    from database.models import ReviewItem
    from api.learning_engine import REVIEW_INTERVALS, schedule_next_review
    from utils.sys_config import cfg

    db = cfg_ctx['db']
    _reset(db)
    assert cfg('learning.review_intervals') == REVIEW_INTERVALS

    _set(db, 'learning.review_intervals', [2, 99])
    assert cfg('learning.review_intervals') == [2, 99]
    ri = ReviewItem(user_id=1, question_id=1)
    schedule_next_review(ri, correct=True)
    assert ri.interval_days == 2
    ri.repetitions = 1
    schedule_next_review(ri, correct=True)
    assert ri.interval_days == 99

    # 序列变短时越界取最后一个，不能 IndexError
    _set(db, 'learning.review_intervals', [7])
    ri.repetitions = 4
    schedule_next_review(ri, correct=True)
    assert ri.interval_days == 7

    # 空序列/非整数：回退代码常量，复习不许排到 0 天
    _set(db, 'learning.review_intervals', [])
    ri.repetitions = 0
    schedule_next_review(ri, correct=True)
    assert ri.interval_days == REVIEW_INTERVALS[0]


def test_oj_case_cap_follows_db_value(cfg_ctx):
    """用例上限降到 3：25 个用例只评 3 个（截断发生在评测入口，不只是页面上的数）。"""
    from oj.services import MAX_CASES, grade
    from utils.sys_config import cfg

    db = cfg_ctx['db']
    _reset(db)
    cases = [{'input': '', 'expected': ''}] * 25
    # 未知语言不真跑评测，但 total 反映的就是截断后的用例数
    assert grade('print(1)', 'cobol', cases)['total'] == MAX_CASES

    _set(db, 'oj.max_cases', 3)
    assert cfg('oj.max_cases') == 3
    assert grade('print(1)', 'cobol', cases)['total'] == 3

    # 坏档不许把用例截成 0 —— 那会让整题看起来「没有用例」
    _set(db, 'oj.max_cases', 0)
    assert grade('print(1)', 'cobol', cases)['total'] == MAX_CASES
    _reset(db)


def test_contest_weights_follow_db_values(cfg_ctx):
    """竞赛权重三级优先：卷面自带规则 > 运营参数 > 代码默认，且两段之和恒为 1。"""
    from competition.scoring import DEFAULT_SCORING_RULE, parse_scoring_rule

    db = cfg_ctx['db']
    _reset(db)
    assert parse_scoring_rule('') == (0.7, 0.3)

    _set(db, 'contest.weight_base', 1.0)
    _set(db, 'contest.weight_speed', 1.0)
    # 归一化不能只盯卷面那条路：库值 1.0/1.0 直接当得分系数会把每题满分抬到两倍
    assert parse_scoring_rule('') == (0.5, 0.5)
    assert sum(parse_scoring_rule('')) == 1.0
    assert parse_scoring_rule(json.dumps(
        {'base_ratio': 0.9, 'speed_ratio': 0.1})) == (0.9, 0.1)   # 卷面优先

    # 运营档写坏了（全 0）：回到代码默认，不能把得分算成 0/0
    _set(db, 'contest.weight_base', 0)
    _set(db, 'contest.weight_speed', 0)
    assert parse_scoring_rule('') == (DEFAULT_SCORING_RULE['base_ratio'],
                                      DEFAULT_SCORING_RULE['speed_ratio'])

    # 卷面规则不是对象（历史脏数据）：以前这里会抛 AttributeError 打断判分
    _reset(db)
    assert parse_scoring_rule('[1, 2]') == (0.7, 0.3)
    assert parse_scoring_rule('base=0.7') == (0.7, 0.3)
    _reset(db)


# ═══════════════════ 4. 管理接口 ═══════════════════

def test_config_api_requires_teacher(cfg_ctx):
    c = cfg_ctx['c']
    s_tok = _register(c, 'cfg_student')
    t_tok = _register(c, 'cfg_teacher', role='teacher')

    assert c.get('/api/system/configs').status_code == 401
    r = c.get('/api/system/configs', headers=_auth(s_tok))
    assert r.status_code == 403
    assert '教师' in r.get_json()['message']

    _reset(cfg_ctx['db'])
    r = c.get('/api/system/configs', headers=_auth(t_tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['total'] == len(body['configs']) > 0
    assert all({'key', 'source', 'effective', 'default'} <= set(x) for x in body['configs'])
    assert body['overridden'] == 0


def test_config_api_write_then_delete(cfg_ctx):
    from database.models import SysConfig
    from utils.sys_config import cfg

    db = cfg_ctx['db']
    c = cfg_ctx['c']
    _reset(db)
    t_tok = _register(c, 'cfg_write_teacher', role='teacher')

    r = c.put('/api/system/configs/homework.submit_points',
              json={'value': 42}, headers=_auth(t_tok))
    assert r.status_code == 200, r.get_json()
    row = r.get_json()['config']
    assert row['source'] == 'db' and row['effective'] == 42
    assert row['updated_by'] == 'cfg_write_teacher'   # 出了事能追到是谁改的
    assert cfg('homework.submit_points') == 42        # 同进程立即生效（提交后清缓存）

    r = c.delete('/api/system/configs/homework.submit_points', headers=_auth(t_tok))
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['config']['source'] == 'default'
    assert cfg('homework.submit_points') != 42
    assert db.session.get(SysConfig, 'homework.submit_points') is None

    # 没有覆盖行时撤销不是错误删除，但要说清「现在用的是默认值」
    r = c.delete('/api/system/configs/homework.submit_points', headers=_auth(t_tok))
    assert r.status_code == 404
    assert '默认' in r.get_json()['message']


def test_config_api_rejects_unregistered_and_bad_type(cfg_ctx):
    from database.models import SysConfig

    db = cfg_ctx['db']
    c = cfg_ctx['c']
    _reset(db)
    t_tok = _register(c, 'cfg_guard_teacher', role='teacher')
    s_tok = _register(c, 'cfg_guard_student')

    # 未登记（路径能命中路由，说明确实是被接口拒的，不是 404 页面）
    r = c.put('/api/system/configs/homework.not_registered',
              json={'value': 'html'}, headers=_auth(t_tok))
    assert r.status_code == 404, r.get_data(as_text=True)
    assert '未登记' in r.get_json()['message']

    # 学生连改都改不了
    r = c.put('/api/system/configs/homework.submit_points',
              json={'value': 1}, headers=_auth(s_tok))
    assert r.status_code == 403

    # 类型不符：400 且不落库（不许留一条读不出来的覆盖行）
    r = c.put('/api/system/configs/homework.submit_points',
              json={'value': '不是数'}, headers=_auth(t_tok))
    assert r.status_code == 400, r.get_json()
    assert db.session.get(SysConfig, 'homework.submit_points') is None

    # 缺 value
    r = c.put('/api/system/configs/homework.submit_points', json={}, headers=_auth(t_tok))
    assert r.status_code == 400
    _reset(db)
