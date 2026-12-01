# -*- coding: utf-8 -*-
"""v7.51 掌握地图口径回归（HTTP 层，真实 app + test_client）。

治的是浏览器实测抓到的三个「看着像坏了」：
  1. 同一屏两个互相打脸的数：顶部「共 5 个知识点」（我的），地图却画 25 个
     （整个专业），因为 knowledge-graph 的 mine=1 只叠加字段、从不过滤；
  2. 「我的/不是我的」在图上无法区分，全灰一片读不出任何东西；
  3. 「我的知识点」集合在 my-knowledge 里内联算、在图谱接口里另算，两处会漂。
全程走 conftest 改指的会话临时库，绝不触碰 instance/exam_system.db。
"""
import pytest


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _register(client, username, role='student'):
    r = client.post('/api/register', json={
        'username': username, 'password': 'map-pw-123', 'role': role})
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


def _seed(owner_id, tag):
    """一个专业 6 个知识点：2 个有掌握度、1 个只有笔记、1 个只有资料、2 个纯目录。

    后两类正是「我的资产」却「没做过题」的节点——真库里这个账号的 5 个知识点
    全部来自教案，掌握度表 0 行，所以整图灰成一片。
    """
    from database import db
    from database.models import (Chapter, Course, KnowledgeEdge, KnowledgeMastery,
                                 KnowledgePoint, Major, StudyMaterial, UserKpNote)
    from utils.timeutil import utcnow

    major = Major(name=f'地图专业-{tag}')
    other_major = Major(name=f'隔壁专业-{tag}')
    course = Course(name=f'地图课程-{tag}', major=major)
    other_course = Course(name=f'隔壁课程-{tag}', major=other_major)
    chapter = Chapter(name=f'地图章节-{tag}', course=course)
    other_chapter = Chapter(name=f'隔壁章节-{tag}', course=other_course)

    kp_a = KnowledgePoint(name=f'循环结构-{tag}', chapter=chapter)
    kp_b = KnowledgePoint(name=f'函数定义-{tag}', chapter=chapter)
    kp_c = KnowledgePoint(name=f'递归-{tag}', chapter=chapter)        # 只有笔记
    kp_d = KnowledgePoint(name=f'队列-{tag}', chapter=chapter)        # 只有教案
    kp_e = KnowledgePoint(name=f'异常处理-{tag}', chapter=chapter)    # 纯目录节点
    kp_f = KnowledgePoint(name=f'装饰器-{tag}', chapter=chapter)      # 纯目录节点
    kp_off = KnowledgePoint(name=f'隔壁节点-{tag}', chapter=other_chapter)
    db.session.add_all([major, other_major, course, other_course, chapter,
                        other_chapter, kp_a, kp_b, kp_c, kp_d, kp_e, kp_f, kp_off])
    db.session.commit()

    for kp, level in ((kp_a, 85.0), (kp_b, 40.0)):
        db.session.add(KnowledgeMastery(
            user_id=owner_id, knowledge_point_id=kp.id, level=level,
            last_verified_at=utcnow(), total_attempts=6, total_correct=4))
    db.session.add(UserKpNote(user_id=owner_id, knowledge_point_id=kp_c.id,
                              content='递归三要素：出口、自调用、规模缩小'))
    db.session.add(StudyMaterial(user_id=owner_id, kind='lesson_plan', title='队列教案',
                                 content='q', knowledge_point_id=kp_d.id))
    # 关系：我的 4 个内部 3 条，另有 2 条指向纯目录节点（只看我的时必须被剪掉）
    db.session.add_all([
        KnowledgeEdge(source_id=kp_a.id, target_id=kp_b.id, relation_type='prerequisite'),
        KnowledgeEdge(source_id=kp_b.id, target_id=kp_c.id, relation_type='related'),
        KnowledgeEdge(source_id=kp_c.id, target_id=kp_d.id, relation_type='derived'),
        KnowledgeEdge(source_id=kp_a.id, target_id=kp_e.id, relation_type='prerequisite'),
        KnowledgeEdge(source_id=kp_e.id, target_id=kp_f.id, relation_type='prerequisite'),
    ])
    db.session.commit()
    return {'major': major.id, 'other_major': other_major.id,
            'kp_a': kp_a.id, 'kp_b': kp_b.id, 'kp_c': kp_c.id,
            'kp_d': kp_d.id, 'kp_e': kp_e.id, 'kp_f': kp_f.id}


def test_mine_flag_and_counts(ctx):
    """不带 only_mine 时维持全专业拓扑（教师端/图谱视图不能被个人口径截断），但要能分辨归属"""
    c = ctx['c']
    tok, me = _register(c, 'map_owner')
    ids = _seed(me['id'], 'a')

    r = c.get(f"/api/learning/knowledge-graph?major_id={ids['major']}&mine=1", headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert len(body['nodes']) == 6, body['nodes']
    assert body['total'] == 6 and body['mine_total'] == 4, body

    mine = {n['id'] for n in body['nodes'] if n['is_mine']}
    assert mine == {ids['kp_a'], ids['kp_b'], ids['kp_c'], ids['kp_d']}
    # 只有资料/只有笔记的节点是「我的」，但掌握度仍为 0 —— 前端据此解释「为什么是灰的」
    by_id = {n['id']: n for n in body['nodes']}
    assert by_id[ids['kp_d']]['mastery'] == 0 and by_id[ids['kp_d']]['is_mine'] is True
    assert by_id[ids['kp_c']]['has_note'] is True
    assert by_id[ids['kp_a']]['mastery'] >= 80 and by_id[ids['kp_a']]['level_status'] == 'mastered'
    assert by_id[ids['kp_e']]['is_mine'] is False
    assert len(body['edges']) == 5


def test_only_mine_narrows_to_my_assets(ctx):
    """only_mine=1：范围收敛到我的知识点，边只保留两端都在集合内的（否则半截边会把节点又拉回来）"""
    c = ctx['c']
    tok, me = _register(c, 'map_owner2')
    ids = _seed(me['id'], 'b')

    r = c.get(f"/api/learning/knowledge-graph?major_id={ids['major']}&mine=1&only_mine=1",
              headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert {n['id'] for n in body['nodes']} == {ids['kp_a'], ids['kp_b'], ids['kp_c'], ids['kp_d']}
    assert len(body['edges']) == 3, body['edges']
    # 口径不丢：节点被过滤，但「本专业共 6 个」仍要如实告知，前端才能写清两个数
    assert body['total'] == 6 and body['mine_total'] == 4


def test_graph_scope_matches_list_count(ctx):
    """同一账号的「共 N 个知识点」与地图「只看我的」节点数必须相等（这条口径此前会漂）"""
    c = ctx['c']
    tok, me = _register(c, 'map_owner3')
    ids = _seed(me['id'], 'c')

    lst = c.get('/api/learning/my-knowledge', headers=_auth(tok)).get_json()
    g = c.get(f"/api/learning/knowledge-graph?major_id={ids['major']}&mine=1&only_mine=1",
              headers=_auth(tok)).get_json()
    assert lst['total'] == len(g['nodes']) == 4, (lst['total'], g['nodes'])


def test_graph_without_mine_has_no_personal_fields(ctx):
    """mine 不传时保持旧契约：不下发 is_mine/mastery（普通图谱页按难度着色）"""
    c = ctx['c']
    tok, me = _register(c, 'map_owner4')
    ids = _seed(me['id'], 'd')

    body = c.get(f"/api/learning/knowledge-graph?major_id={ids['major']}",
                 headers=_auth(tok)).get_json()
    assert len(body['nodes']) == 6
    assert all('mastery' not in n and 'is_mine' not in n for n in body['nodes'])
    assert body['total'] == 6 and body['mine_total'] == 0


def test_empty_scope_still_reports_counts(ctx):
    """我的资产全不在这个专业时，只看我的应返回空节点而非报错，且 mine_total 仍如实"""
    c = ctx['c']
    tok, me = _register(c, 'map_owner5')
    ids = _seed(me['id'], 'e')

    r = c.get(f"/api/learning/knowledge-graph?major_id={ids['other_major']}&mine=1&only_mine=1",
              headers=_auth(tok))
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d['nodes'] == [] and d['edges'] == []
    # 范围里共 1 个（隔壁节点）、我名下 4 个，两个数都要下发才能写清引导
    assert d['total'] == 1 and d['mine_total'] == 4, d


def test_knowledge_graph_requires_login(ctx):
    c = ctx['c']
    assert c.get('/api/learning/knowledge-graph?major_id=1&mine=1').status_code == 401
