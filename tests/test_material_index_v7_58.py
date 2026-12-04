# -*- coding: utf-8 -*-
"""v7.58 回归门：资料库知识点索引（专业→课程→章节→知识点）+ 内嵌查看/编辑。

用户原话：「在现有基础上增加专业、课程、章节分类，以知识点作为索引，然后显示的
界面窗口是嵌入的，而不是点击后就弹出」。三处拍板：新端点专属索引树、树尾未挂桶 +
编辑弹窗可补挂、查看与编辑都内嵌。

锁定语义（后端）：
- GET /learning/materials/index 只收录「本人 active 且挂了知识点」的资料：这是导航树，
  与 my-knowledge 的资产全景树（含 0 资料 KP）口径不同，每个节点计数都必须点得出列表。
- deprecated 知识点照挂进树并标 kp_status——资料是真资产，藏了会让「全部 N 份」与
  树上计数对不上账（v7.14 资产驱动教训的反向应用：资产页宁多勿空，导航页宁准勿空）。
- GET /learning/materials 新增 major_id/course_id/chapter_id（走 KP 链 join）与
  untagged=1（knowledge_point_id IS NULL）；只对「我的资料」分支生效。
- POST/PUT 接 knowledge_point_id：空串/0/null 洗成不挂（v7.56 收尾的 PG Integer 空串
  500 同款坑）；传了但不存在/已下线 → 400 明说，不静默丢弃后让人在树上永远找不到。
- 详情（with_content）补 major/course/chapter 链路字段，列表不带（别给 200 行 N+1）。

锁定语义（前端，静态门）：
- 查看/编辑不再有 el-dialog；内嵌 reader-panel + pane 状态机。
- 层级筛选参数发得出、untagged 与层级互斥、保存后 loadIndex 跟数。
"""
import os

import pytest

from database import db
from database.models import Chapter, Course, KnowledgePoint, Major, StudyMaterial


# ── 造「专业 → 课程 → 章节 → 知识点」链路（同 v7.56 文件的 _chain 口径）────
def _chain(major_name, kp_names=('进程调度', '数据库范式'), kp_status='active'):
    major = Major(name=major_name)
    db.session.add(major)
    db.session.flush()
    course = Course(name='操作系统', major_id=major.id, credit=4.0)
    db.session.add(course)
    db.session.flush()
    chapter = Chapter(name='第1章 概述', course_id=course.id, order_num=1)
    db.session.add(chapter)
    db.session.flush()
    kps = []
    for i, name in enumerate(kp_names):
        kp = KnowledgePoint(chapter_id=chapter.id, name=name, status=kp_status,
                            difficulty='easy', order_num=i)
        db.session.add(kp)
        kps.append(kp)
    db.session.commit()
    return major, course, chapter, kps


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


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


def _make_chain(http_app, major_name, kp_names=('进程调度', '数据库范式'), kp_status='active'):
    """建链路并只回主键：http_app 是类级夹具，跳出 app_context 后读 ORM 实例会 Detached"""
    with http_app.app_context():
        major, course, chapter, kps = _chain(major_name, kp_names, kp_status)
        return major.id, course.id, chapter.id, [k.id for k in kps]


def _mk_material(http_app, hclient, token, title, kp_id=None):
    payload = {'title': title, 'kind': 'manual', 'content': '# ' + title}
    if kp_id is not None:
        payload['knowledge_point_id'] = kp_id
    r = hclient.post('/api/learning/materials', json=payload, headers=_auth(token))
    assert r.status_code == 200, r.get_json()
    return r.get_json()['material']['id']


class TestMaterialIndexTree:
    def test_tree_counts_and_untagged_bucket(self, http_app, hclient):
        major_id, course_id, chapter_id, kp_ids = _make_chain(http_app, '索引专业甲')
        token = _teacher(http_app, hclient, 'idx_t1')
        _mk_material(http_app, hclient, token, '甲1', kp_ids[0])
        _mk_material(http_app, hclient, token, '甲2', kp_ids[0])
        _mk_material(http_app, hclient, token, '甲3', kp_ids[1])
        _mk_material(http_app, hclient, token, '甲4无归属')          # 未挂桶
        r = hclient.get('/api/learning/materials/index', headers=_auth(token))
        assert r.status_code == 200
        data = r.get_json()
        mj = next(m for m in data['majors'] if m['major_id'] == major_id)
        co = mj['courses'][0]
        ch = co['chapters'][0]
        kp1 = next(k for k in ch['knowledge_points'] if k['knowledge_point_id'] == kp_ids[0])
        assert kp1['material_count'] == 2, '单 KP 计数必须等于该知识点下的资料数'
        assert ch['material_count'] == 3 and co['material_count'] == 3 and mj['material_count'] == 3, \
            '上级计数是下级之和，树上每级数字都要与右侧列表对得上'
        assert data['untagged_count'] == 1, '手写未挂 KP 的资料必须进树尾桶，不能凭空蒸发'
        assert data['total'] == 4 and data['kp_count'] == 2

    def test_tree_excludes_other_users(self, http_app, hclient):
        _, _, _, kp_ids = _make_chain(http_app, '索引专业乙')
        t1 = _teacher(http_app, hclient, 'idx_t2a')
        t2 = _teacher(http_app, hclient, 'idx_t2b')
        _mk_material(http_app, hclient, t1, '甲的料', kp_ids[0])
        _mk_material(http_app, hclient, t2, '乙的料')   # 未挂 kp，只在 t2 的 untagged 里
        with http_app.app_context():
            assert StudyMaterial.query.filter_by(title='乙的料').count() == 1, \
                '前提：t2 的真有资料，否则隔离断言是空转'
        r = hclient.get('/api/learning/materials/index', headers=_auth(t1))
        data = r.get_json()
        all_kp_ids = {k['knowledge_point_id'] for m in data['majors'] for c in m['courses']
                      for ch in c['chapters'] for k in ch['knowledge_points']}
        assert kp_ids[0] in all_kp_ids
        assert data['untagged_count'] == 0, '未挂桶同样只数本人的资料，t2 的散料不能泄露进 t1 的树'

    def test_deprecated_kp_stays_in_tree(self, http_app, hclient):
        # 链路与资料先在 active 状态下建（POST 拒绝新挂已下线 KP，那是设计行为），
        # 再把知识点软删——测的是「先挂后下线」的存量数据仍要在树里可见并标状态
        _, _, _, kp_ids = _make_chain(http_app, '索引专业丙', kp_names=['旧知识点'])
        token = _teacher(http_app, hclient, 'idx_t3')
        _mk_material(http_app, hclient, token, '丙1', kp_ids[0])
        with http_app.app_context():
            kp = db.session.get(KnowledgePoint, kp_ids[0])
            kp.status = 'deprecated'
            db.session.commit()
        r = hclient.get('/api/learning/materials/index', headers=_auth(token))
        rows = [k for m in r.get_json()['majors'] for c in m['courses']
                for ch in c['chapters'] for k in ch['knowledge_points']
                if k['knowledge_point_id'] == kp_ids[0]]
        assert rows and rows[0]['kp_status'] == 'deprecated', \
            '已下线知识点的资料是真资产，要照挂并标状态，不能静默藏出对不上账'

    def test_index_requires_login(self, hclient):
        assert hclient.get('/api/learning/materials/index').status_code == 401


class TestMaterialListLevelFilters:
    def test_major_course_chapter_filters(self, http_app, hclient):
        m1, c1, h1, kp1 = _make_chain(http_app, '筛选专业A', ('A知识',))
        m2, c2, h2, kp2 = _make_chain(http_app, '筛选专业B', ('B知识',))
        # 第二个课程/章节挂在专业A下，验证 course/chapter 两级不串
        with http_app.app_context():
            co2 = Course(name='数据结构', major_id=m1, credit=3.0)
            db.session.add(co2)
            db.session.commit()
            c2id = co2.id
            ch2 = Chapter(name='第2章 线性表', course_id=co2.id, order_num=2)
            db.session.add(ch2)
            db.session.commit()
            h2id = ch2.id
            kp = KnowledgePoint(chapter_id=ch2.id, name='链表', status='active')
            db.session.add(kp)
            db.session.commit()
            kp3 = kp.id
        token = _teacher(http_app, hclient, 'flt_t1')
        id_a = _mk_material(http_app, hclient, token, '筛A', kp1[0])
        id_b = _mk_material(http_app, hclient, token, '筛B', kp2[0])
        id_a2 = _mk_material(http_app, hclient, token, '筛A章2', kp3)
        _mk_material(http_app, hclient, token, '筛无')

        def ids(**params):
            r = hclient.get('/api/learning/materials', query_string=params, headers=_auth(token))
            assert r.status_code == 200
            return {x['id'] for x in r.get_json()['items']}

        assert ids(major_id=m1) == {id_a, id_a2}
        assert ids(major_id=m2) == {id_b}
        assert ids(course_id=c2id) == {id_a2}
        assert ids(chapter_id=h1) == {id_a}
        assert ids(chapter_id=h2id) == {id_a2}, '按章节筛选不能串到同课程其它章'

    def test_untagged_filter(self, http_app, hclient):
        _, _, _, kp_ids = _make_chain(http_app, '筛选专业C', ('C知识',))
        token = _teacher(http_app, hclient, 'flt_t2')
        _mk_material(http_app, hclient, token, '浮挂的', kp_ids[0])
        loose = _mk_material(http_app, hclient, token, '散养的')
        r = hclient.get('/api/learning/materials', query_string={'untagged': 1},
                        headers=_auth(token))
        items = r.get_json()['items']
        got = {x['id'] for x in items}
        assert loose in got
        assert all(x['knowledge_point_id'] is None for x in items), \
            'untagged=1 只回未挂知识点的行'

    def test_level_filters_ignored_on_favorite_branch(self, http_app, hclient):
        """收藏栏走 MaterialFavorite，不吃层级参数（与 v7.53 不吃 kp 同口径）"""
        m1, _, _, kp1 = _make_chain(http_app, '筛选专业D', ('D知识',))
        owner = _teacher(http_app, hclient, 'flt_t3_owner')
        fan = _teacher(http_app, hclient, 'flt_t3_fan')
        mid = _mk_material(http_app, hclient, owner, '被收藏的', kp1[0])
        # 收藏端点硬前提：资料已公开且非本人（L8527 docstring），否则整例是空转
        assert hclient.put(f'/api/learning/materials/{mid}',
                           json={'is_public': True}, headers=_auth(owner)).status_code == 200
        r = hclient.post(f'/api/learning/materials/{mid}/favorite', headers=_auth(fan))
        assert r.status_code == 200 and r.get_json()['favorited'], r.get_json()
        r = hclient.get('/api/learning/materials',
                        query_string={'favorite': 1, 'major_id': m1 + 99999},
                        headers=_auth(fan))
        assert {x['id'] for x in r.get_json()['items']} == {mid}, \
            '收藏分支混进不存在的 major_id 也不能把列表筛空（参数在该分支无意义）'


class TestMaterialKpAttach:
    def test_post_blank_kp_never_500(self, http_app, hclient):
        """空串/0/'0' 一律洗成不挂——Integer 外键吃 '' 在 PostgreSQL 上整请求 500"""
        _make_chain(http_app, '挂载专业E', ('E知识',))
        token = _teacher(http_app, hclient, 'att_t1')
        for raw in ('', 0, '0', None):
            r = hclient.post('/api/learning/materials',
                             json={'title': f'洗值{raw!r}', 'kind': 'manual',
                                   'knowledge_point_id': raw}, headers=_auth(token))
            assert r.status_code == 200, (raw, r.get_json())
            assert r.get_json()['material']['knowledge_point_id'] is None

    def test_post_unknown_or_deprecated_kp_returns_400(self, http_app, hclient):
        _, _, _, kp_dep = _make_chain(http_app, '挂载专业F', ('F下线',), kp_status='deprecated')
        token = _teacher(http_app, hclient, 'att_t2')
        r = hclient.post('/api/learning/materials',
                         json={'title': '挂空号', 'knowledge_point_id': 999999},
                         headers=_auth(token))
        assert r.status_code == 400 and '不存在' in r.get_json()['message']
        r = hclient.post('/api/learning/materials',
                         json={'title': '挂下线', 'knowledge_point_id': kp_dep[0]},
                         headers=_auth(token))
        assert r.status_code == 400 and '下线' in r.get_json()['message'], \
            '挂不上要明说，不能静默丢后让人在索引树里永远找不到这份资料'

    def test_put_attach_detach_and_chain(self, http_app, hclient):
        major_id, course_id, chapter_id, kp_ids = _make_chain(http_app, '挂载专业G', ('G知识',))
        token = _teacher(http_app, hclient, 'att_t3')
        mid = _mk_material(http_app, hclient, token, '先散养后补挂')   # POST 不挂
        r = hclient.put(f'/api/learning/materials/{mid}',
                        json={'knowledge_point_id': kp_ids[0]}, headers=_auth(token))
        assert r.status_code == 200
        r = hclient.get(f'/api/learning/materials/{mid}', headers=_auth(token))
        mat = r.get_json()['material']
        assert mat['knowledge_point_id'] == kp_ids[0]
        # 内嵌阅读面板的面包屑与编辑预选全靠这组链路字段
        assert (mat['major_id'], mat['course_id'], mat['chapter_id']) == \
            (major_id, course_id, chapter_id)
        assert mat['major_name'] == '挂载专业G' and mat['course_name'] == '操作系统'
        assert mat['chapter_name'] == '第1章 概述' and mat['kp_status'] == 'active'
        # 显式 null 解挂；带脏值则 400 且不动原值
        r = hclient.put(f'/api/learning/materials/{mid}',
                        json={'knowledge_point_id': None}, headers=_auth(token))
        assert r.get_json()['material']['knowledge_point_id'] is None
        r = hclient.put(f'/api/learning/materials/{mid}',
                        json={'knowledge_point_id': 888888}, headers=_auth(token))
        assert r.status_code == 400
        with http_app.app_context():
            assert db.session.get(StudyMaterial, mid).knowledge_point_id is None, \
                'PUT 校验失败不能把原值改掉（400 就该整行不动）'

    def test_list_carries_kp_name_without_chain(self, http_app, hclient):
        """列表行带 knowledge_point_name（卡片要显示），链路 id 只在详情出现（防 N+1）"""
        _, _, _, kp_ids = _make_chain(http_app, '链路专业H', ('H知识',))
        token = _teacher(http_app, hclient, 'att_t4')
        _mk_material(http_app, hclient, token, 'H的料', kp_ids[0])
        r = hclient.get('/api/learning/materials', headers=_auth(token))
        row = next(x for x in r.get_json()['items'] if x['title'] == 'H的料')
        assert row['knowledge_point_name'] == 'H知识'
        assert 'major_id' not in row and 'content' not in row


class TestFrontendWiring:
    """前端静态门：只扫非注释行——注释里如实写了旧弹窗名，扫全文会误伤"""

    def _code(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            'frontend', 'src', 'views', 'MaterialLibrary.vue')
        keep = []
        for line in open(path, encoding='utf-8').read().splitlines():
            s = line.strip()
            if s.startswith('//') or s.startswith('/*') or s.startswith('*') \
                    or s.startswith('<!--') or '-->' in s and s.startswith('<'):
                continue
            keep.append(line)
        return '\n'.join(keep)

    def test_view_and_edit_dialogs_are_gone(self):
        text = self._code()
        assert 'v-model="viewVisible"' not in text, '查看必须内嵌，不再弹 dialog'
        assert 'v-model="editVisible"' not in text, '编辑必须内嵌，不再弹 dialog'
        assert 'class="reader-panel"' in text
        assert "pane.value = 'view'" in text and "pane.value = 'edit'" in text

    def test_index_wired(self):
        text = self._code()
        assert "'/api/learning/materials/index'" in text, '左树必须吃专属索引端点'
        assert 'params.untagged = 1' in text
        assert 'params.major_id = cat.major_id' in text
        assert 'params.course_id = cat.course_id' in text
        assert 'params.chapter_id = cat.chapter_id' in text
        assert "['kp', 'kp_name', 'major', 'course', 'chapter', 'untagged']" in text, \
            'URL 深链的读写必须用同一串键名，写一套读一套刷新就丢筛选'

    def test_kp_picker_and_payload_blank_guard(self):
        text = self._code()
        assert "knowledge_point_id: editForm.knowledge_point_id || null" in text, \
            '未选发 null 不发空串（PG Integer 列的 500 坑）'
        assert "'/api/learning/knowledge-points'" in text
        assert 'loadIndex()' in text, '保存/删除后左树计数要跟着重拉，不然数字与现实不一致'

    def test_empty_state_covers_levels(self):
        text = self._code()
        assert '该分类层级下还没有沉淀过资料' in text
        assert '没有未挂知识点的资料' in text, '层级/未挂桶筛空时不能说成整库空'
