# -*- coding: utf-8 -*-
"""v7.53 回归门：知识点级温习队列过滤 + 资料生成时的知识点归属锚定。

锁定语义：
- reviews/due 带 knowledge_point_id 时只返回该知识点关联题目到期的卡，且 total 与 items
  同口径（「还有 N 题」不能点开却一张列不出来）；不带参数时与旧实现等价；脏值不 500；
  跨用户不串队（复习卡本就按 user_id 圈定，加了 KP 过滤后这条口径不能被放宽）。
- materials/generate 带 knowledge_point_id 时以 id 定归属：KnowledgePoint 的唯一约束是
  (chapter_id, name)（models.py L514），同名 KP 可以跨章节存在，旧写法按名 .first() 会
  任选一节挂上去；id 无效（不存在）才回落按名匹配，保证资料库手动生成（不传 id）行为不变；
  前端传字符串 id 也要归一，不能让整次生成 500。
- 生成的资料必须能被列表接口按同一个 knowledge_point_id 筛到——知识点页的「看全部」深链
  就是这条链路，断了就回到「跳过去条件丢了」。

AI 外呼一律 monkeypatch 替身，不打真模型。
"""
from datetime import timedelta

import pytest

from database import db
from database.models import (KnowledgePoint, Question, ReviewItem, StudyMaterial,
                             User, question_knowledge_point, utcnow)

import ai_service.services as svc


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


def _mkq(content):
    q = Question(content=content, answer='a', major_id=1,
                 type='single_choice', difficulty='easy')
    db.session.add(q)
    db.session.commit()
    return q


def _mkkp(chapter_id, name):
    kp = KnowledgePoint(chapter_id=chapter_id, name=name)
    db.session.add(kp)
    db.session.commit()
    return kp


def _link(qid, kpid):
    db.session.execute(question_knowledge_point.insert().values(
        question_id=qid, knowledge_point_id=kpid))


def _due_card(user_id, qid, offset_days=1):
    """排一张已到期的复习卡：due_at 早于 now 才会进队列"""
    ri = ReviewItem(user_id=user_id, question_id=qid, status='pending',
                    source_type='wrong', due_at=utcnow() - timedelta(days=offset_days))
    db.session.add(ri)
    db.session.commit()
    return ri


def _stub_ai(monkeypatch):
    """AI 替身：返回降级骨架（degraded=True），既不联网也不落站内通知"""
    monkeypatch.setattr(svc, 'ai_generate_material',
                        lambda s, p, k, sub, d: ('【AI 服务暂不可用】骨架', True))


class TestReviewsDueKpFilter:
    """reviews/due 的 knowledge_point_id：口径卡到「这一节」，total 与 items 同源。"""

    def test_only_linked_questions_returned(self, http_app, hclient):
        token = _register(hclient, 'v53_r1')
        _register(hclient, 'v53_r1b')     # 只为建出第二个账号
        with http_app.app_context():
            uid, other_uid = _uid('v53_r1'), _uid('v53_r1b')
            kp1, kp2 = _mkkp(1, 'v53_r1_链表'), _mkkp(1, 'v53_r1_树')
            q1, q2, q3 = _mkq('v53_r1_q1'), _mkq('v53_r1_q2'), _mkq('v53_r1_q3')
            _link(q1.id, kp1.id)
            _link(q2.id, kp1.id)
            _link(q3.id, kp2.id)
            for q in (q1, q2, q3):
                _due_card(uid, q.id)
            _due_card(other_uid, q1.id)           # 他人同题卡到期，不能被带进我的结果
            kp1_id, ids = kp1.id, (q1.id, q2.id, q3.id)
        j = hclient.get(f'/api/learning/reviews/due?knowledge_point_id={kp1_id}',
                        **_h(token)).get_json()
        assert sorted(i['question']['id'] for i in j['items']) == sorted(ids[:2])
        assert j['total'] == 2
        # 不带参数＝整份队列，与改动前一致
        full = hclient.get('/api/learning/reviews/due', **_h(token)).get_json()
        assert full['total'] == 3 and len(full['items']) == 3

    def test_total_counts_whole_queue_not_just_page(self, http_app, hclient):
        """items 单页 20 是既有实现，total 必须是该知识点的全量到期数：
        改前 total 数的是整份队列，A 节 25 题时筛 B 节会显示「还有 28 题」。"""
        token = _register(hclient, 'v53_r2')
        with http_app.app_context():
            uid = _uid('v53_r2')
            kp_a, kp_b = _mkkp(1, 'v53_r2_批量'), _mkkp(1, 'v53_r2_零散')
            for i in range(25):
                q = _mkq(f'v53_r2_a{i}')
                _link(q.id, kp_a.id)
                _due_card(uid, q.id)
            for i in range(3):
                q = _mkq(f'v53_r2_b{i}')
                _link(q.id, kp_b.id)
                _due_card(uid, q.id)
            db.session.commit()
            a_id, b_id = kp_a.id, kp_b.id
        ja = hclient.get(f'/api/learning/reviews/due?knowledge_point_id={a_id}',
                         **_h(token)).get_json()
        assert len(ja['items']) == 20 and ja['total'] == 25
        jb = hclient.get(f'/api/learning/reviews/due?knowledge_point_id={b_id}',
                         **_h(token)).get_json()
        assert len(jb['items']) == 3 and jb['total'] == 3

    def test_kp_without_linked_questions_is_empty_not_everything(self, http_app, hclient):
        """关联表里一道题都没挂的 KP：必须返回空队列，不能退化成整份队列
        （退化的话知识点页点「需温习」会把无关题端上来）。"""
        token = _register(hclient, 'v53_r3')
        with http_app.app_context():
            uid = _uid('v53_r3')
            kp_used, kp_idle = _mkkp(1, 'v53_r3_有题'), _mkkp(1, 'v53_r3_空')
            q = _mkq('v53_r3_q')
            _link(q.id, kp_used.id)
            _due_card(uid, q.id)
            idle_id, used_id = kp_idle.id, kp_used.id
        j = hclient.get(f'/api/learning/reviews/due?knowledge_point_id={idle_id}',
                        **_h(token)).get_json()
        assert j['total'] == 0 and j['items'] == []
        assert j['knowledge_point_id'] == idle_id
        assert hclient.get(f'/api/learning/reviews/due?knowledge_point_id={used_id}',
                           **_h(token)).get_json()['total'] == 1

    def test_dirty_and_missing_param_fall_back_to_full_queue(self, http_app, hclient):
        """脏参数（非数字）按「未传」处理：接口不能因前端拼错 query 就 500。"""
        token = _register(hclient, 'v53_r4')
        with http_app.app_context():
            uid = _uid('v53_r4')
            kp = _mkkp(1, 'v53_r4_散题')
            q = _mkq('v53_r4_q')
            _link(q.id, kp.id)
            _due_card(uid, q.id)
        for qs in ('knowledge_point_id=abc', 'knowledge_point_id='):
            r = hclient.get(f'/api/learning/reviews/due?{qs}', **_h(token))
            assert r.status_code == 200, (qs, r.get_json())
            assert r.get_json()['total'] == 1, qs
        assert hclient.get('/api/learning/reviews/due', **_h(token)).get_json()['total'] == 1


class TestMaterialGenerateKpAnchor:
    """materials/generate 的 knowledge_point_id：id 优先，按名匹配只当兜底。"""

    def test_explicit_id_wins_over_same_name_kp(self, http_app, hclient, monkeypatch):
        _stub_ai(monkeypatch)
        token = _register(hclient, 'v53_g1', role='teacher')
        with http_app.app_context():
            # 同名 KP 跨章节合法（唯一约束是 chapter_id+name），按名 .first() 会挑到 id 小的那节
            kp_a = _mkkp(1, 'v53_g1_同名')
            kp_b = _mkkp(2, 'v53_g1_同名')
            a_id, b_id = kp_a.id, kp_b.id
        r = hclient.post('/api/learning/materials/generate',
                         json={'prompt': 'v53_g1_同名', 'kind': 'lesson_plan',
                               'knowledge_point_id': b_id}, **_h(token))
        assert r.status_code == 200, r.get_json()
        with http_app.app_context():
            m = db.session.get(StudyMaterial, r.get_json()['material']['id'])
            assert m.knowledge_point_id == b_id

    def test_string_id_is_normalized(self, http_app, hclient, monkeypatch):
        """前端从 query/下拉里带出来的可能是字符串，归一后照用，不能让生成整次 500。"""
        _stub_ai(monkeypatch)
        token = _register(hclient, 'v53_g2', role='teacher')
        with http_app.app_context():
            kp = _mkkp(1, 'v53_g2_栈')
            kp_id = kp.id
        r = hclient.post('/api/learning/materials/generate',
                         json={'prompt': 'v53_g2_栈改名前', 'kind': 'lecture',
                               'knowledge_point_id': str(kp_id)}, **_h(token))
        assert r.status_code == 200, r.get_json()
        with http_app.app_context():
            assert db.session.get(StudyMaterial,
                                  r.get_json()['material']['id']).knowledge_point_id == kp_id

    def test_invalid_id_falls_back_to_name_match(self, http_app, hclient, monkeypatch):
        """id 不存在时回落按名匹配：旧调用方与手工拼参都靠这条兜底，行为不能变。"""
        _stub_ai(monkeypatch)
        token = _register(hclient, 'v53_g3', role='teacher')
        with http_app.app_context():
            kp = _mkkp(1, 'v53_g3_队列')
            kp_id = kp.id
        r = hclient.post('/api/learning/materials/generate',
                         json={'prompt': 'v53_g3_队列', 'kind': 'summary',
                               'knowledge_point_id': 9999999}, **_h(token))
        assert r.status_code == 200, r.get_json()
        with http_app.app_context():
            assert db.session.get(StudyMaterial,
                                  r.get_json()['material']['id']).knowledge_point_id == kp_id

    def test_generated_material_findable_via_kp_list(self, http_app, hclient, monkeypatch):
        """深链闭环：卡片就地生成后，资料库按同一 kp 筛必须看得见它。"""
        _stub_ai(monkeypatch)
        token = _register(hclient, 'v53_g4', role='teacher')
        with http_app.app_context():
            kp = _mkkp(1, 'v53_g4_图')
            other = _mkkp(1, 'v53_g4_无关')
            kp_id, other_id = kp.id, other.id
        r = hclient.post('/api/learning/materials/generate',
                         json={'prompt': 'v53_g4_图', 'kind': 'mindmap',
                               'knowledge_point_id': kp_id}, **_h(token))
        mid = r.get_json()['material']['id']
        j = hclient.get(f'/api/learning/materials?knowledge_point_id={kp_id}',
                        **_h(token)).get_json()
        assert mid in [m['id'] for m in j['items']]
        j2 = hclient.get(f'/api/learning/materials?knowledge_point_id={other_id}',
                         **_h(token)).get_json()
        assert mid not in [m['id'] for m in j2['items']]
