from database.models import Department, Major, Course, User, RoleEnum
from database import db

# 快速 PK 机器人（训练对手）账号名；供路由按名取 id
BOT_USERNAME = '训练对手'


def ensure_bot_user():
    """幂等确保系统训练机器人账号存在（快速 PK 无人匹配时填充）。
    机器人不可登录（无有效密码）、role=bot 不参与排行/积分入账。
    """
    bot = User.query.filter_by(username=BOT_USERNAME).first()
    if bot is not None:
        return bot
    bot = User(username=BOT_USERNAME, email='arena_bot@system.local', role=RoleEnum.BOT)
    bot.set_password('!disabled-not-login!')  # 占位密码，禁止登录
    db.session.add(bot)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        bot = User.query.filter_by(username=BOT_USERNAME).first()
    return bot

def init_data():
    if Department.query.first():
        print('[DB] 数据库已初始化，跳过数据填充')
        return

    departments = [
        {'name': '计算机学院', 'description': '负责计算机科学与技术、软件工程等专业的教学与研究'},
        {'name': '信息学院', 'description': '负责信息管理、通信工程等专业的教学与研究'},
        {'name': '数学学院', 'description': '负责数学、统计学等专业的教学与研究'},
        {'name': '物理学院', 'description': '负责物理学、应用物理等专业的教学与研究'},
        {'name': '经济管理学院', 'description': '负责经济、管理等专业的教学与研究'},
    ]
    dept_map = {}
    for d in departments:
        dept = Department(name=d['name'], description=d['description'])
        db.session.add(dept)
        db.session.flush()
        dept_map[d['name']] = dept

    majors = [
        {'name': '计算机科学与技术', 'description': '培养计算机科学与技术领域的高级人才', 'dept': '计算机学院'},
        {'name': '软件工程', 'description': '培养软件工程领域的高级人才', 'dept': '计算机学院'},
        {'name': '人工智能', 'description': '培养人工智能领域的高级人才', 'dept': '计算机学院'},
        {'name': '网络工程', 'description': '培养网络工程领域的高级人才', 'dept': '计算机学院'},
        {'name': '信息管理与信息系统', 'description': '培养信息管理领域的高级人才', 'dept': '信息学院'},
        {'name': '通信工程', 'description': '培养通信工程领域的高级人才', 'dept': '信息学院'},
        {'name': '数学与应用数学', 'description': '培养数学领域的高级人才', 'dept': '数学学院'},
        {'name': '统计学', 'description': '培养统计学领域的高级人才', 'dept': '数学学院'},
        {'name': '物理学', 'description': '培养物理学领域的高级人才', 'dept': '物理学院'},
        {'name': '应用物理学', 'description': '培养应用物理领域的高级人才', 'dept': '物理学院'},
        {'name': '工商管理', 'description': '培养工商管理领域的高级人才', 'dept': '经济管理学院'},
        {'name': '会计学', 'description': '培养会计学领域的高级人才', 'dept': '经济管理学院'},
    ]
    major_map = {}
    for m in majors:
        major = Major(name=m['name'], description=m['description'], department_id=dept_map[m['dept']].id)
        db.session.add(major)
        db.session.flush()
        major_map[m['name']] = major

    courses = [
        {'name': '高等数学', 'description': '大学数学基础课程', 'major': '计算机科学与技术', 'credit': 6.0, 'semester': '第一学期'},
        {'name': '高等数学', 'description': '大学数学基础课程', 'major': '软件工程', 'credit': 6.0, 'semester': '第一学期'},
        {'name': '高等数学', 'description': '大学数学基础课程', 'major': '人工智能', 'credit': 6.0, 'semester': '第一学期'},
        {'name': '高等数学', 'description': '大学数学基础课程', 'major': '网络工程', 'credit': 6.0, 'semester': '第一学期'},
        {'name': '高等数学', 'description': '大学数学基础课程', 'major': '信息管理与信息系统', 'credit': 6.0, 'semester': '第一学期'},
        {'name': '高等数学', 'description': '大学数学基础课程', 'major': '通信工程', 'credit': 6.0, 'semester': '第一学期'},
        {'name': '线性代数', 'description': '线性代数基础课程', 'major': '计算机科学与技术', 'credit': 4.0, 'semester': '第一学期'},
        {'name': '线性代数', 'description': '线性代数基础课程', 'major': '软件工程', 'credit': 4.0, 'semester': '第一学期'},
        {'name': '线性代数', 'description': '线性代数基础课程', 'major': '人工智能', 'credit': 4.0, 'semester': '第一学期'},
        {'name': '线性代数', 'description': '线性代数基础课程', 'major': '数学与应用数学', 'credit': 4.0, 'semester': '第一学期'},
        {'name': 'Python编程', 'description': 'Python编程语言入门', 'major': '计算机科学与技术', 'credit': 3.0, 'semester': '第二学期'},
        {'name': 'Python编程', 'description': 'Python编程语言入门', 'major': '软件工程', 'credit': 3.0, 'semester': '第二学期'},
        {'name': 'Python编程', 'description': 'Python编程语言入门', 'major': '人工智能', 'credit': 3.0, 'semester': '第二学期'},
        {'name': 'Python编程', 'description': 'Python编程语言入门', 'major': '信息管理与信息系统', 'credit': 3.0, 'semester': '第二学期'},
        {'name': '数据结构', 'description': '数据结构与算法', 'major': '计算机科学与技术', 'credit': 4.0, 'semester': '第二学期'},
        {'name': '数据结构', 'description': '数据结构与算法', 'major': '软件工程', 'credit': 4.0, 'semester': '第二学期'},
        {'name': '数据结构', 'description': '数据结构与算法', 'major': '人工智能', 'credit': 4.0, 'semester': '第二学期'},
        {'name': '数据结构', 'description': '数据结构与算法', 'major': '网络工程', 'credit': 4.0, 'semester': '第二学期'},
        {'name': '计算机网络', 'description': '计算机网络原理与应用', 'major': '计算机科学与技术', 'credit': 4.0, 'semester': '第三学期'},
        {'name': '计算机网络', 'description': '计算机网络原理与应用', 'major': '软件工程', 'credit': 4.0, 'semester': '第三学期'},
        {'name': '计算机网络', 'description': '计算机网络原理与应用', 'major': '网络工程', 'credit': 4.0, 'semester': '第三学期'},
        {'name': '操作系统', 'description': '操作系统原理与实现', 'major': '计算机科学与技术', 'credit': 4.0, 'semester': '第三学期'},
        {'name': '操作系统', 'description': '操作系统原理与实现', 'major': '软件工程', 'credit': 4.0, 'semester': '第三学期'},
        {'name': '数据库原理', 'description': '数据库系统原理与应用', 'major': '计算机科学与技术', 'credit': 4.0, 'semester': '第三学期'},
        {'name': '数据库原理', 'description': '数据库系统原理与应用', 'major': '软件工程', 'credit': 4.0, 'semester': '第三学期'},
        {'name': '数据库原理', 'description': '数据库系统原理与应用', 'major': '信息管理与信息系统', 'credit': 4.0, 'semester': '第三学期'},
        {'name': '人工智能基础', 'description': '人工智能基本概念与方法', 'major': '人工智能', 'credit': 4.0, 'semester': '第三学期'},
        {'name': '人工智能基础', 'description': '人工智能基本概念与方法', 'major': '计算机科学与技术', 'credit': 4.0, 'semester': '第四学期'},
        {'name': '机器学习', 'description': '机器学习算法与实践', 'major': '人工智能', 'credit': 4.0, 'semester': '第四学期'},
        {'name': '深度学习', 'description': '深度学习原理与应用', 'major': '人工智能', 'credit': 4.0, 'semester': '第四学期'},
        {'name': '软件工程导论', 'description': '软件工程基本概念与方法', 'major': '软件工程', 'credit': 3.0, 'semester': '第二学期'},
        {'name': '软件测试', 'description': '软件测试方法与技术', 'major': '软件工程', 'credit': 3.0, 'semester': '第四学期'},
        {'name': '软件项目管理', 'description': '软件项目管理方法', 'major': '软件工程', 'credit': 3.0, 'semester': '第五学期'},
        {'name': '计算机组成原理', 'description': '计算机硬件组成原理', 'major': '计算机科学与技术', 'credit': 4.0, 'semester': '第二学期'},
        {'name': '离散数学', 'description': '离散数学基础', 'major': '计算机科学与技术', 'credit': 4.0, 'semester': '第一学期'},
        {'name': '离散数学', 'description': '离散数学基础', 'major': '软件工程', 'credit': 4.0, 'semester': '第一学期'},
        {'name': '概率论与数理统计', 'description': '概率论与数理统计基础', 'major': '计算机科学与技术', 'credit': 4.0, 'semester': '第二学期'},
        {'name': '概率论与数理统计', 'description': '概率论与数理统计基础', 'major': '人工智能', 'credit': 4.0, 'semester': '第二学期'},
        {'name': '概率论与数理统计', 'description': '概率论与数理统计基础', 'major': '统计学', 'credit': 4.0, 'semester': '第二学期'},
        {'name': '信号与系统', 'description': '信号与系统分析', 'major': '通信工程', 'credit': 4.0, 'semester': '第二学期'},
        {'name': '通信原理', 'description': '通信原理与技术', 'major': '通信工程', 'credit': 4.0, 'semester': '第三学期'},
        {'name': '运筹学', 'description': '运筹学方法与应用', 'major': '工商管理', 'credit': 3.0, 'semester': '第三学期'},
        {'name': '管理学原理', 'description': '管理学基本原理', 'major': '工商管理', 'credit': 3.0, 'semester': '第一学期'},
        {'name': '会计基础', 'description': '会计学基础', 'major': '会计学', 'credit': 3.0, 'semester': '第一学期'},
        {'name': '中级财务会计', 'description': '中级财务会计', 'major': '会计学', 'credit': 4.0, 'semester': '第三学期'},
    ]
    for c in courses:
        course = Course(name=c['name'], description=c['description'], major_id=major_map[c['major']].id,
                        credit=c['credit'], semester=c['semester'])
        db.session.add(course)

    admin = User(username='admin', email='admin@exam.com', role=RoleEnum.TEACHER)
    admin.set_password('admin123')
    db.session.add(admin)

    teacher = User(username='teacher', email='teacher@exam.com', role=RoleEnum.TEACHER)
    teacher.set_password('teacher123')
    db.session.add(teacher)

    student = User(username='student', email='student@exam.com', role=RoleEnum.STUDENT)
    student.set_password('student123')
    db.session.add(student)

    db.session.commit()
    print('[DB] 初始化数据完成')


# ── v7.32 学习架构内置框架 ─────────────────────────────────────────────
# 规划仓的定位是「帮不会规划的人搭骨架」：每条只写阶段/模块的目标与产出，
# 不写具体讲义、课程名和知识点。用户导入后得到一份可直接执行的学习计划。
# minutes 是该阶段的建议投入量（仅用于展示总时长），不是精确排期。
PLAN_FRAMEWORK_SEEDS = [
    # ── 大学 ──────────────────────────────────────────────
    {
        'category': 'university', 'subject': '计算机科学与技术',
        'title': '计算机专业四年学习架构',
        'description': '按学年划分的计算机专业成长骨架：每阶段只给目标、重点与产出，不绑定具体课程。',
        'modules': [
            {'title': '第1学年 · 数理与编程地基',
             'content': '目标：适应大学节奏，打牢数学与编程基础。\n重点：数学主课跟进度、每周固定编程练习、建立笔记与错题习惯。\n产出：能独立写出结构清晰的小程序；形成自己的学习节奏表。',
             'minutes': 1800},
            {'title': '第2学年 · 核心课程与系统观',
             'content': '目标：建立计算机系统的整体认知（硬件—系统—网络—数据）。\n重点：核心课不缺席、课后动手复现、开始画知识图谱。\n产出：2-3 门核心课的项目作业；一张覆盖主干课程的知识图谱。',
             'minutes': 1800},
            {'title': '第3学年 · 方向选择与项目实践',
             'content': '目标：确定一个主攻方向，并用项目验证兴趣与能力。\n重点：方向课深耕、参加竞赛或进实验室、开始实习简历。\n产出：一个可展示的完整项目 + 一段实习/竞赛经历。',
             'minutes': 2400},
            {'title': '第4学年 · 毕业设计与求职冲刺',
             'content': '目标：按时高质量完成毕设，并拿到目标岗位/院校的结果。\n重点：毕设按里程碑推进、秋招春招节奏、面试复盘。\n产出：毕设论文与答辩；简历/作品集；至少 20 次面试复盘记录。',
             'minutes': 1800},
        ],
    },
    {
        'category': 'university', 'subject': '考研',
        'title': '考研全年备考架构',
        'description': '从基础到复试的四阶段骨架，只给各阶段目标与产出，具体科目内容自行填充。',
        'modules': [
            {'title': '基础期（3-6月）',
             'content': '目标：各科完成一轮通读，建立整体框架。\n重点：理解优先于刷题，边学边做框架笔记。\n产出：各科框架笔记；基础题正确率达到 70% 以上。',
             'minutes': 3600},
            {'title': '强化期（7-9月）',
             'content': '目标：专项突破高频考点，补齐短板。\n重点：按题型分类训练，错题必须回看。\n产出：专项错题本；近 5 年真题分类刷完一轮。',
             'minutes': 3600},
            {'title': '冲刺期（10-12月）',
             'content': '目标：套卷实战，稳定输出与时间分配。\n重点：严格计时模考，固定答题顺序。\n产出：近 10 年真题两轮；模考成绩稳定在目标线以上。',
             'minutes': 3000},
            {'title': '复试准备（1-3月）',
             'content': '目标：专业课问答与英语口语达到可交流水平。\n重点：整理个人经历、模拟面试、了解导师方向。\n产出：复试问答稿；3 次以上模拟面试记录。',
             'minutes': 900},
        ],
    },
    {
        'category': 'university', 'subject': '通用',
        'title': '大学四年通用成长架构',
        'description': '不区分专业：适应—积累—聚焦—出发，帮助刚入学的同学先有一张地图。',
        'modules': [
            {'title': '大一 · 适应与探索',
             'content': '目标：完成从高中到大学的角色转换。\n重点：时间管理、社团与课程平衡、广泛试错。\n产出：稳定作息与学习循环；一份兴趣清单。',
             'minutes': 1200},
            {'title': '大二 · 能力积累',
             'content': '目标：把兴趣收敛成可积累的能力。\n重点：主攻一两项硬技能，持续输出。\n产出：作品/证书/项目任意两项可展示成果。',
             'minutes': 1800},
            {'title': '大三 · 方向聚焦',
             'content': '目标：明确毕业去向（就业/考研/出国/考公）。\n重点：按去向倒推准备清单，尽早启动。\n产出：一份写下来的毕业路径计划与时间表。',
             'minutes': 1800},
            {'title': '大四 · 毕业与出发',
             'content': '目标：完成毕业要求并顺利衔接下一步。\n重点：毕设、求职/升学、离校手续三条线并行。\n产出：毕业材料齐全；下一步去向落定。',
             'minutes': 1200},
        ],
    },
    # ── 中学 ──────────────────────────────────────────────
    {
        'category': 'middle', 'subject': '高中数学',
        'title': '高中数学三年学习架构',
        'description': '高一打基础、高二建体系、高三三轮复习，只给阶段骨架与产出要求。',
        'modules': [
            {'title': '高一 · 衔接与基础',
             'content': '目标：完成初高衔接，建立函数与几何的基础直觉。\n重点：概念理解到位，作业当天清。\n产出：基础题型不丢分；错题本开始运转。',
             'minutes': 1500},
            {'title': '高二 · 体系与专题',
             'content': '目标：把零散知识串成体系，突破主干专题。\n重点：专题训练 + 一题多解总结。\n产出：主干专题各一套方法笔记；周测稳定。',
             'minutes': 1800},
            {'title': '高三一轮 · 全面梳理',
             'content': '目标：覆盖全部考点，消灭知识盲区。\n重点：按章节过一遍，配套基础题巩固。\n产出：完整知识清单；基础题正确率 90%。',
             'minutes': 2400},
            {'title': '高三二轮与冲刺 · 套卷实战',
             'content': '目标：提升综合题得分与考试稳定性。\n重点：限时套卷、压轴题策略、错题回炉。\n产出：近 5 年真题两轮；模考分数稳定在目标区间。',
             'minutes': 2400},
        ],
    },
    {
        'category': 'middle', 'subject': '高中英语',
        'title': '高中英语三年学习架构',
        'description': '词汇—语法—听说读写—应试的四层骨架，强调每日输入与输出。',
        'modules': [
            {'title': '高一 · 词汇与语感地基',
             'content': '目标：建立每日英语输入习惯，词汇量稳步上升。\n重点：每日固定听读，单词滚动复习。\n产出：稳定的每日英语时段；基础词汇过关。',
             'minutes': 1200},
            {'title': '高二 · 语法体系与读写',
             'content': '目标：语法成体系，读写有方法。\n重点：语法专题 + 每周一篇写作。\n产出：语法框架笔记；作文形成个人模板。',
             'minutes': 1500},
            {'title': '高三 · 专项与套卷',
             'content': '目标：各题型稳定得分，考试节奏可控。\n重点：听力/阅读/完形/写作分项突破，限时套卷。\n产出：近 5 年真题两轮；作文稳定在目标档。',
             'minutes': 2100},
        ],
    },
    {
        'category': 'middle', 'subject': '中考',
        'title': '中考复习三阶段架构',
        'description': '适用于初三全年：基础梳理—专题突破—模拟冲刺，可套用到任意科目。',
        'modules': [
            {'title': '第一阶段 · 基础梳理',
             'content': '目标：教材知识点无遗漏地过一遍。\n重点：以课本为本，配套基础练习。\n产出：各科知识清单；基础题正确率 90%。',
             'minutes': 1800},
            {'title': '第二阶段 · 专题突破',
             'content': '目标：攻克高频题型与易错点。\n重点：按专题集中训练，错题归类。\n产出：专题方法卡片；错题本定期回看。',
             'minutes': 1800},
            {'title': '第三阶段 · 模拟冲刺',
             'content': '目标：适应考试节奏，稳定发挥。\n重点：限时套卷、作息与心态调整。\n产出：近 3 年真题两轮；模考成绩稳定。',
             'minutes': 1500},
        ],
    },
    # ── 小学 ──────────────────────────────────────────────
    {
        'category': 'primary', 'subject': '小学数学',
        'title': '小学数学六年学习架构',
        'description': '按低、中、高三个学段搭骨架：习惯—思维—应用，不涉及具体知识点。',
        'modules': [
            {'title': '低年级（1-2年级）· 数感与习惯',
             'content': '目标：建立数感，养成专注与书写习惯。\n重点：每日口算、规范书写、亲子共读。\n产出：稳定完成每日练习；学习习惯初步形成。',
             'minutes': 600},
            {'title': '中年级（3-4年级）· 运算与几何直观',
             'content': '目标：运算准确熟练，建立图形与空间的直观。\n重点：限时计算训练、动手操作与画图。\n产出：计算正确率稳定；能用图示表达思路。',
             'minutes': 900},
            {'title': '高年级（5-6年级）· 综合应用与小升初衔接',
             'content': '目标：综合运用知识解决实际问题，平稳衔接初中。\n重点：应用题分步拆解、错题整理、提前适应初中节奏。\n产出：综合题解题步骤清晰；小升初准备就绪。',
             'minutes': 1200},
        ],
    },
    {
        'category': 'primary', 'subject': '小学语文',
        'title': '小学语文六年学习架构',
        'description': '识字—阅读—表达三层骨架，强调每日阅读与每周写作的固定节奏。',
        'modules': [
            {'title': '低年级（1-2年级）· 识字与朗读',
             'content': '目标：识字量达标，朗读流利有感情。\n重点：每日朗读、规范书写、积累词语。\n产出：能独立朗读短文；书写工整。',
             'minutes': 600},
            {'title': '中年级（3-4年级）· 阅读与片段写作',
             'content': '目标：读懂文章主要内容，能写通顺片段。\n重点：每周阅读笔记、仿写与日记。\n产出：阅读笔记成册；每周稳定输出一篇短文。',
             'minutes': 900},
            {'title': '高年级（5-6年级）· 篇章与表达',
             'content': '目标：完成整篇写作，表达有条理。\n重点：结构训练、素材积累、小升初衔接。\n产出：作文结构完整；个人素材本成型。',
             'minutes': 1200},
        ],
    },
    {
        'category': 'primary', 'subject': '小升初',
        'title': '小升初衔接三阶段架构',
        'description': '为六年级家庭准备的衔接骨架：巩固—预习—适应，语数英通用。',
        'modules': [
            {'title': '阶段一 · 小学知识巩固',
             'content': '目标：小学核心内容无遗漏。\n重点：按科目清单逐项过关。\n产出：各科知识清单与薄弱项清单。',
             'minutes': 900},
            {'title': '阶段二 · 初中内容预习',
             'content': '目标：提前接触初中学习方式与节奏。\n重点：预习方法训练，不追求进度。\n产出：完成主要科目第一章预习笔记。',
             'minutes': 900},
            {'title': '阶段三 · 学习方式适应',
             'content': '目标：从「被安排」转向「自己安排」。\n重点：制定周计划、独立整理笔记与错题。\n产出：一份可执行的初中周计划模板。',
             'minutes': 600},
        ],
    },
    # ── 社会学科 ──────────────────────────────────────────
    {
        'category': 'social', 'subject': '英语（成人）',
        'title': '成人英语自学架构',
        'description': '面向职场人的英语自学骨架：先能用，再补体系，最后长期维持。',
        'modules': [
            {'title': '第1阶段 · 发音与高频词',
             'content': '目标：发音可懂，掌握日常高频表达。\n重点：每日跟读、场景词汇优先。\n产出：能完成日常自我介绍与简单对话。',
             'minutes': 900},
            {'title': '第2阶段 · 听说突破',
             'content': '目标：在真实场景中听懂并回应。\n重点：精听+跟读+复述，每周一次口语输出。\n产出：能应付工作场景的听说需求。',
             'minutes': 1200},
            {'title': '第3阶段 · 读写与实际应用',
             'content': '目标：读懂工作材料，写出得体邮件。\n重点：泛读+精读结合，模仿写作。\n产出：独立完成英文邮件与文档阅读。',
             'minutes': 1200},
            {'title': '第4阶段 · 长期维持',
             'content': '目标：把英语变成日常习惯。\n重点：固定输入源，月度复盘。\n产出：可持续的每周英语计划。',
             'minutes': 600},
        ],
    },
    {
        'category': 'social', 'subject': '编程入门',
        'title': '零基础编程转行架构',
        'description': '从选语言到作品集的转行骨架：小步快跑，用项目驱动学习。',
        'modules': [
            {'title': '第1阶段 · 选定方向与语法入门',
             'content': '目标：选定一门语言和一个方向，跑通第一个程序。\n重点：少看多写，每天都有可运行的代码。\n产出：能独立完成基础语法练习。',
             'minutes': 1200},
            {'title': '第2阶段 · 模仿小项目',
             'content': '目标：通过模仿建立工程直觉。\n重点：拆解并复现 3 个小项目。\n产出：3 个可运行的小作品。',
             'minutes': 1800},
            {'title': '第3阶段 · 数据与工程化',
             'content': '目标：掌握真实开发的基本流程。\n重点：版本管理、调试、数据库与接口。\n产出：一个带完整流程的中型项目。',
             'minutes': 1800},
            {'title': '第4阶段 · 作品集与求职',
             'content': '目标：把能力变成可验证的求职材料。\n重点：打磨作品集、刷面试题、复盘每次面试。\n产出：作品集 + 简历 + 面试复盘记录。',
             'minutes': 1200},
        ],
    },
    # ── 等级考试 ──────────────────────────────────────────
    {
        'category': 'exam', 'subject': '大学英语四六级',
        'title': '四六级备考架构',
        'description': '按「摸底—专项—模考」三段推进，适用于四级与六级。',
        'modules': [
            {'title': '阶段一 · 摸底与词汇',
             'content': '目标：了解当前水平，词汇量达到考试要求。\n重点：限时摸底一套真题，每日词汇滚动。\n产出：分数诊断表；核心词汇过一轮。',
             'minutes': 1200},
            {'title': '阶段二 · 专项突破',
             'content': '目标：听力、阅读、写作、翻译分项达标。\n重点：每天一个专项，错题当天复盘。\n产出：各专项方法总结；正确率稳步上升。',
             'minutes': 1500},
            {'title': '阶段三 · 真题模考',
             'content': '目标：适应考试节奏，稳定过线。\n重点：严格计时模考，训练答题顺序。\n产出：近 5 年真题两轮；模考稳定过线。',
             'minutes': 1200},
        ],
    },
    {
        'category': 'exam', 'subject': '计算机等级考试',
        'title': '计算机二级备考架构',
        'description': '面向计算机二级：先摸清考纲，再专项训练，最后真题模考。',
        'modules': [
            {'title': '阶段一 · 考纲与基础操作',
             'content': '目标：明确考试范围与题型分值。\n重点：对照考纲逐项确认，基础操作熟练。\n产出：考纲清单与薄弱项清单。',
             'minutes': 900},
            {'title': '阶段二 · 专项练习',
             'content': '目标：各题型达到稳定得分水平。\n重点：上机实操，错题归类重做。\n产出：专项练习全部完成；错题清零一轮。',
             'minutes': 1200},
            {'title': '阶段三 · 真题模考',
             'content': '目标：在规定时间内稳定完成整套试卷。\n重点：模拟真实考试环境。\n产出：近 5 年真题两轮；模考稳定及格以上。',
             'minutes': 900},
        ],
    },
    {
        'category': 'exam', 'subject': '教师资格证',
        'title': '教资笔试备考架构',
        'description': '科目一、科目二、学科知识三线并行的备考骨架。',
        'modules': [
            {'title': '阶段一 · 科目一：综合素质',
             'content': '目标：掌握职业理念、法规与写作的基本盘。\n重点：客观题反复刷，作文每周一篇。\n产出：科目一真题一轮；作文素材库。',
             'minutes': 900},
            {'title': '阶段二 · 科目二：教育知识与能力',
             'content': '目标：建立教育学与心理学的知识框架。\n重点：框架记忆 + 简答论述练习。\n产出：科目二框架笔记；主观题答题模板。',
             'minutes': 1200},
            {'title': '阶段三 · 学科知识与冲刺',
             'content': '目标：学科知识达标，三科整体稳定。\n重点：学科真题 + 三科交叉模考。\n产出：三科真题各一轮；模考全部过线。',
             'minutes': 1200},
        ],
    },
]


def ensure_plan_frameworks():
    """幂等内置学习架构模板：按标题判重，已存在则跳过；不覆盖用户改动。"""
    from database.models import PlanTemplate, PlanTemplateItem, PlanSubject

    created = 0
    for seed in PLAN_FRAMEWORK_SEEDS:
        if PlanTemplate.query.filter_by(is_builtin=True, title=seed['title']).first():
            continue
        subject = PlanSubject.query.filter_by(
            category=seed['category'], name=seed['subject']).first()
        if not subject:
            subject = PlanSubject(name=seed['subject'][:50],
                                  category=seed['category'], is_builtin=True)
            db.session.add(subject)
            db.session.flush()

        total_minutes = sum(m.get('minutes', 600) for m in seed['modules'])
        tpl = PlanTemplate(
            title=seed['title'][:100],
            description=seed.get('description'),
            category=seed['category'],
            subject_id=subject.id,
            is_framework=True,
            is_builtin=True,
            template_type='unstructured',
            visibility='public',
            difficulty='medium',
            target_hours=max(1, total_minutes // 60),
            owner_id=None,
        )
        db.session.add(tpl)
        db.session.flush()
        for idx, m in enumerate(seed['modules'], start=1):
            db.session.add(PlanTemplateItem(
                template_id=tpl.id, item_type='module',
                title=m['title'][:200], content=m['content'],
                required=True, estimated_minutes=m.get('minutes', 600),
                order_num=idx,
            ))
        created += 1

    if created:
        db.session.commit()
        print(f'[DB] 已内置 {created} 个学习架构模板')
    return created