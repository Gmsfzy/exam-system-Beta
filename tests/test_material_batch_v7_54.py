# -*- coding: utf-8 -*-
"""v7.54 回归门：资料库收藏栏筛选口径 + 批量管理端点 + 按知识点开练的取题口径。

锁定语义：
- 收藏栏（`favorite=1`）此前只认收藏关系，把顶部搜索框的 q 与形态分栏的 kind 一并丢弃
  （前端是拿同一套 params 发的），所以「在收藏里搜 Redis」列表纹丝不动。本版让收藏栏
  同样吃 q/kind；folder_id 与 knowledge_point_id 仍不吃——收藏的是别人的资料，其文件夹
  与知识点归属不属于「我的」口径。关键词一律 Python 侧 `in` 比，不拼 LIKE：搜索词里允许
  出现 `%` 与 `_`，LIKE 会把它们当通配符（v7.53 的 tag_deep 同一处理）。
- `POST /learning/materials/batch`：一次事务办完 delete / move / public。之所以不前端
  循环发单条：两个单条端点都挂 `DATA_WRITE = 20 per minute`，勾 30 份必然撞 429 而列表
  已改了一半。口径：只认本人（他人 id 进 skipped 回报，不静默吞也不顺手改）、ids 去重保序、
  非法 action 与空 ids 均 400、未登录 401；删除时收藏与举报行一并断（逐条 ORM 删，
  不用 Query.delete()——实时镜像只认 session.new/dirty/deleted，bulk 写不进捕获）。
- `POST /learning/practice/start` 带 knowledge_point_id 时只出该知识点关联的题：知识点卡片
  上新增的「练 5 题」直接依赖这条既有契约，钉住它才敢挂入口。
- `POST /learning/knowledge-points/<kp>/questions`（端点早就存在，本版才第一次被前端接上）：
  全量覆盖式挂题。测它是因为实站发现 `question_knowledge_point` 在全站无人写（真库
  KP=25 / Question=23 / 关联=0），“按知识点练题”整串入口在真实数据上恒 404；
  而 question_count 本版起一并下发，前端据此决定摆「练 N 题」还是「挂题」。
"""
from database import db
from database.models import (KnowledgePoint, MaterialFavorite, MaterialReport,
                             Question, StudyFolder, StudyMaterial, User,
                             question_knowledge_point)

import pytest


# ── HTTP 层：真实 app + test_client（复用 conftest 的临时库与 uploads 沙箱）──
@pytest.fixture(scope='class')
def http_app():
    import app as prod
    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    from utils import security as sec
    if sec.limiter is not None:
        sec.limiter.enabled = False
    with prod.app.app_context():
        import competition.models   # noqa: F401
        import bounty.models        # noqa: F401
        import ledger.models        # noqa: F401
        import dsci.models          # noqa: F401
        import homework.models      # noqa: F401
        db.create_all()
        yield prod.app


@pytest.fixture()
def hclient(http_app):
    return http_app.test_client()


def _register(client, username, role='student'):
    r = client.post('/api/register', json={'username': username,
                                           'password': 'pw-123456', 'role': role})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _h(token):
    return {'headers': {'Authorization': f'Bearer {token}'}}


def _uid(username):
    return User.query.filter_by(username=username).first().id


def _mkm(user_id, title, kind='manual', content='', **kw):
    m = StudyMaterial(user_id=user_id, kind=kind, title=title,
                      content=content or f'{title} 正文', status='active', **kw)
    db.session.add(m)
    db.session.commit()
    return m


def _mkq(content):
    q = Question(content=content, answer='a', major_id=1,
                 type='single_choice', difficulty='easy')
    db.session.add(q)
    db.session.commit()
    return q


def _link(qid, kpid):
    db.session.execute(question_knowledge_point.insert().values(
        question_id=qid, knowledge_point_id=kpid))
    db.session.commit()


class TestFavoriteSearchScope:
    """收藏栏的 q/kind：改了口径之后，「在收藏里搜」要真的会筛。"""

    def test_favorite_list_honors_q_and_kind(self, http_app, hclient):
        _register(hclient, 'v54_fa')      # 作者
        tb = _register(hclient, 'v54_fb')  # 收藏者
        with http_app.app_context():
            ua, ub = _uid('v54_fa'), _uid('v54_fb')
            m1 = _mkm(ua, 'Redis 持久化', kind='lesson_plan', is_public=True)
            m2 = _mkm(ua, 'Redis 主从', kind='lesson_plan', is_public=True)
            m3 = _mkm(ua, 'Kafka 入门', kind='summary', is_public=True)
            for m in (m1, m2, m3):
                db.session.add(MaterialFavorite(user_id=ub, material_id=m.id))
            db.session.commit()
            ids = (m1.id, m2.id, m3.id)
        base = hclient.get('/api/learning/materials?favorite=1', **_h(tb)).get_json()
        assert sorted(m['id'] for m in base['items']) == sorted(ids)
        jq = hclient.get('/api/learning/materials?favorite=1&q=Redis', **_h(tb)).get_json()
        assert sorted(m['id'] for m in jq['items']) == sorted(ids[:2])
        assert jq['total'] == 2
        jk = hclient.get('/api/learning/materials?favorite=1&kind=summary', **_h(tb)).get_json()
        assert [m['id'] for m in jk['items']] == [ids[2]]
        # 两个条件要能叠加，否则收藏栏的分栏点了还是全量
        jb = hclient.get('/api/learning/materials?favorite=1&q=Redis&kind=summary',
                         **_h(tb)).get_json()
        assert jb['items'] == [] and jb['total'] == 0

    def test_keyword_is_literal_not_like_wildcard(self, http_app, hclient):
        """`%` 必须当字面量：拼 LIKE '%{%}%' 时搜「%」会把整个收藏栏都匹配上。"""
        _register(hclient, 'v54_fc')      # 作者
        tb = _register(hclient, 'v54_fd')
        with http_app.app_context():
            ua, ub = _uid('v54_fc'), _uid('v54_fd')
            hit = _mkm(ua, '命中率 100%达标', is_public=True)
            other = _mkm(ua, '命中率说明', is_public=True)
            for m in (hit, other):
                db.session.add(MaterialFavorite(user_id=ub, material_id=m.id))
            db.session.commit()
            hit_id = hit.id
            assert other.id != hit_id
        j = hclient.get('/api/learning/materials?favorite=1&q=%25', **_h(tb)).get_json()
        assert [m['id'] for m in j['items']] == [hit_id]

    def test_favorite_list_still_ignores_folder_and_kp(self, http_app, hclient):
        """folder_id / knowledge_point_id 不参与收藏栏：那是别人的归属，不属于本人口径。"""
        tb = _register(hclient, 'v54_fe')
        with http_app.app_context():
            ub = _uid('v54_fe')
            f = StudyFolder(user_id=ub, name='v54_我的文件夹')
            db.session.add(f)
            db.session.commit()
            fid = f.id
        j = hclient.get(f'/api/learning/materials?favorite=1&folder_id={fid}'
                        '&knowledge_point_id=999999', **_h(tb)).get_json()
        assert j['items'] == [] and 'error' not in j


class TestMaterialBatch:
    """新端点：一次事务批量删/移/改公开，且只认本人。"""

    def test_batch_move_and_unfolder(self, http_app, hclient):
        token = _register(hclient, 'v54_g1')
        with http_app.app_context():
            uid = _uid('v54_g1')
            ms = [_mkm(uid, f'v54_g1_{i}', is_public=True) for i in range(3)]
            f = StudyFolder(user_id=uid, name='v54_g1_归档')
            db.session.add(f)
            db.session.commit()
            fid, mids = f.id, [m.id for m in ms]
        r = hclient.post('/api/learning/materials/batch',
                         json={'action': 'move', 'ids': mids, 'folder_id': fid}, **_h(token))
        assert r.status_code == 200, r.get_json()
        assert r.get_json()['done'] == mids
        with http_app.app_context():
            assert all(db.session.get(StudyMaterial, i).folder_id == fid for i in mids)
        # 移出文件夹：显式传 null 要能清掉归类
        hclient.post('/api/learning/materials/batch',
                     json={'action': 'move', 'ids': mids, 'folder_id': None}, **_h(token))
        with http_app.app_context():
            assert all(db.session.get(StudyMaterial, i).folder_id is None for i in mids)

    def test_batch_public_toggle(self, http_app, hclient):
        token = _register(hclient, 'v54_g2')
        with http_app.app_context():
            uid = _uid('v54_g2')
            ms = [_mkm(uid, f'v54_g2_{i}') for i in range(2)]
            mids = [m.id for m in ms]
        hclient.post('/api/learning/materials/batch',
                     json={'action': 'public', 'ids': mids, 'is_public': True}, **_h(token))
        with http_app.app_context():
            assert all(db.session.get(StudyMaterial, i).is_public for i in mids)
        hclient.post('/api/learning/materials/batch',
                     json={'action': 'public', 'ids': mids, 'is_public': False}, **_h(token))
        with http_app.app_context():
            assert not any(db.session.get(StudyMaterial, i).is_public for i in mids)

    def test_batch_delete_clears_favorites_and_reports(self, http_app, hclient):
        ta = _register(hclient, 'v54_g3')       # 作者，执行批量删除
        tb = _register(hclient, 'v54_g4')       # 收藏者/举报者
        with http_app.app_context():
            ua, ub = _uid('v54_g3'), _uid('v54_g4')
            m = _mkm(ua, 'v54_g3_待删', is_public=True)
            db.session.add(MaterialFavorite(user_id=ub, material_id=m.id))
            db.session.add(MaterialReport(material_id=m.id, reporter_id=ub, reason='内容不符'))
            db.session.commit()
            mid = m.id
        r = hclient.post('/api/learning/materials/batch',
                         json={'action': 'delete', 'ids': [mid]}, **_h(ta))
        assert r.status_code == 200, r.get_json()
        with http_app.app_context():
            assert db.session.get(StudyMaterial, mid) is None
            # 残留断言：收藏与举报必须一起断，否则镜像与 PG 里都留下指向空号的行
            assert MaterialFavorite.query.filter_by(material_id=mid).first() is None
            assert MaterialReport.query.filter_by(material_id=mid).first() is None

    def test_other_users_material_is_skipped_not_modified(self, http_app, hclient):
        _register(hclient, 'v54_g5')      # 作者（本例只需他的资料存在）
        thief = _register(hclient, 'v54_g6')
        with http_app.app_context():
            m = _mkm(_uid('v54_g5'), 'v54_g5_别人的资料', is_public=True)
            mid = m.id
        r = hclient.post('/api/learning/materials/batch',
                         json={'action': 'delete', 'ids': [mid]}, **_h(thief))
        assert r.status_code == 200, r.get_json()
        body = r.get_json()
        assert body['skipped'] == [mid] and body['done'] == []
        with http_app.app_context():
            assert db.session.get(StudyMaterial, mid) is not None
        # 自己的仍在，公开状态没被越权改掉
        hclient.post('/api/learning/materials/batch',
                     json={'action': 'public', 'ids': [mid], 'is_public': False}, **_h(thief))
        with http_app.app_context():
            assert bool(db.session.get(StudyMaterial, mid).is_public) is True

    def test_batch_argument_guards(self, http_app, hclient):
        token = _register(hclient, 'v54_g7')
        # 未登录要回 401：必须带 Authorization 头，因为 CSRF 只对「无认证头」的
        # 请求生效（utils/security.py L76-79：Bearer 请求自动豁免），裸 POST 只会得到 400
        r401 = hclient.post('/api/learning/materials/batch', json={'action': 'delete', 'ids': [1]},
                            headers={'Authorization': 'Bearer nope'})
        assert r401.status_code == 401, r401.get_json()
        assert hclient.post('/api/learning/materials/batch',
                            json={'action': 'nuke', 'ids': [1]}, **_h(token)).status_code == 400
        assert hclient.post('/api/learning/materials/batch',
                            json={'action': 'delete', 'ids': []}, **_h(token)).status_code == 400
        with http_app.app_context():
            uid = _uid('v54_g7')
            m = _mkm(uid, 'v54_g7_脏文件夹')
            mid = m.id
        # 文件夹不存在 → 整请求 400，不能只把资料移出归类
        r = hclient.post('/api/learning/materials/batch',
                         json={'action': 'move', 'ids': [mid], 'folder_id': 999999},
                         **_h(token))
        assert r.status_code == 400, r.get_json()

    def test_batch_dedupes_ids(self, http_app, hclient):
        token = _register(hclient, 'v54_g8')
        with http_app.app_context():
            uid = _uid('v54_g8')
            ms = [_mkm(uid, f'v54_g8_{i}') for i in range(2)]
            mids = [m.id for m in ms]
        r = hclient.post('/api/learning/materials/batch',
                         json={'action': 'public', 'ids': [mids[0], mids[0], mids[1], 'x', None],
                               'is_public': True}, **_h(token))
        body = r.get_json()
        assert body['done'] == mids and body['skipped'] == []
        with http_app.app_context():
            assert all(db.session.get(StudyMaterial, i).is_public for i in mids)


class TestPracticeByKnowledgePoint:
    """「练 5 题」入口依赖的既有契约：按 KP 建会话只出该 KP 关联的题。"""

    def test_practice_start_only_links_this_kp(self, http_app, hclient):
        token = _register(hclient, 'v54_p1')
        with http_app.app_context():
            kp_a = KnowledgePoint(chapter_id=1, name='v54_p1_并发')
            kp_b = KnowledgePoint(chapter_id=1, name='v54_p1_索引')
            db.session.add_all([kp_a, kp_b])
            db.session.commit()
            qa = [_mkq(f'v54_p1_a{i}') for i in range(3)]
            qb = [_mkq('v54_p1_b0')]
            for q in qa:
                _link(q.id, kp_a.id)
            for q in qb:
                _link(q.id, kp_b.id)
            a_ids, kpid = {q.id for q in qa}, kp_a.id
        r = hclient.post('/api/learning/practice/start',
                         json={'knowledge_point_id': kpid, 'count': 5,
                               'title': '知识点练习 · v54_p1_并发'}, **_h(token))
        assert r.status_code == 200, r.get_json()
        got = {q['id'] for q in r.get_json()['questions']}
        assert got and got <= a_ids          # 不能混进另一个知识点的题
        sid = r.get_json()['session_id']
        with http_app.app_context():
            from database.models import PracticeAnswer
            assert PracticeAnswer.query.filter_by(session_id=sid).count() == len(got)


class TestKpQuestionBind:
    """挂题链路：v7.54 实测出的真断点不是「后端没实现」，而是后端早就有
    `api_kp_bind_questions` 但**全站零个页面调用它**，于是 question_knowledge_point
    在真实库里一直是 0 行（KP=25 / Question=23 / 关联=0），而按知识点练题、节点小测、
    错题计数、做题后写掌握度全都从这张表取题。浏览器实测上「练 5 题」回 404 就是它。
    本版把卡片接回这个端点，并钉住它的全量覆盖语义与本版新增的 50 道上限。"""

    def test_bind_unlocks_practice_and_feeds_count(self, http_app, hclient):
        tok = _register(hclient, 'v54_k1', role='teacher')
        with http_app.app_context():
            kp = KnowledgePoint(chapter_id=1, name='v54_k1_事务')
            db.session.add(kp)
            db.session.commit()
            # 那份资料是让 KP 进入 _my_kp_ids 口径的那只手，没它本页根本不展示这个知识点
            _mkm(_uid('v54_k1'), 'v54_k1_教案', kind='lesson_plan', knowledge_point_id=kp.id)
            qs = [_mkq(f'v54_k1_q{i}') for i in range(3)]
            kpid, qids = kp.id, [q.id for q in qs]
        base = f'/api/learning/knowledge-points/{kpid}/questions'
        r = hclient.post(base, json={'question_ids': qids[:2]}, **_h(tok))
        assert r.status_code == 200, r.get_json()
        assert r.get_json()['count'] == 2
        g = hclient.get(base, **_h(tok)).get_json()
        assert sorted(i['id'] for i in g) == sorted(qids[:2])   # 既有 GET：裸数组，形状不改
        # 卡片下发可练题数，前端据此决定摆「练 N 题」还是「挂题」
        mk = hclient.get('/api/learning/my-knowledge', **_h(tok)).get_json()
        card = [k for c in mk['majors'] for co in c['courses']
                for ch in co['chapters'] for k in ch['knowledge_points']
                if k['knowledge_point_id'] == kpid]
        assert card and card[0]['question_count'] == 2
        # 这一条才是本轮要修的东西：挂上题之后按知识点建会话不再 404
        p = hclient.post('/api/learning/practice/start',
                         json={'knowledge_point_id': kpid, 'count': 5}, **_h(tok))
        assert p.status_code == 200, p.get_json()
        assert {q['id'] for q in p.get_json()['questions']} <= set(qids[:2])

    def test_bind_is_full_sync_and_drops_unknown_ids(self, http_app, hclient):
        tok = _register(hclient, 'v54_k2', role='teacher')
        with http_app.app_context():
            kp = KnowledgePoint(chapter_id=1, name='v54_k2_索引')
            db.session.add(kp)
            db.session.commit()
            qs = [_mkq(f'v54_k2_q{i}') for i in range(3)]
            kpid, qids = kp.id, [q.id for q in qs]
        base = f'/api/learning/knowledge-points/{kpid}/questions'
        hclient.post(base, json={'question_ids': qids[:2]}, **_h(tok))
        # 全量覆盖：第二个集合就是最终结果，不追加；不存在的题按原口径静默剔除
        r = hclient.post(base, json={'question_ids': [qids[1], qids[2], 999999]}, **_h(tok))
        assert r.get_json()['count'] == 2
        with http_app.app_context():
            from api.learning_routes import question_knowledge_point as qkp
            left = {row[0] for row in db.session.query(qkp.c.question_id)
                    .filter(qkp.c.knowledge_point_id == kpid).all()}
            assert left == {qids[1], qids[2]}
        # 空数组就是清空（卡片要能回到「挂题」态）
        assert hclient.post(base, json={'question_ids': []}, **_h(tok)).get_json()['count'] == 0
        with http_app.app_context():
            assert db.session.get(KnowledgePoint, kpid).questions == []

    def test_bind_caps_at_fifty_and_validates_shape(self, http_app, hclient):
        tok = _register(hclient, 'v54_k3', role='teacher')
        with http_app.app_context():
            kp = KnowledgePoint(chapter_id=1, name='v54_k3_上限')
            db.session.add(kp)
            qs = [Question(content=f'v54_k3_q{i}', answer='a', major_id=1,
                           type='single_choice', difficulty='easy') for i in range(52)]
            db.session.add_all([kp] + qs)
            db.session.commit()
            kpid, qids = kp.id, [q.id for q in qs]
        base = f'/api/learning/knowledge-points/{kpid}/questions'
        # v7.54 新加的上限：下游练习会话最多只取 50 道，挂再多也用不上
        assert hclient.post(base, json={'question_ids': qids}, **_h(tok)).get_json()['count'] == 50
        assert hclient.post(base, json={'question_ids': 'not-a-list'}, **_h(tok)).status_code == 400
        assert hclient.post('/api/learning/knowledge-points/888888/questions',
                            json={'question_ids': [1]}, **_h(tok)).status_code == 404
        # 未登录：裸 POST 会被 CSRF 门先拦成 400，测 401 必须带 Bearer 头（utils/security.py L76-79）
        assert hclient.post(base, json={'question_ids': [1]},
                            headers={'Authorization': 'Bearer nope'}).status_code == 401
        # 口径如实钉住：写门与同组「下线知识点」一致，登录即可写（本版不改它，
        # 否则新加 UI 会顺手把存量「全民共建」口径推翻）
        stu = _register(hclient, 'v54_k4')
        assert hclient.post(base, json={'question_ids': [qids[0]]}, **_h(stu)).status_code == 200
