# -*- coding: utf-8 -*-
"""v7.50 竞技结算与赛季归档回归门

锁两类语义：
1. `award_timed_competition` 幂等——一场一人只入账一次。旧实现抢的是模型里已不存在的
   `competition.points_settled` 列（PG 主库 competition 实测 33 列无此列），调用即抛错并被
   兜底扫描的 except 吞掉，限时赛积分结算在两个库上都是静默死的。
2. 运行时代码的裸 SQL 不得拿整数 0/1 比较/赋值布尔列：PG 的 BOOLEAN 无隐式整型转换，
   `WHERE archived = 0` 报「操作符不存在: boolean = integer」；SQLite 把 Boolean 存成
   INTEGER 会静默通过，所以这类缺陷在测试库里永远测不出来，只能用静态门兜住。
"""
import ast
import pathlib
import re
from datetime import timedelta

import pytest

from database import db
from database.models import User
from utils.timeutil import utcnow, season_of


@pytest.fixture()
def teacher(app):
    t = User(username='v750_teacher', role='teacher')
    t.set_password('x')
    db.session.add(t)
    db.session.commit()
    return t


def make_ended_competition(teacher, n_players=2):
    """建一场已结束、总分 100、n 人完赛的限时赛，返回 (comp, [user_id 按名次])"""
    from competition.models import Competition, CompetitionParticipant, ParticipantStatusEnum

    comp = Competition(title='v750_限时赛', status='published',
                       start_time=utcnow() - timedelta(hours=3),
                       end_time=utcnow() - timedelta(hours=1),
                       duration=30, total_score=100, draw_count=0,
                       creator_id=teacher.id)
    db.session.add(comp)
    db.session.commit()

    uids = []
    for i in range(n_players):
        u = User(username=f'v750_p{i}', role='student')
        u.set_password('x')
        db.session.add(u)
        db.session.commit()
        # 第 1 名满分（含满分加成），其余递减；均 FINISHED
        db.session.add(CompetitionParticipant(
            competition_id=comp.id, user_id=u.id, status=ParticipantStatusEnum.FINISHED,
            score=float(100 - i * 40), used_time=100 + i * 100,
            started_at=utcnow() - timedelta(hours=2),
            finished_at=utcnow() - timedelta(hours=2)))
        db.session.commit()
        uids.append(u.id)
    return comp, uids


def _profile(uid, comp):
    from competition.models import UserPointsProfile
    return UserPointsProfile.query.filter_by(user_id=uid, season=season_of(comp.end_time)).first()


class TestAwardTimedCompetition:
    def test_first_settle_credits_each_player_once(self, teacher):
        from competition.gamification import award_timed_competition
        from ledger.models import LedgerTxn

        comp, uids = make_ended_competition(teacher)
        results = award_timed_competition(comp)
        assert results and set(results) == set(uids)
        for uid in uids:
            rows = LedgerTxn.query.filter_by(idempotency_key=f'comp-settle:{comp.id}:{uid}').all()
            assert len(rows) == 1
            assert rows[0].kind == 'settle' and rows[0].delta > 0
            assert _profile(uid, comp).points == rows[0].delta

    def test_second_settle_is_noop(self, teacher):
        """重复结算不重复发分、不重复计完赛次数（旧 CAS 语义由逐人幂等键接替）"""
        from competition.gamification import award_timed_competition
        from ledger.models import LedgerTxn

        comp, uids = make_ended_competition(teacher)
        award_timed_competition(comp)
        snap = {u: (_profile(u, comp).points, _profile(u, comp).timed_finished) for u in uids}
        txn_total = LedgerTxn.query.filter_by(ref_type='competition', ref_id=comp.id).count()

        assert award_timed_competition(comp) is None, '全员已结算应返回 None'
        for u in uids:
            p = _profile(u, comp)
            assert (p.points, p.timed_finished) == snap[u]
        assert LedgerTxn.query.filter_by(ref_type='competition', ref_id=comp.id).count() == txn_total

    def test_partial_failure_resumes_without_double_credit(self, teacher):
        """上一轮中途崩在半路：已入账者不再拿分，未入账者补得上"""
        from competition import gamification as gm
        from ledger.models import LedgerTxn

        comp, uids = make_ended_competition(teacher)
        key = f'comp-settle:{comp.id}:{uids[0]}'
        db.session.add(LedgerTxn(user_id=uids[0], currency='points', scope=season_of(comp.end_time),
                                 delta=5, balance_after=5, kind='settle',
                                 ref_type='competition', ref_id=comp.id, idempotency_key=key))
        db.session.commit()

        results = gm.award_timed_competition(comp)
        assert set(results) == {uids[1]}, '已入账者应被跳过、未入账者应补结算'
        assert LedgerTxn.query.filter_by(idempotency_key=key).count() == 1

    def test_settle_pending_scan_skips_fully_settled(self, teacher):
        """兜底扫描：首轮结算全员，二轮在 SQL 侧就跳过该场，不重复入账"""
        from competition import gamification as gm
        from ledger.models import LedgerTxn

        comp, uids = make_ended_competition(teacher)
        gm.settle_pending_competitions()
        assert LedgerTxn.query.filter_by(ref_type='competition', ref_id=comp.id).count() == len(uids)

        calls = []
        origin = gm.award_timed_competition
        gm.award_timed_competition = lambda c: (calls.append(c.id), origin(c))[1]
        try:
            gm.settle_pending_competitions()
        finally:
            gm.award_timed_competition = origin
        assert comp.id not in calls, '全员已入账的场次应在 SQL 侧就跳过'
        assert LedgerTxn.query.filter_by(ref_type='competition', ref_id=comp.id).count() == len(uids)


class TestSeasonArchiveSqlDialectSafe:
    def test_archive_season_sets_flag(self, teacher):
        """归档功能仍要真的能归档（改 ORM 写法后 SQLite 侧行为不变）"""
        from competition.models import SeasonMeta, UserPointsProfile
        from competition.season import archive_season

        season = '2099-01'
        db.session.add(SeasonMeta(season=season))
        u = User(username='v750_ssn', role='student')
        u.set_password('x')
        db.session.add(u)
        db.session.commit()
        db.session.add(UserPointsProfile(user_id=u.id, season=season, points=120,
                                         last_played_at=utcnow()))
        db.session.commit()

        assert archive_season(season) is True
        meta = SeasonMeta.query.filter_by(season=season).first()
        assert meta.archived is True and meta.archived_at is not None
        assert archive_season(season) is False, '二次抢锁应失败'

    def test_archive_write_reaches_mirror_capture(self, teacher):
        """归档那次写必须落进 after_flush 的 dirty 集，否则实时镜像永不同步它。

        这条是真机踩出来的：旧裸 SQL 写法在 PG 上抛错（链断），换成 Query.update()
        后 PG 写对了但镜像侧照旧旧值——批量 UPDATE 不进 session.dirty，
        utils/sqlite_mirror._capture 根本看不见它。只有改对象属性才进捕获层。
        """
        from sqlalchemy import event
        from sqlalchemy.orm import Session as ORMSession
        from competition.models import SeasonMeta
        from competition.season import archive_season

        season = '2099-03'
        db.session.add(SeasonMeta(season=season))
        db.session.commit()

        seen = []
        info = []

        def _spy(session, flush_context):
            same = session is db.session
            hits = [o for o in list(session.new) + list(session.dirty) + list(session.deleted)
                    if type(o).__name__ == 'SeasonMeta']
            info.append((same, len(session.new), len(session.dirty), len(session.deleted),
                         [o.season for o in hits]))
            for obj in list(session.new) + list(session.dirty):
                if type(obj).__name__ == 'SeasonMeta' and obj.season == season:
                    seen.append(obj)

        event.listen(ORMSession, 'after_flush', _spy)
        try:
            assert archive_season(season) is True
        finally:
            event.remove(ORMSession, 'after_flush', _spy)
        assert seen, ('归档写没进 after_flush 的 new/dirty 集 → 实时镜像捕获不到，'
                      f'本次 flush 实况(session相同/new/dirty/deleted/SeasonMeta命中)：{info}')


# ─────────────── 裸 SQL 布尔列整数字面量静态门 ───────────────

_PATTERNS = [
    re.compile(r'\b([a-z_]\w*)\s*(?:=|<>)\s*[01]\b'),
    re.compile(r'\b([a-z_]\w*)\s+[Ii][Ss]\s+[01]\b'),
    re.compile(r"\b([a-z_]\w*)\s*=\s*'[01]'"),
]
_SQL_HINT = re.compile(r'\b(SELECT|UPDATE|INSERT|DELETE|WHERE|SET)\b', re.I)
_SKIP_DIRS = {'node_modules', 'migrations', 'tools', '__pycache__', 'tests', '.venv'}


def _boolean_columns():
    """布尔列名取自 ORM 元数据（模型新增布尔列自动纳入，不抄清单）"""
    import bounty.models    # noqa: F401
    import competition.models   # noqa: F401
    import dsci.models      # noqa: F401
    import homework.models  # noqa: F401
    import ledger.models    # noqa: F401

    cols = set()
    for _name, table in db.Model.metadata.tables.items():
        for col in table.columns:
            if isinstance(col.type, db.Boolean):
                cols.add(col.name)
    return cols


def test_no_raw_sql_boolean_int_literal():
    """运行时代码里不允许 `布尔列 = 0/1` 这种 SQLite-only 写法（PG 直接抛错）"""
    bool_cols = _boolean_columns()
    assert bool_cols, 'ORM 元数据未注册，断言无意义'
    root = pathlib.Path(__file__).resolve().parents[1]
    hits = []
    for py in root.rglob('*.py'):
        if _SKIP_DIRS & set(py.parts):
            continue
        try:
            tree = ast.parse(py.read_text(encoding='utf-8', errors='ignore'))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            sql = node.value
            if not _SQL_HINT.search(sql):
                continue
            for pat in _PATTERNS:
                for m in pat.finditer(sql):
                    if m.group(1) in bool_cols:
                        hits.append(f'{py.name}:{node.lineno}: {m.group(0)}')
    assert not hits, (
        '裸 SQL 用整数 0/1 比较布尔列，PostgreSQL 会抛「操作符不存在: boolean = integer」，'
        '应改走 ORM 条件更新（参考 competition/season.py v7.50）：\n' + '\n'.join(sorted(set(hits)))
    )


# ─────────────── 业务包内绕过 ORM 的写：存量清单固定门 ───────────────

# 镜像捕获层挂在 after_flush 上，session.execute(db.text('UPDATE ...')) 不会触发它，
# 这类行最多滞后到下一个对账周期才进镜像。本清单是**存量**，逐处都有保留理由：
#   bounty/routes.py 三处是「原子占坑」——把名额扣减/状态跃迁与边界校验合进单条
#   UPDATE，在写锁上串行化防并发超发赏金，改 ORM 先读后写会打开竞态窗口；
#   homework/services.py 两处是提醒去重 CAS，同一职责已由对账兼得。
# 口径：新增此类写法必须在本清单说明保留理由，否则当场红 ——目的是把「业务代码
# 里裸写 0 处」这句曾经不成立的话，换成一份可核对的真实清单（v7.50 实扫）。
_BYPASS_ORM_WRITES = {
    'bounty/routes.py',
    'homework/services.py',
}
_BIZ_PACKAGES = ('api', 'bounty', 'competition', 'dsci', 'homework', 'ledger', 'oj')
# 不扇 utils/：sqlite_mirror、offline_patch、backup 这类模块本身就在写镜像/对账库，
# 「绕过 ORM 就进不了镜像」对它不成立；把它们拖进本门只会得到一堆假阳。
_RAW_WRITE = re.compile(r'^\s*(?:UPDATE|DELETE|INSERT)\b', re.I)


def _literal_text(node):
    """取字符串/拼接/f-string 里的字面文本（实际代码写成跨行相邻拼接，必须拼回来）"""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else ''
    if isinstance(node, ast.JoinedStr):
        return ''.join(_literal_text(v) for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _literal_text(node.left) + _literal_text(node.right)
    return ''


def _is_text_call(node):
    """识别 text(...) / db.text(...) 调用"""
    if not isinstance(node, ast.Call):
        return False
    fn = node.func
    if isinstance(fn, ast.Attribute) and fn.attr == 'text':
        return True
    return isinstance(fn, ast.Name) and fn.id == 'text'


def test_bypass_orm_writes_are_inventory_bounded():
    """业务包内绕过 ORM 的写只许在存量清单里，新增一处即失败"""
    root = pathlib.Path(__file__).resolve().parents[1]
    found = set()
    for pkg in _BIZ_PACKAGES:
        for py in sorted((root / pkg).rglob('*.py')):
            if '__pycache__' in py.parts:
                continue
            try:
                tree = ast.parse(py.read_text(encoding='utf-8', errors='ignore'))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not _is_text_call(node) or not node.args:
                    continue
                if _RAW_WRITE.match(_literal_text(node.args[0])):
                    found.add(str(py.relative_to(root).as_posix()))
    assert found == _BYPASS_ORM_WRITES, (
        f'绕过 ORM 的写发生变动：实扫 {sorted(found)}，登记清单 {sorted(_BYPASS_ORM_WRITES)}；'
        '新增位置需说明为何不能走 ORM（镜像 after_flush 捕获不到它，最多滞后一个对账周期）'
    )
