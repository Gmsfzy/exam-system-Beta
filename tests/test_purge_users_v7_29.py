# -*- coding: utf-8 -*-
"""v7.29.1：`scripts/purge_users.py` 的约束判定与归属分派（离线，内存 SQLite）。

为什么能离线测：脚本里只有四条查询绑死 PG 目录表（`_user_fk_columns` /
`_user_extension_tables` / `_unique_keys_for` / `_composite_user_fks` 都读
`pg_constraint`），其余逻辑——扩展表随行清除、普通表改归属、唯一键撞车预检、
删号前的最后一道闸——全是 SQLAlchemy ORM 层，与方言无关。

因此本文件只把那四条「取约束形状」的查询换成 `sqlalchemy.inspect()` 从内存库现查
的等价版，让被测函数跑在**真实模型、真实约束**上，而不是喂硬编码清单。这样：
- 「账号扩展表」的判定规则由脚本自己的 `_is_extension_table()` 执行，测试不另写一份；
- 真库形状若变（比如给 `ai_quota` 加了自增主键），第 2 条用例会红，逼着人回去看
  脚本的并转语义是否还成立——这正是本轮线上崩过一次的地方。

不测的部分：`main()` 里的 `--apply` 真提交与镜像行数核对（要连 PG），本文件只钉
「SQLite 档必须拒跑」这一道闸。
"""
import datetime
import importlib.util
import os

import pytest
import sqlalchemy as sa

from database import db

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_script():
    """scripts/ 不是包（无 __init__.py），按文件路径装载成独立模块名。"""
    spec = importlib.util.spec_from_file_location(
        'purge_users_under_test', os.path.join(_ROOT, 'scripts', 'purge_users.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pu = _load_script()


# ─────────────── PG 目录查询的 SQLite 反射等价版 ───────────────

def _fk_shape():
    """所有「单列 FK → user.id」，返回 [(表, 列, ON DELETE 规则)]，与脚本同口径。"""
    insp = sa.inspect(db.engine)
    out = []
    for t in insp.get_table_names():
        for fk in insp.get_foreign_keys(t):
            if fk['referred_table'] == 'user' and len(fk['constrained_columns']) == 1:
                rule = (fk.get('options') or {}).get('ondelete') or 'NO ACTION'
                out.append((t, fk['constrained_columns'][0], rule))
    return sorted(out)


def _pk_cols(tbl):
    return list((sa.inspect(db.engine).get_pk_constraint(tbl) or {}).get(
        'constrained_columns') or [])


def _ext_shape():
    """扩展表集合：形状来自反射，判定用脚本自己的 `_is_extension_table()`。"""
    return {(t, c) for t, c, _rule in _fk_shape()
            if pu._is_extension_table(_pk_cols(t), c)}


def _uq_shape(tbl, col):
    """归属列参与的唯一/PK 列集合（含复合），替代 `pg_constraint` 那条查询。"""
    insp = sa.inspect(db.engine)
    groups = [_pk_cols(tbl)] + [list(u['column_names'])
                                for u in insp.get_unique_constraints(tbl)]
    return [g for g in groups if g and col in g]


@pytest.fixture()
def ctx(app, user_factory, monkeypatch):
    """一个保留号 + 两个待删号，四条形状查询已换成反射版。"""
    monkeypatch.setattr(pu, '_user_fk_columns', _fk_shape)
    monkeypatch.setattr(pu, '_user_extension_tables', _ext_shape)
    monkeypatch.setattr(pu, '_unique_keys_for', _uq_shape)
    monkeypatch.setattr(pu, '_composite_user_fks', lambda: [])
    keep = user_factory('keep_nfpz', 'teacher')
    doom_a = user_factory('smoke_a')
    doom_b = user_factory('smoke_b')
    db.session.commit()
    return {'target': keep.id, 'a': doom_a.id, 'b': doom_b.id}


def _quota(uid):
    from database.models import AiQuota
    q = AiQuota(user_id=uid, daily_limit=30, used_today=1,
                reset_date=datetime.date(2026, 11, 23))
    db.session.add(q)
    return q


def _note(uid, title):
    from database.models import StudyNote
    n = StudyNote(user_id=uid, title=title, content='正文')
    db.session.add(n)
    return n


def _enroll(uid, path_id):
    from database.models import UserPathEnrollment
    e = UserPathEnrollment(user_id=uid, path_id=path_id)
    db.session.add(e)
    return e


# ─────────────── 判定规则本身 ───────────────

@pytest.mark.parametrize('pk_cols,col,want', [
    (['user_id'], 'user_id', True),        # 主键就是那列 FK：账号扩展表
    (['id'], 'user_id', False),            # 常规业务表：一账号多行，可并转
    (['user_id', 'path_id'], 'user_id', False),   # 复合主键不是扩展表
    ([], 'user_id', False),                # 无主键（中间表）
    (None, 'user_id', False),              # 取不到主键，宁可判 False 也不误删
])
def test_is_extension_table_predicate(pk_cols, col, want):
    assert pu._is_extension_table(pk_cols, col) is want


def test_extension_tables_are_exactly_quota_and_rating(app):
    """钉住真库形状：全库只有这两张表「主键即单列 user 外键」。

    新增同形状的表会让本用例变红——那时必须回去看 purge 的语义：它是该随行删除，
    还是该给业务合并规则，不能让它默默走进「改归属然后撞主键」的老路。
    """
    assert _ext_shape() == {('ai_quota', 'user_id'), ('arena_rating', 'user_id')}


def test_enroll_unique_key_is_reflected(app):
    """`_enroll_uc(user_id, path_id)` 必须被反射到，否则撞车预检形同没跑。"""
    assert _uq_shape('user_path_enrollment', 'user_id') == [['user_id', 'path_id']]


def test_in_list_is_int_only_and_comma_joined():
    # 拼进 SQL 字面量前先 int()，字符串 id 也得归一
    assert pu._in_list(['4', 5, 6]) == '4, 5, 6'


def test_model_by_table_covers_models(app):
    from database.models import AiQuota, StudyNote
    models = pu._model_by_table()
    assert models['ai_quota'] is AiQuota
    assert models['study_note'] is StudyNote


# ─────────────── 撞车预检：两类冲突都要查出来 ───────────────

def test_conflict_between_two_doomed_rows(ctx):
    """本轮线上真实崩过的形状：两个待删号各一行 quota 并到同一个 target。"""
    from database.models import AiQuota
    _quota(ctx['a'])
    _quota(ctx['b'])
    db.session.commit()

    bad = pu._find_conflicts(AiQuota, 'user_id', ['user_id'],
                             [ctx['a'], ctx['b']], ctx['target'])
    assert len(bad) == 1, f'只该报 doom 互撞一条，实得 {bad}'
    assert '同为待删账号' in bad[0]['against']


def test_conflict_against_row_owned_by_target(ctx):
    from database.models import AiQuota
    _quota(ctx['target'])       # 保留号自己已经有一行
    _quota(ctx['a'])
    db.session.commit()

    bad = pu._find_conflicts(AiQuota, 'user_id', ['user_id'],
                             [ctx['a']], ctx['target'])
    assert len(bad) == 1
    assert '非待删账号' in bad[0]['against']


def test_no_false_positive_on_distinct_composite_key(ctx):
    # 两个待删号报的是不同的 path，并到同一人后 (user_id, path_id) 仍不重名
    # （SQLite 默认不强制外键，本例只考唯一键签名，不依赖 path 真存在）
    from database.models import UserPathEnrollment
    _enroll(ctx['a'], 7)
    _enroll(ctx['b'], 8)
    db.session.commit()

    bad = pu._find_conflicts(UserPathEnrollment, 'user_id',
                             ['user_id', 'path_id'],
                             [ctx['a'], ctx['b']], ctx['target'])
    assert bad == []


def test_conflict_on_same_composite_key(ctx):
    from database.models import UserPathEnrollment
    _enroll(ctx['a'], 7)
    _enroll(ctx['b'], 7)        # 同一个 path，并转后会撞 _enroll_uc
    db.session.commit()

    bad = pu._find_conflicts(UserPathEnrollment, 'user_id',
                             ['user_id', 'path_id'],
                             [ctx['a'], ctx['b']], ctx['target'])
    assert len(bad) == 1
    assert bad[0]['keys'] == {'path_id': 7}


# ─────────────── 归属分派：扩展表删、普通表迁 ───────────────

def test_migrate_deletes_extension_rows_instead_of_reowning(ctx):
    """quota 不能并转，只能随行删除；且必须逐对象走 ORM，不能是旁路 SQL。

    为什么拿 SQL 语句而不是 `session.deleted` 做证：后者会被循环里后续 SELECT
    触发的 autoflush 当场清空（先断言一次就为了这个假过），而「有没有
    经过 ORM」真正的判据是引擎发出的语句形状——逐行参数化 DELETE 才能进
    after_flush 被镜像看到，bulk `IN (...)` 或“根本没 DELETE（靠 DB 层级联）”都会漏镜像。
    """
    from database.models import AiQuota
    _quota(ctx['a'])
    _quota(ctx['b'])
    db.session.commit()

    stmts = []

    def _record(conn, cursor, statement, params, context, executemany):
        stmts.append((statement, params, executemany))

    sa.event.listen(db.engine, 'before_cursor_execute', _record)
    try:
        touched, dropped = pu.migrate_ownership([ctx['a'], ctx['b']],
                                                ctx['target'], apply_changes=True)
        db.session.flush()
    finally:
        sa.event.remove(db.engine, 'before_cursor_execute', _record)

    assert ('ai_quota', 'user_id', 2) in dropped, dropped
    assert all(t != 'ai_quota' for t, _c, _n in touched), '扩展表不该出现在改归属清单里'

    # 引擎发出的语句形状才是“走没走 ORM”的判据；参数在单条时是 dict、
    # executemany 时是 list，两种形状都要能收（不钉语句条数，只钉删了哪几行）
    ids, bulk = [], False
    for statement, params, _many in stmts:
        if not statement.strip().upper().startswith('DELETE') or 'ai_quota' not in statement:
            continue
        if ' IN (' in statement:
            bulk = True
        for item in (params if isinstance(params, list) else [params]):
            ids.append(item['user_id'] if isinstance(item, dict) else item[0])
    assert not bulk, '不能走 bulk 删除，那样不进 after_flush、镜像会漏'
    assert sorted(ids) == sorted([ctx['a'], ctx['b']]), f'应逐行删这两行，实得 {ids} / {stmts}'
    assert db.session.query(AiQuota).count() == 0


def test_migrate_dry_run_writes_nothing(ctx):
    from database.models import AiQuota
    _quota(ctx['a'])
    _quota(ctx['b'])
    db.session.commit()

    _touched, dropped = pu.migrate_ownership([ctx['a'], ctx['b']],
                                             ctx['target'], apply_changes=False)

    assert ('ai_quota', 'user_id', 2) in dropped   # 预演要把计划报出来
    assert not db.session.deleted                   # 但一行都不能碰
    db.session.flush()
    assert db.session.query(AiQuota).count() == 2


def test_migrate_reowns_ordinary_rows(ctx):
    from database.models import StudyNote
    _note(ctx['a'], '笔记一')
    _note(ctx['b'], '笔记二')
    _quota(ctx['a'])
    db.session.commit()

    touched, dropped = pu.migrate_ownership([ctx['a'], ctx['b']],
                                            ctx['target'], apply_changes=True)
    db.session.flush()

    assert ('study_note', 'user_id', 2) in touched
    assert ('ai_quota', 'user_id', 1) in dropped
    notes = db.session.query(StudyNote).all()
    assert {n.user_id for n in notes} == {ctx['target']}


def test_migrate_aborts_with_detail_on_unresolvable_collision(ctx, monkeypatch):
    """enroll 不是扩展表，撞 `_enroll_uc` 时必须中止报明细，不能机械改归属。"""
    _enroll(ctx['a'], 7)
    _enroll(ctx['b'], 7)
    db.session.commit()

    with pytest.raises(RuntimeError) as e:
        pu.migrate_ownership([ctx['a'], ctx['b']], ctx['target'], apply_changes=False)
    msg = str(e.value)
    # 报错必须能定位到表与参与唯一键的列，否则运维只能对着 115 条外键猜
    assert 'user_path_enrollment' in msg and "['user_id', 'path_id']" in msg, msg
    assert '同为待删账号' in msg, msg
    db.session.rollback()


def test_migrate_aborts_on_composite_user_fk(ctx, monkeypatch):
    monkeypatch.setattr(pu, '_composite_user_fks', lambda: [('odd_table', 2)])
    with pytest.raises(RuntimeError, match='复合外键'):
        pu.migrate_ownership([ctx['a']], ctx['target'], apply_changes=False)


def test_migrate_aborts_when_table_has_no_orm_model(ctx, monkeypatch):
    """有 FK 无模型 → Core 写不进 after_flush，宁可拒跑也不留半成品镜像。"""
    _note(ctx['a'], '笔记')
    db.session.commit()
    models = {k: v for k, v in pu._model_by_table().items() if k != 'study_note'}
    monkeypatch.setattr(pu, '_model_by_table', lambda: models)

    with pytest.raises(RuntimeError, match='取不到 ORM 模型'):
        pu.migrate_ownership([ctx['a']], ctx['target'], apply_changes=False)


# ─────────────── 删号前的最后一道闸 & SQLite 拒跑 ───────────────

def test_assert_no_dependents_gate(ctx):
    doom = [ctx['a'], ctx['b']]
    _note(ctx['a'], '笔记')
    db.session.commit()

    pu.migrate_ownership(doom, ctx['target'], apply_changes=True)
    db.session.commit()
    pu.assert_no_dependents(doom)        # 迁干净了，不该抛

    _note(ctx['a'], '漏网笔记')          # 模拟漏迁一张表
    db.session.commit()
    with pytest.raises(RuntimeError, match='仍有行指向待删账号'):
        pu.assert_no_dependents(doom)


def test_main_refuses_to_run_on_sqlite(ctx, capsys):
    """主库不是 PG 时没有镜像同步这回事，脚本必须退出码 2 拒跑。"""
    assert pu.main(['--users', str(ctx['a']), '--to', str(ctx['target'])]) == 2
    assert '拒跑' in capsys.readouterr().out
