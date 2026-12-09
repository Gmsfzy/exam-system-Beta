from database import db
from database.types import UTCDateTime, JSONType
from utils.timeutil import utcnow

class RoleEnum:
    TEACHER = "teacher"
    STUDENT = "student"
    BOT = "bot"  # 系统训练对手（快速 PK 机器人），不可登录、不参与排行/积分入账

class ExamStatusEnum:
    DRAFT = "draft"
    PUBLISHED = "published"
    ENDED = "ended"

class GradeComponentTypeEnum:
    """v5.21 课程成绩册计分组件类型（String 承载、无 DB CHECK）。"""
    HOMEWORK = "homework"
    EXAM = "exam"
    ALL = (HOMEWORK, EXAM)

class GradeAggregateEnum:
    """v5.21 计分组件聚合策略：mean 仅计已完成项 / all 未做按 0 计入分母 / best 取最高得分率。"""
    MEAN = "mean"
    ALL = "all"
    BEST = "best"
    VALUES = (MEAN, ALL, BEST)

class QuestionTypeEnum:
    SINGLE_CHOICE = "single_choice"
    MULTIPLE_CHOICE = "multiple_choice"
    FILL_BLANK = "fill_blank"
    TRUE_FALSE = "true_false"
    SHORT_ANSWER = "short_answer"
    PROGRAMMING = "programming"       # 编程题
    APPLICATION = "application"       # 应用题
    CALCULATION = "calculation"       # 计算题

    # 主观题集合：这些题型支持教师人工评分
    SUBJECTIVE_TYPES = {SHORT_ANSWER, PROGRAMMING, APPLICATION, CALCULATION}

    @classmethod
    def is_subjective(cls, q_type: str) -> bool:
        """判断是否为需要人工评分的主观题"""
        return q_type in cls.SUBJECTIVE_TYPES

    @classmethod
    def label(cls, q_type: str) -> str:
        """返回题型的中文名称"""
        return _QUESTION_TYPE_LABELS.get(q_type, q_type)


_QUESTION_TYPE_LABELS = {
    'single_choice':   '单选题',
    'multiple_choice': '多选题',
    'fill_blank':      '填空题',
    'true_false':      '判断题',
    'short_answer':    '问答题',
    'programming':     '编程题',
    'application':     '应用题',
    'calculation':     '计算题',
    'essay':           '论述题',   # 历史题型兜底（与前端 utils/enums.js 对齐）
}
# 公开别名：供导入解析等需要反查（中文→枚举键）的场景复用同一事实源
QUESTION_TYPE_LABELS = _QUESTION_TYPE_LABELS

class DifficultyEnum:
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"

    LABELS = {
        'easy': '简单',
        'medium': '中等',
        'hard': '困难',
    }

    @classmethod
    def label(cls, difficulty: str) -> str:
        """返回难度的中文名称（v4.6.1 枚举收敛：全后端唯一 label 来源）"""
        return cls.LABELS.get(difficulty, difficulty)

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(20), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True)  # , nullable=False)
    password_hash = db.Column(db.String(60), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    sanctioned_at = db.Column(UTCDateTime)          # 竞技处罚时间（NULL=正常）
    sanction_reason = db.Column(db.String(200))     # 受限原因公示
    token_valid_at = db.Column(UTCDateTime)         # 令牌吊销水位（v4.6.1）：早于此时刻签发的 JWT 一律失效，NULL=从未吊销
    is_study_report_public = db.Column(db.Boolean, default=False, nullable=False)  # 学习报告是否公开（True=他人可查看）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    @property
    def is_sanctioned(self):
        return self.sanctioned_at is not None

    def set_password(self, password):
        from database import bcrypt
        self.password_hash = bcrypt.generate_password_hash(password).decode('utf-8')

    def check_password(self, password):
        from database import bcrypt
        return bcrypt.check_password_hash(self.password_hash, password)

    def is_teacher(self):
        return self.role == RoleEnum.TEACHER

    def is_student(self):
        return self.role == RoleEnum.STUDENT

class Department(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)
    description = db.Column(db.Text)

    majors = db.relationship('Major', backref='department', lazy=True, cascade='all, delete-orphan')

class Major(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text)
    department_id = db.Column(db.Integer, db.ForeignKey('department.id'))

    __table_args__ = (
        db.UniqueConstraint('department_id', 'name', name='_dept_major_uc'),
    )

    courses = db.relationship('Course', backref='major', lazy=True, cascade='all, delete-orphan')
    questions = db.relationship('Question', backref='major', lazy=True)

class Course(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'), nullable=False)
    description = db.Column(db.Text)
    credit = db.Column(db.Float)
    semester = db.Column(db.String(20))

    __table_args__ = (
        db.UniqueConstraint('major_id', 'name', name='_major_course_uc'),
    )

    chapters = db.relationship('Chapter', backref='course', lazy=True, cascade='all, delete-orphan')
    questions = db.relationship('Question', backref='course', lazy=True)
    grade_schemes = db.relationship('CourseGradeScheme', backref='course', lazy=True,
                                    cascade='all, delete-orphan')

class CourseGradeScheme(db.Model):
    """v5.21 课程成绩册权重方案：一个教师对一门课的一条计分组件（作业/考试）。

    仅驱动只读加权视图，不改任何判分/total_score/ledger 口径；序列化在 gradebook_routes。"""
    __tablename__ = 'course_grade_scheme'
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=False, index=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)  # 建方案的教师
    component_type = db.Column(db.String(20), nullable=False, default=GradeComponentTypeEnum.HOMEWORK)  # homework/exam
    name = db.Column(db.String(100), nullable=False, default='')
    weight = db.Column(db.Float, nullable=False, default=0.0)   # 0~100，视图按 Σ权重归一，不强制和为 100
    aggregate = db.Column(db.String(10), nullable=False, default=GradeAggregateEnum.MEAN)  # mean/all/best
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    # 同表仅 created_by 一个 user 外键，显式 foreign_keys 规避歧义崩溃历史坑
    author = db.relationship('User', foreign_keys=[created_by])

class Chapter(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=False)
    description = db.Column(db.Text)
    order_num = db.Column(db.Integer, default=0)

    __table_args__ = (
        db.UniqueConstraint('course_id', 'name', name='_course_chapter_uc'),
    )

    questions = db.relationship('Question', backref='chapter', lazy=True, cascade='all, delete-orphan')

class Question(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    content = db.Column(db.Text, nullable=False)
    options = db.Column(JSONType)  # JSON 选项列表
    answer = db.Column(db.Text, nullable=False)
    analysis = db.Column(db.Text)
    knowledge = db.Column(db.Text)  # 知识点标签，逗号分隔（旧兜底；知识点主数据源见 question_knowledge_point）
    tags = db.Column(JSONType)  # v5.23 题目自由标签：字符串数组，多维组织/检索；与知识点正交，不进掌握度/判分/推荐口径
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'))
    chapter_id = db.Column(db.Integer, db.ForeignKey('chapter.id'))
    type = db.Column(db.String(20), nullable=False)
    difficulty = db.Column(db.String(20), nullable=False)
    source = db.Column(db.String(20), nullable=False, default='manual')  # manual/ai/past_exam
    creator_id = db.Column(db.Integer, db.ForeignKey('user.id'))  # 创建者（历史题目为 NULL）
    is_public = db.Column(db.Boolean, nullable=False, default=False)  # 是否公开到公共题库
    # 材料题（v4.3）：同 material_group 的题目共享一段阅读材料，material 存于组内每题（取首条非空）
    material = db.Column(db.Text)
    material_group = db.Column(db.String(50))
    # OJ 评测用例（v4.7 编程题）：[{input, expected}] stdin/stdout 判分；空=无自动评测，回落 AI/人工评分
    test_cases = db.Column(JSONType)
    # 编程语言（v6.9 OJ 多语言）：python/java/javascript（阶段 2 扩 c/cpp）；仅编程题有意义，默认 python 兼容存量
    language = db.Column(db.String(20), nullable=False, default='python')
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    creator = db.relationship('User', backref='questions', lazy=True)

class Exam(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    start_time = db.Column(UTCDateTime, nullable=False)
    end_time = db.Column(UTCDateTime, nullable=False)
    duration = db.Column(db.Integer, nullable=False)  # 分钟
    status = db.Column(db.String(20), nullable=False, default=ExamStatusEnum.DRAFT)
    creator_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=True, index=True)  # v5.21 课程归属（可空，成绩册聚合用）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    invitation_code = db.Column(db.String(20), unique=True)
    invitation_url = db.Column(db.String(500))

    # ── v4.3 考务增强（迁移 0012）──────────────────────────────
    results_published = db.Column(db.Boolean, nullable=False, default=True)   # 成绩发布控制：False 时学生不可见分数
    max_attempts = db.Column(db.Integer, nullable=False, default=1)           # 最多作答次数（1=不允许补考/重考）
    score_strategy = db.Column(db.String(10), nullable=False, default='last') # 多次成绩策略 last/best
    paper_mode = db.Column(db.String(10), nullable=False, default='unified')  # unified 统一卷 / random 逐人抽题
    random_count = db.Column(db.Integer, nullable=False, default=0)           # random 模式每人抽题数（0=全卷）
    shuffle_options = db.Column(db.Boolean, nullable=False, default=False)    # 选择题选项逐人乱序
    multi_score_rule = db.Column(db.String(20), nullable=False, default='all_or_nothing')  # 多选题：all_or_nothing/partial(漏选按比例)
    anonymous_grading = db.Column(db.Boolean, nullable=False, default=False)  # 批改盲评（隐学生名）

    # ── v6.1 竞赛段位加分（迁移 0041，单向：竞赛→考试，只加分不免考）──
    rank_bonus_tier = db.Column(db.String(20), nullable=True)    # 段位门槛（取 `competition.gamification.TIERS` 的段位名，如青铜/黄金/王者），NULL=不启用
    rank_bonus_score = db.Column(db.Float, nullable=False, default=0)  # 达段位学生的加分（0=关闭）

    creator = db.relationship('User', backref=db.backref('exams', cascade='all, delete-orphan'), lazy=True)
    course = db.relationship('Course', backref='exams')
    # 删除考试时 ORM 级联清理题目配置/受邀学生/会话/成绩（依赖记录无独立存在意义）
    exam_questions = db.relationship('ExamQuestion', backref='exam', lazy=True,
                                     cascade='all, delete-orphan')
    exam_students = db.relationship('ExamStudent', backref='exam', lazy=True,
                                    cascade='all, delete-orphan')
    sessions = db.relationship('ExamSession', backref='exam', lazy=True,
                               cascade='all, delete-orphan')
    results = db.relationship('Result', backref='exam', lazy=True,
                              cascade='all, delete-orphan')

    def generate_invitation_code(self):
        import random
        import string
        # 8 位大写字母+数字（36^8 ≈ 2.82 万亿组合）；设最大重试次数防御性兜底，
        # 避免极端情况下 while 查重无限循环（正常碰撞概率可忽略）
        alphabet = string.ascii_uppercase + string.digits
        for _ in range(10):
            code = ''.join(random.choices(alphabet, k=8))
            if not Exam.query.filter_by(invitation_code=code).first():
                self.invitation_code = code
                return
        raise RuntimeError("邀请码生成连续 10 次碰撞，请重试")

    def generate_invitation_url(self, base_url):
        # Vue3 SPA 承接：学生仪表盘读取 ?join= 邀请码后调 /api/exam/join/<code> 加入
        if self.invitation_code:
            self.invitation_url = f"{base_url}student?join={self.invitation_code}"

class ExamQuestion(db.Model):
    exam_id = db.Column(db.Integer, db.ForeignKey('exam.id'), primary_key=True)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), primary_key=True)
    score = db.Column(db.Float, nullable=False, default=1.0)
    order = db.Column(db.Integer, nullable=False)

    question = db.relationship('Question')

class ExamStudent(db.Model):
    exam_id = db.Column(db.Integer, db.ForeignKey('exam.id'), primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('user.id'), primary_key=True)
    invited_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    extra_attempts = db.Column(db.Integer, nullable=False, default=0)  # 额外授权次数（补考）v4.3

    student = db.relationship('User')

class ExamSession(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    exam_id = db.Column(db.Integer, db.ForeignKey('exam.id'), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    start_time = db.Column(UTCDateTime)
    end_time = db.Column(UTCDateTime)
    status = db.Column(db.String(20), nullable=False, default='in_progress')
    switch_count = db.Column(db.Integer, default=0)  # 切屏次数
    # ── v4.3 多次作答与逐人随机卷（迁移 0012）──
    attempt_no = db.Column(db.Integer, nullable=False, default=1)  # 第几次作答
    score = db.Column(db.Float)                                    # 本次得分（成绩单次记录）
    assigned_question_ids = db.Column(JSONType)                    # paper_mode=random 时本次抽到的题 id 列表
    option_map = db.Column(JSONType)                               # 选项乱序映射 {qid: [原索引...]}（仅含被打乱的题）

    student = db.relationship('User', backref=db.backref('exam_sessions', cascade='all, delete-orphan'), lazy=True)
    answers = db.relationship('Answer', backref='session', lazy=True,
                              cascade='all, delete-orphan')

class Answer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey('exam_session.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), nullable=False)
    student_answer = db.Column(db.Text)
    is_correct = db.Column(db.Boolean)
    score = db.Column(db.Float)                  # AI 评分
    manual_score = db.Column(db.Float)           # 教师人工评分（None 表示未人工评分）
    manual_comment = db.Column(db.Text)          # 教师评语
    needs_manual_grade = db.Column(db.Boolean, default=False)  # 是否需要人工评分
    oj_verdict = db.Column(db.String(10))          # OJ 自动评测结果 AC/WA/TLE/RE（仅编程题有用例时写入）
    # v7.0 阶段 3 异步评测队列：pending=排队中 grading=评测中 done=已回填 failed=重放超限
    # （仅交卷链路异步模式写入；同步模式与练习/作业链路保持 NULL，读端按「非 pending/grading 即终态」处理）
    oj_status = db.Column(db.String(10))
    oj_attempts = db.Column(db.Integer, nullable=False, default=0)  # 异步评测已尝试次数（失败重放判据）

    @property
    def effective_score(self):
        """有效得分：有人工评分时取人工，否则取 AI"""
        return self.manual_score if self.manual_score is not None else (self.score or 0)

    @property
    def is_manual_graded(self):
        """是否已人工评分"""
        return self.manual_score is not None

class Result(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    exam_id = db.Column(db.Integer, db.ForeignKey('exam.id'), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    score = db.Column(db.Float, nullable=False)
    total_score = db.Column(db.Float, nullable=False)
    submitted_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    ai_analysis = db.Column(db.Text)
    # ── v4.3 多次作答与成绩复核（迁移 0012）──
    session_id = db.Column(db.Integer)  # 成绩来源会话（普通 Integer 防循环外键；best/last 策略随之更新）
    review_status = db.Column(db.String(20), nullable=False, default='none')  # none/requested/resolved/rejected 成绩申诉
    review_reason = db.Column(db.Text)     # 学生申诉理由
    review_reply = db.Column(db.Text)      # 教师复核回复
    reviewed_at = db.Column(UTCDateTime)   # 复核时间

    # 同一学生同一考试只允许一条成绩记录，防止并发重复提交
    __table_args__ = (
        db.UniqueConstraint('exam_id', 'student_id', name='_result_exam_student_uc'),
    )

    student = db.relationship('User', backref=db.backref('results', cascade='all, delete-orphan'), lazy=True)

class NotificationTypeEnum:
    SUCCESS = "success"
    WARNING = "warning"
    INFO = "info"
    ERROR = "error"

class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text)
    type = db.Column(db.String(20), nullable=False, default=NotificationTypeEnum.INFO)
    read = db.Column(db.Boolean, nullable=False, default=False)
    related_type = db.Column(db.String(20))  # exam, result, question 等
    related_id = db.Column(db.Integer)       # 关联的实体ID
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    user = db.relationship('User', backref=db.backref('notifications', cascade='all, delete-orphan'), lazy=True)


# ── 自我学习模块 ──────────────────────────────────────────────────────
class WrongAnswerRecord(db.Model):
    """错题本：记录用户答错的题目，支持自动收录（考试/竞赛/练习后）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), nullable=False)
    # 来源：exam 考试 / competition 竞赛 / practice 自由刷题
    source_type = db.Column(db.String(20), nullable=False)
    source_id = db.Column(db.Integer)
    wrong_answer = db.Column(db.Text)
    correct_answer = db.Column(db.Text)
    # 掌握标记：用户重做改对或手动标记后变 True
    is_mastered = db.Column(db.Boolean, nullable=False, default=False)
    wrong_count = db.Column(db.Integer, nullable=False, default=1)  # 累计答错次数
    last_wrong_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    mastered_at = db.Column(UTCDateTime)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    # v4.4 逐题 AI 归因分析：错因诊断文本（重新生成会覆盖）
    ai_analysis = db.Column(db.Text)
    ai_analyzed_at = db.Column(UTCDateTime)

    __table_args__ = (
        # 同一用户同一题目保持单条，新增时累加 wrong_count
        db.UniqueConstraint('user_id', 'question_id', name='_wrong_question_uc'),
    )

    user = db.relationship('User', backref=db.backref('wrong_records', cascade='all, delete-orphan'), lazy=True)
    question = db.relationship('Question')


class PracticeSession(db.Model):
    """自由刷题会话（不计分/不计时，纯练习）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(100))           # 练习名称（可选）
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'))
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'))
    status = db.Column(db.String(20), nullable=False, default='in_progress')  # in_progress / completed
    questions_count = db.Column(db.Integer, default=0)
    correct_count = db.Column(db.Integer, default=0)
    total_time_sec = db.Column(db.Integer, default=0)
    start_time = db.Column(UTCDateTime, nullable=False, default=utcnow)
    end_time = db.Column(UTCDateTime)

    user = db.relationship('User', backref=db.backref('practice_sessions', cascade='all, delete-orphan'), lazy=True)
    answers = db.relationship('PracticeAnswer', backref='session', lazy=True,
                              cascade='all, delete-orphan')


class PracticeAnswer(db.Model):
    """练习会话内单题作答记录"""
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey('practice_session.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), nullable=False)
    student_answer = db.Column(db.Text)
    is_correct = db.Column(db.Boolean)
    time_spent_sec = db.Column(db.Integer, default=0)
    answered_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    question = db.relationship('Question')


class StudyPlan(db.Model):
    """学习计划：由多个具体任务条目组成（学知识点/看资源/刷题/自定义），勾选打卡推进"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    target_count = db.Column(db.Integer, nullable=False, default=50)  # 旧题量式字段，保留兼容（任务清单式下不再使用）
    completed_count = db.Column(db.Integer, nullable=False, default=0)
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'))
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'))
    chapter_id = db.Column(db.Integer, db.ForeignKey('chapter.id'))
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date)
    status = db.Column(db.String(20), nullable=False, default='active')  # active / completed / paused
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    user = db.relationship('User', backref=db.backref('study_plans', cascade='all, delete-orphan'), lazy=True)
    tasks = db.relationship('StudyPlanTask', backref='plan', lazy=True,
                            cascade='all, delete-orphan', order_by='StudyPlanTask.order_num, StudyPlanTask.id')


class StudyPlanTask(db.Model):
    """学习计划任务条目：计划的最小执行单元，可勾选打卡"""
    id = db.Column(db.Integer, primary_key=True)
    plan_id = db.Column(db.Integer, db.ForeignKey('study_plan.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    task_type = db.Column(db.String(20), nullable=False, default='custom')
    # knowledge_point=学知识点 / resource=看资源 / practice=刷题 / custom=自定义
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))
    resource_id = db.Column(db.Integer, db.ForeignKey('learning_resource.id'))
    question_count = db.Column(db.Integer)               # 建议刷题数（practice 型）
    progress_count = db.Column(db.Integer, nullable=False, default=0)  # 已刷题数（practice 型自动核销累计）
    estimated_minutes = db.Column(db.Integer)            # 预计时长
    due_date = db.Column(db.Date)                        # 截止日（可空；逾期前端标红）
    status = db.Column(db.String(20), nullable=False, default='pending')  # pending/done
    done_at = db.Column(UTCDateTime)
    auto_done = db.Column(db.Boolean, nullable=False, default=False)  # 是否由系统自动核销（区别于手动打卡）
    order_num = db.Column(db.Integer, default=0)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.Index('ix_plan_task_plan', 'plan_id'),
    )

    knowledge_point = db.relationship('KnowledgePoint')
    resource = db.relationship('LearningResource')


class StudyLog(db.Model):
    """学习日志：每次考试/竞赛/练习结束后聚合写入，供学习报告查询"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    log_type = db.Column(db.String(20), nullable=False)  # exam / competition / practice
    reference_id = db.Column(db.Integer)                  # exam_id / comp_id / session_id
    total_questions = db.Column(db.Integer, default=0)
    correct_count = db.Column(db.Integer, default=0)
    score_ratio = db.Column(db.Float)                     # 正确率 0-1
    time_spent_sec = db.Column(db.Integer, default=0)
    studied_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    user = db.relationship('User', backref=db.backref('study_logs', cascade='all, delete-orphan'), lazy=True)


# ── 专业学习路径 + 知识图谱 ──────────────────────────────────────────

# 题目-知识点 多对多关联表（新功能主数据源；Question.knowledge 旧字符串字段保留只读兜底）
question_knowledge_point = db.Table(
    'question_knowledge_point',
    db.Column('question_id', db.Integer, db.ForeignKey('question.id'), primary_key=True),
    db.Column('knowledge_point_id', db.Integer, db.ForeignKey('knowledge_point.id'), primary_key=True),
)


class KnowledgePoint(db.Model):
    """知识点：结构化实体，挂到章节下，替代逗号分隔字符串作为知识点主数据源"""
    id = db.Column(db.Integer, primary_key=True)
    chapter_id = db.Column(db.Integer, db.ForeignKey('chapter.id'), nullable=False)
    name = db.Column(db.String(80), nullable=False)
    description = db.Column(db.Text)
    order_num = db.Column(db.Integer, default=0)          # 章内顺序
    difficulty = db.Column(db.String(20), nullable=False, default='easy')  # easy/medium/hard
    status = db.Column(db.String(20), nullable=False, default='active')    # active/deprecated（软删）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('chapter_id', 'name', name='_chapter_kp_uc'),
        db.Index('ix_kp_chapter', 'chapter_id'),
        db.Index('ix_kp_name', 'name'),
    )

    chapter = db.relationship('Chapter', backref='knowledge_points')
    questions = db.relationship('Question', secondary=question_knowledge_point,
                                backref='knowledge_points', lazy=True)


class KnowledgeEdge(db.Model):
    """知识点关系边：prerequisite 前置依赖 / related 关联 / derived 衍生"""
    id = db.Column(db.Integer, primary_key=True)
    source_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'), nullable=False)  # 前置/源
    target_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'), nullable=False)  # 后继/目标
    relation_type = db.Column(db.String(20), nullable=False, default='prerequisite')
    weight = db.Column(db.Float, default=1.0)             # 关联强度，预留推荐用
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('source_id', 'target_id', 'relation_type', name='_edge_uc'),
        db.Index('ix_edge_source', 'source_id'),
        db.Index('ix_edge_target', 'target_id'),
    )

    source = db.relationship('KnowledgePoint', foreign_keys=[source_id])
    target = db.relationship('KnowledgePoint', foreign_keys=[target_id])


class LearningPath(db.Model):
    """专业学习路径：学习者为自己规划的结构化学习路线（个人学习计划：目标+周期+节点）"""
    id = db.Column(db.Integer, primary_key=True)
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'), nullable=False)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    learning_goal = db.Column(db.Text)                   # 学习目标：学完后希望达到什么程度
    start_date = db.Column(db.Date)                      # 计划开始日期
    target_end_date = db.Column(db.Date)                 # 计划完成日期
    target_hours = db.Column(db.Integer)                  # 预计总学时
    difficulty = db.Column(db.String(20), default='medium')
    version = db.Column(db.String(20), nullable=False, default='v1')
    status = db.Column(db.String(20), nullable=False, default='draft')  # draft/published/archived
    creator_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.UniqueConstraint('major_id', 'title', 'version', name='_path_uc'),
        db.Index('ix_path_major_status', 'major_id', 'status'),
    )

    creator = db.relationship('User')
    major = db.relationship('Major', backref='learning_paths')
    nodes = db.relationship('LearningPathNode', backref='path', lazy=True,
                            cascade='all, delete-orphan', order_by='LearningPathNode.order_num')


class LearningPathNode(db.Model):
    """路径节点：路径中的一个学习步骤。

    学习对象六选一（至少挂一种，v7.21 放宽）：
    知识点 / 章节 / 课程 / 外链 / 富文本 / 附件。外链与富文本是「非结构化素材」的
    落点——规划仓模板里既有结构化条目，也有老师随手放进来的资料链接。
    """
    id = db.Column(db.Integer, primary_key=True)
    path_id = db.Column(db.Integer, db.ForeignKey('learning_path.id'), nullable=False)
    node_type = db.Column(db.String(20), nullable=False, default='knowledge_point')  # knowledge_point/chapter/course/link/text/file
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))
    chapter_id = db.Column(db.Integer, db.ForeignKey('chapter.id'))
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'))          # v7.21 整门课程节点
    order_num = db.Column(db.Integer, nullable=False, default=0)
    role = db.Column(db.String(20), nullable=False, default='core')  # core/elective/review
    estimated_minutes = db.Column(db.Integer, default=30)
    notebook_id = db.Column(db.Integer, db.ForeignKey('notebook.id'), nullable=True)  # 配套代码笔记本
    # ── v7.21 非结构化素材 ──────────────────────────────
    title = db.Column(db.String(200))        # 外链/富文本/附件的展示标题
    url = db.Column(db.String(500))          # 外链地址
    content = db.Column(db.Text)             # 富文本 / 学习说明
    file_name = db.Column(db.String(255))    # 附件落盘文件名（uploads/ 下）
    file_size = db.Column(db.Integer)        # 附件字节数

    __table_args__ = (
        # 六类学习对象至少挂一种（v7.21 由「知识点或章节」放宽）
        db.CheckConstraint(
            '(knowledge_point_id IS NOT NULL) OR (chapter_id IS NOT NULL) '
            'OR (course_id IS NOT NULL) OR (url IS NOT NULL) '
            'OR (content IS NOT NULL) OR (file_name IS NOT NULL)',
            name='_node_ref_check'),
        # 同一路径内顺序号唯一（重排序时先置负数临时值再落最终值）
        db.UniqueConstraint('path_id', 'order_num', name='_path_node_order_uc'),
        db.Index('ix_path_node_path', 'path_id'),
    )

    knowledge_point = db.relationship('KnowledgePoint')
    chapter = db.relationship('Chapter')
    course = db.relationship('Course')
    notebook = db.relationship('Notebook', foreign_keys=[notebook_id])


class PlanCategoryEnum:
    """学习架构分类（v7.32）：学段/领域五分类，规划仓按此归档框架模板。"""
    UNIVERSITY = 'university'
    MIDDLE = 'middle'
    PRIMARY = 'primary'
    SOCIAL = 'social'
    EXAM = 'exam'

    ALL = (UNIVERSITY, MIDDLE, PRIMARY, SOCIAL, EXAM)
    LABELS = {
        UNIVERSITY: '大学',
        MIDDLE: '中学',
        PRIMARY: '小学',
        SOCIAL: '社会学科',
        EXAM: '等级考试',
    }

    @classmethod
    def label(cls, category):
        return cls.LABELS.get(category, category)


class PlanSubject(db.Model):
    """规划仓的学科/专业目录（v7.32）：按分类归档，内置若干，用户可自行添加。

    owner_id 为空表示系统内置（所有人可见）；非空表示用户自建（仅本人可见/可删）。
    模板通过 subject_id 归属到某个学科，同一分类下名称唯一，避免重复造目录。
    """
    __tablename__ = 'plan_subject'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    category = db.Column(db.String(20), nullable=False, default='university')
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), index=True)
    is_builtin = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    # v7.47 主数据映射：规划仓的「学科」与教学侧的「专业」是两套目录（前者按学段/领域、
    # 后者是行政专业），不强行合并；同名时通过这一列关联，让规划仓能显示并跳到对应专业。
    # 可空：内置学科与不对应任何专业的学科保持无映射。
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'), index=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('category', 'name', name='_plan_subject_uc'),
        db.Index('ix_plan_subject_category', 'category'),
    )

    owner = db.relationship('User')
    major = db.relationship('Major', foreign_keys=[major_id])


class PlanTemplate(db.Model):
    """学习规划仓模板（v7.21，v7.32 升级为学习架构）：可复用的学习路线模板。

    template_type：structured 结构化（条目挂课程/章节/知识点）
                   unstructured 非结构化（条目为外链/富文本/附件）
    visibility：private 仅自己可见 / public 公开到模板市场
    category/subject_id：按学段分类 + 学科专业归档（v7.32）
    is_framework：学习架构模板——条目只写阶段/模块框架，不含具体讲义与知识点（v7.32）
    is_builtin：系统内置框架（v7.32）；v7.45 起教师可直接编辑，编辑即本地化
                   （置 False + 归该教师），学生仍只能「复制成我的」
    seed_key：出厂内置框架锚点，启动补种按它判重（v7.45）
    """
    __tablename__ = 'plan_template'
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'))          # 可空：跨专业通用模板
    subject_id = db.Column(db.Integer, db.ForeignKey('plan_subject.id'))
    category = db.Column(db.String(20), nullable=False, default='university',
                         server_default='university')
    is_framework = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    is_builtin = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    template_type = db.Column(db.String(20), nullable=False, default='structured')
    visibility = db.Column(db.String(10), nullable=False, default='private')
    difficulty = db.Column(db.String(20), default='medium')
    target_hours = db.Column(db.Integer)
    use_count = db.Column(db.Integer, nullable=False, default=0)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), index=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)
    # v7.45 出厂内置框架锚点：`database.init_data.PLAN_FRAMEWORK_SEEDS` 每条算一个
    # 稳定哈希，启动补种按它判重（不再按标题）。教师编辑后置 is_builtin=False
    # 但 seed_key 保留，既是「已本地化」的标记，也是「恢复内置」的还原锚点。
    seed_key = db.Column(db.String(64))

    __table_args__ = (
        db.Index('ix_plan_tpl_visibility', 'visibility'),
        db.Index('ix_plan_tpl_major', 'major_id'),
        db.Index('ix_plan_tpl_category', 'category'),
        db.Index('ix_plan_tpl_subject', 'subject_id'),
        # 一个出厂种子最多对应一现行（NULL 不参与唯一冲突，用户自建模板不受影响）
        db.Index('ux_plan_tpl_seed_key', 'seed_key', unique=True),
    )

    owner = db.relationship('User')
    major = db.relationship('Major')
    subject = db.relationship('PlanSubject')
    items = db.relationship('PlanTemplateItem', backref='template', lazy=True,
                            cascade='all, delete-orphan',
                            order_by='PlanTemplateItem.order_num')


class PlanTemplateItem(db.Model):
    """模板条目：模板中的一个有序学习步骤，指向某类学习对象。"""
    __tablename__ = 'plan_template_item'
    id = db.Column(db.Integer, primary_key=True)
    template_id = db.Column(db.Integer, db.ForeignKey('plan_template.id'), nullable=False)
    item_type = db.Column(db.String(20), nullable=False, default='course')  # course/chapter/knowledge_point/link/text/file/module
    title = db.Column(db.String(200))
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'))
    chapter_id = db.Column(db.Integer, db.ForeignKey('chapter.id'))
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))
    url = db.Column(db.String(500))
    content = db.Column(db.Text)
    file_name = db.Column(db.String(255))
    file_size = db.Column(db.Integer)
    required = db.Column(db.Boolean, nullable=False, default=True)
    estimated_minutes = db.Column(db.Integer, default=60)
    order_num = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        db.UniqueConstraint('template_id', 'order_num', name='_plan_tpl_item_order_uc'),
        db.Index('ix_plan_tpl_item_tpl', 'template_id'),
        # 条目必须挂一种学习对象
        db.CheckConstraint(
            '(course_id IS NOT NULL) OR (chapter_id IS NOT NULL) '
            'OR (knowledge_point_id IS NOT NULL) OR (url IS NOT NULL) '
            'OR (content IS NOT NULL) OR (file_name IS NOT NULL)',
            name='_plan_tpl_item_ref_check'),
    )

    course = db.relationship('Course')
    chapter = db.relationship('Chapter')
    knowledge_point = db.relationship('KnowledgePoint')


class UserPathEnrollment(db.Model):
    """用户选课：用户加入某条学习路径"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    path_id = db.Column(db.Integer, db.ForeignKey('learning_path.id'), nullable=False)
    enrolled_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    status = db.Column(db.String(20), nullable=False, default='active')  # active/completed/abandoned
    current_node_id = db.Column(db.Integer, db.ForeignKey('learning_path_node.id'))
    completed_count = db.Column(db.Integer, default=0)
    total_count = db.Column(db.Integer, default=0)        # 入学时节点总数快照
    completed_at = db.Column(UTCDateTime)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'path_id', name='_enroll_uc'),
        db.Index('ix_enroll_user', 'user_id'),
    )

    user = db.relationship('User', backref=db.backref('path_enrollments', cascade='all, delete-orphan'))
    path = db.relationship('LearningPath', backref='enrollments')
    current_node = db.relationship('LearningPathNode')


class UserNodeProgress(db.Model):
    """用户节点进度：用户在路径节点上的学习状态（同 user+node 仅一条）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    path_id = db.Column(db.Integer, db.ForeignKey('learning_path.id'), nullable=False)  # 冗余便于按路径聚合
    node_id = db.Column(db.Integer, db.ForeignKey('learning_path_node.id'), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='not_started')  # not_started/in_progress/mastered/skipped
    started_at = db.Column(UTCDateTime)
    mastered_at = db.Column(UTCDateTime)
    time_spent_sec = db.Column(db.Integer, default=0)
    attempts_count = db.Column(db.Integer, default=0)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'node_id', name='_user_node_uc'),
        db.Index('ix_unp_user_path', 'user_id', 'path_id'),
    )

    node = db.relationship('LearningPathNode', backref='user_progress')


class LearningResource(db.Model):
    """学习资源：挂在知识点或章节下的学习材料（文本/视频/练习/外链）"""
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    type = db.Column(db.String(20), nullable=False, default='text')  # text/video/exercise/external_link
    content = db.Column(db.Text)                          # 文本内容/嵌入代码
    url = db.Column(db.String(500))                       # 视频/外链地址
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))
    chapter_id = db.Column(db.Integer, db.ForeignKey('chapter.id'))
    creator_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    order_num = db.Column(db.Integer, default=0)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    knowledge_point = db.relationship('KnowledgePoint', backref='resources')


# ── 学习闭环：掌握度/笔记/小测/复习/打卡/证书 ────────────────────────

class KnowledgeMastery(db.Model):
    """知识点掌握度：答题数据驱动的 KP 级别掌握模型（存原始值，展示时按遗忘曲线衰减）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'), nullable=False)
    level = db.Column(db.Float, nullable=False, default=0.0)   # 原始掌握度 0-100
    last_verified_at = db.Column(UTCDateTime, nullable=False, default=utcnow)  # 衰减锚点（最近一次验证时间）
    total_attempts = db.Column(db.Integer, nullable=False, default=0)
    total_correct = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'knowledge_point_id', name='_user_kp_mastery_uc'),
        db.Index('ix_mastery_user', 'user_id'),
    )

    user = db.relationship('User', backref=db.backref('kp_masteries', cascade='all, delete-orphan'))
    knowledge_point = db.relationship('KnowledgePoint', backref='masteries')


class UserKpNote(db.Model):
    """个人知识笔记：每个知识点一篇总结笔记（upsert 语义，学完后沉淀为个人知识资产）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'), nullable=False)
    content = db.Column(db.Text, nullable=False, default='')
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'knowledge_point_id', name='_user_kp_note_uc'),
        db.Index('ix_note_user', 'user_id'),
    )

    user = db.relationship('User', backref=db.backref('kp_notes', cascade='all, delete-orphan'))
    knowledge_point = db.relationship('KnowledgePoint', backref='notes')


class QuizAttempt(db.Model):
    """轻量小测尝试：节点小测/路径终测共用（客观题即时判分，不走正式考试体系）"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    scope_type = db.Column(db.String(20), nullable=False)   # node / path_final
    node_id = db.Column(db.Integer, db.ForeignKey('learning_path_node.id'))
    path_id = db.Column(db.Integer, db.ForeignKey('learning_path.id'))
    question_ids = db.Column(JSONType)                       # 组卷快照 [question_id, ...]
    questions_count = db.Column(db.Integer, nullable=False, default=0)
    correct_count = db.Column(db.Integer, nullable=False, default=0)
    score_ratio = db.Column(db.Float)                        # 0-1，完成后写入
    status = db.Column(db.String(20), nullable=False, default='in_progress')  # in_progress/completed
    started_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    completed_at = db.Column(UTCDateTime)

    __table_args__ = (
        db.Index('ix_quiz_user_scope', 'user_id', 'scope_type'),
    )

    user = db.relationship('User', backref=db.backref('quiz_attempts', cascade='all, delete-orphan'))
    node = db.relationship('LearningPathNode')
    path = db.relationship('LearningPath')
    answers = db.relationship('QuizAttemptAnswer', backref='attempt', lazy=True,
                              cascade='all, delete-orphan')


class QuizAttemptAnswer(db.Model):
    """小测单题作答"""
    id = db.Column(db.Integer, primary_key=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey('quiz_attempt.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), nullable=False)
    student_answer = db.Column(db.Text)
    is_correct = db.Column(db.Boolean)
    answered_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    question = db.relationship('Question')


class ReviewItem(db.Model):
    """间隔复习卡（简化 SM-2）：错题/衰减知识点按遗忘曲线排期，到期进入今日复习队列"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id'), nullable=False)
    interval_days = db.Column(db.Integer, nullable=False, default=1)
    repetitions = db.Column(db.Integer, nullable=False, default=0)   # 连续答对次数
    ease = db.Column(db.Float, nullable=False, default=2.5)          # 难度因子 1.3~2.8
    due_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    status = db.Column(db.String(20), nullable=False, default='pending')  # pending/retired
    source_type = db.Column(db.String(20), nullable=False, default='wrong')  # wrong/mastery_decay
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'question_id', name='_user_review_uc'),
        db.Index('ix_review_user_due', 'user_id', 'status', 'due_at'),
    )

    user = db.relationship('User', backref=db.backref('review_items', cascade='all, delete-orphan'))
    question = db.relationship('Question')


class StudyCheckin(db.Model):
    """学习打卡：有效学习行为（交练/核销/小测/复习）自动写入当日记录，驱动连击天数"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    day = db.Column(db.Date, nullable=False)
    minutes = db.Column(db.Integer, nullable=False, default=0)   # 当日累计学习分钟数
    tasks_done = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    # v4.4 打卡心情日志：心情（happy/calm/tired/frustrated）与当日总结
    mood = db.Column(db.String(16))
    content = db.Column(db.Text)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'day', name='_user_day_checkin_uc'),
        db.Index('ix_checkin_user_day', 'user_id', 'day'),
    )

    user = db.relationship('User', backref=db.backref('checkins', cascade='all, delete-orphan'))


class PathCertificate(db.Model):
    """路径结业证书：完成全部节点 + 终测通过（>=80%）后颁发，幂等"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    path_id = db.Column(db.Integer, db.ForeignKey('learning_path.id'), nullable=False)
    serial_no = db.Column(db.String(32), nullable=False, unique=True)
    final_score = db.Column(db.Float, nullable=False, default=0.0)  # 终测得分率 0-1
    summary = db.Column(JSONType)   # 快照：{path_title, major_name, nodes, kps, minutes, earned_date}
    earned_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'path_id', name='_user_path_cert_uc'),
    )

    user = db.relationship('User', backref=db.backref('certificates', cascade='all, delete-orphan'))
    path = db.relationship('LearningPath', backref='certificates')


# ── 证书中心：社会/第三方证书（用户上传 + 教师核验）─────────────

# 类别/核验状态标签单一来源：后端与前端均以此为准，新增类别须同步补 label
CERT_CATEGORY_LABELS = {
    'language': '外语等级', 'it': '计算机等级', 'practice': '职业资格',
    'academic': '学历学位', 'award': '竞赛获奖', 'other': '其他',
}
CERT_VERIFY_LABELS = {'pending': '待核验', 'verified': '已核验', 'rejected': '已驳回'}


class UserCertificate(db.Model):
    """社会/第三方证书：用户登记现实获得的证书（四六级/计算机等级/一建二建/毕业学位等），
    上传佐证附件，教师核验后方在证书墙标记「已核验」；核验状态不阻止展示，仅影响角标。"""
    __tablename__ = 'user_certificate'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    category = db.Column(db.String(20), nullable=False, default='other')
    title = db.Column(db.String(200), nullable=False)          # 证书名称，如「全国大学英语六级证书」
    issuer = db.Column(db.String(120))                         # 发证机构
    cert_no = db.Column(db.String(80))                         # 现实证书编号（可空）
    serial_no = db.Column(db.String(32), nullable=False, unique=True)  # 系统编号 ZHX-
    grade = db.Column(db.String(60))                           # 成绩/等级，如「425 分」「合格」
    earned_date = db.Column(UTCDateTime)                       # 获证日期
    note = db.Column(db.Text)                                  # 用户备注
    file_name = db.Column(db.String(120))                      # 佐证附件落盘名（uploads/）
    file_orig = db.Column(db.String(200))                      # 原始文件名
    file_size = db.Column(db.Integer)                          # 附件字节
    verify_status = db.Column(db.String(12), nullable=False, default='pending')
    verify_note = db.Column(db.String(200))                    # 教师核验意见
    verified_by = db.Column(db.Integer, db.ForeignKey('user.id'))
    verified_at = db.Column(UTCDateTime)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.CheckConstraint(
            "category IN ('language', 'it', 'practice', 'academic', 'award', 'other')",
            name='_usercert_category_ck'),
        db.CheckConstraint(
            "verify_status IN ('pending', 'verified', 'rejected')",
            name='_usercert_verify_ck'),
        db.Index('ix_usercert_user', 'user_id'),
        db.Index('ix_usercert_status', 'verify_status'),
    )

    owner = db.relationship('User', foreign_keys=[user_id], backref=db.backref('social_certificates', cascade='all, delete-orphan'))
    verifier = db.relationship('User', foreign_keys=[verified_by])


# ── v7.19 证书公开分享 / 学习心得 ────────────────────────────────

# 三源证书的类型标识与中文名：证书墙/证书广场/分享文案共用，与 learning_routes 的 kind 分发同源
CERT_KIND_LABELS = {'system': '系统结业', 'module': '跨模块', 'social': '社会第三方'}

# 心得三段结构的段名单一来源：前端分区标题、AI 提示词、社区帖正文都取这里，不再各写一套
INSIGHT_SECTION_LABELS = {
    'gains': '学习感悟与收获',
    'summary': '我的心得与总结',
    'reflection': '反思创造',
}
INSIGHT_PERIOD_LABELS = {
    'day': '按日', 'week': '按周', 'month': '按月', 'stage': '阶段', 'custom': '自定义',
}

# v7.26 学习成果双形态：心得（复盘）与论文（研究写作），同一张表按 kind 区分。
# 论文段位固定，与心得三段一样在 API 层做长度校验与白名单。
PAPER_SECTION_LABELS = {
    'abstract': '摘要',
    'keywords': '关键词',
    'intro': '引言',
    'method': '研究方法',
    'result': '结果与分析',
    'conclusion': '讨论与结论',
    'references': '参考文献',
}
INSIGHT_KIND_LABELS = {'insight': '学习心得', 'paper': '学术论文'}


class CertificateDisplay(db.Model):
    """证书展示态旁表（v7.19）：公开开关 / 浏览数 / 已分享的社区帖。

    刻意不动三张证书原表：系统结业与赛季证书是平台颁发的只读资产，社会证书已有自己的
    核验字段，再往上叠「怎么展示」会把证书本体和展示意图混在一起。按 (cert_kind, cert_id)
    唯一，一份证书最多一行，没设置过就没有行（读侧按缺省私有处理），对既有证书零侵入。"""
    __tablename__ = 'certificate_display'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    cert_kind = db.Column(db.String(10), nullable=False)     # system / module / social
    cert_id = db.Column(db.Integer, nullable=False)          # 对应证书表主键（不加 FK，三表共享一列）
    is_public = db.Column(db.Boolean, nullable=False, default=False)
    views = db.Column(db.Integer, nullable=False, default=0)
    share_post_id = db.Column(db.Integer)                    # 分享到社区中心生成的帖子 id
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint(
            "cert_kind IN ('system', 'module', 'social')", name='_cert_display_kind_ck'),
        db.UniqueConstraint('cert_kind', 'cert_id', name='uq_cert_display_kind_cert'),
        db.Index('ix_cert_display_user', 'user_id'),
        db.Index('ix_cert_display_public', 'is_public'),
    )

    user = db.relationship('User', backref=db.backref('certificate_displays', cascade='all, delete-orphan'))


class StudyInsight(db.Model):
    """学习心得：固定三段（感悟与收获 / 心得与总结 / 反思创造）+ 周期归档。

    与 StudyNote 的分工：笔记是随时记的知识碎片，心得是**回望一段周期**的复盘产出，故必须
    带周期字段且三段分开存——分开才能按段统计，也才能在卡片上并列三段。三段都允许留空
    （空段是常态），但至少要有一段有内容，该校验放 API 层而非 DB 层。"""
    __tablename__ = 'study_insight'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    # v7.26 成果形态：insight 心得（三段复盘）/ paper 论文（七段研究结构）
    kind = db.Column(db.String(20), nullable=False, default='insight', server_default='insight')
    gains = db.Column(db.Text, nullable=False, default='')        # 学习感悟与收获
    summary = db.Column(db.Text, nullable=False, default='')      # 我的心得与总结
    reflection = db.Column(db.Text, nullable=False, default='')   # 反思创造
    # 论文七段（摘要/关键词/引言/方法/结果/结论/参考文献），仅 kind='paper' 使用
    paper_json = db.Column(JSONType)
    period_type = db.Column(db.String(10), nullable=False, default='week')
    period_start = db.Column(UTCDateTime)
    period_end = db.Column(UTCDateTime)
    period_note = db.Column(db.String(80))                        # 阶段名/自定义说明
    tags = db.Column(JSONType)                                    # 标签字符串数组
    # v7.24 文档附件：Word/Excel/PPT/PDF/图片/视频/压缩包等，形态与资料附件一致
    # [{name, type, ext, stored_name, size, url?, uploaded_at}]
    attachment_json = db.Column(JSONType)
    plan_id = db.Column(db.Integer, db.ForeignKey('study_plan.id'))
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))
    source = db.Column(db.String(10), nullable=False, default='manual')  # manual 手写 / ai_draft AI 初稿改定
    is_public = db.Column(db.Boolean, nullable=False, default=False)
    views = db.Column(db.Integer, nullable=False, default=0)
    share_post_id = db.Column(db.Integer)                         # 分享到社区中心生成的帖子 id
    share_moment_id = db.Column(db.Integer)                       # v7.26 发布为微博动态生成的动态 id
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint(
            "period_type IN ('day', 'week', 'month', 'stage', 'custom')", name='_insight_period_ck'),
        db.CheckConstraint("source IN ('manual', 'ai_draft')", name='_insight_source_ck'),
        db.CheckConstraint("kind IN ('insight', 'paper')", name='_insight_kind_ck'),
        db.Index('ix_insight_user_updated', 'user_id', 'updated_at'),
        db.Index('ix_insight_public', 'is_public'),
        db.Index('ix_insight_user_kind', 'user_id', 'kind'),
    )

    user = db.relationship('User', backref=db.backref('study_insights', cascade='all, delete-orphan'))
    plan = db.relationship('StudyPlan')
    knowledge_point = db.relationship('KnowledgePoint')


class DailyTask(db.Model):
    """每日学习任务：用户自己创建或采纳 AI 学习建议生成，按天归属展示在今日学习页"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    day = db.Column(db.Date, nullable=False)
    title = db.Column(db.String(200), nullable=False)
    # manual=自建 ai=AI建议 peer_review=互评任务（v5.9）
    source = db.Column(db.String(20), nullable=False, default='manual')
    status = db.Column(db.String(10), nullable=False, default='pending')  # pending/done
    done_at = db.Column(UTCDateTime)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.CheckConstraint("source IN ('manual', 'ai', 'peer_review')",
                           name='_daily_source_ck'),
        db.CheckConstraint("status IN ('pending', 'done')", name='_daily_status_ck'),
        db.Index('ix_daily_task_user_day', 'user_id', 'day'),
    )

    user = db.relationship('User', backref=db.backref('daily_tasks', cascade='all, delete-orphan'))


# ── v4.4 学习体验升级：AI 会话持久化 / 专注计时 / 自由笔记 / 讲解卡 ────

class AiChatConversation(db.Model):
    """AI 学习助手会话：持久化多轮对话，支持历史回看与续聊"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(100), nullable=False, default='新的对话')
    context = db.Column(db.String(60))   # 创建时所在页面模块（learning/today/wrong...）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.Index('ix_ai_conv_user_updated', 'user_id', 'updated_at'),
    )

    user = db.relationship('User', backref=db.backref('ai_conversations', cascade='all, delete-orphan'))
    messages = db.relationship('AiChatMessage', backref='conversation',
                               cascade='all, delete-orphan', lazy=True)


class AiChatMessage(db.Model):
    """AI 学习助手消息：归属某条会话，按创建先后排列"""
    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('ai_chat_conversation.id'), nullable=False)
    role = db.Column(db.String(10), nullable=False)   # user / assistant
    content = db.Column(db.Text, nullable=False)
    degraded = db.Column(db.Boolean, nullable=False, default=False)  # AI 不可用时的降级回复标记
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.Index('ix_ai_msg_conv', 'conversation_id', 'id'),
    )


class FocusSession(db.Model):
    """专注计时会话：番茄钟/正计时登记线下与线上学习时长，结束后并入当日打卡"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    topic = db.Column(db.String(200))              # 专注主题（如「复习线性代数」）
    mode = db.Column(db.String(10), nullable=False, default='pomodoro')  # pomodoro 倒计时 / stopwatch 正计时
    planned_min = db.Column(db.Integer, nullable=False, default=25)      # 计划分钟数
    actual_sec = db.Column(db.Integer, nullable=False, default=0)       # 实际专注秒数（结束时写入）
    status = db.Column(db.String(10), nullable=False, default='running')  # running/dropped/finished
    started_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    ended_at = db.Column(UTCDateTime)

    __table_args__ = (
        db.CheckConstraint("mode IN ('pomodoro', 'stopwatch')", name='_focus_mode_ck'),
        db.CheckConstraint("status IN ('running', 'dropped', 'finished')", name='_focus_status_ck'),
        db.Index('ix_focus_user_started', 'user_id', 'started_at'),
    )

    user = db.relationship('User', backref=db.backref('focus_sessions', cascade='all, delete-orphan'))


class StudyNote(db.Model):
    """自由学习笔记：不绑定知识点的个人知识资产，支持分类/标签/置顶，可插入上传图片"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False, default='')
    category = db.Column(db.String(50))            # 分类（如 课堂/错题整理/灵感）
    tags = db.Column(JSONType)                     # 标签字符串数组
    pinned = db.Column(db.Boolean, nullable=False, default=False)
    source = db.Column(db.String(10), nullable=False, default='manual')  # manual 手写 / explain 讲解卡转存
    attachment_json = db.Column(JSONType)          # 附件（v4.6，迁移 0015）：[{filename, stored_name, size, uploaded_at}]
    # v7.27 公开与社区发布：公开后他人可读；发布到社区后回链帖子/动态 id
    is_public = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    share_post_id = db.Column(db.Integer)
    share_moment_id = db.Column(db.Integer)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint("source IN ('manual', 'explain')", name='_note_source_ck'),
        db.Index('ix_study_note_user_updated', 'user_id', 'updated_at'),
        db.Index('ix_study_note_public', 'is_public'),
    )

    user = db.relationship('User', backref=db.backref('study_notes', cascade='all, delete-orphan'))


class StudyNoteLink(db.Model):
    """笔记双链边表（v7.29 第三批，迁移 0057）。

    定位是「正文里 [[目标]] 的物化索引」，不是第二份真值：阅读视图与图谱仍以
    正文现算为准（否则改名/编辑就会让索引反过来决定用户看到什么）。边表只用来把
    两件事变成可 SQL 查询：待创建链接（target_title 在库里没有同名笔记）与反查
    「谁引用了我」，避开每开一次图就扫一千篇正文。

    刻意只存 target_title 不存 target_note_id：Obsidian 的 unresolved link 本来就
    是「先链后建」，存 id 会额外背上目标被删/改名后的悬空与陈旧问题。
    """
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    source_note_id = db.Column(db.Integer, db.ForeignKey('study_note.id', ondelete='CASCADE'),
                               nullable=False)
    target_title = db.Column(db.String(200), nullable=False)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('source_note_id', 'target_title', name='uq_note_link_source_target'),
        db.Index('ix_note_link_user_target', 'user_id', 'target_title'),
        db.Index('ix_note_link_source', 'source_note_id'),
    )

    # 两条外键都显式声明 relationship 并带 cascade：历史上 Notebook.user_id 只写 FK
    # 不写 relationship，同事务删 user 时 PG 直接 ForeignKeyViolation（v7.4 踩过）
    user = db.relationship('User', backref=db.backref('study_note_links', cascade='all, delete-orphan'))
    note = db.relationship('StudyNote', backref=db.backref('out_links', cascade='all, delete-orphan'))


class ExplainCard(db.Model):
    """知识点讲解卡：输入任意主题一键 AI 讲解，持久化可回看，可转存为笔记"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    topic = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False, default='')
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))  # 命中库内知识点时回填
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.Index('ix_explain_card_user_created', 'user_id', 'created_at'),
    )

    user = db.relationship('User', backref=db.backref('explain_cards', cascade='all, delete-orphan'))
    knowledge_point = db.relationship('KnowledgePoint')


# ── v4.5 学习社区升级：个人资料库 / 公开广场 / 关注体系 / AI 治理 ────

class StudyFolder(db.Model):
    """个人资料库文件夹：树形组织自己的学习资料，parent_id 为空即根目录"""
    __tablename__ = 'study_folder'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    name = db.Column(db.String(50), nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey('study_folder.id'))
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.Index('ix_folder_user', 'user_id'),
    )

    user = db.relationship('User', backref=db.backref('study_folders', cascade='all, delete-orphan'))


class StudyMaterial(db.Model):
    """个人学习资料：AI 生成的多形态资料或手写沉淀，可公开到广场供他人收藏学习"""
    __tablename__ = 'study_material'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    folder_id = db.Column(db.Integer, db.ForeignKey('study_folder.id'))
    kind = db.Column(db.String(20), nullable=False, default='manual')
    # video_script 视频脚本包 / mindmap 讲义+思维导图 / lecture 结构化讲义 / summary 高浓度摘要 / quiz 练习题集 /
    # lesson_plan 教案（v7.14）/ manual 手写
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False, default='')   # Markdown（mindmap 含 mermaid 代码块）
    subject = db.Column(db.String(50))
    difficulty = db.Column(db.String(20))                       # entry/normal/exam 与题库难度语义对齐
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))  # 命中库内知识点时回填
    # v7.9 批量讲义：来源学习计划/任务的可空关联。只靠 knowledge_point_id 反查会
    # 漏掉 practice/custom 型任务（它们没有 KP），且跨计划同 KP 会串，故显式建列。
    plan_id = db.Column(db.Integer, db.ForeignKey('study_plan.id'))
    task_id = db.Column(db.Integer, db.ForeignKey('study_plan_task.id'))
    source = db.Column(db.String(10), nullable=False, default='manual')  # manual 手写 / ai 生成
    # v7.18 资料附件：用户自行添加的文档/表格/PPT/PDF/链接/视频/图片/思维导图文件。
    # 结构 [{name,type,ext,stored_name|url,size,uploaded_at}]，与 StudyNote.attachment_json
    # 同构。用 JSON 列而不建新表：附件只是资料的附属展示物，没有独立查询/权限/统计
    # 需求，建表要多背一套镜像对账与级联清理。
    attachment_json = db.Column(JSONType)
    is_public = db.Column(db.Boolean, nullable=False, default=False)
    # v7.66 主文件标记：同一知识点/文件夹一组资料里，被指定为「主文件」的那份排首要
    # 位置（一般是完整讲义），习题/其它文档随其后成组展示。默认按形态判定（lecture
    # 视为潜在主文件），此列供用户手动覆盖；互斥在写端点里保证，不建库级约束。
    is_primary = db.Column(db.Boolean, nullable=False, default=False)
    views = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(db.String(10), nullable=False, default='active')  # active/removed（举报下架）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint("kind IN ('video_script', 'mindmap', 'lecture', 'summary', 'quiz', "
                           "'lesson_plan', 'manual')",
                           name='_material_kind_ck'),
        db.CheckConstraint("source IN ('manual', 'ai')", name='_material_source_ck'),
        db.CheckConstraint("status IN ('active', 'removed')", name='_material_status_ck'),
        db.Index('ix_material_user_updated', 'user_id', 'updated_at'),
        db.Index('ix_material_public', 'is_public', 'status'),
        db.Index('ix_material_plan', 'plan_id'),
    )

    user = db.relationship('User', backref=db.backref('study_materials', cascade='all, delete-orphan'))
    folder = db.relationship('StudyFolder', backref='materials')
    knowledge_point = db.relationship('KnowledgePoint')


class MaterialGenJob(db.Model):
    """批量讲义生成队列行（v7.9）：一条学习计划任务对应一行，后台线程逐份消费。

    为什么不复用 StudyMaterial 的状态列做队列：资料行只在内容生成成功后才建，
    否则半成品会直接污染资料库/公开广场/收藏与举报链路（那些查询都没想过要过滤
    “生成中”）。队列与成品分两张表，失败原因、重试次数也有地方存。

    状态机以 DB 列为唯一事实源（对齐 oj/queue.py，不引外部 MQ）：
    pending→running→done/failed；抢占靠条件 UPDATE，重复投递/多 worker 不双生成。
    """
    __tablename__ = 'material_gen_job'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    batch_id = db.Column(db.String(32), nullable=False)      # 同一次批量受理共用，进整批完成判定
    plan_id = db.Column(db.Integer, db.ForeignKey('study_plan.id'), nullable=False)
    task_id = db.Column(db.Integer, db.ForeignKey('study_plan_task.id'), nullable=False)
    kind = db.Column(db.String(20), nullable=False, default='mindmap')
    title = db.Column(db.String(200), nullable=False)        # 成品资料标题（取任务标题）
    prompt = db.Column(db.String(500), nullable=False)       # 喂 AI 的知识点主题
    subject = db.Column(db.String(50))
    difficulty = db.Column(db.String(20))
    knowledge_point_id = db.Column(db.Integer, db.ForeignKey('knowledge_point.id'))
    status = db.Column(db.String(12), nullable=False, default='pending')  # pending/running/done/failed
    attempts = db.Column(db.Integer, nullable=False, default=0)
    material_id = db.Column(db.Integer, db.ForeignKey('study_material.id'))
    error = db.Column(db.String(200))
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint("status IN ('pending', 'running', 'done', 'failed')",
                           name='_material_job_status_ck'),
        db.Index('ix_material_job_status', 'status'),
        db.Index('ix_material_job_batch', 'batch_id'),
        db.Index('ix_material_job_user_created', 'user_id', 'created_at'),
    )

    user = db.relationship('User')
    plan = db.relationship('StudyPlan')
    task = db.relationship('StudyPlanTask')
    material = db.relationship('StudyMaterial')


class MaterialFavorite(db.Model):
    """资料收藏：一人一份，收藏出现在我的收藏列表"""
    __tablename__ = 'material_favorite'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    material_id = db.Column(db.Integer, db.ForeignKey('study_material.id'), nullable=False)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'material_id', name='_user_material_fav_uc'),
    )

    user = db.relationship('User', backref=db.backref('material_favorites', cascade='all, delete-orphan'))
    material = db.relationship('StudyMaterial', backref='favorites')


class MaterialReport(db.Model):
    """资料举报：任何用户可举报公开资料，教师核实后下架或驳回"""
    __tablename__ = 'material_report'
    id = db.Column(db.Integer, primary_key=True)
    material_id = db.Column(db.Integer, db.ForeignKey('study_material.id'), nullable=False)
    reporter_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    reason = db.Column(db.String(200), nullable=False, default='')
    status = db.Column(db.String(10), nullable=False, default='pending')  # pending/removed/rejected
    handler_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    note = db.Column(db.String(200))
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    handled_at = db.Column(UTCDateTime)

    __table_args__ = (
        db.CheckConstraint("status IN ('pending', 'removed', 'rejected')", name='_report_status_ck'),
        db.Index('ix_report_status', 'status', 'created_at'),
    )

    material = db.relationship('StudyMaterial', backref='reports')
    reporter = db.relationship('User', foreign_keys=[reporter_id], backref=db.backref('material_reports', cascade='all, delete-orphan'))
    handler = db.relationship('User', foreign_keys=[handler_id])


class UserFollow(db.Model):
    """关注关系：A 关注 B 一行记录，双向互关即好友"""
    __tablename__ = 'user_follow'
    id = db.Column(db.Integer, primary_key=True)
    follower_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    followee_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('follower_id', 'followee_id', name='_user_follow_uc'),
        db.CheckConstraint('follower_id != followee_id', name='_follow_not_self_ck'),
        db.Index('ix_follow_followee', 'followee_id'),
    )

    follower = db.relationship('User', foreign_keys=[follower_id], backref=db.backref('followings', cascade='all, delete-orphan'))
    followee = db.relationship('User', foreign_keys=[followee_id], backref=db.backref('followers', cascade='all, delete-orphan'))


class AiUsageLog(db.Model):
    """AI 调用日志：每次生成类调用记一笔，耗时/结果状态供治理页统计成本"""
    __tablename__ = 'ai_usage_log'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    action = db.Column(db.String(40), nullable=False)   # chat/question/explain/material/analyze/grade...
    status = db.Column(db.String(10), nullable=False, default='success')  # success/degraded/fail
    cost_ms = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.CheckConstraint("status IN ('success', 'degraded', 'fail')", name='_ai_log_status_ck'),
        db.Index('ix_ai_log_user_created', 'user_id', 'created_at'),
    )

    user = db.relationship('User', backref=db.backref('ai_usage_logs', cascade='all, delete-orphan'))


class AiQuota(db.Model):
    """AI 每日生成配额：默认 30 次/天，教师可按用户调整；跨天惰性重置"""
    __tablename__ = 'ai_quota'
    # ondelete='CASCADE' 让 DB 层删 User 时连带删 quota；cascade 让 ORM 层同步（#34）
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    daily_limit = db.Column(db.Integer, nullable=False, default=30)
    used_today = db.Column(db.Integer, nullable=False, default=0)
    reset_date = db.Column(db.Date, nullable=False)

    user = db.relationship('User', backref=db.backref('ai_quotas', cascade='all, delete-orphan', uselist=False))


class AiAskRecord(db.Model):
    """AI 答疑留痕（v7.20）：存「问了什么 + 答了什么」，同一疑问短期内重问直接复用上次的解析。

    为何单开一张表而不往 `ai_usage_log` 加正文字段：那张表是治理统计表，每次调用（含
    fail/degraded）都写一行，成本页要整表扫；把 Text 正文塞进去会让统计查询拖着大字段跑。
    留痕与统计是两种读路径，分家才对。

    为何要复用而不只是存：答疑一次要烧一次额度与十几秒外呼。命中判定用「用户 + 题 +
    疑问 + 作答」四元组指纹，换一道题、换一个问法、改一次作答都会重新生成，不会把旧
    解析硬套到新问题上。

    `question_content` 存题面快照而不是只靠外键：删题路由只守了 ExamQuestion，一道被错题本
    引用过的题随时可能被删；FK 因此取 SET NULL（不阻塞删题），题面快照保证删完仍看得懂当时在问什么。"""
    __tablename__ = 'ai_ask_record'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey('question.id', ondelete='SET NULL'))
    question_content = db.Column(db.Text)          # 题面快照（题目被删后仍可读懂）
    doubt = db.Column(db.Text)                     # 学生的疑问原文
    student_answer = db.Column(db.Text)
    analysis = db.Column(db.Text, nullable=False)
    source = db.Column(db.String(10), nullable=False, default='ai')   # ai 真生成 / rule 降级
    fingerprint = db.Column(db.String(40), nullable=False)            # 四元组 sha1，命中复用用
    hit_count = db.Column(db.Integer, nullable=False, default=1)      # 被复用次数（含首次）
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    last_hit_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.CheckConstraint("source IN ('ai', 'rule')", name='_ai_ask_source_ck'),
        db.Index('ix_ai_ask_user_fp', 'user_id', 'fingerprint'),
        db.Index('ix_ai_ask_created', 'created_at'),
    )

    user = db.relationship('User', backref=db.backref('ai_ask_records', cascade='all, delete-orphan'))
    question = db.relationship('Question')


# ──────────────────────────────────────────────────────────────
# v5.29 社区中心 · Phase 1 论坛 MVP
# ──────────────────────────────────────────────────────────────

class CommunityCategoryEnum:
    """社区帖子分类：String(20) 承载、无 DB CHECK，与项目现有枚举模式一致。"""
    DISCUSSION = 'discussion'     # 错题讨论
    SOLUTION = 'solution'         # 解法分享
    HELP = 'help'                 # 求助答疑
    EXPERIENCE = 'experience'     # 经验交流
    RESOURCE = 'resource'         # 资源下载
    OTHER = 'other'               # 其他

    ALL = (DISCUSSION, SOLUTION, HELP, EXPERIENCE, RESOURCE, OTHER)

    LABELS = {
        DISCUSSION: '错题讨论',
        SOLUTION:   '解法分享',
        HELP:       '求助答疑',
        EXPERIENCE: '经验交流',
        RESOURCE:   '资源下载',
        OTHER:      '其他',
    }

    @classmethod
    def label(cls, value: str) -> str:
        return cls.LABELS.get(value, value)


class CommunityLinkTypeEnum:
    """帖子关联对象类型：题目 / 作业 / 考试，可空表示不关联。"""
    QUESTION = 'question'
    HOMEWORK = 'homework'
    EXAM = 'exam'
    ALL = (QUESTION, HOMEWORK, EXAM)


class CommunityPost(db.Model):
    """社区帖子（Phase 1 论坛 MVP）。

    与五大板块轻联动：linked_type + linked_id 可关联题目/作业/考试，
    关联有效性不在 DB 层约束（避免跨表外键复杂度），由 API 层校验。
    is_anonymous=True 时 author_id 仍存真实值，序列化时按需脱敏。"""
    __tablename__ = 'community_post'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False, index=True)
    content = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(20), nullable=False, default='other', index=True)

    author_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)

    # 轻联动：帖子可关联题目 / 作业 / 考试（可空）
    linked_type = db.Column(db.String(20), nullable=True)      # question / homework / exam
    linked_id = db.Column(db.Integer, nullable=True)

    # 匿名：帖子本身可选匿名，author_id 仍存真实值，展示层脱敏
    is_anonymous = db.Column(db.Boolean, nullable=False, default=False)
    anon_index = db.Column(db.Integer, nullable=True)         # 同一匿名用户序号（匿名#N 的 N）

    # 软删除 + 计数
    deleted = db.Column(db.Boolean, nullable=False, default=False)
    like_count = db.Column(db.Integer, nullable=False, default=0)
    comment_count = db.Column(db.Integer, nullable=False, default=0)
    favorite_count = db.Column(db.Integer, nullable=False, default=0)

    # 第一批扩充：已解决标记 + 举报折叠
    is_resolved = db.Column(db.Boolean, nullable=False, default=False)
    resolved_at = db.Column(UTCDateTime, nullable=True)
    resolved_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    hidden = db.Column(db.Boolean, nullable=False, default=False)
    report_count = db.Column(db.Integer, nullable=False, default=0)

    # 第二批扩充：采纳答案 + 标签（tag 以逗号分隔存储，避免额外关联表）
    # accepted_comment_id 不用外键：comment 已反向引用 post，加 FK 会形成循环依赖
    accepted_comment_id = db.Column(db.Integer, nullable=True)
    tags = db.Column(db.String(200), nullable=True)

    # 第三批扩充：班级圈子（按课程聚合，可空）+ 悬赏积分
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'), nullable=True, index=True)
    bounty_points = db.Column(db.Integer, nullable=False, default=0)
    bounty_rewarded = db.Column(db.Boolean, nullable=False, default=False)

    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow, index=True)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.Index('ix_community_post_author_created', 'author_id', 'created_at'),
        db.Index('ix_community_post_category_created', 'category', 'created_at'),
        db.Index('ix_community_post_linked', 'linked_type', 'linked_id'),
    )

    # resolved_by 也指向 user.id，author 关系必须显式指定外键
    author = db.relationship('User', foreign_keys=[author_id], backref=db.backref('community_posts', cascade='all, delete-orphan'))
    course = db.relationship('Course')
    comments = db.relationship('CommunityComment', backref='post', lazy=True,
                               cascade='all, delete-orphan',
                               order_by='CommunityComment.created_at')

    def to_dict(self, viewer=None):
        """序列化帖子。viewer=当前登录用户（用于匿名脱敏权限判断）。"""
        is_author = viewer is not None and viewer.id == self.author_id
        is_teacher_role = viewer is not None and viewer.role == 'teacher'

        display_username = None
        display_anon = None
        if self.is_anonymous:
            display_anon = f'匿名#{self.anon_index or "?"}'
            if is_teacher_role:
                # 教师可看真实身份（额外字段，仅前端有权限时渲染）
                display_username = self.author.username
        else:
            display_username = self.author.username if self.author else '未知用户'

        # 举报折叠：仅作者本人 / 帖子作者 / 教师可看被折叠内容
        can_view_content = (not self.hidden) or is_author or is_teacher_role
        content = self.content if can_view_content else '该内容因多次举报已被折叠'

        return {
            'id': self.id,
            'title': self.title,
            'content': content,
            'category': self.category,
            'category_label': CommunityCategoryEnum.label(self.category),
            'author_id': self.author_id,
            'display_username': display_username,
            'display_anon': display_anon,
            'is_anonymous': self.is_anonymous,
            'is_author': is_author,
            'linked_type': self.linked_type,
            'linked_id': self.linked_id,
            'deleted': self.deleted,
            'hidden': self.hidden,
            'can_view_content': can_view_content,
            'is_resolved': self.is_resolved,
            'resolved_at': self.resolved_at.isoformat() if self.resolved_at else None,
            'resolved_by': self.resolved_by,
            'accepted_comment_id': self.accepted_comment_id,
            'tags': [t for t in (self.tags or '').split(',') if t],
            'course_id': self.course_id,
            'course_name': self.course.name if self.course else None,
            'bounty_points': self.bounty_points or 0,
            'bounty_rewarded': bool(self.bounty_rewarded),
            'report_count': self.report_count,
            'like_count': self.like_count,
            'comment_count': self.comment_count,
            'favorite_count': self.favorite_count,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class CommunityComment(db.Model):
    """社区评论：属于某条帖子，支持自身点赞 + 匿名。"""
    __tablename__ = 'community_comment'

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('community_post.id'), nullable=False, index=True)
    author_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    content = db.Column(db.Text, nullable=False)

    # 楼中楼：parent_id 指向同帖的另一条评论（NULL 表示直接评论帖子）
    parent_id = db.Column(db.Integer, db.ForeignKey('community_comment.id'), nullable=True, index=True)

    is_anonymous = db.Column(db.Boolean, nullable=False, default=False)
    anon_index = db.Column(db.Integer, nullable=True)

    deleted = db.Column(db.Boolean, nullable=False, default=False)
    like_count = db.Column(db.Integer, nullable=False, default=0)

    # 第一批扩充：举报折叠
    hidden = db.Column(db.Boolean, nullable=False, default=False)
    report_count = db.Column(db.Integer, nullable=False, default=0)

    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow, index=True)

    author = db.relationship('User', backref=db.backref('community_comments', cascade='all, delete-orphan'))
    parent = db.relationship('CommunityComment', remote_side=[id], backref='replies')

    def to_dict(self, viewer=None):
        is_author = viewer is not None and viewer.id == self.author_id
        is_post_author = False
        if viewer and self.post and self.post.author_id == viewer.id:
            is_post_author = True
        is_teacher_role = viewer is not None and viewer.role == 'teacher'

        display_username = None
        display_anon = None
        if self.is_anonymous:
            display_anon = f'匿名#{self.anon_index or "?"}'
            if is_teacher_role:
                display_username = self.author.username
        else:
            display_username = self.author.username if self.author else '未知用户'

        can_view_content = (not self.hidden) or is_author or is_post_author or is_teacher_role
        content = self.content if can_view_content else '该评论因多次举报已被折叠'

        return {
            'id': self.id,
            'post_id': self.post_id,
            'parent_id': self.parent_id,
            'author_id': self.author_id,
            'display_username': display_username,
            'display_anon': display_anon,
            'is_anonymous': self.is_anonymous,
            'content': content,
            'deleted': self.deleted,
            'hidden': self.hidden,
            'can_view_content': can_view_content,
            'is_accepted': bool(self.post and self.post.accepted_comment_id == self.id),
            'report_count': self.report_count,
            'like_count': self.like_count,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


# ──────────────────────────────────────────────────────────────
# v5.31 社区中心 · 第二批扩充：投票帖
# ──────────────────────────────────────────────────────────────

class CommunityPollOption(db.Model):
    """投票选项：一条帖子 2–6 个选项，计数由 community_poll_vote 聚合。"""
    __tablename__ = 'community_poll_option'

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('community_post.id'), nullable=False, index=True)
    text = db.Column(db.String(100), nullable=False)
    order_index = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    post = db.relationship('CommunityPost', backref='poll_options')


class CommunityPollVote(db.Model):
    """投票记录：一个用户对一条帖子只能投一票，可改投（更新 option_id）。"""
    __tablename__ = 'community_poll_vote'

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('community_post.id'), nullable=False, index=True)
    option_id = db.Column(db.Integer, db.ForeignKey('community_poll_option.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('post_id', 'user_id', name='_community_poll_vote_uc'),
    )

    option = db.relationship('CommunityPollOption', backref='votes')
    user = db.relationship('User', backref=db.backref('community_poll_votes', cascade='all, delete-orphan'))


# ──────────────────────────────────────────────────────────────
# v5.32 社区中心 · 第三批扩充：积分等级
# ──────────────────────────────────────────────────────────────

class CommunityUserStat(db.Model):
    """社区积分账户：每个用户一条，等级由积分阈值实时推导（不落库避免漂移）。"""
    __tablename__ = 'community_user_stat'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, unique=True, index=True)
    points = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    user = db.relationship('User', backref=db.backref('community_stat', cascade='all, delete-orphan'))


class CommunityPointLog(db.Model):
    """社区积分流水：发帖/评论/被采纳/获赞/悬赏收支，用于审计与个人页展示。"""
    __tablename__ = 'community_point_log'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    delta = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(30), nullable=False)   # post/comment/accept/like/bounty_hold/bounty_reward/bounty_refund
    related_type = db.Column(db.String(20), nullable=True)
    related_id = db.Column(db.Integer, nullable=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow, index=True)

    user = db.relationship('User')


class CommunityLike(db.Model):
    """点赞记录：帖子 or 评论，联合唯一约束防重复点赞。

    删除时直接 DELETE（不用软删除，点赞行为本身无历史价值）。"""
    __tablename__ = 'community_like'

    id = db.Column(db.Integer, primary_key=True)
    target_type = db.Column(db.String(10), nullable=False, index=True)   # 'post' / 'comment'
    target_id = db.Column(db.Integer, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('target_type', 'target_id', 'user_id', name='_community_like_uc'),
        db.Index('ix_community_like_user', 'user_id'),
    )

    user = db.relationship('User', backref=db.backref('community_likes', cascade='all, delete-orphan'))


class CommunityFavorite(db.Model):
    """帖子收藏：一个用户对一条帖子最多收藏一次。"""
    __tablename__ = 'community_favorite'

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('community_post.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow, index=True)

    __table_args__ = (
        db.UniqueConstraint('post_id', 'user_id', name='_community_favorite_uc'),
    )

    post = db.relationship('CommunityPost', backref='favorites')
    user = db.relationship('User', backref=db.backref('community_favorites', cascade='all, delete-orphan'))


class CommunityNotification(db.Model):
    """社区通知：评论 / 回复 / @提及 / 采纳 / 内容折叠等事件的消息中心。"""
    __tablename__ = 'community_notification'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    type = db.Column(db.String(20), nullable=False, index=True)
    post_id = db.Column(db.Integer, db.ForeignKey('community_post.id'), nullable=True, index=True)
    comment_id = db.Column(db.Integer, db.ForeignKey('community_comment.id'), nullable=True)
    # v7.25 微博化：动态与其评论的通知落点（与 post_id/comment_id 互斥使用）
    moment_id = db.Column(db.Integer, db.ForeignKey('community_moment.id'), nullable=True, index=True)
    moment_comment_id = db.Column(db.Integer, db.ForeignKey('community_moment_comment.id'), nullable=True)
    content = db.Column(db.String(200), nullable=True)
    is_read = db.Column(db.Boolean, nullable=False, default=False, index=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow, index=True)

    __table_args__ = (
        db.Index('ix_community_notification_user_read', 'user_id', 'is_read', 'created_at'),
    )

    actor = db.relationship('User', foreign_keys=[actor_id], backref='community_notifications_sent')
    recipient = db.relationship('User', foreign_keys=[user_id], backref=db.backref('community_notifications', cascade='all, delete-orphan'))
    post = db.relationship('CommunityPost', backref='notifications')
    moment = db.relationship('CommunityMoment', backref='notifications')

    TYPE_LABELS = {
        'comment': '评论了你的帖子',
        'reply': '回复了你的评论',
        'mention': '在社区中提到了你',
        'resolve': '将你的帖子标记为已解决',
        'accept': '采纳了你的回答',
        'hidden': '你的内容因举报被折叠',
        'report': '举报已处理',
        'moment_comment': '评论了你的动态',
        'moment_reply': '回复了你的评论',
        'repost': '转发了你的动态',
        'quote': '引用了你的动态',
    }

    def to_dict(self):
        return {
            'id': self.id,
            'type': self.type,
            'type_label': self.TYPE_LABELS.get(self.type, self.type),
            'actor_id': self.actor_id,
            'actor_name': self.actor.username if self.actor else '系统',
            'post_id': self.post_id,
            'post_title': self.post.title if self.post else None,
            'comment_id': self.comment_id,
            'moment_id': self.moment_id,
            'moment_comment_id': self.moment_comment_id,
            'moment_preview': (self.moment.content or '')[:80] if self.moment else None,
            'content': self.content,
            'is_read': self.is_read,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class CommunityReport(db.Model):
    """举报记录：帖子 / 评论均适用，教师审核后置 handled/dismissed。"""
    __tablename__ = 'community_report'

    id = db.Column(db.Integer, primary_key=True)
    target_type = db.Column(db.String(10), nullable=False, index=True)   # 'post' / 'comment'
    target_id = db.Column(db.Integer, nullable=False, index=True)
    reporter_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    reason = db.Column(db.String(200), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='pending', index=True)
    handled_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    handled_at = db.Column(UTCDateTime, nullable=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow, index=True)

    __table_args__ = (
        db.UniqueConstraint('target_type', 'target_id', 'reporter_id', name='_community_report_uc'),
        db.Index('ix_community_report_status_created', 'status', 'created_at'),
    )

    reporter = db.relationship('User', foreign_keys=[reporter_id], backref=db.backref('community_reports', cascade='all, delete-orphan'))
    handler = db.relationship('User', foreign_keys=[handled_by])

    def to_dict(self):
        return {
            'id': self.id,
            'target_type': self.target_type,
            'target_id': self.target_id,
            'reporter_id': self.reporter_id,
            'reporter_name': self.reporter.username if self.reporter else '未知用户',
            'reason': self.reason,
            'status': self.status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


# ──────────────────────────────────────────────────────────────
# v7.25 社区中心 · 微博化：动态（moment）
# 与 CommunityPost（论坛长帖）并行，语义不互相侵入：
# 动态 = 一句话/短文 + 转发引用 + 话题 + 关注流；论坛帖 = 分类/悬赏/已解决/投票。
# ──────────────────────────────────────────────────────────────

class CommunityMomentVisibilityEnum:
    """动态可见范围：公开 / 仅关注者 / 仅自己。"""
    PUBLIC = 'public'
    FOLLOWERS = 'followers'
    PRIVATE = 'private'
    ALL = (PUBLIC, FOLLOWERS, PRIVATE)

    LABELS = {
        PUBLIC: '公开',
        FOLLOWERS: '仅关注者',
        PRIVATE: '仅自己',
    }

    @classmethod
    def label(cls, value):
        return cls.LABELS.get(value, value)


class CommunityRepostTypeEnum:
    """转发形态：repost=纯转发（只带快照）/ quote=引用转发（可加评论）。"""
    REPOST = 'repost'
    QUOTE = 'quote'
    ALL = (REPOST, QUOTE)


class CommunityMoment(db.Model):
    """社区动态（微博形态）。

    - 短动态正文落 content（≤500），长文落 long_body（is_long=True）；
    - 转发/引用用 repost_of_id 指向原动态，并冗余 repost_snapshot 只读快照，
      原动态删除后仍可展示，避免递归 join；
    - 匿名动态 author_id 存真实值，序列化时脱敏；他人主页不展示匿名动态。"""
    __tablename__ = 'community_moment'

    id = db.Column(db.Integer, primary_key=True)
    author_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)

    content = db.Column(db.String(500), nullable=False, default='')
    long_body = db.Column(db.Text, nullable=True)
    is_long = db.Column(db.Boolean, nullable=False, default=False)
    visibility = db.Column(db.String(12), nullable=False, default='public')

    is_anonymous = db.Column(db.Boolean, nullable=False, default=False)
    anon_index = db.Column(db.Integer, nullable=True)

    # 转发：repost_of_id 指向被转发动态；repost_type 与 repost_of_id 必须同时有/同时无
    repost_of_id = db.Column(db.Integer, db.ForeignKey('community_moment.id'), nullable=True)
    repost_type = db.Column(db.String(10), nullable=True)
    repost_snapshot = db.Column(JSONType, nullable=True)

    deleted = db.Column(db.Boolean, nullable=False, default=False)
    hidden = db.Column(db.Boolean, nullable=False, default=False)
    report_count = db.Column(db.Integer, nullable=False, default=0)

    like_count = db.Column(db.Integer, nullable=False, default=0)
    comment_count = db.Column(db.Integer, nullable=False, default=0)
    favorite_count = db.Column(db.Integer, nullable=False, default=0)
    repost_count = db.Column(db.Integer, nullable=False, default=0)

    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow, index=True)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint(
            "visibility IN ('public', 'followers', 'private')",
            name='_community_moment_vis_ck',
        ),
        db.CheckConstraint(
            "repost_type IS NULL OR repost_type IN ('repost', 'quote')",
            name='_community_moment_repost_type_ck',
        ),
        db.CheckConstraint(
            "(repost_type IS NULL AND repost_of_id IS NULL) OR (repost_type IS NOT NULL AND repost_of_id IS NOT NULL)",
            name='_community_moment_repost_pair_ck',
        ),
        db.Index('ix_community_moment_author_created', 'author_id', 'created_at'),
        db.Index('ix_community_moment_created', 'created_at'),
        db.Index('ix_community_moment_repost_of', 'repost_of_id'),
    )

    author = db.relationship(
        'User', foreign_keys=[author_id],
        backref=db.backref('community_moments', cascade='all, delete-orphan'),
    )
    repost_of = db.relationship(
        'CommunityMoment', remote_side=[id], foreign_keys=[repost_of_id],
        backref=db.backref('reposts', lazy='dynamic'),
    )
    comments = db.relationship(
        'CommunityMomentComment', backref='moment', lazy=True,
        cascade='all, delete-orphan', order_by='CommunityMomentComment.created_at',
    )
    favorites = db.relationship(
        'CommunityMomentFavorite', backref='moment', lazy=True,
        cascade='all, delete-orphan',
    )
    topic_links = db.relationship(
        'CommunityMomentTopic', backref='moment', lazy=True,
        cascade='all, delete-orphan',
    )

    def to_dict(self, viewer=None):
        """序列化动态（viewer 用于匿名/折叠权限判断）。"""
        is_author = viewer is not None and viewer.id == self.author_id
        is_teacher_role = viewer is not None and viewer.role == 'teacher'

        display_username = None
        display_anon = None
        if self.is_anonymous:
            display_anon = f'匿名#{self.anon_index or "?"}'
            if is_teacher_role:
                display_username = self.author.username
        else:
            display_username = self.author.username if self.author else '未知用户'

        can_view_content = (not self.hidden) or is_author or is_teacher_role
        content = self.content if can_view_content else '该内容因多次举报已被折叠'
        long_body = self.long_body if can_view_content else None

        return {
            'id': self.id,
            'author_id': self.author_id,
            'display_username': display_username,
            'display_anon': display_anon,
            'is_anonymous': self.is_anonymous,
            'is_author': is_author,
            'content': content,
            'long_body': long_body,
            'is_long': bool(self.is_long),
            'visibility': self.visibility,
            'visibility_label': CommunityMomentVisibilityEnum.label(self.visibility),
            'deleted': self.deleted,
            'hidden': self.hidden,
            'can_view_content': can_view_content,
            'report_count': self.report_count,
            'repost_of_id': self.repost_of_id,
            'repost_type': self.repost_type,
            'repost_snapshot': self.repost_snapshot,
            'like_count': self.like_count,
            'comment_count': self.comment_count,
            'favorite_count': self.favorite_count,
            'repost_count': self.repost_count,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class CommunityMomentComment(db.Model):
    """动态评论：支持楼中楼与匿名，软删保留层级。"""
    __tablename__ = 'community_moment_comment'

    id = db.Column(db.Integer, primary_key=True)
    moment_id = db.Column(db.Integer, db.ForeignKey('community_moment.id'), nullable=False, index=True)
    author_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    content = db.Column(db.Text, nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey('community_moment_comment.id'), nullable=True, index=True)

    is_anonymous = db.Column(db.Boolean, nullable=False, default=False)
    anon_index = db.Column(db.Integer, nullable=True)

    deleted = db.Column(db.Boolean, nullable=False, default=False)
    hidden = db.Column(db.Boolean, nullable=False, default=False)
    report_count = db.Column(db.Integer, nullable=False, default=0)
    like_count = db.Column(db.Integer, nullable=False, default=0)

    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow, index=True)

    __table_args__ = (
        db.Index('ix_community_moment_comment_moment_created', 'moment_id', 'created_at'),
    )

    author = db.relationship(
        'User', backref=db.backref('community_moment_comments', cascade='all, delete-orphan'),
    )
    parent = db.relationship('CommunityMomentComment', remote_side=[id], backref='replies')

    def to_dict(self, viewer=None):
        is_author = viewer is not None and viewer.id == self.author_id
        is_moment_author = bool(viewer and self.moment and self.moment.author_id == viewer.id)
        is_teacher_role = viewer is not None and viewer.role == 'teacher'

        display_username = None
        display_anon = None
        if self.is_anonymous:
            display_anon = f'匿名#{self.anon_index or "?"}'
            if is_teacher_role:
                display_username = self.author.username
        else:
            display_username = self.author.username if self.author else '未知用户'

        can_view_content = (not self.hidden) or is_author or is_moment_author or is_teacher_role
        content = self.content if can_view_content else '该评论因多次举报已被折叠'

        return {
            'id': self.id,
            'moment_id': self.moment_id,
            'parent_id': self.parent_id,
            'author_id': self.author_id,
            'display_username': display_username,
            'display_anon': display_anon,
            'is_anonymous': self.is_anonymous,
            'content': content,
            'deleted': self.deleted,
            'hidden': self.hidden,
            'can_view_content': can_view_content,
            'report_count': self.report_count,
            'like_count': self.like_count,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class CommunityTopic(db.Model):
    """动态话题（#话题#）：同名复用，热度由 moment_count 维护。"""
    __tablename__ = 'community_topic'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(30), nullable=False, unique=True)
    is_official = db.Column(db.Boolean, nullable=False, default=False)
    is_hidden = db.Column(db.Boolean, nullable=False, default=False)
    moment_count = db.Column(db.Integer, nullable=False, default=0)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.Index('ix_community_topic_moment_count', 'moment_count'),
    )

    creator = db.relationship('User')

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'is_official': bool(self.is_official),
            'is_hidden': bool(self.is_hidden),
            'moment_count': self.moment_count,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class CommunityMomentTopic(db.Model):
    """动态 ↔ 话题 关联（一条动态最多 4 个话题，由 API 层校验）。"""
    __tablename__ = 'community_moment_topic'

    id = db.Column(db.Integer, primary_key=True)
    moment_id = db.Column(db.Integer, db.ForeignKey('community_moment.id'), nullable=False, index=True)
    topic_id = db.Column(db.Integer, db.ForeignKey('community_topic.id'), nullable=False, index=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('moment_id', 'topic_id', name='_community_moment_topic_uc'),
        db.Index('ix_community_moment_topic_topic_moment', 'topic_id', 'moment_id'),
    )

    topic = db.relationship('CommunityTopic', backref=db.backref('moment_links', cascade='all, delete-orphan'))


class CommunityMomentFavorite(db.Model):
    """动态收藏：CommunityFavorite 的 post_id 是强外键，动态侧只能独立建表。"""
    __tablename__ = 'community_moment_favorite'

    id = db.Column(db.Integer, primary_key=True)
    moment_id = db.Column(db.Integer, db.ForeignKey('community_moment.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow, index=True)

    __table_args__ = (
        db.UniqueConstraint('moment_id', 'user_id', name='_community_moment_favorite_uc'),
    )

    user = db.relationship('User', backref=db.backref('community_moment_favorites', cascade='all, delete-orphan'))


# ──────────────────────────────────────────────────────────────
# v7.25 社区微博化：私信 / 拉黑 / 管理端查看留痕
# 合规口径：私信不物理删除，a/b_deleted_at 仅对本人隐藏；教师仅能凭举报查看上下文。
# ──────────────────────────────────────────────────────────────

class CommunityDmConversation(db.Model):
    """一对一私信会话：user_a_id < user_b_id 保证同一对用户只有一条会话。"""
    __tablename__ = 'community_dm_conversation'

    id = db.Column(db.Integer, primary_key=True)
    user_a_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    user_b_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)

    last_message_id = db.Column(db.Integer, nullable=True)
    last_message_at = db.Column(UTCDateTime, nullable=True)
    a_unread = db.Column(db.Integer, nullable=False, default=0)
    b_unread = db.Column(db.Integer, nullable=False, default=0)
    a_deleted_at = db.Column(UTCDateTime, nullable=True)
    b_deleted_at = db.Column(UTCDateTime, nullable=True)

    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.UniqueConstraint('user_a_id', 'user_b_id', name='_community_dm_conv_uc'),
        db.CheckConstraint('user_a_id < user_b_id', name='_community_dm_conv_order_ck'),
        db.Index('ix_community_dm_conv_a_time', 'user_a_id', 'last_message_at'),
        db.Index('ix_community_dm_conv_b_time', 'user_b_id', 'last_message_at'),
    )

    user_a = db.relationship(
        'User', foreign_keys=[user_a_id],
        backref=db.backref('dm_conversations_as_a', cascade='all, delete-orphan'),
    )
    user_b = db.relationship(
        'User', foreign_keys=[user_b_id],
        backref=db.backref('dm_conversations_as_b', cascade='all, delete-orphan'),
    )
    messages = db.relationship(
        'CommunityDmMessage', backref='conversation', lazy=True,
        cascade='all, delete-orphan', order_by='CommunityDmMessage.id',
    )

    def peer_of(self, user_id):
        return self.user_b if self.user_a_id == user_id else self.user_a

    def unread_of(self, user_id):
        return self.b_unread if self.user_b_id == user_id else self.a_unread

    def is_hidden_for(self, user_id):
        return (self.b_deleted_at if self.user_b_id == user_id else self.a_deleted_at) is not None

    def hide_for(self, user_id, when=None):
        when = when or utcnow()
        if self.user_b_id == user_id:
            self.b_deleted_at = when
        else:
            self.a_deleted_at = when

    def restore_for(self, user_id):
        if self.user_b_id == user_id:
            self.b_deleted_at = None
        else:
            self.a_deleted_at = None


class CommunityDmMessage(db.Model):
    """私信消息：软状态保留（recalled 只做撤回标记，不物理删）。"""
    __tablename__ = 'community_dm_message'

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey('community_dm_conversation.id'), nullable=False, index=True,
    )
    sender_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    receiver_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)

    content = db.Column(db.Text, nullable=False, default='')
    content_type = db.Column(db.String(12), nullable=False, default='text')   # text/image
    image_url = db.Column(db.String(300), nullable=True)

    is_read = db.Column(db.Boolean, nullable=False, default=False)
    read_at = db.Column(UTCDateTime, nullable=True)
    recalled = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow, index=True)

    __table_args__ = (
        db.CheckConstraint('sender_id != receiver_id', name='_community_dm_msg_sender_ck'),
        db.Index('ix_community_dm_msg_conv_id', 'conversation_id', 'id'),
        db.Index('ix_community_dm_msg_receiver_read', 'receiver_id', 'is_read'),
    )

    sender = db.relationship('User', foreign_keys=[sender_id])
    receiver = db.relationship('User', foreign_keys=[receiver_id])

    def to_dict(self):
        preview = '［消息已撤回］' if self.recalled else (
            self.content if self.content_type == 'text' else '［图片］'
        )
        return {
            'id': self.id,
            'conversation_id': self.conversation_id,
            'sender_id': self.sender_id,
            'receiver_id': self.receiver_id,
            'content': (self.content or '')[:2000],
            'content_type': self.content_type,
            'image_url': self.image_url,
            'is_read': self.is_read,
            'recalled': self.recalled,
            'preview': preview[:80],
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class CommunityUserBlock(db.Model):
    """拉黑关系：blocker 屏蔽 blocked，双方私信与互动一律拒绝。"""
    __tablename__ = 'community_user_block'

    id = db.Column(db.Integer, primary_key=True)
    blocker_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    blocked_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    reason = db.Column(db.String(200), nullable=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('blocker_id', 'blocked_id', name='_community_user_block_uc'),
        db.CheckConstraint('blocker_id != blocked_id', name='_community_user_block_self_ck'),
        db.Index('ix_community_user_block_blocked', 'blocked_id'),
    )

    blocker = db.relationship('User', foreign_keys=[blocker_id])
    blocked = db.relationship('User', foreign_keys=[blocked_id])

    def to_dict(self):
        return {
            'id': self.id,
            'blocker_id': self.blocker_id,
            'blocked_id': self.blocked_id,
            'blocked_name': self.blocked.username if self.blocked else None,
            'reason': self.reason,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class CommunityDmAccessLog(db.Model):
    """管理端私信查看留痕：教师每次凭举报查看会话上下文都写一条。"""
    __tablename__ = 'community_dm_access_log'

    id = db.Column(db.Integer, primary_key=True)
    admin_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey('community_dm_conversation.id'), nullable=False, index=True,
    )
    report_id = db.Column(db.Integer, db.ForeignKey('community_report.id'), nullable=True)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow, index=True)

    admin = db.relationship('User')
    conversation = db.relationship('CommunityDmConversation')


# ── v6.6 代码笔记本（Notebook）：Jupyter 式分单元代码/Markdown 混排 + 持久 kernel 执行 ──
# 枚举单一来源（后端与前端均以此为准）
CELL_TYPE_LABELS = {'code': '代码', 'markdown': 'Markdown'}
NOTEBOOK_VISIBILITY_LABELS = {'private': '私有', 'public': '公开'}
# v6.7 六模块接入：notebook 可绑定的上下文类型（空表示自由笔记本）
NOTEBOOK_CTX_LABELS = {'homework': '作业', 'exam': '考试', 'competition': '竞赛', 'bounty': '悬赏'}


class Notebook(db.Model):
    """代码笔记本：一个用户可建多个 notebook，每个 notebook 由有序 cell 组成。

    执行走持久 kernel 会话（变量/导入跨 cell 保留），输出快照落 cell.outputs。
    与考试/作业判分链路正交：notebook 是自由实验/练习空间，不参与自动判分。"""
    __tablename__ = 'notebook'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text)
    # 可选绑定到已有专业/课程（仅用于归类展示，不强制，notebook 本身独立于考试目录）
    major_id = db.Column(db.Integer, db.ForeignKey('major.id'))
    course_id = db.Column(db.Integer, db.ForeignKey('course.id'))
    language = db.Column(db.String(20), nullable=False, default='python')  # 当前仅 python
    visibility = db.Column(db.String(12), nullable=False, default='private')
    status = db.Column(db.String(12), nullable=False, default='active')     # active/archived
    # v6.7 六模块接入：上下文绑定（ctx_type ∈ homework/exam/competition/bounty，ctx_id 为对应主键）；
    # 自由笔记本两字段均空。同一用户×同一上下文只复用一个（get-or-create）。
    ctx_type = db.Column(db.String(20))
    ctx_id = db.Column(db.Integer)
    forked_from_id = db.Column(db.Integer, db.ForeignKey('notebook.id'))   # 社区 fork 来源（公开本）
    # v7.27 发布到社区后回链的帖子/动态 id（幂等，不重复发）
    share_post_id = db.Column(db.Integer)
    share_moment_id = db.Column(db.Integer)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.CheckConstraint("visibility IN ('private', 'public')", name='_notebook_vis_ck'),
        db.CheckConstraint("status IN ('active', 'archived')", name='_notebook_status_ck'),
        db.Index('ix_notebook_user', 'user_id'),
        db.Index('ix_notebook_ctx', 'user_id', 'ctx_type', 'ctx_id'),
    )

    cells = db.relationship('NotebookCell', backref='notebook', lazy='dynamic',
                            cascade='all, delete-orphan', order_by='NotebookCell.order_num')

    def to_dict(self, with_cells=False):
        d = {
            'id': self.id, 'user_id': self.user_id, 'title': self.title,
            'description': self.description, 'major_id': self.major_id,
            'course_id': self.course_id, 'language': self.language,
            'visibility': self.visibility, 'status': self.status,
            'ctx_type': self.ctx_type, 'ctx_id': self.ctx_id,
            'forked_from_id': self.forked_from_id,
            'share_post_id': self.share_post_id,
            'share_moment_id': self.share_moment_id,
            'cell_count': self.cells.count(),
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }
        if with_cells:
            d['cells'] = [c.to_dict() for c in self.cells.order_by(NotebookCell.order_num).all()]
        return d


class NotebookCell(db.Model):
    """笔记本单元：code（走 kernel 执行并缓存输出）或 markdown（纯文本渲染）。

    outputs 为执行结果快照列表 [{output_type, text?, image?, html?}]，由后端 kernel 写入。"""
    __tablename__ = 'notebook_cell'

    id = db.Column(db.Integer, primary_key=True)
    notebook_id = db.Column(db.Integer, db.ForeignKey('notebook.id'), nullable=False)
    order_num = db.Column(db.Integer, nullable=False, default=0)
    cell_type = db.Column(db.String(12), nullable=False, default='code')
    source = db.Column(db.Text)                                    # 代码或 Markdown 原文
    language = db.Column(db.String(20), nullable=False, default='python')
    outputs = db.Column(JSONType)                                  # 执行输出快照列表
    exec_count = db.Column(db.Integer, nullable=False, default=0)  # kernel 执行序号
    last_run_at = db.Column(UTCDateTime)
    created_at = db.Column(UTCDateTime, nullable=False, default=utcnow)

    __table_args__ = (
        db.CheckConstraint("cell_type IN ('code', 'markdown')", name='_nbcell_type_ck'),
        db.Index('ix_nbcell_notebook_order', 'notebook_id', 'order_num'),
    )

    def to_dict(self):
        return {
            'id': self.id, 'notebook_id': self.notebook_id, 'order_num': self.order_num,
            'cell_type': self.cell_type, 'source': self.source or '', 'language': self.language,
            'outputs': self.outputs or [], 'exec_count': self.exec_count,
            'last_run_at': self.last_run_at.isoformat() if self.last_run_at else None,
        }


class SysConfig(db.Model):
    """v7.45 运营参数覆盖表：代码常量降级为默认值，库里这行才是生效值。

    key：参数名（模块.参数，如 homework.peer_review_slots），主键——一个参数只允许一行；
    value：文本承载 + value_type 标注，读侧统一走 utils/sys_config.cfg() 转换；
           转换失败（手抖写了个非数字）回退代码默认而不抛，避免一行坏值打断发积分；
    scope/owner_id：预留位。本轮只落 global；将来做「按用户/按赛季」覆盖时另设
           组合唯一约束，不拿主键硬塞（主键即 key 会让同名参数无法多档共存）；
    updated_by / description：谁在管理页上改的、这行是干什么的——出了事能追。

    登记口径：能被页面调的参数必须在 utils/sys_config.CONFIG_DEFAULTS 登记且真的接了
    cfg()，否则就是「显示一个没生效的数」的静默失效（有护栏用例钉住）。"""
    __tablename__ = 'sys_config'

    key = db.Column(db.String(96), primary_key=True)
    value = db.Column(db.Text, nullable=False)
    value_type = db.Column(db.String(10), nullable=False, default='str',
                           server_default='str')      # str/int/float/bool/json
    scope = db.Column(db.String(16), nullable=False, default='global',
                      server_default='global')        # global/user/season
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), index=True)
    description = db.Column(db.String(200))
    updated_at = db.Column(UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow)
    updated_by = db.Column(db.Integer, db.ForeignKey('user.id'))

    __table_args__ = (
        db.CheckConstraint("value_type IN ('str', 'int', 'float', 'bool', 'json')",
                           name='_sysconfig_type_ck'),
        db.CheckConstraint("scope IN ('global', 'user', 'season')",
                           name='_sysconfig_scope_ck'),
    )