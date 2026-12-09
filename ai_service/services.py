from ai_service.client import AIClient
from database.models import (
    Question, Major, QuestionTypeEnum, DifficultyEnum,
    Chapter, KnowledgePoint, KnowledgeEdge,
    LearningPath, LearningPathNode,
    INSIGHT_SECTION_LABELS,
)
from config import Config
from utils.logger import logger
import json
import re
import time

ai_client = AIClient()


def exam_timeout(count: int) -> int:
    """出题读超时：基准按 5 道计，超出部分每道线性上浮。

    真机实测（推理模型 endpoint）5 道编程题 74.2s，180s 基准宽裕；
    接口上限 20 道时按同比例放到 ≈360s。前端 axios 用同一公式再加余量，
    否则浏览器会先于后端掐断，用户只能看到一句没头没尾的「生成失败」。
    """
    base = int(getattr(Config, 'AI_EXAM_TIMEOUT', 180))
    per = int(getattr(Config, 'AI_EXAM_EXTRA_PER_Q', 12))
    return base + max(0, int(count) - 5) * per

def clean_json_text(text: str) -> str:
    """清洗AI返回文本，提取纯JSON字符串"""
    # 移除markdown代码块标记、换行、空格干扰
    text = re.sub(r'```(json)?', '', text)
    text = text.strip()
    return text

def ai_generate_questions(session, major_id: int, question_type: str, difficulty: str, count: int = 5, description: str = None, course_id: int = None, source: str = 'ai'):
    """使用AI生成题目并保存到数据库。

    session: SQLAlchemy Session（调用方传 db.session），统一用
    session.get/add/commit，避免形参名 db 与实际语义不符。
    """
    major = session.get(Major, major_id)
    if not major:
        logger.error(f"Failed to generate questions: major {major_id} not found")
        raise ValueError("专业不存在")

    logger.info(f"AI generating {count} questions for major {major.name} "
                f"(type: {question_type}, difficulty: {difficulty}, 读超时 {exam_timeout(count)}s)")

    started = time.time()
    try:
        # v7.55 把该专业现有知识点名当候选喂给出题提示词，让 AI 优先复用已有叫法，
        # 下面生完后的自动挂接（名称精确匹配）才有的放矢。拿不到候选不影响出题，
        # 退化成旧行为（自由标签、不自动挂）就好，不能为了挂题把主流程带倒。
        try:
            from api.learning_engine import kp_names_of_major
            kp_pool = kp_names_of_major(session, major_id)
        except Exception:
            logger.exception("读取知识点候选失败（不影响出题）major=%s", major_id)
            kp_pool = []
        result = ai_client.generate_question(major.name, question_type, difficulty, count,
                                             description, source, timeout=exam_timeout(count),
                                             kp_names=kp_pool)
        clean_text = clean_json_text(result)
        questions = []

        data_list = json.loads(clean_text)
        if isinstance(data_list, list):
            for data in data_list:
                if data.get("content") and data.get("answer"):
                    question = Question(
                        content=data["content"],
                        options=json.dumps(data.get("options", [])) if data.get("options") else None,
                        answer=data["answer"],
                        analysis=data.get("analysis", ""),
                        knowledge=data.get("knowledge", ""),
                        major_id=major_id,
                        course_id=course_id,
                        type=question_type,
                        difficulty=difficulty,
                        source=source
                    )
                    session.add(question)
                    questions.append(question)
        session.commit()
        # v7.55 AI 出题同步写知识点关联：旧版只存 knowledge 自由字符串，从不写
        # question_knowledge_point，而掌握度/图谱/节点练习/针对知识点抽题全从关联表取题
        # —— AI 生的题看着进了题库，其实永远不参与学习闭环。这里按标签名匹配同专业
        # active 知识点补挂；匹配不到就不挂（不自动建 KP，出题时没有章节上下文）。
        # 挂题是附带收益：单独兜异常，不能把「题已入库」误报成「生成失败」。
        linked = 0
        try:
            from api.learning_engine import link_question_kps_by_names
            for question in questions:
                linked += len(link_question_kps_by_names(
                    session, question, question.knowledge, major_id=major_id))
            session.commit()
        except Exception as e:
            session.rollback()
            logger.warning("AI 出题自动挂知识点失败（题目已正常入库）: %s", e)
        logger.info(f"Successfully generated {len(questions)} questions"
                    f"（自动挂接知识点 {linked} 条关联）（用时 {time.time() - started:.1f}s）")
        return questions
    except json.JSONDecodeError as e:
        logger.error(f"AI returned invalid JSON（{count} 道，用时 {time.time() - started:.1f}s）: {str(e)}", exc_info=True)
        raise Exception(f"AI返回内容不是有效JSON: {str(e)}")
    except Exception as e:
        logger.error(f"Error generating questions（{count} 道，已等待 {time.time() - started:.1f}s）: {str(e)}", exc_info=True)
        raise

def ai_grade_exam(session, session_id: int):
    """AI批改考试：客观题本地比对，主观题调AI并标记人工评分。

    session: SQLAlchemy Session（调用方传 db.session）。
    统一以 session_id 为唯一入参（v4.0 修复）：调用方均持有会话 ID，
    exam_id/student_id 从会话内部获取，避免传参错配。
    v4.3 升级：按本次会话题单判分（含逐人随机卷）；未答题目补记 0 分作答行，
    total_score 覆盖全卷（修复旧版"未作答不计入总分"）；多选题遵循 exam.multi_score_rule。
    返回 (earned_score, total_score)，仅负责判分与写 Answer，不创建 Result。
    """
    from database.models import ExamSession, Exam, Answer, ExamQuestion, Question
    from api.exam_engine import check_objective, session_question_ids

    exam_session = session.get(ExamSession, session_id)
    if not exam_session:
        raise ValueError("考试会话不存在")
    exam_id = exam_session.exam_id
    exam = session.get(Exam, exam_id)
    rule = (getattr(exam, 'multi_score_rule', None) or 'all_or_nothing')

    # 批量预载题单配置与题目实体，消除逐答案 N+1
    eqs = ExamQuestion.query.filter_by(exam_id=exam_id).all()
    eq_map = {eq.question_id: eq for eq in eqs}
    q_ids = [qid for qid in session_question_ids(exam_session, exam) if qid in eq_map]
    questions = {q.id: q for q in Question.query.filter(Question.id.in_(q_ids)).all()} if q_ids else {}
    answers = {a.question_id: a for a in Answer.query.filter_by(session_id=exam_session.id).all()}

    total_score = 0
    earned_score = 0

    for qid in q_ids:
        exam_question = eq_map.get(qid)
        question = questions.get(qid)
        if not (exam_question and question):
            continue

        total_score += exam_question.score
        answer = answers.get(qid)
        if answer is None:
            # 未答题补记空作答行（判 0 分，主观题空答不再送人工）
            answer = Answer(session_id=exam_session.id, question_id=qid, student_answer='')
            session.add(answer)
            answers[qid] = answer
        student_ans = (answer.student_answer or '').strip()
        correct_ans = (question.answer or '').strip()

        # ── v4.7 编程题 OJ 自动评测：有用例时按 AC 通过率判分，不再送 AI/人工；
        #    无用例或语言不可评测（工具链缺失/未注册）回落既有主观题链路 ──
        if question.type == QuestionTypeEnum.PROGRAMMING and getattr(question, 'test_cases', None):
            from oj.services import grade as oj_grade
            if not student_ans:
                answer.needs_manual_grade = False
                answer.is_correct = False
                answer.score = 0
                answer.oj_verdict = 'CE'
                continue
            # ── v7.0 阶段 3 异步评测：开关开启且工具链就绪 → 置 pending 立即返回（暂定 0 分），
            #    后台队列（oj/queue.py）完成后回填 verdict/分数并重算 Result，口径不变 ──
            lang = (getattr(question, 'language', None) or 'python').lower()
            from oj.queue import async_enabled, PENDING
            if async_enabled():
                from oj.adapters import get_adapter
                _adapter = get_adapter(lang)
                if _adapter is not None and _adapter.available():
                    answer.needs_manual_grade = False
                    answer.is_correct = False
                    answer.score = 0
                    answer.oj_verdict = None
                    answer.oj_status = PENDING
                    continue
            oj_result = oj_grade(student_ans, lang, question.test_cases)
            if oj_result['supported']:
                ratio = (oj_result['passed'] / oj_result['total']) if oj_result['total'] else 0.0
                answer.needs_manual_grade = False
                answer.is_correct = oj_result['verdict'] == 'AC'
                answer.score = round(exam_question.score * ratio, 2)
                answer.oj_verdict = oj_result['verdict']
                earned_score += answer.score
                continue

        # 主观题标记需要人工评分，并调用AI语义批改
        if QuestionTypeEnum.is_subjective(question.type):
            if not student_ans:
                answer.needs_manual_grade = False
                answer.is_correct = False
                answer.score = 0
                continue
            answer.needs_manual_grade = True
            try:
                result = ai_client.grade_answer(question.content, question.answer, student_ans)
                data = json.loads(result)
                answer.is_correct = data.get('is_correct', False)
                # AI 返回 0-100 百分比，clamp 到 [0, 100] 防止异常值，再换算题目满分
                ratio = max(0.0, min(float(data.get('score', 0) or 0), 100.0)) / 100.0
                answer.score = round(ratio * exam_question.score, 2)
                earned_score += answer.score
            except Exception:
                # AI 调用失败，主观题先给 0 分，等人工评分
                answer.is_correct = False
                answer.score = 0
            continue

        # ── 客观题：本地比对（多选 partial 规则由 exam_engine.check_objective 统一实现）──
        is_correct, score_ratio = check_objective(question.type, student_ans, correct_ans, rule)
        answer.is_correct = is_correct
        answer.score = round(exam_question.score * score_ratio, 2)
        earned_score += answer.score

    session.commit()
    return earned_score, total_score

def ai_generate_analysis(session, question_id: int, student_answer: str, doubt: str = None,
                         question_content: str = None):
    """生成单题解析。

    session: SQLAlchemy Session（调用方传 db.session）。
    doubt 从路由一路透传到 prompt（v7.20 修前它是被收下但不用的）；
    无 question_id 时可只给 question_content（拍题提问），过去这种入参会得到空解析。
    """
    content, answer = question_content, ''
    if question_id:
        question = session.get(Question, question_id)
        if not question:
            raise ValueError("题目不存在")
        content = question.content
        answer = question.answer or ''
    if not (content or '').strip():
        raise ValueError("缺少题目内容，无法生成解析")

    return ai_client.generate_analysis(content, answer, student_answer, doubt=doubt)


# ── 三期：AI 生成路径骨架 / AI 学习助手对话 ──────────────────────────

_EDGE_RELATIONS = ('prerequisite', 'related', 'derived')


def ai_generate_path_skeleton(session, major_id: int, title: str, chapter_ids: list,
                              description: str = None, estimated_minutes: int = 30,
                              creator_id: int = None, learning_goal: str = None,
                              start_date=None, target_end_date=None):
    """AI 生成学习路径骨架：按章节拆解知识点 + 依赖边 + 推荐顺序，落库为草稿路径。

    session: SQLAlchemy Session（调用方传 db.session）。
    返回 (path, stats)：stats 含 kp_created/kp_existing/edges_created/nodes_created。
    知识点按 (chapter_id, name) 幂等 upsert：已存在直接复用，不重复创建。
    """
    major = session.get(Major, major_id)
    if not major:
        raise ValueError("专业不存在")
    chapters = [c for c in (session.get(Chapter, cid) for cid in chapter_ids) if c]
    if not chapters:
        raise ValueError("请至少选择一个有效章节")

    chapter_brief = "\n".join(
        f"{i}. 章节「{ch.name}」（所属课程：{ch.course.name if ch.course else '未知'}）"
        for i, ch in enumerate(chapters, 1)
    )
    prompt = f"""请为{major.name}专业设计一条学习路径的知识骨架，覆盖以下章节：
{chapter_brief}

要求：
1. 每个章节拆解 3~6 个核心知识点，知识点名称在整条路径内必须唯一、简洁（不超过20字）
2. 标注知识点难度（easy/medium/hard）、章内顺序 order_num（从1开始）、所属章节下标 chapter_index（从0开始，对应上面章节编号-1）
3. 给出知识点之间的依赖关系边，relation_type 只能是 prerequisite（先学）/ related（关联）/ derived（衍生）
4. 给出推荐学习顺序 node_order：按学习先后排列的知识点名称列表
5. description 用一句话说明该知识点学什么

仅输出标准 JSON 对象，禁止任何多余文字、markdown、注释：
{{
    "knowledge_points": [
        {{"name": "知识点名", "description": "一句话说明", "difficulty": "easy", "chapter_index": 0, "order_num": 1}}
    ],
    "edges": [
        {{"source_name": "前置知识点名", "target_name": "后继知识点名", "relation_type": "prerequisite"}}
    ],
    "node_order": ["知识点名1", "知识点名2"]
}}"""

    system = "你是课程设计专家，只输出标准JSON，不要多余文字、标题、注释、换行说明"
    logger.info(f"AI generating path skeleton for major {major.name}, chapters={chapter_ids}")
    try:
        raw = ai_client.generate_json(system, prompt, temp=0.5, max_tok=4000)
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.error(f"AI path skeleton returned invalid JSON: {str(e)}", exc_info=True)
        raise Exception("AI返回内容不是有效JSON，请重试")
    except Exception:
        logger.exception("AI 生成路径骨架失败")
        raise

    if not isinstance(data, dict):
        raise Exception("AI返回结构不符合预期，请重试")

    # 1) 知识点幂等 upsert：按 (chapter_id, name) 查重，存在复用、不存在新建
    name_to_kp = {}
    stats = {'kp_created': 0, 'kp_existing': 0, 'edges_created': 0, 'nodes_created': 0}
    for item in data.get('knowledge_points') or []:
        name = str(item.get('name') or '').strip()[:80]
        if not name:
            continue
        idx = item.get('chapter_index')
        chapter = chapters[idx] if isinstance(idx, int) and 0 <= idx < len(chapters) else chapters[0]
        difficulty = item.get('difficulty') if item.get('difficulty') in ('easy', 'medium', 'hard') else 'easy'
        try:
            order_num = max(0, int(item.get('order_num') or 0))
        except (TypeError, ValueError):
            order_num = 0
        kp = KnowledgePoint.query.filter_by(chapter_id=chapter.id, name=name).first()
        if kp:
            stats['kp_existing'] += 1
        else:
            kp = KnowledgePoint(
                chapter_id=chapter.id, name=name,
                description=(str(item.get('description') or '').strip() or None),
                order_num=order_num, difficulty=difficulty,
            )
            session.add(kp)
            session.flush()  # 立即拿 id，供建边与建节点使用
            stats['kp_created'] += 1
        name_to_kp[name] = kp

    # 2) 依赖边：名称映射回 id，跳过缺失/自环/重复
    for e in data.get('edges') or []:
        src = name_to_kp.get(str(e.get('source_name') or '').strip())
        dst = name_to_kp.get(str(e.get('target_name') or '').strip())
        if not src or not dst or src.id == dst.id:
            continue
        relation = e.get('relation_type') if e.get('relation_type') in _EDGE_RELATIONS else 'related'
        exists = KnowledgeEdge.query.filter_by(
            source_id=src.id, target_id=dst.id, relation_type=relation).first()
        if exists:
            continue
        session.add(KnowledgeEdge(source_id=src.id, target_id=dst.id, relation_type=relation, weight=1.0))
        stats['edges_created'] += 1

    # 3) 创建草稿路径：同 major+title 撞唯一约束时自动升版本
    version = 'v1'
    while session.query(LearningPath.id).filter_by(
            major_id=major_id, title=title, version=version).first():
        num = int(version[1:]) + 1
        version = f'v{num}'
    path = LearningPath(
        major_id=major_id, title=title, description=description,
        learning_goal=learning_goal,
        start_date=start_date, target_end_date=target_end_date,
        difficulty='medium', version=version, creator_id=creator_id,
    )

    # 4) 按 node_order 生成节点序列；node_order 缺失时按创建顺序兜底
    ordered_names = [str(n).strip() for n in (data.get('node_order') or [])]
    ordered_kps = [name_to_kp[n] for n in ordered_names if n in name_to_kp]
    for name, kp in name_to_kp.items():
        if kp not in ordered_kps:
            ordered_kps.append(kp)

    session.add(path)
    session.flush()
    for i, kp in enumerate(ordered_kps, 1):
        session.add(LearningPathNode(
            path_id=path.id, node_type='knowledge_point',
            knowledge_point_id=kp.id, chapter_id=kp.chapter_id,
            order_num=i, role='core', estimated_minutes=estimated_minutes,
        ))
        stats['nodes_created'] += 1

    session.commit()
    logger.info(f"Path skeleton created: path={path.id}, stats={stats}")
    return path, stats


def ai_chat_reply(session, messages: list, context: str = None):
    """AI 学习助手多轮对话（服务端无状态，历史由前端持有）。

    本函数不读写库；会话留痕由路由补（v7.20 起流式与非流式回退两条路径都会把本轮
    写进 ai_chat_conversation/ai_chat_message），所以「无状态」指的是不靠服务端历史
    重放，而不是这一轮说完就丢。

    session: SQLAlchemy Session（调用方传 db.session，本函数不直接读写库）。
    messages: [{'role': 'user'|'assistant', 'content': str}]，服务端截取最近12条防超长。
    context: 页面背景摘要（前端按所在页面拼接），注入 system 提升建议针对性。
    返回纯文本回复。
    """
    system = (
        "你是「为学空间」学习平台的 AI 学习助手，擅长讲解知识点、分析错题错因、"
        "规划学习路径和给出复习建议。要求：用简体中文回答；友好耐心、结构清晰（可分点）；"
        "控制在300字以内；只讨论与学习相关的话题，拒绝提供任何考试作弊帮助。"
    )
    if context:
        system += f"\n学生当前所在的页面背景：{context}"

    cleaned = [
        {'role': m['role'], 'content': str(m.get('content') or '').strip()}
        for m in messages
        if isinstance(m, dict) and m.get('role') in ('user', 'assistant')
        and str(m.get('content') or '').strip()
    ][-12:]
    if not cleaned:
        raise ValueError("对话内容为空")

    return ai_client.chat([{'role': 'system', 'content': system}] + cleaned)


_CHAT_SYSTEM = (
    "你是「为学空间」学习平台的 AI 学习助手，擅长讲解知识点、分析错题错因、"
    "规划学习路径和给出复习建议。要求：用简体中文回答；友好耐心、结构清晰（可分点）；"
    "控制在300字以内；只讨论与学习相关的话题，拒绝提供任何考试作弊帮助。"
)


def build_chat_system(context: str = None) -> str:
    """拼装学习助手 system 提示（流式/非流式共用）"""
    return _CHAT_SYSTEM + (f"\n学生当前所在的页面背景：{context}" if context else "")


def chat_stream_iter(messages: list, system: str):
    """流式对话生成器：逐块 yield 增量文本；AI 失败时 yield 降级提示后正常结束。

    messages: [{'role': 'user'|'assistant', 'content': str}] 历史（不含 system）。
    调用方负责持久化聚合后的完整回复（是否降级看首块前缀标记）。
    """
    try:
        yielded = False
        for delta in ai_client.chat_stream([{'role': 'system', 'content': system}] + messages):
            yielded = True
            yield delta
        if not yielded:
            yield from _degraded_chat_iter(system, messages)
    except Exception:
        logger.exception('AI 流式对话失败，降级规则回复')
        yield from _degraded_chat_iter(system, messages)


def _degraded_chat_iter(system: str, messages: list):
    """AI 不可用时的规则化降级回复：明确告知降级，不误导学生"""
    last_q = next((m['content'] for m in reversed(messages) if m.get('role') == 'user'), '')
    text = (
        "【AI 服务暂不可用，以下为系统自动建议】\n"
        f"关于「{last_q[:40]}」的建议：\n"
        "1. 先到错题本回顾相关错题，用解析理解正确思路；\n"
        "2. 在自由刷题中针对同名知识点练习 5~10 题验证掌握；\n"
        "3. 若仍困惑，可预约向老师请教并整理到学习笔记。\n"
        "稍后 AI 恢复后可重新提问获得针对性讲解。"
    )
    yield text


def ai_analyze_wrong_answer(session, question, wrong_answer: str, wrong_count: int) -> str:
    """错题逐题 AI 归因分析：诊断错因并给改进建议，返回纯文本。

    session: SQLAlchemy Session（调用方传 db.session，本函数不读写库）。
    异常抛 Exception，由调用方降级规则建议。
    """
    options = ''
    try:
        if question.options:
            opts = json.loads(question.options) if isinstance(question.options, str) else question.options
            options = '\n'.join(f"{chr(65 + i)}. {o}" for i, o in enumerate(opts[:8]))
    except Exception:
        options = str(question.options or '')[:500]
    system = (
        "你是错题诊断专家。用简体中文分析学生错因并给出改进建议。要求："
        "1) 先判断学生答案反映的具体错因（概念混淆/审题疏漏/计算失误/方法不会等），"
        "结合干扰项特征推测思路偏差；2) 用一两句话点破本题考点与正确思路；"
        "3) 给出 1~2 条可执行的后续行动建议。总字数 150 字以内，"
        "直接输出正文，不要标题、不要前缀、不要 markdown。"
    )
    option_line = f"选项：\n{options}" if options else ''
    prompt = (
        f"题目：{question.content}\n"
        f"{option_line}\n"
        f"正确答案：{question.answer}\n"
        f"学生答案：{wrong_answer or '（未作答）'}\n"
        f"该题累计答错：{wrong_count} 次"
    )
    return ai_client.chat([{'role': 'system', 'content': system},
                           {'role': 'user', 'content': prompt}], temp=0.4, max_tok=600)


def ai_explain_topic(session, topic: str, kp_hint: str = None) -> str:
    """知识点即问即讲：生成结构化讲解卡内容，返回纯文本 markdown。

    session: SQLAlchemy Session（本函数不读写库）。
    kp_hint: 可选的库内知识点描述，帮 AI 对齐术语体系。
    """
    system = (
        "你是精讲老师。为学生制作一张知识点讲解卡，用简体中文 markdown，结构："
        "## 一句话说清楚（本质定义）；## 为什么重要（在专业体系中的位置）；"
        "## 核心要点（3~5 条，关键公式/术语用 **加粗**）；## 典型例子（1 个，贴近学生专业）；"
        "## 易错提醒（1~2 条）。总字数 400 字以内，只输出卡片正文。"
    )
    prompt = f"讲解主题：{topic}"
    if kp_hint:
        prompt += f"\n（课程体系中该知识点的定位：{kp_hint}）"
    return ai_client.chat([{'role': 'system', 'content': system},
                           {'role': 'user', 'content': prompt}], temp=0.5, max_tok=1200)


def ai_polish_note(session, kp_name: str, note_text: str):
    """AI 润色/提炼个人知识点笔记：保留木意、结构化、纠正表述，返回纯文本。

    session: SQLAlchemy Session（调用方传 db.session，本函数不直接读写库）。
    """
    if not (note_text or '').strip():
        raise ValueError("笔记内容为空")
    system = (
        "你是学习笔记整理助手。把学生写的知识点笔记润色得更清晰、准确、结构化，"
        "保留原意与关键术语，修正错别字与概念表述，适当分点。用简体中文，"
        f"围绕知识点「{kp_name}」。只输出润色后的笔记正文，不要额外解释、标题或前缀。"
    )
    user_msg = (note_text or '').strip()[:4000]
    return ai_client.chat([{'role': 'system', 'content': system},
                           {'role': 'user', 'content': user_msg}], temp=0.5, max_tok=1200)


def ai_suggest_daily_tasks(session, context_text: str):
    """AI 生成每日学习任务建议：根据今日学习状态快照输出 3~5 条可执行任务。

    session: SQLAlchemy Session（调用方传 db.session，本函数不直接读写库）。
    context_text: 调用方聚合的用户现状描述（到期复习/待办计划/路径节点/薄弱项等）。
    返回任务标题字符串列表；输出异常抛 ValueError，由调用方降级为规则建议。
    """
    if not (context_text or '').strip():
        raise ValueError("学习状态快照为空")
    system = (
        "你是学习规划助手。根据学生今日学习状态，给出 3~5 条具体可执行的每日学习任务建议。"
        "要求：每条不超过 30 字、动词开头、可量化（题数/时长/知识点名）；"
        "优先覆盖：到期复习、薄弱知识点巩固、学习路径推进、计划待办。"
        "只讨论学习相关内容。仅输出标准 JSON 字符串数组，禁止多余文字："
        '["完成 10 道到期复习题", "学习路径节点「XXX」"]'
    )
    raw = ai_client.generate_json(system, context_text.strip()[:2000], temp=0.6, max_tok=600)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.error(f"AI daily task suggestions returned invalid JSON: {raw[:200]}")
        raise ValueError("AI 建议输出格式异常")
    if not isinstance(data, list):
        raise ValueError("AI 建议输出结构异常")
    out = [str(x).strip()[:200] for x in data if str(x or '').strip()]
    if not out:
        raise ValueError("AI 未返回有效建议")
    return out[:5]


def ai_suggest_plan_tasks(session, goal_text: str, kp_lines: str, days: int, allowed_kp_ids=None):
    """AI 拆解学习目标为学习计划任务清单（4~8 条）。

    session: SQLAlchemy Session（本函数不直接读写库）。
    goal_text: 计划标题+目标描述；kp_lines: 可用知识点 "id|名称" 多行文本（可为空）；
    days: 计划周期天数；allowed_kp_ids: 允许引用的知识点 id 集合（防幻觉）。
    返回任务 dict 列表（含 due_day 第几天）；输出异常抛 ValueError，由调用方降级规则拆解。
    """
    if not (goal_text or '').strip():
        raise ValueError("计划目标为空")
    days = max(1, min(int(days or 14), 365))
    allowed_kp_ids = set(allowed_kp_ids or [])
    system = (
        "你是学习规划助手。把学生的学习目标拆解成 4~8 个按时间递进、可执行的任务。要求："
        "task_type 只能取 knowledge_point（学某个知识点）/ practice（刷题）/ custom（其他，如看书/整理笔记）；"
        "knowledge_point_id 只能来自给定知识点列表，没有合适项则置 null；"
        "任务按周期均匀分布，due_day 为第几天完成（1~"
        f"{days}的整数，递增）；estimated_minutes 为单次投入时长(10~180)。"
        "只讨论学习相关内容。仅输出标准 JSON 数组，禁止多余文字："
        '[{"title":"掌握「栈与队列」并配套练习","task_type":"knowledge_point",'
        '"knowledge_point_id":12,"question_count":5,"estimated_minutes":45,"due_day":3}]'
    )
    prompt = (f"学习目标：{goal_text.strip()[:1000]}\n计划周期：{days} 天内完成\n"
              f"可用知识点（格式 id|名称）：\n{(kp_lines or '（无）')[:1500]}\n请输出任务拆解 JSON 数组。")
    raw = ai_client.generate_json(system, prompt, temp=0.5, max_tok=1500)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.error(f"AI plan tasks returned invalid JSON: {raw[:200]}")
        raise ValueError("AI 拆解输出格式异常")
    if not isinstance(data, list) or not data:
        raise ValueError("AI 拆解输出结构异常")
    out = []
    for item in data[:8]:
        if not isinstance(item, dict):
            continue
        title = str(item.get('title') or '').strip()[:200]
        if not title:
            continue
        ttype = item.get('task_type') if item.get('task_type') in ('knowledge_point', 'practice', 'custom') else 'custom'
        try:
            kp_id = int(item.get('knowledge_point_id')) if item.get('knowledge_point_id') else None
        except (TypeError, ValueError):
            kp_id = None
        if kp_id not in allowed_kp_ids:
            kp_id = None
        if ttype == 'knowledge_point' and kp_id is None:
            ttype = 'custom'   # 无有效知识点Id时降为自定义，避免前端展示断层
        def _clip(v, lo, hi, default=None):
            try:
                v = int(v)
            except (TypeError, ValueError):
                return default
            return max(lo, min(v, hi))
        try:
            due_day = max(1, min(int(item.get('due_day') or 0), days)) or None
        except (TypeError, ValueError):
            due_day = None
        out.append({'title': title, 'task_type': ttype, 'knowledge_point_id': kp_id,
                    'question_count': _clip(item.get('question_count'), 1, 50) if ttype == 'practice' else (_clip(item.get('question_count'), 1, 50, 5) if ttype == 'knowledge_point' else None),
                    'estimated_minutes': _clip(item.get('estimated_minutes'), 5, 240, 45),
                    'due_day': due_day})
    if not out:
        raise ValueError("AI 未返回有效任务")
    return out


# ── v4.5 多形态 AI 学习资料生成 ────────────────────────────────────

MATERIAL_TEMPLATES = {
    'video_script': (
        "你是学习视频文案策划。基于以下知识点制作一段 3-6 分钟短教学视频的完整素材包，用 markdown 输出：\n"
        "1) 口播文案（口语化、[画面]/[口播]分段）；2) 字幕文本（按句拆行）；\n"
        "3) 分镜脚本表（镜号/画面描述/口播词/时长）；4) 知识点总结（≤5 条要点）；\n"
        "5) 随堂小题（3 道选择题附答案解析）。\n学科：{subject}；难度：{difficulty}。\n知识点：{prompt}"
    ),
    'mindmap': (
        "你是知识体系梳理专家。基于以下知识点输出：\n"
        "第一部分：完整讲义正文（可直接阅读学习的知识点内容，含概念定义/原理剖析/"
        "案例讲解/易错点/总结/课后习题 5 道带答案，要求展开到具体定义、公式、推导与"
        "例题，不得只写学习建议或时间规划）；\n"
        "第二部分：一个 ```mermaid 代码块的 mindmap 思维导图，层级不少于 3 层。\n"
        "学科：{subject}；难度：{difficulty}。\n知识点：{prompt}"
    ),
    'lesson_plan': (
        "你是资深教师的教学设计助手。基于以下知识点撰写一份可直接拿去上课的完整教案，"
        "按 1 课时（45 分钟）设计，用 markdown 输出，各节标题用二级标题：\n"
        "一、教学基本信息（课题/学科/适用难度/课时/课型）；\n"
        "二、学情分析（学生已有基础、可能存在的认知障碍）；\n"
        "三、教学目标（知识、能力、素养三个维度，每条都要可观测可评价）；\n"
        "四、教学重点与难点（各 1-3 条，并逐条给出突破策略）；\n"
        "五、教学准备（教具、素材、环境）；\n"
        "六、教学过程（markdown 表格，列：环节｜时间｜教师活动｜学生活动｜设计意图，"
        "至少包含导入/新授/例题示范/课堂练习/小结/作业布置 6 个环节，各段时间合计 45 分钟，"
        "教师活动要写到具体提问与原话示例，不能只写“讲解概念”这类空话）；\n"
        "七、板书设计（用代码块给出结构化板书骨架）；\n"
        "八、作业布置（分层：基础/提高/拓展，各 1-2 题）；\n"
        "九、教学反思（预设 3 个课堂观察点与对应改进方向）。\n"
        "学科：{subject}；难度：{difficulty}。\n知识点：{prompt}"
    ),
    'lecture': (
        "你是学习讲义撰写专家。基于以下知识点撰写一份完整详细、可直接阅读学习的讲义，"
        "用 markdown 输出，各节标题用二级标题：\n"
        "一、学习目标（3-5 条，每条指向具体知识点，可自检）；\n"
        "二、概念定义（给出本知识点的本质定义与术语解释，定义要完整可直接引用，"
        "不能只写「参见教材」）；\n"
        "三、原理剖析（为什么成立：逐步给出推导/机制/适用条件，涉及公式要逐符号说明）；\n"
        "四、案例讲解（2-3 个具体例题或应用场景，每题给出完整题干、逐步解答与结论，"
        "不能只罗列「可以举的例子类型」）；\n"
        "五、易错点（3-5 条常见误区，逐条给出错误写法与正确写法对照）；\n"
        "六、本讲小结（5 条以内要点回顾，每条是具体知识结论而非学习方法）；\n"
        "七、课后习题（5 道，附标准答案与解析）。\n"
        "注意：这是知识内容讲义本身，不是学习建议、时间计划或参考资料清单，"
        "不得输出「建议如何学/何时复习/推荐书目」这类元内容。\n"
        "学科：{subject}；难度：{difficulty}。\n知识点：{prompt}"
    ),
    'summary': (
        "把以下知识点提炼为不超过 300 字的高浓度总结，结构化分点，关键术语加粗。\n"
        "学科：{subject}；难度：{difficulty}。\n知识点：{prompt}"
    ),
    'quiz': (
        "你是命题专家。基于以下知识点出 5 道练习题（4 单选 + 1 问答），内容必须针对"
        "具体知识点，且逐行严格按下面的固定纯文本格式输出（行首不要加粗号/列表符号/"
        "表格，程序要按行解析入库）：\n"
        "题号行：第N题【题型】难度：简单|中等|困难（题型限用题库中文名单：单选题/"
        "多选题/填空题/判断题/问答题，三个部分写在同一行）；\n"
        "题干：题号行下面另起行书写，可多行；\n"
        "选项：选择类每题 4 行，行首依次是 A. B. C. D.（后接选项内容）；\n"
        "答案行：答案：（单选填一个字母，多选填连写字母如 ABD，判断填 对/错，"
        "填空/问答写具体内容）；\n"
        "解析行：解析：（完整说明为什么是这个答案）；\n"
        "知识点行：知识点：逗号分隔（取自给定知识点名称）。\n"
        "每题重复上述块，题与题之间空一行。不得输出「答题说明/学习建议」这类元内容。\n"
        "学科：{subject}；难度：{difficulty}。\n知识点：{prompt}"
    ),
}

MATERIAL_KIND_NAMES = {
    'video_script': '视频脚本包', 'mindmap': '讲义+思维导图', 'lecture': '结构化讲义',
    'summary': '高浓度摘要', 'quiz': '练习题集', 'lesson_plan': '教案（教学设计）',
}

# 手写资料不在 AI 模板表内（`MATERIAL_TEMPLATES` 与 `MATERIAL_KIND_NAMES` 的键集
# 一致性由 tests/test_material_batch.py 钉住，不能往里加 manual），但它是合法入库
# 形态且有自己的用户可见名，展示名单独补这一档。
MATERIAL_KIND_EXTRA_NAMES = {'manual': '手写资料'}


def material_kind_name(kind):
    """形态码 -> 中文名（单一事实源）：AI 模板名 + 手写档，未知回落「学习文档」。

    v7.45 起随资料行下发 `kind_name`，前端不再各自内置短名表（曾有 3 份副本，
    写的「讲义+导图 / 摘要 / 视频脚本」与本表全名不一致）。
    """
    return (MATERIAL_KIND_NAMES.get(kind) or MATERIAL_KIND_EXTRA_NAMES.get(kind)
            or '学习文档')


# 教案的骨架与讲义不同：缺的是“怎么教”的环节设计，不是知识展开，故单独给降级大纲
_DEGRADED_LESSON_PLAN = (
    "【AI 服务暂不可用】以下为系统生成的教案框架，可稍后重新生成完整内容。\n\n"
    "# {prompt} · 教案\n\n"
    "## 教学基本信息\n（课题/{subject}/难度/1 课时 45 分钟/新授课）\n\n"
    "## 学情分析\n（已有基础、可能的认知障碍）\n\n"
    "## 教学目标\n（知识、能力、素养三维，每条可观测可评价）\n\n"
    "## 教学重点与难点\n（各 1-3 条，并给出突破策略）\n\n"
    "## 教学准备\n（教具、素材、环境）\n\n"
    "## 教学过程\n\n"
    "| 环节 | 时间 | 教师活动 | 学生活动 | 设计意图 |\n"
    "| --- | --- | --- | --- | --- |\n"
    "| 导入 | 5 分钟 |  |  |  |\n"
    "| 新授 | 15 分钟 |  |  |  |\n"
    "| 例题示范 | 8 分钟 |  |  |  |\n"
    "| 课堂练习 | 10 分钟 |  |  |  |\n"
    "| 小结 | 4 分钟 |  |  |  |\n"
    "| 作业布置 | 3 分钟 |  |  |  |\n\n"
    "## 板书设计\n```\n（此处写结构化板书骨架）\n```\n\n"
    "## 作业布置\n（分层：基础/提高/拓展，各 1-2 题）\n\n"
    "## 教学反思\n（预设 3 个课堂观察点与改进方向）\n"
)


def _degraded_material(kind, prompt, subject, difficulty):
    """AI 不可用时的降级框架大纲（对齐项目降级哲学，首行标注来源）"""
    name = MATERIAL_KIND_NAMES.get(kind, '学习资料')
    if kind == 'lesson_plan':
        return _DEGRADED_LESSON_PLAN.format(prompt=prompt, subject=subject or '本专业')
    return (
        "【AI 服务暂不可用】以下为系统生成的讲义框架大纲（知识点展开骨架，非学习建议"
        "或计划），可稍后重新生成完整内容。\n\n"
        f"# {prompt} · {name}\n\n"
        "## 学习目标\n（3-5 条，每条指向具体知识点、可自检）\n\n"
        "## 概念定义\n（是什么：用一句话给出本质定义，再展开术语解释）\n\n"
        "## 原理剖析\n（为什么成立：推导/机制/适用条件）\n\n"
        "## 典型案例\n（怎么用：结合{subject}场景的 1-2 个例子，含题干与逐步解答）\n\n"
        "## 易错提醒\n（常见误区，错误写法与正确写法对照）\n\n"
        "## 本讲小结\n（3-5 条具体知识结论）\n\n"
        "## 课后习题\n（5 道，附标准答案与解析）\n"
    ).replace('{subject}', subject or '本专业')


def ai_generate_material(session, prompt: str, kind: str = 'lecture',
                         subject: str = None, difficulty: str = None):
    """生成一份学习资料 markdown。返回 (content, degraded)；AI 失败降级为框架大纲。

    session: SQLAlchemy Session（本函数不读写库，与同类函数签名保持一致）。
    """
    tpl = MATERIAL_TEMPLATES.get(kind)
    if not tpl:
        raise ValueError("未知资料类型：" + str(kind))
    text = tpl.format(prompt=prompt.strip()[:500], subject=subject or '通用',
                      difficulty=difficulty or '常规')
    try:
        content = ai_client.chat(
            [{'role': 'system', 'content': '你是面向高校师生的自学习平台内容生成助手，用简体中文 markdown 输出，结构清晰。'},
             {'role': 'user', 'content': text}],
            temp=0.6, max_tok=4000,
            # 长文档专用超时：这类产出动辄几千字，沿用全局 60s 会每次超时→每次降级，
            # 而降级在队列里算 done（不重跑），用户永远只能拿到框架大纲。
            timeout=int(getattr(Config, 'AI_DOC_TIMEOUT', 180)))
        if content and content.strip():
            return content.strip(), False
    except Exception as e:
        logger.warning(f"ai_generate_material degraded: {e}")
    return _degraded_material(kind, prompt, subject, difficulty), True


def ai_decide_material_kind(session, prompt: str) -> str:
    """AI 判断知识点体量：零散单一概念→video_script，体系性专题→mindmap。失败默认 mindmap。"""
    rule = (
        "判断以下知识点描述属于哪种体量，只输出一个 JSON："
        '{"kind":"small"或"system"}。规则：零散、简短、单一概念、3-6 分钟能讲完→small；'
        "章节、模块、多关联知识点的体系性主题→system。只输出 JSON。\n"
        f"知识点：{(prompt or '')[:300]}"
    )
    try:
        content = ai_client.chat([{'role': 'user', 'content': rule}], temp=0.1, max_tok=64)
        obj = json.loads(clean_json_text(content))
        return 'video_script' if obj.get('kind') == 'small' else 'mindmap'
    except Exception as e:
        logger.warning(f"ai_decide_material_kind fallback to mindmap: {e}")
        return 'mindmap'


# ── v7.19 学习心得：按真实学习数据起三段初稿 ──────────────────────

_INSIGHT_SYSTEM = (
    "你是高校学习方法教练，负责把学生一段周期内的真实学习数据整理成复盘初稿。"
    "只依据给出的数据说话，绝不编造没出现的数字、书名、分数或事件；数据单薄时就把"
    "该段写成引导式提问（帮学生想起该写什么），而不是编内容充数。用简体中文，口语、"
    "具体、可执行，不写「收获颇丰」「受益匪浅」这类空话。"
)


def _degraded_insight(facts: str) -> dict:
    """AI 不可用时的初稿替身：把真实数据原样列在对应段下，留出待填写位。

    键固定用英文字段名（gains/summary/reflection），与 study_insight 列名同构，
    前端拿到降级体与拿到真初稿走同一段回填代码。"""
    return {
        'title': '这段时间的学习复盘',
        'gains': (
            '（先照下面的数据写事实，再写你自己的感受）\n\n本周期数据：\n' + facts +
            '\n\n- 做对题最多的那一类，是因为哪一步做对了？\n- 哪一次学进去之后你是真的「懂了」？'),
        'summary': (
            '（用三五句话把这段周期概括成一句人话）\n\n- 我这段时间主要在啃：\n'
            '- 真正掌握的是：\n- 还只是「看过」没「会用」的是：'),
        'reflection': (
            '（写一个下个周期可以真去做的小动作，而不是「再接再厉」）\n\n'
            '- 哪个环节在拖我：\n- 下周期只改一件事，改哪件：\n- 改完拿什么判断生效了：'),
    }


def ai_generate_insight_draft(session, facts: str, focus: str = None):
    """依据一段周期的学习数据生成心得初稿。返回 (draft_dict, degraded)。

    facts: 调用方拼好的数据摘要（纯文本，已含题量/正确率/打卡/任务/薄弱知识点等）。
    focus: 用户自填的关注点（可选，如「这周卡在矩阵那部分」）。

    不写库：只出初稿供用户编辑后自己保存，AI 失败也不报错而给可填写的框架（同
    ai_generate_material 的降级哲学）——心得的价值在用户自己写，AI 只负责开头。
    """
    facts = (facts or '').strip()[:2000]
    if not facts:
        raise ValueError("没有可用的学习数据，无需生成初稿")
    prompt = (
        "请根据下面的学习数据，写一份学习心得初稿，只输出一个 JSON，键固定为英文：\n"
        + '\n'.join(f'  {k}  —— {v}' for k, v in INSIGHT_SECTION_LABELS.items())
        + "\n外加 title（不超过 20 字的标题）。三段各 120–260 字，用 markdown（可用列表/加粗）。\n"
        "要求：\n"
        f"- {INSIGHT_SECTION_LABELS['gains']}：写具体收获，引用数据里的真实数字；\n"
        f"- {INSIGHT_SECTION_LABELS['summary']}：把这段周期概括成可回看的结论，点出尚欠的部分；\n"
        f"- {INSIGHT_SECTION_LABELS['reflection']}：只写下一步可执行的动作与创造（拆题、编口诀、"
        "给同学讲、自己出题等），不写鼓励空话。\n"
        + (f"\n学生自述的关注点：{focus.strip()[:200]}\n" if focus else '')
        + "\n学习数据：\n" + facts + "\n\n只输出 JSON。"
    )
    try:
        raw = ai_client.generate_json(_INSIGHT_SYSTEM, prompt, temp=0.6, max_tok=2000,
                                      # 与长文档同档：2000 token 的三段产出沿用 60s 默认值会次次掐断
                                      timeout=int(getattr(Config, 'AI_DOC_TIMEOUT', 180)))
        obj = json.loads(clean_json_text(raw))
        draft = {
            'title': str(obj.get('title') or '').strip()[:60] or '这段时间的学习复盘',
        }
        # 模型常把中文段名当键返回（提示词里就是中文），故两种键都接，统一归到英文字段名
        for key, label in INSIGHT_SECTION_LABELS.items():
            text = str(obj.get(key) or obj.get(label) or '').strip()
            if text:
                draft[key] = text[:4000]
        if any(k in draft for k in INSIGHT_SECTION_LABELS):
            return draft, False
        logger.warning('ai_generate_insight_draft 返回体里没有三段字段，降级为可填写框架')
    except Exception as e:
        logger.warning(f'ai_generate_insight_draft degraded: {e}')
    return _degraded_insight(facts), True


# ── v7.37 学习架构 AI 规划 / 体检 ─────────────────────────────────
# 规划仓库面向「不知道怎么规划」的人：AI 只产出阶段骨架（目标/产出/时长），
# 不写具体知识点讲义；所有结果都先回填编辑器让人改，绝不直接落库。

_FRAMEWORK_STAGE_HINT = (
    '阶段说明只写「目标 / 重点 / 产出 / 检查点」，禁止写具体知识点讲解或题目正文；'
)


def _clamp_minutes(value, default=600):
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(30, min(6000, v))


def _normalize_stage_list(raw, fallback_minutes=600):
    out = []
    if not isinstance(raw, list):
        return out
    for item in raw[:10]:
        if isinstance(item, str):
            title = item.strip()
            content = ''
            minutes = fallback_minutes
            required = True
        elif isinstance(item, dict):
            title = str(item.get('title') or '').strip()
            content = str(item.get('content') or '').strip()
            minutes = _clamp_minutes(item.get('estimated_minutes'), fallback_minutes)
            required = item.get('required') is not False
        else:
            continue
        title = title[:200]
        if not title:
            continue
        out.append({
            'title': title,
            'content': content[:1000],
            'estimated_minutes': minutes,
            'required': bool(required),
        })
    return out


def _rule_framework(subject, level, weeks, weekly_hours, goal):
    """AI 不可用时的确定性骨架：按 28/30/20/14/8 分配总时长，保证功能不断。"""
    total_hours = max(1, int(weeks) * int(weekly_hours))
    total_minutes = total_hours * 60
    presets = [
        ('基础梳理', 0.28, '目标：完成一轮通读，建立知识地图。\n产出：章节框架笔记、术语表。', True),
        ('专项突破', 0.30, '目标：按薄弱模块分专题练习，逐项过关。\n产出：错题清单、解题模板。', True),
        ('综合训练', 0.20, '目标：混合题型训练，提升迁移与速度。\n产出：限时训练记录与复盘。', True),
        ('真题冲刺', 0.14, '目标：按真实考试节奏做真题，训练时间分配。\n产出：真题得分记录。', True),
        ('查漏复盘', 0.08, '目标：回炉高频错题，形成个人易错点清单。\n产出：阶段复盘与下一步计划。', False),
    ]
    stages = []
    for idx, (name, weight, content, required) in enumerate(presets, start=1):
        minutes = max(30, int(round(total_minutes * weight / 5) * 5))
        stages.append({
            'title': f'第{idx}阶段 · {name}',
            'content': content,
            'estimated_minutes': minutes,
            'required': required,
        })
    basis = f'{level}，' if level else ''
    target = f'目标：{goal}。' if goal else ''
    return {
        'title': f'{subject}学习架构',
        'description': f'面向{basis}{weeks} 周、每周 {weekly_hours} 小时的阶段骨架。{target}',
        'target_hours': total_hours,
        'stages': stages,
    }


def ai_draft_framework(session, *, subject, category_label, level='', weeks=8,
                       weekly_hours=10, goal='', extra=''):
    """AI 生成学习架构骨架。返回 (draft, source)，source 为 ai/rule。

    draft: {title, description, target_hours, stages:[{title,content,estimated_minutes,required}]}
    以阶段骨架为边界：不生成的课程/知识点绑定，避免把「规划」做成「代写讲义」。
    """
    subject = (subject or '').strip()[:60]
    if not subject:
        raise ValueError('请先填写学科或学习主题')
    weeks = max(1, min(int(weeks or 8), 104))
    weekly_hours = max(1, min(int(weekly_hours or 10), 60))
    total_hours = weeks * weekly_hours
    system = (
        '你是学习规划顾问。请为学生产出可直接执行的学习阶段骨架。'
        + _FRAMEWORK_STAGE_HINT
        + '输出简体中文 JSON 对象，禁止 markdown 与多余文字。'
    )
    prompt = (
        f'学习主题：{subject}\n学段/场景：{category_label or "自学"}\n'
        f'当前基础：{level or "未说明"}\n目标：{goal or "系统掌握并完成阶段学习"}\n'
        f'周期：{weeks} 周，每周投入 {weekly_hours} 小时（合计约 {total_hours} 小时）\n'
        f'补充要求：{extra or "无"}\n\n'
        '要求：\n'
        '1. 生成 4~7 个递进阶段，阶段名称含序号（如「第1阶段 · 基础梳理」）；\n'
        '2. 每阶段 estimated_minutes 为整数分钟，总和尽量接近 '
        f'{total_hours * 60}；单阶段不超过 {max(1, weekly_hours) * 240} 分钟；\n'
        '3. 至少有 1 个练习/真题类阶段和 1 个复盘阶段；可选阶段最多 1 个（required=false）；\n'
        '4. 标题不超过 20 字，description 不超过 80 字；\n'
        '5. 只输出 JSON 对象：'
        '{"title":"...","description":"...","target_hours":60,"stages":'
        '[{"title":"第1阶段 · 基础梳理","content":"目标：...\\n产出：...",'
        '"estimated_minutes":900,"required":true}]}'
    )
    try:
        raw = ai_client.generate_json(system, prompt, temp=0.7, max_tok=2600)
        data = json.loads(raw)
        stages = _normalize_stage_list(data.get('stages'))
        if len(stages) < 2:
            raise ValueError('AI 返回的阶段数量不足')
        minutes_sum = sum(s['estimated_minutes'] for s in stages)
        draft = {
            'title': str(data.get('title') or f'{subject}学习架构').strip()[:100],
            'description': str(data.get('description') or '').strip()[:500],
            'target_hours': max(1, int(round(minutes_sum / 60))),
            'stages': stages,
        }
        return draft, 'ai'
    except Exception as e:
        logger.warning(f'ai_draft_framework degraded: {e}')
        return _rule_framework(subject, level, weeks, weekly_hours, goal), 'rule'


def _rule_review(stages, weekly_hours=None):
    suggestions = []
    risks = []
    total_minutes = sum(s.get('estimated_minutes') or 0 for s in stages)
    titles = [str(s.get('title') or '') for s in stages]

    if len(stages) < 3:
        suggestions.append({'level': 'warn', 'text': '阶段偏少，建议至少拆成「基础—练习—复盘」三个阶段。'})
    if len(stages) > 8:
        suggestions.append({'level': 'info', 'text': '阶段较多，可考虑把相近阶段合并，降低执行压力。'})
    if any(titles.count(t) > 1 for t in titles):
        suggestions.append({'level': 'warn', 'text': '有重复的阶段名，建议改成能区分目标的名字。'})
    if not any(('真题' in t or '冲刺' in t or '综合' in t) for t in titles):
        suggestions.append({'level': 'info', 'text': '缺少真题或综合训练阶段，建议在后期加入一次限时训练。'})
    if not any(('复盘' in t or '查漏' in t or '总结' in t) for t in titles):
        suggestions.append({'level': 'info', 'text': '建议补一个复盘阶段，专门回炉错题与易忘点。'})
    if all(s.get('required') is not False for s in stages):
        suggestions.append({'level': 'info', 'text': '可以留 1 个阶段设为选修，时间紧时优先保必修。'})
    max_stage = max((s.get('estimated_minutes') or 0) for s in stages) if stages else 0
    if weekly_hours and max_stage > weekly_hours * 60 * 2.5:
        suggestions.append({'level': 'warn', 'text': '有单阶段时长超过两周投入，建议拆小或调低该阶段分钟数。'})
    if weekly_hours and total_minutes:
        weeks = total_minutes / (weekly_hours * 60)
        if weeks > 26:
            risks.append(f'按每周 {weekly_hours} 小时计算，预计需要约 {round(weeks)} 周，周期偏长。')
    if not suggestions and not risks:
        suggestions.append({'level': 'ok', 'text': '结构完整、阶段递进清晰，可以按当前安排开始执行。'})
    score = max(50, 100 - len([s for s in suggestions if s['level'] == 'warn']) * 10
                - len([s for s in suggestions if s['level'] == 'info']) * 4
                - len(risks) * 6)
    return {
        'summary': f'共 {len(stages)} 个阶段，合计约 {round(total_minutes / 60, 1)} 小时。',
        'score': score,
        'suggestions': suggestions[:6],
        'risks': risks[:3],
    }


def ai_review_framework(session, *, subject, stages, weekly_hours=None):
    """AI 体检学习架构。返回 (review, source)，review 含 summary/score/suggestions/risks。"""
    stages = _normalize_stage_list(stages)
    if not stages:
        raise ValueError('没有可检查的阶段')
    subject = (subject or '').strip()[:60] or '未命名主题'
    lines = []
    for i, s in enumerate(stages, start=1):
        lines.append(f'{i}. {s["title"]}（{s["estimated_minutes"]} 分钟，'
                     f'{"必修" if s["required"] else "选修"}）{s["content"]}')
    system = (
        '你是学习规划审阅专家。检查学生的阶段骨架是否可执行，指出结构问题。'
        '只讨论学习安排，不评价学生本人。输出简体中文 JSON 对象，禁止多余文字。'
    )
    prompt = (
        f'学习主题：{subject}\n'
        + (f'每周可投入：{weekly_hours} 小时\n' if weekly_hours else '')
        + '当前阶段骨架：\n' + '\n'.join(lines)[:2500]
        + '\n\n请输出：{"summary":"一句话总评","score":0-100,'
        '"suggestions":[{"level":"warn|info|ok","text":"具体建议"}],'
        '"risks":["时间或执行风险"]}。建议 2~5 条，必须具体可执行。'
    )
    try:
        raw = ai_client.generate_json(system, prompt, temp=0.4, max_tok=1400)
        data = json.loads(raw)
        suggestions = []
        for item in (data.get('suggestions') or [])[:6]:
            if isinstance(item, str):
                suggestions.append({'level': 'info', 'text': item.strip()[:300]})
            elif isinstance(item, dict) and str(item.get('text') or '').strip():
                lv = str(item.get('level') or 'info').lower()
                if lv not in ('warn', 'info', 'ok'):
                    lv = 'info'
                suggestions.append({'level': lv, 'text': str(item.get('text')).strip()[:300]})
        risks = [str(x).strip()[:200] for x in (data.get('risks') or []) if str(x or '').strip()][:3]
        if not suggestions:
            raise ValueError('AI 未返回有效建议')
        try:
            score = int(data.get('score'))
        except (TypeError, ValueError):
            score = 80
        return {
            'summary': str(data.get('summary') or '').strip()[:300],
            'score': max(0, min(100, score)),
            'suggestions': suggestions,
            'risks': risks,
        }, 'ai'
    except Exception as e:
        logger.warning(f'ai_review_framework degraded: {e}')
        return _rule_review(stages, weekly_hours), 'rule'


def _rule_template_items(is_framework, count):
    """新建模板的规则兜底：框架给阶段，素材模板给可执行的模块条目。"""
    if is_framework:
        presets = [
            ('基础梳理', 900, '目标：完成一轮通读，建立知识地图。\n产出：章节框架笔记。', True),
            ('专项突破', 900, '目标：按薄弱模块分专题练习。\n产出：错题清单。', True),
            ('综合训练', 600, '目标：混合题型训练，提升迁移与速度。\n产出：限时训练记录。', True),
            ('真题冲刺', 480, '目标：按考试节奏做真题。\n产出：得分记录与复盘。', True),
            ('查漏复盘', 300, '目标：回炉高频错题。\n产出：易错点清单。', False),
        ]
    else:
        presets = [
            ('基础概念与术语', 600, '学习要点：核心定义、分类与适用场景。\n产出：术语卡片。', True),
            ('核心方法与流程', 900, '学习要点：典型方法与步骤拆解。\n产出：方法清单与示例。', True),
            ('例题与专项练习', 900, '学习要点：由易到难的配套练习。\n产出：练习记录与错题清单。', True),
            ('综合应用', 600, '学习要点：跨章节综合问题。\n产出：综合题解答与复盘。', True),
            ('复盘与查漏', 300, '学习要点：回炉高频错误。\n产出：个人易错点清单。', False),
        ]
    items = []
    for i, (name, minutes, content, required) in enumerate(presets[:max(3, min(int(count or 5), len(presets)))], start=1):
        title = f'第{i}阶段 · {name}' if is_framework else name
        items.append({
            'title': title, 'content': content,
            'estimated_minutes': minutes, 'required': required,
        })
    return items


def ai_draft_template_items(session, *, subject, title='', description='',
                            is_framework=False, count=6, weekly_hours=10):
    """新建模板时 AI 生成条目。返回 ({'items': [...]}, source)。

    is_framework=True 时条目是阶段骨架；否则是可直接执行的模块条目。
    两种模式都只用 module 文本，不编造课程 id、章节 id、URL 或文件名。
    """
    subject = (subject or '').strip()[:80]
    if not subject:
        raise ValueError('请先填写模板标题或学习主题')
    title = (title or '').strip()[:100]
    description = (description or '').strip()[:500]
    count = max(3, min(int(count or 6), 10))
    weekly_hours = max(1, min(int(weekly_hours or 10), 60))
    if is_framework:
        shape = ('生成 4~7 个递进阶段，阶段名称含序号；阶段说明只写目标/产出/检查点，'
                 '至少含 1 个练习或真题阶段、1 个复盘阶段；可选阶段最多 1 个。')
    else:
        shape = ('生成 4~8 个可直接执行的学习条目（按学习顺序），每条是课程/章节/模块粒度；'
                 '内容写学习要点与产出，不要编造网址、文件名或课程 id。')
    system = (
        '你是学习内容规划助手。为学生把学习主题拆成可执行的模板条目。'
        + _FRAMEWORK_STAGE_HINT
        + '输出简体中文 JSON 对象，禁止 markdown 与多余文字。'
    )
    prompt = (
        f'模板标题：{title or subject}\n学习主题：{subject}\n'
        f'模板简介：{description or "无"}\n每周可投入：{weekly_hours} 小时\n'
        f'模板形态：{"学习架构（阶段骨架）" if is_framework else "素材模板（学习条目）"}\n'
        f'请生成 {count} 条左右。{shape}\n\n'
        '只输出 JSON 对象：{"items":[{"title":"...","content":"学习要点：...\\n产出：...",'
        '"estimated_minutes":600,"required":true}]}'
    )
    try:
        raw = ai_client.generate_json(system, prompt, temp=0.6, max_tok=1800)
        data = json.loads(raw)
        items = _normalize_stage_list(data.get('items'))
        if len(items) < 3:
            raise ValueError('AI 返回的条目数量不足')
        return {'items': items}, 'ai'
    except Exception as e:
        logger.warning(f'ai_draft_template_items degraded: {e}')
        return {'items': _rule_template_items(is_framework, count)}, 'rule'


def _rule_refine_item(item, instruction):
    """AI 不可用时按指令关键词做保守调整，不凭空编造内容。"""
    out = dict(item)
    ins = instruction or ''
    minutes = int(out.get('estimated_minutes') or 60)
    if any(k in ins for k in ('压缩', '缩短', '时间紧', '精简时长')):
        out['estimated_minutes'] = max(30, round(minutes * 0.6 / 5) * 5)
    elif any(k in ins for k in ('加长', '深入', '多花时间')):
        out['estimated_minutes'] = min(6000, max(30, round(minutes * 1.4 / 5) * 5))
    content = out.get('content') or ''
    if any(k in ins for k in ('精简', '简洁', '短一点')):
        content = content.strip()[:120]
    if any(k in ins for k in ('检查点', '验收', '检验')):
        if '检查点：' not in content:
            content = (content + '\n检查点：能独立复述要点并完成一次自测。').strip()
    out['content'] = content
    return out


def ai_refine_item(session, *, subject, item, instruction):
    """AI 改写单个模板条目/阶段。返回 ({'item': {...}}, source)。"""
    instruction = (instruction or '').strip()[:300]
    subject = (subject or '').strip()[:80] or '未命名主题'
    base = _normalize_stage_list([item])
    if not base:
        raise ValueError('没有可调整的条目')
    if not instruction:
        raise ValueError('请填写希望 AI 怎么调整')
    system = (
        '你是学习内容编辑。只改这一条学习条目，保持它的学习目标不变，'
        '不新增课程/网址/文件，不写具体题目正文。输出简体中文 JSON 对象，禁止多余文字。'
    )
    prompt = (
        f'学习主题：{subject}\n当前条目：{base[0]["title"]}\n'
        f'说明：{base[0]["content"]}\n预计时长：{base[0]["estimated_minutes"]} 分钟\n'
        f'调整要求：{instruction}\n\n'
        '只输出：{"title":"...","content":"目标：...\\n产出：...",'
        '"estimated_minutes":600,"required":true}'
    )
    try:
        raw = ai_client.generate_json(system, prompt, temp=0.5, max_tok=900)
        data = json.loads(raw)
        revised = _normalize_stage_list([data])
        if not revised:
            raise ValueError('AI 返回的条目为空')
        return {'item': revised[0]}, 'ai'
    except Exception as e:
        logger.warning(f'ai_refine_item degraded: {e}')
        return {'item': _rule_refine_item(base[0], instruction)}, 'rule'


def _rule_revise_items(items, instruction):
    ins = instruction or ''
    out = [dict(it) for it in items]
    if any(k in ins for k in ('压缩', '缩短', '时间紧')):
        for it in out:
            it['estimated_minutes'] = max(30, round(int(it.get('estimated_minutes') or 60) * 0.6 / 5) * 5)
    if any(k in ins for k in ('检查点', '验收', '检验')):
        for it in out:
            content = it.get('content') or ''
            if '检查点：' not in content:
                it['content'] = (content + '\n检查点：能独立复述要点并完成一次自测。').strip()
    titles = [it['title'] for it in out]
    if any(k in ins for k in ('复盘', '总结')) and not any(
            ('复盘' in t or '总结' in t or '查漏' in t) for t in titles):
        out.append({
            'title': f'第{len(out) + 1}阶段 · 查漏复盘',
            'content': '目标：回炉高频错题与易忘点。\n产出：个人易错点清单。',
            'estimated_minutes': 300, 'required': False,
        })
    if any(k in ins for k in ('练习', '真题')) and not any(
            ('练习' in t or '真题' in t or '训练' in t) for t in titles):
        practice = {
            'title': f'第{len(out)}阶段 · 专项练习',
            'content': '目标：针对薄弱模块做专项练习。\n产出：错题清单与解题模板。',
            'estimated_minutes': 600, 'required': True,
        }
        out.insert(max(0, len(out) - 1), practice)
        for i, it in enumerate(out, start=1):
            it['title'] = f'第{i}阶段 · {it["title"].split("·")[-1].strip()}'
    return out[:10]


def ai_revise_items(session, *, subject, items, instruction):
    """按一句话要求整体调整模板条目。返回 ({'items': [...]}, source)。"""
    instruction = (instruction or '').strip()[:300]
    subject = (subject or '').strip()[:80] or '未命名主题'
    base = _normalize_stage_list(items)
    if len(base) < 1:
        raise ValueError('没有可调整的条目')
    if not instruction:
        raise ValueError('请填写希望 AI 怎么调整')
    lines = [f'{i}. {s["title"]}（{s["estimated_minutes"]} 分钟，'
             f'{"必修" if s["required"] else "选修"}）{s["content"]}'
             for i, s in enumerate(base, start=1)]
    system = (
        '你是学习规划编辑。按用户要求整体调整条目顺序、粒度与时长，'
        '保持学习目标不变；不新增课程/网址/文件，不写具体题目正文。'
        '输出简体中文 JSON 对象，禁止多余文字。'
    )
    prompt = (
        f'学习主题：{subject}\n当前条目：\n' + '\n'.join(lines)[:2200]
        + f'\n\n调整要求：{instruction}\n'
        '输出 3~10 条，保持递进顺序，至少 1 个必修：'
        '{"items":[{"title":"...","content":"目标：...\\n产出：...",'
        '"estimated_minutes":600,"required":true}]}'
    )
    try:
        raw = ai_client.generate_json(system, prompt, temp=0.5, max_tok=2000)
        data = json.loads(raw)
        revised = _normalize_stage_list(data.get('items'))
        if len(revised) < 2:
            raise ValueError('AI 返回的条目数量不足')
        if not any(s['required'] for s in revised):
            revised[0]['required'] = True
        return {'items': revised}, 'ai'
    except Exception as e:
        logger.warning(f'ai_revise_items degraded: {e}')
        return {'items': _rule_revise_items(base, instruction)}, 'rule'