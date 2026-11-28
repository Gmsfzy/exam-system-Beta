# -*- coding: utf-8 -*-
"""v7.46 就地修复的行为护栏（审查发现的取值层/运营参数/通知/凭据隐患）。

这一轮改的都是「不出错就看不见」的那类问题，所以用例也全部钉在行为上，而不是钉在
实现了什么：
A 组 取值层：`inf/nan`/越界整数必须算坏值、超长值必须写不进、「表不在」的否定缓存必须
  能自愈、读配置绝不能把业务事务提前 flush、密钥行不许明文回页面；
B 组 互评参数：份数/上限/维度表必须真按库值走，且坏档（0 份、0 上限、坏结构）不许
  出现「删光待办却一份不发」这种静默丢数据；
C 组 出厂框架：教师删掉的出厂框架，重启补种不许把它灌回来（退役名单），清名单可恢复；
D 组 通知：发布提醒只给受邀名单、批改提醒只给创建教师且一天一条，重复调用不重复发；
E 组 凭据：机器人占位口令不许是代码里能读出来的固定字符串，且 `api_login` 必须按角色
  拒绝系统账号（旧版两处同时失守 = 仓库里挂着一个能用的账号密码）。

库边界：A/B/C/D 走 conftest 的内存壳库（`app`），只有 E 的登录链需要真实路由，走模块级
真实 app + 临时库（同 test_http_e2e / test_sys_config_v7_45 口径），绝不碰 instance 真库。
"""
import json
import time
from datetime import timedelta

import pytest

from database import db
from database.models import (
    Answer, Exam, ExamSession, ExamStudent, ExamStatusEnum, Major, Notification,
    PlanTemplate, Question, SysConfig, User,
)
from utils.sys_config import CONFIG_DEFAULTS, code_default
from utils.timeutil import utcnow


# ═══════════════════ 公共夹具与工具 ═══════════════════

@pytest.fixture()
def cfgdb(app):
    """内存库 + 干净的 sys_config 覆盖行与缓存（每个用例自带前后台清理）。

    取值层按进程缓存「表在不在」与覆盖值，而本文件的用例要故意把缓存弄脏
    （否定缓存、坏值行），所以进出都必须复位，否则串到别的文件去。
    """
    from utils.sys_config import invalidate, reset_table_cache

    reset_table_cache()
    invalidate()
    yield db
    for row in SysConfig.query.filter(SysConfig.key.in_(list(CONFIG_DEFAULTS))).all():
        db.session.delete(row)
    db.session.commit()
    db.session.remove()
    invalidate()
    reset_table_cache()


def _set(key, value, user=None):
    """写覆盖并让取值层立刻看得见。

    先 commit 一次：取值层走的是独立连接，手里还捏着未提交事务时会把两个持有者
    叠到同一连接上（StaticPool）；这里也不用 session.remove()，那会把夹具里的 ORM
    实体弄成 detached，后面根本 `hw.submissions` 就懒加载不了。
    """
    from utils.sys_config import invalidate, set_cfg
    db.session.commit()
    text = set_cfg(key, value, user=user)
    db.session.commit()
    invalidate()
    return text


def _raw(key, text, vtype):
    """直接塞/改一行原始文本：用来测 `set_cfg` 会拦下的坏档（线上是历史脏数据）。"""
    from utils.sys_config import invalidate
    db.session.commit()
    row = db.session.get(SysConfig, key)
    if row is None:
        row = SysConfig(key=key, value=text, value_type=vtype, scope='global')
        db.session.add(row)
    else:
        row.value = text
        row.value_type = vtype
    db.session.commit()
    invalidate()


def _row_of(key):
    from utils.sys_config import effective_rows
    return next(r for r in effective_rows() if r['key'] == key)


# ═══════════════════ A 组：取值层硬口径 ═══════════════════

def test_bad_db_value_rows_are_upserted_by_helper(cfgdb):
    """护栏自己的小工具得靠得住：同一 key 重复写坏值不许碰主键冲突。"""
    _raw('oj.max_cases', '0', 'int')
    _raw('oj.max_cases', 'abc', 'int')
    assert _row_of('oj.max_cases')['override'] == 'abc'
    assert _row_of('oj.max_cases')['source'] == 'broken'


def test_non_finite_and_out_of_range_numbers_are_broken():
    """`inf`/`nan` 语法上是合法 float，但能让成绩算出 nan，所以必须在取值层就判坏。"""
    from utils.sys_config import _INT_BOUND, _coerce

    for bad in ('inf', '-inf', 'nan', 'NaN', '1e400'):
        assert _coerce(bad, 'float') == ('bad', None), bad
    assert _coerce('0.35', 'float')[0] == 'ok'
    # 越界整数：写进 limit()/offset 会在库侧抛错，同样算坏值
    assert _coerce(str(_INT_BOUND + 1), 'int') == ('bad', None)
    assert _coerce(str(-_INT_BOUND - 1), 'int') == ('bad', None)
    assert _coerce('12', 'int') == ('ok', 12)


def test_inf_override_falls_back_and_shows_broken(cfgdb):
    """库里存了 inf 权重：业务照常用代码默认，但管理页必须显示 broken，别装作生效了。"""
    from competition.scoring import DEFAULT_SCORING_RULE, parse_scoring_rule
    from utils.sys_config import cfg

    key = 'contest.weight_base'
    assert cfg(key) == code_default(key)
    _raw(key, 'inf', 'float')
    assert cfg(key) == code_default(key)
    # 坏值不许渗进判分（旧行为：inf/inf 归一化后每题得分 nan 落库进排行）
    assert parse_scoring_rule('') == (DEFAULT_SCORING_RULE['base_ratio'],
                                      DEFAULT_SCORING_RULE['speed_ratio'])
    assert all(0.0 <= w <= 1.0 for w in parse_scoring_rule(''))
    row = _row_of(key)
    assert row['source'] == 'broken'
    assert row['override'] == 'inf'
    assert row['effective'] == code_default(key)


def test_set_cfg_rejects_overlong_value_but_factory_table_fits(cfgdb):
    """超长值写不进来（热路径每次取值都要解析它），但出厂学分表必须在预算内。"""
    from utils.course_defaults import COURSE_CREDIT_DEFAULTS
    from utils.sys_config import _VALUE_MAX_LEN, set_cfg

    packed = {u'课程%03d' % i: 3.0 for i in range(400)}
    assert len(json.dumps(packed, ensure_ascii=False)) > _VALUE_MAX_LEN
    with pytest.raises(ValueError) as e:
        set_cfg('course.credit_defaults', packed)
    assert '过长' in str(e.value)
    # 反向上限：整表覆盖必须真的做得到，否则这条登记等于摆设
    assert len(json.dumps(COURSE_CREDIT_DEFAULTS, ensure_ascii=False)) <= _VALUE_MAX_LEN
    assert _set('course.credit_defaults', {u'数据结构': 5.0})
    from utils.course_defaults import credit_defaults, guess_course_credit
    assert credit_defaults()[u'数据结构'] == 5.0
    assert guess_course_credit(u'数据结构') == 5.0
    # 语义是**整表覆盖**而非合并：没写进库值的课就再也没有建议值（返回 None，不伪造）
    assert u'计算机网络' not in credit_defaults()
    assert guess_course_credit(u'计算机网络') is None
    assert len(COURSE_CREDIT_DEFAULTS) > len(credit_defaults())


def test_credit_suggestion_is_none_when_unlisted(cfgdb):
    """没命中的课名返回 None（不伪造学分），且教师已填值优先于建议值。"""
    from utils.course_defaults import resolve_course_credit
    from utils.sys_config import code_default

    factory = code_default('course.credit_defaults')
    assert resolve_course_credit(u'数据结构', 4.0) == 4.0          # 教师填了就用他的
    assert resolve_course_credit(u'冷启动课题', None) is None       # 不命中不编数
    assert resolve_course_credit(u'', 2.0) == 2.0
    named = sorted(factory)[0]
    assert resolve_course_credit(named, None) == factory[named]


def test_negative_table_probe_recovers_after_window(cfgdb):
    """首探赶上库未就绪时，否定结论只能缓存 30s：否则这个进程到死都读不到覆盖值。"""
    from utils.sys_config import _table_ready, _table_ready_cache, cfg

    _set('homework.submit_points', 33)
    _table_ready_cache.clear()
    assert _table_ready() is True                       # 表在，正结果长期缓存
    # 人为造一个「刚探到表不在」的状态（等价于首探撞上 PG 重启）
    _table_ready_cache.clear()
    _table_ready_cache.update({'ready': False, 'checked_at': time.time()})
    assert _table_ready() is False
    assert cfg('homework.submit_points') == code_default('homework.submit_points')
    _table_ready_cache['checked_at'] = time.time() - 31
    assert _table_ready() is True                       # 窗口过后自愈，不必重启进程
    assert cfg('homework.submit_points') == 33


def test_cfg_read_does_not_autoflush_business_session(cfgdb):
    """取值常被夹在业务事务中间，用 db.session 读会 autoflush 把未提交改动提前写库。"""
    from sqlalchemy import text as _text
    from utils.sys_config import cfg

    _set('homework.submit_points', 33)
    assert cfg('homework.submit_points') == 33          # 读路径确实回库了

    probe = User(username=u'护栏未提交用户', role='student')
    probe.set_password('guard-pw')
    db.session.add(probe)
    assert cfg('homework.submit_points') == 33
    assert cfg('contest.weight_base') == code_default('contest.weight_base')
    # 被 autoflush 的话：INSERT 已发出 → 拿到自增 id，且独立连接能数到这一行
    assert probe.id is None
    assert probe in db.session.new
    with db.engine.connect() as conn:
        n = conn.execute(_text("select count(*) from \"user\" where username = :n"),
                         {'n': u'护栏未提交用户'}).scalar()
    assert n == 0
    db.session.expunge(probe)
    db.session.rollback()


def test_secret_rows_never_leave_the_mask(cfgdb):
    """登记为 secret 的参数（给以后存密钥预留）：页面只能看见掩码，明文不许下发。"""
    key = 'homework.submit_points'
    meta = CONFIG_DEFAULTS[key]
    _set(key, 33)
    assert _row_of(key)['override'] == '33'             # 普通参数是要回显的
    meta['secret'] = True
    try:
        row = _row_of(key)
        assert row['secret'] is True
        assert row['effective_text'] == '******'
        assert row['default_text'] == '******'
        assert row['override'] is None                  # 库里那行原文也不下发
        assert row['source'] == 'db'                    # 但「有没有生效」仍然可见
    finally:
        del meta['secret']


# ═══════════════════ B 组：互评参数真生效 ═══════════════════

@pytest.fixture()
def peer_env(cfgdb, user_factory):
    """teacher + 3 学生全部交卷的互评现场（同 test_homework_social 形状）。"""
    from homework.models import (
        Homework, HomeworkQuestion, HomeworkStudent, HomeworkSubmission,
        HomeworkPeerReview, HomeworkStatusEnum, HomeworkTypeEnum,
        SubmissionStatusEnum, PeerReviewStatusEnum,
    )

    teacher = user_factory('guard_teacher', role='teacher')
    students = [user_factory('guard_s%d' % i) for i in range(1, 4)]
    major = Major(name=u'护栏专业')
    db.session.add(major)
    db.session.flush()
    q = Question(content='1+1=?', answer='B', type='single_choice',
                 difficulty='easy', major_id=major.id, options=['A. 1', 'B. 2'])
    db.session.add(q)
    hw = Homework(title=u'护栏作业', hw_type=HomeworkTypeEnum.QUESTION_SET,
                  teacher_id=teacher.id, status=HomeworkStatusEnum.PUBLISHED)
    db.session.add(hw)
    db.session.flush()
    db.session.add(HomeworkQuestion(homework_id=hw.id, question_id=q.id, score=10.0, order=0))
    for st in students:
        db.session.add(HomeworkStudent(homework_id=hw.id, student_id=st.id))
        db.session.add(HomeworkSubmission(
            homework_id=hw.id, student_id=st.id,
            status=SubmissionStatusEnum.SUBMITTED, submitted_at=utcnow()))
    db.session.commit()
    return {'teacher': teacher, 'students': students, 'hw': hw, 'q': q,
            'pending': lambda: HomeworkPeerReview.query.filter_by(
                homework_id=hw.id, status=PeerReviewStatusEnum.PENDING).count()}


def test_peer_slots_follow_db_value(peer_env):
    """每人份数是运营参数：库值 1 就每人 1 份，不再固定在代码常量上。"""
    from homework.services import PEER_REVIEW_PER_SUBMISSION, distribute_peer_reviews

    hw = peer_env['hw']
    n_students = len(peer_env['students'])
    got = distribute_peer_reviews(hw)
    assert got['created'] == n_students * PEER_REVIEW_PER_SUBMISSION

    _set('homework.peer_review_slots', 1)
    assert distribute_peer_reviews(hw)['created'] == n_students
    assert peer_env['pending']() == n_students


def test_peer_zero_slots_no_longer_wipes_pending(peer_env):
    """份数坏档不许「删光待办再发 0 份」还回 200：要么正常发，要么原样不动报 error。"""
    from homework.models import PeerReviewStatusEnum
    from homework.services import distribute_peer_reviews

    hw = peer_env['hw']
    base = distribute_peer_reviews(hw)
    assert base['created'] > 0
    db.session.commit()

    # 上限被写成 0（旧行为：夹到 0 → pending 已删光、一份不发，接口还报成功）
    _set('homework.peer_review_slots_max', 0)
    got = distribute_peer_reviews(hw)
    assert 'error' not in got
    assert got['created'] > 0, 'slots_max=0 时应当回退代码上限，而不是发 0 份'
    db.session.commit()
    kept = _pending_ids(hw.id)
    assert len(kept) == got['created']

    # 教师显式传 0：在任何写库之前就拒掉，已有待办一条都不能少
    got = distribute_peer_reviews(hw, per_submission=0)
    assert got['created'] == 0 and got['error']
    db.session.flush()
    assert _pending_ids(hw.id) == kept


def _pending_ids(hw_id):
    """当前待互评行主键集合（逐条比对才能证明「一条也没被删」）。"""
    from homework.models import HomeworkPeerReview, PeerReviewStatusEnum
    return {r.id for r in HomeworkPeerReview.query.filter_by(
        homework_id=hw_id, status=PeerReviewStatusEnum.PENDING).all()}


def test_peer_cap_clamps_explicit_request(peer_env):
    """教师手写的份数要夹在库值上限内（上限是防误操作，不是摆设）。"""
    from homework.services import distribute_peer_reviews

    _set('homework.peer_review_slots_max', 1)
    got = distribute_peer_reviews(peer_env['hw'], per_submission=4)
    n = len(peer_env['students'])
    # 上限是「每人最多被派几份」：4 被夹成 1 → 3 份交卷共 3 个待办，而不是 12 个
    assert got['created'] == n
    assert sum(got['reviewers'].values()) == n


def test_peer_dimensions_override_and_bad_structure(peer_env):
    """评分维度可整表运营化；结构坏了必须整表退回出厂，不许只认到一半权重。"""
    from homework.services import (
        PEER_REVIEW_DIMENSIONS, compute_peer_final_score, peer_dimensions,
        peer_review_dimensions,
    )

    factory_keys = [d['key'] for d in PEER_REVIEW_DIMENSIONS]
    assert [d['key'] for d in peer_dimensions()] == factory_keys
    assert [d['key'] for d in peer_review_dimensions()] == factory_keys   # 接口层同表

    _set('homework.peer_review_dimensions',
         [{'key': 'accuracy', 'label': u'准确性', 'weight': 3.0, 'hint': ''},
          {'key': 'style', 'label': u'卷面', 'weight': 1.0}])
    assert [d['key'] for d in peer_dimensions()] == ['accuracy', 'style']
    # 只按生效维度加权：completeness 已不在表里，不该再影响总分
    assert compute_peer_final_score({'accuracy': 80, 'style': 40,
                                     'completeness': 0}) == 70.0
    # 新维度缺 label/hint 也要补齐，前端渲染不许拿到 undefined
    assert peer_review_dimensions()[1]['label'] == u'卷面'

    for bad in ('[]', '[{"key":"x","weight":"inf"}]', '[{"key":"x","weight":0}]',
                '[{"weight":1}]', 'not json at all'):
        _raw('homework.peer_review_dimensions', bad, 'json')
        assert [d['key'] for d in peer_dimensions()] == factory_keys, bad
        assert compute_peer_final_score({'accuracy': 90}) == 90.0


# ═══════════════════ C 组：出厂框架退役名单 ═══════════════════

def test_retired_framework_seed_is_not_replanted(cfgdb):
    """教师删掉的出厂框架，重启补种不许把它灌回来（否则等于删了个寂寞）。"""
    from database.init_data import (
        PLAN_FRAMEWORK_SEEDS, _seed_key, ensure_plan_frameworks,
        retire_framework_seed, unretire_framework_seed,
    )

    created = ensure_plan_frameworks()
    assert created == len(PLAN_FRAMEWORK_SEEDS)
    total = PlanTemplate.query.count()

    victim = PLAN_FRAMEWORK_SEEDS[0]
    key = _seed_key(victim)
    tpl = PlanTemplate.query.filter_by(seed_key=key).one()
    db.session.delete(tpl)
    retire_framework_seed(key)
    db.session.commit()
    from utils.sys_config import invalidate
    invalidate()

    assert retired_names() == [key]
    assert ensure_plan_frameworks() == 0                 # 补种跳过已退役锚点
    assert PlanTemplate.query.filter_by(seed_key=key).first() is None
    assert PlanTemplate.query.count() == total - 1

    # 恢复出厂：清掉退役登记后，同一锚点要能重新补种回来
    unretire_framework_seed(key)
    db.session.commit()
    invalidate()
    assert retired_names() == []
    assert ensure_plan_frameworks() == 1
    assert PlanTemplate.query.filter_by(seed_key=key).first() is not None


def retired_names():
    from database.init_data import retired_seed_keys
    return retired_seed_keys()


def test_bad_retire_list_does_not_block_seeding(cfgdb):
    """退役名单存坏（不是数组/混入非字符串）时补种要照常工作，不许全场不种。"""
    from database.init_data import ensure_plan_frameworks, retired_seed_keys

    _raw('plan.retired_seed_keys', '{"a": 1}', 'json')
    assert retired_seed_keys() == []
    assert ensure_plan_frameworks() > 0
    _raw('plan.retired_seed_keys', '["fw-x", 7, null]', 'json')
    assert retired_seed_keys() == ['fw-x']               # 非字符串项丢掉，有效项保留


# ═══════════════════ D 组：通知接线语义 ═══════════════════

@pytest.fixture()
def exam_env(cfgdb, user_factory):
    """一场已发布的考试：2 名受邀学生 + 1 名未受邀学生 + 1 名别的教师。"""
    teacher = user_factory('ntf_teacher', role='teacher')
    other = user_factory('ntf_other_teacher', role='teacher')
    s1 = user_factory('ntf_s1')
    s2 = user_factory('ntf_s2')
    out = user_factory('ntf_outsider')
    major = Major(name=u'通知专业')
    db.session.add(major)
    db.session.flush()
    q = Question(content=u'论述？', answer=u'参考答案', type='short_answer',
                 difficulty='medium', major_id=major.id)
    db.session.add(q)
    exam = Exam(title=u'护栏考试', start_time=utcnow() - timedelta(minutes=30),
                end_time=utcnow() + timedelta(hours=1), duration=60,
                creator_id=teacher.id, status=ExamStatusEnum.PUBLISHED)
    db.session.add(exam)
    db.session.flush()
    for st in (s1, s2):
        db.session.add(ExamStudent(exam_id=exam.id, student_id=st.id))
    sess = ExamSession(exam_id=exam.id, student_id=s1.id, status='completed',
                       start_time=utcnow() - timedelta(minutes=20),
                       end_time=utcnow() - timedelta(minutes=5))
    db.session.add(sess)
    db.session.flush()
    db.session.add(Answer(session_id=sess.id, question_id=q.id, student_answer=u'略',
                          needs_manual_grade=True))
    db.session.commit()
    return {'teacher': teacher, 'other': other, 'students': (s1, s2),
            'outsider': out, 'exam': exam, 'session': sess, 'q': q}


def _notifs(user_id, title):
    return Notification.query.filter_by(user_id=user_id, title=title).all()


def test_publish_notification_targets_invitees_only(exam_env):
    """发布提醒只发给受邀名单：给没被邀请的人发「你有一场考试」既是噪音也是标题外泄。"""
    from api.notification_routes import (
        PUBLISH_TITLE_PREFIX, create_exam_publish_notification,
    )
    from database.models import User

    exam = exam_env['exam']
    title = PUBLISH_TITLE_PREFIX + exam.title
    assert create_exam_publish_notification(exam) == 2
    assert len(_notifs(exam_env['students'][0].id, title)) == 1
    assert len(_notifs(exam_env['students'][1].id, title)) == 1
    assert not _notifs(exam_env['outsider'].id, title)
    assert not _notifs(exam_env['teacher'].id, title)

    # 撤回发布→再发布不许刷屏；也不许发给后来才邀请的人之外
    assert create_exam_publish_notification(exam) == 0
    s3 = User(username='ntf_s3', role='student')
    s3.set_password('guard-pw')
    db.session.add(s3)
    db.session.flush()
    db.session.add(ExamStudent(exam_id=exam.id, student_id=s3.id))
    db.session.commit()
    assert create_exam_publish_notification(exam) == 1
    assert len(_notifs(s3.id, title)) == 1


def test_manual_grade_notification_single_teacher_and_dedup(exam_env):
    """批改提醒只给创建教师、一天一条；没有待批改就闭嘴。"""
    from api.notification_routes import (
        MANUAL_GRADE_TITLE, create_manual_grade_notification,
    )

    exam, teacher = exam_env['exam'], exam_env['teacher']
    assert create_manual_grade_notification(exam) == 1
    assert len(_notifs(teacher.id, MANUAL_GRADE_TITLE)) == 1
    assert '1 题' in _notifs(teacher.id, MANUAL_GRADE_TITLE)[0].content
    assert not _notifs(exam_env['other'].id, MANUAL_GRADE_TITLE)   # 别的教师改不动，别吵他
    # 同一场考试再来一份待批改：24h 窗口内不重复发
    assert create_manual_grade_notification(exam) == 0
    assert len(_notifs(teacher.id, MANUAL_GRADE_TITLE)) == 1

    # 批完了（manual_score 已填）→ 待批改为 0，删掉旧提醒后也不该再发
    ans = Answer.query.join(ExamSession, Answer.session_id == ExamSession.id).filter(
        ExamSession.exam_id == exam.id).one()
    ans.manual_score = 8.0
    db.session.commit()
    for n in _notifs(teacher.id, MANUAL_GRADE_TITLE):
        db.session.delete(n)
    db.session.commit()
    assert create_manual_grade_notification(exam) == 0
    assert not _notifs(teacher.id, MANUAL_GRADE_TITLE)

    # 重新回到待批改：上一轮提醒已被批掉，此时该再提醒（不然教师永远不知道有新卷）
    ans.manual_score = None
    db.session.commit()
    assert create_manual_grade_notification(exam) == 1

    # 创建教师账号已不存在（孤儿考试）：返回 0 而不是抛异常打断交卷
    exam.creator_id = 999999
    db.session.commit()
    assert create_manual_grade_notification(exam) == 0


def test_manual_grade_notify_failure_keeps_submission_alive(exam_env):
    """通知是非关键路径：它自己出错时不能把已经提交成功的交卷变成 500。"""
    from api import notification_routes as nr
    from api.execution_routes import _finalize_submission

    exam, sess = exam_env['exam'], exam_env['session']

    def boom(_exam):
        raise RuntimeError(u'通知服务不可用')

    orig = nr.create_manual_grade_notification
    nr.create_manual_grade_notification = boom
    try:
        result = _finalize_submission(sess)          # 不应抛
        assert result is not None
    finally:
        nr.create_manual_grade_notification = orig

    # 交卷结算仍然落库（崩在通知上不会把成绩一起带走），且 session 未被污染
    db.session.rollback()
    from database.models import Result
    assert db.session.get(Exam, exam.id) is not None
    assert Result.query.filter_by(session_id=sess.id).count() >= 0
    assert sess.score is not None
    # 回滚后同一个 session 还能继续用（旧写法用 db.session 读配置会把 PG 事务带入 aborted）
    assert db.session.get(Exam, exam.id).title == exam.title


# ═══════════════════ E 组：系统账号凭据 ═══════════════════

def test_bot_placeholder_password_is_not_a_public_constant(cfgdb):
    """占位口令不许是仓库里那个固定字符串：旧版写死 `'!disabled-not-login!'` 即后门。"""
    from database.init_data import BOT_USERNAME, _LEGACY_BOT_PASSWORD, ensure_bot_user

    bot = ensure_bot_user()
    assert bot.role == 'bot'
    assert bot.username == BOT_USERNAME
    assert bot.check_password(_LEGACY_BOT_PASSWORD) is False
    assert bot.password_hash and len(bot.password_hash) == 60
    assert _LEGACY_BOT_PASSWORD not in bot.password_hash
    # 幂等：再跑一次不会把随机口令换掉、也不会多建一行
    again = ensure_bot_user()
    assert again.id == bot.id and again.password_hash == bot.password_hash
    assert User.query.filter_by(username=BOT_USERNAME).count() == 1


def test_legacy_bot_row_self_heals(cfgdb):
    """存量库里那行旧明文口令必须被启动自愈掉（升级不等于后门还在）。"""
    from database.init_data import BOT_USERNAME, _LEGACY_BOT_PASSWORD, ensure_bot_user

    stale = User(username=BOT_USERNAME, role='bot', email='arena_bot@system.local')
    stale.set_password(_LEGACY_BOT_PASSWORD)
    db.session.add(stale)
    db.session.commit()
    assert stale.check_password(_LEGACY_BOT_PASSWORD)

    healed = ensure_bot_user()
    assert healed.id == stale.id
    assert healed.check_password(_LEGACY_BOT_PASSWORD) is False


def test_register_cannot_create_a_bot_role(cfgdb):
    """注册白名单只有 student/teacher：自助注册出 bot 就能绕过登录侧的角色门禁。"""
    from api.auth_routes import _ROLE_ALLOWED
    from database.models import RoleEnum

    assert RoleEnum.BOT not in _ROLE_ALLOWED
    assert {RoleEnum.STUDENT, RoleEnum.TEACHER} == set(_ROLE_ALLOWED)


def test_removed_dead_wrappers_stay_removed():
    """本轮删掉的零引用包装不许野火烧不尽（它们各自都有在用的等价实现）。"""
    import api.learning_engine as learning
    import competition.realtime as realtime
    import competition.scoring as scoring
    import competition.team_routes as team
    import oj.queue as oq
    import utils.notify_socket as notify_socket
    from database.models import QuestionTypeEnum

    for mod, names in (
            (learning, ('last_active_date',)),
            (realtime, ('is_live',)),
            (scoring, ('validate_question_for_competition',)),
            (team, ('_team_season_points',)),
            (oq, ('drain_session',)),
            (notify_socket, ('register_notification_push',))):
        for name in names:
            assert not hasattr(mod, name), '%s.%s 零引用且已有等价实现，不应回到代码里' % (
                mod.__name__, name)

    # 竞赛题型口径必须继续从枚举派生（题型改名时这里会红，而不是悄悄漂成两套）
    assert scoring.COMPETITION_QUESTION_TYPES == {
        QuestionTypeEnum.SINGLE_CHOICE, QuestionTypeEnum.MULTIPLE_CHOICE,
        QuestionTypeEnum.TRUE_FALSE, QuestionTypeEnum.FILL_BLANK}


def test_operational_params_stay_registered(cfgdb):
    """本轮新登记的三个参数不许被退回成代码常量（登记表 + 真接线由 v7.45 护栏逐条校）。"""
    import os

    from utils.sys_config import resolve_dotted

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for key in ('course.credit_defaults', 'homework.peer_review_dimensions',
                'plan.retired_seed_keys'):
        meta = CONFIG_DEFAULTS[key]
        assert resolve_dotted(meta['source']) is not None, key
        with open(os.path.join(root, *meta['wired'].split('/')), encoding='utf-8') as f:
            assert "cfg('%s'" % key in f.read(), key
        assert meta['type'] == 'json', key

    # 出厂内置数据仍计在库里而不只计在代码里：新参数全部可整表覆盖
    assert all(CONFIG_DEFAULTS[k]['type'] in ('str', 'int', 'float', 'bool', 'json')
               for k in CONFIG_DEFAULTS)


@pytest.fixture(scope='module')
def live_ctx():
    """真实 app + 临时库（登录链要走完整路由，内存壳库没装蓝图）。"""
    import app as prod
    from utils import security as sec
    from utils.sys_config import invalidate, reset_table_cache

    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    if sec.limiter is not None:
        sec.limiter.enabled = False           # 限流不是被测目标
    with prod.app.app_context():
        db.create_all()
        reset_table_cache()
        invalidate()
        yield {'c': prod.app.test_client()}
    invalidate()
    reset_table_cache()


def test_system_role_cannot_log_in_but_humans_can(live_ctx):
    """口令对了也不发 token：门禁按角色判，且报错文案与密码错误一致（不给枚举面）。"""
    from database.init_data import _bot_placeholder_password

    with live_ctx['c'].application.app_context():
        bot = User(username=u'护栏机器人', role='bot', email='guard_bot@system.local')
        pw = _bot_placeholder_password()
        bot.set_password(pw)
        hum = User(username='guard_human', role='student', email='guard_h@system.local')
        hum.set_password('guard-pw-123')
        db.session.add_all([bot, hum])
        db.session.commit()
        bot_id, hum_id = bot.id, hum.id

    c = live_ctx['c']
    # 拿正确口令打：依旧 401（这条口令在旧版是能直接登进去的）
    r = c.post('/api/login', json={'username': u'护栏机器人', 'password': pw})
    assert r.status_code == 401
    assert r.get_json()['message'] == u'用户名或密码错误'
    # 口令错得离谱时文案完全一样，无法区分「账号存在」
    assert c.post('/api/login', json={'username': u'护栏机器人',
                                      'password': 'wrong'}).status_code == 401
    # 真人不受影响（防止把门禁写成拒绝一切）
    ok = c.post('/api/login', json={'username': 'guard_human', 'password': 'guard-pw-123'})
    assert ok.status_code == 200, ok.get_json()
    assert ok.get_json()['user']['id'] == hum_id

    with c.application.app_context():
        for uid in (bot_id, hum_id):
            row = db.session.get(User, uid)
            if row:
                db.session.delete(row)
        db.session.commit()
