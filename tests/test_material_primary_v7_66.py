# -*- coding: utf-8 -*-
"""v7.66 资料库主文件成组 + 正文下载 + 讲义口径回归。

AskUserQuestion 四项拍板 + 一条补充：
  ① 落点 = 资料库 MaterialLibrary 卡片；
  ② 主文件 = 两者结合：形态默认（lecture/mindmap 视为潜在主文件自动打头）+
     StudyMaterial.is_primary 手动指定覆盖（0062 迁移加列）；
  ③ 正文下载 = 补 GET /learning/materials/<mid>/export.md（对齐心得/笔记做法）；
  ④ 讲义口径 = 生成模板要求完整具体的知识点讲义，明确排除学习建议/计划/参考；
  ⑤ 补充：习题/练习/其它文档要与主文档联动成组、随其后但不在首位。

排序在应用层做（_order_materials_by_group）：组内 is_primary→讲义形态→
updated_at 倒序；组间按各组最大 updated_at 倒序；组维度 知识点>文件夹>单份。
互斥由 primary 写端点保证且逐条 ORM 赋值（实时镜像只认 session 脏对象，
Query.update 会让拷走的 SQLite 留脏组）。

后端走 conftest 会话临时库；静态门用 git show 反向验牙，基线钉死本版接线前
提交 BASE=ea3dfaa（v7.65 功能提交），不能用浮动 HEAD。
"""
import os
import subprocess
from datetime import timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# v7.65 结课归档提交：v7.66 接线前最后一个提交点，验牙基线钉死于此
BASE = 'ea3dfaa'


def _auth(token):
    return {'Authorization': f'Bearer {token}'}


# ── 后端功能（HTTP 层，真实 app + test_client）──────────────────

@pytest.fixture(scope='module')
def ctx():
    import app as prod
    from database import db

    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    from utils import security as sec
    if sec.limiter is not None:
        sec.limiter.enabled = False

    with prod.app.app_context():
        import database.models  # noqa: F401
        import homework.models  # noqa: F401
        db.create_all()
        yield {'c': prod.app.test_client(), 'app': prod.app}
        db.session.remove()


def _register(c, name):
    r = c.post('/api/register', json={'username': name, 'password': 'mp66-pw-123',
                                      'role': 'student'})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['token']


def _mk(user_id, kind, title, kp_id=None, folder_id=None, days_ago=0,
        is_primary=False, content='# 正文', source='manual'):
    """app context 内建资料行。updated_at 显式赋值控制组内/组间次序。

    只回 id：ORM 对象出了 app_context 会 detach，访问属性即炸。"""
    from database import db
    from database.models import StudyMaterial, utcnow
    m = StudyMaterial(user_id=user_id, kind=kind, title=title, content=content,
                      knowledge_point_id=kp_id, folder_id=folder_id, source=source,
                      is_primary=is_primary, status='active')
    m.updated_at = utcnow() - timedelta(days=days_ago)
    db.session.add(m)
    db.session.commit()
    return m.id


def _kp(tag):
    """最小可挂靠链路：专业→课程→章节→知识点，返回 kp.id。"""
    from database import db
    from database.models import Chapter, Course, KnowledgePoint, Major
    major = Major(name=f'mp66专业{tag}')
    course = Course(name=f'mp66课程{tag}', major=major)
    chapter = Chapter(name=f'mp66章节{tag}', course=course)
    kp = KnowledgePoint(name=f'mp66知识点{tag}', chapter=chapter)
    db.session.add_all([major, course, chapter, kp])
    db.session.commit()
    return kp.id


def _folder(user_id, name):
    from database import db
    from database.models import StudyFolder
    f = StudyFolder(user_id=user_id, name=name)
    db.session.add(f)
    db.session.commit()
    return f.id


def _items(c, tok, **params):
    r = c.get('/api/learning/materials', headers=_auth(tok), query_string=params)
    assert r.status_code == 200, r.get_json()
    return r.get_json()['items']


def test_group_default_order_lecture_head(ctx):
    """默认口径：讲义形态自动打头，习题/其它随其后成组、不占首位。"""
    with ctx['app'].app_context():
        tok = _register(ctx['c'], 'mp66_a')
        from database.models import User
        uid = User.query.filter_by(username='mp66_a').first().id
        kp = _kp('A')
        lec = _mk(uid, 'lecture', '讲义A', kp_id=kp, days_ago=3)
        quiz = _mk(uid, 'quiz', '习题A', kp_id=kp, days_ago=2)
        man = _mk(uid, 'manual', '手记A', kp_id=kp, days_ago=1)
        solo = _mk(uid, 'summary', '散摘要A', days_ago=5)
    items = _items(ctx['c'], tok)
    order = [m['id'] for m in items]
    # 组 kpA（最大 updated_at=1 天前）整体在 solo（5 天前）之前；
    # 组内 lecture 靠形态打头（尽管它最旧），其余按 updated_at 倒序
    assert order == [lec, man, quiz, solo], order
    heads = [m['id'] for m in items if m['primary']]
    assert heads == [lec, solo], '每组恰一个 primary'
    by_id = {m['id']: m for m in items}
    assert by_id[quiz]['group_id'] == lec, '习题组 id 指向主文件'
    assert by_id[lec]['group_id'] == lec
    # 序列化新字段齐且向后兼容
    assert by_id[lec]['is_primary'] is False, '未手动指定时 is_primary 为假'


def test_manual_primary_overrides_kind(ctx):
    """手动指定：习题被设为主文件后排首位，讲义退回随附位；同组互斥。"""
    c = ctx['c']
    with ctx['app'].app_context():
        tok = _register(c, 'mp66_b')
        from database.models import User
        uid = User.query.filter_by(username='mp66_b').first().id
        kp = _kp('B')
        lec = _mk(uid, 'lecture', '讲义B', kp_id=kp, days_ago=1)
        quiz = _mk(uid, 'quiz', '习题B', kp_id=kp, days_ago=2)
    r = c.post(f'/api/learning/materials/{quiz}/primary',
               headers=_auth(tok), json={'primary': True})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['material']['is_primary'] is True
    ids = [m['id'] for m in _items(c, tok)]
    assert ids == [quiz, lec], ids
    # 换设讲义为主文件后，习题的手动标记被互斥清掉（同组只许一个）
    r2 = c.post(f'/api/learning/materials/{lec}/primary',
                headers=_auth(tok), json={'primary': True})
    assert r2.status_code == 200
    with ctx['app'].app_context():
        from database import db
        from database.models import StudyMaterial
        assert db.session.get(StudyMaterial, quiz).is_primary is False
    ids = [m['id'] for m in _items(c, tok)]
    assert ids == [lec, quiz], ids


def test_group_scoping_folder_and_cross_group(ctx):
    """组维度：文件夹组同样成组；跨组互不干扰；solo 可设可取消。"""
    c = ctx['c']
    with ctx['app'].app_context():
        tok = _register(c, 'mp66_c')
        from database.models import User
        uid = User.query.filter_by(username='mp66_c').first().id
        kp = _kp('C')
        lec = _mk(uid, 'lecture', '讲义C', kp_id=kp, days_ago=9)   # kp 组
        fld = _folder(uid, '文件夹C')
        s1 = _mk(uid, 'summary', '摘要C', folder_id=fld, days_ago=1)
        s2 = _mk(uid, 'quiz', '习题C', folder_id=fld, days_ago=2)
    # folder 组更新更近排前面；组内无手动、无讲义形态 → updated_at 倒序
    ids = [m['id'] for m in _items(c, tok)]
    assert ids[:2] == [s1, s2], ids
    r = c.post(f'/api/learning/materials/{s2}/primary',
               headers=_auth(tok), json={'primary': True})
    assert r.status_code == 200
    ids = [m['id'] for m in _items(c, tok)]
    assert ids[:2] == [s2, s1], ids
    with ctx['app'].app_context():
        from database import db
        from database.models import StudyMaterial
        # kp 组的讲义没被 folder 组的设主误清（跨组不互斥）
        assert not db.session.get(StudyMaterial, lec).is_primary  # 本来就没设
    # 取消：允许一组暂无手动主文件，排序回退时间口径。注意设/取消都会触发
    # updated_at 的 onupdate 刷到当前（刚操作过的自然排活跃近位），s2 反而反超 s1
    r2 = c.post(f'/api/learning/materials/{s2}/primary',
                headers=_auth(tok), json={'primary': False})
    assert r2.status_code == 200 and not r2.get_json()['material']['is_primary']
    ids = [m['id'] for m in _items(c, tok)]
    assert ids[:2] == [s2, s1], ids


def test_primary_owner_only(ctx):
    """非本人资料设主文件：404（_get_own_material 口径，不暴露存在性）。"""
    c = ctx['c']
    with ctx['app'].app_context():
        tok_a = _register(c, 'mp66_d')
        from database.models import User
        uid_b = User.query.filter_by(username='mp66_c').first().id
        m = _mk(uid_b, 'lecture', '他人D', days_ago=1)
    r = c.post(f'/api/learning/materials/{m}/primary',
               headers=_auth(tok_a), json={'primary': True})
    assert r.status_code == 404, r.get_json()


def test_export_md(ctx):
    """正文导出：本人 200 + 文件名头 + 正文内容；未登录 401；他人私有 404。"""
    c = ctx['c']
    with ctx['app'].app_context():
        tok = _register(c, 'mp66_e')
        from database.models import User
        uid = User.query.filter_by(username='mp66_e').first().id
        m_att = _mk(uid, 'lecture', '导出E/特殊:名', content='## 概念定义\n具体知识内容XYZ',
                    days_ago=0, source='ai')
        from database import db
        from database.models import StudyMaterial
        m = db.session.get(StudyMaterial, m_att)
        # 附件条目要过 _normalize_attachments 校验（文件类必带 stored_name），
        # 裸 name 条目写库前就会被丢，这里造的是合法存量形状
        m.attachment_json = [{'name': '课件.pdf', 'type': 'doc', 'ext': '.pdf',
                              'stored_name': 'mp66_courseware.pdf', 'size': 10}]
        db.session.commit()
        mid = m_att
    r = c.get(f'/api/learning/materials/{mid}/export.md')
    assert r.status_code == 401
    r = c.get(f'/api/learning/materials/{mid}/export.md', headers=_auth(tok))
    assert r.status_code == 200, r.status_code
    assert r.mimetype == 'text/markdown'
    cd = r.headers['Content-Disposition']
    assert 'attachment' in cd and "filename*=UTF-8''" in cd
    body = r.data.decode('utf-8')
    assert '# 导出E/特殊:名' in body and '具体知识内容XYZ' in body
    assert '课件.pdf' in body, '附件清单应随正文导出'
    tok_o = _register(c, 'mp66_f')
    r2 = c.get(f'/api/learning/materials/{mid}/export.md', headers=_auth(tok_o))
    assert r2.status_code == 404, '私有资料对他人不暴露'
    with ctx['app'].app_context():
        from database import db
        from database.models import StudyMaterial
        db.session.get(StudyMaterial, mid).is_public = True
        db.session.commit()
    r3 = c.get(f'/api/learning/materials/{mid}/export.md', headers=_auth(tok_o))
    assert r3.status_code == 200, '公开后他人可下载正文'


def test_lecture_caliber_templates():
    """讲义口径：lecture/mindmap 模板与降级骨架要求完整具体知识点，排除建议/计划。"""
    from ai_service.services import MATERIAL_TEMPLATES, _degraded_material
    lec = MATERIAL_TEMPLATES['lecture']
    for seg in ('概念定义', '原理剖析', '案例讲解', '易错点', '课后习题'):
        assert seg in lec
    assert '完整详细' in lec and '可直接阅读学习' in lec
    assert '不是学习建议' in lec, '模板须显式排除建议/计划类元内容'
    mind = MATERIAL_TEMPLATES['mindmap']
    assert '完整讲义正文' in mind and '不得只写学习建议' in mind
    deg = _degraded_material('lecture', '某知识点', '数据结构', 'normal')
    assert '## 学习目标' in deg and '## 课后习题' in deg
    assert '知识点展开骨架' in deg, '降级骨架要自述是骨架而非成品建议'


# ── 静态门：接线标记 + 基线反向验牙 ──────────────────

BK = 'api/learning_routes.py'
ML = 'frontend/src/views/MaterialLibrary.vue'
MD = 'database/models.py'
MIG = 'migrations/versions/0062_material_primary.py'
AI = 'ai_service/services.py'


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
        return f.read()


def _head(rel):
    old = subprocess.run(['git', 'show', f'{BASE}:{rel}'],
                         cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if old.returncode != 0:
        pytest.skip(f'基线 {BASE} 不可达（浅克隆环境），跳过反向验牙')
    return old.stdout


def test_backend_endpoints_wired():
    src = _read(BK)
    assert "@api_learning_bp.route('/learning/materials/<int:mid>/export.md', methods=['GET'])" in src
    assert "@api_learning_bp.route('/learning/materials/<int:mid>/primary', methods=['POST'])" in src
    assert 'def _order_materials_by_group(' in src and 'def _material_group_key(' in src
    assert "'is_primary': bool(m.is_primary), 'primary': bool(primary), 'group_id': group_id" in src
    seg = src[src.index("'/learning/materials/<int:mid>/primary'"):]
    assert '@limiter.limit(RateLimitConfig.DATA_WRITE)' in seg[:400], '主文件端点未挂写限流'
    # 互斥清理必须是 ORM 循环（保实时镜像捕获），不许出现 bulk update
    assert 'sib.is_primary = False' in src


def test_model_migration_ai_wired():
    assert 'is_primary = db.Column(db.Boolean, nullable=False, default=False)' in _read(MD)
    mig = _read(MIG)
    assert "revision = '0062_material_primary'" in mig
    assert "down_revision = '0061_plan_subject_major'" in mig
    ai = _read(AI)
    assert '不是学习建议、时间计划或参考资料清单' in ai


def test_frontend_wired():
    src = _read(ML)
    assert '`/api/learning/materials/${m.id}/export.md`' in src
    assert '`/api/learning/materials/${m.id}/primary`' in src
    assert "responseType: 'blob'" in src
    assert '设为主文件' in src and '取消主文件' in src and '导出 Markdown' in src
    assert 'mat-follow' in src and '主文件' in src


@pytest.mark.parametrize('rel,markers', [
    (BK, ["'/learning/materials/<int:mid>/export.md'",
          "'/learning/materials/<int:mid>/primary'",
          'def _order_materials_by_group(',
          "'is_primary': bool(m.is_primary)"]),
    (ML, ['设为主文件', '导出 Markdown', 'mat-follow']),
    (MD, ['is_primary = db.Column']),
    (AI, ['不是学习建议、时间计划或参考资料清单']),
])
def test_head_baseline_red(rel, markers):
    """验牙：接线前基线（ea3dfaa）里本版标记全不存在，改前必红。"""
    old = _head(rel)
    for m in markers:
        assert m not in old, f'{rel} 的基线码竟已有「{m}」，验牙失效'


def test_baseline_migration_absent():
    """0062 迁移在基线里不存在——本版新增而非改版。先探可达性再判（同 v7.65 教训）。"""
    reach = subprocess.run(['git', 'cat-file', '-e', f'{BASE}^{{commit}}'],
                           cwd=ROOT, capture_output=True)
    if reach.returncode != 0:
        pytest.skip(f'基线 {BASE} 不可达（浅克隆环境），跳过反向验牙')
    old = subprocess.run(['git', 'show', f'{BASE}:{MIG}'],
                         cwd=ROOT, capture_output=True, text=True)
    assert old.returncode != 0, '基线里竟已存在 0062 迁移，验牙失效'
