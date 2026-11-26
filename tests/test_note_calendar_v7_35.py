# -*- coding: utf-8 -*-
"""v7.35 日历式日报：按指定日期 get-or-create（前端月历点任意日期）。

只测后端契约，日历渲染属于前端；重点守两件事：
- 显式 date 必须真的决定标题与分类，而不是被 local_today 覆盖；
- 非法日期要 400，不能静默落到今天，否则用户点错一格会写错一篇笔记。
"""
import pytest


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _register(client, username):
    r = client.post('/api/register', json={
        'username': username, 'password': 'cal-pw-123', 'role': 'student'})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    return body['token']


@pytest.fixture(scope='module')
def cal_ctx():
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


def test_explicit_date_creates_that_day(cal_ctx):
    c = cal_ctx['c']
    tok = _register(c, 'cal_day')
    r = c.post('/api/learning/notes/daily', json={'period': 'day', 'date': '2026-03-05'},
               headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d['created'] is True
    assert d['note']['title'] == '2026-03-05'
    assert d['note']['category'] == '每日笔记'
    # 再点同一格：不能建第二篇
    again = c.post('/api/learning/notes/daily', json={'period': 'day', 'date': '2026-03-05'},
                   headers=_auth(tok)).get_json()
    assert again['created'] is False and again['note']['id'] == d['note']['id']


def test_date_anchors_week_and_month(cal_ctx):
    c = cal_ctx['c']
    tok = _register(c, 'cal_period')
    w = c.post('/api/learning/notes/daily',
               json={'period': 'week', 'date': '2026-03-05'}, headers=_auth(tok)).get_json()
    assert w['note']['title'] == '2026-W10'          # 2026-03-05 属于第 10 周
    m = c.post('/api/learning/notes/daily',
               json={'period': 'month', 'date': '2026-03-05'}, headers=_auth(tok)).get_json()
    assert m['note']['title'] == '2026-03'


def test_invalid_date_is_rejected(cal_ctx):
    c = cal_ctx['c']
    tok = _register(c, 'cal_bad')
    r = c.post('/api/learning/notes/daily', json={'period': 'day', 'date': '2026-13-99'},
               headers=_auth(tok))
    assert r.status_code == 400
    assert 'YYYY-MM-DD' in r.get_json()['message']
    assert c.get('/api/learning/notes', headers=_auth(tok)).get_json()['total'] == 0
