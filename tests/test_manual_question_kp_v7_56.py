# -*- coding: utf-8 -*-
"""v7.56 回归门：POST /api/questions 手动建题接 knowledge 字符串并写知识点关联。

补的是《说明文档.md》4.64 登记的「第三处缺口」：v7.55 只把 AI 出题那条线接进了
question_knowledge_point，教师手动建题这条线连 Question.knowledge 列都没写（旧代码
Question(...) 构造里根本没有 knowledge 关键字），于是手建的题进不了掌握度/图谱/
节点练习/知识点抽题任一闭环。

锁定语义：
- knowledge 落库并复用 split_knowledge_tags 单一口径切分，question_routes 内不得另起一套切分规则。
- 挂接走 link_question_kps_by_names 同一函数：只认同专业 active 知识点、单题上限 5、
  匹配不到绝不自动建 KP（KnowledgePoint.chapter_id 非空，建题时没有章节上下文）。
- 挂接失败不回滚题目：题已 commit，挂题是附带收益，异常必须被吞掉并如实回 200，
  否则接口会把「建题成功」误报成失败（同 v7.8 站内通知、v7.55 AI 挂接的坑）。
- 回执 kp_linked 三档：>0 挂上的关联条数 / 0 填了但一条没匹配上 / null 没填或挂接异常
  （不许用 0 冒充「统计过且为 0」，也不许用 0 冒充「没尝试」）。
- tags 与 knowledge 正交（v5.23 口径不变）：贴标签不产生知识点关联。

用户拍板补齐的三处边界（同属 v7.56）：
- PUT /api/questions/<id> 接 knowledge 并补挂关联：判定只看 q.knowledge，payload 不带该
  字段时也对老题的既有字符串自愈补挂一次；**只补挂不解挂**（教师从图谱手工挂的关联不该
  被一次改文案静默删掉，解挂一律走知识点侧接口），因此清空字符串也不带走已有关联。
- POST /questions/import 读知识点列（CSV/Excel 表头 knowledge/知识点/知识点标签，Word 正文
  「知识点：」行），逐题挂、逐题 commit，单题异常不废掉整批；回执 kp_linked 是**题数**口径
  （复用 kp_linked_question_count，与 AI 出题一致）。
- 前端建题/编辑弹窗必须有知识点输入项，且切串口径全页只一处。

收尾的两处遗留（本轮实测撞到，用户要求不再另开版本条目）：
- 选项题（单选/多选）弹窗原本没有正确答案输入项，showTextAnswer 把 optionTypes 排除在外，
  只剩一句提示文案；现在按题型给 radio/checkbox，存的仍是 `A` / `AB` 字母串，与判分口径一致。
- 课程/专业下拉未选回传空串会把建题请求打成 500（PG 上 Integer 列），两侧各洗一次。
"""
import io
import os

import pytest

from database import db
from database.models import (Chapter, Course, KnowledgePoint, Major, Question,
                             question_knowledge_point)
from api.question_routes import _normalize_knowledge, _parse_word_questions
from api.learning_engine import link_question_kps_by_names


# ── 纯函数层：字符串归一 ─────────────────────────────────────────
class TestNormalizeKnowledge:
    def test_plain_string(self, app):
        assert _normalize_knowledge('进程调度,数据库范式') == '进程调度,数据库范式'

    def test_mixed_separators_share_ai_splitter(self, app):
        """与 AI 出题同一切分口径：中文逗号/顿号/分号/斜杠/换行都要认。"""
        assert _normalize_knowledge('进程调度、死锁；内存分页/文件系统\n虚内存') == \
            '进程调度,死锁,内存分页,文件系统,虚内存'

    def test_array_input_flattened(self, app):
        assert _normalize_knowledge(['进程调度, 死锁', '进程调度']) == '进程调度,死锁'

    def test_empty_forms(self, app):
        assert _normalize_knowledge(None) == ''
        assert _normalize_knowledge('   ') == ''
        assert _normalize_knowledge([]) == ''


# ── 造「专业 → 课程 → 章节 → 知识点」链路 ────────────────────────
def _chain(major_name, kp_names=('进程调度', '数据库范式')):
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
        kp = KnowledgePoint(chapter_id=chapter.id, name=name, status='active',
                            difficulty='easy', order_num=i)
        db.session.add(kp)
        kps.append(kp)
    db.session.commit()
    return major, course, chapter, kps


def _make_chain(http_app, major_name, kp_names=('进程调度', '数据库范式')):
    """建链路并只回主键：http_app 是类级夹具，跳出 app_context 后再读 ORM 实例属性会
    DetachedInstanceError，测试里一律拿 id。"""
    with http_app.app_context():
        major, _, _, kps = _chain(major_name, kp_names)
        return major.id, [k.id for k in kps]


def _kp_count(http_app):
    with http_app.app_context():
        return KnowledgePoint.query.count()


# ── HTTP 层：真路由 + 真库（临时文件库，conftest 已隔开生产库）─────────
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


def _teacher(http_app, hclient, username):
    r = hclient.post('/api/register', json={'username': username,
                                            'password': 'pw-123456', 'role': 'teacher'})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _post(http_app, hclient, token, payload):
    return hclient.post('/api/questions', json=payload,
                        headers={'Authorization': f'Bearer {token}'})


def _linked_ids(http_app, qid):
    with http_app.app_context():
        rows = db.session.query(question_knowledge_point).filter(
            question_knowledge_point.c.question_id == qid).all()
        return {r.knowledge_point_id for r in rows}


def _teacher_id(http_app, username):
    from database.models import User
    with http_app.app_context():
        return User.query.filter_by(username=username).first().id


def _put(http_app, hclient, token, qid, payload):
    return hclient.put(f'/api/questions/{qid}', json=payload,
                       headers={'Authorization': f'Bearer {token}'})


def _post_import(http_app, hclient, token, filename, raw):
    return hclient.post('/api/questions/import',
                        data={'file': (io.BytesIO(raw), filename)},
                        content_type='multipart/form-data',
                        headers={'Authorization': f'Bearer {token}'})


def _base_payload(major_id, content='题目', **extra):
    payload = {'content': content, 'type': 'single_choice', 'difficulty': 'easy',
               'answer': 'A', 'major_id': major_id}
    payload.update(extra)
    return payload


class TestHttpManualCreateLink:
    def test_knowledge_persisted_and_linked(self, http_app, hclient):
        major_id, kp_ids = _make_chain(http_app, '手建专业')
        token = _teacher(http_app, hclient, 'kp_manual_tea1')
        resp = _post(http_app, hclient, token, {
            'content': '进程调度说法正确的是？', 'type': 'single_choice',
            'difficulty': 'easy', 'answer': 'A', 'major_id': major_id,
            'knowledge': '进程调度, 数据库范式',
        })
        assert resp.status_code == 200, resp.get_json()
        body = resp.get_json()
        assert body['kp_linked'] == 2, '标签命中已有知识点必须回挂接条数，教师才知道不用手动补挂'
        assert _linked_ids(http_app, body['id']) == set(kp_ids)
        with http_app.app_context():
            q = db.session.get(Question, body['id'])
            assert q.knowledge == '进程调度,数据库范式', \
                '旧字符串列也要落库：错题检索/试卷分析/规则化归因都读它'

    def test_unmatched_tags_report_zero_and_create_no_kp(self, http_app, hclient):
        major_id, _ = _make_chain(http_app, '手建零挂专业', ('进程调度',))
        before = _kp_count(http_app)
        token = _teacher(http_app, hclient, 'kp_manual_tea2')
        resp = _post(http_app, hclient, token, {
            'content': '对不上的题', 'type': 'single_choice', 'difficulty': 'easy',
            'answer': 'A', 'major_id': major_id, 'knowledge': '根本不存在的名',
        })
        assert resp.status_code == 200, resp.get_json()
        qid = resp.get_json()['id']
        assert resp.get_json()['kp_linked'] == 0, '零挂接要如实回 0，别静默假装成功'
        assert _linked_ids(http_app, qid) == set()
        assert _kp_count(http_app) == before, '匹配不到不能顺手建知识点'

    def test_missing_knowledge_returns_null(self, http_app, hclient):
        major_id, _ = _make_chain(http_app, '手建不填专业', ('进程调度',))
        token = _teacher(http_app, hclient, 'kp_manual_tea3')
        resp = _post(http_app, hclient, token, {
            'content': '没填知识点的题', 'type': 'single_choice', 'difficulty': 'easy',
            'answer': 'A', 'major_id': major_id,
        })
        assert resp.status_code == 200, resp.get_json()
        assert resp.get_json()['kp_linked'] is None, \
            '没填 ≠ 填了但没匹配上，用 null 区分，不能让 0 兼任两种意思'

    def test_same_name_other_major_not_linked(self, http_app, hclient):
        """KnowledgePoint 唯一约束是 (chapter_id, name)，同名知识点跨专业各有一行。
        不限定专业就会把题挂到别人的知识点上，污染那个专业的掌握度与图谱。"""
        major_id, kps_a = _make_chain(http_app, '手建专业A', ('进程调度',))
        _, kps_b = _make_chain(http_app, '手建专业B', ('进程调度',))
        token = _teacher(http_app, hclient, 'kp_manual_tea4')
        resp = _post(http_app, hclient, token, {
            'content': '进程调度题', 'type': 'single_choice', 'difficulty': 'easy',
            'answer': 'A', 'major_id': major_id, 'knowledge': '进程调度',
        })
        assert resp.status_code == 200, resp.get_json()
        linked = _linked_ids(http_app, resp.get_json()['id'])
        assert linked == set(kps_a) and kps_b[0] not in linked

    def test_per_question_limit_is_five(self, http_app, hclient):
        names = tuple(f'手建知识点{i}' for i in range(7))
        major_id, _ = _make_chain(http_app, '手建上限专业', names)
        token = _teacher(http_app, hclient, 'kp_manual_tea5')
        resp = _post(http_app, hclient, token, {
            'content': '七个标签的题', 'type': 'single_choice', 'difficulty': 'easy',
            'answer': 'A', 'major_id': major_id, 'knowledge': ','.join(names),
        })
        assert resp.status_code == 200, resp.get_json()
        assert resp.get_json()['kp_linked'] == 5, \
            '单题上限必须与 AI 出题同一个口径（_KP_LINK_PER_QUESTION=5）'

    def test_tags_do_not_create_kp_links(self, http_app, hclient):
        """v5.23 正交口径不许被这次改动打破：标签纯组织/检索，不进知识点关联。"""
        major_id, _ = _make_chain(http_app, '手建标签专业', ('进程调度',))
        token = _teacher(http_app, hclient, 'kp_manual_tea6')
        resp = _post(http_app, hclient, token, {
            'content': '只带标签的题', 'type': 'single_choice', 'difficulty': 'easy',
            'answer': 'A', 'major_id': major_id, 'tags': ['易错', '高频'],
        })
        assert resp.status_code == 200, resp.get_json()
        assert resp.get_json()['kp_linked'] is None
        qid = resp.get_json()['id']
        assert _linked_ids(http_app, qid) == set()
        with http_app.app_context():
            assert db.session.get(Question, qid).tags == ['易错', '高频']


class TestLinkFailureIsolation:
    """挂题异常绝不能把「建题成功」报成失败：题在独立事务里已经 commit。"""

    def test_exception_keeps_question_and_returns_200(self, http_app, hclient, monkeypatch):
        major_id, _ = _make_chain(http_app, '手建异常专业', ('进程调度',))

        def boom(*a, **kw):
            raise RuntimeError('模拟关联表写入失败')
        # question_routes 是调用期才 import 该函数，替换模块属性即可命中
        monkeypatch.setattr('api.learning_engine.link_question_kps_by_names', boom)

        token = _teacher(http_app, hclient, 'kp_manual_tea7')
        resp = _post(http_app, hclient, token, {
            'content': '挂接会失败的题', 'type': 'single_choice', 'difficulty': 'easy',
            'answer': 'A', 'major_id': major_id, 'knowledge': '进程调度',
        })
        assert resp.status_code == 200, f'挂题失败不该影响建题：{resp.get_json()}'
        body = resp.get_json()
        assert body['kp_linked'] is None, '挂接异常时结果未知，回 null 而不是谎报 0'
        with http_app.app_context():
            assert db.session.get(Question, body['id']) is not None, \
                'rollback 只回滚挂题那一笔，已入库的题目不许被带走'
        assert _linked_ids(http_app, body['id']) == set()


class TestAuthGateUnchanged:
    def test_student_cannot_create(self, http_app, hclient):
        major_id, _ = _make_chain(http_app, '手建鉴权专业', ('进程调度',))
        r = hclient.post('/api/register', json={'username': 'kp_manual_stu1',
                                                'password': 'pw-123456', 'role': 'student'})
        token = r.get_json()['token']
        resp = _post(http_app, hclient, token, {
            'content': '学生建题', 'type': 'single_choice', 'difficulty': 'easy',
            'answer': 'A', 'major_id': major_id, 'knowledge': '进程调度',
        })
        assert resp.status_code == 403, resp.get_json()
        with http_app.app_context():
            assert not Question.query.filter_by(content='学生建题').first()


class TestNoSecondSplitter:
    """静态门：手动建题这条线只能复用 learning_engine 的切分与挂接函数。

    v7.55 排查「候选恒为 0」时吃过口径分散的亏，这里钉死别再出现第二套正则。
    """
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def test_question_routes_reuses_ai_link_helpers(self):
        with open(os.path.join(self.ROOT, 'api', 'question_routes.py'), encoding='utf-8') as f:
            text = f.read()
        assert 'link_question_kps_by_names' in text, '手动建题丢了关联表写入，缺口又回来了'
        assert 'split_knowledge_tags' in text, '归一化必须复用同一切分函数'
        assert '_KP_TAG_SPLIT' not in text and "re.split" not in text, \
            'question_routes 里不该再有第二套标签切分规则'

    def test_ai_path_still_uses_same_function(self):
        with open(os.path.join(self.ROOT, 'ai_service', 'services.py'), encoding='utf-8') as f:
            assert 'link_question_kps_by_names' in f.read(), \
                '两条建题线必须共用同一挂接实现，否则上限/专业限定会各自漂移'


def test_link_helper_limit_constant_unchanged(app):
    """上限常量来自 learning_engine，手动建题侧不得自带数字 5。"""
    import inspect

    import api.learning_engine as le
    default = inspect.signature(link_question_kps_by_names).parameters['limit'].default
    assert default == le._KP_LINK_PER_QUESTION == 5


# ── v7.56 拍板项一：PUT /api/questions/<id> 接 knowledge 并补挂关联 ────────
class TestHttpUpdateRelink:
    def test_put_writes_knowledge_and_links(self, http_app, hclient):
        major_id, kp_ids = _make_chain(http_app, '编辑专业', ('进程调度', '数据库范式'))
        token = _teacher(http_app, hclient, 'kp_edit_tea1')
        qid = _post(http_app, hclient, token,
                    _base_payload(major_id, '待编辑题')).get_json()['id']
        assert _linked_ids(http_app, qid) == set(), '建题时没填就不该有关联'

        resp = _put(http_app, hclient, token, qid, _base_payload(
            major_id, '待编辑题改过', knowledge=['进程调度', '数据库范式']))
        assert resp.status_code == 200, resp.get_json()
        assert resp.get_json()['kp_linked'] == 2, '编辑接口同样要报挂接条数'
        assert _linked_ids(http_app, qid) == set(kp_ids)
        with http_app.app_context():
            q = db.session.get(Question, qid)
            assert q.content == '待编辑题改过'
            assert q.knowledge == '进程调度,数据库范式', '数组入参也要走同一个归一口径'

    def test_put_is_additive_never_unlinks(self, http_app, hclient):
        """只补挂不解挂：改字符串不能把教师在图谱手工挂的关联顺手删掉。"""
        major_id, kp_ids = _make_chain(http_app, '编辑不解挂专业', ('进程调度', '数据库范式'))
        token = _teacher(http_app, hclient, 'kp_edit_tea2')
        qid = _post(http_app, hclient, token,
                    _base_payload(major_id, '不解挂题', knowledge='进程调度')).get_json()['id']
        assert _linked_ids(http_app, qid) == {kp_ids[0]}

        body = _put(http_app, hclient, token, qid, _base_payload(
            major_id, '不解挂题', knowledge='进程调度,数据库范式')).get_json()
        assert body['kp_linked'] == 1, '已挂的跳过，回执只计本次新挂（否则教师会以为重复挂）'
        assert _linked_ids(http_app, qid) == set(kp_ids)

        body = _put(http_app, hclient, token, qid,
                    _base_payload(major_id, '不解挂题', knowledge='')).get_json()
        assert body['kp_linked'] is None, '字符串已空，没东西可挂，回 null 而不是 0'
        assert _linked_ids(http_app, qid) == set(kp_ids), '清空字符串不许顺手解挂'

    def test_put_self_heals_legacy_string(self, http_app, hclient):
        """payload 不带 knowledge 也要补挂：AI 出的老题字符串列早有值，改个题干就该进闭环。"""
        major_id, kp_ids = _make_chain(http_app, '存量自愈专业', ('进程调度',))
        token = _teacher(http_app, hclient, 'kp_edit_tea3')
        uid = _teacher_id(http_app, 'kp_edit_tea3')
        with http_app.app_context():
            q = Question(content='存量题', type='single_choice', difficulty='easy',
                         answer='A', major_id=major_id, knowledge='进程调度',
                         creator_id=uid, source='ai')
            db.session.add(q)
            db.session.commit()
            qid = q.id
        assert _linked_ids(http_app, qid) == set(), '模拟 v7.56 前的存量题：有字符串、无关联'

        body = _put(http_app, hclient, token, qid, _base_payload(major_id, '存量题改过')).get_json()
        assert body['kp_linked'] == 1
        assert _linked_ids(http_app, qid) == {kp_ids[0]}

    def test_put_link_failure_keeps_update(self, http_app, hclient, monkeypatch):
        """挂接异常不能把「更新成功」报成失败：改动已在独立事务里 commit。"""
        major_id, _ = _make_chain(http_app, '编辑异常专业', ('进程调度',))
        token = _teacher(http_app, hclient, 'kp_edit_tea4')
        qid = _post(http_app, hclient, token,
                    _base_payload(major_id, '编辑异常题', knowledge='进程调度')).get_json()['id']

        def boom(*a, **kw):
            raise RuntimeError('模拟编辑时关联表写入失败')
        monkeypatch.setattr('api.learning_engine.link_question_kps_by_names', boom)

        resp = _put(http_app, hclient, token, qid, _base_payload(
            major_id, '编辑异常题改名', knowledge='进程调度,数据库范式'))
        assert resp.status_code == 200, f'挂题失败不该影响编辑：{resp.get_json()}'
        assert resp.get_json()['kp_linked'] is None
        with http_app.app_context():
            q = db.session.get(Question, qid)
            assert q.content == '编辑异常题改名', 'rollback 只能带走挂接那一笔，不能回滚已提交的题目改动'
            assert q.knowledge == '进程调度,数据库范式'

    def test_put_major_change_relinks_new_major(self, http_app, hclient):
        """跨专业搬题：新专业的同名 KP 要挂上；旧专业那条按「只补挂不解挂」留着，
        图谱侧本来就打了「本专业外」标记，解绑走知识点侧接口——本例钉的是口径，不是夸成功能。"""
        a_id, kp_a = _make_chain(http_app, '搬题专业A', ('进程调度',))
        b_id, kp_b = _make_chain(http_app, '搬题专业B', ('进程调度',))
        token = _teacher(http_app, hclient, 'kp_edit_tea5')
        qid = _post(http_app, hclient, token,
                    _base_payload(a_id, '搬题', knowledge='进程调度')).get_json()['id']

        body = _put(http_app, hclient, token, qid,
                    _base_payload(b_id, '搬题', knowledge='进程调度')).get_json()
        assert body['kp_linked'] == 1, '搬专业后必须按新专业重新解析候选，不能拿旧专业的行交差'
        linked = _linked_ids(http_app, qid)
        assert kp_b[0] in linked and kp_a[0] in linked

    def test_non_owner_teacher_still_forbidden(self, http_app, hclient):
        """接 knowledge 不许顺手放宽所有权：仍只能改自己建的题。"""
        major_id, _ = _make_chain(http_app, '编辑鉴权专业', ('进程调度',))
        t1 = _teacher(http_app, hclient, 'kp_edit_tea6')
        t2 = _teacher(http_app, hclient, 'kp_edit_tea7')
        qid = _post(http_app, hclient, t1,
                    _base_payload(major_id, '别人的题')).get_json()['id']
        resp = _put(http_app, hclient, t2, qid,
                    _base_payload(major_id, '别人的题', knowledge='进程调度'))
        assert resp.status_code == 403, resp.get_json()
        assert _linked_ids(http_app, qid) == set()


# ── v7.56 拍板项二：/questions/import 读知识点列并挂接 ──────────────
class TestHttpImportLink:
    def test_csv_knowledge_column_persisted_and_linked(self, http_app, hclient):
        major_id, kp_ids = _make_chain(http_app, '导入专业', ('函数定义', '关键字'))
        before = _kp_count(http_app)
        csv_raw = ('题目内容,专业,题型,难度,答案,解析,知识点\n'
                   '哪个关键字定义函数,导入专业,single_choice,easy,B,def 定义函数,函数定义、关键字\n'
                   '对不上的题,导入专业,single_choice,easy,A,无,根本没这个名\n'
                   '没填知识点的题,导入专业,single_choice,easy,C,无,').encode('utf-8')
        token = _teacher(http_app, hclient, 'kp_imp_tea1')
        resp = _post_import(http_app, hclient, token, 'bank.csv', csv_raw)
        assert resp.status_code == 200, resp.get_json()
        body = resp.get_json()
        assert body['success'] is True and body['count'] == 3, body
        assert body['kp_linked'] == 1, '题数口径（不是关联条数）：三题里只有一题挂上'
        assert _kp_count(http_app) == before, '导入同样不许自动建知识点'

        with http_app.app_context():
            hit = Question.query.filter_by(content='哪个关键字定义函数').first()
            miss = Question.query.filter_by(content='对不上的题').first()
            blank = Question.query.filter_by(content='没填知识点的题').first()
            assert hit.knowledge == '函数定义,关键字'
            hit_id, miss_id = hit.id, miss.id
        assert _linked_ids(http_app, hit_id) == set(kp_ids)
        assert _linked_ids(http_app, miss_id) == set()
        with http_app.app_context():
            assert db.session.get(Question, blank.id).knowledge in ('', None)

    def test_legacy_csv_without_column_still_imports(self, http_app, hclient):
        """旧模板没这列也必须能导，kp_linked 如实回 0。"""
        _make_chain(http_app, '旧模板专业', ('进程调度',))
        csv_raw = ('题目内容,专业,题型,难度,答案,解析\n'
                   '旧模板题,旧模板专业,single_choice,easy,A,无解析\n').encode('utf-8')
        token = _teacher(http_app, hclient, 'kp_imp_tea2')
        body = _post_import(http_app, hclient, token, 'old.csv', csv_raw).get_json()
        assert body['success'] is True and body['count'] == 1
        assert body['kp_linked'] == 0

    def test_link_failure_keeps_whole_batch(self, http_app, hclient, monkeypatch):
        """批量导入里一处挂接异常不能废掉整批题。"""
        _make_chain(http_app, '导入异常专业', ('进程调度',))
        csv_raw = ('题目内容,专业,题型,难度,答案,知识点\n'
                   '导入异常题1,导入异常专业,single_choice,easy,A,进程调度\n'
                   '导入异常题2,导入异常专业,single_choice,easy,B,进程调度\n').encode('utf-8')
        token = _teacher(http_app, hclient, 'kp_imp_tea3')

        def boom(*a, **kw):
            raise RuntimeError('模拟导入挂接阶段关联表写入失败')
        monkeypatch.setattr('api.learning_engine.link_question_kps_by_names', boom)

        resp = _post_import(http_app, hclient, token, 'bad.csv', csv_raw)
        assert resp.status_code == 200, f'挂接失败不该把导入报成 500：{resp.get_json()}'
        body = resp.get_json()
        assert body['success'] is True and body['count'] == 2, body
        assert body['kp_linked'] == 0
        with http_app.app_context():
            assert Question.query.filter(Question.content.in_(['导入异常题1', '导入异常题2'])).count() == 2, \
                '逐题挂接失败只回滚那一笔，已入库的题目不许被带走'

    def test_csv_template_adopts_knowledge_column(self, http_app, hclient):
        """模板不教这列，教师永远不知道导入能带知识点。"""
        token = _teacher(http_app, hclient, 'kp_imp_tea4')
        r = hclient.get('/api/questions/template/csv',
                        headers={'Authorization': f'Bearer {token}'})
        assert r.status_code == 200
        head = r.data.decode('utf-8-sig').splitlines()[0]
        assert '知识点' in head, head

    def test_word_knowledge_line_parsed(self, app):
        pytest.importorskip('docx')
        from docx import Document as DocxDocument

        buf = io.BytesIO()
        doc = DocxDocument()
        for line in ['【导入异常专业】', '第1题', '哪个关键字定义函数？', 'A. class', 'B. def',
                     '答案：B', '解析：def 定义函数', '知识点：函数定义, 关键字']:
            doc.add_paragraph(line)
        doc.save(buf)
        buf.seek(0)
        rows = _parse_word_questions(buf)
        assert len(rows) == 1
        assert rows[0]['knowledge'] == '函数定义, 关键字', 'Word 「知识点：」行要进导入链路'
        assert rows[0]['content'] == '哪个关键字定义函数？'

    def test_word_without_knowledge_line(self, app):
        pytest.importorskip('docx')
        from docx import Document as DocxDocument

        buf = io.BytesIO()
        doc = DocxDocument()
        for line in ['第1题', '没有知识点行的题', 'A. x', 'B. y', '答案：A']:
            doc.add_paragraph(line)
        doc.save(buf)
        buf.seek(0)
        assert _parse_word_questions(buf)[0]['knowledge'] == ''


# ── v7.56 拍板项三：前端建题表单必须能填、能回显 ────────────────
class TestFrontendKnowledgeWiring:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    VUE = os.path.join(ROOT, 'frontend', 'src', 'views', 'QuestionList.vue')

    def _text(self):
        with open(self.VUE, encoding='utf-8') as f:
            return f.read()

    def test_dialog_has_knowledge_input(self):
        text = self._text()
        assert 'v-model="form.knowledge"' in text, \
            '后端接住了但表单没输入项，这条线依旧闭不了环（v7.55 登记的原始缺口）'
        assert 'knowledge: []' in text, '建题初始态没这个字段，POST/PUT  payload 里就不会有它'
        assert '/api/learning/knowledge-points' in text, '候选必须走现有 KP 接口，不在前端拼另一套查询'
        assert 'fetchKpOptions(form.value.major_id)' in text, '同名 KP 跨专业各一行，切专业必须重拉候选'

    def test_edit_paths_backfill_knowledge(self):
        text = self._text()
        assert text.count('form.value.knowledge = toKpArray(') == 2, \
            '两个编辑入口（列表卡片/详情弹窗）都要把串洗成数组回显，否则打开就是空'

    def test_page_keeps_single_knowledge_splitter(self):
        text = self._text()
        assert text.count('const toKpArray') == 1
        assert '.knowledge.split(' not in text, '切串口径得收敛到 toKpArray 一处，不能四处各写一个 split'

    def test_backend_routes_import_wired(self):
        with open(os.path.join(self.ROOT, 'api', 'question_routes.py'), encoding='utf-8') as f:
            text = f.read()
        assert "q_data.get('知识点')" in text, '导入不读知识点列，批量导的题依旧进不了闭环'
        assert 'kp_linked_question_count' in text, '导入回执要用题数口径，与 AI 出题一致'
        assert '知识点：' in text, 'Word 正文的「知识点：」行要能被解析'


# ── 浏览器实测撞到的既有缺陷：下拉未选回传 '' 会把建题打成 500 ────────
class TestBlankSelectGuard:
    """课程下拉初始值是空串，发去后端直接进 Integer 列，PostgreSQL 会拒
    （`无效的类型 integer 输入语法: ""`）而 SQLite 默默吞下——本轮把知识点输入项接上后
    走 UI 建题才撞到，两条线（POST/PUT）一起洗。"""

    def test_post_blank_course_id_lands_null(self, http_app, hclient):
        major_id, kp_ids = _make_chain(http_app, '空串专业', ('进程调度',))
        token = _teacher(http_app, hclient, 'kp_blank_tea1')
        resp = _post(http_app, hclient, token, _base_payload(
            major_id, '空串课程题', course_id='', knowledge='进程调度'))
        assert resp.status_code == 200, resp.get_json()
        body = resp.get_json()
        assert body['kp_linked'] == 1
        with http_app.app_context():
            assert db.session.get(Question, body['id']).course_id is None, \
                '未选课程要落 NULL，不能把空串当外键值发下去'

    def test_put_blank_course_id_lands_null(self, http_app, hclient):
        major_id, _ = _make_chain(http_app, '空串专业二', ('进程调度',))
        token = _teacher(http_app, hclient, 'kp_blank_tea2')
        qid = _post(http_app, hclient, token,
                    _base_payload(major_id, '待改课程题', course_id=None)).get_json()['id']
        resp = _put(http_app, hclient, token, qid,
                    _base_payload(major_id, '待改课程题', course_id=''))
        assert resp.status_code == 200, resp.get_json()
        with http_app.app_context():
            assert db.session.get(Question, qid).course_id is None

    def test_blank_major_id_falls_back_to_400(self, http_app, hclient):
        """专业是必填：空串洗成 None 后要按原语义报 400，而不是进库撞 500。"""
        _make_chain(http_app, '空串专业三', ('进程调度',))
        token = _teacher(http_app, hclient, 'kp_blank_tea3')
        resp = _post(http_app, hclient, token, _base_payload('', '空串专业题'))
        assert resp.status_code == 400, resp.get_json()

    def test_frontend_sends_null_not_empty_string(self):
        vue = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           'frontend', 'src', 'views', 'QuestionList.vue')
        with open(vue, encoding='utf-8') as f:
            text = f.read()
        assert 'form.value.course_id = null' in text, \
            '未选中的下拉要在提交前洗成 null，否则 PG 上建题直接 500'


# ── 收尾遗留一：选项题必须有地方填正确答案 ────────────────
class TestOptionAnswerInput:
    """浏览器实测发现的既有缺陷：`showTextAnswer` 对 optionTypes 返回 false，
    而选项区只有一句「答案请填写选项字母」的文案——教师从 UI 手建单选/多选题时
    无处填正确答案（而 `answer` 列恰恰是 `check_objective` 判分的依据）。"""

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _vue(self):
        with open(os.path.join(self.ROOT, 'frontend', 'src', 'views', 'QuestionList.vue'),
                  encoding='utf-8') as f:
            return f.read()

    def test_option_types_have_answer_input(self):
        text = self._vue()
        assert 'v-if="showOptions"' in text and '正确答案' in text, \
            '选项题必须有自己的答案输入项，不能只留一句文案' 
        assert '<el-radio-group v-if="form.type === ' in text, '单选题给 radio'
        assert 'v-model="answerLetters"' in text, '多选题给 checkbox，需一个数组模型'

    def test_answer_letters_shape_and_letter_source(self):
        text = self._vue()
        assert text.count('const OPTION_LETTERS') == 1, '字母表全页只能一份'
        assert "['A','B','C','D','E','F','G','H'][idx]" not in text, \
            '行标签不能再按原始行号发字母：buildOptions 会剔掉空行，屏上的 D 存库里其实是 C'
        assert "sort().join('')" in text, '多选要按字母序拼成 AB 这样的串（判分侧排序去重）'
        assert "form.value.type === 'single_choice'" in text, '多选改单选时得把多答案退回去'

    def test_letter_string_matches_backend_grading(self):
        """前端存的格式必须能被现有判分函数直接认。"""
        from api.exam_engine import check_objective
        assert check_objective('single_choice', 'A', 'A')[0] is True
        assert check_objective('single_choice', 'B', 'A')[0] is False
        # 拼接顺/分隔/大小写都不影响多选判分，所以 radio/checkbox 存 'AB' 安全
        assert check_objective('multiple_choice', 'AB', 'BA')[0] is True
        assert check_objective('multiple_choice', 'a,b', 'AB')[0] is True
        assert check_objective('multiple_choice', 'A', 'AB')[0] is False
