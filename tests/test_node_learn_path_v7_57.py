# -*- coding: utf-8 -*-
"""v7.57 节点学习页「缺少路径参数」白屏回归。

缺陷（用户截图：`127.0.0.1:5173/learning/node/11` 顶部红字「缺少路径参数」、整页空白）：
从「今日学习」的继续学习 CTA 点进节点页**必踩**。根因两条——
① `TodayStudy.vue` 的 CTA 只拼了 `node_id`，没拼 `?path=`，而 `NodeLearnView.vue` 把
   `pathId = Number(route.query.path || 0)` 当硬前提，缺了就直接 `return`；
   后端 `/learning/today` 的 `next_node` 其实一直下发 `path_id`，是前端没用它。
② 模板只有 `v-if="loading"` / `v-else-if="node"` 两档，**没有兜底分支**，
   凡是走不到 `node` 的路径（缺参数、节点不在路径里、路径请求失败）都渲染成白屏，
   页面上连一个可点的出路都没有；`loadPath()` 里「节点不存在」那条 `return` 还跳出了
   函数末尾的 `loading.value = false`，会永远停在「加载中...」。

覆盖：后端契约（`today.next_node.path_id`、`enrollments/mine` 的 `current_node_id`/`status`——
自愈反查全靠这两个字段）+ 前端静态门（CTA 带参、pathId 改 ref 且有反查、空态可达、加载中必须收口）。
全程走 conftest 改指的会话临时库，绝不触碰 instance/exam_system.db。
"""
import os

import pytest


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


@pytest.fixture()
def http_app():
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
        yield prod.app
        db.session.remove()


def _register(client, username):
    r = client.post('/api/register', json={
        'username': username, 'password': 'node-pw-123', 'role': 'student'})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _seed_path(app, owner_id, title='节点路径'):
    """专业→课程→章节→知识点 + 已发布路径（单节点），返回 {path_id, node_id, kp_id}

    只回 id 不回 ORM 对象：commit 后属性已 expire，跳出 app_context 再碰会报 Detached。"""
    from database import db
    from database.models import (Chapter, Course, KnowledgePoint, LearningPath,
                                 LearningPathNode, Major)

    with app.app_context():
        major = Major(name='节点专业')
        course = Course(name='节点课程', major=major)
        chapter = Chapter(name='节点章节', course=course)
        kp = KnowledgePoint(name='顺序结构', chapter=chapter)
        db.session.add_all([major, course, chapter, kp])
        db.session.commit()
        path = LearningPath(title=title, major_id=major.id, creator_id=owner_id,
                            status='published')
        db.session.add(path)
        db.session.commit()
        node = LearningPathNode(path_id=path.id, node_type='knowledge_point',
                                knowledge_point_id=kp.id, order_num=1)
        db.session.add(node)
        db.session.commit()
        return {'path_id': path.id, 'node_id': node.id, 'kp_id': kp.id}


def _enrolled(client, username):
    """注册学生 → 建路径 → 加入，返回 (token, ids)"""
    from database.models import User

    c = client
    token = _register(c, username)
    with c.application.app_context():
        uid = User.query.filter_by(username=username).first().id
    ids = _seed_path(c.application, uid)
    r = c.post(f"/api/learning/paths/{ids['path_id']}/enrollments", headers=_auth(token), json={})
    assert r.status_code == 200, r.get_json()
    return token, ids


# ── 后端契约：自愈反查依赖的两个字段必须一直在 ──────────────────
class TestBackendContract:
    def test_today_next_node_carries_path_id(self, http_app):
        """CTA 的数据源：next_node 必须带 path_id，否则前端拼不出 ?path="""
        c = http_app.test_client()
        token, ids = _enrolled(c, 'node757_t1')
        r = c.get('/api/learning/today', headers=_auth(token))
        assert r.status_code == 200, r.get_json()
        nn = r.get_json()['next_node']
        assert nn, r.get_json()
        assert nn['node_id'] == ids['node_id']
        assert nn['path_id'] == ids['path_id'], '前端 CTA 靠这个字段拼 ?path='

    def test_enrollments_mine_exposes_current_node_and_status(self, http_app):
        """缺 ?path= 时的反查依据：current_node_id 与 status 必须可判"""
        c = http_app.test_client()
        token, ids = _enrolled(c, 'node757_t2')
        r = c.get('/api/learning/paths/enrollments/mine', headers=_auth(token))
        assert r.status_code == 200, r.get_json()
        mine = [p for p in r.get_json() if p['id'] == ids['path_id']]
        assert len(mine) == 1, r.get_json()
        enr = mine[0]['my_enrollment']
        assert enr['status'] == 'active'
        assert enr['current_node_id'] == ids['node_id']


# ── 前端静态门：根因与兜底都必须钉住 ────────────────────────────
class TestFrontendNodePathParam:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _vue(self, name):
        with open(os.path.join(self.ROOT, 'frontend', 'src', 'views', name),
                  encoding='utf-8') as f:
            return f.read()

    def _code(self, name):
        """剥掉注释后的源码：本轮注释里如实记录了旧缺陷的原话，静态门只该管真代码"""
        keep = []
        for line in self._vue(name).splitlines():
            s = line.strip()
            if s.startswith('//') or s.startswith('/*') or s.startswith('*') \
                    or s.startswith('<!--'):
                continue
            keep.append(line)
        return '\n'.join(keep)

    def test_today_cta_passes_path_query(self):
        text = self._vue('TodayStudy.vue')
        assert '?path=${data.next_node.path_id}' in text, \
            '继续学习 CTA 必须把 path_id 拼进 URL，节点页只认这个参数'

    def test_node_view_path_id_is_resolvable_ref(self):
        text = self._vue('NodeLearnView.vue')
        assert 'const pathId = ref(' in text, 'pathId 要能自愈，不能是常量'
        assert 'const resolvePathId = async' in text
        # 旧写法是「弹一句『缺少路径参数』然后什么都不做」，页面上没有一个可点的出路
        assert '缺少路径参数' not in self._code('NodeLearnView.vue'), \
            '不能只弹一句没有出路的话就白屏'

    def test_node_view_has_reachable_empty_state(self):
        text = self._vue('NodeLearnView.vue')
        # 不能只断 `'<el-empty v-else'`：页内早就有 `<el-empty v-else-if="questions.length === 0">`，
        # 那种写法改不改都绿。钉根级兜底必须连它独有的 `v-else`（无 -if）+ 空态文案一起钉。
        assert '<el-empty v-else :description="emptyReason' in text, \
            '根级必须有 v-else 兜底分支，否则走不到 node 就是白屏'
        assert 'emptyReason' in text
        # 同理，`/learning/paths` 在 `goPathEnroll` 里本来就有，要钉的是空态那两个出路按钮
        assert '去学习路径' in text and '回今日学习' in text, \
            '空态要给回路径列表 / 回今日学习的入口，不能只有一句话'

    def test_resolve_scans_enrolled_path_nodes(self):
        """多条在读路径时，非「当前节点」也得能自愈（如手输 /learning/node/2）"""
        text = self._code('NodeLearnView.vue')
        seg = text.split('const resolvePathId = async')[1]
        assert 'active.slice(0, 10)' in seg, '逐条反查要有上限，不能按在读路径数量无限并发'
        assert '/api/learning/paths/${p.id}' in seg
        assert 'n.id === nodeId' in seg, '要比对节点表，不能只靠 current_node_id'

    def test_loadpath_must_close_loading_on_missing_node(self):
        """旧写法在「节点不存在」分支 return 时跳出了末尾的 loading=false，永远卡在加载中"""
        text = self._vue('NodeLearnView.vue')
        seg = text.split('const loadPath = async () => {')[1].split('\nconst resolvePathId')[0]
        assert 'loading.value = false' in seg.split('if (!node.value)')[1], \
            '节点不存在的分支必须自己收口 loading，否则空态永远不显示'
