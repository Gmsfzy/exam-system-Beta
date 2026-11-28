from flask import Blueprint, request, jsonify, current_app
from database.models import (
    Notification, User, Exam, ExamSession, Answer, Result, NotificationTypeEnum,
)
from database import db
from utils.timeutil import utcnow, iso_local, fmt_local
from utils.security import verify_token
from utils.notify import create_notification  # 实现已上移至 utils/notify.py（此处再导出保持历史引用兼容）
from datetime import timedelta

api_notification_bp = Blueprint('api_notification', __name__)

# 文案常量化：去重要按 title 比对，写两处字面量迟早改得不一致导致去重失效
PUBLISH_TITLE_PREFIX = '新考试发布：'
MANUAL_GRADE_TITLE = '有新的试卷需要人工批改'
MANUAL_GRADE_REPEAT_HOURS = 24    # 同一场考试的批改提醒最密一天一次


def _current_user():
    """通知接口统一鉴权：身份只认 JWT，不再信任 user_id 参数（防 IDOR）。"""
    user = verify_token()
    if not user:
        return None, (jsonify({'error': '请先登录'}), 401)
    return user, None

def create_exam_publish_notification(exam, commit=True):
    """考试发布时提醒**受邀名单里的**学生（v7.46 接线到发布接口）。

    不群发全体学生的原因：本场考不考得到他是看 `exam_students` 名单的，给没被邀请的
    人也发「你有一场考试」既是噪音也是信息泄漏（考试标题外泄）。每位学生每场只发一次，
    避免「撤回发布→再发布」刷屏。返回实际条数。不传 commit=False 时自行提交。
    """
    title = '%s%s' % (PUBLISH_TITLE_PREFIX, exam.title)
    sent = 0
    for es in list(exam.exam_students):
        student = es.student
        if student is None:
            continue
        exists = Notification.query.filter_by(user_id=student.id, related_type='exam',
                                             related_id=exam.id, title=title).first()
        if exists:
            continue
        create_notification(
            user_id=student.id,
            title=title,
            content=f'考试「{exam.title}」已发布，请及时查看并参加。',
            type='info',
            related_type='exam',
            related_id=exam.id,
            commit=False
        )
        sent += 1
    if sent and commit:
        db.session.commit()
    return sent

def create_exam_result_notification(result, commit=True):
    """考试成绩发布时给学生发送通知。

    防御性处理：若关联考试已被删除（孤儿 Result），则用通用文案兜底，
    避免 result.exam 为 None 时整条交卷/发布链路崩溃。
    """
    exam = result.exam
    exam_title = exam.title if exam is not None else '某次考试'
    create_notification(
        user_id=result.student_id,
        title=f'考试成绩已公布：{exam_title}',
        content=f'您在「{exam_title}」中的成绩为 {result.score}/{result.total_score}。',
        type='success',
        related_type='result',
        related_id=result.id,
        commit=commit
    )

def create_manual_grade_notification(exam, commit=True):
    """本场考试出现待人工批改的试卷时提醒**创建教师**（v7.46 接线到交卷结算）。

    两处与旧写法不同：
    - 只提醒 exam 创建者，不给全体教师群发——别的教师既改不动这份卷也不该收到提醒；
    - 按 24h 窗口去重：30 人交卷刷 30 条同样提醒没人受得了，而「批完一批后再也没信儿」
      也不能接受，所以同一场考试一天最多一条。
    返回 1/0 表示是否发了。
    """
    pending = (db.session.query(Answer.id)
               .join(ExamSession, Answer.session_id == ExamSession.id)
               .filter(ExamSession.exam_id == exam.id,
                       Answer.needs_manual_grade.is_(True),
                       Answer.manual_score.is_(None)).count())
    if not pending:
        return 0
    teacher = db.session.get(User, exam.creator_id)
    if teacher is None:
        return 0
    since = utcnow() - timedelta(hours=MANUAL_GRADE_REPEAT_HOURS)
    recent = Notification.query.filter(
        Notification.user_id == teacher.id,
        Notification.related_type == 'exam',
        Notification.related_id == exam.id,
        Notification.title == MANUAL_GRADE_TITLE,
        Notification.created_at >= since).first()
    if recent:
        return 0
    create_notification(
        user_id=teacher.id,
        title=MANUAL_GRADE_TITLE,
        content=f'考试「{exam.title}」有 {pending} 题需要人工批改，请及时处理。',
        type='warning',
        related_type='exam',
        related_id=exam.id,
        commit=commit
    )
    return 1

@api_notification_bp.route('/notifications', methods=['GET'])
def get_notifications():
    """获取当前用户的通知列表"""
    user, err = _current_user()
    if err:
        return err
    user_id = user.id

    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)

    notifications = Notification.query.filter_by(user_id=user_id)\
        .order_by(Notification.created_at.desc())\
        .paginate(page=page, per_page=per_page)

    return jsonify({
        'notifications': [{
            'id': n.id,
            'title': n.title,
            'content': n.content,
            'type': n.type,
            'read': n.read,
            'related_type': n.related_type,
            'related_id': n.related_id,
            'created_at': iso_local(n.created_at),
            'time_ago': get_time_ago(n.created_at)
        } for n in notifications.items],
        'total': notifications.total,
        'page': page,
        'per_page': per_page
    })

@api_notification_bp.route('/notifications/unread', methods=['GET'])
def get_unread_count():
    """获取未读通知数量"""
    user, err = _current_user()
    if err:
        return err
    count = Notification.query.filter_by(user_id=user.id, read=False).count()
    return jsonify({'unread_count': count})

@api_notification_bp.route('/notifications/<int:id>/read', methods=['PUT'])
def mark_as_read(id):
    """标记单个通知为已读（校验归属）"""
    user, err = _current_user()
    if err:
        return err
    notification = Notification.query.get_or_404(id)
    if notification.user_id != user.id:
        return jsonify({'error': '无权操作他人通知'}), 403
    notification.read = True
    db.session.commit()
    return jsonify({'success': True})

@api_notification_bp.route('/notifications/read_all', methods=['PUT'])
def mark_all_as_read():
    """标记当前用户所有通知为已读"""
    user, err = _current_user()
    if err:
        return err
    Notification.query.filter_by(user_id=user.id, read=False).update({'read': True})
    db.session.commit()
    return jsonify({'success': True})

@api_notification_bp.route('/notifications/<int:id>', methods=['DELETE'])
def delete_notification(id):
    """删除单个通知（校验归属）"""
    user, err = _current_user()
    if err:
        return err
    notification = Notification.query.get_or_404(id)
    if notification.user_id != user.id:
        return jsonify({'error': '无权操作他人通知'}), 403
    db.session.delete(notification)
    db.session.commit()
    return jsonify({'success': True})

@api_notification_bp.route('/notifications/clear_all', methods=['DELETE'])
def clear_all_notifications():
    """清空当前用户所有通知"""
    user, err = _current_user()
    if err:
        return err
    Notification.query.filter_by(user_id=user.id).delete()
    db.session.commit()
    return jsonify({'success': True})

def get_time_ago(dt):
    """计算时间差并返回友好格式"""
    now = utcnow()
    diff = now - dt
    
    if diff < timedelta(minutes=1):
        return '刚刚'
    elif diff < timedelta(hours=1):
        minutes = int(diff.total_seconds() // 60)
        return f'{minutes}分钟前'
    elif diff < timedelta(days=1):
        hours = int(diff.total_seconds() // 3600)
        return f'{hours}小时前'
    elif diff < timedelta(days=7):
        days = diff.days
        return f'{days}天前'
    else:
        return fmt_local(dt, '%Y-%m-%d')