# -*- coding: utf-8 -*-
"""v7.29 Obsidian 第三批：双链边表（迁移 0057）与未链接提及。

边表的定位是「正文里 [[目标]] 的物化索引」，不是第二份真值，所以用例分两组打：
- 索引要跟着写路径动：创建/编辑/删除都要让边表跟着增删，且**边表写挂绝不能把
  笔记本身的保存带崩**（钩子整段 try/except，这条用 monkeypatch 直接钉死）；
- 真值仍是正文：v7.34 起改名会同步改写本人笔记里的引用，图谱照改写后的正文现算，
  不拿陈旧边表硬凑；未跟着改的历史悬空链接仍以 missing 暴露。
另钉回填脚本的 dry-run 语义：默认一行都不许写库，--apply 重复跑必然幂等。
"""
import pytest

from api.learning_routes import rebuild_note_links


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _register(client, username, role='student'):
    r = client.post('/api/register', json={
        'username': username, 'password': 'link-pw-123', 'role': role})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    # 返回 id 而不是整个 user 字典：边表的 user_id 是直接绑进 SQL 的列
    return body['token'], body['user']['id']


@pytest.fixture(scope='module')
def link_ctx():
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


def _out_edges(db, note_id):
    from database.models import StudyNoteLink
    return sorted(r.target_title for r in
                  StudyNoteLink.query.filter_by(source_note_id=note_id).all())


def _mk(client, token, title, content='', **kw):
    r = client.post('/api/learning/notes',
                    json={'title': title, 'content': content,
                          'category': kw.get('category'), 'tags': kw.get('tags')},
                    headers=_auth(token))
    assert r.status_code == 200, r.get_json()
    return r.get_json()['note']


# ── 索引跟写路径动 ───────────────────────────────────────────────

def test_create_and_edit_keep_edge_table_in_step(link_ctx):
    db = link_ctx['db']
    c = link_ctx['c']
    tok, _ = _register(c, 'lk_basic')
    n = _mk(c, tok, '链出两篇', content='先看 [[目标一]]，再看 [[目标二|别名]]')
    assert _out_edges(db, n['id']) == ['目标一', '目标二']

    # 编辑只留一条：陈旧那条必须被删掉，不能越积越多
    r = c.put(f"/api/learning/notes/{n['id']}", json={'content': '只看 [[目标一]]'},
              headers=_auth(tok))
    assert r.status_code == 200
    assert _out_edges(db, n['id']) == ['目标一']

    # 改成没有链接：边表清空，但笔记正文照常保存
    c.put(f"/api/learning/notes/{n['id']}", json={'content': '谁都没链'}, headers=_auth(tok))
    assert _out_edges(db, n['id']) == []


def test_deleting_note_takes_its_edges_with_it(link_ctx):
    db = link_ctx['db']
    from database.models import StudyNoteLink
    c = link_ctx['c']
    tok, uid = _register(c, 'lk_del')
    n = _mk(c, tok, '要被删掉', content='[[某目标]]')
    assert _out_edges(db, n['id']) == ['某目标']
    assert c.delete(f"/api/learning/notes/{n['id']}", headers=_auth(tok)).status_code == 200
    db.session.expire_all()
    assert StudyNoteLink.query.filter_by(source_note_id=n['id']).count() == 0
    # 删账号也不该被这张表的外键卡住（两条 FK 都声明了 cascade）
    from database.models import User
    u = db.session.get(User, uid)
    db.session.delete(u)
    db.session.commit()


def test_edge_sync_failure_cannot_break_note_save(link_ctx, monkeypatch):
    """边表是索引：它写挂只能记日志，绝不允许把笔记保存带崩"""
    c = link_ctx['c']
    tok, _ = _register(c, 'lk_fail')
    n = _mk(c, tok, '正常保存', content='[[先记一笔]]')

    def boom(text):
        raise RuntimeError('索引层故意炸一次')

    monkeypatch.setattr('api.learning_routes._extract_wiki_targets', boom)
    r = c.put(f"/api/learning/notes/{n['id']}", json={'content': '正文改成功了'},
              headers=_auth(tok))
    monkeypatch.undo()
    assert r.status_code == 200, r.get_json()
    got = c.get(f"/api/learning/notes/{n['id']}", headers=_auth(tok)).get_json()
    assert got['content'] == '正文改成功了'


def test_rename_keeps_graph_consistent_with_content(link_ctx):
    """v7.34 起改名会自动改链：图谱仍按正文现算，边跟着新标题走而不是陈旧边表"""
    c = link_ctx['c']
    tok, _ = _register(c, 'lk_truth')
    _mk(c, tok, '被链的笔记', content='我是正文')
    ref = _mk(c, tok, '引用方', content='参见 [[被链的笔记]]')
    target = c.get('/api/learning/notes', headers=_auth(tok)).get_json()['items']
    tid = [n for n in target if n['title'] == '被链的笔记'][0]['id']
    r = c.put(f"/api/learning/notes/{tid}", json={'title': '改过名了'},
              headers=_auth(tok))
    assert r.status_code == 200
    assert r.get_json()['relinked'] == 1

    body = c.get(f"/api/learning/notes/{ref['id']}", headers=_auth(tok)).get_json()['content']
    assert '[[改过名了]]' in body and '被链的笔记' not in body
    g = c.get('/api/learning/notes/graph', headers=_auth(tok)).get_json()
    assert [e['title'] for e in g['edges']] == ['改过名了']
    assert not [m for m in g['missing'] if m['title'] == '被链的笔记']


# ── 未链接提及 ───────────────────────────────────────────────────

def test_mentions_skip_already_linked_occurrences(link_ctx):
    c = link_ctx['c']
    tok, _ = _register(c, 'lk_mention')
    _mk(c, tok, '梯度下降', content='本篇是目标')
    _mk(c, tok, '提到但没链', content='复习时又想起梯度下降的定义。')
    _mk(c, tok, '已经链上了', content='见 [[梯度下降]] 一节。')
    _mk(c, tok, '完全无关', content='今天只写了英语单词。')

    tid = [n for n in c.get('/api/learning/notes', headers=_auth(tok)).get_json()['items']
           if n['title'] == '梯度下降'][0]['id']
    r = c.get(f"/api/learning/notes/{tid}/mentions", headers=_auth(tok))
    assert r.status_code == 200
    body = r.get_json()
    assert [m['title'] for m in body['items']] == ['提到但没链']
    assert '梯度下降' in body['items'][0]['snippet']
    assert body['items'][0]['count'] == 1


def test_mentions_are_owner_only(link_ctx):
    c = link_ctx['c']
    a, _ = _register(c, 'lk_mention_a')
    b, _ = _register(c, 'lk_mention_b')
    n = _mk(c, a, '只属于我的标题', content='[[别的]]')
    # 候选正文里可能混着别人的私有内容，所以非本人一律 404 而不是 403
    assert c.get(f"/api/learning/notes/{n['id']}/mentions",
                 headers=_auth(b)).status_code == 404
    assert c.get(f"/api/learning/notes/{n['id']}/mentions").status_code == 401


def test_short_title_reports_noise_instead_of_guessing(link_ctx):
    c = link_ctx['c']
    tok, _ = _register(c, 'lk_short')
    _mk(c, tok, '猫', content='[[猫]] 之外还有猫')
    tid = [n for n in c.get('/api/learning/notes', headers=_auth(tok)).get_json()['items']
           if n['title'] == '猫'][0]['id']
    body = c.get(f"/api/learning/notes/{tid}/mentions", headers=_auth(tok)).get_json()
    assert body['items'] == [] and '噪声' in body['reason']


# ── 回填脚本的核心函数 ───────────────────────────────────────────

def test_rebuild_dry_run_writes_nothing(link_ctx):
    db = link_ctx['db']
    from database.models import StudyNote, StudyNoteLink
    c = link_ctx['c']
    tok, uid = _register(c, 'lk_backfill')
    n = db.session.get(StudyNote, _mk(c, tok, '灌进边表', content='[[X]] 与 [[Y]]')['id'])
    # 模拟历史数据：把钩子写好的两条边抹掉，再植入一条正文里已不存在的陈旧边
    db.session.query(StudyNoteLink).filter_by(user_id=uid).delete()
    db.session.add(StudyNoteLink(user_id=uid, source_note_id=n.id, target_title='已删的旧目标'))
    db.session.commit()

    before = StudyNoteLink.query.filter_by(user_id=uid).count()
    stats = rebuild_note_links(user_ids=[uid], dry_run=True)
    assert stats['add'] == 2 and stats['remove'] == 1
    assert stats['written'] is False
    assert StudyNoteLink.query.filter_by(user_id=uid).count() == before   # 一行没动


def test_rebuild_apply_is_idempotent(link_ctx):
    db = link_ctx['db']
    from database.models import StudyNote, StudyNoteLink
    c = link_ctx['c']
    tok, uid = _register(c, 'lk_backfill2')
    nid = _mk(c, tok, '待补边', content='[[Z 笔记]]')['id']
    db.session.query(StudyNoteLink).filter_by(user_id=uid).delete()
    n = db.session.get(StudyNote, nid)
    n.content = n.content            # 触发不了钩子，边表此刻是空的
    db.session.commit()
    assert StudyNoteLink.query.filter_by(user_id=uid).count() == 0

    first = rebuild_note_links(user_ids=[uid], dry_run=False)
    assert first['written'] is True and first['add'] == 1
    assert [r.target_title for r in StudyNoteLink.query.filter_by(user_id=uid).all()] == ['Z 笔记']
    second = rebuild_note_links(user_ids=[uid], dry_run=False)
    assert second['add'] == 0 and second['remove'] == 0 and second['dirty_notes'] == 0


def test_migration_head_is_single_and_expected():
    """迁移必须是一条单链，head 落在 0062：并行分支会让 flask db upgrade 直接报错

    口径：每新增一个 revision 都要把这里的期望值一起改，本用例只保证「单链 + 人是有意推进的」，
    所以它红的时候先看是不是有人漏接 down_revision（v7.45 新增 0059/0060、
    v7.47 新增 0061_plan_subject_major、v7.66 新增 0062_material_primary）。
    """
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(root, 'migrations', 'alembic.ini'))
    cfg.set_main_option('script_location', os.path.join(root, 'migrations'))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert heads == ['0062_material_primary'], heads
