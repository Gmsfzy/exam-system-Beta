# -*- coding: utf-8 -*-
"""v7.34 Obsidian 风格工作区：frontmatter 属性 / 别名解析 / 改名自动改链 / 周记月记。

仍然零迁移：属性与别名都存在正文开头的 YAML frontmatter 里，后端只解析不落库，
因此这里重点守住三件容易悄悄坏掉的事：
- 别名必须参与双链与图谱解析，否则「改了标题但引用旧名」看起来就像链接坏了；
- 改标题只改本人其它笔记中的 [[旧名]]，绝不能顺手改别人的正文；
- 周记/月记与日报同一套 get-or-create，连点不能建出第二篇。
"""
import pytest


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _register(client, username):
    r = client.post('/api/register', json={
        'username': username, 'password': 'ws-pw-123', 'role': 'student'})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    return body['token'], body['user']


@pytest.fixture(scope='module')
def ws_ctx():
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


def _mk_note(client, token, **kw):
    payload = {'title': kw.get('title', '无题'), 'content': kw.get('content', '正文'),
               'category': kw.get('category'), 'tags': kw.get('tags')}
    r = client.post('/api/learning/notes', json=payload, headers=_auth(token))
    assert r.status_code == 200, r.get_json()
    return r.get_json()['note']


def _graph(client, token):
    r = client.get('/api/learning/notes/graph', headers=_auth(token))
    assert r.status_code == 200
    return r.get_json()


# ── frontmatter 属性与别名 ─────────────────────────────────────

def test_frontmatter_aliases_and_properties_surface(ws_ctx):
    c = ws_ctx['c']
    tok, _ = _register(c, 'ws_fm')
    content = ('---\n'
               'aliases:\n'
               '  - 线代\n'
               '  - 矩阵\n'
               '难度: 中\n'
               '---\n\n'
               '## 正文\n')
    n = _mk_note(c, tok, title='线性代数', content=content)
    assert n['aliases'] == ['线代', '矩阵']
    assert n['properties'] == {'难度': '中'}
    # 列表接口（brief）也要带别名：左栏 alias: 搜索与双链索引都靠它
    items = c.get('/api/learning/notes', headers=_auth(tok)).get_json()['items']
    hit = [x for x in items if x['id'] == n['id']][0]
    assert hit['aliases'] == ['线代', '矩阵']
    assert 'content' not in hit


def test_frontmatter_inline_list_and_missing_block(ws_ctx):
    c = ws_ctx['c']
    tok, _ = _register(c, 'ws_fm2')
    n = _mk_note(c, tok, title='短语', content='---\naliases: [导数, 微分]\n---\n正文')
    assert n['aliases'] == ['导数', '微分']
    plain = _mk_note(c, tok, title='无属性', content='没有 frontmatter')
    assert plain['aliases'] == [] and plain['properties'] == {}


# ── 别名参与双链与图谱 ───────────────────────────────────────

def test_alias_resolves_wiki_edges(ws_ctx):
    c = ws_ctx['c']
    tok, _ = _register(c, 'ws_alias')
    target = _mk_note(c, tok, title='矩阵特征值', content='---\naliases: [eigenvalue]\n---\n定义')
    src = _mk_note(c, tok, title='复习提纲', content='参见 [[eigenvalue]] 与 [[矩阵特征值]]')
    g = _graph(c, tok)
    pairs = {(e['source'], e['target']) for e in g['edges']}
    assert (src['id'], target['id']) in pairs
    # 同一目标被标题和别名各引一次，只应形成一条边
    assert len([e for e in g['edges'] if e['source'] == src['id']]) == 1
    assert not [m for m in g['missing'] if m['title'] == 'eigenvalue']


# ── 标题改名自动改链 ─────────────────────────────────────────

def test_rename_rewrites_references_in_own_notes(ws_ctx):
    c = ws_ctx['c']
    tok, _ = _register(c, 'ws_rename')
    a = _mk_note(c, tok, title='旧名字', content='目标正文')
    b = _mk_note(c, tok, title='引用者',
                 content='先看 [[旧名字]]，再看 [[旧名字|别名]]，最后 [[旧名字#小节]]。')
    r = c.put(f"/api/learning/notes/{a['id']}", json={'title': '新名字'}, headers=_auth(tok))
    assert r.status_code == 200
    assert r.get_json()['relinked'] == 1
    body = c.get(f"/api/learning/notes/{b['id']}", headers=_auth(tok)).get_json()['content']
    assert '[[新名字]]' in body and '[[新名字|别名]]' in body and '[[新名字#小节]]' in body
    assert '旧名字' not in body
    # 边表同步：图谱仍能连上
    g = _graph(c, tok)
    assert {e['target'] for e in g['edges'] if e['source'] == b['id']} == {a['id']}


def test_rename_does_not_touch_other_users(ws_ctx):
    c = ws_ctx['c']
    owner, _ = _register(c, 'ws_rename_owner')
    other, _ = _register(c, 'ws_rename_other')
    a = _mk_note(c, owner, title='共享名', content='正文')
    b = _mk_note(c, other, title='别人的笔记', content='我也写了 [[共享名]]')
    c.put(f"/api/learning/notes/{a['id']}", json={'title': '改名后'}, headers=_auth(owner))
    kept = c.get(f"/api/learning/notes/{b['id']}", headers=_auth(other)).get_json()['content']
    assert '[[共享名]]' in kept          # 他人正文一字未动


# ── 周记 / 月记 ─────────────────────────────────────────────

def test_weekly_and_monthly_are_idempotent(ws_ctx):
    from utils.timeutil import local_today
    c = ws_ctx['c']
    tok, _ = _register(c, 'ws_period')
    today = local_today()
    iso = today.isocalendar()
    week_title = f'{iso[0]}-W{iso[1]:02d}'
    month_title = today.strftime('%Y-%m')

    w1 = c.post('/api/learning/notes/daily', json={'period': 'week'}, headers=_auth(tok)).get_json()
    assert w1['created'] is True and w1['period'] == 'week'
    assert w1['note']['title'] == week_title
    assert w1['note']['category'] == '每周笔记'
    assert '本周学了什么' in w1['note']['content']
    w2 = c.post('/api/learning/notes/daily', json={'period': 'week'}, headers=_auth(tok)).get_json()
    assert w2['created'] is False and w2['note']['id'] == w1['note']['id']

    m1 = c.post('/api/learning/notes/daily', json={'period': 'month'}, headers=_auth(tok)).get_json()
    assert m1['created'] is True and m1['note']['title'] == month_title
    assert m1['note']['category'] == '每月笔记'
    m2 = c.post('/api/learning/notes/daily', json={'period': 'month'}, headers=_auth(tok)).get_json()
    assert m2['created'] is False and m2['note']['id'] == m1['note']['id']

    items = c.get('/api/learning/notes', headers=_auth(tok)).get_json()['items']
    assert len([n for n in items if n['title'] == week_title]) == 1
    assert len([n for n in items if n['title'] == month_title]) == 1


def test_periodic_invalid_period_falls_back_to_day(ws_ctx):
    from utils.timeutil import local_today
    c = ws_ctx['c']
    tok, _ = _register(c, 'ws_period2')
    d = c.post('/api/learning/notes/daily', json={'period': 'year'}, headers=_auth(tok)).get_json()
    assert d['period'] == 'day'
    assert d['note']['title'] == local_today().strftime('%Y-%m-%d')
