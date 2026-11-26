# -*- coding: utf-8 -*-
"""v7.28 Obsidian 式双链：正文解析、图谱聚合、反向链接与「部分字段更新不丢正文」。

这一版没有引入任何新表：边是从笔记正文现算的派生数据，因此用例重点是解析口径
与聚合口径必须和前端 frontend/src/utils/wiki.js 一致，否则图谱会与阅读视图里的
链接对不上。同时钉住两条既有语义，防止后续改双链时把它们带崩：
- PUT 只传部分字段时正文不能被清空（置顶按钮正是只发 title+pinned）；
- 同名标题按「最近更新优先」解析，并把歧义如实标出来，不静默挑一个。
"""
import pytest

from api.learning_routes import _extract_wiki_targets


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _register(client, username, role='student'):
    r = client.post('/api/register', json={
        'username': username, 'password': 'wiki-pw-123', 'role': role})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    return body['token'], body['user']


@pytest.fixture(scope='module')
def wiki_ctx():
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


# ── 解析口径 ────────────────────────────────────────────────────

def test_plain_and_alias_both_target_the_title():
    # 别名只影响显示，解析目标始终是 [[ 与 | 之间那段
    assert _extract_wiki_targets('见 [[梯度下降]] 与 [[梯度下降|最速下降法]]') == ['梯度下降']
    assert _extract_wiki_targets('参考 [[矩阵的特征值]]') == ['矩阵的特征值']


def test_heading_anchor_is_ignored():
    assert _extract_wiki_targets('详见 [[线性代数#特征值分解]]') == ['线性代数']


def test_target_deduplicated_in_source_order():
    got = _extract_wiki_targets('[[B 笔记]] → [[A 笔记]] → [[B 笔记]]')
    assert got == ['B 笔记', 'A 笔记']


def test_bare_brackets_and_empty_target_are_not_links():
    assert _extract_wiki_targets('普通方括号 [x] 不是链接') == []
    assert _extract_wiki_targets('[[]] 与 [[|别名]] 都不成立') == []
    assert _extract_wiki_targets('') == []
    assert _extract_wiki_targets(None) == []


def test_overlong_target_is_not_treated_as_link():
    # 上限 200 字，超长视为噪声，避免把整段误当标题
    assert _extract_wiki_targets('[[' + '长' * 260 + ']]') == []


# ── 图谱聚合 ────────────────────────────────────────────────────

def test_graph_builds_edges_missing_and_orphans(wiki_ctx):
    c = wiki_ctx['c']
    tok, _ = _register(c, 'wiki_owner')

    def create(title, content):
        r = c.post('/api/learning/notes', json={'title': title, 'content': content},
                   headers=_auth(tok))
        assert r.status_code == 200, r.get_json()
        return r.get_json()['note']['id']

    a = create('A 微积分', '先看 [[B 线性代数]]，再看 [[不存在的笔记]]。')
    b = create('B 线性代数', '回到 [[A 微积分]]。')
    orphan = create('C 孤岛', '这篇谁也不引用。')

    r = c.get('/api/learning/notes/graph', headers=_auth(tok))
    assert r.status_code == 200
    g = r.get_json()
    assert g['total'] == 3

    pairs = {(e['source'], e['target']) for e in g['edges']}
    assert (a, b) in pairs and (b, a) in pairs
    assert not [e for e in g['edges'] if e['source'] == orphan]

    titles = {m['title'] for m in g['missing']}
    assert titles == {'不存在的笔记'}
    assert g['missing'][0]['from'] == [a]

    assert g['orphans'] == [orphan]
    deg = {n['id']: n['degree'] for n in g['nodes']}
    assert deg[a] == 2 and deg[b] == 2 and deg[orphan] == 0


def test_graph_ignores_self_link(wiki_ctx):
    c = wiki_ctx['c']
    tok, _ = _register(c, 'wiki_self')
    r = c.post('/api/learning/notes',
               json={'title': '自链', 'content': '本篇也提到 [[自链]] 自己'},
               headers=_auth(tok))
    nid = r.get_json()['note']['id']

    g = c.get('/api/learning/notes/graph', headers=_auth(tok)).get_json()
    assert not [e for e in g['edges'] if e['source'] == nid and e['target'] == nid]
    assert g['missing'] == []          # 目标存在，不该被算作待创建


def test_duplicate_title_resolves_to_latest_and_is_flagged(wiki_ctx):
    c = wiki_ctx['c']
    tok, _ = _register(c, 'wiki_dup')

    r = c.post('/api/learning/notes', json={'title': '重名笔记', 'content': '旧的一篇'},
               headers=_auth(tok))
    older = r.get_json()['note']['id']
    r = c.post('/api/learning/notes', json={'title': '重名笔记', 'content': '新的一篇'},
               headers=_auth(tok))
    newer = r.get_json()['note']['id']

    ref = c.post('/api/learning/notes', json={'title': '引用方', 'content': '[[重名笔记]]'},
                 headers=_auth(tok)).get_json()['note']['id']

    g = c.get('/api/learning/notes/graph', headers=_auth(tok)).get_json()
    edge = [e for e in g['edges'] if e['source'] == ref]
    assert len(edge) == 1
    assert edge[0]['target'] == newer          # 最近更新优先，不静默二选一
    assert g['ambiguous_titles'] == ['重名笔记']


def test_graph_is_scoped_to_owner(wiki_ctx):
    c = wiki_ctx['c']
    tok_other, _ = _register(c, 'wiki_other')
    c.post('/api/learning/notes', json={'title': '别人的私密笔记', 'content': 'x'},
           headers=_auth(tok_other))

    g = c.get('/api/learning/notes/graph', headers=_auth(tok_other)).get_json()
    assert '重名笔记' not in {n['title'] for n in g['nodes']}
    assert g['total'] == 1                     # 只看见自己那篇

    assert c.get('/api/learning/notes/graph').status_code == 401


# ── 回归护栏：改双链不能带崩的两条既有语义 ──────────────────────

def test_partial_put_keeps_content_intact(wiki_ctx):
    """置顶按钮只发 {title, pinned}，正文与附件绝不能被清空。"""
    c = wiki_ctx['c']
    tok, _ = _register(c, 'wiki_patch')
    nid = c.post('/api/learning/notes',
                 json={'title': '正文保全', 'content': '一段不能丢的长正文' * 20,
                       'tags': ['关键']},
                 headers=_auth(tok)).get_json()['note']['id']

    r = c.put(f'/api/learning/notes/{nid}', json={'title': '正文保全', 'pinned': True},
              headers=_auth(tok))
    assert r.status_code == 200
    body = c.get(f'/api/learning/notes/{nid}', headers=_auth(tok)).get_json()
    assert body['content'].startswith('一段不能丢的长正文')
    assert body['tags'] == ['关键']
    assert body['pinned'] is True


def test_wiki_target_length_matches_title_cap(wiki_ctx):
    """标题上限 200 字，解析上限也是 200 字，两者必须对齐否则满长度标题链不上。"""
    c = wiki_ctx['c']
    tok, _ = _register(c, 'wiki_cap')
    title = '长' * 200
    c.post('/api/learning/notes', json={'title': title, 'content': '目标'},
           headers=_auth(tok))
    c.post('/api/learning/notes', json={'title': '满长引用', 'content': f'[[{title}]]'},
           headers=_auth(tok))

    g = c.get('/api/learning/notes/graph', headers=_auth(tok)).get_json()
    assert g['missing'] == []                  # 200 字整的标题也要能链上
    assert len(g['edges']) == 1
