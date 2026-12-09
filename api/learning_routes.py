"""自我学习模块 API

蓝图前缀：/api/learning
功能：错题本、自由刷题、学习计划、学习报告聚合、AI 答疑、
     专业学习路径 + 知识图谱（知识点/边/路径/选课/进度/资源）
"""
import json
import hashlib
import math
import os
import re
import time
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from flask import Blueprint, request, jsonify, Response, stream_with_context, send_from_directory
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from database import db
from database.models import (
    Question, Major, Course, Chapter, User,
    WrongAnswerRecord, PracticeSession, PracticeAnswer,
    StudyPlan, StudyPlanTask, StudyLog,
    Exam, ExamSession, ExamStudent, ExamStatusEnum, Answer, Result,
    KnowledgePoint, KnowledgeEdge,
    LearningPath, LearningPathNode,
    PlanTemplate, PlanTemplateItem, PlanSubject, PlanCategoryEnum,
    UserPathEnrollment, UserNodeProgress, LearningResource,
    KnowledgeMastery, UserKpNote, QuizAttempt, QuizAttemptAnswer,
    ReviewItem, StudyCheckin, PathCertificate, DailyTask,
    UserCertificate, CERT_CATEGORY_LABELS, CERT_VERIFY_LABELS,
    CertificateDisplay, StudyInsight, CERT_KIND_LABELS,
    INSIGHT_SECTION_LABELS, INSIGHT_PERIOD_LABELS,
    PAPER_SECTION_LABELS, INSIGHT_KIND_LABELS,
    AiChatConversation, AiChatMessage, FocusSession, StudyNote, ExplainCard,
    StudyNoteLink,
    StudyFolder, StudyMaterial, MaterialFavorite, MaterialReport, UserFollow,
    AiUsageLog, AiQuota, Notebook, AiAskRecord,
    question_knowledge_point,
)
from utils.security import limiter, RateLimitConfig, verify_token
from utils.uploads import save_upload, UPLOAD_DIR, ALLOWED_EXTENSIONS as _UPLOAD_EXTS
from utils.timeutil import (utcnow, iso_local, parse_dt, local_today, local_date,
                           local_day_start, fmt_local)
from utils.logger import logger
from utils.notify import create_notification
from api import learning_engine as eng
from api.exam_engine import check_objective
from utils.permissions import require_teacher
from utils.course_defaults import resolve_course_credit
from utils.namespace import (SELF_LEARN_MAJOR_NAME, SELF_LEARN_DESC_TOPIC,
                             SELF_LEARN_DESC_FRAMEWORK, TOPIC_CHAPTER_NAME)
from ai_service.gate import (check_ai_quota, charge_ai_quota, log_ai_usage,
                             get_quota_info)

api_learning_bp = Blueprint('api_learning', __name__)

# ── 同源常量（database/models.py String(N) 必须同步） ──────────────
_PRACTICE_TITLE_MAX = 100   # PracticeSession.title  String(100)
_PLAN_TITLE_MAX = 100       # StudyPlan.title         String(100)
# 长尾字段（#35）：用户输入型 title/category/topic 显式 400，不静默截断
_AICHAT_TITLE_MAX = 100     # AiChatConversation.title  String(100)
_AICHAT_CONTEXT_MAX = 60    # AiChatConversation.context String(60)
_NOTE_TITLE_MAX = 200       # StudyNote.title          String(200)
_NOTE_CATEGORY_MAX = 50     # StudyNote.category       String(50)
_FOCUS_TOPIC_MAX = 200      # FocusSession.topic       String(200)
_INSIGHT_TITLE_MAX = 200    # StudyInsight.title       String(200)
_DAILY_TASK_TITLE_MAX = 200 # DailyTask.title          String(200)


# ── 错题本 ──────────────────────────────────────────────────────────

@api_learning_bp.route('/learning/wrong-records', methods=['GET'])
def api_wrong_list():
    """错题本列表（支持按来源、是否已掌握筛选）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    is_mastered = request.args.get('is_mastered')
    source_type = request.args.get('source_type')
    q_kw = (request.args.get('q') or '').strip()
    page = int(request.args.get('page', 1))
    per_page = int(request.args.get('per_page', 20))

    q = WrongAnswerRecord.query.filter_by(user_id=user.id)
    if is_mastered is not None:
        q = q.filter_by(is_mastered=(is_mastered.lower() == 'true'))
    if source_type:
        q = q.filter_by(source_type=source_type)
    if q_kw:
        # v4.4 关键词检索：题干/知识点模糊匹配
        like = f'%{q_kw}%'
        q = q.join(Question, WrongAnswerRecord.question_id == Question.id).filter(
            or_(Question.content.like(like), Question.knowledge.like(like)))

    total = q.count()
    records = q.order_by(WrongAnswerRecord.last_wrong_at.desc()) \
        .offset((page - 1) * per_page).limit(per_page).all()

    # v5.2 答案门控：按来源逐类判定一次（缓存防 N+1），仍可重答的来源暂隐答案
    gate_cache = {}
    # v5.9 作业来源回链：批量取作业标题，错题本可跳回作业结果页
    hw_ids = {r.source_id for r in records if r.source_type == 'homework' and r.source_id}
    hw_titles = {}
    if hw_ids:
        from homework.models import Homework
        hw_titles = {h.id: h.title for h in Homework.query.filter(Homework.id.in_(hw_ids)).all()}
    items = []
    for r in records:
        key = (r.source_type, r.source_id)
        if key not in gate_cache:
            gate_cache[key] = _source_still_reanswerable(user.id, r.source_type, r.source_id)
        items.append(_wrong_record_to_dict(r, hide_answer=gate_cache[key],
                                           source_title=hw_titles.get(r.source_id)))

    # v7.43 方案 A6：错题反查规范化知识点（与 my-knowledge 同款 JOIN，一次 IN 批量），错题卡可「去学」直达
    qids = [r.question_id for r in records if r.question_id]
    kp_by_q = defaultdict(list)
    if qids:
        kp_rows = db.session.query(question_knowledge_point.c.question_id,
                                   KnowledgePoint.id, KnowledgePoint.name) \
            .join(KnowledgePoint, KnowledgePoint.id == question_knowledge_point.c.knowledge_point_id) \
            .filter(question_knowledge_point.c.question_id.in_(qids)).all()
        for qid, kid, kname in kp_rows:
            kp_by_q[qid].append({'id': kid, 'name': kname})
    for r, it in zip(records, items):
        it['kps'] = kp_by_q.get(r.question_id, [])

    return jsonify({
        'total': total,
        'page': page,
        'per_page': per_page,
        'items': items
    })


@api_learning_bp.route('/learning/wrong-records/<int:wr_id>/master', methods=['POST'])
def api_wrong_master(wr_id):
    """标记/取消标记某题为已掌握"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    rec = db.session.get(WrongAnswerRecord, wr_id)
    if not rec or rec.user_id != user.id:
        return jsonify({'message': '错题记录不存在'}), 404

    data = request.get_json(silent=True) or {}
    mastered = bool(data.get('mastered', True))
    rec.is_mastered = mastered
    rec.mastered_at = utcnow() if mastered else None
    db.session.commit()
    return jsonify({'message': '已更新掌握状态', 'is_mastered': rec.is_mastered})


@api_learning_bp.route('/learning/wrong-records/<int:wr_id>', methods=['DELETE'])
def api_wrong_delete(wr_id):
    """从错题本移除"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    rec = db.session.get(WrongAnswerRecord, wr_id)
    if not rec or rec.user_id != user.id:
        return jsonify({'message': '错题记录不存在'}), 404

    db.session.delete(rec)
    db.session.commit()
    return jsonify({'message': '已从错题本移除'})


def sync_wrong_from_answers(user_id, source_type, source_id, answers_with_correct):
    """通用错题收录：传入 [(question_id, wrong_answer, correct_answer), ...]"""
    count = 0
    for qid, wrong, correct in answers_with_correct:
        if not db.session.get(Question, qid):
            continue
        existing = WrongAnswerRecord.query.filter_by(user_id=user_id, question_id=qid).first()
        if existing:
            existing.wrong_count = (existing.wrong_count or 1) + 1
            existing.is_mastered = False
            existing.mastered_at = None
            existing.last_wrong_at = utcnow()
            existing.wrong_answer = wrong[:2000] if wrong else None
            # v7.50 来源随最近一次答错处更新：旧逻辑只留首次来源，标签与实际不符
            existing.source_type = source_type
            existing.source_id = source_id
            if correct:
                existing.correct_answer = correct[:2000]
        else:
            db.session.add(WrongAnswerRecord(
                user_id=user_id, question_id=qid,
                source_type=source_type, source_id=source_id,
                wrong_answer=wrong[:2000] if wrong else None,
                correct_answer=correct[:2000] if correct else None,
            ))
        # 错题进入间隔复习队列（次日到期；已有卡则复活）
        eng.ensure_review_item(user_id, qid, source_type='wrong',
                              due_at=utcnow() + timedelta(days=1))
        count += 1
    db.session.commit()
    return count


# ── 自由刷题 ──────────────────────────────────────────────────────

@api_learning_bp.route('/learning/practice/start', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_practice_start():
    """开启一个自由刷题会话，返回本次会话的题目列表"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    if title and len(title) > _PRACTICE_TITLE_MAX:
        return jsonify({'message': f'练习标题长度不能超过 {_PRACTICE_TITLE_MAX} 字符'}), 400
    major_id = data.get('major_id')
    course_id = data.get('course_id')
    chapter_id = data.get('chapter_id')
    knowledge_point_id = data.get('knowledge_point_id')  # 节点练习：按知识点关联表筛题
    count = min(max(int(data.get('count', 10) or 10), 1), 50)

    # v7.50 重做错题：question_ids 指定题号建会话（错题本「重做错题练习」入口），
    # 去重保序上限 50，不存在的题静默跳过（与存量筛选式建会话同一容错风格）
    question_ids = data.get('question_ids')
    if question_ids:
        seen = []
        for i in list(question_ids)[:50]:
            try:
                i = int(i)
            except (TypeError, ValueError):
                continue
            if i not in seen:
                seen.append(i)
        picked = [q for q in (db.session.get(Question, i) for i in seen) if q]
        if not picked:
            return jsonify({'message': '题目不存在或已删除'}), 404
        picked_count = len(picked)
        major_id = major_id or next((q.major_id for q in picked if q.major_id), None)
        course_id = course_id or next((q.course_id for q in picked if q.course_id), None)
    else:
        pool = Question.query
        if major_id:
            pool = pool.filter_by(major_id=major_id)
        if course_id:
            pool = pool.filter_by(course_id=course_id)
        if chapter_id:
            pool = pool.filter_by(chapter_id=chapter_id)
        if knowledge_point_id:
            pool = pool.join(
                question_knowledge_point,
                Question.id == question_knowledge_point.c.question_id,
            ).filter(question_knowledge_point.c.knowledge_point_id == knowledge_point_id)

        available = pool.all()
        if not available:
            return jsonify({'message': '未找到符合条件的题目，请选择不同的筛选条件'}), 404

        picked_count = min(count, len(available))
        import random
        picked = random.sample(available, picked_count)

    session = PracticeSession(
        user_id=user.id, title=title or f'练习 {fmt_local(utcnow(), "%m-%d %H:%M")}',
        major_id=major_id, course_id=course_id,
        questions_count=picked_count,
    )
    db.session.add(session)
    db.session.commit()
    db.session.refresh(session)

    # 预存题目关联到 PracticeAnswer（空答题，供刷新恢复）
    for q in picked:
        db.session.add(PracticeAnswer(session_id=session.id, question_id=q.id))
    db.session.commit()

    return jsonify({
        'session_id': session.id,
        'questions_count': picked_count,
        'questions': [_question_min_dict(q) for q in picked],
        'start_time': iso_local(session.start_time),
    })


@api_learning_bp.route('/learning/practice/<int:session_id>', methods=['GET'])
def api_practice_detail(session_id):
    """查询练习会话详情与答题情况"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    sess = db.session.get(PracticeSession, session_id)
    if not sess or sess.user_id != user.id:
        return jsonify({'message': '练习会话不存在'}), 404

    # v7.50 按 id 稳定排序（建会话时逐题插入，id 序即题序），避免重进后题目/答案顺序漂移
    answers = db.session.query(PracticeAnswer).filter_by(session_id=sess.id).order_by(PracticeAnswer.id).all()
    return jsonify({
        'id': sess.id, 'title': sess.title, 'status': sess.status,
        'questions_count': sess.questions_count,
        'correct_count': sess.correct_count,
        # v7.50 detail 与 history 口径对齐：前端已完成视图正确率依赖此字段
        'score_ratio': round((sess.correct_count or 0) / sess.questions_count, 4) if sess.questions_count else 0,
        'total_time_sec': sess.total_time_sec,
        'start_time': iso_local(sess.start_time),
        'end_time': iso_local(sess.end_time) if sess.end_time else None,
        # questions 数组用于前端恢复完整题目（含 options/type）
        'questions': [_question_min_dict(a.question) for a in answers if a.question],
        'answers': [{
            'question_id': a.question_id,
            'question_content': a.question.content if a.question else None,
            'student_answer': a.student_answer,
            'correct_answer': a.question.answer if a.question else None,
            'is_correct': a.is_correct,
            'analysis': a.question.analysis if a.question else None,
        } for a in answers],
    })


@api_learning_bp.route('/learning/practice/<int:session_id>/answer', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_practice_answer(session_id):
    """提交单题作答（练习模式，可反复提交，最后一次覆盖）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    sess = db.session.get(PracticeSession, session_id)
    if not sess or sess.user_id != user.id:
        return jsonify({'message': '练习会话不存在'}), 404
    if sess.status != 'in_progress':
        return jsonify({'message': '该练习已结束'}), 400

    data = request.get_json(silent=True) or {}
    question_id = data.get('question_id')
    student_answer = (data.get('student_answer') or '').strip()
    time_spent_sec = int(data.get('time_spent_sec', 0) or 0)

    question = db.session.get(Question, question_id)
    if not question:
        return jsonify({'message': '题目不存在'}), 404

    # v4.10 编程题 OJ 自动评测（与考试判分链路一致）：有用例且非空代码直接判 AC/WA，
    # 未作答判 CE；无用例/工具链不可用语言回落原链路（主观题 is_correct=None 待人工）
    oj_info = None
    is_correct = None
    if question.type == 'programming' and getattr(question, 'test_cases', None):
        from oj.services import grade as oj_grade
        if not student_answer:
            oj_info = {'verdict': 'CE', 'passed': 0,
                       'total': len(question.test_cases), 'score_ratio': 0}
            is_correct = False
        else:
            r = oj_grade(student_answer, getattr(question, 'language', None) or 'python', question.test_cases)
            if r['supported']:
                is_correct = r['verdict'] == 'AC'
                oj_info = {'verdict': r['verdict'], 'passed': r['passed'], 'total': r['total'],
                           'score_ratio': round(r['passed'] / r['total'], 4) if r['total'] else 0}
    if is_correct is None:
        is_correct = _check_answer(question.type, student_answer, question.answer)

    pa = PracticeAnswer.query.filter_by(session_id=sess.id, question_id=question_id).first()
    if pa:
        pa.student_answer = student_answer
        pa.is_correct = is_correct
        pa.time_spent_sec = time_spent_sec
        pa.answered_at = utcnow()
    else:
        pa = PracticeAnswer(
            session_id=sess.id, question_id=question_id,
            student_answer=student_answer, is_correct=is_correct,
            time_spent_sec=time_spent_sec,
        )
        db.session.add(pa)

    # 统计练习会话
    existing_answers = PracticeAnswer.query.filter_by(session_id=sess.id).all()
    sess.correct_count = sum(1 for a in existing_answers if a.is_correct)
    sess.total_time_sec = sum((a.time_spent_sec or 0) for a in existing_answers)

    # 掌握度驱动：按本题判分结果更新其关联知识点掌握度（主观题不自动判分则跳过）
    if is_correct is not None:
        kp_ids = eng.kp_ids_of_question(question_id)
        if kp_ids:
            eng.update_mastery(user.id, kp_ids, 1.0 if is_correct else 0.0)

    # 自动收录错题（仅客观题）
    if is_correct is False:
        sync_wrong_from_answers(user.id, 'practice', sess.id,
                                 [(question_id, student_answer, question.answer)])
    # v7.50 重做对题 → 错题本回写已掌握（口径同间隔复习答对，旧版只有复习能置 mastered）
    if is_correct is True:
        wr = WrongAnswerRecord.query.filter_by(user_id=user.id, question_id=question_id).first()
        if wr and not wr.is_mastered:
            wr.is_mastered = True
            wr.mastered_at = utcnow()
    db.session.commit()

    resp = {
        'is_correct': is_correct,
        'correct_answer': question.answer,
        'analysis': question.analysis,
        'knowledge': question.knowledge,
        'type': question.type,
    }
    if oj_info:
        resp['oj'] = oj_info
    return jsonify(resp)


@api_learning_bp.route('/learning/practice/<int:session_id>/submit', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_practice_submit(session_id):
    """结束练习会话：状态置 completed，写 StudyLog"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    sess = db.session.get(PracticeSession, session_id)
    if not sess or sess.user_id != user.id:
        return jsonify({'message': '练习会话不存在'}), 404

    sess.status = 'completed'
    sess.end_time = utcnow()

    # 补统计
    pa_list = PracticeAnswer.query.filter_by(session_id=sess.id).all()
    sess.correct_count = sum(1 for a in pa_list if a.is_correct)
    sess.total_time_sec = sum((a.time_spent_sec or 0) for a in pa_list)

    correct = sess.correct_count
    total = sess.questions_count or max(len(pa_list), 1)

    db.session.add(StudyLog(
        user_id=user.id, log_type='practice', reference_id=sess.id,
        total_questions=total, correct_count=correct,
        score_ratio=round(correct / total, 4) if total else 0,
        time_spent_sec=sess.total_time_sec or 0,
        studied_at=utcnow(),
    ))

    # 掌握度二次校准：按本次会话每题对错聚合到其 KP
    from collections import defaultdict
    kp_hits = defaultdict(lambda: [0, 0])  # kp_id -> [correct, total]
    for a in pa_list:
        if a.is_correct is None:
            continue
        for kp in eng.kp_ids_of_question(a.question_id):
            kp_hits[kp][1] += 1
            if a.is_correct:
                kp_hits[kp][0] += 1
    practiced_kps = set(kp_hits.keys())
    for kp, (c, t) in kp_hits.items():
        eng.update_mastery(user.id, [kp], c / t if t else 0)

    # 学习计划任务自动核销 + 打卡（旧题量式字段同步保留）
    newly_done = eng.auto_complete_tasks(user.id, kp_ids=practiced_kps,
                                         practiced_delta=total)
    eng.touch_checkin(user.id, minutes=round((sess.total_time_sec or 0) / 60),
                      tasks_delta=newly_done)

    # 学习计划进度（旧题量式字段，保留兼容）
    if sess.major_id:
        for plan in StudyPlan.query.filter_by(user_id=user.id, status='active').all():
            if plan.major_id and plan.major_id == sess.major_id:
                plan.completed_count = (plan.completed_count or 0) + total
                if plan.completed_count >= plan.target_count:
                    plan.status = 'completed'
                break

    db.session.commit()
    return jsonify({
        'message': '练习完成',
        'correct_count': correct,
        'total': total,
        'score_ratio': round(correct / total, 4) if total else 0,
        'total_time_sec': sess.total_time_sec,
    })


@api_learning_bp.route('/learning/practice/<int:session_id>', methods=['DELETE'])
def api_practice_delete(session_id):
    """删除练习会话"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    sess = db.session.get(PracticeSession, session_id)
    if not sess or sess.user_id != user.id:
        return jsonify({'message': '练习会话不存在'}), 404

    db.session.delete(sess)
    db.session.commit()
    return jsonify({'message': '已删除'})


@api_learning_bp.route('/learning/practice/history', methods=['GET'])
def api_practice_history():
    """练习历史列表"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    sessions = PracticeSession.query.filter_by(user_id=user.id) \
        .order_by(PracticeSession.start_time.desc()).limit(30).all()

    return jsonify([{
        'id': s.id, 'title': s.title, 'status': s.status,
        'questions_count': s.questions_count,
        'correct_count': s.correct_count,
        'total_time_sec': s.total_time_sec,
        'start_time': iso_local(s.start_time),
        'score_ratio': round(s.correct_count / s.questions_count, 4) if s.questions_count else 0,
        'major_id': s.major_id,
        'course_id': s.course_id,
    } for s in sessions])


# ── 学习计划（任务清单式：计划 = 多个可打卡的具体任务） ────────────

_TASK_TYPES = ('knowledge_point', 'resource', 'practice', 'custom')


def _kp_path_map(kp_ids):
    """v7.43 方案 A7一期：{kp_id: [{path_id, title}]} 知识点→学习路径反查，一次 IN join 批量，杜绝逐任务查"""
    ids = sorted({k for k in kp_ids if k})
    if not ids:
        return {}
    rows = db.session.query(LearningPathNode.knowledge_point_id, LearningPathNode.path_id, LearningPath.title) \
        .join(LearningPath, LearningPathNode.path_id == LearningPath.id) \
        .filter(LearningPathNode.knowledge_point_id.in_(ids)).all()
    out = defaultdict(list)
    seen = set()
    for _kp, _pid, _ptitle in rows:
        if (_kp, _pid) in seen:
            continue
        seen.add((_kp, _pid))
        out[_kp].append({'path_id': _pid, 'title': _ptitle})
    return out


def _kp_plan_map(user_id, kp_ids):
    """v7.62 KP→计划任务反查 {kp_id: [task]}：一次 IN join 批量。口径与前端「加入计划」
    选择器对齐（非 completed：active+paused 都算，否则挂进暂停计划会“加了但看不见”），
    只看未完成任务，截止日升序含逾期，单 KP 截 3 条防卡面长列表。"""
    ids = sorted({k for k in kp_ids if k})
    if not ids:
        return {}
    rows = db.session.query(StudyPlanTask, StudyPlan.title) \
        .join(StudyPlan, StudyPlanTask.plan_id == StudyPlan.id) \
        .filter(StudyPlan.user_id == user_id, StudyPlan.status.in_(('active', 'paused')),
                StudyPlanTask.knowledge_point_id.in_(ids),
                StudyPlanTask.status != 'done') \
        .order_by(StudyPlanTask.knowledge_point_id,
                  func.coalesce(StudyPlanTask.due_date, date(9999, 12, 31))) \
        .all()
    today = local_today()
    out = defaultdict(list)
    for t, ptitle in rows:
        if len(out[t.knowledge_point_id]) >= 3:
            continue
        out[t.knowledge_point_id].append({
            'task_id': t.id, 'plan_id': t.plan_id, 'plan_title': ptitle, 'title': t.title,
            'due_date': t.due_date.isoformat() if t.due_date else None,
            'overdue': bool(t.due_date and t.due_date < today)})
    return out


def _task_to_dict(t, kp_paths=None):
    kp = t.knowledge_point
    return {
        'id': t.id, 'plan_id': t.plan_id, 'title': t.title,
        'task_type': t.task_type,
        'knowledge_point_id': t.knowledge_point_id,
        'knowledge_point_name': kp.name if kp else None,
        'resource_id': t.resource_id,
        'question_count': t.question_count,
        'progress_count': t.progress_count or 0,
        'auto_done': bool(t.auto_done),
        'estimated_minutes': t.estimated_minutes,
        'due_date': t.due_date.isoformat() if t.due_date else None,
        'overdue': bool(t.due_date and t.status != 'done' and t.due_date < local_today()),
        'status': t.status,
        'done_at': iso_local(t.done_at) if t.done_at else None,
        'order_num': t.order_num,
        # v7.43 方案 A7一期：任务KP反查所在路径，计划卡上给「🛤 路径」互认入口
        'in_paths': (kp_paths or {}).get(t.knowledge_point_id, []),
    }


def _plan_to_dict(p, kp_paths=None):
    tasks = p.tasks
    done = sum(1 for t in tasks if t.status == 'done')
    total = len(tasks)
    # 全部任务完成 → 计划自动标记完成（仅 active 状态流转，paused 不动）
    if total and done == total and p.status == 'active':
        p.status = 'completed'
    elif total and done < total and p.status == 'completed':
        p.status = 'active'
    # 时间进度（供前端时间轴双条对比）与落后预警：时间进度超出完成率 30 个百分点以上
    today = local_today()
    time_pct = None
    if p.start_date and p.end_date:
        span = (p.end_date - p.start_date).days
        if span > 0:
            time_pct = min(100, max(0, round((today - p.start_date).days / span * 100)))
    lagging = bool(p.status == 'active' and total and time_pct is not None
                   and time_pct - round(done / total * 100) > 30)
    # 近 14 天完成热力点（按任务 done_at 聚合）与逾期任务数
    heat = {}
    overdue_count = 0
    for t in tasks:
        if t.status == 'done' and t.done_at:
            d = local_date(t.done_at)
            if today - timedelta(days=13) <= d <= today:
                key = d.isoformat()
                heat[key] = heat.get(key, 0) + 1
        if t.due_date and t.status != 'done' and t.due_date < today:
            overdue_count += 1
    return {
        'id': p.id, 'title': p.title, 'description': p.description,
        'status': p.status,
        'tasks_done': done, 'tasks_total': total,
        'progress': round(done / total * 100, 1) if total else 0,
        'lagging': lagging,
        'time_pct': time_pct,
        'heat': heat,
        'overdue_count': overdue_count,
        'total_minutes': sum(t.estimated_minutes or 0 for t in tasks),
        'start_date': p.start_date.isoformat() if p.start_date else None,
        'end_date': p.end_date.isoformat() if p.end_date else None,
        'created_at': iso_local(p.created_at),
        'tasks': [_task_to_dict(t, kp_paths) for t in tasks],
    }


@api_learning_bp.route('/learning/plans', methods=['GET'])
def api_plan_list():
    """学习计划列表（含任务清单与打卡进度）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plans = StudyPlan.query.filter_by(user_id=user.id) \
        .order_by(StudyPlan.created_at.desc()).all()
    # v7.43 方案 A7一期：全部任务一次 IN 批量反查所在路径（_kp_path_map），严禁逐任务查
    kp_paths = _kp_path_map([t.knowledge_point_id for p in plans for t in p.tasks])
    out = []
    changed = False
    for p in plans:
        d = _plan_to_dict(p, kp_paths)  # 内部会按任务实况流转 plan.status
        if p in db.session.dirty:
            changed = True
        out.append(d)
    if changed:
        db.session.commit()
    return jsonify(out)


@api_learning_bp.route('/learning/plans/<int:plan_id>', methods=['GET'])
def api_plan_detail(plan_id):
    """单份计划详情（供 /learning/plan?plan=id 深链直达，字段与列表项一致）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan = db.session.get(StudyPlan, plan_id)
    # 计划是私人账本，别人的 id 与不存在同返回，不泄漏标题
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404
    d = _plan_to_dict(plan, _kp_path_map([t.knowledge_point_id for t in plan.tasks]))
    if plan in db.session.dirty:
        db.session.commit()   # 同上：任务全完时这里会落库状态流转
    return jsonify(d)


@api_learning_bp.route('/learning/plans', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_create():
    """创建学习计划（任务清单式：标题+日期+描述，任务后续添加/从路径导入）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    start_raw = data.get('start_date')
    try:
        start_date = date.fromisoformat(start_raw) if start_raw else local_today()
    except (ValueError, TypeError):
        start_date = local_today()
    end_date = None
    if data.get('end_date'):
        try:
            end_date = date.fromisoformat(data['end_date'])
        except (ValueError, TypeError):
            return jsonify({'message': '结束日期格式错误'}), 400

    raw_title = (data.get('title') or '').strip()
    if raw_title and len(raw_title) > _PLAN_TITLE_MAX:
        return jsonify({'message': f'学习计划标题长度不能超过 {_PLAN_TITLE_MAX} 字符'}), 400
    plan = StudyPlan(
        user_id=user.id,
        title=raw_title or '未命名计划',
        description=(data.get('description') or '').strip() or None,
        start_date=start_date,
        end_date=end_date,
        status='active',
    )
    db.session.add(plan)
    db.session.commit()
    return jsonify({'id': plan.id, 'message': '创建成功'})


@api_learning_bp.route('/learning/plans/<int:plan_id>', methods=['PUT'])
def api_plan_update(plan_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404

    data = request.get_json(silent=True) or {}
    if 'title' in data:
        title = (data.get('title') or '').strip()
        if not title:
            return jsonify({'message': '标题不能为空'}), 400
        if len(title) > _PLAN_TITLE_MAX:
            return jsonify({'message': f'学习计划标题长度不能超过 {_PLAN_TITLE_MAX} 字符'}), 400
        plan.title = title
    if 'description' in data:
        plan.description = data['description']
    if data.get('start_date'):
        try:
            plan.start_date = date.fromisoformat(data['start_date'])
        except ValueError:
            return jsonify({'message': '开始日期格式错误'}), 400
    if 'end_date' in data:
        if data['end_date']:
            try:
                plan.end_date = date.fromisoformat(data['end_date'])
            except ValueError:
                return jsonify({'message': '结束日期格式错误'}), 400
        else:
            plan.end_date = None
    db.session.commit()
    return jsonify({'message': '已更新'})


@api_learning_bp.route('/learning/plans/<int:plan_id>/pause', methods=['POST'])
def api_plan_pause(plan_id):
    """暂停/恢复学习计划"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404

    if plan.status == 'active':
        plan.status = 'paused'
    elif plan.status == 'paused':
        tasks = plan.tasks
        done = sum(1 for t in tasks if t.status == 'done')
        plan.status = 'completed' if (tasks and done == len(tasks)) else 'active'
    db.session.commit()
    return jsonify({'status': plan.status})


@api_learning_bp.route('/learning/plans/<int:plan_id>', methods=['DELETE'])
def api_plan_delete(plan_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404

    # v7.9 之后 study_material/material_gen_job 反向指着计划与任务，不清会让 PG 直接
    # 拒绝删除（文档本身保留，只摘反链）
    from ai_service.material_queue import purge_refs
    purge_refs(plan_id, [t.id for t in (plan.tasks or [])])
    db.session.delete(plan)
    db.session.commit()
    return jsonify({'message': '已删除'})


@api_learning_bp.route('/learning/plans/<int:plan_id>/tasks', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_task_create(plan_id):
    """给计划添加一个任务条目"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    task_type = data.get('task_type', 'custom')
    if not title:
        return jsonify({'message': '任务标题不能为空'}), 400
    if task_type not in _TASK_TYPES:
        return jsonify({'message': '无效的任务类型'}), 400

    kp_id = data.get('knowledge_point_id')
    res_id = data.get('resource_id')
    if kp_id and not db.session.get(KnowledgePoint, kp_id):
        return jsonify({'message': '知识点不存在'}), 404
    if res_id and not db.session.get(LearningResource, res_id):
        return jsonify({'message': '学习资源不存在'}), 404

    max_order = db.session.query(func.max(StudyPlanTask.order_num)) \
        .filter_by(plan_id=plan_id).scalar() or 0
    due_date = None
    if data.get('due_date'):
        try:
            due_date = date.fromisoformat(data['due_date'])
        except (ValueError, TypeError):
            return jsonify({'message': '截止日格式应为 YYYY-MM-DD'}), 400
    task = StudyPlanTask(
        plan_id=plan_id, title=title[:200], task_type=task_type,
        knowledge_point_id=kp_id, resource_id=res_id,
        question_count=data.get('question_count'),
        estimated_minutes=data.get('estimated_minutes'),
        due_date=due_date,
        order_num=max_order + 1,
    )
    db.session.add(task)
    if plan.status == 'completed':
        plan.status = 'active'  # 加了新任务，计划重新激活
    db.session.commit()
    return jsonify({'id': task.id, 'message': '任务已添加'})


@api_learning_bp.route('/learning/plans/<int:plan_id>/tasks/<int:task_id>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_task_update(plan_id, task_id):
    """任务更新：打卡 done ↔ pending（传 status），和/或编辑字段
    （title/estimated_minutes/question_count/due_date/knowledge_point_id）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404
    task = db.session.get(StudyPlanTask, task_id)
    if not task or task.plan_id != plan_id:
        return jsonify({'message': '任务不存在'}), 404

    data = request.get_json(silent=True) or {}
    status = data.get('status')
    if status is not None and status not in ('pending', 'done'):
        return jsonify({'message': 'status 须为 pending 或 done'}), 400

    if 'title' in data:
        new_title = (data.get('title') or '').strip()
        if not new_title:
            return jsonify({'message': '任务标题不能为空'}), 400
        task.title = new_title[:200]
    for field in ('estimated_minutes', 'question_count'):
        if field in data:
            try:
                setattr(task, field, int(data[field]) if data[field] is not None else None)
            except (TypeError, ValueError):
                return jsonify({'message': f'{field} 须为整数'}), 400
    if 'knowledge_point_id' in data:
        kp_id = data.get('knowledge_point_id')
        if kp_id and not db.session.get(KnowledgePoint, kp_id):
            return jsonify({'message': '知识点不存在'}), 404
        task.knowledge_point_id = kp_id or None
    if 'due_date' in data:
        if data['due_date']:
            try:
                task.due_date = date.fromisoformat(data['due_date'])
            except (ValueError, TypeError):
                return jsonify({'message': '截止日格式应为 YYYY-MM-DD'}), 400
        else:
            task.due_date = None

    if status is not None:
        task.status = status
        task.done_at = utcnow() if status == 'done' else None

    tasks = plan.tasks
    done = sum(1 for t in tasks if t.status == 'done')
    if tasks and done == len(tasks):
        if plan.status != 'paused':
            plan.status = 'completed'
    elif plan.status == 'completed':
        plan.status = 'active'

    db.session.commit()
    return jsonify({
        'message': ('已打卡' if status == 'done' else '已取消打卡') if status else '已更新',
        'status': task.status,
        'task': _task_to_dict(task),
        'tasks_done': done, 'tasks_total': len(tasks),
        'plan_status': plan.status,
    })


@api_learning_bp.route('/learning/plans/<int:plan_id>/tasks/<int:task_id>', methods=['DELETE'])
def api_plan_task_delete(plan_id, task_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404
    task = db.session.get(StudyPlanTask, task_id)
    if not task or task.plan_id != plan_id:
        return jsonify({'message': '任务不存在'}), 404

    from ai_service.material_queue import purge_refs
    purge_refs(task_ids=[task_id])           # 同上：该任务的作业行与成品反链
    db.session.delete(task)
    db.session.commit()
    return jsonify({'message': '任务已删除'})


@api_learning_bp.route('/learning/plans/from-path', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_from_path():
    """从学习路径一键生成计划：每个路径节点生成一个任务（学知识点+建议刷题数）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    path_id = data.get('path_id')
    node_ids = data.get('node_ids')  # 可选：只导入勾选的节点
    if not path_id:
        return jsonify({'message': 'path_id 不能为空'}), 400

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404

    nodes = [n for n in path.nodes
             if not node_ids or n.id in node_ids]
    if not nodes:
        return jsonify({'message': '该路径没有可导入的节点'}), 400

    plan = StudyPlan(
        user_id=user.id,
        title=(data.get('title') or '').strip() or f'路径计划：{path.title}'[:100],
        description=(data.get('description') or '').strip() or
        f'由学习路径「{path.title}」生成的任务清单，共 {len(nodes)} 个节点',
        start_date=local_today(),
        status='active',
    )
    db.session.add(plan)
    db.session.flush()  # 拿 plan.id

    for idx, n in enumerate(nodes, 1):
        # LearningPathNode 无 title 字段，标题由挂载对象动态决定（同 _node_to_dict）
        node_title = n.knowledge_point.name if (n.knowledge_point_id and n.knowledge_point) \
            else (n.chapter.name if n.chapter_id and n.chapter else '未命名节点')
        db.session.add(StudyPlanTask(
            plan_id=plan.id,
            title=f'{idx}. 学习 {node_title}'[:200],
            task_type='knowledge_point' if n.node_type == 'knowledge_point' else 'custom',
            knowledge_point_id=n.knowledge_point_id,
            question_count=5,  # 每节点建议配套刷 5 题
            estimated_minutes=n.estimated_minutes or 30,
            order_num=idx,
        ))
    db.session.commit()
    return jsonify({'id': plan.id, 'tasks_created': len(nodes), 'message': '已从路径生成计划'})


# ── 任务排序 / 批量采纳 / AI 拆计划 ────────────────────────────────
@api_learning_bp.route('/learning/plans/<int:plan_id>/tasks/reorder', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_task_reorder(plan_id):
    """任务拖拽排序：按传入 id 顺序依次赋 order_num"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404
    data = request.get_json(silent=True) or {}
    task_ids = data.get('task_ids')
    if not isinstance(task_ids, list) or not task_ids:
        return jsonify({'message': '请提供 task_ids 列表'}), 400
    tmap = {t.id: t for t in plan.tasks}
    if any(tid not in tmap for tid in task_ids):
        return jsonify({'message': '存在不属于该计划的任务'}), 400
    for i, tid in enumerate(task_ids, 1):
        tmap[tid].order_num = i
    db.session.commit()
    return jsonify({'message': '顺序已更新'})


def _clean_task_item(raw):
    """校验/清洗一条任务建议，非法返回 None"""
    if not isinstance(raw, dict):
        return None
    title = str(raw.get('title') or '').strip()[:200]
    if not title:
        return None
    ttype = raw.get('task_type') if raw.get('task_type') in _TASK_TYPES else 'custom'
    kp_id = raw.get('knowledge_point_id')
    if kp_id and not db.session.get(KnowledgePoint, kp_id):
        kp_id = None
    if ttype == 'knowledge_point' and not kp_id:
        ttype = 'custom'
    due_date = None
    if raw.get('due_date'):
        try:
            due_date = date.fromisoformat(str(raw['due_date']))
        except (ValueError, TypeError):
            due_date = None
    def _int_or_none(v):
        try:
            return int(v) if v is not None else None
        except (TypeError, ValueError):
            return None
    return {'title': title, 'task_type': ttype, 'knowledge_point_id': kp_id,
            'question_count': _int_or_none(raw.get('question_count')),
            'estimated_minutes': _int_or_none(raw.get('estimated_minutes')),
            'due_date': due_date}


@api_learning_bp.route('/learning/plans/<int:plan_id>/tasks/batch', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_task_batch(plan_id):
    """批量添加任务（AI 拆解建议采纳）：单次上限 10 条，按标题去重

    notify=True（v7.18）：学习规划台「确认应用」最后一块提交时带上，应用成功后落
    一条站内通知。放在这里而不是建计划接口：此时任务已全部落库，通知里的条数是真的；
    手动新建计划不传该标志，不产噪音。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return jsonify({'message': '学习计划不存在'}), 404
    data = request.get_json(silent=True) or {}
    items = data.get('items')
    if not isinstance(items, list) or not items:
        return jsonify({'message': '请提供 items 任务列表'}), 400
    existing_titles = {t.title for t in plan.tasks}
    max_order = db.session.query(func.max(StudyPlanTask.order_num)) \
        .filter_by(plan_id=plan_id).scalar() or 0
    added = []
    for raw in items[:10]:
        item = _clean_task_item(raw)
        if not item or item['title'] in existing_titles:
            continue
        max_order += 1
        t = StudyPlanTask(plan_id=plan_id, order_num=max_order, **item)
        db.session.add(t)
        existing_titles.add(item['title'])
        added.append(t)
    if plan.status == 'completed' and added:
        plan.status = 'active'  # 加了新任务，计划重新激活
    db.session.commit()
    if data.get('notify') and added:
        _notify_plan_applied(user, plan)
    return jsonify({'added': len(added), 'tasks': [_task_to_dict(t) for t in added]})


def _notify_plan_applied(user, plan):
    """学习规划应用成功的站内通知（v7.18 需求 a）。

    非关键路径单独裹异常：通知写挂不能把已落库的计划报成「应用失败」（同 AI 出题那次教训）。
    related_type='plan' + related_id 让铃铛点下去直达那一份计划（深链 /learning/plan?plan=id）。"""
    try:
        create_notification(
            user.id, '学习规划已应用',
            f'《{plan.title}》已写入你的学习计划，共 {len(plan.tasks or [])} 个任务'
            f'（{plan.start_date} 起），可在「学习计划」页逐项开始。',
            type='success', related_type='plan', related_id=plan.id)
    except Exception:
        db.session.rollback()
        logger.exception('[learning] 学习规划应用通知创建失败 plan_id=%s', plan.id)


def _match_plan_kps(keyword_text, limit=15):
    """从目标文本分词模糊匹配候选知识点，返回 [(id, name)]"""
    words = [w for w in re.split(r'[\s,，、;；/。.:：()（）\[\]【】\-+]+', keyword_text or '')
             if len(w) >= 2][:10]
    found = {}
    for w in words:
        rows = KnowledgePoint.query.filter(
            KnowledgePoint.name.like(f'%{w}%'),
            KnowledgePoint.status == 'active').limit(8).all()
        for kp in rows:
            found[kp.id] = kp.name
        if len(found) >= limit:
            break
    return list(found.items())[:limit]


def _plan_rule_tasks(kp_pairs, days, base_date):
    """规则兜底拆解：匹配到知识点则按知识点均摊截止日，否则用通用五阶段里程碑"""
    tasks = []
    if kp_pairs:
        step = max(1, round(days / len(kp_pairs)))
        for i, (kid, name) in enumerate(kp_pairs[:8]):
            due = base_date + timedelta(days=min(days, (i + 1) * step) - 1)
            tasks.append({'title': f'掌握「{name}」并完成配套练习', 'task_type': 'knowledge_point',
                          'knowledge_point_id': kid, 'question_count': 5,
                          'estimated_minutes': 45, 'due_date': due.isoformat()})
    else:
        milestones = ['通览材料，梳理整体知识框架', '精学核心章节并完成配套题',
                      '专项刷题，巩固薄弱知识点', '整理错题与笔记，查漏补缺',
                      '综合模拟自测，复盘冲刺']
        n = len(milestones)
        for i, m in enumerate(milestones):
            due = base_date + timedelta(days=max(1, round((i + 1) * days / n)) - 1)
            tasks.append({'title': m, 'task_type': 'custom', 'estimated_minutes': 60,
                          'question_count': 10 if ('刷题' in m or '配套题' in m) else None,
                          'due_date': due.isoformat()})
    return tasks


@api_learning_bp.route('/learning/plans/ai-suggest-tasks', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_ai_suggest_tasks():
    """AI 拆计划：目标文本→任务建议列表（前端勾选后经 tasks/batch 采纳）；
    AI 不可用时降级为规则拆解（知识点匹配或五阶段模板）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    desc = (data.get('description') or '').strip()
    goal = f'{title} {desc}'.strip()
    if not goal:
        return jsonify({'message': '请先填写计划标题或目标描述'}), 400
    try:
        start = date.fromisoformat(data['start_date']) if data.get('start_date') else local_today()
    except (ValueError, TypeError):
        start = local_today()
    days = 56  # 未选周期时默认按两个月（八周）拆解，预留知识图谱/知识点整理/预习复习的空间
    if data.get('end_date'):
        try:
            days = max(1, min((date.fromisoformat(data['end_date']) - start).days or 1, 365))
        except (ValueError, TypeError):
            pass

    kps = _match_plan_kps(goal)
    basis = f'目标：{goal[:200]}；周期 {days} 天'
    if kps:
        basis += '；匹配到候选知识点：' + '、'.join(n for _, n in kps[:10])
    else:
        basis += '；未匹配到题库知识点，按通用阶段模板拆解'

    source, tasks = 'rule', _plan_rule_tasks(kps, days, start)
    try:
        from ai_service.services import ai_suggest_plan_tasks
        kp_lines = '\n'.join(f'{i}|{n}' for i, n in kps)
        arr = ai_suggest_plan_tasks(db.session, goal, kp_lines, days, {i for i, _ in kps})
        n = len(arr)
        out = []
        for idx, it in enumerate(arr):
            due_day = it.pop('due_day', None) or max(1, min(round((idx + 1) * days / n), days))
            it['due_date'] = (start + timedelta(days=due_day - 1)).isoformat()
            out.append(it)
        if out:
            tasks, source = out, 'ai'
    except Exception:
        logger.exception('AI 拆计划失败，降级规则拆解')
    return jsonify({'basis': basis, 'tasks': tasks, 'source': source, 'days': days})


# ── 学习报告（聚合查询 StudyLog + Result + Competition） ──────────

def _report_overview_payload(user_id, days):
    """学习概览聚合（按 user_id 参数化，供本人/公开报告两种入口复用）"""
    cutoff = utcnow() - __import__('datetime').timedelta(days=days)

    # 练习/考试/竞赛聚合
    logs = StudyLog.query.filter_by(user_id=user_id).filter(StudyLog.studied_at >= cutoff).all()
    log_total = sum(l.total_questions for l in logs)
    log_correct = sum(l.correct_count for l in logs)

    # 错题统计
    wrong_total = WrongAnswerRecord.query.filter_by(user_id=user_id).count()
    wrong_unmastered = WrongAnswerRecord.query.filter_by(user_id=user_id, is_mastered=False).count()
    wrong_mastered = wrong_total - wrong_unmastered

    # 活跃学习计划
    active_plans = StudyPlan.query.filter_by(user_id=user_id, status='active').count()

    # 最近 7 天每日学习时长聚合（从 StudyLog 逐日求和）
    daily = db.session.query(
        func.date(StudyLog.studied_at).label('day'),
        func.sum(StudyLog.time_spent_sec).label('time_sec'),
        func.sum(StudyLog.total_questions).label('total'),
        func.sum(StudyLog.correct_count).label('correct'),
    ).filter(
        StudyLog.user_id == user_id,
        StudyLog.studied_at >= utcnow() - __import__('datetime').timedelta(days=7),
    ).group_by(func.date(StudyLog.studied_at)).all()

    daily_map = {str(r.day): {'time_sec': int(r.time_sec or 0),
                               'total': int(r.total or 0),
                               'correct': int(r.correct or 0)} for r in daily}

    return {
        'period_days': days,
        'total_questions': log_total,
        'correct_count': log_correct,
        'score_ratio': round(log_correct / log_total, 4) if log_total else 0,
        'total_time_sec': sum(l.time_spent_sec for l in logs),
        'sessions_count': len(logs),
        'wrong_total': wrong_total,
        'wrong_unmastered': wrong_unmastered,
        'wrong_mastered': wrong_mastered,
        'active_plans': active_plans,
        'daily': daily_map,
    }


def _report_daily_payload(user_id, days):
    """每日学习记录明细（按 user_id 参数化）"""
    cutoff = utcnow() - __import__('datetime').timedelta(days=days)

    logs = StudyLog.query.filter_by(user_id=user_id) \
        .filter(StudyLog.studied_at >= cutoff) \
        .order_by(StudyLog.studied_at.desc()).all()

    return [{
        'id': l.id, 'log_type': l.log_type, 'reference_id': l.reference_id,
        'total_questions': l.total_questions, 'correct_count': l.correct_count,
        'score_ratio': l.score_ratio, 'time_spent_sec': l.time_spent_sec,
        'studied_at': iso_local(l.studied_at),
    } for l in logs]


def _resolve_report_target(uid):
    """公开报告访问控制：本人直返；他人需 user.is_study_report_public=True。
    返回 (target_user, error_response)；error_response 非 None 时直接返回它。"""
    user = verify_token()
    if not user:
        return None, (jsonify({'message': '未登录'}), 401)
    if uid == user.id:
        return user, None
    target = db.session.get(User, uid)
    if not target:
        return None, (jsonify({'message': '用户不存在'}), 404)
    if not target.is_study_report_public:
        return None, (jsonify({'message': '该用户未公开学习报告'}), 403)
    return target, None


@api_learning_bp.route('/learning/report/overview', methods=['GET'])
def api_report_overview():
    """学习概览：最近 30 天聚合 + 统计指标"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    days = int(request.args.get('days', 30))
    return jsonify(_report_overview_payload(user.id, days))


@api_learning_bp.route('/learning/report/<int:uid>/overview', methods=['GET'])
def api_report_overview_public(uid):
    """查看指定用户的学习概览：本人或对方开启"学习报告公开"时可用"""
    target, err = _resolve_report_target(uid)
    if err:
        return err
    days = int(request.args.get('days', 30))
    return jsonify(_report_overview_payload(target.id, days))


@api_learning_bp.route('/learning/report/daily', methods=['GET'])
def api_report_daily():
    """最近 N 天的每日学习记录明细（含错题/练习详情）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    days = int(request.args.get('days', 30))
    return jsonify(_report_daily_payload(user.id, days))


@api_learning_bp.route('/learning/report/<int:uid>/daily', methods=['GET'])
def api_report_daily_public(uid):
    """查看指定用户的每日学习明细：本人或对方开启"学习报告公开"时可用"""
    target, err = _resolve_report_target(uid)
    if err:
        return err
    days = int(request.args.get('days', 30))
    return jsonify(_report_daily_payload(target.id, days))


# ── AI 答疑 ────────────────────────────────────────────────────────

# 答疑留痕复用窗口：窗口内同指纹直接回上次的解析，不再打 AI
ASK_REUSE_DAYS = 7


def _ask_fingerprint(uid, question_id, doubt, student_answer):
    """四元组指纹：换题/换问法/改作答都会 miss，不会把旧解析硬套到新问题上。"""
    raw = '|'.join(str(v or '') for v in (uid, question_id, doubt, student_answer))
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()


@api_learning_bp.route('/learning/ask', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_learning_ask():
    """AI 答疑：题目 id（或题面）+ 学生疑问 → 解析，并留痕供短期内同问复用。

    v7.20 两处收口：① doubt 真正进 prompt（以前收下就丢，学生写不写疑问结果一样）；
    ② 解析落 `ai_ask_record`，同指纹 ASK_REUSE_DAYS 天内命中就回旧解——不扣额度也不重烧外呼。
    没 question_id 的「拍题提问」也不再回空字符串（旧代码那句 `if question_id else ''`）。
    `refresh=true` 跳过复用重生成：想换个思路再问一次的人，不该被自己的历史回答挡着。

    顺带不再下发 `question_answer`：错题本场景要看标准答案该走错题自己的字段，而这个端点没有
    错题归因那套 `_source_still_reanswerable` 答案门控，源仍可重答时它等于直接把答案送出去。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    question_id = data.get('question_id')
    question_content = str(data.get('question_content') or '').strip()[:4000]
    student_answer = str(data.get('student_answer') or '').strip()[:4000]
    doubt = str(data.get('doubt') or '').strip()[:2000]
    refresh = bool(data.get('refresh'))

    question = None
    if question_id:
        question = db.session.get(Question, question_id)
        if question:
            question_content = question.content

    if not question_content and not doubt:
        return jsonify({'message': '请提供题目内容或您的疑问'}), 400

    fp = _ask_fingerprint(user.id, question_id if question else None, doubt, student_answer)
    since = utcnow() - timedelta(days=ASK_REUSE_DAYS)
    hit = None if refresh else AiAskRecord.query.filter(
        AiAskRecord.user_id == user.id,
        AiAskRecord.fingerprint == fp,
        AiAskRecord.created_at >= since).order_by(AiAskRecord.id.desc()).first()
    if hit:
        # 命中不计一次 AI 调用，因此也不写 ai_usage_log：那张表是成本表，
        # 把复用记进去会把「治理页看到的调用数」虚抬成从未发生的外呼。
        hit.hit_count = (hit.hit_count or 1) + 1
        hit.last_hit_at = utcnow()
        db.session.commit()
        return jsonify({
            'analysis': hit.analysis,
            'question_content': hit.question_content or question_content,
            'source': 'cache', 'cached': True, 'ask_id': hit.id,
            'cached_at': iso_local(hit.created_at),
            'message': '七天内问过同样的问题，已回用上次的解析（未消耗今日额度）',
        })

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    from ai_service.services import ai_generate_analysis
    try:
        analysis = ai_generate_analysis(
            db.session, question.id if question else None, student_answer,
            doubt=doubt, question_content=question_content)
    except ValueError as err:
        return jsonify({'message': str(err)}), 400
    except Exception:
        logger.exception('AI 答疑失败')
        log_ai_usage(user.id, 'ask', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    charge_ai_quota(user)
    log_ai_usage(user.id, 'ask', 'success', (time.perf_counter() - t0) * 1000)
    rec = AiAskRecord(user_id=user.id, question_id=question.id if question else None,
                      question_content=question_content or None, doubt=doubt or None,
                      student_answer=student_answer or None, analysis=(analysis or '').strip()[:8000],
                      source='ai', fingerprint=fp)
    db.session.add(rec)
    db.session.commit()
    return jsonify({
        'analysis': rec.analysis,
        'question_content': question_content,
        'source': 'ai', 'cached': False, 'ask_id': rec.id,
    })


@api_learning_bp.route('/learning/ai-chat', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_learning_ai_chat():
    """AI 学习助手多轮对话（非流式）：前端只在流式失败时打到这里，v7.20 起这一轮也落库。

    为什么不再保持「无状态」：同一个聊天框里「正常那几轮能回看、兜底那一轮刷新就没」
    比整体无状态更难向用户解释；会话表既然已经有，补平这一条路径比加一层语义便宜。

    历史仍由前端持有（入参不变），服务端只补写**本轮**的用户句与助手句：不能把整段
    messages 重灌，否则一次回退就把已入库的旧消息重复存一遍。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    messages = data.get('messages')
    context = str(data.get('context') or '').strip()[:600]
    if not isinstance(messages, list):
        return jsonify({'message': '参数错误'}), 400

    # 只保留 user/assistant 两种角色的非空消息，内容截断防超长
    cleaned = [
        {'role': 'user' if m.get('role') == 'user' else 'assistant',
         'content': str(m.get('content') or '').strip()[:4000]}
        for m in messages
        if isinstance(m, dict) and m.get('role') in ('user', 'assistant')
        and str(m.get('content') or '').strip()
    ]
    if not cleaned or cleaned[-1]['role'] != 'user':
        return jsonify({'message': '请输入您的问题'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    # 会话归属：沿用前端带来的 conversation_id，没有则本轮首句建会话（与流式端点同一套语义）
    cid = data.get('conversation_id')
    conv = db.session.get(AiChatConversation, cid) if cid else None
    if conv and conv.user_id != user.id:
        return jsonify({'message': '会话不存在'}), 404
    if not conv:
        conv = AiChatConversation(user_id=user.id, title=cleaned[-1]['content'][:30],
                                  context=context[:60] or None)
        db.session.add(conv)
        db.session.flush()

    t0 = time.perf_counter()
    try:
        from ai_service.services import ai_chat_reply
        reply = ai_chat_reply(db.session, cleaned, context)
    except Exception:
        logger.exception('AI 学习助手对话失败')
        log_ai_usage(user.id, 'chat', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    # 流式端点是「先把 user 句落库、再开始流」的，中途挂掉回到这里时本轮用户句已经在库里了，
    # 所以先看尾条：角色与内容都对得上就不重复补一条。不靠时间窗，靠内容，免得到点错位。
    last = sorted(conv.messages, key=lambda m: m.id)[-1] if conv.messages else None
    if not (last and last.role == 'user' and last.content == cleaned[-1]['content']):
        db.session.add(AiChatMessage(conversation_id=conv.id, role='user',
                                     content=cleaned[-1]['content']))
    charge_ai_quota(user)
    log_ai_usage(user.id, 'chat', 'success', (time.perf_counter() - t0) * 1000)
    db.session.add(AiChatMessage(conversation_id=conv.id, role='assistant',
                                 content=(reply or '')[:8000],
                                 degraded=str(reply or '').startswith('【AI 服务暂不可用')))
    conv.updated_at = utcnow()
    db.session.commit()
    return jsonify({'reply': reply, 'conversation_id': conv.id})


# ── 内部同步：考试结束后收录错题 ────────────────────────────────────
# 被 execution_routes.py 的 submit 流程调用
def sync_wrong_from_exam(user_id, exam_id, session_id=None):
    exam = db.session.get(Exam, exam_id)
    if not exam:
        return 0
    # v4.3 多次作答：优先同步本次交卷会话，否则取最近一次已交卷会话
    if session_id:
        session = db.session.get(ExamSession, session_id)
    else:
        session = ExamSession.query.filter_by(
            exam_id=exam_id, student_id=user_id, status='submitted').order_by(ExamSession.id.desc()).first()
    if not session:
        return 0
    qids = {a.question_id for a in Answer.query.filter_by(session_id=session.id).all()}
    answer_map = {q.id: q.answer for q in Question.query.filter(Question.id.in_(qids)).all()} if qids else {}
    # v7.50 待人工复核的主观题（needs_manual_grade）暂定值不可信，不收；由复核后 resync 补录
    wrong = [(a.question_id, a.student_answer, answer_map.get(a.question_id))
             for a in Answer.query.filter_by(session_id=session.id).all()
             if a.is_correct is False and not a.needs_manual_grade and a.question_id in answer_map]
    return sync_wrong_from_answers(user_id, 'exam', exam_id, wrong)


def resync_wrong_after_regrade(user_id, exam_id, session_id):
    """v7.50 人工复核改判后重同步错题本（result_routes 复核端点调用，非关键路径）：
    - 交卷时被暂缓的待复核主观题按复核终判补录（得分率 <0.6 记错，与作业收录口径一致）；
    - 终判正确的题：误收录且源自本考试的记录移除，其他来源记录置已掌握（考试做对语义同复习答对）；
    - 幂等：重复调用不重复计 wrong_count（已按 source=(exam, exam_id) 收录的跳过）。
    """
    from database.models import ExamQuestion, QuestionTypeEnum
    answers = Answer.query.filter_by(session_id=session_id).all()
    if not answers:
        return 0
    qmap = {q.id: q for q in Question.query.filter(
        Question.id.in_({a.question_id for a in answers})).all()}
    full_map = {eq.question_id: (eq.score or 0)
                for eq in ExamQuestion.query.filter_by(exam_id=exam_id).all()}
    count = 0
    for a in answers:
        q = qmap.get(a.question_id)
        if not q:
            continue
        # 只处理复核范围：主观题/OJ 外人工分过的题，客观题交卷时已按终值收录不动
        if not a.needs_manual_grade and a.manual_score is None and not QuestionTypeEnum.is_subjective(q.type):
            continue
        if a.needs_manual_grade:
            continue  # 仍在待批，终值未定
        if a.is_correct is True:
            final_ok = True
        elif a.is_correct is False and a.manual_score is None:
            final_ok = False
        else:
            full = full_map.get(a.question_id) or 0
            final_ok = (a.effective_score / full) >= 0.6 if full else False
        rec = WrongAnswerRecord.query.filter_by(user_id=user_id, question_id=a.question_id).first()
        if final_ok:
            if rec and not rec.is_mastered:
                if rec.source_type == 'exam' and rec.source_id == exam_id:
                    db.session.delete(rec)  # 本场误收录（如 AI 失败暂定 0），复核改对 → 移除
                else:
                    rec.is_mastered = True
                    rec.mastered_at = utcnow()
            continue
        # 终判错：补录/激活
        if not rec:
            db.session.add(WrongAnswerRecord(
                user_id=user_id, question_id=a.question_id,
                source_type='exam', source_id=exam_id,
                wrong_answer=(a.student_answer or '')[:2000] or None,
                correct_answer=(q.answer or '')[:2000] or None,
            ))
            eng.ensure_review_item(user_id, a.question_id, source_type='wrong',
                                   due_at=utcnow() + timedelta(days=1))
            count += 1
        elif rec.is_mastered:
            rec.is_mastered = False
            rec.mastered_at = None
            rec.wrong_count = (rec.wrong_count or 1) + 1
            rec.last_wrong_at = utcnow()
            rec.source_type = 'exam'
            rec.source_id = exam_id
            eng.ensure_review_item(user_id, a.question_id, source_type='wrong',
                                   due_at=utcnow() + timedelta(days=1))
            count += 1
        elif rec.source_type == 'exam' and rec.source_id == exam_id:
            continue  # 本场已收录过，幂等跳过
        else:
            # 其他来源未掌握：本场又错，刷新来源与时间，不加 wrong_count 防重复 resync 膨胀
            rec.source_type = 'exam'
            rec.source_id = exam_id
            rec.last_wrong_at = utcnow()
            count += 1
    db.session.commit()
    return count


# ── 工具函数 ──────────────────────────────────────────────────────

def _source_still_reanswerable(user_id, source_type, source_id):
    """答案门控（v5.2）：该错题来源当前是否仍可重答。

    仍可重答时错题本暂隐正确答案/AI 归因，防「看答案再重交」：
    - homework：作业仍接收提交且本人提交未批改完成（GRADED 后禁止再交，门控解除）
    - exam：考试发布中未截止且剩余作答次数未用完
    其余来源（practice/competition 等无重答刷分通道）不门控。异常时保守不门控。
    """
    try:
        if source_type == 'homework':
            from homework.models import Homework, HomeworkSubmission, SubmissionStatusEnum
            hw = db.session.get(Homework, source_id)
            if not hw or not hw.accepts_submission:
                return False
            sub = HomeworkSubmission.query.filter_by(
                homework_id=hw.id, student_id=user_id).first()
            return sub is None or sub.status != SubmissionStatusEnum.GRADED
        if source_type == 'exam':
            exam = db.session.get(Exam, source_id)
            if not exam or exam.status != ExamStatusEnum.PUBLISHED:
                return False
            if exam.end_time and utcnow() > exam.end_time:
                return False
            es = ExamStudent.query.filter_by(exam_id=exam.id, student_id=user_id).first()
            max_allowed = (exam.max_attempts or 1) + (es.extra_attempts if es else 0)
            used = ExamSession.query.filter_by(exam_id=exam.id, student_id=user_id) \
                .filter(ExamSession.status.in_(['in_progress', 'submitted'])).count()
            return used < max_allowed
    except Exception:
        logger.warning('[learning] 答案门控判定异常 source=%s/%s', source_type, source_id,
                       exc_info=True)
    return False


def _wrong_record_to_dict(r, hide_answer=False, source_title=None):
    q = r.question
    return {
        'id': r.id, 'question_id': r.question_id,
        'question_content': q.content if q else None,
        'question_type': q.type if q else None,
        'knowledge': q.knowledge if q else None,
        'options': q.options if q else None,
        # v5.2 答案门控：来源仍可重答时不下发正确答案/AI 归因，前端据 answer_hidden 提示
        'correct_answer': None if hide_answer else r.correct_answer,
        'answer_hidden': bool(hide_answer),
        'wrong_answer': r.wrong_answer,
        'is_mastered': r.is_mastered,
        'wrong_count': r.wrong_count,
        'source_type': r.source_type, 'source_id': r.source_id,
        'source_title': source_title,   # v5.9 作业来源标题，用于回链
        'ai_analysis': None if hide_answer else r.ai_analysis,
        'ai_analyzed_at': iso_local(r.ai_analyzed_at) if r.ai_analyzed_at else None,
        'last_wrong_at': iso_local(r.last_wrong_at),
        'mastered_at': iso_local(r.mastered_at) if r.mastered_at else None,
    }


def _question_min_dict(q):
    return {
        'id': q.id,
        'content': q.content,
        'type': q.type,
        'options': q.options,
        'difficulty': q.difficulty,
        'knowledge': q.knowledge,
    }


# 客观题白名单：仅此四类可自动判对错，其余（主观/编程无 OJ）返回 None 走人工/自评链路
_OBJECTIVE_TYPES = ('single_choice', 'true_false', 'multiple_choice', 'fill_blank')


def _check_answer(q_type, student_answer, correct_answer):
    """客观题判分：返回 True/False；主观题返回 None（无法自动判对/错）。
    v5.26 起统一委托 exam_engine.check_objective，与考试/作业判分口径一致
    （多选提取字母+去重归一，脏格式存量答案不再误判），不另一套实现。"""
    if q_type not in _OBJECTIVE_TYPES:
        return None
    ok, _ratio = check_objective(q_type, student_answer, correct_answer)
    return ok


# ── 专业学习路径 + 知识图谱（一期 MVP） ─────────────────────────────

_EDGE_RELATION_TYPES = ('prerequisite', 'related', 'derived')
_RESOURCE_TYPES = ('text', 'video', 'exercise', 'external_link')
_PROGRESS_STATUSES = ('not_started', 'in_progress', 'mastered', 'skipped')


def _require_login():
    """登录校验（全民学习：自我学习模块不区分教师/学生角色，每个登录用户都可为自己学习）：
    返回 (user, None) 或 (None, error_response)"""
    user = verify_token()
    if not user:
        return None, (jsonify({'message': '请先登录'}), 401)
    return user, None


def _parse_plan_date(value):
    """解析前端 'YYYY-MM-DD' 计划日期；空值返回 None；非法值抛 ValueError"""
    if value in (None, ''):
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _can_view_path(path, user_id, enrollment=None):
    """路径可见性：已发布全员可见；草稿/归档仅创建者本人或已选课者可见
    （学习路径是给自己学的个人规划，草稿不公开）"""
    if path.status == 'published' or path.creator_id == user_id:
        return True
    return enrollment is not None


def _enroll_creator(path, user_id):
    """创建路径后创建者自动加入（自己的学习路径无需再点「加入学习」）；幂等"""
    existing = UserPathEnrollment.query.filter_by(user_id=user_id, path_id=path.id).first()
    if existing:
        if existing.status == 'abandoned':
            existing.status = 'active'
        return existing
    first_node = path.nodes[0] if path.nodes else None
    enr = UserPathEnrollment(
        user_id=user_id, path_id=path.id,
        total_count=len(path.nodes),
        current_node_id=first_node.id if first_node else None,
    )
    db.session.add(enr)
    return enr


def _sync_enrollment_totals(path_id):
    """节点增删后同步所有选课记录的节点总数快照；已完成的选课因新增节点回到进行中"""
    total = db.session.query(func.count(LearningPathNode.id)).filter_by(path_id=path_id).scalar() or 0
    enrs = UserPathEnrollment.query.filter_by(path_id=path_id).all()
    for enr in enrs:
        enr.total_count = total
        if total > (enr.completed_count or 0) and enr.status == 'completed':
            enr.status = 'active'
            enr.completed_at = None


def _kp_to_dict(kp, with_chapter=True):
    d = {
        'id': kp.id, 'chapter_id': kp.chapter_id, 'name': kp.name,
        'description': kp.description, 'order_num': kp.order_num,
        'difficulty': kp.difficulty, 'status': kp.status,
    }
    if with_chapter and kp.chapter:
        d['chapter_name'] = kp.chapter.name
        d['course_id'] = kp.chapter.course_id
    return d


def _node_display_title(n):
    """节点展示标题：显式 title 优先（v7.21 非结构化节点），否则回落主数据名"""
    if n.title:
        return n.title
    if n.knowledge_point:
        return n.knowledge_point.name
    if n.chapter:
        return n.chapter.name
    if n.course:
        return n.course.name
    if n.url:
        return n.url
    if n.file_name:
        return '附件资料'
    return '未命名节点'


def _node_has_ref(node):
    """节点是否挂了学习对象（与 DB CHECK 同口径：六类至少一种）"""
    return bool(node.knowledge_point_id or node.chapter_id or node.course_id
                or node.url or node.content or node.file_name)


def _node_to_dict(n, progress=None, extras=None):
    kp = n.knowledge_point
    chapter = n.chapter
    d = {
        'id': n.id, 'path_id': n.path_id, 'node_type': n.node_type,
        'knowledge_point_id': n.knowledge_point_id, 'chapter_id': n.chapter_id,
        'course_id': n.course_id,
        'title': _node_display_title(n),
        'description': kp.description if kp else (chapter.description if chapter else None),
        'difficulty': kp.difficulty if kp else None,
        'order_num': n.order_num, 'role': n.role,
        'estimated_minutes': n.estimated_minutes,
        'notebook_id': n.notebook_id,
        'notebook_title': n.notebook.title if n.notebook else None,
        # v7.21 非结构化素材（外链/富文本/附件）
        'url': n.url,
        'content': n.content,
        'file_name': n.file_name,
        'file_size': n.file_size,
        'file_url': f'/uploads/{n.file_name}' if n.file_name else None,
        'progress_status': progress.status if progress else None,
    }
    # v7.43 方案 A4：节点补「本人资料数 + 衰减后掌握度」，数据由调用方批量预取，
    # 这里只查表不发 SQL，防 N+1；掌握度口径与 my-knowledge 一致（走 eng 衰减，不裸读 level）
    if extras:
        mat_count, mastery = extras.get(n.knowledge_point_id, (0, None))
        d['material_count'] = mat_count
        d['mastery_shown'] = mastery
    return d


def _node_kp_extras(user_id, kp_ids):
    """批量取 {kp_id: (本人active资料数, 衰减后掌握度)}：两条 IN 查询，严禁逐节点查。"""
    ids = [k for k in set(kp_ids) if k]
    if not ids:
        return {}
    now = utcnow()
    mat_rows = db.session.query(StudyMaterial.knowledge_point_id, func.count(StudyMaterial.id)) \
        .filter(StudyMaterial.user_id == user_id, StudyMaterial.status == 'active',
                StudyMaterial.knowledge_point_id.in_(ids)) \
        .group_by(StudyMaterial.knowledge_point_id).all()
    mat_map = {k: c for k, c in mat_rows}
    mastery_map = {}
    for m in KnowledgeMastery.query.filter(KnowledgeMastery.user_id == user_id,
                                           KnowledgeMastery.knowledge_point_id.in_(ids)).all():
        mastery_map[m.knowledge_point_id] = eng.decayed_level(m.level, m.last_verified_at, now)
    return {k: (mat_map.get(k, 0), mastery_map.get(k)) for k in ids}


def _path_to_dict(p, enrollment=None, current_user_id=None):
    nodes = p.nodes
    d = {
        'id': p.id, 'major_id': p.major_id,
        'major_name': p.major.name if p.major else None,
        'title': p.title, 'description': p.description,
        'learning_goal': p.learning_goal,
        'start_date': p.start_date.isoformat() if p.start_date else None,
        'target_end_date': p.target_end_date.isoformat() if p.target_end_date else None,
        'target_hours': p.target_hours, 'difficulty': p.difficulty,
        'version': p.version, 'status': p.status,
        'creator_id': p.creator_id,
        'creator_name': p.creator.username if p.creator else None,
        'is_creator': bool(current_user_id and p.creator_id == current_user_id),
        'created_at': iso_local(p.created_at),
        'updated_at': iso_local(p.updated_at) if p.updated_at else None,
        'nodes_count': len(nodes),
        'total_minutes': sum(n.estimated_minutes or 0 for n in nodes),
    }
    if enrollment:
        total = enrollment.total_count or 0
        d['my_enrollment'] = {
            'id': enrollment.id, 'status': enrollment.status,
            'completed_count': enrollment.completed_count or 0,
            'total_count': total,
            'current_node_id': enrollment.current_node_id,
            'progress': round((enrollment.completed_count or 0) / total * 100, 1) if total else 0,
        }
    return d


# ── 知识点 CRUD（登录可读写，全民共建） ────────────────────────────

@api_learning_bp.route('/learning/knowledge-points', methods=['GET'])
def api_kp_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    chapter_id = request.args.get('chapter_id', type=int)
    major_id = request.args.get('major_id', type=int)
    show_all = request.args.get('all') == '1'  # 全民共建：含已下线知识点管理视图

    q = KnowledgePoint.query
    if chapter_id:
        q = q.filter(KnowledgePoint.chapter_id == chapter_id)
    elif major_id:
        q = q.join(Chapter, KnowledgePoint.chapter_id == Chapter.id) \
             .join(Course, Chapter.course_id == Course.id) \
             .filter(Course.major_id == major_id)
    if not show_all:
        q = q.filter(KnowledgePoint.status == 'active')

    kps = q.order_by(KnowledgePoint.chapter_id, KnowledgePoint.order_num, KnowledgePoint.id).all()
    return jsonify([_kp_to_dict(kp) for kp in kps])


@api_learning_bp.route('/learning/knowledge-points', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_kp_create():
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    chapter_id = data.get('chapter_id')
    name = (data.get('name') or '').strip()
    if not chapter_id or not name:
        return jsonify({'message': '章节与知识点名称不能为空'}), 400
    if not db.session.get(Chapter, chapter_id):
        return jsonify({'message': '章节不存在'}), 404

    kp = KnowledgePoint(
        chapter_id=chapter_id, name=name[:80],
        description=(data.get('description') or '').strip() or None,
        order_num=int(data.get('order_num', 0) or 0),
        difficulty=data.get('difficulty', 'easy'),
    )
    db.session.add(kp)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'message': '该章节下已存在同名知识点'}), 400
    return jsonify({'id': kp.id, 'message': '创建成功'})


@api_learning_bp.route('/learning/knowledge-points/<int:kp_id>', methods=['PUT'])
def api_kp_update(kp_id):
    user, err = _require_login()
    if err:
        return err

    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return jsonify({'message': '知识点不存在'}), 404

    data = request.get_json(silent=True) or {}
    for k in ('name', 'description', 'order_num', 'difficulty', 'status'):
        if k in data:
            setattr(kp, k, data[k])
    if 'chapter_id' in data and data['chapter_id']:
        if not db.session.get(Chapter, data['chapter_id']):
            return jsonify({'message': '目标章节不存在'}), 404
        kp.chapter_id = data['chapter_id']
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'message': '该章节下已存在同名知识点'}), 400
    return jsonify({'message': '已更新'})


@api_learning_bp.route('/learning/knowledge-points/<int:kp_id>', methods=['DELETE'])
def api_kp_delete(kp_id):
    user, err = _require_login()
    if err:
        return err

    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return jsonify({'message': '知识点不存在'}), 404

    kp.status = 'deprecated'  # 软删，保留历史路径/图谱引用
    db.session.commit()
    return jsonify({'message': '已下线（软删除）'})


@api_learning_bp.route('/learning/knowledge-points/<int:kp_id>/questions', methods=['GET'])
def api_kp_questions(kp_id):
    """知识点关联题目列表（_question_min_dict 不含答案/解析，学生可安全查看）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return jsonify({'message': '知识点不存在'}), 404
    return jsonify([_question_min_dict(q) for q in kp.questions])


# 单次可挂题上限：与下游练习会话的取题上限（practice/start 的 50）对齐，
# 挂再多也用不上，只会让卡片列表与节点小测抽题变慢
_KP_BIND_LIMIT = 50


@api_learning_bp.route('/learning/knowledge-points/<int:kp_id>/questions', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_kp_bind_questions(kp_id):
    """绑定题目到知识点（全量同步：question_ids 为最终关联集合）。

    v7.54 接线说明：这个端点写了好几个版本，但**全站没有任何页面调用过它**（前端只有
    两处读、零处写），于是 question_knowledge_point 在真实库里一直是 0 行（实测
    KP=25 / Question=23 / 关联=0），而按知识点练题、节点小测、错题计数、做题后写
    掌握度全都从这张表取题——不是缺后端，是后端与前端中间断了。本版在「我的知识点」
    卡片上补上挂题面板接回它，并顺便加 50 道上限（旧版不截断，一次能挂进整个题库，
    而下游练习会话最多只取 50 道，挂多了只会让卡片列表和节点小测抽题变慢）。
    写门保持与同组 KP  PUT/DELETE 一致（全民共建、登录可写），不在本版改口径。
    """
    user, err = _require_login()
    if err:
        return err

    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return jsonify({'message': '知识点不存在'}), 404

    data = request.get_json(silent=True) or {}
    qids = data.get('question_ids') or []
    if not isinstance(qids, list):
        return jsonify({'message': 'question_ids 须为数组'}), 400
    qids = qids[:_KP_BIND_LIMIT]

    questions = Question.query.filter(Question.id.in_(qids)).all() if qids else []
    kp.questions = questions
    db.session.commit()
    return jsonify({'message': '已更新关联题目', 'count': len(questions)})


# ── 知识点关系边 CRUD（登录可读写，全民共建） ──────────────────────

@api_learning_bp.route('/learning/knowledge-edges', methods=['GET'])
def api_edge_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    major_id = request.args.get('major_id', type=int)
    q = KnowledgeEdge.query
    if major_id:
        q = q.join(KnowledgePoint, KnowledgeEdge.source_id == KnowledgePoint.id) \
             .join(Chapter, KnowledgePoint.chapter_id == Chapter.id) \
             .join(Course, Chapter.course_id == Course.id) \
             .filter(Course.major_id == major_id)

    edges = q.all()
    return jsonify([{
        'id': e.id, 'source_id': e.source_id, 'target_id': e.target_id,
        'source_name': e.source.name if e.source else None,
        'target_name': e.target.name if e.target else None,
        'relation_type': e.relation_type, 'weight': e.weight,
    } for e in edges])


@api_learning_bp.route('/learning/knowledge-edges', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_edge_create():
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    source_id = data.get('source_id')
    target_id = data.get('target_id')
    relation_type = data.get('relation_type', 'prerequisite')
    if not source_id or not target_id:
        return jsonify({'message': 'source_id 与 target_id 不能为空'}), 400
    if source_id == target_id:
        return jsonify({'message': '不允许自环关系'}), 400
    if relation_type not in _EDGE_RELATION_TYPES:
        return jsonify({'message': '无效的关系类型'}), 400
    if not db.session.get(KnowledgePoint, source_id) or not db.session.get(KnowledgePoint, target_id):
        return jsonify({'message': '知识点不存在'}), 404

    edge = KnowledgeEdge(
        source_id=source_id, target_id=target_id,
        relation_type=relation_type,
        weight=float(data.get('weight', 1.0) or 1.0),
    )
    db.session.add(edge)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'message': '该关系已存在'}), 400
    return jsonify({'id': edge.id, 'message': '创建成功'})


@api_learning_bp.route('/learning/knowledge-edges/<int:edge_id>', methods=['DELETE'])
def api_edge_delete(edge_id):
    user, err = _require_login()
    if err:
        return err

    edge = db.session.get(KnowledgeEdge, edge_id)
    if not edge:
        return jsonify({'message': '关系不存在'}), 404
    db.session.delete(edge)
    db.session.commit()
    return jsonify({'message': '已删除'})


# ── 学习路径 CRUD（登录可读写，全民共建） ──────────────────────────

@api_learning_bp.route('/learning/paths', methods=['GET'])
def api_path_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    major_id = request.args.get('major_id', type=int)
    status = request.args.get('status')

    q = LearningPath.query
    if major_id:
        q = q.filter(LearningPath.major_id == major_id)
    if status:
        q = q.filter(LearningPath.status == status)

    # 个人学习路径：已发布对所有人可见；草稿/归档仅创建者本人或已选课者可见
    enr_map = {e.path_id: e for e in UserPathEnrollment.query.filter_by(user_id=user.id).all()}
    visible = [LearningPath.status == 'published', LearningPath.creator_id == user.id]
    enrolled_ids = {pid for pid, e in enr_map.items() if e.status != 'abandoned'}
    if enrolled_ids:
        visible.append(LearningPath.id.in_(enrolled_ids))
    q = q.filter(or_(*visible))

    paths = q.order_by(LearningPath.created_at.desc()).all()
    return jsonify([_path_to_dict(p, enr_map.get(p.id), user.id) for p in paths])


@api_learning_bp.route('/learning/paths', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_path_create():
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    major_id = data.get('major_id')
    title = (data.get('title') or '').strip()
    if not major_id or not title:
        return jsonify({'message': '专业与路径标题不能为空'}), 400
    if not db.session.get(Major, major_id):
        return jsonify({'message': '专业不存在'}), 404

    try:
        start_date = _parse_plan_date(data.get('start_date'))
        end_date = _parse_plan_date(data.get('target_end_date'))
    except ValueError:
        return jsonify({'message': '计划日期格式应为 YYYY-MM-DD'}), 400
    if start_date and end_date and end_date < start_date:
        return jsonify({'message': '计划完成日期不能早于开始日期'}), 400

    path = LearningPath(
        major_id=major_id, title=title[:100],
        description=(data.get('description') or '').strip() or None,
        learning_goal=(data.get('learning_goal') or '').strip() or None,
        start_date=start_date, target_end_date=end_date,
        target_hours=int(data.get('target_hours') or 0) or None,
        difficulty=data.get('difficulty', 'medium'),
        creator_id=user.id,
    )
    db.session.add(path)
    # 自己的学习路径：创建即加入
    db.session.flush()
    _enroll_creator(path, user.id)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'message': '同专业下已存在同名同版本路径'}), 400
    return jsonify({'id': path.id, 'message': '创建成功，已加入我的学习路径'})


@api_learning_bp.route('/learning/paths/ai-generate', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_path_ai_generate():
    """AI 生成路径骨架：按章节拆解知识点+依赖边+推荐顺序，落库为草稿路径（全民可用）"""
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    major_id = data.get('major_id')
    title = (data.get('title') or '').strip()
    description = (data.get('description') or '').strip() or None
    learning_goal = (data.get('learning_goal') or '').strip() or None
    chapter_ids = data.get('chapter_ids')
    if not major_id or not title:
        return jsonify({'message': '专业与路径标题不能为空'}), 400
    if not isinstance(chapter_ids, list) or not chapter_ids:
        return jsonify({'message': '请至少选择一个章节'}), 400
    try:
        chapter_ids = [int(c) for c in chapter_ids]
    except (TypeError, ValueError):
        return jsonify({'message': '章节参数错误'}), 400
    try:
        start_date = _parse_plan_date(data.get('start_date'))
        end_date = _parse_plan_date(data.get('target_end_date'))
    except ValueError:
        return jsonify({'message': '计划日期格式应为 YYYY-MM-DD'}), 400
    if start_date and end_date and end_date < start_date:
        return jsonify({'message': '计划完成日期不能早于开始日期'}), 400

    try:
        from ai_service.services import ai_generate_path_skeleton
        path, stats = ai_generate_path_skeleton(
            db.session, major_id, title[:100], chapter_ids,
            description=description, creator_id=user.id,
            learning_goal=learning_goal,
            start_date=start_date, target_end_date=end_date,
        )
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 生成路径骨架失败')
        return jsonify({'message': 'AI 生成失败，请稍后重试'}), 500

    # 自己的学习路径：生成后自动加入
    _enroll_creator(path, user.id)
    db.session.commit()

    return jsonify({
        'id': path.id, 'title': path.title,
        'kp_created': stats['kp_created'], 'kp_existing': stats['kp_existing'],
        'edges_created': stats['edges_created'], 'nodes_created': stats['nodes_created'],
        'message': 'AI 生成完成，已创建草稿路径',
    })


# 自我学习「自由主题」命名空间容器：知识点/路径的 FK 硬约束需要一个专业+课程+章节作落点。
# 该专业由自我学习子系统在服务端代建，并对教师/学生一视同仁（不分角色）。
# 名字/描述等常量收敛在 utils.namespace，考试侧（major_routes/course_routes）同源引用：
# v7.5 起不再从考试目录里屏蔽，改打 origin 标记返回、前端分组呈现。


def _get_or_create_topic_container(topic_title):
    """为自由主题取得/创建「专业→课程→章节」命名空间容器（幂等、服务端代建，无角色门禁）。"""
    major = Major.query.filter_by(name=SELF_LEARN_MAJOR_NAME).first()
    if not major:
        major = Major(name=SELF_LEARN_MAJOR_NAME[:50],
                      description=SELF_LEARN_DESC_TOPIC)
        db.session.add(major)
        db.session.flush()
    course_name = (topic_title or '自由主题')[:50]
    course = Course.query.filter_by(major_id=major.id, name=course_name).first()
    if not course:
        course = Course(name=course_name, major_id=major.id,
                        credit=resolve_course_credit(course_name, None))
        db.session.add(course)
        db.session.flush()
    chapter = Chapter.query.filter_by(course_id=course.id, name=TOPIC_CHAPTER_NAME).first()
    if not chapter:
        chapter = Chapter(name=TOPIC_CHAPTER_NAME, course_id=course.id, order_num=1)
        db.session.add(chapter)
        db.session.flush()
    return major, course, chapter


@api_learning_bp.route('/learning/topics/plan-full', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_topic_plan_full():
    """自由主题一键闭环：任意主题→服务端建命名空间容器→AI 生成学习路径+知识点+依赖边（知识图谱）
    →据这些真实知识点建学习计划+任务（任务绑定知识点→打通掌握度/错题本）。全民可用，不分教师/学生。"""
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    desc = (data.get('description') or '').strip()
    if not title and not desc:
        return jsonify({'message': '请填写学习主题或描述'}), 400
    topic = (title or desc)[:60]
    desc = desc or topic

    try:
        start = date.fromisoformat(data['start_date']) if data.get('start_date') else local_today()
    except (ValueError, TypeError):
        start = local_today()
    end = None
    if data.get('end_date'):
        try:
            end = date.fromisoformat(data['end_date'])
        except (ValueError, TypeError):
            return jsonify({'message': '结束日期格式错误'}), 400
    if end and end < start:
        return jsonify({'message': '结束日期不能早于开始日期'}), 400
    if not end:
        end = start + timedelta(days=56)  # 未选周期默认两个月（八周）
    days = max(1, (end - start).days)

    # 1) 命名空间容器（专业→课程→章节）
    major, course, chapter = _get_or_create_topic_container(topic)

    # 2) 复用现成引擎生成路径骨架（知识点+依赖边+节点），AI 不可用则报错降级
    try:
        from ai_service.services import ai_generate_path_skeleton
        path, stats = ai_generate_path_skeleton(
            db.session, major.id, topic, [chapter.id],
            description=desc, creator_id=user.id, learning_goal=desc,
            start_date=start, target_end_date=end,
        )
    except Exception:
        logger.exception('自由主题闭环：AI 生成路径骨架失败')
        return jsonify({'message': 'AI 生成失败，请稍后重试，或改用“基于已有课程”模式'}), 502

    _enroll_creator(path, user.id)   # 自己的路径：生成即加入

    # 3) 学习计划：任务直接绑定骨架生成的知识点，与路径节点/图谱/掌握度同源
    plan = StudyPlan(user_id=user.id, title=topic, description=desc,
                     start_date=start, end_date=end, status='active')
    db.session.add(plan)
    db.session.flush()
    nodes = [n for n in path.nodes if n.node_type == 'knowledge_point' and n.knowledge_point_id]
    step = max(1, round(days / len(nodes))) if nodes else days
    order = 0
    for i, n in enumerate(nodes):
        kp = db.session.get(KnowledgePoint, n.knowledge_point_id)
        if not kp:
            continue
        order += 1
        due = start + timedelta(days=min(days, (i + 1) * step) - 1)
        db.session.add(StudyPlanTask(
            plan_id=plan.id, order_num=order,
            title=f'掌握「{kp.name}」并完成配套练习', task_type='knowledge_point',
            knowledge_point_id=kp.id, estimated_minutes=n.estimated_minutes or 45,
            question_count=5, due_date=due))
    path_id, plan_id, tasks_total = path.id, plan.id, order
    db.session.commit()

    # v7.18 需求 a：这类一键闭环要等 AI 30–60 秒，用户很可能已切页/刷新，
    # 仅靠当场 ElMessage 根本看不到；异常单独裹，不让通知写挂把已成功的生成报成失败
    try:
        create_notification(
            user.id, '学习规划已应用',
            f'主题《{topic}》已形成为你的学习计划：{tasks_total} 个任务，'
            f'同时生成学习路径与知识图谱（{stats["kp_created"] + stats["kp_existing"]} 个知识点'
            f'/{stats["edges_created"]} 条关联）。',
            type='success', related_type='plan', related_id=plan_id)
    except Exception:
        db.session.rollback()
        logger.exception('[learning] 自由主题闭环应用通知创建失败 plan_id=%s', plan_id)

    return jsonify({
        'path_id': path_id, 'plan_id': plan_id, 'course_id': course.id,
        'kp_created': stats['kp_created'], 'kp_existing': stats['kp_existing'],
        'edges_created': stats['edges_created'], 'nodes_created': stats['nodes_created'],
        'tasks_total': tasks_total,
        'graph_url': f'/learning/graph?path_id={path_id}',
        'message': (f'已闭环生成：学习路径 + 知识图谱（{stats["kp_created"] + stats["kp_existing"]} 个知识点'
                    f'/{stats["edges_created"]} 条关联）+ 学习计划（{tasks_total} 个任务）'),
    })


# ── v7.9 批量讲义：一条计划任务一份详细文档（后台队列，不同步等 AI）──

def _get_own_plan(user, plan_id):
    plan = db.session.get(StudyPlan, plan_id)
    if not plan or plan.user_id != user.id:
        return None, (jsonify({'message': '学习计划不存在'}), 404)
    return plan, None


@api_learning_bp.route('/learning/plans/<int:plan_id>/materials/batch', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_batch(plan_id):
    """为计划的每条任务投一份文档生成作业，立即返回 batch_id 由前端轮询进度。

    不在请求里做 AI 调用：8 条任务×单次 4000 token 输出，同步必然超过前端/网关超时。
    额度只做「今日完全用尽」拦截，不够跑完整批时照收——未跑的作业留在 pending，
    次日额度惰性重置后自动续跑，比拒绝受理对用户更有利。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan, err = _get_own_plan(user, plan_id)
    if err:
        return err
    if not (plan.tasks or []):
        return jsonify({'message': '该计划还没有任务条目，无需生成文档'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    data = request.get_json(silent=True) or {}
    force = bool(data.get('force'))

    from ai_service import material_queue as mq
    from ai_service.services import MATERIAL_TEMPLATES
    kind = str(data.get('kind') or mq.DEFAULT_KIND)
    if kind not in MATERIAL_TEMPLATES:
        # 形态传错属于调用方 bug，静默换成别的形态会让用户拿到不看的东西
        return jsonify({'message': '未知文档形态：' + kind,
                        'kinds': sorted(MATERIAL_TEMPLATES)}), 400
    batch_id, queued, skipped = mq.enqueue(user, plan, kind=kind, force=force)
    name = mq.kind_name(kind)
    if not queued:
        # 上一批还在后台跑时（pending/running），告诉前端「正在生成」而不是「已生成」，
        # 否则用户以为文档丢了、还会误点「强制重做」白花额度
        from database.models import MaterialGenJob
        waiting = db.session.query(MaterialGenJob.id).filter(
            MaterialGenJob.plan_id == plan.id, MaterialGenJob.kind == kind,
            MaterialGenJob.status.in_([mq.PENDING, mq.RUNNING])).count()
        # 只挡同形态：已有讲义不该拦住生成教案（v7.18 需求 c），文案得把「哪一形态」说清；
        # 全部在排队时（后台还没跑完）也不能说「已生成」，否则用户以为文档丢了
        return jsonify({'message': f'每条任务的「{name}」都已生成或正在后台生成，无需重复提交；'
                                   f'如需重新请确认强制重做，换其他形态会另起一份、不动已有文档',
                        'batch_id': batch_id, 'queued': 0, 'skipped': skipped,
                        'waiting': waiting, 'kind': kind, 'kind_name': name}), 200
    mq.wake()
    quota = get_quota_info(user)
    need, remain = queued, quota.get('remaining')
    note = (None if remain is None or remain >= need
            else f'今日剩余 AI 额度 {remain} 次，不足 {need} 份，未跑完的部分将在次日自动续跑')
    return jsonify({'batch_id': batch_id, 'queued': queued, 'skipped': skipped,
                    'total_tasks': len(plan.tasks), 'kind': kind, 'kind_name': name,
                    'quota_remaining': remain, 'note': note,
                    'message': f'已受理 {queued} 份「{name}」生成，后台逐份进行中'}), 202


@api_learning_bp.route('/learning/material-jobs/<string:batch_id>', methods=['GET'])
def api_material_batch_progress(batch_id):
    """批次进度轮询：{total, pending, running, done, failed, items}。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    from ai_service.material_queue import batch_info
    info = batch_info(batch_id, user.id)
    info['finished'] = (info['total'] == 0
                        or (info['pending'] == 0 and info['running'] == 0))
    return jsonify(info)


@api_learning_bp.route('/learning/material-jobs/<string:batch_id>/retry', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_batch_retry(batch_id):
    """重试批内失败项（超限终态不自动复活，靠这里人工重放）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    from ai_service.material_queue import retry_failed
    n = retry_failed(batch_id, user.id)
    return jsonify({'retried': n, 'message': f'已重投 {n} 份失败作业' if n else '没有失败项'})


@api_learning_bp.route('/learning/plans/<int:plan_id>/materials', methods=['GET'])
def api_plan_materials(plan_id):
    """本计划已产出的文档清单（计划页就地列出，不必去资料库翻）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan, err = _get_own_plan(user, plan_id)
    if err:
        return err
    from ai_service.material_queue import plan_documents
    mats = plan_documents(plan.id, user.id)
    task_titles = {t.id: t.title for t in (plan.tasks or [])}
    items = []
    for m in mats:
        d = _material_to_dict(m, current_user_id=user.id)
        d['task_title'] = task_titles.get(m.task_id)
        items.append(d)
    return jsonify({'items': items, 'total': len(items)})


@api_learning_bp.route('/learning/paths/<int:path_id>', methods=['GET'])
def api_path_detail(path_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404

    enrollment = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=path_id).first()
    # 个人学习路径：草稿/归档仅创建者本人或已选课者可见
    if not _can_view_path(path, user.id, enrollment):
        return jsonify({'message': '该路径未公开，无法查看'}), 403

    progs = {p.node_id: p for p in UserNodeProgress.query.filter_by(user_id=user.id, path_id=path_id).all()}
    extras = _node_kp_extras(user.id, [n.knowledge_point_id for n in path.nodes])
    d = _path_to_dict(path, enrollment, user.id)
    d['nodes'] = [_node_to_dict(n, progs.get(n.id), extras) for n in path.nodes]
    # v7.43 方案 A7一期：路径↔计划互认——本路径 KP 命中的我进行中计划任务（一次 IN join，截 8 条防长列表）
    kp_ids = sorted({n.knowledge_point_id for n in path.nodes if n.knowledge_point_id})
    linked = []
    if kp_ids:
        lt_rows = db.session.query(StudyPlanTask, StudyPlan) \
            .join(StudyPlan, StudyPlanTask.plan_id == StudyPlan.id) \
            .filter(StudyPlan.user_id == user.id, StudyPlan.status == 'active',
                    StudyPlanTask.knowledge_point_id.in_(kp_ids),
                    StudyPlanTask.status != 'done') \
            .order_by(func.coalesce(StudyPlanTask.due_date, date(9999, 12, 31))) \
            .limit(8).all()
        today = local_today()
        linked = [{'task_id': t.id, 'title': t.title, 'plan_id': pl.id, 'plan_title': pl.title,
                   'due_date': t.due_date.isoformat() if t.due_date else None,
                   'overdue': bool(t.due_date and t.due_date < today),
                   'knowledge_point_id': t.knowledge_point_id}
                  for t, pl in lt_rows]
    d['linked_tasks'] = linked
    return jsonify(d)


@api_learning_bp.route('/learning/paths/<int:path_id>', methods=['PUT'])
def api_path_update(path_id):
    user, err = _require_login()
    if err:
        return err

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    if path.creator_id != user.id:
        return jsonify({'message': '只有路径创建者可以修改'}), 403

    data = request.get_json(silent=True) or {}
    for k in ('title', 'description', 'learning_goal', 'target_hours', 'difficulty'):
        if k in data:
            setattr(path, k, data[k])
    # 计划周期（校验格式与先后顺序）
    if 'start_date' in data or 'target_end_date' in data:
        try:
            start_date = _parse_plan_date(data.get('start_date', path.start_date))
            end_date = _parse_plan_date(data.get('target_end_date', path.target_end_date))
        except ValueError:
            return jsonify({'message': '计划日期格式应为 YYYY-MM-DD'}), 400
        if start_date and end_date and end_date < start_date:
            return jsonify({'message': '计划完成日期不能早于开始日期'}), 400
        path.start_date = start_date
        path.target_end_date = end_date

    # 状态流转：published → draft 禁止（会破坏已选课学生的可见性）
    if 'status' in data:
        new_status = data['status']
        allowed = {'draft': {'published', 'archived'},
                   'published': {'draft', 'archived'},
                   'archived': {'published', 'draft'}}
        if new_status not in ('draft', 'published', 'archived'):
            return jsonify({'message': '无效的状态'}), 400
        if new_status == 'draft' and path.status == 'published':
            return jsonify({'message': '已发布路径不能退回草稿，请改为归档'}), 400
        if new_status == 'published' and len(path.nodes) == 0:
            return jsonify({'message': '发布前请先添加至少一个节点'}), 400
        if new_status in allowed.get(path.status, set()):
            path.status = new_status

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({'message': '同专业下已存在同名同版本路径'}), 400
    return jsonify({'message': '已更新', 'status': path.status})


@api_learning_bp.route('/learning/paths/<int:path_id>', methods=['DELETE'])
def api_path_delete(path_id):
    user, err = _require_login()
    if err:
        return err

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    if path.creator_id != user.id:
        return jsonify({'message': '只有路径创建者可以删除'}), 403

    if path.status == 'draft':
        # 草稿可硬删（防御性清理进度/选课，避免孤儿行）
        UserNodeProgress.query.filter_by(path_id=path_id).delete()
        UserPathEnrollment.query.filter_by(path_id=path_id).delete()
        db.session.delete(path)
        db.session.commit()
        return jsonify({'message': '草稿已删除'})
    # 已发布/归档路径不可删（用户进度挂在上面），转为归档
    path.status = 'archived'
    db.session.commit()
    return jsonify({'message': '已发布路径不可删除，已转为归档'})


# ── 路径节点 CRUD ──────────────────────────────────────────────────

@api_learning_bp.route('/learning/paths/<int:path_id>/nodes', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_node_create(path_id):
    user, err = _require_login()
    if err:
        return err

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    if path.creator_id != user.id:
        return jsonify({'message': '只有路径创建者可以管理节点'}), 403

    data = request.get_json(silent=True) or {}
    node_type = data.get('node_type', 'knowledge_point')
    kp_id = data.get('knowledge_point_id')
    chapter_id = data.get('chapter_id')
    course_id = data.get('course_id')
    title = (data.get('title') or '').strip()[:200] or None
    url = (data.get('url') or '').strip()[:500] or None
    content = (data.get('content') or '').strip() or None
    file_name = (data.get('file_name') or '').strip()[:255] or None

    if node_type == 'knowledge_point':
        if not kp_id or not db.session.get(KnowledgePoint, kp_id):
            return jsonify({'message': '知识点不存在'}), 404
        chapter_id = None
    elif node_type == 'chapter':
        if not chapter_id or not db.session.get(Chapter, chapter_id):
            return jsonify({'message': '章节不存在'}), 404
        kp_id = None
    elif node_type == 'course':
        if not course_id or not db.session.get(Course, course_id):
            return jsonify({'message': '课程不存在'}), 404
    elif node_type == 'link':
        if not url:
            return jsonify({'message': '外链节点需要填写链接地址'}), 400
    elif node_type == 'text':
        if not content:
            return jsonify({'message': '富文本节点需要填写内容'}), 400
    elif node_type == 'file':
        if not file_name:
            return jsonify({'message': '附件节点需要先上传文件'}), 400
    else:
        return jsonify({'message': '无效的节点类型'}), 400

    notebook_id = data.get('notebook_id')
    if notebook_id and not db.session.get(Notebook, notebook_id):
        return jsonify({'message': '笔记本不存在'}), 404

    max_order = db.session.query(func.max(LearningPathNode.order_num)) \
        .filter_by(path_id=path_id).scalar() or 0
    node = LearningPathNode(
        path_id=path_id, node_type=node_type,
        knowledge_point_id=kp_id, chapter_id=chapter_id, course_id=course_id,
        title=title, url=url, content=content,
        file_name=file_name,
        file_size=int(data.get('file_size') or 0) or None,
        order_num=max_order + 1,
        role=data.get('role', 'core'),
        estimated_minutes=int(data.get('estimated_minutes', 30) or 30),
        notebook_id=notebook_id,
    )
    db.session.add(node)
    db.session.flush()
    _sync_enrollment_totals(path_id)
    db.session.commit()
    return jsonify({'id': node.id, 'order_num': node.order_num, 'message': '已添加节点'})


@api_learning_bp.route('/learning/paths/<int:path_id>/nodes/<int:node_id>', methods=['PUT'])
def api_node_update(path_id, node_id):
    user, err = _require_login()
    if err:
        return err

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    if path.creator_id != user.id:
        return jsonify({'message': '只有路径创建者可以管理节点'}), 403
    node = db.session.get(LearningPathNode, node_id)
    if not node or node.path_id != path_id:
        return jsonify({'message': '节点不存在'}), 404

    data = request.get_json(silent=True) or {}
    for k in ('role', 'estimated_minutes', 'node_type'):
        if k in data:
            setattr(node, k, data[k])
    for k, limit in (('title', 200), ('url', 500), ('file_name', 255)):
        if k in data:
            setattr(node, k, (str(data.get(k) or '').strip()[:limit]) or None)
    if 'content' in data:
        node.content = (str(data.get('content') or '').strip()) or None
    if 'file_size' in data:
        node.file_size = int(data.get('file_size') or 0) or None
    if 'course_id' in data:
        if data['course_id'] and not db.session.get(Course, data['course_id']):
            return jsonify({'message': '课程不存在'}), 404
        node.course_id = data['course_id']
    if 'knowledge_point_id' in data:
        if data['knowledge_point_id'] and not db.session.get(KnowledgePoint, data['knowledge_point_id']):
            return jsonify({'message': '知识点不存在'}), 404
        node.knowledge_point_id = data['knowledge_point_id']
    if 'chapter_id' in data:
        if data['chapter_id'] and not db.session.get(Chapter, data['chapter_id']):
            return jsonify({'message': '章节不存在'}), 404
        node.chapter_id = data['chapter_id']
    if 'notebook_id' in data:
        if data['notebook_id'] and not db.session.get(Notebook, data['notebook_id']):
            return jsonify({'message': '笔记本不存在'}), 404
        node.notebook_id = data['notebook_id']
    if not _node_has_ref(node):
        return jsonify({'message': '节点必须挂课程/章节/知识点/外链/富文本/附件之一'}), 400

    # 位置调整：先置负数临时值再落最终值（规避顺序号唯一约束的换位冲突）
    if 'order_num' in data:
        try:
            new_pos = max(int(data['order_num']), 1)
        except (TypeError, ValueError):
            return jsonify({'message': '无效的顺序号'}), 400
        siblings = [n for n in path.nodes if n.id != node_id]
        new_pos = min(new_pos, len(siblings) + 1)
        siblings.insert(new_pos - 1, node)
        for i, n in enumerate(siblings):
            n.order_num = -(i + 1)
        db.session.flush()
        for i, n in enumerate(siblings):
            n.order_num = i + 1

    db.session.commit()
    return jsonify({'message': '已更新'})


@api_learning_bp.route('/learning/paths/<int:path_id>/nodes/<int:node_id>', methods=['DELETE'])
def api_node_delete(path_id, node_id):
    user, err = _require_login()
    if err:
        return err

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    if path.creator_id != user.id:
        return jsonify({'message': '只有路径创建者可以管理节点'}), 403
    node = db.session.get(LearningPathNode, node_id)
    if not node or node.path_id != path_id:
        return jsonify({'message': '节点不存在'}), 404

    if path.status != 'draft':
        # 已发布路径节点上有用户进度，禁止直接删（防破坏进度）；先归档再调整
        return jsonify({'message': '已发布路径不可删除节点，请先归档'}), 400

    UserNodeProgress.query.filter_by(node_id=node_id).delete()
    db.session.delete(node)
    db.session.flush()
    _sync_enrollment_totals(path_id)
    db.session.commit()
    return jsonify({'message': '节点已删除'})


# ── 学习规划仓（v7.21）：专业课程库 + 模板库 + 一键生成个人路径 ─────────
# v7.32 升级为「学习架构」：按学段分类 + 学科目录，框架模板只给阶段/模块骨架

_TPL_ITEM_TYPES = ('course', 'chapter', 'knowledge_point', 'link', 'text', 'file', 'module')


def _tpl_item_title(it):
    """模板条目展示标题：显式 title 优先，否则按挂载对象取主数据名"""
    if it.title:
        return it.title
    if it.course:
        return it.course.name
    if it.chapter:
        return it.chapter.name
    if it.knowledge_point:
        return it.knowledge_point.name
    if it.url:
        return it.url
    if it.file_name:
        return '附件资料'
    return '未命名条目'


def _tpl_item_to_dict(it):
    return {
        'id': it.id,
        'template_id': it.template_id,
        'item_type': it.item_type,
        'title': _tpl_item_title(it),
        'raw_title': it.title,
        'course_id': it.course_id,
        'chapter_id': it.chapter_id,
        'knowledge_point_id': it.knowledge_point_id,
        'course_name': it.course.name if it.course else None,
        'chapter_name': it.chapter.name if it.chapter else None,
        'knowledge_point_name': it.knowledge_point.name if it.knowledge_point else None,
        'url': it.url,
        'content': it.content,
        'file_name': it.file_name,
        'file_size': it.file_size,
        'file_url': f'/uploads/{it.file_name}' if it.file_name else None,
        'required': bool(it.required),
        'estimated_minutes': it.estimated_minutes,
        'order_num': it.order_num,
    }


def _tpl_to_dict(t, current_user=None, with_items=False, items=None):
    # items 可由列表接口批量预取后传入，避免每行都触发一次关联查询（N+1）
    # current_user 传用户对象而非裸 id：内置框架的可编辑性要看角色（v7.45），
    # 判定只在这两处（后端算 can_edit / can_restore）出现，前端不再重复一套角色规则。
    items = list(items) if items is not None else t.items
    uid = current_user.id if current_user is not None else None
    d = {
        'id': t.id,
        'title': t.title,
        'description': t.description,
        'major_id': t.major_id,
        'major_name': t.major.name if t.major else None,
        'subject_id': t.subject_id,
        'subject_name': t.subject.name if t.subject else None,
        'category': t.category or PlanCategoryEnum.UNIVERSITY,
        'category_label': PlanCategoryEnum.label(t.category),
        'is_framework': bool(t.is_framework),
        'is_builtin': bool(t.is_builtin),
        'seed_key': t.seed_key,
        'template_type': t.template_type,
        'visibility': t.visibility,
        'difficulty': t.difficulty,
        'target_hours': t.target_hours,
        'use_count': t.use_count or 0,
        'owner_id': t.owner_id,
        'owner_name': t.owner.username if t.owner else None,
        'is_mine': bool(uid and t.owner_id == uid),
        'can_edit': _tpl_can_edit(t, current_user),
        'can_restore': bool(t.seed_key) and bool(current_user is not None and current_user.is_teacher()),
        'items_count': len(items),
        'total_minutes': sum(i.estimated_minutes or 0 for i in items),
        'created_at': iso_local(t.created_at),
        'updated_at': iso_local(t.updated_at) if t.updated_at else None,
    }
    if t.is_framework:
        # 卡片直接展示「这套架构长什么样」：只给前 6 个阶段标题与时长，
        # 详情页再拉全量条目；避免用户只看到「4 个阶段」却不知道是哪四段。
        d['stages'] = [{
            'title': _tpl_item_title(i),
            'minutes': i.estimated_minutes or 0,
            'required': bool(i.required),
        } for i in items[:6]]
        d['stages_more'] = max(0, len(items) - 6)
    else:
        d['stages'] = []
        d['stages_more'] = 0
    if with_items:
        d['items'] = [_tpl_item_to_dict(i) for i in items]
    return d


def _normalize_category(raw):
    cat = (str(raw or '')).strip()
    return cat if cat in PlanCategoryEnum.ALL else PlanCategoryEnum.UNIVERSITY


def _resolve_plan_subject(data, category, owner_id):
    """模板归属学科：优先 subject_id；也接受 subject_name（不存在则代建，便于自行添加专业）"""
    sid = data.get('subject_id') or None
    if sid:
        subj = db.session.get(PlanSubject, sid)
        if not subj or subj.category != category:
            raise ValueError('学科不存在，或与所选分类不一致')
        return subj
    name = (str(data.get('subject_name') or '')).strip()[:50]
    if not name:
        return None
    subj = PlanSubject.query.filter_by(category=category, name=name).first()
    if not subj:
        subj = PlanSubject(name=name, category=category, owner_id=owner_id)
        db.session.add(subj)
        db.session.flush()
    return subj


def _normalize_tpl_item(data, order_num):
    """校验并规整一条模板条目；非法抛 ValueError（消息可直接回前端）"""
    item_type = data.get('item_type') or 'course'
    if item_type not in _TPL_ITEM_TYPES:
        raise ValueError('无效的条目类型')
    title = (str(data.get('title') or '').strip())[:200] or None
    url = (str(data.get('url') or '').strip())[:500] or None
    content = (str(data.get('content') or '').strip()) or None
    file_name = (str(data.get('file_name') or '').strip())[:255] or None
    course_id = data.get('course_id') or None
    chapter_id = data.get('chapter_id') or None
    kp_id = data.get('knowledge_point_id') or None

    if item_type == 'course':
        if not course_id or not db.session.get(Course, course_id):
            raise ValueError('课程条目指向的课程不存在')
    elif item_type == 'chapter':
        if not chapter_id or not db.session.get(Chapter, chapter_id):
            raise ValueError('章节条目指向的章节不存在')
    elif item_type == 'knowledge_point':
        if not kp_id or not db.session.get(KnowledgePoint, kp_id):
            raise ValueError('知识点条目指向的知识点不存在')
    elif item_type == 'link':
        if not url:
            raise ValueError('外链条目需要填写链接地址')
    elif item_type == 'text':
        if not content:
            raise ValueError('富文本条目需要填写内容')
    elif item_type == 'file':
        if not file_name:
            raise ValueError('附件条目需要先上传文件')
    elif item_type == 'module':
        # 学习架构条目：只写阶段/模块骨架，content 存「阶段目标与产出」的框架说明
        if not title:
            raise ValueError('阶段/模块需要填写名称')
        if not content:
            raise ValueError('阶段/模块需要填写框架说明（阶段目标与产出）')

    return PlanTemplateItem(
        item_type=item_type, title=title,
        course_id=course_id if item_type == 'course' else None,
        chapter_id=chapter_id if item_type == 'chapter' else None,
        knowledge_point_id=kp_id if item_type == 'knowledge_point' else None,
        url=url if item_type == 'link' else None,
        content=content if item_type in ('text', 'module') else None,
        file_name=file_name if item_type == 'file' else None,
        file_size=int(data.get('file_size') or 0) or None,
        required=bool(data.get('required', True)),
        estimated_minutes=int(data.get('estimated_minutes') or 60),
        order_num=order_num,
    )


def _replace_tpl_items(tpl, raw_items, framework=False):
    """整列重写模板条目（删旧建新）：条目顺序即学习顺序

    framework=True 时只允许 module 条目——学习架构模板不挂讲义/知识点。
    """
    if not isinstance(raw_items, list):
        raise ValueError('条目列表格式错误')
    # 先删后建：order_num 的唯一约束不允许新旧混存。
    # 逐条 ORM 删除而非 bulk delete——SQLite 离线镜像靠会话事件捕获删除，
    # bulk delete 不触发事件会让镜像残留旧行，撞上 (template_id, order_num) 唯一约束。
    for old in PlanTemplateItem.query.filter_by(template_id=tpl.id).all():
        db.session.delete(old)
    db.session.flush()
    for idx, raw in enumerate(raw_items, start=1):
        if not isinstance(raw, dict):
            raise ValueError('条目格式错误')
        if framework and (raw.get('item_type') or 'course') != 'module':
            raise ValueError('学习架构模板只能包含阶段/模块条目')
        item = _normalize_tpl_item(raw, idx)
        item.template_id = tpl.id
        db.session.add(item)


def _tpl_can_edit(t, user):
    """这套模板当前用户能不能改（唯一判定处，接口闸门 _get_own_template 与此同口径）。

    内置框架对教师开放编辑（保存即本地化），对学生只读；非内置行仍归创建者。
    """
    if user is None:
        return False
    if t.is_builtin:
        return bool(user.is_teacher())
    return t.owner_id == user.id


def _localize_builtin(tpl, user):
    """教师改动内置框架 → 本地化：脱离内置身份、归属该教师，seed_key 保留作恢复锚点。

    本地化后 `ensure_plan_frameworks` 按 seed_key 判重会认这套已存在、不再覆盖教师的改动，
    而没被改过的仍能在版本升级时补种；想回到出厂内容走「恢复内置」接口。
    """
    tpl.is_builtin = False
    tpl.owner_id = user.id
    # 瞬时属性：让本次保存的回复能说清「这套原本是内置的」，避免教师误以为自己改坏了系统模板
    tpl._just_localized = True


def _get_own_template(user, tid, deny_builtin=False):
    tpl = db.session.get(PlanTemplate, tid)
    if not tpl:
        return None, (jsonify({'message': '模板不存在'}), 404)
    if tpl.is_builtin:
        # v7.45 起内置框架不再冻结（旧口径是一律 403，教师想改只能等改代码，形成死路）：
        # 教师可直接编辑，命中即本地化；学生仍只读，其入口是「复制成我的」。
        # 删除保持拦截——出厂种子会在下次启动按 seed_key 补回，静默补回比报错更难解释。
        if not user.is_teacher():
            return None, (jsonify({'message': '系统内置框架仅教师可维护，学生请使用「复制成我的」'}), 403)
        if deny_builtin:
            return None, (jsonify({'message': '内置框架删除后会在下次启动按出厂内容补回；'
                                              '需要定制请直接编辑（编辑后即为你的本地版本），'
                                              '或用「恢复内置」回到出厂内容'}), 403)
        _localize_builtin(tpl, user)
        return tpl, None
    if tpl.owner_id != user.id:
        return None, (jsonify({'message': '只有模板创建者可以修改'}), 403)
    return tpl, None


@api_learning_bp.route('/learning/plan-templates/categories', methods=['GET'])
def api_plan_categories():
    """学习架构分类总览：五类学段 + 各分类下可见模板数"""
    user, err = _require_login()
    if err:
        return err

    framework = (request.args.get('framework') or '').strip().lower()
    q = db.session.query(PlanTemplate.category, func.count(PlanTemplate.id)) \
        .filter(or_(PlanTemplate.visibility == 'public',
                    PlanTemplate.owner_id == user.id))
    # 学习架构页只列框架模板：计数口径必须与列表的 framework=1 一致，
    # 否则分类标签显示 3 篇、点进去却是 0 篇。
    if framework in ('1', 'true'):
        q = q.filter(PlanTemplate.is_framework.is_(True))
    rows = q.group_by(PlanTemplate.category).all()
    counts = dict(rows)
    return jsonify([{
        'key': key,
        'label': PlanCategoryEnum.label(key),
        'count': counts.get(key, 0),
    } for key in PlanCategoryEnum.ALL])


def _major_index():
    """专业目录一次取齐：name → [id]（用于判同名是否唯一）、id → name、id → 课程数。

    规划仓的映射回显与同名建议都读它，避免逐行查专业再数课程（N+1）。"""
    by_name, names = {}, {}
    for mid, mname in Major.query.with_entities(Major.id, Major.name).all():
        by_name.setdefault(mname, []).append(mid)
        names[mid] = mname
    courses = dict(db.session.query(Course.major_id, func.count(Course.id))
                   .group_by(Course.major_id).all())
    return by_name, names, courses


def _resolve_major(raw):
    """把传进来的 major_id 归一成 (Major 或 None, 错误文案)；留空表示不映射/解绑。"""
    if raw is None or raw == '' or raw == 0 or raw == '0':
        return None, None
    try:
        mid = int(raw)
    except (TypeError, ValueError):
        return None, '专业须为整数或留空'
    major = db.session.get(Major, mid)
    if not major:
        return None, '所选专业不存在'
    return major, None


@api_learning_bp.route('/learning/plan-templates/subjects', methods=['GET'])
def api_plan_subjects():
    """学科/专业目录：内置 + 我的自建，按分类筛选并带模板数

    v7.47 起附带与教学侧专业的映射（major_id/major_name/major_courses）与同名建议，
    让规划仓看得见他模块共用的那套专业/课程。"""
    user, err = _require_login()
    if err:
        return err

    category = _normalize_category(request.args.get('category'))
    rows = PlanSubject.query.filter(
        PlanSubject.category == category,
        or_(PlanSubject.owner_id.is_(None), PlanSubject.owner_id == user.id),
    ).order_by(PlanSubject.is_builtin.desc(), PlanSubject.id).all()

    framework = (request.args.get('framework') or '').strip().lower()
    cnt_q = db.session.query(PlanTemplate.subject_id, func.count(PlanTemplate.id)) \
        .filter(PlanTemplate.subject_id.isnot(None),
                or_(PlanTemplate.visibility == 'public',
                    PlanTemplate.owner_id == user.id))
    if framework in ('1', 'true'):
        cnt_q = cnt_q.filter(PlanTemplate.is_framework.is_(True))
    counts = dict(cnt_q.group_by(PlanTemplate.subject_id).all())

    by_name, major_names, major_courses = _major_index()
    out = []
    for s in rows:
        # 同名只对应一个专业才给建议：major.name 仅在 department_id 内唯一，
        # 多个同名不猜归属，交人工绑定。
        cand = by_name.get(s.name) or []
        suggested = cand[0] if len(cand) == 1 else None
        mapped = bool(s.major_id)
        out.append({
            'id': s.id,
            'name': s.name,
            'category': s.category,
            'is_builtin': bool(s.is_builtin),
            'is_mine': bool(s.owner_id and s.owner_id == user.id),
            'templates_count': counts.get(s.id, 0),
            'major_id': s.major_id,
            'major_name': major_names.get(s.major_id) if mapped else None,
            'major_courses': major_courses.get(s.major_id, 0) if mapped else 0,
            'suggested_major_id': None if mapped else suggested,
            'suggested_major_name': major_names.get(suggested) if (suggested and not mapped) else None,
        })
    return jsonify(out)


@api_learning_bp.route('/learning/plan-templates/subjects', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_subject_create():
    """自行添加学科/专业：同一分类下名称唯一，归创建者所有

    可带 major_id 手工指向教学侧专业；不指定时按同名自动关联（仅唯一同名），
    让自我学习/考试侧已有的专业立即在规划仓里接上。"""
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    name = (str(data.get('name') or '')).strip()
    if not name:
        return jsonify({'message': '学科名称不能为空'}), 400
    if len(name) > 50:
        return jsonify({'message': '学科名称长度不能超过 50 字符'}), 400
    category = _normalize_category(data.get('category'))
    if PlanSubject.query.filter_by(category=category, name=name).first():
        return jsonify({'message': '该分类下已有同名学科'}), 400

    major, merr = _resolve_major(data.get('major_id'))
    if merr:
        return jsonify({'message': merr}), 400
    if not major and data.get('major_id') in (None, '', 0, '0'):
        cand = Major.query.filter_by(name=name).all()
        if len(cand) == 1:
            # 多个同名专业不猜归属，保持无映射由用户自己在列表里绑
            major = cand[0]

    subj = PlanSubject(name=name, category=category, owner_id=user.id,
                       major_id=major.id if major else None)
    db.session.add(subj)
    db.session.commit()
    return jsonify({
        'id': subj.id, 'name': subj.name, 'category': subj.category,
        'is_builtin': False, 'is_mine': True, 'templates_count': 0,
        'major_id': subj.major_id,
        'major_name': major.name if major else None,
        'major_courses': Course.query.filter_by(major_id=subj.major_id).count() if subj.major_id else 0,
        'suggested_major_id': None, 'suggested_major_name': None,
        'message': '学科已添加' + (f'，已关联专业「{major.name}」' if major else ''),
    }), 201


@api_learning_bp.route('/learning/plan-templates/subjects/<int:sid>/major', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_subject_bind_major(sid):
    """绑定/解绑教学侧专业（v7.47 主数据映射）

    权限跟“谁能动这个学科”一致：自建学科仅本人，内置学科仅教师。"""
    user, err = _require_login()
    if err:
        return err

    subj = db.session.get(PlanSubject, sid)
    if not subj:
        return jsonify({'message': '学科不存在'}), 404
    if subj.owner_id is None:
        if not user.is_teacher():
            return jsonify({'message': '内置学科的专业映射只能由教师调整'}), 403
    elif subj.owner_id != user.id:
        return jsonify({'message': '只能调整自己添加的学科'}), 403

    data = request.get_json(silent=True) or {}
    major, merr = _resolve_major(data.get('major_id'))
    if merr:
        return jsonify({'message': merr}), 400

    subj.major_id = major.id if major else None
    db.session.commit()
    return jsonify({
        'id': subj.id, 'major_id': subj.major_id,
        'major_name': major.name if major else None,
        'major_courses': Course.query.filter_by(major_id=subj.major_id).count() if subj.major_id else 0,
        'message': (f'已关联专业「{major.name}」' if major else '已解除专业关联'),
    })


@api_learning_bp.route('/learning/plan-templates/subjects/<int:sid>', methods=['DELETE'])
def api_plan_subject_delete(sid):
    """删除自建学科：内置不可删；仍挂模板时拒绝，避免目录悬挂"""
    user, err = _require_login()
    if err:
        return err

    subj = db.session.get(PlanSubject, sid)
    if not subj:
        return jsonify({'message': '学科不存在'}), 404
    if subj.is_builtin or subj.owner_id != user.id:
        return jsonify({'message': '只能删除自己添加的学科'}), 403
    used = PlanTemplate.query.filter_by(subject_id=subj.id).count()
    if used:
        return jsonify({'message': f'该学科下还有 {used} 个模板，先移走或删除模板'}), 400

    db.session.delete(subj)
    db.session.commit()
    return jsonify({'message': '学科已删除'})


@api_learning_bp.route('/learning/plan-templates/catalog', methods=['GET'])
def api_plan_catalog():
    """专业课程库：全量专业 → 课程（含章节/知识点规模），供规划仓左侧选材"""
    user, err = _require_login()
    if err:
        return err

    kw = (request.args.get('q') or '').strip()
    courses = Course.query.order_by(Course.name).all()
    if kw:
        like = f'%{kw}%'
        courses = [c for c in courses if kw in (c.name or '')]

    chapter_rows = db.session.query(Chapter.course_id, func.count(Chapter.id)) \
        .group_by(Chapter.course_id).all()
    chapter_count = dict(chapter_rows)
    kp_rows = db.session.query(Chapter.course_id, func.count(KnowledgePoint.id)) \
        .join(KnowledgePoint, KnowledgePoint.chapter_id == Chapter.id) \
        .filter(KnowledgePoint.status == 'active') \
        .group_by(Chapter.course_id).all()
    kp_count = dict(kp_rows)

    by_major = defaultdict(list)
    for c in courses:
        by_major[c.major_id].append({
            'id': c.id, 'name': c.name, 'description': c.description,
            'credit': c.credit, 'semester': c.semester,
            'chapters_count': chapter_count.get(c.id, 0),
            'knowledge_points_count': kp_count.get(c.id, 0),
        })

    majors = Major.query.order_by(Major.name).all()
    out = []
    for m in majors:
        cl = by_major.get(m.id, [])
        if not cl:
            continue
        out.append({
            'id': m.id, 'name': m.name, 'description': m.description,
            'department_name': m.department.name if m.department else None,
            'courses': cl, 'courses_count': len(cl),
        })

    return jsonify({
        'majors': out,
        'totals': {
            'majors': len(out),
            'courses': len(courses),
            'chapters': sum(chapter_count.values()),
            'knowledge_points': sum(kp_count.values()),
        },
    })


@api_learning_bp.route('/learning/plan-templates', methods=['GET'])
def api_plan_template_list():
    """模板列表：scope=market 公开模板 / mine 我的模板 / all 两者合并"""
    user, err = _require_login()
    if err:
        return err

    scope = (request.args.get('scope') or 'market').strip()
    major_id = request.args.get('major_id', type=int)
    subject_id = request.args.get('subject_id', type=int)
    category = (request.args.get('category') or '').strip()
    framework = (request.args.get('framework') or '').strip().lower()
    tpl_type = request.args.get('type')
    kw = (request.args.get('q') or '').strip()
    page = max(int(request.args.get('page', 1) or 1), 1)
    per_page = min(max(int(request.args.get('per_page', 24) or 24), 1), 100)

    q = PlanTemplate.query
    if scope == 'mine':
        q = q.filter(PlanTemplate.owner_id == user.id)
    elif scope == 'all':
        q = q.filter(or_(PlanTemplate.visibility == 'public',
                         PlanTemplate.owner_id == user.id))
    else:
        q = q.filter(PlanTemplate.visibility == 'public')
    if major_id:
        q = q.filter(PlanTemplate.major_id == major_id)
    if subject_id:
        q = q.filter(PlanTemplate.subject_id == subject_id)
    if category in PlanCategoryEnum.ALL:
        q = q.filter(PlanTemplate.category == category)
    if framework in ('1', 'true'):
        q = q.filter(PlanTemplate.is_framework.is_(True))
    elif framework in ('0', 'false'):
        q = q.filter(PlanTemplate.is_framework.is_(False))
    if tpl_type in ('structured', 'unstructured'):
        q = q.filter(PlanTemplate.template_type == tpl_type)
    if kw:
        q = q.filter(or_(PlanTemplate.title.ilike(f'%{kw}%'),
                         PlanTemplate.description.ilike(f'%{kw}%')))

    total = q.count()
    rows = q.order_by(PlanTemplate.is_builtin.desc(),
                      PlanTemplate.use_count.desc(),
                      PlanTemplate.created_at.desc()) \
        .offset((page - 1) * per_page).limit(per_page).all()
    # 一次性把本页条目的条目行取回：既给学习架构卡片取阶段预览，
    # 也顺带消掉 _tpl_to_dict 里 len(t.items) 的 N+1 查询。
    item_map = defaultdict(list)
    ids = [t.id for t in rows]
    if ids:
        for it in PlanTemplateItem.query.filter(PlanTemplateItem.template_id.in_(ids)) \
                .order_by(PlanTemplateItem.template_id, PlanTemplateItem.order_num).all():
            item_map[it.template_id].append(it)
    return jsonify({
        'total': total, 'page': page, 'per_page': per_page,
        'items': [_tpl_to_dict(t, user, items=item_map.get(t.id, [])) for t in rows],
    })


@api_learning_bp.route('/learning/plan-templates/upload', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_upload():
    """模板附件上传：复用统一白名单与 50MB 上限，返回 stored_name 供条目引用"""
    user, err = _require_login()
    if err:
        return err
    file = request.files.get('file')
    try:
        stored, size = save_upload(file, 'plan_tpl', _UPLOAD_DIR)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    return jsonify({
        'message': '已上传',
        'file_name': stored,
        'original_name': file.filename[:200],
        'file_size': size,
        'file_url': f'/uploads/{stored}',
    }), 201


@api_learning_bp.route('/learning/plan-templates/<int:tid>', methods=['GET'])
def api_plan_template_detail(tid):
    user, err = _require_login()
    if err:
        return err
    tpl = db.session.get(PlanTemplate, tid)
    if not tpl:
        return jsonify({'message': '模板不存在'}), 404
    if tpl.visibility != 'public' and tpl.owner_id != user.id:
        return jsonify({'message': '模板不存在'}), 404
    return jsonify(_tpl_to_dict(tpl, user, with_items=True))


@api_learning_bp.route('/learning/plan-templates/<int:tid>/fork', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_fork(tid):
    """复制为我的模板：他人公开架构不改原件，一键拷贝成私有副本再调整。

    副本不带 seed_key（不是出厂行），因此不会被内置补种/恢复逻辑牵连。
    """
    user, err = _require_login()
    if err:
        return err
    tpl = db.session.get(PlanTemplate, tid)
    if not tpl:
        return jsonify({'message': '模板不存在'}), 404
    if tpl.visibility != 'public' and tpl.owner_id != user.id:
        return jsonify({'message': '模板不存在'}), 404

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip() or f'{tpl.title}（副本）'
    copy = PlanTemplate(
        title=title[:100],
        description=tpl.description,
        major_id=tpl.major_id,
        subject_id=tpl.subject_id,
        category=tpl.category,
        is_framework=bool(tpl.is_framework),
        is_builtin=False,
        template_type=tpl.template_type,
        visibility='private',
        difficulty=tpl.difficulty,
        target_hours=tpl.target_hours,
        owner_id=user.id,
    )
    db.session.add(copy)
    db.session.flush()
    for it in tpl.items:
        db.session.add(PlanTemplateItem(
            template_id=copy.id, item_type=it.item_type, title=it.title,
            course_id=it.course_id, chapter_id=it.chapter_id,
            knowledge_point_id=it.knowledge_point_id,
            url=it.url, content=it.content,
            file_name=it.file_name, file_size=it.file_size,
            required=it.required, estimated_minutes=it.estimated_minutes,
            order_num=it.order_num,
        ))
    db.session.commit()
    return jsonify({
        'message': f'已复制为「{copy.title}」，可继续调整阶段',
        'template_id': copy.id,
        'template': _tpl_to_dict(copy, user, with_items=True),
    }), 201


@api_learning_bp.route('/learning/plan-templates', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_create():
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    if not title:
        return jsonify({'message': '模板标题不能为空'}), 400
    major_id = data.get('major_id') or None
    if major_id and not db.session.get(Major, major_id):
        return jsonify({'message': '专业不存在'}), 404
    tpl_type = data.get('template_type') if data.get('template_type') in ('structured', 'unstructured') else 'structured'
    visibility = data.get('visibility') if data.get('visibility') in ('public', 'private') else 'private'
    category = _normalize_category(data.get('category'))
    is_framework = bool(data.get('is_framework'))
    try:
        subject = _resolve_plan_subject(data, category, user.id)
    except ValueError as e:
        db.session.rollback()
        return jsonify({'message': str(e)}), 400

    tpl = PlanTemplate(
        title=title[:100],
        description=(data.get('description') or '').strip() or None,
        major_id=major_id,
        subject_id=subject.id if subject else None,
        category=category,
        is_framework=is_framework,
        template_type=tpl_type,
        visibility=visibility,
        difficulty=data.get('difficulty') or 'medium',
        target_hours=int(data.get('target_hours') or 0) or None,
        owner_id=user.id,
    )
    db.session.add(tpl)
    db.session.flush()
    if 'items' in data:
        try:
            _replace_tpl_items(tpl, data.get('items') or [], framework=is_framework)
        except ValueError as e:
            db.session.rollback()
            return jsonify({'message': str(e)}), 400
    db.session.commit()
    return jsonify({'id': tpl.id, 'message': '模板已创建'}), 201


@api_learning_bp.route('/learning/plan-templates/<int:tid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_update(tid):
    user, err = _require_login()
    if err:
        return err
    tpl, err = _get_own_template(user, tid)
    if err:
        return err

    data = request.get_json(silent=True) or {}
    if 'title' in data:
        title = (data.get('title') or '').strip()
        if not title:
            return jsonify({'message': '模板标题不能为空'}), 400
        tpl.title = title[:100]
    if 'description' in data:
        tpl.description = (data.get('description') or '').strip() or None
    if 'category' in data:
        tpl.category = _normalize_category(data.get('category'))
    if 'subject_id' in data or 'subject_name' in data:
        try:
            subject = _resolve_plan_subject(data, tpl.category, user.id)
        except ValueError as e:
            db.session.rollback()
            return jsonify({'message': str(e)}), 400
        tpl.subject_id = subject.id if subject else None
    if 'is_framework' in data:
        tpl.is_framework = bool(data.get('is_framework'))
    if 'major_id' in data:
        major_id = data.get('major_id') or None
        if major_id and not db.session.get(Major, major_id):
            return jsonify({'message': '专业不存在'}), 404
        tpl.major_id = major_id
    if data.get('template_type') in ('structured', 'unstructured'):
        tpl.template_type = data['template_type']
    if data.get('visibility') in ('public', 'private'):
        tpl.visibility = data['visibility']
    if 'difficulty' in data:
        tpl.difficulty = data.get('difficulty') or 'medium'
    if 'target_hours' in data:
        tpl.target_hours = int(data.get('target_hours') or 0) or None
    if 'items' in data:
        try:
            _replace_tpl_items(tpl, data.get('items') or [], framework=bool(tpl.is_framework))
        except ValueError as e:
            db.session.rollback()
            return jsonify({'message': str(e)}), 400
    elif tpl.is_framework:
        # 只改形态、不重写条目时也要保证存量条目全是阶段/模块
        bad = PlanTemplateItem.query.filter(
            PlanTemplateItem.template_id == tpl.id,
            PlanTemplateItem.item_type != 'module').count()
        if bad:
            db.session.rollback()
            return jsonify({'message': '学习架构模板只能包含阶段/模块条目'}), 400
    db.session.commit()
    localized = getattr(tpl, '_just_localized', False)
    msg = ('已保存（内置框架已转为你的本地版本，后续启动不再覆盖，可用「恢复内置」回到出厂内容）'
           if localized else '已保存')
    return jsonify({'message': msg, 'template': _tpl_to_dict(tpl, user, with_items=True)})


@api_learning_bp.route('/learning/plan-templates/<int:tid>', methods=['DELETE'])
def api_plan_template_delete(tid):
    user, err = _require_login()
    if err:
        return err
    tpl, err = _get_own_template(user, tid, deny_builtin=True)
    if err:
        return err

    seed_key = tpl.seed_key          # 先取：行删掉后属性不可靠
    db.session.delete(tpl)
    if seed_key:
        # 删的是出厂框架（已本地化那份）：同步登记退役，否则下次启动按 seed_key
        # 查不到这一行会静默重灌一套内置，等于删了个寂寞
        from database.init_data import retire_framework_seed
        retire_framework_seed(seed_key)
    db.session.commit()
    if seed_key:
        from utils.sys_config import invalidate
        invalidate()                 # 退役名单变了，不让启动补种拿旧缓存重灌
    # 已生成的个人路径是独立副本，不随模板删除
    msg = '模板已删除，已生成的个人路径不受影响'
    if seed_key:
        msg += ('；这套出厂框架已登记退役，重启不会再自动补回'
                '（清空运营参数 plan.retired_seed_keys 可恢复）')
    return jsonify({'message': msg})


@api_learning_bp.route('/learning/plan-templates/<int:tid>/restore-builtin', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_restore_builtin(tid):
    """教师把已本地化的内置框架恢复成出厂内容：删本地行、按 seed_key 重灌。

    删除必须逐条 ORM（离线镜像靠会话事件捕获，bulk delete 会让镜像残留旧行撞唯一约束）；
    重灌后 seed_key 不变，启动补种判重时认得这套已存在，不会二次插入。
    """
    user, err = _require_login()
    if err:
        return err
    if not user.is_teacher():
        return jsonify({'message': '仅教师可恢复内置框架'}), 403
    tpl = db.session.get(PlanTemplate, tid)
    if not tpl:
        return jsonify({'message': '模板不存在'}), 404
    if not tpl.seed_key:
        return jsonify({'message': '该模板不是出厂内置框架，没有可恢复的出厂内容'}), 400
    if tpl.is_builtin:
        return jsonify({'message': '当前已是出厂内容',
                        'template': _tpl_to_dict(tpl, user, with_items=True)})

    from database.init_data import find_framework_seed, create_framework
    seed = find_framework_seed(tpl.seed_key)
    if seed is None:
        return jsonify({'message': '出厂内容已随版本调整，这套框架不再提供'}), 404
    for it in PlanTemplateItem.query.filter_by(template_id=tpl.id).all():
        db.session.delete(it)
    key = tpl.seed_key
    db.session.delete(tpl)
    db.session.flush()
    fresh = create_framework(seed)
    # 恢复出厂顺手撤掉退役登记，否则这一行以后被删也不会再补种
    from database.init_data import unretire_framework_seed
    unretire_framework_seed(key)
    db.session.commit()
    from utils.sys_config import invalidate
    invalidate()
    return jsonify({'message': '已恢复为出厂内容',
                    'template': _tpl_to_dict(fresh, user, with_items=True)})


@api_learning_bp.route('/learning/plan-templates/<int:tid>/items', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_item_add(tid):
    user, err = _require_login()
    if err:
        return err
    tpl, err = _get_own_template(user, tid)
    if err:
        return err

    data = request.get_json(silent=True) or {}
    if tpl.is_framework and (data.get('item_type') or 'course') != 'module':
        return jsonify({'message': '学习架构模板只能添加阶段/模块条目'}), 400
    max_order = db.session.query(func.max(PlanTemplateItem.order_num)) \
        .filter_by(template_id=tid).scalar() or 0
    try:
        item = _normalize_tpl_item(data, max_order + 1)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    item.template_id = tpl.id
    db.session.add(item)
    db.session.commit()
    return jsonify({'id': item.id, 'item': _tpl_item_to_dict(item), 'message': '条目已添加'}), 201


@api_learning_bp.route('/learning/plan-templates/<int:tid>/items/<int:item_id>', methods=['PUT'])
def api_plan_template_item_update(tid, item_id):
    user, err = _require_login()
    if err:
        return err
    tpl, err = _get_own_template(user, tid)
    if err:
        return err
    item = db.session.get(PlanTemplateItem, item_id)
    if not item or item.template_id != tpl.id:
        return jsonify({'message': '条目不存在'}), 404

    data = request.get_json(silent=True) or {}
    try:
        fresh = _normalize_tpl_item({**{
            'item_type': item.item_type, 'title': item.title,
            'course_id': item.course_id, 'chapter_id': item.chapter_id,
            'knowledge_point_id': item.knowledge_point_id, 'url': item.url,
            'content': item.content, 'file_name': item.file_name,
            'file_size': item.file_size, 'required': item.required,
            'estimated_minutes': item.estimated_minutes,
        }, **data}, item.order_num)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    if tpl.is_framework and fresh.item_type != 'module':
        return jsonify({'message': '学习架构模板只能包含阶段/模块条目'}), 400
    for k in ('item_type', 'title', 'course_id', 'chapter_id', 'knowledge_point_id',
              'url', 'content', 'file_name', 'file_size', 'required',
              'estimated_minutes', 'order_num'):
        setattr(item, k, getattr(fresh, k))
    db.session.commit()
    return jsonify({'message': '已更新', 'item': _tpl_item_to_dict(item)})


@api_learning_bp.route('/learning/plan-templates/<int:tid>/items/<int:item_id>', methods=['DELETE'])
def api_plan_template_item_delete(tid, item_id):
    user, err = _require_login()
    if err:
        return err
    tpl, err = _get_own_template(user, tid)
    if err:
        return err
    item = db.session.get(PlanTemplateItem, item_id)
    if not item or item.template_id != tpl.id:
        return jsonify({'message': '条目不存在'}), 404

    db.session.delete(item)
    db.session.flush()
    # 删除后重排，保持顺序号连续（唯一约束下不能留空洞）
    remain = PlanTemplateItem.query.filter_by(template_id=tid) \
        .order_by(PlanTemplateItem.order_num).all()
    for i, it in enumerate(remain, start=1):
        if it.order_num != i:
            it.order_num = -i
    db.session.flush()
    for i, it in enumerate(remain, start=1):
        it.order_num = i
    db.session.commit()
    return jsonify({'message': '条目已删除'})


def _framework_schedule(items, start, weekly_hours):
    """按「每周投入小时数」把阶段骨架排成周区间。

    只做确定性的比例排期，不猜用户每天学多久：总周数 = ceil(总分钟 / 每周分钟)，
    每阶段的结束周按累计分钟向上取整，阶段至少占 1 周。前端生成向导用同一算法
    做实时预览，所以这里的边界（含开始/结束日期）必须保持一致。
    """
    total_minutes = sum((i.estimated_minutes or 0) for i in items)
    per_week = max(1, int(weekly_hours)) * 60
    stages = []
    cum = 0
    prev_end_week = 0
    for it in items:
        cum += it.estimated_minutes or 0
        end_week = max(prev_end_week + 1, int(math.ceil(cum / per_week)) if cum else prev_end_week + 1)
        stages.append({
            'title': _tpl_item_title(it),
            'hours': round((it.estimated_minutes or 0) / 60, 1),
            'start_week': prev_end_week + 1,
            'end_week': end_week,
            'start_date': (start + timedelta(weeks=prev_end_week)).isoformat(),
            'end_date': (start + timedelta(weeks=end_week) - timedelta(days=1)).isoformat(),
        })
        prev_end_week = end_week
    weeks = prev_end_week or 1
    return {
        'start_date': start.isoformat(),
        'end_date': (start + timedelta(weeks=weeks) - timedelta(days=1)).isoformat(),
        'weeks': weeks,
        'weekly_hours': int(weekly_hours),
        'total_hours': round(total_minutes / 60, 1),
        'stages': stages,
    }


@api_learning_bp.route('/learning/plan-templates/ai-draft', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_template_ai_draft():
    """AI 生成学习架构草稿：只回阶段骨架，前端放进编辑器预览后再保存。

    刻意不直接落库：AI 给的是起手式，用户必须能改名/调时长/删阶段再决定是否保存，
    否则一次不满意的调用会凭空多出一套模板，还要手工删。
    """
    user, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    subject = str(data.get('subject') or '').strip()[:60]
    if not subject:
        return jsonify({'message': '请填写学科或学习主题'}), 400
    category = _normalize_category(data.get('category'))
    level = str(data.get('level') or '').strip()[:40]
    goal = str(data.get('goal') or '').strip()[:500]
    extra = str(data.get('extra') or '').strip()[:300]
    try:
        weeks = 8 if data.get('weeks') in (None, '') else int(data.get('weeks'))
        weekly_hours = 10 if data.get('weekly_hours') in (None, '') else int(data.get('weekly_hours'))
    except (TypeError, ValueError):
        return jsonify({'message': '周期与每周投入必须是整数'}), 400
    if not (1 <= weeks <= 104) or not (1 <= weekly_hours <= 60):
        return jsonify({'message': '周期需在 1-104 周、每周投入需在 1-60 小时之间'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    try:
        from ai_service.services import ai_draft_framework
        draft, source = ai_draft_framework(
            db.session, subject=subject,
            category_label=PlanCategoryEnum.label(category),
            level=level, weeks=weeks, weekly_hours=weekly_hours,
            goal=goal, extra=extra,
        )
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 生成学习架构失败')
        log_ai_usage(user.id, 'plan_draft', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    if source == 'ai':
        charge_ai_quota(user)
        log_ai_usage(user.id, 'plan_draft', 'success', (time.perf_counter() - t0) * 1000)
    else:
        # 降级不扣额度：用户拿到的是内置骨架，不应为没发生的 AI 调用买单
        log_ai_usage(user.id, 'plan_draft', 'degraded', (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({
        'draft': draft, 'source': source,
        'message': 'AI 已生成阶段骨架，已放入编辑器，请按需调整后保存'
        if source == 'ai' else 'AI 暂不可用，已用内置骨架生成，可自行调整后保存',
    })


@api_learning_bp.route('/learning/plan-templates/ai-items', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_template_ai_items():
    """新建/编辑模板时 AI 生成条目：架构给阶段骨架，素材模板给学习条目。

    只返回条目，不落库也不改当前模板；前端决定追加还是覆盖，用户保存才生效。
    """
    user, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip()[:100]
    subject = str(data.get('subject') or title).strip()[:80]
    if not subject:
        return jsonify({'message': '请先填写模板标题或学习主题'}), 400
    description = str(data.get('description') or '').strip()[:500]
    is_framework = bool(data.get('is_framework'))
    try:
        count = 6 if data.get('count') in (None, '') else int(data.get('count'))
        weekly_hours = 10 if data.get('weekly_hours') in (None, '') else int(data.get('weekly_hours'))
    except (TypeError, ValueError):
        return jsonify({'message': '条目数量与每周投入必须是整数'}), 400
    if not (3 <= count <= 10):
        return jsonify({'message': '生成条目数量需在 3-10 之间'}), 400
    if not (1 <= weekly_hours <= 60):
        return jsonify({'message': '每周投入需在 1-60 小时之间'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    try:
        from ai_service.services import ai_draft_template_items
        payload, source = ai_draft_template_items(
            db.session, subject=subject, title=title, description=description,
            is_framework=is_framework, count=count, weekly_hours=weekly_hours,
        )
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 生成模板条目失败')
        log_ai_usage(user.id, 'plan_items', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    if source == 'ai':
        charge_ai_quota(user)
        log_ai_usage(user.id, 'plan_items', 'success', (time.perf_counter() - t0) * 1000)
    else:
        log_ai_usage(user.id, 'plan_items', 'degraded', (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({
        'items': payload.get('items') or [], 'source': source,
        'message': 'AI 已生成条目，确认后保存模板'
        if source == 'ai' else 'AI 暂不可用，已用内置条目骨架，可自行调整',
    })


@api_learning_bp.route('/learning/plan-templates/ai-refine', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_template_ai_refine():
    """AI 改写单个条目：只回结果，由前端预览后决定是否替换该条。"""
    user, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    subject = str(data.get('subject') or '').strip()[:80]
    item = data.get('item')
    instruction = str(data.get('instruction') or '').strip()[:300]
    if not isinstance(item, dict) or not (item.get('title') or item.get('content')):
        return jsonify({'message': '没有可调整的条目'}), 400
    if not instruction:
        return jsonify({'message': '请填写希望 AI 怎么调整'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    try:
        from ai_service.services import ai_refine_item
        payload, source = ai_refine_item(
            db.session, subject=subject, item=item, instruction=instruction)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 改写模板条目失败')
        log_ai_usage(user.id, 'plan_refine', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    if source == 'ai':
        charge_ai_quota(user)
        log_ai_usage(user.id, 'plan_refine', 'success', (time.perf_counter() - t0) * 1000)
    else:
        log_ai_usage(user.id, 'plan_refine', 'degraded', (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({'item': payload.get('item'), 'source': source})


@api_learning_bp.route('/learning/plan-templates/ai-revise', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_template_ai_revise():
    """按一句话要求整体调整模板条目：返回新清单，前端预览后再覆盖编辑器。"""
    user, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    subject = str(data.get('subject') or '').strip()[:80]
    items = data.get('items')
    instruction = str(data.get('instruction') or '').strip()[:300]
    if not isinstance(items, list) or not items:
        return jsonify({'message': '没有可调整的条目'}), 400
    if not instruction:
        return jsonify({'message': '请填写希望 AI 怎么调整'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    try:
        from ai_service.services import ai_revise_items
        payload, source = ai_revise_items(
            db.session, subject=subject, items=items, instruction=instruction)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 调整模板条目失败')
        log_ai_usage(user.id, 'plan_revise', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    if source == 'ai':
        charge_ai_quota(user)
        log_ai_usage(user.id, 'plan_revise', 'success', (time.perf_counter() - t0) * 1000)
    else:
        log_ai_usage(user.id, 'plan_revise', 'degraded', (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({
        'items': payload.get('items') or [], 'source': source,
        'message': 'AI 已给出调整后的清单，确认后应用到编辑器'
        if source == 'ai' else 'AI 暂不可用，已按关键词做保守调整',
    })


@api_learning_bp.route('/learning/plan-templates/ai-review', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_plan_template_ai_review():
    """AI 体检学习架构：检查阶段递进、时间可行性与练习/复盘缺口。"""
    user, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    subject = str(data.get('subject') or '').strip()[:60]
    weekly_hours = data.get('weekly_hours')
    if weekly_hours not in (None, ''):
        try:
            weekly_hours = int(weekly_hours)
        except (TypeError, ValueError):
            return jsonify({'message': '每周投入必须是整数'}), 400
        if not (1 <= weekly_hours <= 80):
            return jsonify({'message': '每周投入需在 1-80 小时之间'}), 400
    else:
        weekly_hours = None

    stages = data.get('stages')
    tid = data.get('template_id')
    if tid:
        tpl = db.session.get(PlanTemplate, tid)
        if not tpl or (tpl.visibility != 'public' and tpl.owner_id != user.id):
            return jsonify({'message': '模板不存在'}), 404
        stages = [{
            'title': _tpl_item_title(i), 'content': i.content or '',
            'estimated_minutes': i.estimated_minutes or 60,
            'required': bool(i.required),
        } for i in tpl.items]
        if not subject:
            subject = (tpl.subject.name if tpl.subject else tpl.title)
    if not isinstance(stages, list) or not stages:
        return jsonify({'message': '没有可检查的阶段'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    t0 = time.perf_counter()
    try:
        from ai_service.services import ai_review_framework
        review, source = ai_review_framework(
            db.session, subject=subject, stages=stages, weekly_hours=weekly_hours)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    except Exception:
        logger.exception('AI 学习架构体检失败')
        log_ai_usage(user.id, 'plan_review', 'fail', (time.perf_counter() - t0) * 1000)
        db.session.commit()
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500

    if source == 'ai':
        charge_ai_quota(user)
        log_ai_usage(user.id, 'plan_review', 'success', (time.perf_counter() - t0) * 1000)
    else:
        log_ai_usage(user.id, 'plan_review', 'degraded', (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({'review': review, 'source': source})


@api_learning_bp.route('/learning/plan-templates/<int:tid>/use', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_plan_template_use(tid):
    """一键使用模板：复制条目为我的个人学习路径（独立副本，后续改动互不影响）"""
    user, err = _require_login()
    if err:
        return err
    tpl = db.session.get(PlanTemplate, tid)
    if not tpl:
        return jsonify({'message': '模板不存在'}), 404
    if tpl.visibility != 'public' and tpl.owner_id != user.id:
        return jsonify({'message': '模板不存在'}), 404
    if not tpl.items:
        return jsonify({'message': '模板还没有条目，无法生成学习路径'}), 400

    data = request.get_json(silent=True) or {}
    major_id = data.get('major_id') or tpl.major_id
    if not major_id and tpl.is_framework:
        # 学习架构跨学段通用（中学/小学/社会/考证），不强绑真实专业：
        # 复用自我学习的「自由学习空间」作命名容器，考试侧按 origin 标记分组可见
        major = Major.query.filter_by(name=SELF_LEARN_MAJOR_NAME).first()
        if not major:
            major = Major(name=SELF_LEARN_MAJOR_NAME[:50],
                          description=SELF_LEARN_DESC_FRAMEWORK)
            db.session.add(major)
            db.session.flush()
        major_id = major.id
    if not major_id:
        return jsonify({'message': '该模板未指定专业，请先选择所属专业'}), 400
    if not db.session.get(Major, major_id):
        return jsonify({'message': '专业不存在'}), 404

    # 学习架构的生成向导可带「开始日期 + 每周投入」：有这两项就落成带起止日期的
    # 可执行计划；没带则保持原来的纯骨架草稿，不擅自替用户排期。
    weekly_hours = data.get('weekly_hours')
    if weekly_hours not in (None, ''):
        try:
            weekly_hours = int(weekly_hours)
        except (TypeError, ValueError):
            return jsonify({'message': '每周投入小时数必须是整数'}), 400
        if not (1 <= weekly_hours <= 80):
            return jsonify({'message': '每周投入小时数需在 1-80 之间'}), 400
    else:
        weekly_hours = None
    start_date = None
    if data.get('start_date'):
        try:
            start_date = _parse_plan_date(data.get('start_date'))
        except (TypeError, ValueError):
            return jsonify({'message': '开始日期格式应为 YYYY-MM-DD'}), 400
    # v7.36 生成向导可只排必修：选修阶段仍属架构骨架，但不必强制进入个人计划；
    # 排期与节点必须用同一份 use_items，否则预览周数和实际节点会对不上。
    include_optional = data.get('include_optional')
    include_optional = True if include_optional is None else bool(include_optional)
    use_items = [it for it in tpl.items if include_optional or it.required]
    if not use_items:
        return jsonify({'message': '该架构只有选修阶段，请选择“包含选修”或先补充必修阶段'}), 400
    schedule = None
    if tpl.is_framework and weekly_hours:
        schedule = _framework_schedule(use_items, start_date or local_today(), weekly_hours)

    title = (data.get('title') or '').strip() or tpl.title
    # 同专业下标题+版本唯一：撞名时追加时间戳，不覆盖已有路径
    if LearningPath.query.filter_by(major_id=major_id, title=title[:100], version='v1').first():
        title = f'{title[:80]} {fmt_local(utcnow(), "%m-%d %H:%M")}'

    desc = tpl.description
    if tpl.is_framework:
        tag = ' · '.join(x for x in (
            PlanCategoryEnum.label(tpl.category),
            tpl.subject.name if tpl.subject else None) if x)
        desc = f'【学习架构 · {tag}】{desc or ""}'.strip()
        if schedule:
            desc = (f'{desc}\n计划：{schedule["start_date"]} 开始 · 每周 {weekly_hours} 小时'
                    f' · 约 {schedule["weeks"]} 周完成（{schedule["end_date"]}）').strip()

    path = LearningPath(
        major_id=major_id, title=title[:100],
        description=desc,
        start_date=date.fromisoformat(schedule['start_date']) if schedule else None,
        target_end_date=date.fromisoformat(schedule['end_date']) if schedule else None,
        target_hours=int(math.ceil(schedule['total_hours'])) if schedule else tpl.target_hours,
        difficulty=tpl.difficulty or 'medium',
        creator_id=user.id,
        status='draft',
    )
    db.session.add(path)
    db.session.flush()

    node_ids = []
    for idx, it in enumerate(use_items, start=1):
        node = LearningPathNode(
            path_id=path.id, node_type=it.item_type,
            knowledge_point_id=it.knowledge_point_id,
            chapter_id=it.chapter_id, course_id=it.course_id,
            title=it.title, url=it.url, content=it.content,
            file_name=it.file_name, file_size=it.file_size,
            order_num=idx,
            role='core' if it.required else 'elective',
            estimated_minutes=it.estimated_minutes or 60,
        )
        db.session.add(node)
        db.session.flush()
        node_ids.append(node.id)

    db.session.add(UserPathEnrollment(
        user_id=user.id, path_id=path.id,
        total_count=len(node_ids),
        current_node_id=node_ids[0] if node_ids else None,
    ))
    tpl.use_count = (tpl.use_count or 0) + 1
    db.session.commit()
    return jsonify({
        'message': '已生成学习路径并加入我的学习路径',
        'path_id': path.id,
        'nodes_count': len(node_ids),
        'schedule': schedule,
    }), 201


# ── 用户选课与节点进度 ─────────────────────────────────────────────

@api_learning_bp.route('/learning/paths/enrollments/mine', methods=['GET'])
def api_my_enrollments():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    enrs = UserPathEnrollment.query.filter_by(user_id=user.id) \
        .order_by(UserPathEnrollment.enrolled_at.desc()).all()
    out = []
    for e in enrs:
        if not e.path:
            continue
        d = _path_to_dict(e.path, e, user.id)
        d['enrollment_id'] = e.id
        d['my_enrollment'] = {
            'status': e.status,
            'completed_count': e.completed_count or 0,
            'total_count': e.total_count or 0,
            'current_node_id': e.current_node_id,
            'enrolled_at': iso_local(e.enrolled_at),
        }
        out.append(d)
    return jsonify(out)


@api_learning_bp.route('/learning/paths/<int:path_id>/enrollments', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_path_enroll(path_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    path = db.session.get(LearningPath, path_id)
    if not path:
        return jsonify({'message': '学习路径不存在'}), 404
    # 未发布路径仅创建者本人可加入（自己的草稿随时可以学）
    if path.status != 'published' and path.creator_id != user.id:
        return jsonify({'message': '该路径未发布，暂不可加入'}), 400

    existing = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=path_id).first()
    if existing:
        if existing.status == 'abandoned':
            existing.status = 'active'
            db.session.commit()
            return jsonify({'id': existing.id, 'message': '已重新加入'})
        return jsonify({'id': existing.id, 'message': '已加入该路径', 'idempotent': True})

    enr = _enroll_creator(path, user.id)
    db.session.commit()
    return jsonify({'id': enr.id, 'message': '加入成功'})


@api_learning_bp.route('/learning/paths/<int:path_id>/abandon', methods=['POST'])
def api_path_abandon(path_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    enr = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=path_id).first()
    if not enr:
        return jsonify({'message': '未加入该路径'}), 404
    enr.status = 'abandoned'
    db.session.commit()
    return jsonify({'message': '已退出该路径'})


@api_learning_bp.route('/learning/enrollments/<int:eid>/progress', methods=['GET'])
def api_enrollment_progress(eid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    enr = db.session.get(UserPathEnrollment, eid)
    if not enr or enr.user_id != user.id:
        return jsonify({'message': '选课记录不存在'}), 404

    progs = {p.node_id: p for p in
             UserNodeProgress.query.filter_by(user_id=user.id, path_id=enr.path_id).all()}
    nodes = LearningPathNode.query.filter_by(path_id=enr.path_id) \
        .order_by(LearningPathNode.order_num).all()

    extras = _node_kp_extras(user.id, [n.knowledge_point_id for n in nodes])
    return jsonify({
        'enrollment': {
            'id': enr.id, 'path_id': enr.path_id, 'status': enr.status,
            'completed_count': enr.completed_count or 0,
            'total_count': enr.total_count or 0,
            'current_node_id': enr.current_node_id,
            'enrolled_at': iso_local(enr.enrolled_at),
        },
        'nodes': [_node_to_dict(n, progs.get(n.id), extras) for n in nodes],
    })


@api_learning_bp.route('/learning/enrollments/<int:eid>/nodes/<int:node_id>/progress', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_node_progress(eid, node_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    enr = db.session.get(UserPathEnrollment, eid)
    if not enr or enr.user_id != user.id:
        return jsonify({'message': '选课记录不存在'}), 404
    node = db.session.get(LearningPathNode, node_id)
    if not node or node.path_id != enr.path_id:
        return jsonify({'message': '节点不属于该学习路径'}), 400

    data = request.get_json(silent=True) or {}
    status = data.get('status', '')
    if status not in _PROGRESS_STATUSES:
        return jsonify({'message': '无效的节点状态'}), 400
    try:
        time_spent = max(int(data.get('time_spent_sec', 0) or 0), 0)
    except (TypeError, ValueError):
        time_spent = 0

    _apply_node_status(user, enr, node, status, time_spent)
    db.session.commit()
    return jsonify({
        'message': '进度已更新',
        'node_status': status,
        'completed_count': enr.completed_count,
        'total_count': enr.total_count,
        'current_node_id': enr.current_node_id,
        'enrollment_status': enr.status,
    })


def _apply_node_status(user, enr, node, status, time_spent=0):
    """节点状态流转核心（供手动进度更新与小测通过自动置掌握共用）：
    写 UserNodeProgress、重算选课进度与 current/completed 状态；
    status=mastered 时联动知识点掌握度抬升、计划任务自动核销与打卡。不 commit。
    """
    now = utcnow()
    prog = UserNodeProgress.query.filter_by(user_id=user.id, node_id=node.id).first()
    if not prog:
        prog = UserNodeProgress(user_id=user.id, path_id=enr.path_id, node_id=node.id)
        db.session.add(prog)
    prog.status = status
    if status == 'in_progress':
        prog.started_at = prog.started_at or now
    elif status == 'mastered':
        prog.started_at = prog.started_at or now
        prog.mastered_at = now
    else:  # not_started 重置 / skipped 跳过
        prog.mastered_at = None
    if time_spent > 0:
        prog.time_spent_sec = (prog.time_spent_sec or 0) + time_spent
    prog.attempts_count = (prog.attempts_count or 0) + 1
    db.session.flush()

    # 以 DB 实况重算选课进度（避免增量维护的并发误差）
    mastered_ids = {p.node_id for p in UserNodeProgress.query.filter_by(
        user_id=user.id, path_id=enr.path_id, status='mastered').all()}
    enr.completed_count = len(mastered_ids)
    all_nodes = LearningPathNode.query.filter_by(path_id=enr.path_id) \
        .order_by(LearningPathNode.order_num).all()
    next_node = next((n for n in all_nodes if n.id not in mastered_ids), None)
    enr.current_node_id = next_node.id if next_node else None
    just_completed = False
    if not next_node and all_nodes:
        if enr.status != 'completed':
            enr.status = 'completed'
            enr.completed_at = now
            just_completed = True
    elif enr.status == 'completed':
        enr.status = 'active'
        enr.completed_at = None

    # 掌握联动：节点掌握的知识点抬到已掌握线，并尝试自动核销计划任务
    if status == 'mastered' and node.knowledge_point_id:
        eng.bump_mastery_floor(user.id, node.knowledge_point_id, eng.MASTERED_LEVEL)
        eng.auto_complete_tasks(user.id, kp_ids=[node.knowledge_point_id])
        eng.touch_checkin(user.id, minutes=max(1, round((time_spent or 0) / 60)))
    if just_completed:
        # 路径首次全部掌握：发放「首程抵达」徽章（幂等，静默降级）
        eng.grant_learning_badges(user.id)
    return just_completed


# ── 知识图谱查询 ───────────────────────────────────────────────────

def _my_kp_ids(user_id):
    """「我的知识点」唯一口径：掌握度记录 ∪ 我写过的笔记 ∪ 我沉淀过资料的知识点。

    v7.51 抽成单一来源：此前这个集合只在 my-knowledge 里内联算了一份，图谱接口
    的 mine=1 只叠加字段不过滤，于是同一页出现「共 5 个知识点」与「25 个知识点」
    两个数（真库实测：knowledge_mastery/user_kp_note 均 0 行，5 个来自资料，
    25 个是整个专业的存量节点）—— 用户看到的是同一个页面的两个互相打脸的口径。
    """
    ids = {m.knowledge_point_id for m in KnowledgeMastery.query.filter_by(user_id=user_id).all()}
    ids |= {n.knowledge_point_id for n in UserKpNote.query.filter_by(user_id=user_id).all()}
    ids |= {r[0] for r in db.session.query(StudyMaterial.knowledge_point_id).filter(
        StudyMaterial.user_id == user_id,
        StudyMaterial.status == 'active',
        StudyMaterial.knowledge_point_id.isnot(None)).distinct().all()}
    return ids


@api_learning_bp.route('/learning/knowledge-graph', methods=['GET'])
def api_knowledge_graph():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    path_id = request.args.get('path_id', type=int)
    major_id = request.args.get('major_id', type=int)

    if path_id:
        path = db.session.get(LearningPath, path_id)
        if not path:
            return jsonify({'message': '学习路径不存在'}), 404
        enrollment = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=path_id).first()
        if not _can_view_path(path, user.id, enrollment):
            return jsonify({'message': '该路径未公开，无法查看'}), 403
        kp_ids = {n.knowledge_point_id for n in path.nodes
                  if n.node_type == 'knowledge_point' and n.knowledge_point_id}
    elif major_id:
        kp_ids = {row[0] for row in db.session.query(KnowledgePoint.id)
                  .join(Chapter, KnowledgePoint.chapter_id == Chapter.id)
                  .join(Course, Chapter.course_id == Course.id)
                  .filter(Course.major_id == major_id,
                          KnowledgePoint.status == 'active').all()}
    else:
        return jsonify({'message': '请提供 major_id 或 path_id'}), 400

    # mine=1：为节点叠加当前用户掌握度/笔记/着色信息（个人掌握地图）
    # only_mine=1：把范围收敛到「我的知识点」，与本页顶部计数同口径；不带则维持
    # 全专业拓扑（教师端/图谱视图仍要看完整关系网，不能被个人口径截断）
    mine = request.args.get('mine') in ('1', 'true', 'True')
    mine_ids = _my_kp_ids(user.id) if mine else set()
    scope_total = len(kp_ids)
    if mine and request.args.get('only_mine') in ('1', 'true', 'True'):
        kp_ids = kp_ids & mine_ids

    def _payload(node_list, edge_list):
        return jsonify({
            'nodes': node_list, 'edges': edge_list,
            'total': scope_total,          # 所选范围（专业/路径）的知识点总数
            'mine_total': len(mine_ids),   # 我名下有资产的知识点总数
        })

    if not kp_ids:
        return _payload([], [])

    kps = KnowledgePoint.query.filter(KnowledgePoint.id.in_(kp_ids)).all()
    edges = KnowledgeEdge.query.filter(
        KnowledgeEdge.source_id.in_(kp_ids),
        KnowledgeEdge.target_id.in_(kp_ids)).all()

    now = utcnow() if mine else None
    mmap = nmap = None
    if mine:
        mmap = {m.knowledge_point_id: m for m in KnowledgeMastery.query.filter_by(user_id=user.id).all()}
        nmap = {n.knowledge_point_id for n in UserKpNote.query.filter_by(user_id=user.id).all()}

    def _node_extra(kp):
        if not mine:
            return {}
        m = mmap.get(kp.id)
        raw = (m.level if m else 0) or 0.0
        shown = eng.decayed_level(raw, m.last_verified_at if m else None, now)
        return {
            'mastery': shown,
            'mastery_raw': round(raw, 1),
            'level_status': ('mastered' if shown >= eng.MASTERED_LEVEL else
                             'learning' if shown > 0 else 'untouched'),
            'decay_risk': raw >= eng.DECAY_RISK_RAW and shown < eng.DECAY_RISK_SHOWN,
            'has_note': kp.id in nmap,
            'is_mine': kp.id in mine_ids,
        }

    return _payload([
        dict({
            'id': kp.id, 'name': kp.name, 'description': kp.description,
            'difficulty': kp.difficulty, 'chapter_id': kp.chapter_id,
            'chapter_name': kp.chapter.name if kp.chapter else None,
        }, **_node_extra(kp)) for kp in kps
    ], [{
        'id': e.id, 'source': e.source_id, 'target': e.target_id,
        'relation_type': e.relation_type, 'weight': e.weight,
    } for e in edges])


# ── 学习资源 CRUD（登录可读写，全民共建） ──────────────────────────

@api_learning_bp.route('/learning/resources', methods=['GET'])
def api_resource_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    kp_id = request.args.get('knowledge_point_id', type=int)
    chapter_id = request.args.get('chapter_id', type=int)
    if not kp_id and not chapter_id:
        return jsonify({'message': '请提供 knowledge_point_id 或 chapter_id'}), 400

    q = LearningResource.query
    if kp_id:
        q = q.filter(LearningResource.knowledge_point_id == kp_id)
    if chapter_id:
        q = q.filter(LearningResource.chapter_id == chapter_id)

    resources = q.order_by(LearningResource.order_num, LearningResource.id).all()
    return jsonify([{
        'id': r.id, 'title': r.title, 'type': r.type, 'content': r.content,
        'url': r.url, 'knowledge_point_id': r.knowledge_point_id,
        'chapter_id': r.chapter_id, 'order_num': r.order_num,
    } for r in resources])


@api_learning_bp.route('/learning/resources', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_resource_create():
    user, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    r_type = data.get('type', 'text')
    kp_id = data.get('knowledge_point_id')
    chapter_id = data.get('chapter_id')
    if not title:
        return jsonify({'message': '资源标题不能为空'}), 400
    if r_type not in _RESOURCE_TYPES:
        return jsonify({'message': '无效的资源类型'}), 400
    if not kp_id and not chapter_id:
        return jsonify({'message': '资源必须挂到知识点或章节'}), 400
    if kp_id and not db.session.get(KnowledgePoint, kp_id):
        return jsonify({'message': '知识点不存在'}), 404
    if chapter_id and not db.session.get(Chapter, chapter_id):
        return jsonify({'message': '章节不存在'}), 404

    res = LearningResource(
        title=title[:120], type=r_type,
        content=(data.get('content') or '').strip() or None,
        url=(data.get('url') or '').strip() or None,
        knowledge_point_id=kp_id, chapter_id=chapter_id,
        creator_id=user.id,
        order_num=int(data.get('order_num', 0) or 0),
    )
    db.session.add(res)
    db.session.commit()
    return jsonify({'id': res.id, 'message': '创建成功'})


@api_learning_bp.route('/learning/resources/<int:res_id>', methods=['PUT'])
def api_resource_update(res_id):
    user, err = _require_login()
    if err:
        return err

    res = db.session.get(LearningResource, res_id)
    if not res:
        return jsonify({'message': '资源不存在'}), 404

    data = request.get_json(silent=True) or {}
    for k in ('title', 'type', 'content', 'url', 'order_num'):
        if k in data:
            setattr(res, k, data[k])
    if 'type' in data and data['type'] not in _RESOURCE_TYPES:
        return jsonify({'message': '无效的资源类型'}), 400
    db.session.commit()
    return jsonify({'message': '已更新'})


@api_learning_bp.route('/learning/resources/<int:res_id>', methods=['DELETE'])
def api_resource_delete(res_id):
    user, err = _require_login()
    if err:
        return err

    res = db.session.get(LearningResource, res_id)
    if not res:
        return jsonify({'message': '资源不存在'}), 404
    db.session.delete(res)
    db.session.commit()
    return jsonify({'message': '已删除'})


# ══════════════════════════════════════════════════════════════════
#  学习闭环：今日学习 / 复习调度 / 节点小测 / 知识库 / 证书
# ══════════════════════════════════════════════════════════════════

# 客观题白名单复用文件前部的 _OBJECTIVE_TYPES（v5.26 收敛，不再重复定义）


# ── 今日学习聚合页 ────────────────────────────────────────────────
@api_learning_bp.route('/learning/today', methods=['GET'])
def api_today():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    now = utcnow()
    today = local_today()

    # 1) 打卡与连击
    streak = eng.compute_streak(user.id, today)
    week = eng.week_checkin_days(user.id, today)
    today_ci = StudyCheckin.query.filter_by(user_id=user.id, day=today).first()

    # 1.1) v4.4 今日专注计时概览（进行中会话 + 今日完成总时长；日窗口与打卡同为本地日历日）
    running_focus = FocusSession.query.filter_by(user_id=user.id, status='running') \
        .order_by(FocusSession.id.desc()).first()
    day_start = local_day_start(today)
    today_focus = FocusSession.query.filter_by(user_id=user.id, status='finished') \
        .filter(FocusSession.started_at >= day_start,
                FocusSession.started_at < day_start + timedelta(days=1)).all()
    focus_today_sec = sum(f.actual_sec or 0 for f in today_focus)

    # 2) 今日待办任务：active 计划未完成任务。v7.43 方案 A2：逾期优先 + 截止日升序
    #    （以前无排序取前 8，computed 了 overdue 却不置顶，逾期任务反而可能被截断看不见）
    plans = StudyPlan.query.filter_by(user_id=user.id, status='active').all()
    todo = []
    todo_total = 0
    for p in plans:
        for t in p.tasks:
            if t.status != 'done':
                todo_total += 1
                todo.append({
                    'task_id': t.id, 'plan_id': p.id, 'plan_title': p.title,
                    'title': t.title, 'task_type': t.task_type,
                    'knowledge_point_id': t.knowledge_point_id,
                    'question_count': t.question_count,
                    'progress_count': t.progress_count or 0,
                    'estimated_minutes': t.estimated_minutes,
                    'due_date': t.due_date.isoformat() if t.due_date else None,
                    'overdue': bool(t.due_date and t.due_date < today),
                })
    todo.sort(key=lambda x: (not x['overdue'],
                             x['due_date'] or '9999-12-31', x['task_id']))
    todo = todo[:8]

    # 2.1) v7.43 方案 A2：任务↔资料互认（material.task_id 外键 v7.9 就建好了，今日页一直没接）。
    #      一次 GROUP BY 批量计数后回填，严禁循环查询。
    if todo:
        mat_rows = db.session.query(StudyMaterial.task_id, func.count(StudyMaterial.id)) \
            .filter(StudyMaterial.user_id == user.id, StudyMaterial.status == 'active',
                    StudyMaterial.task_id.in_([x['task_id'] for x in todo])) \
            .group_by(StudyMaterial.task_id).all()
        mat_by_task = dict(mat_rows)
        for x in todo:
            x['material_count'] = mat_by_task.get(x['task_id'], 0)

    # 2.2) v7.43 方案 A2：我的知识资产概览——今日学习页以前只能看到任务，
    #      看不到自己沉淀的资料；最近 3 份 + 今日/近7天产出计数（单用户索引查询）。
    day_start_dt = day_start
    week_start = day_start - timedelta(days=6)
    recent_rows = StudyMaterial.query.filter_by(user_id=user.id, status='active') \
        .order_by(StudyMaterial.updated_at.desc()).limit(30).all()
    from ai_service.services import material_kind_name
    recent_materials = [{'id': m.id, 'kind': m.kind,
                         'kind_name': material_kind_name(m.kind), 'title': m.title,
                         'updated_at': iso_local(m.updated_at)} for m in recent_rows[:3]]
    material_stats = {
        'total': StudyMaterial.query.filter_by(user_id=user.id, status='active').count(),
        'today_new': sum(1 for m in recent_rows if m.created_at and m.created_at >= day_start_dt),
        'week_new': sum(1 for m in recent_rows if m.created_at and m.created_at >= week_start),
    }

    # 3) 到期复习队列（前 10 概览，完整队列走 /reviews/due）
    due_items = ReviewItem.query.filter_by(user_id=user.id, status='pending') \
        .filter(ReviewItem.due_at <= now).order_by(ReviewItem.due_at.asc()).limit(10).all()
    due_reviews = [{
        'review_id': r.id, 'question_id': r.question_id,
        'question_content': r.question.content if r.question else None,
        'question_type': r.question.type if r.question else None,
        'source_type': r.source_type,
    } for r in due_items]
    due_count = eng.due_review_count(user.id, now)

    # 4) 当前在读路径的下一个未掌握节点
    next_node = None
    enr = UserPathEnrollment.query.filter_by(user_id=user.id, status='active') \
        .order_by(UserPathEnrollment.enrolled_at.desc()).first()
    if enr:
        nid = enr.current_node_id
        if nid:
            node = db.session.get(LearningPathNode, nid)
            if node:
                next_node = {
                    'enrollment_id': enr.id, 'path_id': enr.path_id,
                    'path_title': enr.path.title if enr.path else None,
                    'node_id': node.id,
                    'title': (node.knowledge_point.name if node.knowledge_point_id and node.knowledge_point
                              else (node.chapter.name if node.chapter_id and node.chapter else '未命名节点')),
                    'order_num': node.order_num,
                }

    # 5) 每日任务（用户自建 + AI 建议采纳）
    daily_tasks = DailyTask.query.filter_by(user_id=user.id, day=today) \
        .order_by(DailyTask.id).all()

    # 6) 薄弱知识点自适应推荐：推已有题（非动态生成），异常不阻断整页
    try:
        weak_recommendations = eng.recommend_practice_questions(user.id, limit=5)
    except Exception:  # noqa: BLE001 推荐为非关键路径
        logger.exception('薄弱点推荐失败 user_id=%s', user.id)
        weak_recommendations = []

    return jsonify({
        'date': today.isoformat(),
        'streak_days': streak,
        'checked_in_today': bool(today_ci),
        'today_minutes': (today_ci.minutes if today_ci else 0),
        'today_mood': today_ci.mood if today_ci else None,
        'today_note': today_ci.content if today_ci else None,
        'focus_today_sec': focus_today_sec,
        'running_focus': _focus_to_dict(running_focus) if running_focus else None,
        'week_days': week,
        'todo_tasks': todo,
        'todo_total': todo_total,
        'recent_materials': recent_materials,
        'material_stats': material_stats,
        'daily_tasks': [_daily_task_to_dict(t) for t in daily_tasks],
        'due_reviews': due_reviews,
        'due_review_count': due_count,
        'next_node': next_node,
        'active_plans': len(plans),
        'weak_recommendations': weak_recommendations,
    })


# ── 每日任务（用户自建 + AI 学习建议） ────────────────────────────

def _daily_task_to_dict(t):
    return {'id': t.id, 'day': t.day.isoformat(), 'title': t.title,
            'source': t.source, 'status': t.status,
            'done_at': iso_local(t.done_at) if t.done_at else None}


def _parse_day(raw):
    """解析 YYYY-MM-DD；缺省/非法均回退到今天"""
    if raw:
        try:
            return date.fromisoformat(raw)
        except (ValueError, TypeError):
            pass
    return local_today()


def _today_snapshot(user):
    """聚合用户学习现状：返回（供 AI 的上下文文本，规则兑底建议列表）"""
    now = utcnow()
    today = local_today()
    lines = []
    fallback = []

    streak = eng.compute_streak(user.id, today)
    checked = StudyCheckin.query.filter_by(user_id=user.id, day=today).first() is not None
    lines.append(f"连续学习打卡 {streak} 天，今日{'已' if checked else '未'}打卡")
    if not checked:
        fallback.append("做 10 道自由刷题，完成今日打卡")

    due = eng.due_review_count(user.id, now)
    if due:
        lines.append(f"今日到期复习题 {due} 道")
        fallback.append(f"完成 {min(due, 20)} 道到期复习题")

    plans = StudyPlan.query.filter_by(user_id=user.id, status='active').all()
    todo_titles = [t.title for p in plans for t in p.tasks if t.status != 'done'][:5]
    if todo_titles:
        lines.append("学习计划未完成任务：" + "；".join(todo_titles))
        fallback.append(f"推进计划任务：{todo_titles[0][:30]}")

    enr = UserPathEnrollment.query.filter_by(user_id=user.id, status='active') \
        .order_by(UserPathEnrollment.enrolled_at.desc()).first()
    if enr and enr.current_node_id:
        node = db.session.get(LearningPathNode, enr.current_node_id)
        if node:
            name = (node.knowledge_point.name if node.knowledge_point_id and node.knowledge_point
                    else (node.chapter.name if node.chapter_id and node.chapter else '未命名节点'))
            lines.append(f"在读路径「{enr.path.title if enr.path else ''}」下一个节点：{name}")
            fallback.append(f"学完路径节点「{name[:20]}」")

    # 遗忘风险知识点：原始掌握达标但衰减跌破警戒线
    risks = []
    for m in KnowledgeMastery.query.filter_by(user_id=user.id) \
            .filter(KnowledgeMastery.level >= eng.DECAY_RISK_RAW).all():
        if eng.decayed_level(m.level, m.last_verified_at, now) < eng.DECAY_RISK_SHOWN:
            kp = db.session.get(KnowledgePoint, m.knowledge_point_id)
            if kp:
                risks.append(kp.name)
    if risks:
        lines.append("遗忘风险知识点：" + "；".join(risks[:5]))
        fallback.append(f"复刷遗忘风险知识点：{risks[0][:30]}")

    if not lines:
        lines.append("近期无活跃学习数据，建议从选一条专业学习路径开始")
        fallback.append("挑选一条专业学习路径并开始首个节点")
    fallback.append("自由刷题 15 分钟并整理错题笔记")
    return "\n".join(lines), fallback[:5]


@api_learning_bp.route('/learning/daily-tasks', methods=['GET'])
def api_daily_task_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    day = _parse_day(request.args.get('date'))
    items = DailyTask.query.filter_by(user_id=user.id, day=day) \
        .order_by(DailyTask.id).all()
    return jsonify({'day': day.isoformat(),
                    'items': [_daily_task_to_dict(t) for t in items]})


@api_learning_bp.route('/learning/daily-tasks', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_daily_task_create():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    if not title:
        return jsonify({'message': '任务标题不能为空'}), 400
    if len(title) > _DAILY_TASK_TITLE_MAX:
        return jsonify({'message': f'任务标题长度不能超过 {_DAILY_TASK_TITLE_MAX} 字符'}), 400
    t = DailyTask(user_id=user.id, day=_parse_day(data.get('date')),
                  title=title, source='manual')
    db.session.add(t)
    db.session.commit()
    return jsonify({'message': '已添加', 'task': _daily_task_to_dict(t)})


@api_learning_bp.route('/learning/daily-tasks/<int:tid>/toggle', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_daily_task_toggle(tid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    t = db.session.get(DailyTask, tid)
    if not t or t.user_id != user.id:
        return jsonify({'message': '任务不存在'}), 404
    if t.status == 'done':
        t.status = 'pending'
        t.done_at = None
    else:
        t.status = 'done'
        t.done_at = utcnow()
        # 完成当日任务计一次有效学习（打卡 tasks_done 累加）
        if t.day == local_today():
            eng.touch_checkin(user.id, tasks_delta=1)
    db.session.commit()
    return jsonify({'message': '已更新', 'status': t.status})


@api_learning_bp.route('/learning/daily-tasks/<int:tid>', methods=['DELETE'])
def api_daily_task_delete(tid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    t = db.session.get(DailyTask, tid)
    if not t or t.user_id != user.id:
        return jsonify({'message': '任务不存在'}), 404
    db.session.delete(t)
    db.session.commit()
    return jsonify({'message': '已删除'})


@api_learning_bp.route('/learning/daily-tasks/ai-suggest', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_daily_task_ai_suggest():
    """AI 学习建议：基于今日学习状态生成任务建议（不直接入库，前端勾选后 batch 采纳）；
    AI 不可用时降级为规则建议"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    context, fallback = _today_snapshot(user)
    source = 'rule'
    suggestions = fallback
    try:
        from ai_service.services import ai_suggest_daily_tasks
        suggestions = ai_suggest_daily_tasks(db.session, context)
        source = 'ai'
    except Exception:
        logger.exception('AI 每日任务建议失败，降级规则建议')
    return jsonify({'basis': context, 'suggestions': suggestions, 'source': source})


@api_learning_bp.route('/learning/daily-tasks/batch', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_daily_task_batch():
    """批量采纳建议（source=ai）：按天去重，单次上限 10 条"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    items = data.get('items')
    if not isinstance(items, list) or not items:
        return jsonify({'message': '请提供 items 建议列表'}), 400
    day = _parse_day(data.get('date'))
    existing = {t.title for t in DailyTask.query.filter_by(user_id=user.id, day=day).all()}
    added = 0
    for raw in items[:10]:
        title = str(raw or '').strip()[:200]
        if not title or title in existing:
            continue
        db.session.add(DailyTask(user_id=user.id, day=day, title=title, source='ai'))
        existing.add(title)
        added += 1
    db.session.commit()
    out = DailyTask.query.filter_by(user_id=user.id, day=day).order_by(DailyTask.id).all()
    return jsonify({'added': added, 'items': [_daily_task_to_dict(t) for t in out]})


# ── 间隔复习 ──────────────────────────────────────────────────────
@api_learning_bp.route('/learning/reviews/due', methods=['GET'])
def api_reviews_due():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    now = utcnow()
    base = ReviewItem.query.filter_by(user_id=user.id, status='pending') \
        .filter(ReviewItem.due_at <= now)
    # v7.53：知识点页的「⚠ 需温习」要只温习这一节到期的题。复习卡是按**题目**存的
    # （`_question_min_dict` 不下发 kp），故经 KP↔题目关联表反查题目集合再过滤；
    # total 必须与 items 同口径，否则页面会报「还有 N 题」却一道列不出来。
    # 不带该参数时 base 与原实现等价（total 仍等于 eng.due_review_count 的同源计数）。
    kp_id = request.args.get('knowledge_point_id', type=int)
    if kp_id:
        qids = [row[0] for row in db.session.query(question_knowledge_point.c.question_id)
                .filter(question_knowledge_point.c.knowledge_point_id == kp_id).all()]
        if not qids:
            return jsonify({'total': 0, 'items': [], 'knowledge_point_id': kp_id})
        base = base.filter(ReviewItem.question_id.in_(qids))
    items = base.order_by(ReviewItem.due_at.asc()).limit(20).all()
    return jsonify({
        'total': base.count(),
        'items': [{
            'review_id': r.id,
            'question': _question_min_dict(r.question) if r.question else None,
            'interval_days': r.interval_days, 'repetitions': r.repetitions,
            'source_type': r.source_type,
            'due_at': iso_local(r.due_at),
        } for r in items]
    })


@api_learning_bp.route('/learning/reviews/answer', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_review_answer():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    ri = db.session.get(ReviewItem, data.get('review_id'))
    if not ri or ri.user_id != user.id:
        return jsonify({'message': '复习卡不存在'}), 404
    q = db.session.get(Question, ri.question_id)
    if not q:
        return jsonify({'message': '题目不存在'}), 404

    student_answer = (data.get('student_answer') or '').strip()
    is_correct = _check_answer(q.type, student_answer, q.answer)
    # 主观题无法本地判分：前端须回传 self_correct（自评），否则拒绝
    if is_correct is None:
        self_correct = data.get('self_correct')
        if self_correct is None:
            return jsonify({'message': '主观题请自评（self_correct true/false）'}), 400
        is_correct = bool(self_correct)

    eng.schedule_next_review(ri, is_correct)

    # 掌握度 + 错题本联动
    kp_ids = eng.kp_ids_of_question(q.id)
    if kp_ids:
        eng.update_mastery(user.id, kp_ids, 1.0 if is_correct else 0.0)
    if is_correct:
        wr = WrongAnswerRecord.query.filter_by(user_id=user.id, question_id=q.id).first()
        if wr and not wr.is_mastered:
            wr.is_mastered = True
            wr.mastered_at = utcnow()
    eng.touch_checkin(user.id)
    db.session.commit()

    return jsonify({
        'is_correct': is_correct,
        'correct_answer': q.answer,
        'analysis': q.analysis,
        'next_interval_days': ri.interval_days,
        'next_due_at': iso_local(ri.due_at),
        'status': ri.status,
        'repetitions': ri.repetitions,
    })


# ── 节点小测 / 路径终测 ───────────────────────────

def _kp_objective_question_ids(kp_id, limit):
    ids = [row[0] for row in db.session.query(question_knowledge_point.c.question_id)
           .filter(question_knowledge_point.c.knowledge_point_id == kp_id).all()]
    qs = Question.query.filter(Question.id.in_(ids), Question.type.in_(_OBJECTIVE_TYPES)).all() \
        if ids else []
    import random
    random.shuffle(qs)
    return [q.id for q in qs[:limit]]


@api_learning_bp.route('/learning/quizzes/start', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_quiz_start():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    data = request.get_json(silent=True) or {}
    node_id = data.get('node_id')
    path_id = data.get('path_id')

    question_ids = []
    if node_id:
        node = db.session.get(LearningPathNode, node_id)
        if not node:
            return jsonify({'message': '节点不存在'}), 404
        if not node.knowledge_point_id:
            return jsonify({'message': '章节型节点不支持小测，请用配套练习'}), 400
        question_ids = _kp_objective_question_ids(node.knowledge_point_id, 8)
        if len(question_ids) < 3:
            return jsonify({'message': '该知识点关联客观题不足 3 道，暂不能组卷小测'}), 409
        scope_type, path_id_ = 'node', node.path_id
    elif path_id:
        path = db.session.get(LearningPath, path_id)
        if not path:
            return jsonify({'message': '学习路径不存在'}), 404
        enr = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=path_id).first()
        if not enr:
            return jsonify({'message': '请先加入该学习路径'}), 400
        seen = set()
        for n in path.nodes:
            if n.role != 'core' or not n.knowledge_point_id:
                continue
            for qid in _kp_objective_question_ids(n.knowledge_point_id, 2):
                if qid not in seen:
                    seen.add(qid)
                    question_ids.append(qid)
        if len(question_ids) < 3:
            return jsonify({'message': '路径核心知识点客观题不足，暂不能生成终测'}), 409
        question_ids = question_ids[:20]
        scope_type, path_id_ = 'path_final', path_id
    else:
        return jsonify({'message': '需提供 node_id 或 path_id'}), 400

    attempt = QuizAttempt(user_id=user.id, scope_type=scope_type,
                         node_id=node_id, path_id=path_id_,
                         question_ids=question_ids, questions_count=len(question_ids))
    db.session.add(attempt)
    db.session.commit()

    qs = Question.query.filter(Question.id.in_(question_ids)).all()
    qmap = {q.id: q for q in qs}
    ordered = [qmap[qid] for qid in question_ids if qid in qmap]
    return jsonify({
        'attempt_id': attempt.id, 'scope_type': scope_type,
        'questions': [_question_min_dict(q) for q in ordered],
    })


@api_learning_bp.route('/learning/quizzes/<int:attempt_id>/answer', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_quiz_answer(attempt_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    att = db.session.get(QuizAttempt, attempt_id)
    if not att or att.user_id != user.id:
        return jsonify({'message': '小测不存在'}), 404
    if att.status != 'in_progress':
        return jsonify({'message': '该小测已交卷'}), 400

    data = request.get_json(silent=True) or {}
    q = db.session.get(Question, data.get('question_id'))
    if not q or q.id not in (att.question_ids or []):
        return jsonify({'message': '题目不在本次小测范围'}), 400

    student_answer = (data.get('student_answer') or '').strip()
    is_correct = _check_answer(q.type, student_answer, q.answer)

    qa = QuizAttemptAnswer.query.filter_by(attempt_id=att.id, question_id=q.id).first()
    if qa:
        qa.student_answer, qa.is_correct, qa.answered_at = student_answer, is_correct, utcnow()
    else:
        db.session.add(QuizAttemptAnswer(attempt_id=att.id, question_id=q.id,
                                        student_answer=student_answer, is_correct=is_correct))
    db.session.commit()
    return jsonify({'is_correct': is_correct, 'question_id': q.id})


@api_learning_bp.route('/learning/quizzes/<int:attempt_id>/submit', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_quiz_submit(attempt_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    att = db.session.get(QuizAttempt, attempt_id)
    if not att or att.user_id != user.id:
        return jsonify({'message': '小测不存在'}), 404
    if att.status == 'completed':
        return jsonify({'message': '已交卷', 'score_ratio': att.score_ratio,
                       'passed': (att.score_ratio or 0) >= eng.PASS_RATIO})

    answers = QuizAttemptAnswer.query.filter_by(attempt_id=att.id).all()
    answered_ids = {a.question_id for a in answers}
    total = att.questions_count or len(att.question_ids or [])
    correct = sum(1 for a in answers if a.is_correct)
    # 未作答的题计入总题数（得 0）
    ratio = round(correct / total, 4) if total else 0
    passed = ratio >= eng.PASS_RATIO

    att.correct_count = correct
    att.score_ratio = ratio
    att.status = 'completed'
    att.completed_at = utcnow()

    # 逐题更新掌握度
    from collections import defaultdict
    kp_hits = defaultdict(lambda: [0, 0])
    for a in answers:
        if a.is_correct is None:
            continue
        for kp in eng.kp_ids_of_question(a.question_id):
            kp_hits[kp][1] += 1
            if a.is_correct:
                kp_hits[kp][0] += 1
    for kp, (c, t) in kp_hits.items():
        eng.update_mastery(user.id, [kp], c / t if t else 0)

    node_title = None
    enrolled_completed = False
    if att.scope_type == 'node' and att.node_id:
        node = db.session.get(LearningPathNode, att.node_id)
        enr = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=att.path_id).first()
        if node and enr and passed:
            _apply_node_status(user, enr, node, 'mastered')
            node_title = node.knowledge_point.name if node.knowledge_point else None
    elif att.scope_type == 'path_final' and passed:
        enr = UserPathEnrollment.query.filter_by(user_id=user.id, path_id=att.path_id).first()
        if enr and enr.status == 'completed':
            cert = _issue_certificate(user, att.path_id, ratio)
            enrolled_completed = bool(cert)

    eng.auto_complete_tasks(user.id, kp_ids=set(kp_hits.keys()))
    eng.touch_checkin(user.id)
    db.session.commit()

    return jsonify({
        'message': '已交卷', 'correct_count': correct, 'total': total,
        'score_ratio': ratio, 'passed': passed,
        'node_title': node_title,
        'certificate_issued': enrolled_completed,
    })


@api_learning_bp.route('/learning/quizzes/attempts', methods=['GET'])
def api_quiz_attempts():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    scope = request.args.get('scope_type')
    q = QuizAttempt.query.filter_by(user_id=user.id)
    if scope:
        q = q.filter_by(scope_type=scope)
    items = q.order_by(QuizAttempt.started_at.desc()).limit(30).all()
    return jsonify([{
        'id': a.id, 'scope_type': a.scope_type, 'node_id': a.node_id,
        'path_id': a.path_id, 'status': a.status,
        'correct_count': a.correct_count, 'questions_count': a.questions_count,
        'score_ratio': a.score_ratio,
        'passed': (a.score_ratio or 0) >= eng.PASS_RATIO,
        'started_at': iso_local(a.started_at), 'completed_at': iso_local(a.completed_at) if a.completed_at else None,
    } for a in items])


def _issue_certificate(user, path_id, final_score):
    """颁发路径证书（幂等）：已存在则只更新最高终测分，返回证书或 None"""
    path = db.session.get(LearningPath, path_id)
    if not path:
        return None
    cert = PathCertificate.query.filter_by(user_id=user.id, path_id=path_id).first()
    kps = {n.knowledge_point_id for n in path.nodes if n.knowledge_point_id}
    minutes = sum((p.time_spent_sec or 0) for p in UserNodeProgress.query.filter_by(
        user_id=user.id, path_id=path_id).all()) // 60
    summary = {
        'path_title': path.title,
        'major_name': path.major.name if path.major else None,
        'nodes': len(path.nodes), 'kps': len(kps), 'minutes': minutes,
        'earned_date': local_today().isoformat(),
    }
    if cert:
        if (final_score or 0) > (cert.final_score or 0):
            cert.final_score = final_score
            cert.summary = summary
        return cert
    cert = PathCertificate(user_id=user.id, path_id=path_id,
                          serial_no=eng.gen_serial_no(), final_score=final_score,
                          summary=summary)
    db.session.add(cert)
    db.session.flush()
    try:
        create_notification(user.id, f'恭喜获得结业证书：{path.title}',
                           f'您已完成学习路径「{path.title}」并通过结业测评（{round((final_score or 0)*100)}%）。',
                           type='success', related_type='certificate', related_id=cert.id, commit=False)
    except Exception:
        logger.exception('证书通知创建失败')
    return cert


# ── 知识库：我的知识点 / 笔记 / 证书 / 图谱着色 ──────────────

# 单个知识点卡片携带的资料条数上限：总数由 material_count 给出，列表只截最近几条
_KNOWLEDGE_MATERIAL_LIMIT = 8

@api_learning_bp.route('/learning/my-knowledge', methods=['GET'])
def api_my_knowledge():
    """我沉淀过的一切知识点（掌握度/笔记/关联资料/错题数），按 专业→课程→章节 层级"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401

    masteries = KnowledgeMastery.query.filter_by(user_id=user.id).all()
    mmap = {m.knowledge_point_id: m for m in masteries}
    notes = UserKpNote.query.filter_by(user_id=user.id).all()
    nmap = {n.knowledge_point_id: n for n in notes}

    # 预加载涉及的知识点及其章节/课程/专业链。收录口径见 _my_kp_ids()（资产驱动：
    # 只用 AI 生成过教案、还没刷过题的账号也要看得见自己的资产，v7.14 定案）。
    kp_ids = sorted(_my_kp_ids(user.id))
    if not kp_ids:
        return jsonify({'majors': [], 'total': 0})
    kps = KnowledgePoint.query.filter(KnowledgePoint.id.in_(kp_ids)).all()

    # 资料库反向索引：我的 active 资料按知识点归组（v7.14 打通知识库↔资料库）。
    # 只取本人资料，他人公开资料不混进「我的」；单 KP 截断避免树里塞长篇目录。
    mat_map = defaultdict(list)
    from ai_service.services import material_kind_name
    mats = StudyMaterial.query.filter(
        StudyMaterial.user_id == user.id,
        StudyMaterial.status == 'active',
        StudyMaterial.knowledge_point_id.in_(kp_ids)
    ).order_by(StudyMaterial.updated_at.desc()).all()
    for mt in mats:
        mat_map[mt.knowledge_point_id].append(
            {'id': mt.id, 'kind': mt.kind, 'kind_name': material_kind_name(mt.kind),
             'title': mt.title})

    # v7.43 方案 A6：反链「该 KP 属于哪些学习路径」，一次 IN join 批量（A7 的 _kp_path_map 同源）
    paths_map = _kp_path_map(kp_ids)
    # v7.62 「我的知识点」↔「学习计划」联动：KP 卡反查进行中计划未完成任务（同款批量口径）
    plans_map = _kp_plan_map(user.id, kp_ids)

    # v7.54 该知识点名下挂了几道题：决定前端「练 5 题」是真能点还是该换成「挂题」。
    # 一次 GROUP BY 取齐，不逐 KP 查（旧口径在这栽过 N+1，见 L5051 的批量写法）
    qcnt = dict(db.session.query(question_knowledge_point.c.knowledge_point_id,
                                 db.func.count(question_knowledge_point.c.question_id))
                .filter(question_knowledge_point.c.knowledge_point_id.in_(kp_ids))
                .group_by(question_knowledge_point.c.knowledge_point_id).all())

    now = utcnow()
    # 未掌握错题总数（按题目→KP 映射累加，仅作风险参考）
    wrong_qids = [w.question_id for w in WrongAnswerRecord.query.filter_by(
        user_id=user.id, is_mastered=False).all()]
    wrong_kp_count = defaultdict(int)
    if wrong_qids:
        rows = db.session.query(question_knowledge_point.c.question_id,
                               question_knowledge_point.c.knowledge_point_id) \
            .filter(question_knowledge_point.c.question_id.in_(wrong_qids)).all()
        wq2kp = defaultdict(list)
        for qid, kp in rows:
            wq2kp[qid].append(kp)
        counted = set()
        for qid in wrong_qids:
            for kp in wq2kp.get(qid, []):
                if (qid, kp) not in counted:
                    wrong_kp_count[kp] += 1
                    counted.add((qid, kp))

    tree = {}
    for kp in kps:
        ch = kp.chapter
        course = ch.course if ch else None
        major = course.major if course else None
        m = mmap.get(kp.id)
        raw = (m.level if m else 0) or 0.0
        shown = eng.decayed_level(raw, m.last_verified_at if m else None, now)
        risk = raw >= eng.DECAY_RISK_RAW and shown < eng.DECAY_RISK_SHOWN
        major_key = (major.id if major else 0, major.name if major else '未分类')
        course_key = (course.id if course else 0, course.name if course else '未分类')
        chapter_key = (ch.id if ch else 0, ch.name if ch else '未分类')
        tree.setdefault(major_key, {}).setdefault(course_key, {}).setdefault(chapter_key, []).append({
            'knowledge_point_id': kp.id, 'name': kp.name,
            'difficulty': kp.difficulty,
            'mastery_raw': round(raw, 1), 'mastery_shown': shown,
            'level_status': ('mastered' if shown >= eng.MASTERED_LEVEL else
                             'learning' if shown > 0 else 'untouched'),
            'decay_risk': risk,
            'has_note': kp.id in nmap,
            'note_excerpt': (nmap[kp.id].content[:80] if kp.id in nmap else None),
            'materials': mat_map.get(kp.id, [])[:_KNOWLEDGE_MATERIAL_LIMIT],
            'material_count': len(mat_map.get(kp.id, [])),
            'wrong_count': wrong_kp_count.get(kp.id, 0),
            'question_count': qcnt.get(kp.id, 0),   # v7.54：0 道题的知识点练不了，前端据此换文案
            'in_paths': paths_map.get(kp.id, []),   # v7.43 A6：路径反链
            'in_plans': plans_map.get(kp.id, []),   # v7.62：计划任务反链
            'last_verified_at': iso_local(m.last_verified_at) if m else None,
        })

    out = []
    total = 0
    for (mid, mname), courses in tree.items():
        courses_out = []
        for (cid, cname), chapters in courses.items():
            chapters_out = []
            for (hid, hname), kp_list in chapters.items():
                kp_list.sort(key=lambda x: -x['mastery_shown'])
                total += len(kp_list)
                chapters_out.append({'chapter_id': hid, 'name': hname,
                                     'knowledge_points': kp_list})
            courses_out.append({'course_id': cid, 'name': cname, 'chapters': chapters_out})
        out.append({'major_id': mid, 'major_name': mname, 'courses': courses_out})
    out.sort(key=lambda x: x['major_name'])
    return jsonify({'majors': out, 'total': total})


@api_learning_bp.route('/learning/kp-notes', methods=['GET'])
def api_note_get():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    kp_id = request.args.get('knowledge_point_id', type=int)
    if not kp_id:
        return jsonify({'message': '请提供 knowledge_point_id'}), 400
    note = UserKpNote.query.filter_by(user_id=user.id, knowledge_point_id=kp_id).first()
    return jsonify({
        'knowledge_point_id': kp_id,
        'content': note.content if note else '',
        'updated_at': iso_local(note.updated_at) if note else None,
    })


@api_learning_bp.route('/learning/kp-notes/<int:kp_id>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_upsert(kp_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if not db.session.get(KnowledgePoint, kp_id):
        return jsonify({'message': '知识点不存在'}), 404
    data = request.get_json(silent=True) or {}
    content = (data.get('content') or '').strip()
    if len(content) > 5000:
        return jsonify({'message': '笔记内容不能超过 5000 字'}), 400
    note = UserKpNote.query.filter_by(user_id=user.id, knowledge_point_id=kp_id).first()
    if not note:
        note = UserKpNote(user_id=user.id, knowledge_point_id=kp_id, content=content)
        db.session.add(note)
    else:
        note.content = content
    db.session.commit()
    return jsonify({'message': '已保存', 'updated_at': iso_local(note.updated_at)})


@api_learning_bp.route('/learning/kp-notes/<int:kp_id>/ai-polish', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_note_polish(kp_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return jsonify({'message': '知识点不存在'}), 404
    data = request.get_json(silent=True) or {}
    text = (data.get('content') or '').strip()
    if not text:
        return jsonify({'message': '请先输入笔记内容'}), 400
    try:
        from ai_service.services import ai_polish_note
        polished = ai_polish_note(db.session, kp.name, text)
    except Exception:
        logger.exception('AI 润色笔记失败')
        return jsonify({'message': 'AI 服务暂不可用，请稍后重试'}), 500
    return jsonify({'polished': polished})


@api_learning_bp.route('/learning/certificates/mine', methods=['GET'])
def api_certificates_mine():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    certs = PathCertificate.query.filter_by(user_id=user.id) \
        .order_by(PathCertificate.earned_at.desc()).all()
    return jsonify([_certificate_to_dict(c, brief=True) for c in certs])


@api_learning_bp.route('/learning/certificates/<int:cert_id>', methods=['GET'])
def api_certificate_detail(cert_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    cert = db.session.get(PathCertificate, cert_id)
    if not cert or cert.user_id != user.id:
        return jsonify({'message': '证书不存在'}), 404
    return jsonify(_certificate_to_dict(cert, brief=False))


def _certificate_to_dict(c, brief=False):
    d = {
        'id': c.id, 'serial_no': c.serial_no,
        'path_id': c.path_id, 'path_title': (c.summary or {}).get('path_title') if c.summary else None,
        'final_score': c.final_score,
        'earned_at': iso_local(c.earned_at),
    }
    if not brief:
        d['summary'] = c.summary or {}
        d['username'] = c.user.username if c.user else None
    return d


# ════════════════════════════════════════════════════════════
#  v6.4 证书中心：多源聚合（系统结业 + 跨模块赛季 + 社会第三方）
# ════════════════════════════════════════════════════════════

_SEASON_GRADE_LABELS = {'gold': '金奖', 'silver': '银奖', 'bronze': '铜奖', 'merit': '纪念奖'}


def _get_competition_cert_model():
    """防御性导入赛季证书模型（独立模块，缺失时证书墙降级为不含跨模块证书）。"""
    try:
        from competition.models import CompetitionCertificate
        return CompetitionCertificate
    except Exception:
        logger.exception('赛季证书模型导入失败，证书墙降级为不含跨模块证书')
        return None


def _wall_item_system(c):
    s = c.summary or {}
    return {
        'kind': 'system', 'id': c.id, 'uid': f'system-{c.id}', 'group': 'system',
        'category': 'system', 'category_label': '系统结业',
        'title': s.get('path_title') or '学习路径结业证书',
        'subtitle': f"终测 {(c.final_score or 0) * 100:.0f} 分",
        'serial_no': c.serial_no, 'earned_at': iso_local(c.earned_at),
        'verify_status': 'verified', 'verify_label': '已核验',
        'extra': {'final_score': c.final_score, 'major_name': s.get('major_name')},
    }


def _wall_item_module(c):
    s = c.summary or {}
    grade_label = s.get('grade_label') or _SEASON_GRADE_LABELS.get(c.grade, c.grade)
    sub = f'段位 {c.tier} · 第 {c.rank} 名' if c.rank else (c.tier or '')
    return {
        'kind': 'module', 'id': c.id, 'uid': f'module-{c.id}', 'group': 'module',
        'category': 'module', 'category_label': '跨模块',
        'title': f'{c.season} 赛季 · {grade_label}',
        'subtitle': sub,
        'serial_no': c.serial_no, 'earned_at': iso_local(c.earned_at),
        'verify_status': 'verified', 'verify_label': '已核验',
        'extra': {'grade': c.grade, 'grade_label': grade_label, 'tier': c.tier,
                  'rank': c.rank, 'points': c.points, 'total_players': c.total_players},
    }


def _wall_item_social(c, with_owner=False):
    d = {
        'kind': 'social', 'id': c.id, 'uid': f'social-{c.id}', 'group': 'social',
        'category': c.category, 'category_label': CERT_CATEGORY_LABELS.get(c.category, c.category),
        'title': c.title,
        'subtitle': ' · '.join(x for x in [c.issuer, c.grade] if x),
        'serial_no': c.serial_no, 'earned_at': iso_local(c.earned_date or c.created_at),
        'verify_status': c.verify_status,
        'verify_label': CERT_VERIFY_LABELS.get(c.verify_status, c.verify_status),
        'has_file': bool(c.file_name),
        'extra': {'cert_no': c.cert_no, 'verify_note': c.verify_note},
    }
    if with_owner and c.owner is not None:
        d['owner'] = {'id': c.user_id, 'username': c.owner.username}
    return d


def _social_detail(c):
    d = _wall_item_social(c, with_owner=True)
    d.update({
        'issuer': c.issuer, 'cert_no': c.cert_no, 'grade': c.grade, 'note': c.note,
        'verify_note': c.verify_note,
        'earned_date': iso_local(c.earned_date) if c.earned_date else None,
        'created_at': iso_local(c.created_at),
        'verified_at': iso_local(c.verified_at) if c.verified_at else None,
        'file': {'orig': c.file_orig, 'size': c.file_size,
                 'url': f'/api/learning/certificates/social/{c.id}/file'} if c.file_name else None,
        'username': c.owner.username if c.owner else None,
    })
    return d


@api_learning_bp.route('/learning/certificates/wall', methods=['GET'])
def api_certificates_wall():
    """证书墙：聚合系统结业/跨模块赛季/社会第三方三类，按获证时间倒序；返回各分类计数。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    items = []

    sys_certs = PathCertificate.query.filter_by(user_id=user.id) \
        .order_by(PathCertificate.earned_at.desc()).all()
    items += [_wall_item_system(c) for c in sys_certs]

    CC = _get_competition_cert_model()
    mod_certs = []
    if CC is not None:
        mod_certs = CC.query.filter_by(user_id=user.id).order_by(CC.earned_at.desc()).all()
        items += [_wall_item_module(c) for c in mod_certs]

    soc_certs = UserCertificate.query.filter_by(user_id=user.id) \
        .order_by(UserCertificate.created_at.desc()).all()
    items += [_wall_item_social(c) for c in soc_certs]

    # v7.19 展示态：公开开关/浏览数/已分享的社区帖都在旁表里，一次取回按 (kind, id) 并进
    # 各行（逐行查会打成 N+1）；没有展示行的证书就是私有，缺省口径不写库也能正确展示
    displays = _display_map(user.id)
    for it in items:
        _apply_display(it, displays.get((it['kind'], it['id'])))

    items.sort(key=lambda x: x.get('earned_at') or '', reverse=True)
    pending = sum(1 for c in soc_certs if c.verify_status == 'pending')
    tabs = {'all': len(items), 'system': len(sys_certs),
            'module': len(mod_certs), 'social': len(soc_certs)}
    return jsonify({'items': items, 'tabs': tabs, 'pending_mine': pending,
                    'is_teacher': user.role == 'teacher',
                    'category_labels': CERT_CATEGORY_LABELS,
                    'kind_labels': CERT_KIND_LABELS})


@api_learning_bp.route('/learning/certificates/<kind>/<int:cid>', methods=['GET'])
def api_certificate_unified(kind, cid):
    """统一证书详情：按 kind 分发（system/module/social）。

    v7.19 加了对外可见的一层：本人开了「公开」的证书，他人也能读，但走脱敏视图且
    计一次浏览；本人/教师仍看原来的完整视图（证书编号、核验意见、佐证附件都在）。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if kind in CERT_KIND_LABELS:
        cert = _cert_obj(kind, cid)
        if cert is None:
            return jsonify({'message': '证书不存在'}), 404
        if cert.user_id != user.id and user.role != 'teacher':
            d = CertificateDisplay.query.filter_by(cert_kind=kind, cert_id=cid).first()
            if d is None or not d.is_public:
                # 未公开的证书对外与「不存在」同口径：不透露它存在过，免得公开开关变成探测点
                return jsonify({'message': '证书不存在'}), 404
            d.views = (d.views or 0) + 1
            db.session.commit()
            return jsonify(_certificate_public(kind, cert, d))
        # 本人/教师看完整视图：展示态也得跟着回来，否则前端的公开开关一刷新就弹回关
        mine = _display_map(cert.user_id).get((kind, cid))
    if kind == 'system':
        cert = db.session.get(PathCertificate, cid)
        if not cert or cert.user_id != user.id:
            return jsonify({'message': '证书不存在'}), 404
        data = _certificate_to_dict(cert, brief=False)
        data['kind'] = 'system'
        data['is_mine'] = cert.user_id == user.id
        return jsonify(_apply_display(data, mine))
    if kind == 'module':
        CC = _get_competition_cert_model()
        if CC is None:
            return jsonify({'message': '证书不存在'}), 404
        cert = db.session.get(CC, cid)
        if not cert or cert.user_id != user.id:
            return jsonify({'message': '证书不存在'}), 404
        s = cert.summary or {}
        grade_label = s.get('grade_label') or _SEASON_GRADE_LABELS.get(cert.grade, cert.grade)
        data = {
            'kind': 'module', 'id': cert.id, 'serial_no': cert.serial_no,
            'season': cert.season, 'grade': cert.grade, 'grade_label': grade_label,
            'tier': cert.tier, 'rank': cert.rank, 'points': cert.points,
            'total_players': cert.total_players, 'earned_at': iso_local(cert.earned_at),
            'username': cert.author.username if cert.author else None, 'summary': s,
            'is_mine': cert.user_id == user.id,
        }
        return jsonify(_apply_display(data, mine))
    if kind == 'social':
        cert = db.session.get(UserCertificate, cid)
        if not cert or (cert.user_id != user.id and user.role != 'teacher'):
            return jsonify({'message': '证书不存在'}), 404
        data = _social_detail(cert)
        data['is_mine'] = cert.user_id == user.id
        return jsonify(_apply_display(data, mine))
    return jsonify({'message': '未知证书类型'}), 400


@api_learning_bp.route('/learning/certificates/social', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_certificate_social_create():
    """登记社会/第三方证书：表单字段 + 可选佐证附件（multipart），提交后为待核验。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    title = (request.form.get('title') or '').strip()
    if not title:
        return jsonify({'message': '请填写证书名称'}), 400
    category = (request.form.get('category') or 'other').strip()
    if category not in CERT_CATEGORY_LABELS:
        category = 'other'
    cert = UserCertificate(
        user_id=user.id, category=category, title=title[:200],
        issuer=(request.form.get('issuer') or '').strip()[:120] or None,
        cert_no=(request.form.get('cert_no') or '').strip()[:80] or None,
        grade=(request.form.get('grade') or '').strip()[:60] or None,
        note=(request.form.get('note') or '').strip()[:2000] or None,
        serial_no=eng.gen_serial_no(), verify_status='pending',
    )
    try:
        cert.earned_date = parse_dt((request.form.get('earned_date') or '').strip())
    except (ValueError, TypeError):
        cert.earned_date = None
    file = request.files.get('file')
    if file and file.filename:
        try:
            stored, size = save_upload(file, 'cert', _UPLOAD_DIR)
        except ValueError as e:
            return jsonify({'message': str(e)}), 400
        cert.file_name, cert.file_orig, cert.file_size = stored, file.filename[:200], size
    db.session.add(cert)
    db.session.commit()
    return jsonify({'message': '已提交，等待教师核验', 'certificate': _social_detail(cert)}), 201


@api_learning_bp.route('/learning/certificates/social/<int:cid>', methods=['DELETE'])
def api_certificate_social_delete(cid):
    """删除社会证书：本人可删自己的；教师可删任意（驳回后清理）。附件一并清理。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    cert = db.session.get(UserCertificate, cid)
    if not cert:
        return jsonify({'message': '证书不存在'}), 404
    if cert.user_id != user.id and user.role != 'teacher':
        return jsonify({'message': '无权删除'}), 403
    if cert.file_name:
        try:
            os.remove(os.path.join(_UPLOAD_DIR, cert.file_name))
        except OSError:
            pass
    # 展示态旁表跟着清：不留「证书没了、广场里还挂着一行公开记录」的孤儿
    # 逐行 db.session.delete 而非 query.delete()：bulk 写不进 PG→SQLite 实时镜像（v7.5 实锤坑）
    for d in CertificateDisplay.query.filter_by(cert_kind='social', cert_id=cid).all():
        db.session.delete(d)
    db.session.delete(cert)
    db.session.commit()
    return jsonify({'message': '已删除'})


@api_learning_bp.route('/learning/certificates/social/pending', methods=['GET'])
def api_certificate_social_pending():
    """教师：全站待核验社会证书列表。"""
    user, err = require_teacher()
    if err:
        return err
    certs = UserCertificate.query.filter_by(verify_status='pending') \
        .order_by(UserCertificate.created_at.asc()).all()
    return jsonify({'items': [_social_detail(c) for c in certs]})


@api_learning_bp.route('/learning/certificates/social/<int:cid>/verify', methods=['POST'])
def api_certificate_social_verify(cid):
    """教师核验：action=verify|reject，附意见；结果通知提交人。"""
    user, err = require_teacher()
    if err:
        return err
    cert = db.session.get(UserCertificate, cid)
    if not cert:
        return jsonify({'message': '证书不存在'}), 404
    data = request.get_json(silent=True) or {}
    action = (data.get('action') or '').strip()
    if action not in ('verify', 'reject'):
        return jsonify({'message': 'action 需为 verify 或 reject'}), 400
    cert.verify_status = 'verified' if action == 'verify' else 'rejected'
    cert.verify_note = (data.get('note') or '').strip()[:200] or None
    cert.verified_by = user.id
    cert.verified_at = utcnow()
    db.session.commit()
    result = '已通过核验' if cert.verify_status == 'verified' else '未通过核验'
    create_notification(
        cert.user_id, '证书核验结果',
        f'你提交的「{cert.title}」{result}。' + (f'教师意见：{cert.verify_note}' if cert.verify_note else ''),
        type='success' if cert.verify_status == 'verified' else 'warning',
        related_type='certificate', related_id=cert.id,
    )
    return jsonify({'message': f'已{result}', 'certificate': _social_detail(cert)})


@api_learning_bp.route('/learning/certificates/social/<int:cid>/file', methods=['GET'])
def api_certificate_social_file(cid):
    """下载社会证书佐证附件：本人或教师可取。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    cert = db.session.get(UserCertificate, cid)
    if not cert or not cert.file_name:
        return jsonify({'message': '附件不存在'}), 404
    if cert.user_id != user.id and user.role != 'teacher':
        return jsonify({'message': '无权下载该附件'}), 403
    return send_from_directory(_UPLOAD_DIR, cert.file_name,
                               as_attachment=True, download_name=cert.file_orig)


# ══ v7.19 证书公开与分享：展示态旁表 / 证书广场 / 一键发到社区中心 ══

def _cert_model_of(kind):
    """kind -> 证书模型；赛季证书走防御性导入，拿不到就是 None（该 kind 整体降级）。"""
    if kind == 'system':
        return PathCertificate
    if kind == 'module':
        return _get_competition_cert_model()
    if kind == 'social':
        return UserCertificate
    return None


def _cert_obj(kind, cid):
    """三源证书统一取实体，取不到返回 None（调用方一律当「不存在」处理）。"""
    model = _cert_model_of(kind)
    return db.session.get(model, cid) if model is not None else None


def _display_map(user_id):
    """一次取回本人全部展示态，按 (cert_kind, cert_id) 建索引供证书墙并入。"""
    return {(d.cert_kind, d.cert_id): d for d in
            db.session.query(CertificateDisplay).filter_by(user_id=user_id).all()}


def _ensure_display(user_id, kind, cid):
    """get-or-create 展示态行（只 flush 不 commit，由调用方统一提交）。

    并发双插靠 (cert_kind, cert_id) 唯一约束兜住：撞了就取已存在的那行，不把
    「同时点了两次公开」变成 500。"""
    d = CertificateDisplay.query.filter_by(cert_kind=kind, cert_id=cid).first()
    if d is None:
        d = CertificateDisplay(user_id=user_id, cert_kind=kind, cert_id=cid,
                               is_public=False, views=0)
        db.session.add(d)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            d = CertificateDisplay.query.filter_by(cert_kind=kind, cert_id=cid).first()
    return d


def _apply_display(item, d):
    """把展示态并进展示字典；d 为 None（从没设置过）时按私有零浏览零分享。"""
    item['is_public'] = bool(d.is_public) if d is not None else False
    item['views'] = int(d.views or 0) if d is not None else 0
    item['share_post_id'] = d.share_post_id if d is not None else None
    return item


def _public_cert_item(kind, cert):
    """对外视图：复用各自序列化后剪掉个人材料。

    证书编号（现实证件号）、教师核验意见、佐证附件都属于证书本体之外的东西，
    公开一张证书不等于公开这些；系统编号留着，那正是站内可核验的意义。"""
    if kind == 'system':
        item = _wall_item_system(cert)
    elif kind == 'module':
        item = _wall_item_module(cert)
    elif kind == 'social':
        item = _wall_item_social(cert)
        item['extra'] = {}
        item.pop('has_file', None)
    else:
        return None
    item['cert_kind_label'] = CERT_KIND_LABELS.get(kind, kind)
    return item


def _certificate_public(kind, cert, display):
    """他人读公开证书的完整响应：脱敏正文 + 属主名字 + 展示态。"""
    data = _public_cert_item(kind, cert)
    if kind == 'social':
        data['issuer'] = cert.issuer
        data['grade'] = cert.grade
        data['earned_date'] = iso_local(cert.earned_date) if cert.earned_date else None
    owner = db.session.get(User, cert.user_id)
    data['owner'] = {'id': cert.user_id, 'username': owner.username if owner else None}
    return _apply_display(data, display)


@api_learning_bp.route('/learning/certificates/<kind>/<int:cid>/display', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_certificate_display(kind, cid):
    """公开 / 取消公开一份证书（仅本人）。

    登记即可公开：教师核验状态只作为角标跟着展示，不当公开门禁——现实里大量证书
    （校内奖/公司证/旧证）根本不会来走这套核验，卡住只会把功能堵死。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if kind not in CERT_KIND_LABELS:
        return jsonify({'message': '未知证书类型：' + kind, 'kinds': sorted(CERT_KIND_LABELS)}), 400
    cert = _cert_obj(kind, cid)
    if not cert or cert.user_id != user.id:
        return jsonify({'message': '证书不存在'}), 404
    data = request.get_json(silent=True) or {}
    if 'is_public' not in data:
        return jsonify({'message': '请提供 is_public'}), 400
    on = bool(data.get('is_public'))
    d = _ensure_display(user.id, kind, cid)
    d.is_public = on
    db.session.commit()
    return jsonify({'message': '已公开到证书广场' if on else '已从证书广场撤下',
                    'is_public': on, 'views': int(d.views or 0),
                    'share_post_id': d.share_post_id})


@api_learning_bp.route('/learning/certificates/square', methods=['GET'])
@limiter.limit('60/minute')
def api_certificate_square():
    """证书广场：全站公开证书的卡片墙，可按类型/类别/关键词筛，按最新/最热排。

    展示态与证书本体分家后，这里必须自己拼「取公开行 -> 回源取证书 -> 脱敏」这一段；
    候选集每类上限 500 份（荣誉类内容量级远小于此），换来的是三类证书共用一套
    公开/浏览/分享语义，且系统颁发的证书行始终不被写。

    owner=<uid> 用于他人主页拉「他公开的证书」：仍只给脱敏视图，不因为走了主页就多出什么。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    kind = (request.args.get('kind') or '').strip()
    category = (request.args.get('category') or '').strip()
    q = (request.args.get('q') or '').strip()
    sort = request.args.get('sort') or 'latest'
    try:
        owner = int(request.args.get('owner') or 0) or None
    except (TypeError, ValueError):
        owner = None
    try:
        page = max(1, int(request.args.get('page', 1)))
        size = min(60, max(1, int(request.args.get('size', 24))))
    except (TypeError, ValueError):
        page, size = 1, 24

    kinds = [kind] if kind in CERT_KIND_LABELS else list(CERT_KIND_LABELS)
    items = []
    for k in kinds:
        model = _cert_model_of(k)
        if model is None:
            continue
        displays = (db.session.query(CertificateDisplay)
                    .filter(CertificateDisplay.cert_kind == k,
                            CertificateDisplay.is_public.is_(True))
                    .limit(500).all())
        if not displays:
            continue
        shown = {d.cert_id: d for d in displays}
        certs = model.query.filter(model.id.in_(list(shown))).all()
        for c in certs:
            d = shown.get(c.id)
            # 展示行记的属主与证书对不上就是脏数据（证书被删后重建撞了 id 之类），不参与公开
            if d is None or d.user_id != c.user_id:
                continue
            item = _public_cert_item(k, c)
            if item is None:
                continue
            if category and item.get('category') != category:
                continue
            if q and q.lower() not in ((item.get('title') or '') + (item.get('subtitle') or '')).lower():
                continue
            _apply_display(item, d)
            item['owner'] = {'id': d.user_id, 'username': d.user.username if d.user else None}
            if owner and item['owner']['id'] != owner:
                continue
            items.append(item)

    if sort == 'hot':
        items.sort(key=lambda x: (-x['views'], x.get('earned_at') or ''))
    else:
        items.sort(key=lambda x: x.get('earned_at') or '', reverse=True)
    total = len(items)
    start = (page - 1) * size
    return jsonify({'items': items[start:start + size], 'total': total, 'page': page,
                    'size': size, 'kind_labels': CERT_KIND_LABELS,
                    'category_labels': CERT_CATEGORY_LABELS})


@api_learning_bp.route('/learning/certificates/<kind>/<int:cid>/share', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_certificate_share(kind, cid):
    """把一份证书发成社区经验帖，并顺带公开到证书广场。

    分享即公开：帖子里已经写着证书名称与获证时间，本体还留在私有就是「帖能看、
    证不能看」的割裂。已分享过且原帖还在时直接回原帖 id，避免连点两次在社区里
    刷出两串一模一样的荣誉帖。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if kind not in CERT_KIND_LABELS:
        return jsonify({'message': '未知证书类型：' + kind}), 400
    cert = _cert_obj(kind, cid)
    if not cert or cert.user_id != user.id:
        return jsonify({'message': '证书不存在'}), 404

    display = _ensure_display(user.id, kind, cid)
    if display.share_post_id:
        from database.models import CommunityPost
        alive = db.session.get(CommunityPost, display.share_post_id)
        if alive is not None and not alive.deleted:
            db.session.commit()
            return jsonify({'message': '这份证书已经分享过了', 'post_id': alive.id,
                            'existed': True, 'is_public': bool(display.is_public)}), 200
        display.share_post_id = None

    item = _public_cert_item(kind, cert)
    data = request.get_json(silent=True) or {}
    lines = [f'> 来自为学空间·我的证书（{CERT_KIND_LABELS.get(kind, kind)}）', '',
             f'**{item["title"]}**', '']
    for label, value in (('详情', item.get('subtitle')),
                         ('获证时间', (item.get('earned_at') or '')[:10]),
                         ('系统编号', f'{item["serial_no"]}（站内可核验）'),
                         ('核验状态', item.get('verify_label'))):
        if value:
            lines.append(f'- {label}：{value}')
    note = str(data.get('note') or '').strip()[:500]
    if note:
        lines += ['', f'**我想说的话**：{note}']
    lines += ['', '（证书本体与佐证材料不随帖外发，可在「我的证书」里查看）']

    from utils.community_bridge import sync_to_community
    post = sync_to_community(
        actor_id=user.id,
        category='experience',
        title=f'[荣誉证书] {item["title"]}',
        content='\n'.join(lines),
        tags=CERT_KIND_LABELS.get(kind, kind),
        anonymous=bool(data.get('anonymous')),
    )
    display.is_public = True
    display.share_post_id = post.id
    db.session.commit()

    # 通知是旁路：帖已发成、库已落，写挂不能反过来把分享报成失败（同 v7.12 AI 出题那次教训）
    try:
        create_notification(user.id, '证书已分享到社区',
                            f'「{item["title"]}」已发布为社区经验帖，同时公开在证书广场。',
                            type='success', related_type='community_post', related_id=post.id)
    except Exception:
        db.session.rollback()
        logger.exception('[learning] 证书分享通知创建失败 post_id=%s', post.id)
    return jsonify({'message': '已分享到社区中心', 'post_id': post.id, 'is_public': True}), 201


# ══ v7.19 学习心得：固定三段（感悟与收获 / 心得与总结 / 反思创造）+ 周期归档 ══

_INSIGHT_SECTION_MAX = 4000      # 单段字数上限，与 ai_generate_insight_draft 的截断同档
_INSIGHT_TAG_MAX = 8


def _insight_range(period_type, start=None, end=None, note=None):
    """周期起止 -> (aware UTC 起点, aware UTC 终点, 阶段说明)

    day/week/month 不给起止就按本地日历倒推一个整周期：日界必须走本地，按 UTC 日切会在
    本地 00:00-07:59 少算一天（v5.35 打卡那次的坑）。终点取末日 23:59:59.999999，这样
    iso_local 截前 10 位显示的就是末日而不是次日，前端不必再减一天。
    """
    if period_type not in INSIGHT_PERIOD_LABELS:
        raise ValueError(f'未知周期类型：{period_type}，可选 {sorted(INSIGHT_PERIOD_LABELS)}')
    span = {'day': 1, 'week': 7, 'month': 30}.get(period_type)
    note = (note or '').strip()[:80] or None
    if span:
        today = local_today()
        s = parse_dt(start) if start else local_day_start(today - timedelta(days=span - 1))
        e = parse_dt(end) if end else (local_day_start(today) + timedelta(days=1)
                                       - timedelta(microseconds=1))
        if e < s:
            raise ValueError('周期终点不能早于起点')
        return s, e, note
    s = parse_dt(start) if start else None
    e = parse_dt(end) if end else None
    # 阶段/自定义是「本人自己划的一段」，服务端猜不出来：至少要说清起止或这段叫什么
    if not note and not (s and e):
        raise ValueError('阶段/自定义周期请填写起止日期，或写明阶段名称')
    if s and e and e < s:
        raise ValueError('周期终点不能早于起点')
    return s, e, note


def _insight_period_text(i):
    """周期的中文描述：起止日期或阶段名。卡片与分享正文都取它，免得各处各拼一套。"""
    text = ''
    if i.period_start and i.period_end:
        s, e = fmt_local(i.period_start, '%Y-%m-%d'), fmt_local(i.period_end, '%Y-%m-%d')
        text = s if s == e else f'{s} ~ {e}'
    elif i.period_start:
        text = f'{fmt_local(i.period_start, "%Y-%m-%d")} 起'
    if i.period_note:
        text = f'{i.period_note}（{text}）' if text else i.period_note
    return text or INSIGHT_PERIOD_LABELS.get(i.period_type, i.period_type)


def _kind_labels(kind):
    """成果形态 → 段名表。论文七段、心得三段，其余一律按心得兜底。"""
    return PAPER_SECTION_LABELS if kind == 'paper' else INSIGHT_SECTION_LABELS


def _insight_sections(i):
    """按 kind 取段内容：心得读三列，论文读 paper_json（缺失的键补空串）。"""
    if (i.kind or 'insight') == 'paper':
        raw = i.paper_json if isinstance(i.paper_json, dict) else {}
        return {k: str(raw.get(k) or '') for k in PAPER_SECTION_LABELS}
    return {k: getattr(i, k) or '' for k in INSIGHT_SECTION_LABELS}


def _clean_paper_sections(data):
    """论文七段清洗：逐段限长，全空拒存；关键词只收敛长度，不强制格式。"""
    sections = {}
    for key, label in PAPER_SECTION_LABELS.items():
        text = str(data.get(key) or '').strip()
        if len(text) > _INSIGHT_SECTION_MAX:
            raise ValueError(f'{label} 过长（单段上限 {len(text)} 字，'
                             f'限 {_INSIGHT_SECTION_MAX} 字）')
        sections[key] = text
    if not any(sections.values()):
        raise ValueError('论文各段里至少要填写一段')
    return sections


def _insight_to_dict(i, with_content=True):
    """成果序列化：列表给各段前 60 字预览 + 字数，详情给全文与关联的计划/知识点。

    v7.26 起同一张表承载心得与论文，段名与段内容都按 kind 分流，
    前端只照 section_labels 遍历，不必为两种形态写两套模板。
    """
    kind = i.kind or 'insight'
    labels = _kind_labels(kind)
    sections = _insight_sections(i)
    d = {
        'id': i.id, 'title': i.title,
        'kind': kind, 'kind_label': INSIGHT_KIND_LABELS.get(kind, kind),
        'period_type': i.period_type,
        'period_label': INSIGHT_PERIOD_LABELS.get(i.period_type, i.period_type),
        'period_start': iso_local(i.period_start), 'period_end': iso_local(i.period_end),
        'period_note': i.period_note, 'period_text': _insight_period_text(i),
        'tags': list(i.tags or []), 'source': i.source,
        'attachments': _attachments_out_items(
            _normalize_attachments(i.attachment_json or []),
            f'/api/learning/insights/{i.id}/attachments'),
        'plan_id': i.plan_id, 'knowledge_point_id': i.knowledge_point_id,
        'is_public': bool(i.is_public), 'views': int(i.views or 0),
        'share_post_id': i.share_post_id,
        'share_moment_id': i.share_moment_id,
        'section_labels': labels,
        'created_at': iso_local(i.created_at), 'updated_at': iso_local(i.updated_at),
        'word_count': sum(len(v) for v in sections.values()),
    }
    for key, text in sections.items():
        if with_content:
            d[key] = text
        else:
            d.setdefault('previews', {})[key] = text[:60]
    if with_content:
        d['plan_title'] = i.plan.title if i.plan else None
        d['kp_name'] = i.knowledge_point.name if i.knowledge_point else None
    return d


def _clean_insight_sections(data):
    """三段清洗：逐段限长，三段全空直接拒——一条心得至少得说出点东西来。

    「至少两段」这种要求会把人挡在门口：现实里很多人只写反思那一栏，那也是一条心得。
    """
    sections = {}
    for key in INSIGHT_SECTION_LABELS:
        text = str(data.get(key) or '').strip()
        if len(text) > _INSIGHT_SECTION_MAX:
            raise ValueError(f'{INSIGHT_SECTION_LABELS[key]} 过长（单段上限 {len(text)} 字，'
                             f'限 {_INSIGHT_SECTION_MAX} 字）')
        sections[key] = text
    if not any(sections.values()):
        raise ValueError('三段里至少要填写一段')
    return sections


def _clean_insight_tags(value):
    """标签口径同笔记与社区：单项 ≤20 字、总数 ≤8、去重、拒含斜杠的（斜杠是路由分隔符）。"""
    if not value:
        return []
    if isinstance(value, str):
        value = value.replace('，', ',').replace('、', ',').split(',')
    if not isinstance(value, (list, tuple)):
        return []
    tags = []
    for item in value:
        t = str(item or '').strip().lstrip('#')[:20]
        if not t or '/' in t or t in tags:
            continue
        tags.append(t)
        if len(tags) >= _INSIGHT_TAG_MAX:
            break
    return tags


def _insight_facts(user_id, days=7):
    """把一段周期的学习数据压成给 AI 的事实清单（纯文本，供 ai_generate_insight_draft）

    只给聚合数字与知识点名字：题目正文、笔记与资料原文一概不外传——AI 需要知道的是
    「做了什么、做到什么程度」，怎么看待这些必须由用户自己写。数据薄也照常出清单，
    服务端把 0 也写进去，模型那边就会转成引导式提问而不是编一段假的努力出来。
    """
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 120))     # 不能写 days or 7：0 会被悄悄换成 7
    ov = _report_overview_payload(user_id, days)
    cutoff = utcnow() - timedelta(days=days)
    lines = [f'统计区间：最近 {days} 天（截至 {fmt_local(utcnow(), "%Y-%m-%d")}）']
    if ov['total_questions']:
        lines.append(f"- 练习题量 {ov['total_questions']} 道，答对 {ov['correct_count']} 道，"
                     f"正确率 {ov['score_ratio'] * 100:.0f}%")
    else:
        lines.append('- 区间内没有练习题量')
    lines.append(f"- 有效学习时长 {ov['total_time_sec'] // 60} 分钟，学习会话 {ov['sessions_count']} 次")
    lines.append(f"- 错题本累计 {ov['wrong_total']} 条，已攻克 {ov['wrong_mastered']} 条，"
                 f"未攻克 {ov['wrong_unmastered']} 条")
    lines.append(f"- 进行中的学习计划 {ov['active_plans']} 个")

    checkins = StudyCheckin.query.filter_by(user_id=user_id).filter(
        StudyCheckin.day >= local_today() - timedelta(days=days - 1)).all()
    lines.append(f'- 打卡 {len(checkins)} 天，累计 {sum(c.minutes or 0 for c in checkins)} 分钟，'
                 f'完成任务 {sum(c.tasks_done or 0 for c in checkins)} 项')
    moods = [c.mood for c in checkins if c.mood]
    if moods:
        top = max(set(moods), key=moods.count)
        lines.append(f'- 打卡心情出现最多的是 {top}（{moods.count(top)}/{len(moods)} 次）')

    tasks = (db.session.query(StudyPlanTask)
             .join(StudyPlan, StudyPlanTask.plan_id == StudyPlan.id)
             .filter(StudyPlan.user_id == user_id).all())
    done_cnt = sum(1 for t in tasks
                   if t.status == 'done' and t.done_at and t.done_at >= cutoff)
    open_cnt = sum(1 for t in tasks if t.status != 'done')
    lines.append(f'- 计划任务：区间内完成 {done_cnt} 项，仍待办 {open_cnt} 项')

    mat_q = StudyMaterial.query.filter(StudyMaterial.user_id == user_id,
                                       StudyMaterial.updated_at >= cutoff,
                                       StudyMaterial.status == 'active')
    lines.append(f'- 区间内新增或更新学习资料 {mat_q.count()} 份，'
                 f'学习笔记 {StudyNote.query.filter(StudyNote.user_id == user_id, StudyNote.updated_at >= cutoff).count()} 篇')
    from ai_service.services import MATERIAL_KIND_NAMES
    kind_rows = (db.session.query(StudyMaterial.kind, func.count(StudyMaterial.id))
                 .filter(StudyMaterial.user_id == user_id,
                         StudyMaterial.updated_at >= cutoff,
                         StudyMaterial.status == 'active')
                 .group_by(StudyMaterial.kind).all())
    if kind_rows:
        lines.append('- 资料构成：' + '、'.join(
            f'{MATERIAL_KIND_NAMES.get(k, k)} {n} 份' for k, n in kind_rows))

    masteries = (KnowledgeMastery.query.filter_by(user_id=user_id)
                 .order_by(KnowledgeMastery.level.asc()).limit(5).all())
    weak = [f'{m.knowledge_point.name}（原始掌握度 {m.level:.0f}）'
            for m in masteries if m.knowledge_point]
    if weak:
        lines.append('- 掌握度最低的知识点：' + '、'.join(weak))
    return '\n'.join(lines)


@api_learning_bp.route('/learning/insights', methods=['GET'])
def api_insight_list():
    """成果列表：按 kind（心得/论文）/周期/标签/关键词筛选，返回各段预览与计数。

    v7.26 起同一端点承载两种形态：kind 默认 insight，论文不按周期聚合，
    tabs 只留一个「全部」，免得前端为两类成果各写一套筛选条。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    kind = (request.args.get('kind') or 'insight').strip()
    if kind not in INSIGHT_KIND_LABELS:
        kind = 'insight'
    labels = _kind_labels(kind)
    period = (request.args.get('period') or '').strip()
    tag = (request.args.get('tag') or '').strip()
    q = (request.args.get('q') or '').strip()
    try:
        page = max(1, int(request.args.get('page', 1)))
        size = min(50, max(1, int(request.args.get('size', 10))))
    except (TypeError, ValueError):
        page, size = 1, 10

    rows = (StudyInsight.query.filter_by(user_id=user.id, kind=kind)
            .order_by(StudyInsight.updated_at.desc()).all())
    if kind == 'paper':
        tabs = {'all': len(rows)}
    else:
        tabs = {k: 0 for k in INSIGHT_PERIOD_LABELS}
        for r in rows:
            tabs[r.period_type] = tabs.get(r.period_type, 0) + 1
        tabs['all'] = len(rows)

    items = []
    for r in rows:
        if kind != 'paper' and period and period != 'all' and r.period_type != period:
            continue
        if tag and tag not in (r.tags or []):
            continue
        if q:
            hay = ' '.join([r.title, _insight_period_text(r), ' '.join(r.tags or [])]
                           + list(_insight_sections(r).values()))
            if q.lower() not in hay.lower():
                continue
        items.append(_insight_to_dict(r, with_content=False))
    total = len(items)
    start = (page - 1) * size
    return jsonify({'items': items[start:start + size], 'total': total, 'page': page,
                    'size': size, 'kind': kind, 'tabs': tabs,
                    'period_labels': INSIGHT_PERIOD_LABELS,
                    'section_labels': labels})


@api_learning_bp.route('/learning/insights', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_insight_create():
    """新建心得：标题留空时按周期自动起名（先让人写下来，标题不是门槛）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    kind = (data.get('kind') or 'insight').strip()
    if kind not in INSIGHT_KIND_LABELS:
        return jsonify({'message': '成果类型只能是 insight（心得）或 paper（论文）'}), 400
    period_type = (data.get('period_type') or 'week').strip()
    try:
        sections = _clean_paper_sections(data) if kind == 'paper' \
            else _clean_insight_sections(data)
        s, e, note = _insight_range(period_type, data.get('period_start'),
                                    data.get('period_end'), data.get('period_note'))
    except ValueError as err:
        return jsonify({'message': str(err)}), 400
    raw_title = str(data.get('title') or '').strip()
    if raw_title and len(raw_title) > _INSIGHT_TITLE_MAX:
        return jsonify({'message': f'心得标题长度不能超过 {_INSIGHT_TITLE_MAX} 字符'}), 400
    i = StudyInsight(
        user_id=user.id, kind=kind,
        title=raw_title or (f'{INSIGHT_PERIOD_LABELS[period_type]}学习心得'
                            if kind == 'insight' else '学术论文'),
        period_type=period_type, period_start=s, period_end=e, period_note=note,
        tags=_clean_insight_tags(data.get('tags')),
        attachment_json=_normalize_attachments(data.get('attachments')) or None,
        plan_id=data.get('plan_id') or None,
        knowledge_point_id=data.get('knowledge_point_id') or None,
        source='ai_draft' if data.get('source') == 'ai_draft' else 'manual',
        is_public=False, views=0,
        paper_json=sections if kind == 'paper' else None,
        **(sections if kind == 'insight' else {}),
    )
    db.session.add(i)
    db.session.commit()
    return jsonify({'message': '论文已保存' if kind == 'paper' else '心得已保存',
                    'insight': _insight_to_dict(i)}), 201


@api_learning_bp.route('/learning/insights/ai-draft', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_insight_ai_draft():
    """AI 心得初稿：按最近 N 天学习数据生成三段草稿，不落库，回前端编辑后再保存。

    额度三步走与讲解卡同构；AI 挂掉时 services 内部降级成「把真实数据列出来 + 留待填写」
    的框架而不是报错——初稿本来就是给人改的，给不出漂亮话也不能把入口堵死。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    try:
        days = max(1, min(int(data.get('days') or 7), 120))
    except (TypeError, ValueError):
        days = 7
    focus = str(data.get('focus') or '').strip()[:200] or None

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429
    t0 = time.perf_counter()
    try:
        facts = _insight_facts(user.id, days)
    except Exception:
        logger.exception('[learning] 心得数据摘要拼装失败')
        return jsonify({'message': '学习数据读取失败，请稍后重试'}), 500
    from ai_service.services import ai_generate_insight_draft
    try:
        draft, degraded = ai_generate_insight_draft(db.session, facts, focus)
    except ValueError as err:
        return jsonify({'message': str(err)}), 400
    charge_ai_quota(user)
    log_ai_usage(user.id, 'insight', 'degraded' if degraded else 'success',
                 (time.perf_counter() - t0) * 1000)
    db.session.commit()
    return jsonify({'draft': draft, 'degraded': degraded, 'facts': facts, 'days': days,
                    'section_labels': INSIGHT_SECTION_LABELS,
                    'message': '已生成初稿，请修改后再保存' if not degraded
                               else 'AI 暂不可用，已按你的学习数据列出待填写框架'})


@api_learning_bp.route('/learning/insights/user/<int:uid>', methods=['GET'])
def api_insight_user_public(uid):
    """他人主页：某人公开的心得列表（只给预览，正文仍走详情接口）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    rows = (StudyInsight.query.filter_by(user_id=uid, is_public=True)
            .order_by(StudyInsight.updated_at.desc()).limit(50).all())
    owner = db.session.get(User, uid)
    return jsonify({'items': [_insight_to_dict(r, with_content=False) for r in rows],
                    'username': owner.username if owner else None})


@api_learning_bp.route('/learning/insights/<int:iid>', methods=['GET'])
def api_insight_detail(iid):
    """心得详情：本人全量；他人只能读已公开的，并计一次浏览。

    未公开对外与「不存在」同口径，不回「无权限」——否则公开开关就成了探测别人
    写过哪些心得的探针。教师也没有默认读权：心得是私人复盘，不是作业。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i:
        return jsonify({'message': '心得不存在'}), 404
    if i.user_id != user.id:
        if not i.is_public:
            return jsonify({'message': '心得不存在'}), 404
        i.views = int(i.views or 0) + 1
        db.session.commit()
        owner = db.session.get(User, i.user_id)
        data = _insight_to_dict(i)
        # 公开心得不外显关联的计划标题以外的私人线索：知识点与预览都是本人写的内容，保留
        data['owner'] = {'id': i.user_id, 'username': owner.username if owner else None}
        return jsonify(data)
    return jsonify(_insight_to_dict(i))


@api_learning_bp.route('/learning/insights/<int:iid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_insight_update(iid):
    """修改心得（仅本人）：三段、周期、标签、关联项都可改，公开状态另走 public 接口。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or i.user_id != user.id:
        return jsonify({'message': '心得不存在'}), 404
    data = request.get_json(silent=True) or {}
    kind = i.kind or 'insight'
    period_type = (data.get('period_type') or i.period_type).strip()
    try:
        if kind == 'paper':
            sections = _clean_paper_sections(data) if any(
                k in data for k in PAPER_SECTION_LABELS) else None
        else:
            sections = _clean_insight_sections(data) if any(
                k in data for k in INSIGHT_SECTION_LABELS) else None
        s, e, note = _insight_range(period_type, data.get('period_start') or (i.period_start and iso_local(i.period_start)),
                                    data.get('period_end') or (i.period_end and iso_local(i.period_end)),
                                    data.get('period_note', i.period_note))
    except ValueError as err:
        return jsonify({'message': str(err)}), 400
    if 'title' in data:
        t = str(data.get('title') or '').strip()[:200]
        if not t:
            return jsonify({'message': '标题不能为空'}), 400
        i.title = t
    i.period_type, i.period_start, i.period_end, i.period_note = period_type, s, e, note
    if 'tags' in data:
        i.tags = _clean_insight_tags(data.get('tags'))
    if 'attachments' in data:
        i.attachment_json = _normalize_attachments(data.get('attachments')) or None
    if 'plan_id' in data:
        i.plan_id = data.get('plan_id') or None
    if 'knowledge_point_id' in data:
        i.knowledge_point_id = data.get('knowledge_point_id') or None
    if sections:
        if kind == 'paper':
            i.paper_json = sections
        else:
            for key, text in sections.items():
                setattr(i, key, text)
    db.session.commit()
    return jsonify({'message': '已保存', 'insight': _insight_to_dict(i)})


@api_learning_bp.route('/learning/insights/<int:iid>', methods=['DELETE'])
def api_insight_delete(iid):
    """删除心得（仅本人）。已分享出去的社区帖不跟着删：帖子在社区有独立的删除流程。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or i.user_id != user.id:
        return jsonify({'message': '心得不存在'}), 404
    db.session.delete(i)
    db.session.commit()
    return jsonify({'message': '已删除'})


@api_learning_bp.route('/learning/insights/<int:iid>/attachments/<int:idx>/download', methods=['GET'])
def api_insight_attachment_download(iid, idx):
    """心得附件下载/内联预览：本人或已公开的心得可读。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or (i.user_id != user.id and not i.is_public):
        return jsonify({'message': '心得不存在'}), 404
    atts = i.attachment_json or []
    if idx < 0 or idx >= len(atts) or not isinstance(atts[idx], dict):
        return jsonify({'message': '附件不存在'}), 404
    att = atts[idx]
    inline = request.args.get('inline') == '1'
    return send_from_directory(_UPLOAD_DIR, os.path.basename(att.get('stored_name') or ''),
                               as_attachment=not inline,
                               download_name=att.get('name') or att.get('filename'))


@api_learning_bp.route('/learning/insights/<int:iid>/public', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_insight_public(iid):
    """公开 / 撤下心得（仅本人）：公开后他人可在其主页与详情读到全文。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or i.user_id != user.id:
        return jsonify({'message': '心得不存在'}), 404
    data = request.get_json(silent=True) or {}
    if 'is_public' not in data:
        return jsonify({'message': '请提供 is_public'}), 400
    i.is_public = bool(data.get('is_public'))
    db.session.commit()
    return jsonify({'message': '已公开' if i.is_public else '已设为私有',
                    'is_public': i.is_public, 'views': int(i.views or 0)})


def _insight_moment_excerpt(text, limit=500):
    """从 Markdown 正文里取一段可作短动态的纯文本摘要（去标记、去引用行）。"""
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('>'):
            continue
        lines.append(re.sub(r'^#{1,6}\s*', '', line))
    return ' '.join(lines)[:limit]


def _publish_community_moment(user, kind_name, title, body_text, anonymous):
    """把一份学习资产发成社区动态（长文形态），返回新建的 CommunityMoment。"""
    from database.models import CommunityMoment
    anon_index = None
    if anonymous:
        max_idx = db.session.query(func.max(CommunityMoment.anon_index)).filter(
            CommunityMoment.author_id == user.id,
            CommunityMoment.is_anonymous == True,  # noqa: E712
        ).scalar()
        anon_index = (max_idx or 0) + 1
    moment = CommunityMoment(
        author_id=user.id,
        content=_insight_moment_excerpt(f'[{kind_name}] {title}\n{body_text}'),
        long_body=body_text[:20000],
        is_long=True,
        visibility='public',
        is_anonymous=bool(anonymous),
        anon_index=anon_index,
    )
    db.session.add(moment)
    db.session.flush()
    return moment


def _publish_insight_moment(user, insight, kind_name, body_text, anonymous):
    """把成果整篇发成一条社区动态（长文形态），返回新建的 CommunityMoment。"""
    return _publish_community_moment(user, kind_name, insight.title, body_text, anonymous)


def _notify_share(user_id, title, content, related_type, related_id):
    """发布成功的站内通知：旁路逻辑，写挂只记日志，不能反过来把发布报成失败。"""
    try:
        create_notification(user_id, title, content, type='success',
                            related_type=related_type, related_id=related_id)
    except Exception:
        db.session.rollback()
        logger.exception('[learning] 发布通知创建失败 related=%s:%s', related_type, related_id)


@api_learning_bp.route('/learning/insights/<int:iid>/share', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_insight_share(iid):
    """把心得发成社区经验帖，并顺带公开。

    分享即公开：正文都整篇贴到社区里了，本体还标私有就是「帖能看、心得不能看」的割裂，
    浏览数也无处累计。原帖还在时直接回原帖 id，连点两次不会刷出两串一样的经验帖。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or i.user_id != user.id:
        return jsonify({'message': '心得不存在'}), 404
    data = request.get_json(silent=True) or {}
    target = (data.get('target') or 'post').strip()
    if target not in ('post', 'moment'):
        return jsonify({'message': '分享目标只能是 post（社区帖子）或 moment（微博动态）'}), 400
    kind = i.kind or 'insight'
    labels = _kind_labels(kind)
    kind_name = INSIGHT_KIND_LABELS.get(kind, kind)
    text = _insight_to_dict(i)
    body = [f'> 来自为学空间·{kind_name}（{text["period_text"]}）', '']
    for key, label in labels.items():
        seg = (text.get(key) or '').strip()
        if seg:
            body += [f'## {label}', '', seg, '']
    if not any((text.get(k) or '').strip() for k in labels):
        return jsonify({'message': f'{kind_name}还是空的，先写点内容再分享'}), 400
    note = str(data.get('note') or '').strip()[:300]
    if note:
        body += ['---', '', note]
    body_text = '\n'.join(body)

    if target == 'moment':
        if i.share_moment_id:
            from database.models import CommunityMoment
            alive = db.session.get(CommunityMoment, i.share_moment_id)
            if alive is not None and not alive.deleted:
                # 之前发过但可能中途被设回私有：回原动态的同时补回公开，保持「帖在即公开」
                if not i.is_public:
                    i.is_public = True
                    db.session.commit()
                return jsonify({'message': '这篇内容已经发过动态了', 'moment_id': alive.id,
                                'existed': True, 'is_public': True}), 200
            i.share_moment_id = None
        moment = _publish_insight_moment(user, i, kind_name, body_text,
                                          bool(data.get('anonymous')))
        i.is_public = True
        i.share_moment_id = moment.id
        db.session.commit()
        try:
            create_notification(user.id, '已发布到社区动态',
                                f'「{i.title}」已发布为社区动态。',
                                type='success', related_type='community_moment',
                                related_id=moment.id)
        except Exception:
            db.session.rollback()
            logger.exception('[learning] 成果分享动态通知创建失败 moment_id=%s', moment.id)
        return jsonify({'message': '已发布到社区动态', 'moment_id': moment.id,
                        'is_public': True, 'target': 'moment'}), 201

    if i.share_post_id:
        from database.models import CommunityPost
        alive = db.session.get(CommunityPost, i.share_post_id)
        if alive is not None and not alive.deleted:
            if not i.is_public:
                i.is_public = True
                db.session.commit()
            return jsonify({'message': '这篇内容已经分享过了', 'post_id': alive.id,
                            'existed': True, 'is_public': True}), 200
        i.share_post_id = None

    from utils.community_bridge import sync_to_community
    category = 'resource' if kind == 'paper' else 'experience'
    post = sync_to_community(
        actor_id=user.id,
        category=category,
        title=f'[{kind_name}] {i.title}'[:100],
        content=body_text,
        tags=list(i.tags or []) + ([kind_name] if kind == 'paper' else [text['period_label']]),
        anonymous=bool(data.get('anonymous')),
    )
    i.is_public = True
    i.share_post_id = post.id
    db.session.commit()

    # 通知是旁路：帖已发成、库已落，写挂不能反过来把分享报成失败
    try:
        create_notification(user.id, '内容已分享到社区',
                            f'「{i.title}」已发布为社区帖子。',
                            type='success', related_type='community_post', related_id=post.id)
    except Exception:
        db.session.rollback()
        logger.exception('[learning] 成果分享通知创建失败 post_id=%s', post.id)
    return jsonify({'message': '已分享到社区中心', 'post_id': post.id,
                    'is_public': True, 'target': 'post'}), 201


def _parse_markdown_insight(content, labels):
    """按「## 段名」把 .md 正文拆成段；未命中段名的正文归入首段。

    标题取首个未命中段名的一级标题（# xxx）；命中段名的小标题一律视为分节。
    """
    label_to_key = {label: key for key, label in labels.items()}
    first_key = next(iter(labels))
    sections = {k: [] for k in labels}
    title, current, preamble = None, None, []
    for raw in (content or '').splitlines():
        m = re.match(r'^(#{1,3})\s+(.*)$', raw.strip())
        if m:
            level, heading = len(m.group(1)), m.group(2).strip()
            if level == 1 and title is None and heading not in label_to_key:
                title = heading
                continue
            key = label_to_key.get(heading)
            if key:
                current = key
                continue
        (sections[current] if current else preamble).append(raw)
    out = {k: '\n'.join(v).strip() for k, v in sections.items()}
    if preamble and not out[first_key]:
        out[first_key] = '\n'.join(preamble).strip()
    return title, out


@api_learning_bp.route('/learning/insights/<int:iid>/export.md', methods=['GET'])
def api_insight_export_md(iid):
    """导出为 Markdown：本人或已公开成果可下载，段名与编辑页一致。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    i = db.session.get(StudyInsight, iid)
    if not i or (i.user_id != user.id and not i.is_public):
        return jsonify({'message': '内容不存在'}), 404
    kind = i.kind or 'insight'
    labels = _kind_labels(kind)
    sections = _insight_sections(i)
    meta = [f'> 类型：{INSIGHT_KIND_LABELS.get(kind, kind)}',
            f'> 周期：{_insight_period_text(i)}',
            f'> 更新时间：{fmt_local(i.updated_at, "%Y-%m-%d %H:%M")}']
    if i.tags:
        meta.append('> 标签：' + '、'.join(i.tags))
    lines = [f'# {i.title}', ''] + meta + ['']
    for key, label in labels.items():
        seg = (sections.get(key) or '').strip()
        if seg:
            lines += [f'## {label}', '', seg, '']
    atts = _normalize_attachments(i.attachment_json or [])
    if atts:
        lines += ['## 附件', '']
        lines += [f'- {a.get("name") or a.get("filename") or "附件"}' for a in atts]
        lines.append('')
    body = '\n'.join(lines).rstrip() + '\n'
    filename = re.sub(r'[\\/:*?"<>|\r\n]+', '_', i.title or 'export').strip()[:60] or 'export'
    return Response(
        body, mimetype='text/markdown; charset=utf-8',
        headers={'Content-Disposition':
                 f"attachment; filename=export.md; filename*=UTF-8''{quote(filename)}.md"})


@api_learning_bp.route('/learning/insights/import', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_insight_import_md():
    """导入 .md：前端读文件后把全文放到 content，这里按段名还原分段并落库。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    content = str(data.get('content') or '').strip()
    if not content:
        return jsonify({'message': '请先选择要导入的 Markdown 文件'}), 400
    if len(content) > 60000:
        return jsonify({'message': 'Markdown 文件过大（上限 60000 字符）'}), 400
    kind = (data.get('kind') or 'insight').strip()
    if kind not in INSIGHT_KIND_LABELS:
        return jsonify({'message': '成果类型只能是 insight（心得）或 paper（论文）'}), 400
    labels = _kind_labels(kind)
    md_title, sections = _parse_markdown_insight(content, labels)
    try:
        sections = _clean_paper_sections(sections) if kind == 'paper' \
            else _clean_insight_sections(sections)
        period_type = (data.get('period_type') or 'week').strip() or 'week'
        s, e, note = _insight_range(period_type, data.get('period_start'),
                                    data.get('period_end'), data.get('period_note'))
    except ValueError as err:
        return jsonify({'message': str(err)}), 400
    title = str(data.get('title') or '').strip()[:200] or (md_title or '')[:200]
    i = StudyInsight(
        user_id=user.id, kind=kind,
        title=title or f'导入的{INSIGHT_KIND_LABELS[kind]}',
        period_type=period_type, period_start=s, period_end=e, period_note=note,
        tags=_clean_insight_tags(data.get('tags')),
        source='manual', is_public=False, views=0,
        paper_json=sections if kind == 'paper' else None,
        **(sections if kind == 'insight' else {}),
    )
    db.session.add(i)
    db.session.commit()
    return jsonify({'message': '已导入', 'insight': _insight_to_dict(i)}), 201


# ══ v4.4 学习体验升级：AI 会话持久化/流式 · 错题归因 · 专注计时 · 打卡心情 · 自由笔记 · 讲解卡 · 图片上传 ══

# ── AI 学习助手会话 ──────────────────────────────────────────────

def _conversation_to_dict(c, with_unread=False):
    return {'id': c.id, 'title': c.title, 'context': c.context,
            'message_count': len(c.messages),
            'created_at': iso_local(c.created_at), 'updated_at': iso_local(c.updated_at)}


@api_learning_bp.route('/learning/ai-conversations', methods=['GET'])
def api_ai_conversation_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    convs = AiChatConversation.query.filter_by(user_id=user.id) \
        .order_by(AiChatConversation.updated_at.desc()).limit(50).all()
    return jsonify({'items': [_conversation_to_dict(c) for c in convs]})


@api_learning_bp.route('/learning/ai-conversations', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_ai_conversation_create():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip() or '新的对话'
    if len(title) > _AICHAT_TITLE_MAX:
        return jsonify({'message': f'对话标题长度不能超过 {_AICHAT_TITLE_MAX} 字符'}), 400
    context = str(data.get('context') or '').strip() or None
    if context and len(context) > _AICHAT_CONTEXT_MAX:
        return jsonify({'message': f'上下文长度不能超过 {_AICHAT_CONTEXT_MAX} 字符'}), 400
    conv = AiChatConversation(
        user_id=user.id,
        title=title,
        context=context,
    )
    db.session.add(conv)
    db.session.commit()
    return jsonify({'message': '已创建', 'conversation': _conversation_to_dict(conv)})


@api_learning_bp.route('/learning/ai-conversations/<int:cid>/messages', methods=['GET'])
def api_ai_conversation_messages(cid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    conv = db.session.get(AiChatConversation, cid)
    if not conv or conv.user_id != user.id:
        return jsonify({'message': '会话不存在'}), 404
    items = sorted(conv.messages, key=lambda m: m.id)
    return jsonify({
        'conversation': _conversation_to_dict(conv),
        'items': [{'id': m.id, 'role': m.role, 'content': m.content,
                   'degraded': m.degraded, 'created_at': iso_local(m.created_at)} for m in items],
    })


@api_learning_bp.route('/learning/ai-conversations/<int:cid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_ai_conversation_delete(cid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    conv = db.session.get(AiChatConversation, cid)
    if not conv or conv.user_id != user.id:
        return jsonify({'message': '会话不存在'}), 404
    db.session.delete(conv)
    db.session.commit()
    return jsonify({'message': '已删除'})


@api_learning_bp.route('/learning/ai-chat/stream', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_learning_ai_chat_stream():
    """SSE 流式学习助手对话：逐 token 推送 delta，完成后双端消息落库；
    AI 不可用时推送规则化降级回复并标记 degraded"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    message = str(data.get('message') or '').strip()[:4000]
    context = str(data.get('context') or '').strip()[:600]
    if not message:
        return jsonify({'message': '请输入您的问题'}), 400

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429
    t0 = time.perf_counter()

    cid = data.get('conversation_id')
    conv = db.session.get(AiChatConversation, cid) if cid else None
    if conv and conv.user_id != user.id:
        return jsonify({'message': '会话不存在'}), 404
    if not conv:
        conv = AiChatConversation(user_id=user.id, title=message[:30],
                                  context=context[:60] or None)
        db.session.add(conv)
        db.session.flush()

    history = [{'role': m.role, 'content': m.content}
               for m in sorted(conv.messages, key=lambda m: m.id)]
    window = (history + [{'role': 'user', 'content': message}])[-12:]
    db.session.add(AiChatMessage(conversation_id=conv.id, role='user', content=message))
    db.session.commit()   # 用户消息先落库，流式期间不持有事务

    from ai_service.services import build_chat_system, chat_stream_iter
    system = build_chat_system(context)

    def event_gen():
        pieces = []
        yield f"data: {json.dumps({'conversation_id': conv.id}, ensure_ascii=False)}\n\n"
        try:
            for delta in chat_stream_iter(window, system):
                pieces.append(delta)
                yield f"data: {json.dumps({'delta': delta}, ensure_ascii=False)}\n\n"
        finally:
            full = ''.join(pieces)
            degraded = full.startswith('【AI 服务暂不可用')
            if full:
                db.session.add(AiChatMessage(conversation_id=conv.id, role='assistant',
                                             content=full[:8000], degraded=degraded))
                charge_ai_quota(user)
            log_ai_usage(user.id, 'chat_stream',
                         'degraded' if degraded else ('success' if full else 'fail'),
                         (time.perf_counter() - t0) * 1000)
            conv.updated_at = utcnow()
            db.session.commit()
            yield f"data: {json.dumps({'done': True, 'degraded': degraded}, ensure_ascii=False)}\n\n"

    return Response(stream_with_context(event_gen()), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


# ── 错题逐题 AI 归因 ────────────────────────────────────────

def _rule_wrong_analysis(question, wrong_answer, wrong_count):
    """AI 不可用时的规则化归因兑底：基于错答形态给出通用建议"""
    objective = question.type in ('single_choice', 'multiple_choice', 'true_false', 'fill_blank')
    lines = [f"本题考察：{question.knowledge or question.type}。"]
    if not (wrong_answer or '').strip():
        lines.append('本次未作答，建议优先补学时并重新挑战本题。')
    elif objective:
        lines.append('答案与正确答案不一致，常见原因是概念辨析不清或审题疏漏，' '请逐条对照解析排查干扰项。')
    else:
        lines.append('主观题作答与参考答案存在差距，建议对照解析拆解得分点，组齐答题提纲。')
    if (wrong_count or 1) >= 2:
        lines.append('该题已多次答错，建议加入今日复习队列重点攻克。')
    return '\n'.join(lines)


@api_learning_bp.route('/learning/wrong-records/<int:wr_id>/analyze', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_wrong_analyze(wr_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    rec = db.session.get(WrongAnswerRecord, wr_id)
    if not rec or rec.user_id != user.id:
        return jsonify({'message': '错题记录不存在'}), 404
    # v5.2 答案门控：来源仍可重答时归因可能泄露答案，暂不提供
    if _source_still_reanswerable(user.id, rec.source_type, rec.source_id):
        return jsonify({'message': '当前来源仍可重答，AI 归因在作答截止/批改完成后开放',
                        'answer_hidden': True}), 403
    question = rec.question
    if not question:
        return jsonify({'message': '关联题目已不存在，无法分析'}), 400

    source = 'ai'
    t0 = time.perf_counter()
    try:
        from ai_service.services import ai_analyze_wrong_answer
        analysis = ai_analyze_wrong_answer(db.session, question,
                                           rec.wrong_answer, rec.wrong_count or 1)
    except Exception:
        logger.exception('错题 AI 归因失败，降级规则建议')
        analysis = _rule_wrong_analysis(question, rec.wrong_answer, rec.wrong_count or 1)
        source = 'rule'
    log_ai_usage(user.id, 'wrong_analyze',
                 'degraded' if source == 'rule' else 'success',
                 (time.perf_counter() - t0) * 1000)
    rec.ai_analysis = (analysis or '').strip()[:4000]
    rec.ai_analyzed_at = utcnow()
    db.session.commit()
    return jsonify({'analysis': rec.ai_analysis, 'source': source,
                    'ai_analyzed_at': iso_local(rec.ai_analyzed_at)})


# ── 专注计时（番茄钟/正计时） ──────────────────────────────────

_FOCUS_MAX_MIN = 180   # 单次计划上限 3 小时


def _focus_to_dict(f):
    elapsed = None
    if f.status == 'running' and f.started_at:
        elapsed = max(0, int((utcnow() - f.started_at).total_seconds()))
    return {'id': f.id, 'topic': f.topic, 'mode': f.mode,
            'planned_min': f.planned_min, 'actual_sec': f.actual_sec,
            'status': f.status, 'elapsed_sec': elapsed,
            'started_at': iso_local(f.started_at),
            'ended_at': iso_local(f.ended_at) if f.ended_at else None}


@api_learning_bp.route('/learning/focus/sessions', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_focus_start():
    """开始专注会话：已有进行中会话则自动作废（dropped）后新建"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    mode = data.get('mode') if data.get('mode') in ('pomodoro', 'stopwatch') else 'pomodoro'
    try:
        planned = int(data.get('planned_min') or 25)
    except (TypeError, ValueError):
        planned = 25
    planned = max(1, min(planned, _FOCUS_MAX_MIN))
    topic = str(data.get('topic') or '').strip() or None
    if topic and len(topic) > _FOCUS_TOPIC_MAX:
        return jsonify({'message': f'专注主题长度不能超过 {_FOCUS_TOPIC_MAX} 字符'}), 400

    stale = FocusSession.query.filter_by(user_id=user.id, status='running').all()
    now = utcnow()
    for s in stale:
        s.status = 'dropped'
        s.actual_sec = max(0, int((now - s.started_at).total_seconds()))
        s.ended_at = now
    f = FocusSession(user_id=user.id, topic=topic,
                     mode=mode, planned_min=planned)
    db.session.add(f)
    db.session.commit()
    return jsonify({'message': '已开始', 'session': _focus_to_dict(f)})


@api_learning_bp.route('/learning/focus/sessions/<int:fid>/finish', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_focus_finish(fid):
    """结束专注会话：服务端按起止时间结算时长；有效专注（≥1分钟）计入当日打卡分钟数"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    f = db.session.get(FocusSession, fid)
    if not f or f.user_id != user.id:
        return jsonify({'message': '专注会话不存在'}), 404
    if f.status != 'running':
        return jsonify({'message': '该会话已结束', 'session': _focus_to_dict(f)})
    data = request.get_json(silent=True) or {}
    abort_early = bool(data.get('abandoned'))
    now = utcnow()
    f.actual_sec = max(0, int((now - f.started_at).total_seconds()))
    f.ended_at = now
    f.status = 'dropped' if abort_early else 'finished'
    minutes = f.actual_sec // 60
    if f.status == 'finished' and minutes >= 1:
        eng.touch_checkin(user.id, minutes=minutes)
    db.session.commit()
    return jsonify({'message': '已结束', 'session': _focus_to_dict(f),
                    'checkin_minutes': minutes if f.status == 'finished' else 0})


@api_learning_bp.route('/learning/focus/stats', methods=['GET'])
def api_focus_stats():
    """近 N 日专注时长统计（默认 14 天）：每日分钟数 + 计划达成率"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    try:
        days = max(1, min(int(request.args.get('days') or 14), 90))
    except (TypeError, ValueError):
        days = 14
    since = utcnow() - timedelta(days=days)
    items = FocusSession.query.filter_by(user_id=user.id, status='finished') \
        .filter(FocusSession.started_at >= since).all()
    per_day = defaultdict(lambda: {'sec': 0, 'planned_sec': 0, 'sessions': 0})
    for f in items:
        # 与打卡一致：UTC 日口径
        key = f.started_at.astimezone(timezone.utc).date().isoformat() if f.started_at else None
        if not key:
            continue
        per_day[key]['sec'] += f.actual_sec or 0
        per_day[key]['planned_sec'] += (f.planned_min or 0) * 60
        per_day[key]['sessions'] += 1
    total_sec = sum(v['sec'] for v in per_day.values())
    return jsonify({'days': days, 'total_min': total_sec // 60,
                    'per_day': [{'day': k, 'minutes': v['sec'] // 60,
                                 'planned_minutes': v['planned_sec'] // 60,
                                 'sessions': v['sessions']} for k, v in sorted(per_day.items())]})


# ── 打卡心情与日志 ──────────────────────────────────────

_MOODS = ('happy', 'calm', 'tired', 'frustrated')


@api_learning_bp.route('/learning/checkin-feel', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_checkin_feel():
    """提交/更新今日打卡心情与总结（行为打卡之外的主动记录，可反复修改）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    mood = str(data.get('mood') or '').strip()
    content = str(data.get('content') or '').strip()
    if mood and mood not in _MOODS:
        return jsonify({'message': '心情取值不合法'}), 400
    if len(content) > 1000:
        return jsonify({'message': '今日总结不能超过 1000 字'}), 400
    if not mood and not content:
        return jsonify({'message': '请至少选择心情或填写总结'}), 400
    c = eng.touch_checkin(user.id)
    if mood:
        c.mood = mood
    if content:
        c.content = content[:1000]
    db.session.commit()
    return jsonify({'message': '已记录', 'day': c.day.isoformat(),
                    'mood': c.mood, 'content': c.content})


@api_learning_bp.route('/learning/checkin-calendar', methods=['GET'])
def api_checkin_calendar():
    """月度打卡日历：每日分钟数/心情/是否打卡，驱动热力图与心情趋势"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    raw = request.args.get('month') or local_today().strftime('%Y-%m')
    try:
        y, m = (int(x) for x in raw.split('-')[:2])
        first = date(y, m, 1)
    except (ValueError, TypeError):
        return jsonify({'message': 'month 格式应为 YYYY-MM'}), 400
    nxt = date(y + (m == 12), (m % 12) + 1, 1)
    rows = StudyCheckin.query.filter_by(user_id=user.id) \
        .filter(StudyCheckin.day >= first, StudyCheckin.day < nxt).all()
    return jsonify({'month': raw, 'days': [{
        'day': c.day.isoformat(), 'minutes': c.minutes or 0,
        'tasks_done': c.tasks_done or 0, 'mood': c.mood,
        'content': (c.content or '')[:120] or None,
    } for c in sorted(rows, key=lambda x: x.day)]})


# ── 自由学习笔记 ──────────────────────────────────────

_NOTE_CONTENT_MAX = 20000

# ── v7.34 Obsidian 属性面板：正文开头 YAML frontmatter（不建表） ──────────
# 属性/别名只存在正文里，Obsidian 与其它 Markdown 工具都认得这个位置，导出即带走；
# 建表则要为「正文里已有一份、库里再存一份」做双向对账，改标题时还要同步两份真值。
# 这里刻意只解析 Obsidian 常用的「键: 值」「键: [a, b]」「键:\n  - a」三种写法：
# 引入 PyYAML 只为读几行属性不值得，而且用户手写嵌套结构只要缩进错一次，整篇就打不开。
_FM_MAX = 4000
_FM_RE = re.compile(r'\A---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)')
_FM_KEY_RE = re.compile(r'^([A-Za-z0-9_\-\u4e00-\u9fa5]+)\s*:\s*(.*)$')


def _parse_frontmatter(text):
    """解析正文开头的 frontmatter，返回 (meta, 去掉该块后的正文)。

    无法识别的行直接跳过但不删正文：meta 只用于展示与索引，正文始终原样保留。
    """
    src = str(text or '')
    m = _FM_RE.match(src)
    if not m:
        return {}, src
    lines = m.group(1)[:_FM_MAX].splitlines()
    meta, i = {}, 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        km = _FM_KEY_RE.match(line.strip())
        if not km:
            continue
        key, raw = km.group(1), km.group(2).strip()
        if not raw:
            arr = []
            while i < len(lines) and re.match(r'^\s*-\s+', lines[i]):
                item = re.sub(r'^\s*-\s+', '', lines[i]).strip().strip('"\'')
                if item:
                    arr.append(item)
                i += 1
            meta[key] = arr
            continue
        if raw.startswith('[') and raw.endswith(']'):
            meta[key] = [x.strip().strip('"\'') for x in raw[1:-1].split(',') if x.strip()]
        else:
            meta[key] = raw.strip('"\'')
    return meta, src[m.end():]


def _note_frontmatter(n):
    """从笔记正文取 (别名列表, 自定义属性)；别名参与双链解析与全局索引。"""
    meta, _ = _parse_frontmatter(n.content or '')
    aliases = meta.pop('aliases', [])
    if isinstance(aliases, str):
        aliases = [a.strip() for a in re.split(r'[,，、]', aliases) if a.strip()]
    if not isinstance(aliases, list):
        aliases = []
    aliases = [str(a).strip()[:100] for a in aliases if str(a).strip()][:20]
    return aliases, meta


_MD_LINK_RE = re.compile(r'!?\[([^\]]*)\]\(([^)\s]*)\)')


def _md_excerpt(text, limit=100):
    """把 Markdown 正文压成卡片摘要：去图片/链接语法（保留链接文字）、代码块、
    标题/列表/引用符号与强调星号，公式折叠为「[公式]」，并压缩空白。

    旧实现 `re.sub('[#*`>-]', '')` 会把正文里的连字符一并删掉，却管不住
    `![图](/uploads/x.png)` 与 `$$\\lim\\dots$$` 这种源码噪声直接露到卡片上，故收敛为专用函数。
    """
    s = text or ''
    s = re.sub(r'```[\s\S]*?```', ' ', s)                    # 代码块整体去掉
    # 公式（先于行内码处理，统一折叠为一个标记，不致摘要被 LaTeX 源码占满）
    s = re.sub(r'\$\$[\s\S]+?\$\$', '[公式]', s)
    s = re.sub(r'\\\([\s\S]+?\\\)', '[公式]', s)
    s = re.sub(r'\\\[([\s\S]+?)\\\]', '[公式]', s)
    # 行内 $...$：沿用 RichContent 的严格口径（首尾不得为空白），避免「$10 与 $20」这类金额被误折叠
    s = re.sub(r'\$([^\s$](?:[^$]*?[^\s$])?)\$', '[公式]', s)
    s = _MD_LINK_RE.sub(lambda m: m.group(1) or ' ', s)      # [文字](链) / ![](链) → 文字
    s = re.sub(r'`([^`]*)`', r'\1', s)                       # 行内码
    s = re.sub(r'^\s{0,3}#{1,6}\s*', '', s, flags=re.M)      # 标题
    s = re.sub(r'^\s{0,3}(?:[-*+]|\d+[.、])\s+', '', s, flags=re.M)  # 列表符号
    s = re.sub(r'^\s{0,3}>\s?', '', s, flags=re.M)           # 引用
    s = re.sub(r'\*\*|\*|~~|==', '', s)                      # 强调/删除线（不动下划线，避免碎标识符）
    s = re.sub(r'\s+', ' ', s).strip()
    return s[:limit]


def _note_to_dict(n, brief=False):
    aliases, props = _note_frontmatter(n)
    d = {'id': n.id, 'title': n.title, 'category': n.category,
         'tags': n.tags or [], 'pinned': bool(n.pinned), 'source': n.source,
         'is_public': bool(n.is_public), 'aliases': aliases, 'properties': props,
         'share_post_id': n.share_post_id, 'share_moment_id': n.share_moment_id,
         'attachments': _attachments_out_items(
             _normalize_attachments(n.attachment_json or []),
             f'/api/learning/attachments/{n.id}'),
         'created_at': iso_local(n.created_at), 'updated_at': iso_local(n.updated_at)}
    if brief:
        d['excerpt'] = _md_excerpt(n.content, 100)
    else:
        d['content'] = n.content
    return d


def _clean_note_tags(raw):
    """标签列表清洗：去重、去空、每项≤20字、最多 8 个"""
    if not isinstance(raw, list):
        return []
    out, seen = [], set()
    for t in raw:
        t = str(t or '').strip()[:20]
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out[:8]


@api_learning_bp.route('/learning/notes', methods=['GET'])
def api_note_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    kw = (request.args.get('q') or '').strip()
    tag = (request.args.get('tag') or '').strip()
    tag_deep = (request.args.get('tag_deep') or '').strip()
    category = (request.args.get('category') or '').strip()
    query = StudyNote.query.filter_by(user_id=user.id)
    if kw:
        like = f'%{kw}%'
        query = query.filter(or_(StudyNote.title.like(like), StudyNote.content.like(like)))
    if tag:
        # tags 为 JSON 字符串数组，用序列化后的带引号片段精确匹配元素
        query = query.filter(StudyNote.tags.like(f'%"{tag}"%'))
    if category:
        query = query.filter_by(category=category)
    if tag_deep:
        # 嵌套标签父级筛选：命中 `父` 本身与 `父/子` 任意层级。刻意在 Python 侧比而
        # 不拼 LIKE '父/%'——标签里允许出现 % 和 _，LIKE 通配会把别人的标签当模式用
        rows = query.order_by(StudyNote.pinned.desc(), StudyNote.updated_at.desc()).limit(1000).all()
        items = [n for n in rows
                 if any(t == tag_deep or str(t).startswith(tag_deep + _NESTED_TAG_SEP)
                        for t in (n.tags or []))][:200]
    else:
        items = query.order_by(StudyNote.pinned.desc(), StudyNote.updated_at.desc()).limit(200).all()
    all_tags = sorted({t for n in StudyNote.query.filter_by(user_id=user.id).all()
                       for t in (n.tags or [])})
    categories = sorted({n.category for n in StudyNote.query.filter_by(user_id=user.id).all()
                         if n.category})
    return jsonify({'total': len(items),
                    'items': [_note_to_dict(n, brief=True) for n in items],
                    'tags': all_tags, 'categories': categories})


@api_learning_bp.route('/learning/notes', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_create():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip()
    content = str(data.get('content') or '').strip()
    if not title:
        return jsonify({'message': '笔记标题不能为空'}), 400
    if len(title) > _NOTE_TITLE_MAX:
        return jsonify({'message': f'笔记标题长度不能超过 {_NOTE_TITLE_MAX} 字符'}), 400
    if len(content) > _NOTE_CONTENT_MAX:
        return jsonify({'message': f'笔记内容不能超过 {_NOTE_CONTENT_MAX} 字'}), 400
    category = str(data.get('category') or '').strip() or None
    if category and len(category) > _NOTE_CATEGORY_MAX:
        return jsonify({'message': f'笔记分类长度不能超过 {_NOTE_CATEGORY_MAX} 字符'}), 400
    n = StudyNote(user_id=user.id, title=title, content=content,
                  category=category,
                  tags=_clean_note_tags(data.get('tags')))
    if 'attachments' in data:
        n.attachment_json = _normalize_attachments(data.get('attachments')) or None
    db.session.add(n)
    db.session.commit()
    _sync_note_links(user, n)
    return jsonify({'message': '已创建', 'note': _note_to_dict(n)})


@api_learning_bp.route('/learning/notes/<int:nid>', methods=['GET'])
def api_note_detail(nid):
    """笔记详情：本人全量；他人只能读已公开的（未公开一律 404，不泄露存在性）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or (n.user_id != user.id and not n.is_public):
        return jsonify({'message': '笔记不存在'}), 404
    data = _note_to_dict(n)
    if n.user_id != user.id:
        owner = db.session.get(User, n.user_id)
        data['owner'] = {'id': n.user_id,
                         'username': owner.username if owner else None}
    return jsonify(data)


def _relink_references(uid, old_title, new_title, exclude_id=None, limit=1000):
    """标题改名后，把本人其它笔记里的 [[旧名]] / [[旧名|别名]] / [[旧名#小节]] 改成新名。

    与 Obsidian 一致：改的是引用文字，不动目标笔记正文；未在正文里出现的旧名不凭空造链接。
    只处理本人笔记（他人笔记不在同一命名空间，替别人改正文是越权）。
    """
    pattern = re.compile(r'\[\[' + re.escape(old_title) + r'(?=[\]\|#])')
    rows = (StudyNote.query.filter(StudyNote.user_id == uid,
                                   StudyNote.id != (exclude_id if exclude_id else -1))
            .order_by(StudyNote.updated_at.desc()).limit(limit).all())
    changed = []
    for m in rows:
        text = m.content or ''
        new_text = pattern.sub('[[' + new_title, text)
        if new_text != text:
            m.content = new_text
            changed.append(m)
    if changed:
        db.session.commit()
        user = db.session.get(User, uid)
        if user:
            for m in changed:
                _sync_note_links(user, m)
    return len(changed)


@api_learning_bp.route('/learning/notes/<int:nid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_update(nid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or n.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    old_title = (n.title or '').strip()
    data = request.get_json(silent=True) or {}
    if 'title' in data:
        title = str(data.get('title') or '').strip()
        if not title:
            return jsonify({'message': '笔记标题不能为空'}), 400
        if len(title) > _NOTE_TITLE_MAX:
            return jsonify({'message': f'笔记标题长度不能超过 {_NOTE_TITLE_MAX} 字符'}), 400
        n.title = title
    if 'content' in data:
        content = str(data.get('content') or '')
        if len(content) > _NOTE_CONTENT_MAX:
            return jsonify({'message': f'笔记内容不能超过 {_NOTE_CONTENT_MAX} 字'}), 400
        n.content = content
    if 'category' in data:
        category = str(data.get('category') or '').strip() or None
        if category and len(category) > _NOTE_CATEGORY_MAX:
            return jsonify({'message': f'笔记分类长度不能超过 {_NOTE_CATEGORY_MAX} 字符'}), 400
        n.category = category
    if 'tags' in data:
        n.tags = _clean_note_tags(data.get('tags'))
    if 'attachments' in data:
        n.attachment_json = _normalize_attachments(data.get('attachments')) or None
    if 'pinned' in data:
        n.pinned = bool(data.get('pinned'))
    db.session.commit()
    # v7.34 标题改名自动改链：只改本人其它笔记正文里的 [[旧名]]，并同步边表
    relinked = 0
    new_title = (n.title or '').strip()
    if old_title and new_title and old_title != new_title:
        relinked = _relink_references(user.id, old_title, new_title, exclude_id=n.id)
    _sync_note_links(user, n)
    return jsonify({'message': '已保存', 'note': _note_to_dict(n), 'relinked': relinked})


@api_learning_bp.route('/learning/notes/<int:nid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_delete(nid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or n.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    db.session.delete(n)
    db.session.commit()
    return jsonify({'message': '已删除'})


# ── v7.28 Obsidian 式双链：图谱与反向链接（只读聚合，零表结构变更） ──
# 口径与前端 frontend/src/utils/wiki.js 的 WIKI_RE 一致，改一处要同步另一处。
# 为什么不建边表：本阶段边是从正文现算的派生数据，落库就要面对「历史笔记回填 +
# PG/SQLite 镜像同步新表 + 改名后边陈旧」三重风险；先按只读聚合上线，边表留到后续
# 单独评估。上限 1000 篇，超出按最近更新截断，避免大账号一次拉全表拖垮请求。
_WIKI_RE = re.compile(r'\[\[([^\]\|#]{1,200})(?:#[^\]\|]*)?(?:\|([^\]]{1,200}))?\]\]')


def _extract_wiki_targets(text):
    """抽取正文里的 [[目标]] 标题，去重保序；别名不参与解析，目标始终是 [[#]] 前那段"""
    out, seen = [], set()
    for m in _WIKI_RE.finditer(str(text or '')):
        t = (m.group(1) or '').strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


@api_learning_bp.route('/learning/notes/graph', methods=['GET'])
def api_note_graph():
    """本人笔记的双链图谱：节点=笔记，边=[[链接]] 解析结果。

    同时给出 missing（引用了但还没有对应笔记的标题），前端据此渲染「待创建」
    链接与孤点提示；反向链接不单独出接口，前端从 edges 反查即可。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    rows = (StudyNote.query.filter_by(user_id=user.id)
            .order_by(StudyNote.updated_at.desc()).limit(1000).all())

    # 同名笔记按 Obsidian 的就近原则取最近更新的一篇，并把这个歧义如实标出来
    title_index, alias_index, ambiguous = {}, {}, set()
    for n in rows:
        t = (n.title or '').strip()
        if not t:
            continue
        if t in title_index:
            ambiguous.add(t)
            continue          # 已按 updated_at 倒序，先入即最近更新者
        title_index[t] = n
        # v7.34 别名参与解析：[[旧名]] 命中目标笔记的 aliases 也算有效链接；
        # 标题优先于别名（同名/同别名时以最近更新的标题为准），歧义不单独报告。
        aliases, _ = _note_frontmatter(n)
        for a in aliases:
            if a and a not in title_index and a not in alias_index:
                alias_index[a] = n

    nodes = [{'id': n.id, 'title': n.title, 'category': n.category,
              'tags': n.tags or [], 'source': n.source, 'is_public': bool(n.is_public),
              'aliases': _note_frontmatter(n)[0],
              'updated_at': iso_local(n.updated_at)} for n in rows]

    edges, missing = [], {}
    seen_edge = set()
    for n in rows:
        for t in _extract_wiki_targets(n.content):
            dst = title_index.get(t) or alias_index.get(t)
            if dst is None:
                missing.setdefault(t, []).append(n.id)
                continue
            if dst.id == n.id:
                continue      # 自链不成边
            if (n.id, dst.id) in seen_edge:
                continue      # 同一目标被标题与别名各引一次，只算一条边
            seen_edge.add((n.id, dst.id))
            edges.append({'source': n.id, 'target': dst.id, 'title': t})

    degree = {}
    for e in edges:
        degree[e['source']] = degree.get(e['source'], 0) + 1
        degree[e['target']] = degree.get(e['target'], 0) + 1
    for node in nodes:
        node['degree'] = degree.get(node['id'], 0)

    return jsonify({
        'total': len(nodes),
        'nodes': nodes,
        'edges': edges,
        'orphans': [node['id'] for node in nodes if node['degree'] == 0],
        'missing': [{'title': t, 'from': ids} for t, ids in
                    sorted(missing.items(), key=lambda kv: -len(kv[1]))[:50]],
        'ambiguous_titles': sorted(ambiguous),
    })


# ── v7.29 Obsidian 第二批：嵌套标签树 / 每日笔记 / Markdown 导入导出 ──────────
# 仍然零迁移：嵌套标签只是 tags 里的斜杠写法（`_clean_note_tags` 本来就不拦斜杠），
# 每日笔记复用「标题 == 上海日历日」这一约定 get-or-create，模板放前端 localStorage
# （属个人写作偏好，不该为它建表，也不该跨设备静默覆盖用户自己改过的模板）。
# 刻意不给 StudyNote.source 加 'daily' 取值：那列有 CHECK 白名单，动它要迁移 +
# 镜像 CHECK 对账白名单同步，用一个 category 字符串就能表达的事不值得担这个风险。
_NESTED_TAG_SEP = '/'
_DAILY_CATEGORY = '每日笔记'
_DAILY_TEMPLATE = (
    '# {date}\n\n'
    '## 今天学了什么\n\n- \n\n'
    '## 卡住的地方\n\n- \n\n'
    '## 明天要做什么\n\n- \n\n'
    '> 想链到别的笔记就敲两个左方括号 `[[`，会弹出候选列表。\n'
)

# v7.34 周期笔记扩展到周记/月记：标题即周期（ISO 周 `2026-W48` / `2026-11`），
# 与日报同一套 get-or-create 语义，仍然零迁移（标题唯一约定即主键）。
_WEEKLY_CATEGORY = '每周笔记'
_MONTHLY_CATEGORY = '每月笔记'
_WEEKLY_TEMPLATE = (
    '# {date}\n\n'
    '## 本周学了什么\n\n- \n\n'
    '## 遇到的卡点\n\n- \n\n'
    '## 下周计划\n\n- \n\n'
    '> 敲 `[[` 链接到相关笔记，让周记成为索引页。\n'
)
_MONTHLY_TEMPLATE = (
    '# {date}\n\n'
    '## 本月完成\n\n- \n\n'
    '## 掌握得最好的\n\n- \n\n'
    '## 需要回炉的\n\n- \n\n'
    '## 下月目标\n\n- \n\n'
    '> 敲 `[[` 链接到相关笔记，让月记成为索引页。\n'
)


def _note_tag_pairs(uid, limit=1000):
    """本人标签计数 [(标签, 篇数)]，按标签字典序；上限与图谱接口同口径防大账号拖垮"""
    counts = {}
    rows = (StudyNote.query.filter_by(user_id=uid)
            .order_by(StudyNote.updated_at.desc()).limit(limit).all())
    for n in rows:
        for t in (n.tags or []):
            t = str(t).strip()
            if t:
                counts[t] = counts.get(t, 0) + 1
    return sorted(counts.items())


def _build_tag_tree(pairs):
    """把 `领域/子领域` 折成树。

    每个节点给两个计数：`own` 是恰好打上这个全名的篇数，`count` 是含所有子孙的累计
    篇数（父节点上单独点一下就知道整棵树里有多少篇，不必逐层展开）。节点同时带
    `path`（父/子全名）与 `children`，前端树筛选直接把 path 当 `tag_deep` 传回来。
    """
    root = {}
    for tag, cnt in pairs:
        name = str(tag or '').strip()
        if not name:
            continue
        parts = [p.strip() for p in name.split(_NESTED_TAG_SEP) if p.strip()]
        if not parts:
            continue
        siblings = root
        node = None
        path = []
        for p in parts:
            path.append(p)
            node = siblings.get(p)
            if node is None:
                node = {'name': p, 'path': _NESTED_TAG_SEP.join(path),
                        'own': 0, 'count': 0, 'children': {}}
                siblings[p] = node
            node['count'] += cnt        # 祖先累计
            siblings = node['children']
        node['own'] += cnt              # 只有末级节点“拥有”这个全名

    def to_list(mapping):
        return [dict(node, children=to_list(node['children']))
                for _, node in sorted(mapping.items(), key=lambda kv: kv[0])]
    return to_list(root)


@api_learning_bp.route('/learning/notes/tags', methods=['GET'])
def api_note_tag_tree():
    """本人标签的扁平计数 + 斜杠嵌套树（只读聚合，不新增表）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    pairs = _note_tag_pairs(user.id)
    return jsonify({
        'flat': [{'tag': t, 'count': c} for t, c in pairs],
        'tree': _build_tag_tree(pairs),
        'nested': any(_NESTED_TAG_SEP in t for t, _ in pairs),
    })


@api_learning_bp.route('/learning/notes/daily', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_daily():
    """周期笔记（日报/周报/月报）：按上海日历期 get-or-create，连点不建第二篇。

    日期口径必须走 `local_today()`：库内 UTC 时刻 + 固定 +8 意味着按 UTC 日切会在
    本地 00:00–07:59 拿到「昨天」，那正是每日笔记最容易踩错的时间段。
    v7.34 起同一端点接受 `period=day|week|month`，默认 day 保持旧调用方行为不变。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    period = str(data.get('period') or 'day').strip().lower()
    if period not in ('day', 'week', 'month'):
        period = 'day'
    today = local_today()
    # v7.35 日历点任意日期：显式 date 作为周期锚点，缺省仍是今天
    req_date = str(data.get('date') or '').strip()
    if req_date:
        try:
            picked = date.fromisoformat(req_date)
        except ValueError:
            return jsonify({'message': 'date 格式应为 YYYY-MM-DD'}), 400
        if not (1970 <= picked.year <= 2100):
            return jsonify({'message': '日期超出可记录范围'}), 400
        today = picked
    if period == 'week':
        iso = today.isocalendar()
        day = f'{iso[0]}-W{iso[1]:02d}'
        category, template = _WEEKLY_CATEGORY, _WEEKLY_TEMPLATE
    elif period == 'month':
        day = today.strftime('%Y-%m')
        category, template = _MONTHLY_CATEGORY, _MONTHLY_TEMPLATE
    else:
        day = today.strftime('%Y-%m-%d')
        category, template = _DAILY_CATEGORY, _DAILY_TEMPLATE
    n = (StudyNote.query.filter_by(user_id=user.id, title=day)
         .order_by(StudyNote.updated_at.desc()).first())
    created = n is None
    if created:
        n = StudyNote(user_id=user.id, title=day,
                      content=template.format(date=day),
                      category=category, tags=[category])
        db.session.add(n)
        db.session.commit()
        _sync_note_links(user, n)
    label = {'day': '今日笔记', 'week': '本周周记', 'month': '本月月记'}[period]
    return jsonify({'message': f'已创建{label}' if created else f'{label}已存在，直接打开',
                    'date': day, 'period': period, 'created': created,
                    'note': _note_to_dict(n)})


@api_learning_bp.route('/learning/notes/<int:nid>/export.md', methods=['GET'])
def api_note_export_md(nid):
    """笔记导出 Markdown：本人或已公开笔记可下载，元信息走引用行可与正文一起带走。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or (n.user_id != user.id and not n.is_public):
        return jsonify({'message': '笔记不存在'}), 404
    meta = [f'> 分类：{n.category}' if n.category else '',
            ('> 标签：' + '、'.join(n.tags)) if n.tags else '',
            f'> 更新时间：{fmt_local(n.updated_at, "%Y-%m-%d %H:%M")}',
            f'> 可见性：{"公开" if n.is_public else "私有"}']
    lines = [f'# {n.title}', ''] + [m for m in meta if m] + ['', n.content or '']
    atts = _normalize_attachments(n.attachment_json or [])
    if atts:
        lines += ['', '## 附件（导出为文本清单，重新上传才会变回附件）', '']
        lines += [f'- {a.get("name") or a.get("filename") or "附件"}' for a in atts]
    body = '\n'.join(lines).rstrip() + '\n'
    filename = re.sub(r'[\\/:*?"<>|\r\n]+', '_', n.title or 'note').strip()[:60] or 'note'
    return Response(
        body, mimetype='text/markdown; charset=utf-8',
        headers={'Content-Disposition':
                 f"attachment; filename=export.md; filename*=UTF-8''{quote(filename)}.md"})


@api_learning_bp.route('/learning/notes/import', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_import_md():
    """导入 .md：前端读文件后把全文放 content，这里拆回标题/分类/标签并新建笔记。

    只走创建一条路径，绝不按标题改已有笔记——「导入」静默覆盖别人写过的正文是数据
    事故；撞名就加时间戳并存。附件不在本轮承诺范围内（md 是纯文本，带不走二进制）。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    raw = str(data.get('content') or '')
    if not raw.strip():
        return jsonify({'message': '请先选择要导入的 Markdown 文件'}), 400
    if len(raw) > _NOTE_CONTENT_MAX:
        return jsonify({'message': f'笔记正文上限 {_NOTE_CONTENT_MAX} 字，'
                                   f'当前 {len(raw)} 字，请拆分后再导入'}), 400
    lines = raw.splitlines()
    title, category, tags = None, None, []
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and lines[0].startswith('# '):
        title = lines.pop(0)[2:].strip()
    # 标题与元信息行之间导出时空一行，不先跳过就拆不到元信息（会把它当正文留下）
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and lines[0].lstrip().startswith('>'):
        head = lines[0].lstrip()[1:].strip()
        hit = re.findall(r'^(分类|标签|可见性|更新时间)：(.*)$', head)
        if not hit:
            break          # 不是本格式导出的引用行，归回正文，不自作主张删用户内容
        lines.pop(0)
        for key, value in hit:
            if key == '分类' and value.strip():
                category = value.strip()[:_NOTE_CATEGORY_MAX]
            elif key == '标签':
                tags = [t.strip() for t in re.split(r'[、,，]', value) if t.strip()]
    while lines and not lines[0].strip():
        lines.pop(0)
    title = str(data.get('title') or '').strip()[:_NOTE_TITLE_MAX] or (title or '')[:_NOTE_TITLE_MAX]
    title = title or '导入的笔记'
    if (StudyNote.query.filter_by(user_id=user.id, title=title).first() is not None):
        title = f'{title}-{local_today().strftime("%m%d-%H%M")}'[:_NOTE_TITLE_MAX]
    n = StudyNote(user_id=user.id, title=title, content='\n'.join(lines).strip(),
                  category=category, tags=_clean_note_tags(tags))
    db.session.add(n)
    db.session.commit()
    _sync_note_links(user, n)
    return jsonify({'message': '已导入', 'note': _note_to_dict(n)}), 201


# ── v7.29 Obsidian 第三批：双链边表（物化索引）与未链接提及 ───────────────
# 边表不是第二份真值：图谱与阅读视图仍以正文现算为准（api_note_graph 口径不变），
# 边表只把两件事变成可 SQL 查询：待创建链接、以及「谁引用了我」的反查。
# 这样分级故意而为之：索引落后只让运营查询不准，不会让用户看到的链接变错。
# 所以写钩子的失败语义定成「只记日志、不动笔记」，补数据走 rebuild_note_links。
def _sync_note_links(user, note):
    """按正文当前内容增删这篇笔记的出边；任何异常都不外溢到笔记写路径。"""
    try:
        targets = set(_extract_wiki_targets(note.content))
        rows = StudyNoteLink.query.filter_by(source_note_id=note.id).all()
        existing = {r.target_title for r in rows}
        if targets == existing:
            return
        for t in targets - existing:
            db.session.add(StudyNoteLink(user_id=user.id, source_note_id=note.id,
                                         target_title=t[:200]))
        for r in rows:
            if r.target_title not in targets:
                db.session.delete(r)
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception('[note_link] 边表同步失败 note_id=%s', getattr(note, 'id', None))


def rebuild_note_links(user_ids=None, dry_run=True, per_user=1000):
    """把历史笔记正文里的 [[目标]] 灌进边表；dry_run 只统计不写库。

    上线边表时必须先跑一次 dry-run 对齐数量，确认要改的行数合理再 --apply；
    历史数据不回填的话，「谁引用了我」对旧笔记永远是空，看上去就像功能坏了。
    只覆盖有正文的笔记，不改任何一行笔记本身。
    """
    stats = {'users': 0, 'notes': 0, 'add': 0, 'remove': 0, 'dirty_notes': 0,
             'written': not dry_run}
    uq = db.session.query(StudyNote.user_id)
    if user_ids:
        uq = uq.filter(StudyNote.user_id.in_(list(user_ids)))
    for uid in sorted({r[0] for r in uq.distinct().all()}):
        stats['users'] += 1
        rows = (StudyNote.query.filter_by(user_id=uid)
                .order_by(StudyNote.updated_at.desc()).limit(per_user).all())
        dirty = False
        for n in rows:
            stats['notes'] += 1
            targets = set(_extract_wiki_targets(n.content))
            links = StudyNoteLink.query.filter_by(source_note_id=n.id).all()
            existing = {r.target_title for r in links}
            add, drop = targets - existing, existing - targets
            stats['add'] += len(add)
            stats['remove'] += len(drop)
            if not (add or drop):
                continue
            dirty = True
            stats['dirty_notes'] += 1
            if dry_run:
                continue
            for t in add:
                db.session.add(StudyNoteLink(user_id=uid, source_note_id=n.id,
                                             target_title=t[:200]))
            for r in links:
                if r.target_title in drop:
                    db.session.delete(r)
        if dirty and not dry_run:
            db.session.commit()
    return stats


_MENTION_MIN_LEN = 2      # 单字标题满篇都是，提及列表只会是噪声


@api_learning_bp.route('/learning/notes/<int:nid>/mentions', methods=['GET'])
def api_note_unlinked_mentions(nid):
    """未链接提及（Obsidian Unlinked mentions）：别的笔记正文里写了本篇标题，
    但没用 [[..]] 包起来。返回命中篇数与片段供前端一键补链。

    只本人、只读：候选正文里可能含别人的私有笔记内容，所以下他人一律 404；
    本接口绝不改写任何笔记——补链动作回到编辑器由用户自己保存。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or n.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    title = (n.title or '').strip()
    if len(title) < _MENTION_MIN_LEN:
        return jsonify({'title': title, 'total': 0, 'items': [],
                        'reason': '标题太短，未链接提及会全是噪声'})
    rows = (StudyNote.query.filter(StudyNote.user_id == user.id, StudyNote.id != n.id)
            .order_by(StudyNote.updated_at.desc()).limit(1000).all())
    items = []
    for m in rows:
        text = m.content or ''
        if title not in text:
            continue
        linked = [mm.span() for mm in _WIKI_RE.finditer(text)]
        hits = []
        pos = text.find(title)
        while pos != -1:
            if not any(s <= pos < e for s, e in linked):
                hits.append(pos)
            pos = text.find(title, pos + len(title))
        if not hits:
            continue
        cut = max(0, hits[0] - 40)
        snippet = text[cut:hits[0] + len(title) + 60].replace('\n', ' ').strip()
        items.append({'id': m.id, 'title': m.title, 'count': len(hits),
                      'snippet': ('…' if cut else '') + snippet})
        if len(items) >= 30:
            break
    return jsonify({'title': title, 'total': len(items), 'items': items})


@api_learning_bp.route('/learning/notes/user/<int:uid>', methods=['GET'])
def api_note_user_public(uid):
    """某同学公开的笔记列表（只读）：公开开关的发现入口，只给摘要不给正文。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    owner = db.session.get(User, uid)
    if not owner:
        return jsonify({'message': '用户不存在'}), 404
    rows = (StudyNote.query.filter_by(user_id=uid, is_public=True)
            .order_by(StudyNote.pinned.desc(), StudyNote.updated_at.desc())
            .limit(100).all())
    return jsonify({'username': owner.username,
                    'items': [_note_to_dict(n, brief=True) for n in rows]})


@api_learning_bp.route('/learning/notes/<int:nid>/public', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_public(nid):
    """公开 / 撤回笔记（仅本人）：公开后他人可读详情。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or n.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    data = request.get_json(silent=True) or {}
    if 'is_public' not in data:
        return jsonify({'message': '请提供 is_public'}), 400
    n.is_public = bool(data.get('is_public'))
    db.session.commit()
    return jsonify({'message': '已公开' if n.is_public else '已设为私有',
                    'is_public': n.is_public})


@api_learning_bp.route('/learning/notes/<int:nid>/share', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_note_share(nid):
    """把笔记发布到社区：帖子或动态二选一，发布即公开，按回链 id 幂等。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    n = db.session.get(StudyNote, nid)
    if not n or n.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    if not (n.content or '').strip():
        return jsonify({'message': '空白笔记先写点内容再发布'}), 400
    data = request.get_json(silent=True) or {}
    target = (data.get('target') or 'post').strip()
    if target not in ('post', 'moment'):
        return jsonify({'message': '分享目标只能是 post（社区帖子）或 moment（微博动态）'}), 400
    anonymous = bool(data.get('anonymous'))
    body = [f'> 来自为学空间·学习笔记（{n.category or "未分类"}）', '', n.content.strip()]
    note = str(data.get('note') or '').strip()[:300]
    if note:
        body += ['', '---', '', note]
    body_text = '\n'.join(body)

    if target == 'moment':
        if n.share_moment_id:
            from database.models import CommunityMoment
            alive = db.session.get(CommunityMoment, n.share_moment_id)
            if alive is not None and not alive.deleted:
                if not n.is_public:
                    n.is_public = True
                    db.session.commit()
                return jsonify({'message': '这篇笔记已经发过动态了', 'moment_id': alive.id,
                                'existed': True, 'is_public': True}), 200
            n.share_moment_id = None
        moment = _publish_community_moment(user, '学习笔记', n.title, body_text, anonymous)
        n.is_public = True
        n.share_moment_id = moment.id
        db.session.commit()
        _notify_share(user.id, '笔记已发布到社区动态',
                      f'「{n.title}」已发布为社区动态。', 'community_moment', moment.id)
        return jsonify({'message': '已发布到社区动态', 'moment_id': moment.id,
                        'is_public': True, 'target': 'moment'}), 201

    if n.share_post_id:
        from database.models import CommunityPost
        alive = db.session.get(CommunityPost, n.share_post_id)
        if alive is not None and not alive.deleted:
            if not n.is_public:
                n.is_public = True
                db.session.commit()
            return jsonify({'message': '这篇笔记已经分享过了', 'post_id': alive.id,
                            'existed': True, 'is_public': True}), 200
        n.share_post_id = None
    from utils.community_bridge import sync_to_community
    post = sync_to_community(
        actor_id=user.id,
        category='resource',
        title=f'[学习笔记] {n.title}'[:100],
        content=body_text,
        tags=(n.tags or []) + ([n.category] if n.category else []),
        anonymous=anonymous,
    )
    n.is_public = True
    n.share_post_id = post.id
    db.session.commit()
    _notify_share(user.id, '笔记已分享到社区',
                  f'「{n.title}」已发布为社区帖子。', 'community_post', post.id)
    return jsonify({'message': '已分享到社区中心', 'post_id': post.id,
                    'is_public': True, 'target': 'post'}), 201


# ── 知识点讲解卡 ──────────────────────────────────────

def _explain_to_dict(e):
    kp = e.knowledge_point
    return {'id': e.id, 'topic': e.topic, 'content': e.content,
            'knowledge_point_id': e.knowledge_point_id,
            'knowledge_point_name': kp.name if kp else None,
            'created_at': iso_local(e.created_at)}


@api_learning_bp.route('/learning/explain', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_explain_generate():
    """即问即讲：输入任意主题生成讲解卡并持久化；AI 不可用时降级为框架性提示"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    topic = str(data.get('topic') or '').strip()
    if not topic:
        return jsonify({'message': '请输入讲解主题'}), 400
    topic = topic[:200]

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    # 命中库内知识点时把描述作为术语对齐提示传给 AI
    kp = KnowledgePoint.query.filter(func.lower(KnowledgePoint.name) == topic.lower()).first() \
        or KnowledgePoint.query.filter(KnowledgePoint.name.like(f'%{topic}%')).first()
    source = 'ai'
    t0 = time.perf_counter()
    try:
        from ai_service.services import ai_explain_topic
        content = ai_explain_topic(db.session, topic, kp.description if kp else None)
    except Exception:
        logger.exception('AI 讲解卡生成失败，降级框架提示')
        content = (
            f"## 一句话说清楚\n「{topic}」的准确定义建议查阅课程资料或问 AI 学习助手获取。\n\n"
            "## 建议行动\n- 在错题本搜索相关题目，从解析中反向理解概念\n"
            "- 到学习路径中找到对应节点完成系统学习\n- AI 恢复后重新生成完整讲解卡\n\n"
            "（AI 服务暂不可用，本卡片为系统自动生成的框架提示）"
        )
        source = 'rule'
    charge_ai_quota(user)
    log_ai_usage(user.id, 'explain',
                 'degraded' if source == 'rule' else 'success',
                 (time.perf_counter() - t0) * 1000)
    card = ExplainCard(user_id=user.id, topic=topic, content=content[:8000],
                       knowledge_point_id=kp.id if kp else None)
    db.session.add(card)
    db.session.commit()
    return jsonify({'card': _explain_to_dict(card), 'source': source})


@api_learning_bp.route('/learning/explain/list', methods=['GET'])
def api_explain_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    items = ExplainCard.query.filter_by(user_id=user.id) \
        .order_by(ExplainCard.created_at.desc()).limit(50).all()
    return jsonify({'items': [_explain_to_dict(e) for e in items]})


@api_learning_bp.route('/learning/explain/<int:eid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_explain_delete(eid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    card = db.session.get(ExplainCard, eid)
    if not card or card.user_id != user.id:
        return jsonify({'message': '讲解卡不存在'}), 404
    db.session.delete(card)
    db.session.commit()
    return jsonify({'message': '已删除'})


@api_learning_bp.route('/learning/explain/<int:eid>/to-note', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_explain_to_note(eid):
    """讲解卡一键转存为学习笔记"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    card = db.session.get(ExplainCard, eid)
    if not card or card.user_id != user.id:
        return jsonify({'message': '讲解卡不存在'}), 404
    n = StudyNote(user_id=user.id, title=f"讲解卡·{card.topic}",
                  content=card.content, category='讲解卡',
                  tags=[card.knowledge_point.name] if card.knowledge_point else [],
                  source='explain')
    db.session.add(n)
    db.session.commit()
    _sync_note_links(user, n)
    return jsonify({'message': '已转存为笔记', 'note': _note_to_dict(n, brief=True)})


# ── 学习附件上传（v4.6 统一白名单：文档/表格/压缩包/图片/视频/代码）────

_UPLOAD_DIR = UPLOAD_DIR  # 与竞赛/悬/作业共用 utils/uploads 公共落盘目录

# 笔记配图内嵌仍限图片、≤5MB（统一白名单的子集）
_NOTE_IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}
_NOTE_IMAGE_MAX_BYTES = 5 * 1024 * 1024


@api_learning_bp.route('/learning/upload', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_learning_upload():
    """笔记配图内嵌上传：仅限图片、单文件≤5MB，UUID 命名存入 uploads/，复用 /uploads 静态通道"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'message': '请选择文件'}), 400
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in _NOTE_IMAGE_EXTS:
        return jsonify({'message': '仅支持 png/jpg/jpeg/gif/webp 图片'}), 400
    file.stream.seek(0, os.SEEK_END)
    size = file.stream.tell()
    file.stream.seek(0)
    if size > _NOTE_IMAGE_MAX_BYTES:
        return jsonify({'message': '图片大小不能超过 5MB'}), 400
    os.makedirs(_UPLOAD_DIR, exist_ok=True)
    name = f"note_{uuid.uuid4().hex}{ext}"
    file.save(os.path.join(_UPLOAD_DIR, name))
    return jsonify({'message': '已上传', 'url': f'/uploads/{name}', 'name': file.filename})


@api_learning_bp.route('/learning/attachments', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_learning_attachment():
    """学习附件上传（v4.6）：文档/表格(csv/xls/xlsx)/压缩包/图片/视频/代码，≤50MB；
    传 note_id 时挂到本人笔记附件；否则仅落盘返回下载 url（供资料等场景引用）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    file = request.files.get('file')
    try:
        stored, size = save_upload(file, 'learn_att', _UPLOAD_DIR)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    note_id = (request.form.get('note_id') or '').strip()
    if note_id:
        note = db.session.get(StudyNote, int(note_id or 0))
        if not note or note.user_id != user.id:
            return jsonify({'message': '笔记不存在'}), 404
        if len(note.attachment_json or []) >= 9:
            return jsonify({'message': '单条笔记最多 9 个附件'}), 400
        atts = list(note.attachment_json or [])
        atts.append({'filename': file.filename, 'stored_name': stored, 'size': size,
                     'uploaded_at': utcnow().isoformat()})
        note.attachment_json = _normalize_attachments(atts)
        db.session.commit()
        return jsonify({'message': '附件已上传', 'attachments': len(atts),
                        'url': f'/learning/attachments/{note.id}/0/download'}), 201
    return jsonify({'message': '已上传', 'url': f'/uploads/{stored}',
                    'stored_name': stored, 'ext': os.path.splitext(file.filename)[1].lower(),
                    'name': file.filename, 'size': size}), 201


@api_learning_bp.route('/learning/attachments/<int:nid>/<int:idx>/download', methods=['GET'])
def api_learning_attachment_download(nid, idx):
    """笔记附件下载：本人全量；他人仅可下载已公开笔记的附件（只读）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    note = db.session.get(StudyNote, nid)
    if not note or (note.user_id != user.id and not note.is_public):
        return jsonify({'message': '无权下载该附件'}), 403
    atts = note.attachment_json or []
    if idx < 0 or idx >= len(atts):
        return jsonify({'message': '附件不存在'}), 404
    att = atts[idx]
    inline = request.args.get('inline') == '1'
    return send_from_directory(_UPLOAD_DIR, os.path.basename(att.get('stored_name') or ''),
                               as_attachment=not inline,
                               download_name=att.get('name') or att.get('filename'))


@api_learning_bp.route('/learning/attachments/<int:nid>/<int:idx>', methods=['DELETE'])
def api_learning_attachment_delete(nid, idx):
    """删除本人笔记附件"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    note = db.session.get(StudyNote, nid)
    if not note or note.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    atts = list(note.attachment_json or [])
    if idx < 0 or idx >= len(atts):
        return jsonify({'message': '附件不存在'}), 404
    atts.pop(idx)
    note.attachment_json = atts
    db.session.commit()
    return jsonify({'message': '已删除附件', 'attachments': len(atts)})


# ═══════════ v4.5 学习社区：个人资料库 / 广场 / 社交 / AI 治理 ═══════════

# 资料形态全集：AI 可生成的形态（见 services.MATERIAL_TEMPLATES）+ 手写。新增 AI
# 形态需同时改模板、models 的 _material_kind_ck 与一条改 CHECK 的迁移（有护栏用例）。
_MATERIAL_KINDS = ('video_script', 'mindmap', 'lecture', 'summary', 'quiz',
                   'lesson_plan', 'manual')

# ── v7.18 资料附件：用户自行添加文档/链接/视频/图片/思维导图 ──
# 一条资料最多 20 个附件（笔记那边是 9，资料常是「一节课全套素材」故放宽）
_MATERIAL_ATT_MAX = 20
# 后缀 → 展示类型（前端据此选渲染器：图/视频/PDF 内联， Office 文档只给下载）
_ATT_TYPE_BY_EXT = {
    '.doc': 'doc', '.docx': 'doc', '.txt': 'text', '.md': 'text', '.markdown': 'text',
    '.pdf': 'pdf',
    '.xls': 'sheet', '.xlsx': 'sheet', '.csv': 'sheet',
    '.ppt': 'slide', '.pptx': 'slide',
    '.png': 'image', '.jpg': 'image', '.jpeg': 'image', '.gif': 'image', '.webp': 'image',
    '.mp4': 'video', '.webm': 'video',
    '.zip': 'archive', '.rar': 'archive', '.7z': 'archive',
    '.py': 'code', '.java': 'code', '.c': 'code', '.cpp': 'code',
    '.js': 'code', '.ts': 'code', '.css': 'code', '.sql': 'code', '.html': 'code',
}
# 链接类附件允许声明的展示形态（外链不下载，按类型内嵌/新开窗口）
_ATT_LINK_TYPES = ('link', 'video', 'image', 'mindmap')
# 内联可读的纯文本类后缀（思维导图的 mermaid/markdown 源文件走这一路）
_ATT_TEXT_EXTS = ('.txt', '.md', '.markdown')


def _att_type(ext, declared=None):
    """附件展示类型：优先用户指定（link/mindmap 等无后缀形态），否则按后缀查表。"""
    if declared in ('link', 'mindmap'):
        return declared
    return _ATT_TYPE_BY_EXT.get((ext or '').lower(), 'doc')


def _normalize_attachments(raw):
    """校验并规范化附件列表（写库前唯一入口，不接受裸传结构直接落库）。

    两类条目：
    - 文件类：{stored_name|filename,size,ext} —— stored_name 必须是单个路径段（挡目录穿越），
      后缀必须在上传白名单内（与 utils/uploads.py 同一口径，防绕过前端直传）；
    - 链接类：{url} —— 只收 http(s)，javascript:/data: 一律拒。
    非法条目直接丢弃（不整批报错）：用户粘了一堆链接不该因为其中一条格式不对就全存不下。
    """
    if not isinstance(raw, list):
        return []
    out = []
    for it in raw[:_MATERIAL_ATT_MAX]:
        if not isinstance(it, dict):
            continue
        url = str(it.get('url') or '').strip()[:1000]
        stored = os.path.basename(str(it.get('stored_name') or '').strip())
        name = str(it.get('name') or it.get('filename') or '').strip()[:200]
        if url and not stored:
            if not url.lower().startswith(('http://', 'https://')):
                continue
            declared = str(it.get('type') or 'link')
            if declared not in _ATT_LINK_TYPES:
                declared = 'link'
            out.append({'name': name or url[:80], 'type': declared, 'ext': '',
                        'url': url, 'size': 0,
                        'uploaded_at': str(it.get('uploaded_at') or '')[:32] or utcnow().isoformat()})
            continue
        if not stored:
            continue
        ext = os.path.splitext(stored)[1].lower()
        if ext not in _UPLOAD_EXTS:
            continue                      # 白名单外后缀：不落库，免得留下一条点不开的附件
        try:
            size = int(it.get('size') or 0)
        except (TypeError, ValueError):
            size = 0
        out.append({'name': name or stored, 'type': _att_type(ext, str(it.get('type') or '')),
                    'ext': ext, 'stored_name': stored, 'size': size,
                    'uploaded_at': str(it.get('uploaded_at') or '')[:32] or utcnow().isoformat()})
    return out


def _attachments_out_items(atts, base):
    """附件输出（通用）：补上前端直接可用的 url 与受控下载/预览地址。

    图片/视频/PDF 走 /uploads/（UUID 名不可枚举，与笔记插图、题面图同一口径）；
    Office 文档与压缩包只给 API 下载地址（浏览器开不了 docx，内联只会是个碎图）。
    .html 附件不给内联预览：上传白名单里 html 属「代码」类，同源内联别人写的 html
    等于把存储型 XSS 请进来，故只下载（思维导图请用 mermaid/markdown 源文件或图片）。
    base 为「下载路由前缀」，最终拼成 {base}/{idx}/download[?inline=1]。"""
    out = []
    for i, a in enumerate(atts or []):
        if not isinstance(a, dict):
            continue
        d = dict(a)
        stored = d.get('stored_name')
        if stored:
            d['url'] = f'/uploads/{stored}'
            d['download_url'] = f'{base}/{i}/download'
            d['inline_url'] = (f'{base}/{i}/download?inline=1'
                               if d.get('type') in ('image', 'video', 'pdf', 'text') else None)
        else:
            d['url'] = d.get('url') or ''
            d['download_url'] = d['url']
            d['inline_url'] = d['url'] if d.get('type') in ('image', 'video') else None
        out.append(d)
    return out


def _attachments_out(m):
    """资料附件输出（资料库专用下载路由）"""
    return _attachments_out_items(m.attachment_json,
                                 f'/api/learning/materials/{m.id}/attachments')


def _material_to_dict(m, with_content=False, current_user_id=None,
                      primary=False, group_id=None):
    from ai_service.services import material_kind_name
    d = {'id': m.id, 'title': m.title, 'kind': m.kind,
         'kind_name': material_kind_name(m.kind), 'subject': m.subject,
         'difficulty': m.difficulty, 'folder_id': m.folder_id, 'source': m.source,
         'is_public': bool(m.is_public), 'views': m.views,
         # v7.66 主文件：is_primary 是手动标记；primary 是本次列表里算出的组内首要位
         # 置（手动优先、其次讲义形态）；group_id 为该组主文件 id，供前端把同主题
         # 文档联动成组展示（默认与 primary 同步下发，向后兼容旧调用方仅多出字段）。
         'is_primary': bool(m.is_primary), 'primary': bool(primary), 'group_id': group_id,
         'status': m.status, 'knowledge_point_id': m.knowledge_point_id,
         'knowledge_point_name': m.knowledge_point.name if m.knowledge_point else None,
         'plan_id': m.plan_id, 'task_id': m.task_id,
         'author': m.user.username if m.user else None, 'owner_id': m.user_id,
         'fav_count': len(m.favorites),
         'attachments': _attachments_out(m),
         'excerpt': _md_excerpt(m.content, 80),
         'created_at': iso_local(m.created_at), 'updated_at': iso_local(m.updated_at)}
    if current_user_id is not None:
        d['is_favorited'] = any(f.user_id == current_user_id for f in m.favorites)
    if with_content:
        d['content'] = m.content
        # v7.58 内嵌阅读/编辑面板要显示 专业→课程→章节 面包屑并预选知识点下拉，
        # 链路只在详情（with_content）补：列表 200 行逐行懒加载三连查不值得
        kp = m.knowledge_point
        if kp is not None:
            ch = kp.chapter
            co = ch.course if ch else None
            mj = co.major if co else None
            d.update({'chapter_id': ch.id if ch else None,
                      'chapter_name': ch.name if ch else None,
                      'course_id': co.id if co else None,
                      'course_name': co.name if co else None,
                      'major_id': mj.id if mj else None,
                      'major_name': mj.name if mj else None,
                      'kp_status': kp.status})
    return d


def _get_own_material(user, mid):
    m = db.session.get(StudyMaterial, mid)
    if not m or m.user_id != user.id:
        return None, (jsonify({'message': '资料不存在'}), 404)
    return m, None


@api_learning_bp.route('/learning/materials/generate', methods=['POST'])
@limiter.limit(RateLimitConfig.AI_GENERATE)
def api_material_generate():
    """AI 多形态资料生成：kind=auto 时先判体量再选形态；生成后自动入库（私有）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    prompt = str(data.get('prompt') or '').strip()
    if not prompt:
        return jsonify({'message': '请输入知识点主题'}), 400
    prompt = prompt[:500]
    kind = str(data.get('kind') or 'auto')
    subject = str(data.get('subject') or '').strip()[:50] or None
    difficulty = str(data.get('difficulty') or '').strip()[:20] or None

    allowed, _quota = check_ai_quota(user)
    if not allowed:
        return jsonify({'message': '今日 AI 额度已用完，请明天再来或咨询教师调整配额'}), 429

    from ai_service.services import ai_generate_material, ai_decide_material_kind
    t0 = time.perf_counter()
    decided_by = kind
    if kind == 'auto':
        kind = ai_decide_material_kind(db.session, prompt)
    content, degraded = ai_generate_material(db.session, prompt, kind, subject, difficulty)

    # v7.53：知识点卡片就地生成时显式带 kp，不再靠「名字全等」猜归属——KnowledgePoint 的
    # 唯一约束是 (chapter_id, name)（models.py L514），同名 KP 可以跨章节存在，旧写法的
    # .first() 会任选一个（把资料挂到别人那节上去）；KP 改过名或 prompt 与名字差一个空格时
    # 则静默不绑定，资料进了库却在知识点卡片「关联文档」里永远看不见。带 id 时以 id 为准，
    # 仅当 id 无效（不存在/已软删）才回落按名匹配，保持旧调用方（资料库手动生成）行为不变。
    kp_id = data.get('knowledge_point_id')
    try:
        kp_id = int(kp_id) if kp_id not in (None, '') else None
    except (TypeError, ValueError):
        kp_id = None      # 前端传了字符串/脏值也不能让整次生成 500
    kp = db.session.get(KnowledgePoint, kp_id) if kp_id else None
    if kp is not None and kp.status != 'active':
        kp = None
    if kp is None:
        kp = KnowledgePoint.query.filter(func.lower(KnowledgePoint.name) == prompt.lower()).first()
    m = StudyMaterial(user_id=user.id,
                      folder_id=data.get('folder_id') or None,
                      kind=kind, title=prompt[:200], content=content[:30000],
                      subject=subject, difficulty=difficulty,
                      knowledge_point_id=kp.id if kp else None, source='ai')
    if m.folder_id:
        folder = db.session.get(StudyFolder, m.folder_id)
        if not folder or folder.user_id != user.id:
            m.folder_id = None
    db.session.add(m)
    charge_ai_quota(user)
    log_ai_usage(user.id, 'material:' + kind,
                 'degraded' if degraded else 'success',
                 (time.perf_counter() - t0) * 1000)
    db.session.commit()
    # v7.18 需求 b：单份生成也要进消息提示。用户点「开始生成」后动辄十几秒，
    # 中途切页/刷新就错过当场 toast；降级（AI 不可用）不发通知，否则是在误报成功
    if not degraded:
        try:
            from ai_service.services import material_kind_name
            create_notification(
                user.id, f'{material_kind_name(kind)}已生成',
                f'「{m.title}」已存入资料库，可在线阅读或在资料库设为公开。',
                type='success', related_type='material', related_id=m.id)
        except Exception:
            db.session.rollback()
            logger.exception('[learning] 资料生成通知创建失败 material_id=%s', m.id)
    from ai_service.services import material_kind_name as _mkn
    return jsonify({'material': _material_to_dict(m, with_content=True),
                    'kind': kind, 'kind_name': _mkn(kind), 'decided_by': decided_by,
                    'source': 'rule' if degraded else 'ai'})


# v7.66 主文件默认由“讲义”形态承担（lecture 结构化讲义 / mindmap 讲义+导图）。
_MATERIAL_HEAD_KINDS = ('lecture', 'mindmap')


def _material_group_key(m):
    """成组维度：知识点 > 文件夹 > 单份（无归属时每份自成一组）。"""
    if m.knowledge_point_id:
        return ('kp', m.knowledge_point_id)
    if m.folder_id:
        return ('folder', m.folder_id)
    return ('solo', m.id)


def _order_materials_by_group(mats):
    """把资料按「主文件打头 + 同主题成组」重排，返回 [(m, is_head, head_id)]。

    组内：手动 is_primary 优先→讲义形态优先→其余按更新时间倒序——即
    习题/摘要与其它文档与主文件联动成组、但不占首位。组间按各组的最大
    更新时间倒序（最近动过的主题置顶）。updated_at 列 NOT NULL，不担心空值比较。
    """
    from collections import OrderedDict
    groups = OrderedDict()
    for m in mats:
        groups.setdefault(_material_group_key(m), []).append(m)
    def _rank(m):
        return (1 if m.is_primary else 0,
                1 if m.kind in _MATERIAL_HEAD_KINDS else 0,
                m.updated_at)
    ordered = []
    for items in groups.values():
        items_sorted = sorted(items, key=_rank, reverse=True)
        ordered.append(items_sorted)
    ordered.sort(key=lambda g: max(m.updated_at for m in g), reverse=True)
    out = []
    for group in ordered:
        head_id = group[0].id
        for idx, m in enumerate(group):
            out.append((m, idx == 0, head_id))
    return out


@api_learning_bp.route('/learning/materials', methods=['GET'])
def api_material_list():
    """我的资料库：支持关键词/类型/文件夹/知识点/收藏（favorite=1 看收藏）筛选"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    q = (request.args.get('q') or '').strip()
    kind = request.args.get('kind')
    folder_id = request.args.get('folder_id', type=int)
    kp_id = request.args.get('knowledge_point_id', type=int)
    fav_only = request.args.get('favorite') == '1'
    # v7.58 知识点索引：按 专业/课程/章节 层级筛选。只对「我的资料」生效——收藏栏走
    # MaterialFavorite、公开栏走 /explore，与 v7.53 不吃 knowledge_point_id 同一条口径
    major_id = request.args.get('major_id', type=int)
    course_id = request.args.get('course_id', type=int)
    chapter_id = request.args.get('chapter_id', type=int)
    untagged = request.args.get('untagged') == '1'

    if fav_only:
        # v7.54 修一个真缺陷：收藏栏此前只认 favorite=1，把顶部搜索框的 q 与形态
        # 分栏的 kind 直接丢弃（前端 MaterialLibrary.vue 是拿同一套 params 发的，
        # L309/316），所以在收藏栏搜关键词列表纹丝不动。folder_id / knowledge_point_id
        # 两项仍不吃：收藏的是别人的资料，其文件夹与知识点归属不属于「我的」口径。
        items = (MaterialFavorite.query.filter_by(user_id=user.id)
                 .order_by(MaterialFavorite.id.desc()).all())
        mats = [f.material for f in items
                if f.material and (f.material.status == 'active' or f.material.user_id == user.id)]
        if q:
            # Python 侧比而不是拼 LIKE：搜索词里允许出现 % 与 _，LIKE 会把它们当通配
            # 符用（与 api_note_list 的 tag_deep 同一处理，L6969-6974）
            mats = [m for m in mats if q in (m.title or '') or q in (m.content or '')]
        if kind in _MATERIAL_KINDS:
            mats = [m for m in mats if m.kind == kind]
    else:
        query = StudyMaterial.query.filter(StudyMaterial.user_id == user.id,\
                                           StudyMaterial.status == 'active')
        if q:
            query = query.filter(or_(StudyMaterial.title.like(f'%{q}%'),
                                     StudyMaterial.content.like(f'%{q}%')))
        if kind in _MATERIAL_KINDS:
            query = query.filter(StudyMaterial.kind == kind)
        if folder_id is not None:
            query = query.filter(StudyMaterial.folder_id == folder_id)
        # v7.43 方案 A1：节点学习页按知识点就地列本人资料（口径与 my-knowledge 的
        # 资料桥一致：只认本人 active，他人公开资料不混进「我的」视图）
        if kp_id:
            query = query.filter(StudyMaterial.knowledge_point_id == kp_id)
        if untagged:
            # 未挂知识点桶：层级筛选走 join，没挂的资料在任何一级都数不到它，
            # 必须有这个显式出口，否则「全部 15 份 / 树上共 9 份」对不上账
            query = query.filter(StudyMaterial.knowledge_point_id.is_(None))
        elif major_id or course_id or chapter_id:
            query = query.join(KnowledgePoint,
                               StudyMaterial.knowledge_point_id == KnowledgePoint.id)
            if chapter_id:
                query = query.filter(KnowledgePoint.chapter_id == chapter_id)
            if course_id or major_id:
                query = query.join(Chapter, KnowledgePoint.chapter_id == Chapter.id)
                if course_id:
                    query = query.filter(Chapter.course_id == course_id)
                if major_id:
                    query = (query.join(Course, Chapter.course_id == Course.id)
                             .filter(Course.major_id == major_id))
        mats = query.order_by(StudyMaterial.updated_at.desc()).limit(200).all()
    if fav_only:
        # 收藏栏是平铺视图（收藏的是别人的资料，组归属不属于「我的」口径），不套主文件排序
        items = [_material_to_dict(m, current_user_id=user.id) for m in mats]
    else:
        # v7.66 主文件成组：同知识点/文件夹的资料联动排列，讲义/手动指定的主文件
        # 打头，习题与其它文档随其后但不占首位；group_id 下发组首 id 供前端画组
        items = [_material_to_dict(m, current_user_id=user.id, primary=head, group_id=gid)
                 for m, head, gid in _order_materials_by_group(mats)]
    return jsonify({'items': items, 'total': len(mats), 'kind_groups': _kind_groups(user)})


# 归档顺序与「生成学习文档」下拉一致（v7.18 需求 i）：教案一栏、练习题集一栏……
# 名字一律取自 ai_service.services.MATERIAL_KIND_NAMES，不在前端再抄一份，
# 免得改了模板显示名后两边对不上（用户看到的分栏和下拉说的不是一回事）。
_KIND_ORDER = ('mindmap', 'lesson_plan', 'lecture', 'summary', 'quiz', 'video_script', 'manual')


def _kind_groups(user):
    """按形态分组计数：[{kind, name, count}]，含 0 的档也返回。

    统计口径是「本人全部有效资料」，不随搜索词/文件夹/收藏变化：左侧分栏是导航
    骨架，数字乱跳会让人怀疑自己点错了。库里出现表外形态（历史数据或新增形态
    未入顺序表）也要尾随露出来，不能静默吞掉（资产驱动收录的同一条教训）。
    """
    from ai_service.services import material_kind_name
    rows = (db.session.query(StudyMaterial.kind, func.count(StudyMaterial.id))
            .filter(StudyMaterial.user_id == user.id,
                    StudyMaterial.status == 'active')
            .group_by(StudyMaterial.kind).all())
    counts = dict(rows)
    out = [{'kind': k, 'name': material_kind_name(k), 'count': counts.get(k, 0)}
           for k in _KIND_ORDER]
    # 表外形态直接露码，不拢到「学习文档」——否则看不出是哪个历史/新增形态
    out += [{'kind': k, 'name': k, 'count': c}
            for k, c in counts.items() if k not in _KIND_ORDER]
    return out


@api_learning_bp.route('/learning/materials/index', methods=['GET'])
def api_material_index():
    """v7.58 资料库知识点索引：专业→课程→章节→知识点 四级树 + 未挂知识点桶。

    与 /learning/my-knowledge 的树不是一份：那边是「我的知识资产全景」（掌握度 ∪
    笔记 ∪ 资料，含 0 资料的知识点），这边是纯导航——只收录真的沉淀过资料的知识点，
    树上每个数字都必须点得出对应列表，不然就是引导失败的空分支（v7.14 资产驱动的
    反向教训：资产页宁多勿空，导航页宁准勿空）。
    已下线（deprecated）知识点的资料是真资产，照挂进树并标状态，不静默藏——
    藏了之后「全部 N 份」与树上计数对不上，比多一个后缀难查得多。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    rows = (db.session.query(StudyMaterial.knowledge_point_id,
                             func.count(StudyMaterial.id))
            .filter(StudyMaterial.user_id == user.id,
                    StudyMaterial.status == 'active',
                    StudyMaterial.knowledge_point_id.isnot(None))
            .group_by(StudyMaterial.knowledge_point_id).all())
    counts = dict(rows)
    untagged_count = (StudyMaterial.query
                      .filter(StudyMaterial.user_id == user.id,
                              StudyMaterial.status == 'active',
                              StudyMaterial.knowledge_point_id.is_(None))
                      .count())

    tree = {}
    for kp in KnowledgePoint.query.filter(KnowledgePoint.id.in_(sorted(counts))).all():
        ch = kp.chapter
        course = ch.course if ch else None
        major = course.major if course else None
        # 0/「未分类」兜底链断的脏行（与 my-knowledge L5095 同法），这类节点前端不可点——
        # 层级筛选走 join，id=0 发不出有效请求，藏掉反而对不上账
        mk = (major.id if major else 0, major.name if major else '未分类')
        ck = (course.id if course else 0, course.name if course else '未分类')
        hk = (ch.id if ch else 0, ch.name if ch else '未分类',
              (ch.order_num or 0) if ch else 0)
        tree.setdefault(mk, {}).setdefault(ck, {}).setdefault(hk, []).append(kp)

    majors_out = []
    for (mid_, mname), courses in tree.items():
        courses_out = []
        for (cid, cname), chapters in courses.items():
            chapters_out = []
            for (hid, hname, horder), kp_list in chapters.items():
                kp_list.sort(key=lambda x: (x.order_num or 0, x.id))
                kp_out = [{'knowledge_point_id': k.id, 'name': k.name,
                          'material_count': counts.get(k.id, 0),
                          'kp_status': k.status} for k in kp_list]
                chapters_out.append({'chapter_id': hid, 'name': hname,
                                     '_order': horder,
                                     'material_count': sum(x['material_count'] for x in kp_out),
                                     'knowledge_points': kp_out})
            chapters_out.sort(key=lambda c: (c['_order'], c['chapter_id'] or 0))
            for c in chapters_out:
                c.pop('_order')
            courses_out.append({'course_id': cid, 'name': cname,
                                'material_count': sum(c['material_count'] for c in chapters_out),
                                'chapters': chapters_out})
        courses_out.sort(key=lambda c: c['name'])
        majors_out.append({'major_id': mid_, 'major_name': mname,
                           'material_count': sum(c['material_count'] for c in courses_out),
                           'courses': courses_out})
    majors_out.sort(key=lambda m: m['major_name'])
    return jsonify({'majors': majors_out, 'untagged_count': untagged_count,
                    'kp_count': len(counts),
                    'total': sum(counts.values()) + untagged_count})


def _material_kp_arg(data):
    """洗建/改资料 payload 里的 knowledge_point_id，回 (kp_id, 错误文案)。

    - 未传/空串/0/null → (None, None)：等价于「不挂知识点」。空串必须洗，否则
      进 Integer 外键列在 PostgreSQL 上直接 500（v7.56 收尾的同款坑）。
    - 传了但不存在/已下线 → 回错误文案让调用方打 400，不静默丢弃：用户以为挂上了、
      索引树里却永远找不到这份资料，比报一次错难查得多。
    """
    raw = data.get('knowledge_point_id')
    if raw is None or raw == '' or raw == 0 or raw == '0':
        return None, None
    try:
        kp_id = int(raw)
    except (TypeError, ValueError):
        return None, '知识点参数无效'
    kp = db.session.get(KnowledgePoint, kp_id)
    if not kp:
        return None, '知识点不存在'
    if kp.status != 'active':
        return None, '该知识点已下线，请换一个选择'
    return kp_id, None


@api_learning_bp.route('/learning/materials', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_create():
    """手写资料入库"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip()
    if not title:
        return jsonify({'message': '资料标题不能为空'}), 400
    kp_id, kp_err = _material_kp_arg(data)   # v7.58：不挂 kp 的资料进不了知识点索引
    if kp_err:
        return jsonify({'message': kp_err}), 400
    kind = data.get('kind') if data.get('kind') in _MATERIAL_KINDS else 'manual'
    folder_id = data.get('folder_id') or None
    if folder_id:
        folder = db.session.get(StudyFolder, folder_id)
        if not folder or folder.user_id != user.id:
            folder_id = None
    m = StudyMaterial(user_id=user.id, folder_id=folder_id, kind=kind,
                      title=title[:200], content=str(data.get('content') or '')[:30000],
                      subject=str(data.get('subject') or '').strip()[:50] or None,
                      difficulty=str(data.get('difficulty') or '').strip()[:20] or None,
                      knowledge_point_id=kp_id,
                      attachment_json=_normalize_attachments(data.get('attachments')) or None,
                      source='manual')
    db.session.add(m)
    db.session.commit()
    return jsonify({'message': '已保存', 'material': _material_to_dict(m)})


@api_learning_bp.route('/learning/materials/<int:mid>', methods=['GET'])
def api_material_detail(mid):
    """资料详情：本人可看私有；他人仅可看公开且浏览数 +1；教师可监管看 active"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m = db.session.get(StudyMaterial, mid)
    if not m or m.status != 'active':
        return jsonify({'message': '资料不存在'}), 404
    is_owner = m.user_id == user.id
    if not is_owner and not m.is_public and not user.is_teacher():
        return jsonify({'message': '资料不存在'}), 404
    if not is_owner:
        m.views = (m.views or 0) + 1
        db.session.commit()
    return jsonify({'material': _material_to_dict(m, with_content=True,
                                                  current_user_id=user.id)})


@api_learning_bp.route('/learning/materials/<int:mid>/attachments/<int:idx>/download',
                       methods=['GET'])
def api_material_attachment_download(mid, idx):
    """资料附件下载/预览（v7.18）：本人永久可用；公开资料任何登录用户可用。

    inline=1 时不给 Content-Disposition: attachment，让浏览器就地开 PDF/图片/视频/
    纯文本（mermaid 导图源文件）；Office 文档不带 inline 语义，统一走下载。
    不直接返 /uploads/ 路径是为了能卡权限：私有资料的附件不该被知道 UUID 的人拿走。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m = db.session.get(StudyMaterial, mid)
    if not m or m.status != 'active':
        return jsonify({'message': '资料不存在'}), 404
    if m.user_id != user.id and not (m.is_public or user.is_teacher()):
        return jsonify({'message': '无权访问该附件'}), 403
    atts = m.attachment_json or []
    if idx < 0 or idx >= len(atts):
        return jsonify({'message': '附件不存在'}), 404
    att = atts[idx] if isinstance(atts[idx], dict) else {}
    stored = os.path.basename(str(att.get('stored_name') or ''))
    if not stored:
        # 链接类附件没有本体文件：前端应直接开 url，走到这里当作参数错误
        return jsonify({'message': '该附件是链接，请直接打开网址'}), 400
    inline = request.args.get('inline') == '1'
    return send_from_directory(_UPLOAD_DIR, stored, as_attachment=not inline,
                               download_name=att.get('name') or stored)


@api_learning_bp.route('/learning/materials/<int:mid>/export.md', methods=['GET'])
def api_material_export_md(mid):
    """v7.66 导出资料正文为 Markdown：本人永久可用，公开资料与教师监管可见。

    补的是正文下载的缺口——附件一直有 /attachments/<idx>/download，但 Markdown
    正文没有导出口子（心得/笔记都有 export.md，资料库是对齐它们的做法）。权限
    口径与附件下载一致（L8433），但私有资料对他人返 404 而非 403——不暴露存在性，
    与详情接口 L8411 同形。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m = db.session.get(StudyMaterial, mid)
    if not m or m.status != 'active':
        return jsonify({'message': '资料不存在'}), 404
    if m.user_id != user.id and not (m.is_public or user.is_teacher()):
        return jsonify({'message': '资料不存在'}), 404
    from ai_service.services import material_kind_name
    meta = [f'> 形态：{material_kind_name(m.kind)}']
    if m.subject:
        meta.append(f'> 学科：{m.subject}')
    meta.append(f'> 更新时间：{fmt_local(m.updated_at, "%Y-%m-%d %H:%M")}')
    lines = [f'# {m.title}', ''] + meta + ['']
    body_md = (m.content or '').strip()
    if body_md:
        lines += [body_md, '']
    atts = _normalize_attachments(m.attachment_json or [])
    if atts:
        lines += ['## 附件', '']
        lines += [f'- {a.get("name") or a.get("filename") or "附件"}' for a in atts]
        lines.append('')
    body = '\n'.join(lines).rstrip() + '\n'
    filename = re.sub(r'[\\/:*?"<>|\r\n]+', '_', m.title or 'material').strip()[:60] or 'material'
    return Response(
        body, mimetype='text/markdown; charset=utf-8',
        headers={'Content-Disposition':
                 f"attachment; filename=export.md; filename*=UTF-8''{quote(filename)}.md"})


@api_learning_bp.route('/learning/materials/<int:mid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_update(mid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m, err = _get_own_material(user, mid)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    if 'title' in data:
        t = str(data.get('title') or '').strip()
        if not t:
            return jsonify({'message': '资料标题不能为空'}), 400
        m.title = t[:200]
    if 'content' in data:
        m.content = str(data.get('content') or '')[:30000]
    if 'folder_id' in data:
        fid = data.get('folder_id') or None
        if fid:
            folder = db.session.get(StudyFolder, fid)
            if not folder or folder.user_id != user.id:
                return jsonify({'message': '文件夹不存在'}), 400
        m.folder_id = fid
    if 'subject' in data:
        m.subject = str(data.get('subject') or '').strip()[:50] or None
    if 'difficulty' in data:
        m.difficulty = str(data.get('difficulty') or '').strip()[:20] or None
    if 'is_public' in data:
        m.is_public = bool(data.get('is_public'))
    if 'knowledge_point_id' in data:
        # v7.58 补挂/改挂/解挂都走这里：显式传 null/空串即解挂（与 subject 等列同一套
        # 「in data 才动」语义），校验不过回 400，不把用户选的知识点静默吞掉
        kp_id, kp_err = _material_kp_arg(data)
        if kp_err:
            return jsonify({'message': kp_err}), 400
        m.knowledge_point_id = kp_id
    if 'attachments' in data:
        # 整列重写而非追加：附件增删都走这里，避免两套口径（前端传全量列表）
        m.attachment_json = _normalize_attachments(data.get('attachments')) or None
    db.session.commit()
    return jsonify({'message': '已保存', 'material': _material_to_dict(m)})


@api_learning_bp.route('/learning/materials/<int:mid>/primary', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_primary(mid):
    """v7.66 设/取消主文件：同组（知识点 > 文件夹 > 单份）内互斥。

    互斥清理逐条取 ORM 对象赋值，不用 `Query.update()`：实时镜像只认 session 的
    new/dirty/deleted（_detach_material_refs 同一条教训），bulk 写会让拷走的
    SQLite 留下多个 is_primary=true 的脏组。primary=false 即取消，允许一组暂无主文件
    （排序自动回退到讲义形态打头）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m, err = _get_own_material(user, mid)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    want = bool(data.get('primary', True))
    if want:
        key = _material_group_key(m)
        if key[0] != 'solo':
            q = StudyMaterial.query.filter(StudyMaterial.user_id == user.id,
                                           StudyMaterial.status == 'active',
                                           StudyMaterial.id != m.id)
            if key[0] == 'kp':
                q = q.filter(StudyMaterial.knowledge_point_id == m.knowledge_point_id)
            else:
                q = q.filter(StudyMaterial.knowledge_point_id.is_(None),
                             StudyMaterial.folder_id == m.folder_id)
            for sib in q.all():
                sib.is_primary = False
    m.is_primary = want
    db.session.commit()
    return jsonify({'message': '已设为主文件' if want else '已取消主文件',
                    'material': _material_to_dict(m)})


def _detach_material_refs(m):
    """断开指着这份资料的外链：收藏、举报、批量生成作业。

    三条都逐条取 ORM 对象再删/改，不用 `Query.delete()`：实时镜像只认 session 的
    new/dirty/deleted（`utils/sqlite_mirror.py` L280），bulk 写不进捕获，拷走的
    SQLite 里会留下一批指向空号的收藏与举报行（隐患 #24 同形状）。旧单条删除里
    收藏/举报正是走的 bulk，只有 v7.9 补的 MaterialGenJob 改成了 ORM——本版把三条
    收进一个函数，单条与批量共用，免得两份口径各自漂。
    """
    from database.models import MaterialGenJob
    for fav in MaterialFavorite.query.filter_by(material_id=m.id).all():
        db.session.delete(fav)
    for rep in MaterialReport.query.filter_by(material_id=m.id).all():
        db.session.delete(rep)
    for job in MaterialGenJob.query.filter_by(material_id=m.id).all():
        job.material_id = None


@api_learning_bp.route('/learning/materials/<int:mid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_delete(mid):
    """删资料：收藏、举报与生成作业的反向引用一并清理（无级联，手动删）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m, err = _get_own_material(user, mid)
    if err:
        return err
    # v7.9 批量队列的 material_gen_job.material_id 反向指着本行：不清空则 PG 直接
    # ForeignKeyViolation（删一份批量生成的教案就 500）。SQLite 不强制外键，测试门里
    # 一直看不见——与隐患 #23 同形状。
    _detach_material_refs(m)
    db.session.delete(m)
    db.session.commit()
    return jsonify({'message': '已删除'})


# 一次批量最多处理多少份：与 `api_practice_start` 的 question_ids 上限同形（防一次
# 勾住整库把事务撑大），超出部分直接截断并在响应里回报
_MATERIAL_BATCH_LIMIT = 50


@api_learning_bp.route('/learning/materials/batch', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_admin_batch():
    """批量管理本人资料：删除 / 移到文件夹 / 公开或取消公开（v7.54）。

    函数名不叫 `api_material_batch`：那个 endpoint 名已被 L2275 的「计划批量生成资料」
    占用，重名会在 import 期直接 `AssertionError: View function mapping is overwriting
    an existing endpoint function`（实测撞过，app 连起都起不来）。

    为什么要单独一个端点而不是前端循环发单条请求：`api_material_delete` /
    `api_material_update` 都挂 `DATA_WRITE = 20 per minute`，勾 30 份逐条发必然
    撞 429，用户只看到「请求过多」而列表已经改了一半。这里一次事务办完，
    不可逆的删除与可重做的改档共用一份「只认本人」的口径。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    action = (data.get('action') or '').strip()
    if action not in ('delete', 'move', 'public'):
        return jsonify({'message': 'action 须为 delete / move / public'}), 400
    ids = []
    for i in (data.get('ids') or [])[:_MATERIAL_BATCH_LIMIT]:
        try:
            i = int(i)
        except (TypeError, ValueError):
            continue
        if i not in ids:
            ids.append(i)
    if not ids:
        return jsonify({'message': '请先选择要操作的资料'}), 400

    folder_id = None
    if action == 'move':
        raw_fid = data.get('folder_id')
        try:
            folder_id = int(raw_fid) if raw_fid else None
        except (TypeError, ValueError):
            return jsonify({'message': '文件夹 id 须为整数或留空'}), 400
        if folder_id:
            folder = db.session.get(StudyFolder, folder_id)
            if not folder or folder.user_id != user.id:
                return jsonify({'message': '文件夹不存在'}), 400

    done, skipped = [], []
    for mid in ids:
        m = db.session.get(StudyMaterial, mid)
        # 不是自己的、或已经不在的：记进 skipped 回报，不能静默吞也不能顺手改
        # 别人的资料（越权写在 v7.32 上传隔离那轮定过口径）
        if not m or m.user_id != user.id:
            skipped.append(mid)
            continue
        if action == 'delete':
            _detach_material_refs(m)
            db.session.delete(m)
        elif action == 'move':
            m.folder_id = folder_id
        else:
            m.is_public = bool(data.get('is_public'))
        done.append(mid)
    db.session.commit()
    label = {'delete': '已删除', 'move': '已移动', 'public': '已更新公开状态'}[action]
    return jsonify({'message': f'{label} {len(done)} 份', 'done': done,
                    'skipped': skipped, 'total': len(ids)})


@api_learning_bp.route('/learning/materials/<int:mid>/favorite', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_favorite_toggle(mid):
    """收藏/取消收藏：仅对公开且未下架的资料生效，自己的资料不可收藏"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m = db.session.get(StudyMaterial, mid)
    if not m or m.status != 'active' or not m.is_public:
        return jsonify({'message': '资料不存在或未公开'}), 404
    if m.user_id == user.id:
        return jsonify({'message': '不能收藏自己的资料'}), 400
    exist = MaterialFavorite.query.filter_by(user_id=user.id, material_id=mid).first()
    if exist:
        db.session.delete(exist)
        db.session.commit()
        return jsonify({'message': '已取消收藏', 'favorited': False,
                        'fav_count': len(m.favorites)})
    db.session.add(MaterialFavorite(user_id=user.id, material_id=mid))
    db.session.commit()
    return jsonify({'message': '已收藏', 'favorited': True, 'fav_count': len(m.favorites)})


# ── 资料库文件夹 ────────────────────────────────

def _folder_to_dict(f, count_map=None):
    d = {'id': f.id, 'name': f.name, 'parent_id': f.parent_id,
         'created_at': iso_local(f.created_at)}
    if count_map is not None:
        d['material_count'] = count_map.get(f.id, 0)
    return d


@api_learning_bp.route('/learning/folders', methods=['GET'])
def api_folder_list():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    folders = StudyFolder.query.filter_by(user_id=user.id).order_by(StudyFolder.id).all()
    rows = db.session.query(StudyMaterial.folder_id, func.count(StudyMaterial.id)) \
        .filter(StudyMaterial.user_id == user.id,
                StudyMaterial.status == 'active',
                StudyMaterial.folder_id.isnot(None)) \
        .group_by(StudyMaterial.folder_id).all()
    count_map = {r[0]: r[1] for r in rows}
    return jsonify({'items': [_folder_to_dict(f, count_map) for f in folders]})


@api_learning_bp.route('/learning/folders', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_folder_create():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    data = request.get_json(silent=True) or {}
    name = str(data.get('name') or '').strip()
    if not name:
        return jsonify({'message': '文件夹名称不能为空'}), 400
    parent_id = data.get('parent_id') or None
    if parent_id:
        parent = db.session.get(StudyFolder, parent_id)
        if not parent or parent.user_id != user.id:
            return jsonify({'message': '父文件夹不存在'}), 400
    f = StudyFolder(user_id=user.id, name=name[:50], parent_id=parent_id)
    db.session.add(f)
    db.session.commit()
    return jsonify({'message': '已创建', 'folder': _folder_to_dict(f)})


@api_learning_bp.route('/learning/folders/<int:fid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_folder_update(fid):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    f = db.session.get(StudyFolder, fid)
    if not f or f.user_id != user.id:
        return jsonify({'message': '文件夹不存在'}), 404
    data = request.get_json(silent=True) or {}
    name = str(data.get('name') or '').strip()
    if name:
        f.name = name[:50]
    db.session.commit()
    return jsonify({'message': '已保存', 'folder': _folder_to_dict(f)})


@api_learning_bp.route('/learning/folders/<int:fid>', methods=['DELETE'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_folder_delete(fid):
    """删文件夹：子文件夹提根，夹内资料归根不连带删"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    f = db.session.get(StudyFolder, fid)
    if not f or f.user_id != user.id:
        return jsonify({'message': '文件夹不存在'}), 404
    StudyFolder.query.filter_by(parent_id=fid, user_id=user.id) \
        .update({'parent_id': f.parent_id}, synchronize_session=False)
    StudyMaterial.query.filter_by(folder_id=fid, user_id=user.id) \
        .update({'folder_id': None}, synchronize_session=False)
    db.session.delete(f)
    db.session.commit()
    return jsonify({'message': '已删除'})


# ── 公开资料广场与举报 ────────────────────────────

@api_learning_bp.route('/learning/explore', methods=['GET'])
def api_material_explore():
    """资料广场：全员浏览公开且未下架的资料，支持搜索/筛选/最热最新排序"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    q = (request.args.get('q') or '').strip()
    kind = request.args.get('kind')
    subject = (request.args.get('subject') or '').strip()
    sort = request.args.get('sort') or 'latest'

    query = StudyMaterial.query.filter(StudyMaterial.is_public.is_(True),
                                       StudyMaterial.status == 'active')
    if q:
        query = query.filter(or_(StudyMaterial.title.like(f'%{q}%'),
                                 StudyMaterial.content.like(f'%{q}%')))
    if kind in _MATERIAL_KINDS:
        query = query.filter(StudyMaterial.kind == kind)
    if subject:
        query = query.filter(StudyMaterial.subject == subject)
    if sort == 'hot':
        # 热度 = 浏览量 + 收藏数×5，在应用层算（量级小，避免复杂 SQL）
        mats = query.limit(500).all()
        mats.sort(key=lambda m: (m.views or 0) + len(m.favorites) * 5,
                  reverse=True)
        mats = mats[:60]
    else:
        mats = query.order_by(StudyMaterial.updated_at.desc()).limit(60).all()
    subjects = [r[0] for r in db.session.query(StudyMaterial.subject)
                .filter(StudyMaterial.is_public.is_(True),
                        StudyMaterial.status == 'active',
                        StudyMaterial.subject.isnot(None)).distinct().limit(50).all()]
    return jsonify({'items': [_material_to_dict(m, current_user_id=user.id) for m in mats],
                    'subjects': subjects})


@api_learning_bp.route('/learning/materials/<int:mid>/report', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_report(mid):
    """举报公开资料：同一人对同一资料待处理举报幂等"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m = db.session.get(StudyMaterial, mid)
    if not m or m.status != 'active' or not m.is_public:
        return jsonify({'message': '资料不存在或未公开'}), 404
    if m.user_id == user.id:
        return jsonify({'message': '不能举报自己的资料'}), 400
    exist = MaterialReport.query.filter_by(material_id=mid, reporter_id=user.id,
                                           status='pending').first()
    if exist:
        return jsonify({'message': '您已举报过该资料，正在处理中'}), 409
    data = request.get_json(silent=True) or {}
    r = MaterialReport(material_id=mid, reporter_id=user.id,
                       reason=str(data.get('reason') or '').strip()[:200])
    db.session.add(r)
    db.session.commit()
    return jsonify({'message': '举报已提交，教师会尽快处理', 'report_id': r.id})


@api_learning_bp.route('/learning/material-reports', methods=['GET'])
def api_material_report_list():
    """教师端：举报列表（默认待处理）"""
    user, err = require_teacher(deny_msg='无权访问', unauth_msg='未登录')
    if err:
        return err
    status = request.args.get('status') or 'pending'
    rows = (MaterialReport.query.filter_by(status=status)
            .order_by(MaterialReport.created_at.desc()).limit(100).all())
    items = [{'id': r.id, 'material_id': r.material_id,
              'material_title': r.material.title if r.material else None,
              'author': r.material.user.username if r.material and r.material.user else None,
              'reporter': r.reporter.username if r.reporter else None,
              'reason': r.reason, 'status': r.status,
              'note': r.note, 'created_at': iso_local(r.created_at)}
             for r in rows]
    return jsonify({'items': items})


@api_learning_bp.route('/learning/material-reports/<int:rid>/handle', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_report_handle(rid):
    """教师处理举报：remove 下架资料并通知作者；reject 驳回"""
    user, err = require_teacher(deny_msg='无权访问', unauth_msg='未登录')
    if err:
        return err
    r = db.session.get(MaterialReport, rid)
    if not r or r.status != 'pending':
        return jsonify({'message': '举报不存在或已处理'}), 404
    data = request.get_json(silent=True) or {}
    action = data.get('action')
    if action not in ('remove', 'reject'):
        return jsonify({'message': '参数错误：action 须为 remove/reject'}), 400
    note = str(data.get('note') or '').strip()[:200]
    r.status = 'removed' if action == 'remove' else 'rejected'
    r.handler_id = user.id
    r.note = note
    r.handled_at = utcnow()
    if action == 'remove' and r.material:
        r.material.status = 'removed'
        r.material.is_public = False
        create_notification(r.material.user_id, '您的公开资料已被下架',
                            '《' + (r.material.title or '') + '》因举报经核实被下架，原因：'
                            + (note or '违规内容') + '。修改后可重新公开。',
                            type='warning',
                            related_type='material', related_id=r.material.id, commit=False)
    db.session.commit()
    return jsonify({'message': '已下架' if action == 'remove' else '已驳回举报'})


# ── 关注体系与公开主页 ──────────────────────────

def _user_public_dict(target, viewer):
    following = UserFollow.query.filter_by(follower_id=viewer.id,
                                           followee_id=target.id).first() is not None
    mutual = following and UserFollow.query.filter_by(follower_id=target.id,
                                                      followee_id=viewer.id).first() is not None
    return {'user_id': target.id, 'username': target.username,
            'role': target.role, 'is_following': following, 'is_mutual': mutual,
            'following_count': UserFollow.query.filter_by(follower_id=target.id).count(),
            'fans_count': UserFollow.query.filter_by(followee_id=target.id).count()}


@api_learning_bp.route('/learning/users/search', methods=['GET'])
def api_user_search():
    """按用户名搜索用户（排除机器人），附关注状态"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    q = (request.args.get('q') or '').strip()
    if not q:
        return jsonify({'items': []})
    from database.models import RoleEnum
    users = User.query.filter(User.role != RoleEnum.BOT,
                              User.username.like(f'%{q}%')).limit(20).all()
    items = []
    for tu in users:
        if tu.id == user.id:
            continue
        d = {'user_id': tu.id, 'username': tu.username, 'role': tu.role,
             'public_count': StudyMaterial.query.filter_by(
                 user_id=tu.id, is_public=True, status='active').count()}
        d['is_following'] = UserFollow.query.filter_by(
            follower_id=user.id, followee_id=tu.id).first() is not None
        items.append(d)
    return jsonify({'items': items})


@api_learning_bp.route('/learning/users/<int:uid>/follow', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_follow_toggle(uid):
    """关注/取关：同一接口 toggle，互相关注即好友"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if uid == user.id:
        return jsonify({'message': '不能关注自己'}), 400
    target = db.session.get(User, uid)
    if not target or target.role == 'bot':
        return jsonify({'message': '用户不存在'}), 404
    exist = UserFollow.query.filter_by(follower_id=user.id, followee_id=uid).first()
    if exist:
        db.session.delete(exist)
        db.session.commit()
        return jsonify({'message': '已取消关注', 'following': False})
    db.session.add(UserFollow(follower_id=user.id, followee_id=uid))
    db.session.commit()
    # 互动通知：被关注→通知本人（取关不发；经 ORM 事件实时推送）
    create_notification(target.id, '有人关注了你',
                        f'{user.username} 关注了你，可去对方主页看看。',
                        type='info', related_type='user', related_id=user.id)
    return jsonify({'message': '已关注', 'following': True})


@api_learning_bp.route('/learning/users/<int:uid>/profile', methods=['GET'])
def api_user_public_profile(uid):
    """用户公开主页：关注信息 + 公开资料列表"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    target = db.session.get(User, uid)
    if not target or target.role == 'bot':
        return jsonify({'message': '用户不存在'}), 404
    data = _user_public_dict(target, user)
    if target.id != user.id:
        mats = StudyMaterial.query.filter_by(user_id=uid, is_public=True, status='active') \
            .order_by(StudyMaterial.updated_at.desc()).limit(50).all()
    else:
        mats = StudyMaterial.query.filter_by(user_id=uid) \
            .order_by(StudyMaterial.updated_at.desc()).limit(50).all()
    data['materials'] = [_material_to_dict(m, current_user_id=user.id) for m in mats]
    return jsonify(data)


@api_learning_bp.route('/learning/users/<int:uid>/follows', methods=['GET'])
def api_user_follows(uid):
    """v7.7 关注/粉丝列表：type=following|fans|mutual；限本人查看，他人只能看公开资料"""
    viewer = verify_token()
    if not viewer:
        return jsonify({'message': '未登录'}), 401
    if viewer.id != uid:
        return jsonify({'message': '仅可查看自己的关注关系'}), 403
    ftype = request.args.get('type', 'following')
    if ftype == 'fans':
        # 粉丝列表：谁关注了我
        ids = [r.follower_id for r in UserFollow.query.filter_by(followee_id=uid).all()]
    elif ftype == 'mutual':
        # 互相关注：我关注的人里同时也关注了我的
        my_follows = {r.followee_id for r in UserFollow.query.filter_by(follower_id=uid).all()}
        ids = [r.followee_id for r in UserFollow.query.filter_by(follower_id=uid).all()
               if r.followee_id in my_follows]
    else:
        # 我关注的人（默认）
        ids = [r.followee_id for r in UserFollow.query.filter_by(follower_id=uid).all()]
    users = db.session.query(User).filter(User.id.in_(ids)).all() if ids else []
    return jsonify({'items': [
        {'id': u.id, 'username': u.username, 'role': u.role} for u in users
    ]})


# ── AI 额度与治理（教师） ──────────────────────

@api_learning_bp.route('/learning/ai-quota', methods=['GET'])
def api_ai_quota_mine():
    """任意登录用户查自己当日 AI 额度"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    return jsonify(get_quota_info(user))


@api_learning_bp.route('/learning/ai-governance/summary', methods=['GET'])
def api_ai_governance_summary():
    """教师端：近 N 天 AI 用量按天聚合 + 额度占用 TOP 用户"""
    user, err = require_teacher(deny_msg='无权访问', unauth_msg='未登录')
    if err:
        return err
    days = min(max(request.args.get('days', type=int) or 14, 1), 90)
    since = utcnow() - timedelta(days=days)
    logs = AiUsageLog.query.filter(AiUsageLog.created_at >= since).all()
    per_day = defaultdict(lambda: {'total': 0, 'success': 0, 'degraded': 0, 'fail': 0,
                                   'avg_cost_ms': 0, '_sum': 0})
    by_user = defaultdict(int)
    for lg in logs:
        d = per_day[local_date(lg.created_at).isoformat()]
        d['total'] += 1
        d[lg.status if lg.status in ('success', 'degraded', 'fail') else 'fail'] += 1
        d['_sum'] += lg.cost_ms or 0
        by_user[lg.user_id] += 1
    day_list = []
    for day in sorted(per_day):
        v = per_day[day]
        day_list.append({'day': day, 'total': v['total'], 'success': v['success'],
                         'degraded': v['degraded'], 'fail': v['fail'],
                         'avg_cost_ms': round(v['_sum'] / v['total']) if v['total'] else 0})
    top_users = []
    for uid, cnt in sorted(by_user.items(), key=lambda kv: -kv[1])[:10]:
        tu = db.session.get(User, uid)
        quota = db.session.get(AiQuota, uid)
        top_users.append({'user_id': uid,
                          'username': tu.username if tu else str(uid),
                          'calls': cnt,
                          'daily_limit': quota.daily_limit if quota else 30})
    return jsonify({'per_day': day_list, 'top_users': top_users,
                    'total_calls': len(logs), 'days': days})


@api_learning_bp.route('/learning/ai-governance/logs', methods=['GET'])
def api_ai_governance_logs():
    """教师端：AI 调用日志分页明细，可按用户/动作筛"""
    user, err = require_teacher(deny_msg='无权访问', unauth_msg='未登录')
    if err:
        return err
    page = max(request.args.get('page', type=int) or 1, 1)
    size = min(max(request.args.get('size', type=int) or 20, 1), 100)
    query = AiUsageLog.query
    uid = request.args.get('user_id', type=int)
    action = request.args.get('action')
    if uid:
        query = query.filter(AiUsageLog.user_id == uid)
    if action:
        query = query.filter(AiUsageLog.action.like(f'{action}%'))
    total = query.count()
    rows = query.order_by(AiUsageLog.id.desc()).offset((page - 1) * size).limit(size).all()
    items = [{'id': lg.id, 'user': lg.user.username if lg.user else None,
              'user_id': lg.user_id, 'action': lg.action, 'status': lg.status,
              'cost_ms': lg.cost_ms, 'created_at': iso_local(lg.created_at)}
             for lg in rows]
    return jsonify({'items': items, 'total': total, 'page': page, 'size': size})


@api_learning_bp.route('/learning/ai-governance/quota/<int:uid>', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_ai_governance_quota(uid):
    """教师端：调整指定用户的每日 AI 生成上限"""
    user, err = require_teacher(deny_msg='无权访问', unauth_msg='未登录')
    if err:
        return err
    target = db.session.get(User, uid)
    if not target:
        return jsonify({'message': '用户不存在'}), 404
    data = request.get_json(silent=True) or {}
    try:
        limit = int(data.get('daily_limit'))
    except (TypeError, ValueError):
        return jsonify({'message': 'daily_limit 必须为整数'}), 400
    limit = min(max(limit, 0), 1000)
    quota = db.session.get(AiQuota, uid)
    if quota is None:
        quota = AiQuota(user_id=uid, daily_limit=limit, used_today=0,
                        reset_date=local_today())
        db.session.add(quota)
    else:
        quota.daily_limit = limit
    db.session.commit()
    return jsonify({'message': '已更新', 'user': target.username,
                    'daily_limit': quota.daily_limit})


# ── v7.65 结课归档（「资料空间」新增：学完并及格的专业课程归档 + 本程资料归集）──
#
# 为什么零新表：结课是「掌握度 + 成绩」两个既有事实的派生结论，不是新事实。落一行
# 归档表就得回答「改了权重/重考了试这行要不要跟着变」「课程删了这行怎么办」，而这两个
# 问题在只读聚合下根本不存在。判定门槛走常量单一来源，页面展示什么就按什么判。

# 及格线：课程下可计入考核的平均得分率 ≥60%。刻意与 api.learning_engine.PASS_RATIO
# （0.8，节点小测/终测通过线）分开：那是「一次测验算不算过」，这是「一门课够不够格结课」，
# 共用一个常量会让两处语义互相牵制。
COURSE_PASS_RATIO = 0.6


def _candidate_course_ids(user_id):
    """本人「在修/学过」的课程集合：有掌握度记录的 KP 所属课程 ∪ 有成绩的课程。

    不从 Course 全表起算：主数据是全系统共享的（六大模块同一套表），全表扫会让每个人
    都看到一堆与自己无关的课程。"""
    ids = set()
    rows = (db.session.query(Chapter.course_id)
            .select_from(KnowledgeMastery)
            .join(KnowledgePoint, KnowledgeMastery.knowledge_point_id == KnowledgePoint.id)
            .join(Chapter, KnowledgePoint.chapter_id == Chapter.id)
            .filter(KnowledgeMastery.user_id == user_id).distinct().all())
    ids |= {r[0] for r in rows if r[0]}
    exam_ids = {r[0] for r in db.session.query(Result.exam_id)
                .filter(Result.student_id == user_id).all()}
    if exam_ids:
        ids |= {e[0] for e in db.session.query(Exam.course_id)
                .filter(Exam.id.in_(exam_ids), Exam.course_id.isnot(None)).all()}
    from homework.models import Homework, HomeworkSubmission, SubmissionStatusEnum
    hw_ids = {r[0] for r in db.session.query(HomeworkSubmission.homework_id)
              .filter(HomeworkSubmission.student_id == user_id,
                      HomeworkSubmission.status == SubmissionStatusEnum.GRADED).all()}
    if hw_ids:
        ids |= {c[0] for c in db.session.query(Homework.course_id)
                .filter(Homework.id.in_(hw_ids), Homework.course_id.isnot(None)).all()}
    return ids


def _course_exam_grades(user_id, course_ids):
    """{course_id: [考核明细]} —— 本人课程下考试成绩。

    过滤与成绩册 _collect_exam_rates 同口径：非草稿 + 已发布成绩（results_published=False
    时学生侧本就看不到分数，拿它算及格等于用学生看不到的数据判学生）。"""
    if not course_ids:
        return {}
    exams = Exam.query.filter(Exam.course_id.in_(course_ids),
                              Exam.status != ExamStatusEnum.DRAFT,
                              Exam.results_published == True).all()  # noqa: E712
    if not exams:
        return {}
    emap = {e.id: e for e in exams}
    out = defaultdict(list)
    for r in Result.query.filter(Result.exam_id.in_(list(emap)),
                                 Result.student_id == user_id).all():
        if not r.total_score or r.total_score <= 0 or r.score is None:
            continue
        out[emap[r.exam_id].course_id].append({
            'type': 'exam', 'item_id': r.exam_id, 'title': emap[r.exam_id].title,
            'score': round(float(r.score), 2), 'total': round(float(r.total_score), 2),
            'ratio': round(float(r.score) / float(r.total_score), 4),
            'at': iso_local(r.submitted_at)})
    return out


def _course_homework_grades(user_id, course_ids):
    """{course_id: [考核明细]} —— 本人课程下作业成绩（非草稿作业 + 已批改提交）。

    只认 GRADED：submitted 尚未定分，计入会把「没批」误算成「零分」。
    及格判定统一走课程线 60%，不逐条采用作业自身的 pass_score（那是教师对单次
    作业的统计线，与结课线不是同一件事，混用会让一门课的门槛随作业配置飘移）。"""
    if not course_ids:
        return {}
    from homework.models import (Homework, HomeworkSubmission,
                                 HomeworkStatusEnum, SubmissionStatusEnum)
    hws = Homework.query.filter(Homework.course_id.in_(course_ids),
                                Homework.status != HomeworkStatusEnum.DRAFT).all()
    if not hws:
        return {}
    hmap = {h.id: h for h in hws}
    subs = HomeworkSubmission.query.filter(
        HomeworkSubmission.homework_id.in_(list(hmap)),
        HomeworkSubmission.student_id == user_id,
        HomeworkSubmission.status == SubmissionStatusEnum.GRADED).all()
    out = defaultdict(list)
    for s in subs:
        if not s.max_score or s.max_score <= 0 or s.total_score is None:
            continue
        hw = hmap[s.homework_id]
        out[hw.course_id].append({
            'type': 'homework', 'item_id': hw.id, 'title': hw.title,
            'score': round(float(s.total_score), 2), 'total': round(float(s.max_score), 2),
            'ratio': round(float(s.total_score) / float(s.max_score), 4),
            'at': iso_local(s.graded_at or s.submitted_at)})
    return out


def _course_kps(course_ids):
    """{course_id: [KnowledgePoint]} —— 课程下 active 知识点（软删的不算结课缺口）。"""
    if not course_ids:
        return {}
    out = defaultdict(list)
    rows = (KnowledgePoint.query.join(Chapter, KnowledgePoint.chapter_id == Chapter.id)
            .filter(Chapter.course_id.in_(course_ids), KnowledgePoint.status == 'active')
            .all())
    for kp in rows:
        if kp.chapter:
            out[kp.chapter.course_id].append(kp)
    return out


def _course_material_counts(user_id, course_ids):
    """{course_id: 本程资料份数}：走资料所挂 KP 的课程链反查，一次 group_by 批量。

    结课档案本身不挂 KP（knowledge_point_id 为空），所以不会被计进本程资料——
    否则「导出档案 → 份数+1 → 再导出」会自增，属自喂。"""
    if not course_ids:
        return {}
    rows = (db.session.query(Chapter.course_id, func.count(StudyMaterial.id))
            .join(KnowledgePoint, KnowledgePoint.chapter_id == Chapter.id)
            .join(StudyMaterial, StudyMaterial.knowledge_point_id == KnowledgePoint.id)
            .filter(StudyMaterial.user_id == user_id,
                    StudyMaterial.status == 'active',
                    Chapter.course_id.in_(course_ids))
            .group_by(Chapter.course_id).all())
    return {r[0]: r[1] for r in rows if r[0]}


def _course_completion(user_id, course_id, kps, mastery_map, grades, material_count):
    """单门课结课判定 → dict。口径：
      学完 = 本人有掌握度记录的那些 KP，原始 level 全部 >= eng.MASTERED_LEVEL(80)；
      及格 = 可计入考核（考试+作业）平均得分率 >= COURSE_PASS_RATIO(0.6)，且至少有一项。

    掌握度用原始值而不用衰减展示值：结课是历史事实，不该因为半年没复习而「被退课」；
    页面上同时下发 mastery_shown（衰减后），让人看见现在的真实水位。"""
    learned = [kp for kp in kps if kp.id in mastery_map]
    raws = [mastery_map[kp.id][0] for kp in learned]
    shown = [mastery_map[kp.id][1] for kp in learned]
    unmet = sum(1 for v in raws if v < eng.MASTERED_LEVEL)
    ratios = [g['ratio'] for g in grades]
    pass_ratio = round(sum(ratios) / len(ratios), 4) if ratios else None
    done_ok = bool(learned) and unmet == 0
    pass_ok = bool(ratios) and pass_ratio >= COURSE_PASS_RATIO
    gaps = []
    if not learned:
        gaps.append('本课程还没有你的知识点掌握记录')
    elif unmet:
        gaps.append('%d 个已学知识点未达 %d%% 掌握门槛' % (unmet, round(eng.MASTERED_LEVEL)))
    if not ratios:
        gaps.append('本课程下没有可计入的考试/作业成绩（未发布或未批改不计）')
    elif pass_ratio < COURSE_PASS_RATIO:
        gaps.append('平均得分率 %.1f%% 未达 %d%% 及格线'
                    % (pass_ratio * 100, round(COURSE_PASS_RATIO * 100)))
    course = db.session.get(Course, course_id)
    major = course.major if course else None
    return {
        'course_id': course_id,
        'course_name': course.name if course else '已删除课程',
        'major_id': major.id if major else None,
        'major_name': major.name if major else '未分类',
        'kp_total': len(kps), 'kp_learned': len(learned), 'kp_unmet': unmet,
        'mastery_avg': round(sum(shown) / len(shown), 1) if shown else 0.0,
        'mastery_min': round(min(shown), 1) if shown else 0.0,
        'grade_count': len(grades), 'pass_ratio': pass_ratio,
        'last_grade_at': max((g['at'] for g in grades if g['at']), default=None),
        'material_count': material_count,
        'done_ok': done_ok, 'pass_ok': pass_ok,
        'completed': done_ok and pass_ok,
        'gaps': gaps,
    }


def _mastery_pair_map(user_id, kp_ids):
    """{kp_id: (原始 level, 衰减后展示值, 最近验证时间)} —— 一次 IN 批量防逐条查。

    同时保留原始值与展示值：结课判定看原始值（历史事实），页面水位线看展示值。
    形状是既有 (raw, shown) 二元组的超集，_course_completion 只取 [0]/[1] 不受影响。"""
    ids = [k for k in set(kp_ids) if k]
    if not ids:
        return {}
    now = utcnow()
    out = {}
    for m in KnowledgeMastery.query.filter(KnowledgeMastery.user_id == user_id,
                                           KnowledgeMastery.knowledge_point_id.in_(ids)).all():
        out[m.knowledge_point_id] = (float(m.level or 0),
                                     eng.decayed_level(m.level, m.last_verified_at, now),
                                     iso_local(m.last_verified_at))
    return out


def _course_bundle(user_id, course_id):
    """单门课的结课计算包：判定摘要 + 考核明细 + KP 明细 + 本程资料。

    详情端点与归档端点共用，保证「页面上看到的」与「导出档案里的」是同一份数。"""
    kps = _course_kps({course_id}).get(course_id, [])
    kp_ids = [kp.id for kp in kps]
    mastery_map = _mastery_pair_map(user_id, kp_ids)
    exam_g = _course_exam_grades(user_id, {course_id}).get(course_id, [])
    hw_g = _course_homework_grades(user_id, {course_id}).get(course_id, [])
    grades = sorted(exam_g + hw_g, key=lambda g: g['at'] or '', reverse=True)
    mat_count = _course_material_counts(user_id, {course_id}).get(course_id, 0)
    info = _course_completion(user_id, course_id, kps, mastery_map, grades, mat_count)
    kp_rows = []
    for kp in kps:
        raw, shown, verified = mastery_map.get(kp.id, (None, None, None))
        kp_rows.append({
            'id': kp.id, 'name': kp.name,
            'chapter': kp.chapter.name if kp.chapter else None,
            'difficulty': kp.difficulty,
            'level_raw': raw, 'level_shown': shown, 'last_verified_at': verified,
            'learned': kp.id in mastery_map,
        })
    materials = []
    if kp_ids:
        kname = {kp.id: kp.name for kp in kps}
        for m in (StudyMaterial.query
                  .filter(StudyMaterial.user_id == user_id,
                          StudyMaterial.status == 'active',
                          StudyMaterial.knowledge_point_id.in_(kp_ids))
                  .order_by(StudyMaterial.created_at.desc()).limit(200).all()):
            materials.append({
                'id': m.id, 'title': m.title, 'kind': m.kind, 'source': m.source,
                'subject': m.subject, 'knowledge_point_id': m.knowledge_point_id,
                'kp_name': kname.get(m.knowledge_point_id),
                'attachment_count': len(m.attachment_json or []),
                'created_at': iso_local(m.created_at),
            })
    return info, grades, kp_rows, materials


@api_learning_bp.route('/learning/completed-courses', methods=['GET'])
def api_completed_courses_list():
    """结课归档列表：completed（双门槛均过）+ pending（差在哪）两组 + 未归类资料数。

    pending 也下发是刻意的：只给结果不给出路，用户面对「没结课」无从行动；
    gaps 里的中文缺口说明直接告诉他是差掌握度还是差成绩。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    ids = _candidate_course_ids(user.id)
    completed, pending = [], []
    if ids:
        kps_map = _course_kps(ids)
        all_kp_ids = {kp.id for lst in kps_map.values() for kp in lst}
        mastery_map = _mastery_pair_map(user.id, all_kp_ids)
        exam_g = _course_exam_grades(user.id, ids)
        hw_g = _course_homework_grades(user.id, ids)
        mat_map = _course_material_counts(user.id, ids)
        for cid in ids:
            grades = sorted(exam_g.get(cid, []) + hw_g.get(cid, []),
                            key=lambda g: g['at'] or '', reverse=True)
            info = _course_completion(user.id, cid, kps_map.get(cid, []), mastery_map,
                                      grades, mat_map.get(cid, 0))
            (completed if info['completed'] else pending).append(info)
    completed.sort(key=lambda x: x['last_grade_at'] or '', reverse=True)
    pending.sort(key=lambda x: (-x['kp_learned'], x['course_name']))
    untagged = db.session.query(func.count(StudyMaterial.id)).filter(
        StudyMaterial.user_id == user.id, StudyMaterial.status == 'active',
        StudyMaterial.knowledge_point_id.is_(None),
        # 结课档案不挂 KP（防本程份数自喂），但也不该被算进「待补挂」——
        # 它本来就是课程维度的产物，否则每导一次档案提醒条就 +1，越导越假
        ~StudyMaterial.title.like('结课档案·%')).scalar() or 0
    return jsonify({
        'completed': completed, 'pending': pending,
        'totals': {'completed': len(completed), 'pending': len(pending)},
        'untagged_count': untagged,
        'mastery_line': eng.MASTERED_LEVEL, 'pass_line': COURSE_PASS_RATIO,
    })


@api_learning_bp.route('/learning/completed-courses/<int:course_id>', methods=['GET'])
def api_completed_course_detail(course_id):
    """单门课档案详情：判定摘要 + 考核明细 + KP 掌握度明细 + 本程资料列表。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if course_id not in _candidate_course_ids(user.id):
        return jsonify({'message': '课程不存在或与你无学习关联'}), 404
    info, grades, kp_rows, materials = _course_bundle(user.id, course_id)
    return jsonify({'course': info, 'grades': grades, 'kps': kp_rows, 'materials': materials})


def _course_archive_markdown(info, grades, kp_rows, materials):
    """结课档案 Markdown：概览 / 考核明细 / 知识点明细 / 本程资料 四段。"""
    lines = [
        '# 结课档案 · %s' % info['course_name'],
        '',
        '> 归档时间：%s ｜ 专业：%s ｜ 判定口径：已学知识点原始掌握度全 ≥ %d%%，'
        '可计入考核平均得分率 ≥ %d%%'
        % (fmt_local(utcnow()), info['major_name'],
           round(eng.MASTERED_LEVEL), round(COURSE_PASS_RATIO * 100)),
        '',
        '## 课程概览',
        '',
        '| 项目 | 数值 |',
        '| --- | --- |',
        '| 知识点（已学/总数） | %d / %d |' % (info['kp_learned'], info['kp_total']),
        '| 平均掌握度（当前） | %.1f%% |' % info['mastery_avg'],
        '| 最低掌握度（当前） | %.1f%% |' % info['mastery_min'],
        '| 可计入考核项 | %d 项 |' % info['grade_count'],
        '| 平均得分率 | %s |' % ('%.1f%%' % (info['pass_ratio'] * 100) if info['pass_ratio'] is not None else '—'),
        '| 本程资料 | %d 份 |' % info['material_count'],
    ]
    lines += ['', '## 考核明细', '']
    if grades:
        lines += ['| 类型 | 名称 | 得分 | 得分率 | 时间 |', '| --- | --- | --- | --- | --- |']
        for g in grades:
            lines.append('| %s | %s | %.2f / %.2f | %.1f%% | %s |' % (
                '考试' if g['type'] == 'exam' else '作业', g['title'],
                g['score'], g['total'], g['ratio'] * 100, g['at'] or '—'))
    else:
        lines.append('（无可计入的考核成绩）')
    lines += ['', '## 知识点掌握度明细', '']
    if kp_rows:
        lines += ['| 章节 | 知识点 | 原始掌握度 | 当前掌握度 | 最近验证 |',
                  '| --- | --- | --- | --- | --- |']
        for r in kp_rows:
            lines.append('| %s | %s | %s | %s | %s |' % (
                r['chapter'] or '—', r['name'],
                ('%.1f%%' % r['level_raw']) if r['level_raw'] is not None else '未学',
                ('%.1f%%' % r['level_shown']) if r['level_shown'] is not None else '—',
                (r['last_verified_at'] or '')[:10] or '—'))
    else:
        lines.append('（本课程下暂无 active 知识点）')
    lines += ['', '## 本程资料', '']
    if materials:
        _kind_label = {'video_script': '视频脚本', 'mindmap': '思维导图', 'lecture': '讲义',
                       'summary': '摘要', 'quiz': '练习题集', 'lesson_plan': '教案', 'manual': '手写'}
        lines += ['| 标题 | 类型 | 关联知识点 | 时间 |', '| --- | --- | --- | --- |']
        for m in materials:
            lines.append('| %s | %s | %s | %s |' % (
                m['title'], _kind_label.get(m['kind'], m['kind']),
                m['kp_name'] or '—', (m['created_at'] or '')[:10] or '—'))
    else:
        lines.append('（本课程下暂无归档资料）')
    lines.append('')
    return '\n'.join(lines)


@api_learning_bp.route('/learning/completed-courses/<int:course_id>/archive-doc', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_completed_course_archive(course_id):
    """导出结课档案 Markdown，落库为一条个人资料（kind=summary，可在资料库点开/编辑）。

    幂等按 (user_id, title) 匹配 active 记录做覆盖更新，重复导出不堆文件；
    不挂 knowledge_point_id：档案是课程维度的产物，挂回 KP 会被 _course_material_counts
    计入本程资料，形成「导出→份数+1→再导出」的自喂。
    被举报下架（status=removed）的旧档案不参与匹配——下架内容不借导出复活，
    用户会拿到一份新档案，旧行维持下架态等待原有处置流程。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if course_id not in _candidate_course_ids(user.id):
        return jsonify({'message': '课程不存在或与你无学习关联'}), 404
    info, grades, kp_rows, materials = _course_bundle(user.id, course_id)
    if not info['completed']:
        return jsonify({'message': '未达结课门槛，暂不能归档', 'gaps': info['gaps']}), 400
    md = _course_archive_markdown(info, grades, kp_rows, materials)
    title = ('结课档案·%s' % info['course_name'])[:200]
    existing = StudyMaterial.query.filter_by(user_id=user.id, title=title, status='active').first()
    if existing:
        existing.content = md
        db.session.commit()
        return jsonify({'message': '结课档案已更新', 'material_id': existing.id, 'created': False})
    mat = StudyMaterial(user_id=user.id, title=title, content=md,
                        kind='summary', source='manual',
                        subject=(info['major_name'] or '')[:50] or None)
    db.session.add(mat)
    db.session.commit()
    return jsonify({'message': '结课档案已生成并归档到资料库', 'material_id': mat.id, 'created': True})


# ── v7.67 练习题集→题库同步（自我学习产物经共享单一题库进在线考试/作业练习）──

def _material_sync_chain(m):
    """同步建题的专业链：资料自身 KP→章→课→专业，退来源计划的专业。

    返回 (major_id, course_id, chapter_id)；Question.major_id 非空是硬前置，
    推不出时返回 (None, None, None) 由端点引导用户手选（不静默塞默认专业）。"""
    kp = db.session.get(KnowledgePoint, m.knowledge_point_id) if m.knowledge_point_id else None
    if kp:
        chapter = db.session.get(Chapter, kp.chapter_id) if kp.chapter_id else None
        course = db.session.get(Course, chapter.course_id) if chapter and chapter.course_id else None
        if course and course.major_id:
            return course.major_id, course.id, (chapter.id if chapter else None)
    plan = db.session.get(StudyPlan, m.plan_id) if m.plan_id else None
    if plan and plan.major_id:
        return plan.major_id, plan.course_id, None
    return None, None, None


@api_learning_bp.route('/learning/materials/<int:mid>/to-questions', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_material_to_questions(mid):
    """把「练习题集」资料同步进共享题库：creator=本人 / 私有 / source=ai，按题干幂等。

    拍板口径（v7.67）：只同步 kind=quiz；只落 Question——考试/作业与题库同源，
    入表后两模块走既有「选题」流程自然可用，不越权自动建考试/建作业。
    解析走规则主路（quiz 模板本版已定死固定格式），与 Word 导入共用同一解析器，
    确定性路径不耗 AI 额度；重复点击按题干去重不堆题。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    m, err = _get_own_material(user, mid)
    if err:
        return err
    if m.kind != 'quiz':
        return jsonify({'message': '仅「练习题集」类资料可同步题库；讲义课后习题请先另存为练习题集'}), 400
    data = request.get_json(silent=True) or {}
    from api.question_routes import (_parse_question_lines, _normalize_options,
                                     _normalize_knowledge)
    items = [q for q in _parse_question_lines((m.content or '').splitlines())
             if (q.get('content') or '').strip() and (q.get('answer') or '').strip()]
    if not items:
        return jsonify({'message': '正文未解析出题目：旧模板/降级生成的题集请先按新口径重新生成'}), 400
    try:
        explicit = int(data.get('major_id')) if data.get('major_id') not in (None, '') else None
    except (TypeError, ValueError):
        return jsonify({'message': 'major_id 必须为整数'}), 400
    chain_major, course_id, chapter_id = _material_sync_chain(m)
    if explicit is not None and not db.session.get(Major, explicit):
        return jsonify({'message': '专业不存在'}), 400
    major_id = explicit if explicit is not None else chain_major
    if major_id is None:
        return jsonify({'message': '未能推导专业（资料未挂知识点且无专业计划来源），请选一个专业',
                        'need_major': True}), 400
    kp_fallback = None
    if m.knowledge_point_id:
        kp0 = db.session.get(KnowledgePoint, m.knowledge_point_id)
        kp_fallback = kp0.name if kp0 and kp0.status == 'active' else None
    contents = [it['content'] for it in items]
    exist = {r[0] for r in db.session.query(Question.content).filter(
        Question.creator_id == user.id, Question.content.in_(contents)).all()}
    created, skipped, ids = 0, 0, []
    linked = None            # 本轮未建新题时保持 None：没挂新题也没得可报，区别于 0（挂了但没匹配上）
    for it in items:
        if it['content'] in exist:
            skipped += 1
            continue
        knowledge = _normalize_knowledge(it.get('knowledge') or kp_fallback or '')
        q = Question(content=it['content'],
                     options=_normalize_options(it['options']),
                     answer=it['answer'],
                     analysis=it['analysis'],
                     knowledge=knowledge,
                     major_id=major_id, course_id=course_id, chapter_id=chapter_id,
                     type=it['type'], difficulty=it['difficulty'],
                     source='ai', creator_id=user.id, is_public=False)
        db.session.add(q)
        db.session.flush()
        ids.append(q.id)
        created += 1
    if created:
        db.session.commit()
        # 挂接口径与手动建题/AI 出题完全同源：只认同专业 active 知识点、单题上限 5、
        # 匹配不到绝不自动建 KP；题目已独立 commit，挂接属附带收益，失败不误报入库失败。
        linked = 0
        try:
            for qid in ids:
                q = db.session.get(Question, qid)
                if q is not None and q.knowledge:
                    linked += len(eng.link_question_kps_by_names(
                        db.session, q, q.knowledge, major_id=major_id))
            db.session.commit()
        except Exception:
            db.session.rollback()
            linked = None
            logger.exception('[learning] 题集同步挂知识点失败（题目已正常入库）material=%s', mid)
        try:
            from utils.redis_cache import invalidate_question_cache
            invalidate_question_cache(major_id=major_id, course_id=course_id)
        except Exception:
            logger.exception('[learning] 题集同步题库缓存失效失败 material=%s', mid)
    return jsonify({'message': '已同步 %s 题入题库，跳过重复 %s 题' % (created, skipped),
                    'created': created, 'skipped': skipped, 'major_id': major_id,
                    'question_ids': ids, 'kp_linked': linked})


# ── v7.67 规划应用→跨模块只读联动引导条（不新建事实，答题自动核销走既有链路）──

@api_learning_bp.route('/learning/active-plan-context', methods=['GET'])
def api_active_plan_context():
    """当前生效学习计划的只读摘要：供在线考试/作业练习/错题本页顶引导条。

    拍板口径：规划应用后其他模块只展示关联引导、不代建考试/作业；多个 active
    取最近创建的一份；practice 任务的答题推进已由 eng.auto_complete_tasks 在
    答题链路里自动核销，本端点只读不算第二套账。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    plan = StudyPlan.query.filter_by(user_id=user.id, status='active') \
        .order_by(StudyPlan.id.desc()).first()
    if not plan:
        return jsonify({'has_plan': False})
    tasks = plan.tasks or []
    kp_ids, kps = set(), []
    for t in tasks:
        kp = t.knowledge_point
        if kp and kp.id not in kp_ids:
            kp_ids.add(kp.id)
            kps.append({'id': kp.id, 'name': kp.name})
    practice = [t for t in tasks if t.task_type == 'practice']
    return jsonify({
        'has_plan': True,
        'plan_id': plan.id,
        'title': plan.title,
        'end_date': str(plan.end_date) if plan.end_date else None,
        'task_total': len(tasks),
        'task_done': sum(1 for t in tasks if t.status == 'done'),
        'practice_total': len(practice),
        'practice_done': sum(1 for t in practice if t.status == 'done'),
        'kp_count': len(kps),
        'kps': kps[:8],
    })

