# -*- coding: utf-8 -*-
"""v7.29 Obsidian 第二批：嵌套标签树 / 每日笔记 / Markdown 导入导出。

仍然零迁移——嵌套标签只是 tags 里的斜杠写法，每日笔记复用「标题 == 上海日历日」
这一约定，模板放前端 localStorage（所以本文件不测模板存储，只测后端契约）。
用例重点是三件容易出事的地方：
- 父标签筛选必须含子标签，且不能把「编程思想」这种同前缀不同层的标签误纳；
- 每日笔记连点只能有一篇，日期口径必须是 local_today（按 UTC 日切会在本地
  00:00–07:59 拿到「昨天」）；
- 导入只能新建、绝不按标题覆盖已有笔记正文，且不能吞掉不属于导出格式的引用行。
"""
import pytest

from api.learning_routes import _build_tag_tree


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _register(client, username, role='student'):
    r = client.post('/api/register', json={
        'username': username, 'password': 'obs-pw-123', 'role': role})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    return body['token'], body['user']


@pytest.fixture(scope='module')
def obs_ctx():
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


# ── 标签树构建口径（纯函数）────────────────────────────────────────

def _flatten(nodes):
    """把标签树拍成 {path: 节点}，逐层都要能取到"""
    out = {}
    for n in nodes:
        out[n['path']] = n
        out.update(_flatten(n['children']))
    return out


def test_parent_count_includes_descendants():
    tree = _build_tag_tree([('编程/Python', 2), ('编程/Python/FastAPI', 1), ('英语', 3)])
    by_path = _flatten(tree)
    py = by_path['编程/Python']
    # own 只算恰好打上这个全名的，count 含所有子孙
    assert py['own'] == 2 and py['count'] == 3
    assert by_path['编程']['own'] == 0 and by_path['编程']['count'] == 3
    assert by_path['英语']['count'] == 3 and by_path['英语']['children'] == []
    assert [c['path'] for c in py['children']] == ['编程/Python/FastAPI']


def test_empty_segments_are_collapsed():
    # 「 /A 」这种手滑写法归一到 A，不产生空名节点
    tree = _build_tag_tree([(' /A ', 1), ('/', 1), ('', 5)])
    assert [n['path'] for n in tree] == ['A']
    assert tree[0]['count'] == 1


def test_tags_endpoint_shape_and_requires_login(obs_ctx):
    c = obs_ctx['c']
    assert c.get('/api/learning/notes/tags').status_code == 401
    tok, _ = _register(c, 'obs_tags')
    _mk_note(c, tok, title='T1', tags=['数学/线代', '数学/线代'])
    r = c.get('/api/learning/notes/tags', headers=_auth(tok))
    assert r.status_code == 200
    body = r.get_json()
    assert body['nested'] is True
    flat = {d['tag']: d['count'] for d in body['flat']}
    assert flat['数学/线代'] == 1          # 同一篇里重复标签不重复计数
    assert [n['path'] for n in body['tree']] == ['数学']
    assert body['tree'][0]['count'] == 1


def test_tag_deep_covers_children_but_not_same_prefix_sibling(obs_ctx):
    c = obs_ctx['c']
    tok, _ = _register(c, 'obs_deeptag')
    a = _mk_note(c, tok, title='A', tags=['编程/Python'])
    b = _mk_note(c, tok, title='B', tags=['编程'])
    _mk_note(c, tok, title='C', tags=['编程思想'])     # 同前缀但不同层级，不该命中

    def titles(**params):
        r = c.get('/api/learning/notes', query_string=params, headers=_auth(tok))
        assert r.status_code == 200
        return sorted(n['title'] for n in r.get_json()['items'])

    assert titles(tag_deep='编程') == ['A', 'B']
    assert titles(tag_deep='编程/Python') == ['A']
    # 旧的精确匹配参数保持原语义，不能被深匹配带偏
    assert titles(tag='编程') == ['B']


# ── 每日笔记 ─────────────────────────────────────────────────────

def test_daily_note_is_idempotent(obs_ctx):
    from utils.timeutil import local_today
    c = obs_ctx['c']
    tok, _ = _register(c, 'obs_daily')
    day = local_today().strftime('%Y-%m-%d')

    r1 = c.post('/api/learning/notes/daily', json={}, headers=_auth(tok))
    assert r1.status_code == 200, r1.get_json()
    d1 = r1.get_json()
    # 第一次点：标题就是上海日历日，并且真的带了日报骨架
    assert d1['created'] is True and d1['date'] == day
    assert d1['note']['title'] == day
    assert '今天学了什么' in d1['note']['content']

    r2 = c.post('/api/learning/notes/daily', json={}, headers=_auth(tok))
    d2 = r2.get_json()
    assert d2['created'] is False and d2['note']['id'] == d1['note']['id']

    items = c.get('/api/learning/notes', headers=_auth(tok)).get_json()['items']
    assert len([n for n in items if n['title'] == day]) == 1
    # source 仍是 manual：本轮刻意不给 StudyNote.source 加 'daily' 取值（有 CHECK 白名单）
    assert d1['note']['source'] == 'manual'


def test_daily_note_keeps_user_edits(obs_ctx):
    c = obs_ctx['c']
    tok, _ = _register(c, 'obs_daily2')
    d = c.post('/api/learning/notes/daily', json={}, headers=_auth(tok)).get_json()['note']
    r = c.put(f"/api/learning/notes/{d['id']}", json={'content': '今天只写了五行'},
              headers=_auth(tok))
    assert r.status_code == 200
    again = c.post('/api/learning/notes/daily', json={}, headers=_auth(tok)).get_json()['note']
    assert again['content'] == '今天只写了五行'      # 二次进入绝不回灌模板覆盖正文


# ── 导出 ─────────────────────────────────────────────────────────

def test_export_has_meta_and_full_body(obs_ctx):
    c = obs_ctx['c']
    tok, _ = _register(c, 'obs_export')
    n = _mk_note(c, tok, title='矩阵的特征值', content='## 定义\n$Av = \\lambda v$',
                 category='课堂', tags=['数学/线代', '期末'])
    r = c.get(f"/api/learning/notes/{n['id']}/export.md", headers=_auth(tok))
    assert r.status_code == 200
    assert 'text/markdown' in (r.headers.get('Content-Type') or '')
    body = r.get_data(as_text=True)
    assert body.startswith('# 矩阵的特征值')
    assert '> 分类：课堂' in body and '> 标签：数学/线代、期末' in body
    assert '> 可见性：私有' in body
    assert '## 定义' in body and '$Av = \\lambda v$' in body   # 正文原样带走
    assert 'attachment;' in r.headers.get('Content-Disposition', '')


def test_export_gated_by_owner_or_public(obs_ctx):
    c = obs_ctx['c']
    tok, _ = _register(c, 'obs_export_owner')
    other, _ = _register(c, 'obs_export_other')
    priv = _mk_note(c, tok, title='只看自己可见')
    # 私有笔记对外一律 404，不泄露存在性（与详情阅读口径一致）
    assert c.get(f"/api/learning/notes/{priv['id']}/export.md",
                 headers=_auth(other)).status_code == 404
    assert c.get(f"/api/learning/notes/{priv['id']}/export.md").status_code == 401
    pub = _mk_note(c, tok, title='公开可下载', content='给同学看的正文')
    c.put(f"/api/learning/notes/{pub['id']}/public", json={'is_public': True}, headers=_auth(tok))
    r = c.get(f"/api/learning/notes/{pub['id']}/export.md", headers=_auth(other))
    assert r.status_code == 200
    assert '> 可见性：公开' in r.get_data(as_text=True)


# ── 导入 ─────────────────────────────────────────────────────

def test_import_roundtrip_restores_meta(obs_ctx):
    c = obs_ctx['c']
    tok, _ = _register(c, 'obs_import')
    md = ('# 导入的矩阵笔记\n\n'
          '> 分类：课堂\n'
          '> 标签：数学/线代、期末\n'
          '> 更新时间：2026-11-20 10:00\n'
          '> 可见性：私有\n\n'
          '## 定义\n\n$Av = \\lambda v$\n')
    r = c.post('/api/learning/notes/import', json={'content': md}, headers=_auth(tok))
    assert r.status_code == 201, r.get_json()
    note = r.get_json()['note']
    assert note['title'] == '导入的矩阵笔记'
    assert note['category'] == '课堂'
    assert note['tags'] == ['数学/线代', '期末']
    assert note['is_public'] is False          # 导入一律先私有，不替用户决定公开
    assert '更新时间' not in note['content']    # 导出带的元信息行不回灌正文
    assert '$Av = \\lambda v$' in note['content']


def test_import_keeps_foreign_quote_lines_as_body(obs_ctx):
    c = obs_ctx['c']
    tok, _ = _register(c, 'obs_import2')
    md = '# 引用行不该被吞\n\n> 这是我自己写的引言，不是导出元信息\n\n正文\n'
    r = c.post('/api/learning/notes/import', json={'content': md}, headers=_auth(tok))
    assert r.status_code == 201
    assert '> 这是我自己写的引言' in r.get_json()['note']['content']


def test_import_collision_never_overwrites_existing(obs_ctx):
    """撞名只新建不覆盖——导入静默改写已有笔记正文是数据事故"""
    c = obs_ctx['c']
    tok, _ = _register(c, 'obs_import3')
    first = c.post('/api/learning/notes/import',
                   json={'content': '# 同一标题\n\n甲版本正文'}, headers=_auth(tok))
    assert first.status_code == 201
    fid = first.get_json()['note']['id']
    second = c.post('/api/learning/notes/import',
                    json={'content': '# 同一标题\n\n乙版本正文'}, headers=_auth(tok))
    assert second.status_code == 201
    assert second.get_json()['note']['id'] != fid
    assert second.get_json()['note']['title'] != '同一标题'
    kept = c.get(f"/api/learning/notes/{fid}", headers=_auth(tok)).get_json()
    assert kept['content'] == '甲版本正文'      # 原篇一字未动


def test_import_rejects_empty_and_oversize(obs_ctx):
    c = obs_ctx['c']
    tok, _ = _register(c, 'obs_import4')
    r = c.post('/api/learning/notes/import', json={'content': '   '}, headers=_auth(tok))
    assert r.status_code == 400 and 'Markdown' in r.get_json()['message']
    big = '字' * 20001
    r = c.post('/api/learning/notes/import', json={'content': big}, headers=_auth(tok))
    assert r.status_code == 400
    msg = r.get_json()['message']
    assert '20000' in msg and '20001' in msg     # 上限与当前字数都说清楚
    assert c.get('/api/learning/notes', headers=_auth(tok)).get_json()['total'] == 0


def test_import_isolation_between_users(obs_ctx):
    c = obs_ctx['c']
    a, _ = _register(c, 'obs_import_a')
    b, _ = _register(c, 'obs_import_b')
    r = c.post('/api/learning/notes/import', json={'content': '# 只属于 A\n\nA 的正文'},
               headers=_auth(a))
    assert r.status_code == 201
    nid = r.get_json()['note']['id']
    assert c.get(f"/api/learning/notes/{nid}", headers=_auth(b)).status_code == 404
    assert c.get('/api/learning/notes', headers=_auth(b)).get_json()['total'] == 0

