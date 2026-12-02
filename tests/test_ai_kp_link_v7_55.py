# -*- coding: utf-8 -*-
"""v7.55 回归门：AI 出题自动挂知识点 + 三页挂题入口接线。

锁定语义：
- 标签切分归一：AI 返回的 knowledge 是自由串，逗号/中文逗号/顿号/分号/斜杠/换行都要切开，
  去空去重，不能把整串当一个标签（那样永远匹配不上 KnowledgePoint.name）。
- 名称匹配限定专业：KnowledgePoint 唯一约束是 (chapter_id, name)，同名知识点会跨专业各有一行，
  resolve_kp_ids_by_names 传了 major_id 就只认同本专业的，否则会把题挂到别的知识点上，
  污染该专业的掌握度与图谱；不传 major_id 时保持旧行为（社区/悬赏信号入口按全局名匹配）。
- 挂接只补不建：匹配不到就返回空、绝不自动创建 KnowledgePoint（chapter_id 非空，出题时
  没有章节上下文，硬建只会造脏数据）；已挂的跳过不产生重复行；单题有上限。
- ai_generate_questions 仍返回题目列表（调用方与既有测试按此消费），挂接失败不回滚题目。
- POST /api/ai/generate 回执带 kp_linked，教师能知道「生成了但没挂上知识点」。

AI 外呼一律 monkeypatch 替身，不打真模型。
"""
import json
import os

import pytest

from database import db
from database.models import (Chapter, Course, KnowledgePoint, Major, Question,
                             User, question_knowledge_point)

import ai_service.services as svc
from api.learning_engine import (kp_linked_question_count, kp_names_of_major,
                                 link_question_kps_by_names, resolve_kp_ids_by_names,
                                 split_knowledge_tags)


# ── 造一份「专业 → 课程 → 章节 → 知识点」链路 ──────────────────────
def _chain(major_name='软件工程', kp_names=('进程调度', '数据库范式'), status='active'):
    major = Major(name=major_name)
    db.session.add(major)
    db.session.flush()
    course = Course(name='操作系统', major_id=major.id, credit=4.0)
    db.session.add(course)
    db.session.flush()
    chapter = Chapter(name='第1章 概述', course_id=course.id)
    db.session.add(chapter)
    db.session.flush()
    kps = []
    for i, name in enumerate(kp_names):
        kp = KnowledgePoint(chapter_id=chapter.id, name=name, status=status,
                            difficulty='easy', order_num=i)
        db.session.add(kp)
        kps.append(kp)
    db.session.commit()
    return major, course, chapter, kps


def _mkq(content, major_id):
    q = Question(content=content, answer='a', major_id=major_id,
                 type='single_choice', difficulty='easy', knowledge='')
    db.session.add(q)
    db.session.commit()
    return q


class TestSplitTags:
    def test_multi_separators(self, app):
        assert split_knowledge_tags('进程调度,数据库范式、死锁；内存分页/文件系统') == \
            ['进程调度', '数据库范式', '死锁', '内存分页', '文件系统']

    def test_dedupe_and_blank(self, app):
        assert split_knowledge_tags(' 死锁 ,, 死锁\n换行') == ['死锁', '换行']

    def test_empty(self, app):
        assert split_knowledge_tags(None) == [] and split_knowledge_tags('   ') == []


class TestScopedResolve:
    def test_same_name_other_major_not_matched(self, app):
        major_a, _, _, _ = _chain('软件工程', ('进程调度',))
        major_b, _, _, _ = _chain('机械设计', ('进程调度',))
        global_rows = resolve_kp_ids_by_names(['进程调度'])
        assert len(global_rows) == 2, '不传 major_id 时要保持旧的全局名称匹配（社区/悬赏入口靠这个）'
        assert resolve_kp_ids_by_names(['进程调度'], major_id=major_a.id) != \
            resolve_kp_ids_by_names(['进程调度'], major_id=major_b.id), \
            '两个专业的同名知识点必须区分开，否则题会挂到别人专业去'
        assert len(resolve_kp_ids_by_names(['进程调度'], major_id=major_a.id)) == 1

    def test_deprecated_ignored(self, app):
        major, _, _, _ = _chain('网络工程', ('已下线知识点',), status='deprecated')
        assert resolve_kp_ids_by_names(['已下线知识点'], major_id=major.id) == []

    def test_over_length_dropped(self, app):
        major, _, _, _ = _chain('长度专业', ('短名',))
        long_name = '很' * 90          # 超过 name 列宽 80，直接丢弃而不是截断后误匹配
        assert resolve_kp_ids_by_names([long_name], major_id=major.id) == []


class TestLinkQuestionKps:
    def test_link_and_skip_existing(self, app):
        major, _, _, kps = _chain('挂题专业', ('进程调度', '数据库范式'))
        q = _mkq('题目一', major.id)
        bound = link_question_kps_by_names(db.session, q, '进程调度,数据库范式', major_id=major.id)
        assert sorted(bound) == sorted([k.id for k in kps])
        db.session.commit()
        rows = db.session.query(question_knowledge_point).filter_by(question_id=q.id).all()
        assert len(rows) == 2
        # 再挂一次不产生重复行
        assert link_question_kps_by_names(db.session, q, '进程调度', major_id=major.id) == []
        db.session.commit()
        assert db.session.query(question_knowledge_point).filter_by(question_id=q.id).count() == 2

    def test_no_match_creates_nothing(self, app):
        major, _, _, _ = _chain('空匹配专业', ('进程调度',))
        q = _mkq('题目二', major.id)
        assert link_question_kps_by_names(db.session, q, '量子计算', major_id=major.id) == []
        db.session.commit()
        assert KnowledgePoint.query.count() == 1, '匹配不到时不得自动新建知识点'

    def test_per_question_limit(self, app):
        major, _, _, kps = _chain('多标签专业', tuple(f'知识点{i}' for i in range(8)))
        q = _mkq('题目三', major.id)
        bound = link_question_kps_by_names(
            db.session, q, ','.join(f'知识点{i}' for i in range(8)), major_id=major.id)
        assert len(bound) == 5, '单题挂接要有上限，否则图谱会被一句标签刷密'

    def test_unlinked_count_helper(self, app):
        major, _, _, _ = _chain('统计专业', ('进程调度',))
        q1, q2 = _mkq('甲', major.id), _mkq('乙', major.id)
        link_question_kps_by_names(db.session, q1, '进程调度', major_id=major.id)
        db.session.commit()
        assert kp_linked_question_count(db.session, [q1.id, q2.id]) == 1
        assert kp_linked_question_count(db.session, []) == 0


class TestKpNamesForPrompt:
    def test_only_own_major_active(self, app):
        major, _, _, _ = _chain('候选专业', ('进程调度', '数据库范式'))
        _chain('隔壁专业', ('计算机网络基础',))
        names = kp_names_of_major(db.session, major.id)
        assert set(names) == {'进程调度', '数据库范式'}

    def test_no_major_returns_empty(self, app):
        _chain('无主专业', ('进程调度',))
        assert kp_names_of_major(db.session, None) == []


# ── 出题函数层：AI 返回的 knowledge 标签要真的落进关联表 ──────────────
class TestGenerateWritesKpLinks:
    def _fake_payload(self, knowledge='进程调度'):
        return json.dumps([{
            'content': '下列关于进程调度的说法正确的是？', 'options': ['A.甲', 'B.乙'],
            'answer': 'A', 'analysis': '解析', 'knowledge': knowledge,
        }, {
            'content': '第二题', 'options': ['A.甲', 'B.乙'],
            'answer': 'B', 'analysis': '解析', 'knowledge': '进程调度,数据库范式',
        }], ensure_ascii=False)

    def test_questions_linked(self, app, monkeypatch):
        major, _, _, kps = _chain('出题专业', ('进程调度', '数据库范式'))
        monkeypatch.setattr(svc.ai_client, 'generate_question',
                            lambda *a, **kw: self._fake_payload())
        questions = svc.ai_generate_questions(db.session, major.id, 'single_choice', 'easy', 2)
        assert len(questions) == 2, '返回值仍是题目列表（调用方口径不变）'
        ids = [q.id for q in questions]
        assert kp_linked_question_count(db.session, ids) == 2
        rows = db.session.query(question_knowledge_point).filter(
            question_knowledge_point.c.question_id.in_(ids)).all()
        assert {r.knowledge_point_id for r in rows} == {k.id for k in kps}

    def test_prompt_gets_candidates(self, app, monkeypatch):
        major, _, _, _ = _chain('提示词专业', ('进程调度', '数据库范式'))
        seen = {}

        def spy(major_name, qtype, diff, count, description, source, timeout=None, kp_names=None):
            seen['kp_names'] = kp_names
            return self._fake_payload()
        monkeypatch.setattr(svc.ai_client, 'generate_question', spy)
        svc.ai_generate_questions(db.session, major.id, 'single_choice', 'easy', 2)
        assert set(seen['kp_names']) == {'进程调度', '数据库范式'}, \
            '不喂现有知识点名，AI 自拟标签一条也匹配不上'

    def test_unmatched_tags_do_not_break_generation(self, app, monkeypatch):
        major, _, _, _ = _chain('错配专业', ('进程调度',))
        bad = json.dumps([{
            'content': '完全对不上的题甲', 'options': ['A.甲', 'B.乙'],
            'answer': 'A', 'analysis': '解析', 'knowledge': '外星文字',
        }, {
            'content': '完全对不上的题乙', 'options': ['A.甲', 'B.乙'],
            'answer': 'B', 'analysis': '解析', 'knowledge': '根本不存在的名',
        }], ensure_ascii=False)
        monkeypatch.setattr(svc.ai_client, 'generate_question', lambda *a, **kw: bad)
        questions = svc.ai_generate_questions(db.session, major.id, 'single_choice', 'easy', 2)
        assert len(questions) == 2
        assert kp_linked_question_count(db.session, [q.id for q in questions]) == 0
        assert KnowledgePoint.query.count() == 1, '匹配不到不能顺手建知识点'


# ── HTTP 层：出题回执 kp_linked（真实 services，只替身 AI 外呼）──────────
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


class TestHttpGenerateReceipt:
    def test_kp_linked_in_response_and_notification(self, http_app, hclient, monkeypatch):
        with http_app.app_context():
            major = Major.query.filter_by(name='回执专业').first() or None
        if major is None:
            with http_app.app_context():
                major, _, _, _ = _chain('回执专业', ('进程调度',))

        payload = json.dumps([{
            'content': '进程调度算法的说法正确的是？', 'options': ['A.甲', 'B.乙'],
            'answer': 'A', 'analysis': '解析', 'knowledge': '进程调度',
        }], ensure_ascii=False)
        monkeypatch.setattr(svc.ai_client, 'generate_question', lambda *a, **kw: payload)

        r = hclient.post('/api/register', json={'username': 'kp_ai_tea',
                                                'password': 'pw-123456', 'role': 'teacher'})
        assert r.status_code == 200, r.get_json()
        token = r.get_json()['token']

        resp = hclient.post('/api/ai/generate',
                            json={'major_name': '回执专业', 'type': 'single_choice',
                                  'difficulty': 'easy', 'count': 1},
                            headers={'Authorization': f'Bearer {token}'})
        assert resp.status_code == 200, resp.get_json()
        body = resp.get_json()
        assert body['count'] == 1
        assert body['kp_linked'] == 1, '标签命中已有知识点时必须回挂接数，教师才知道不用手动补挂'

        with http_app.app_context():
            from database.models import Notification
            tea = User.query.filter_by(username='kp_ai_tea').first()
            note = Notification.query.filter_by(user_id=tea.id).first()
            assert note and '自动挂接知识点' in note.content

    def test_no_match_reports_zero(self, http_app, hclient, monkeypatch):
        with http_app.app_context():
            if not Major.query.filter_by(name='零挂专业').first():
                _chain('零挂专业', ('进程调度',))
        payload = json.dumps([{
            'content': '完全对不上的题', 'options': ['A.甲', 'B.乙'],
            'answer': 'A', 'analysis': '解析', 'knowledge': '根本不存在的名',
        }], ensure_ascii=False)
        monkeypatch.setattr(svc.ai_client, 'generate_question', lambda *a, **kw: payload)

        r = hclient.post('/api/register', json={'username': 'kp_ai_tea2',
                                                'password': 'pw-123456', 'role': 'teacher'})
        token = r.get_json()['token']
        resp = hclient.post('/api/ai/generate',
                            json={'major_name': '零挂专业', 'type': 'single_choice',
                                  'difficulty': 'easy', 'count': 1},
                            headers={'Authorization': f'Bearer {token}'})
        assert resp.status_code == 200, resp.get_json()
        assert resp.get_json()['kp_linked'] == 0, \
            '零挂接要如实回 0，让前端提示去手动挂题，别静默假装成功'


# ── 静态接线门：三页都必须引用挂题组件，别再回到「后端有端点、前端没人调」 ──────
class TestFrontendWiring:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _read(self, rel):
        with open(os.path.join(self.ROOT, rel), encoding='utf-8') as f:
            return f.read()

    @pytest.mark.parametrize('rel,reads_kp_questions', [
        ('frontend/src/views/KnowledgeGraphView.vue', True),
        ('frontend/src/views/NodeLearnView.vue', True),
        # 「我的知识点」的题集读写已整体进了挂题组件，本页只需引组件
        ('frontend/src/views/MyKnowledge.vue', False),
    ])
    def test_views_bind_questions(self, rel, reads_kp_questions):
        text = self._read(rel)
        assert 'KpQuestionBindDialog' in text, f'{rel} 丢了挂题面板入口'
        if reads_kp_questions:
            assert 'knowledge-points/' in text, f'{rel} 不再读知识点题集，题数门控失去依据'

    def test_graph_no_question_no_practice(self):
        """图谱节点：没挂上题时不能再给一个点了必 404 的「练习」按钮。"""
        text = self._read('frontend/src/views/KnowledgeGraphView.vue')
        assert 'nodeQuestions.length' in text

    def test_node_practice_checks_linked(self):
        """节点学习页：KP 存在但零题时不得盲发 practice/start。"""
        text = self._read('frontend/src/views/NodeLearnView.vue')
        assert 'kpLinked' in text

    def test_component_calls_bind_endpoint(self):
        text = self._read('frontend/src/components/KpQuestionBindDialog.vue')
        assert '/questions' in text and 'question_ids' in text, '挂题组件必须打全量覆盖端点'
