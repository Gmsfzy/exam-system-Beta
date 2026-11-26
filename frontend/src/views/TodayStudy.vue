<template>
  <div class="today-study">
    <div class="page-header">
      <div>
        <h1 class="page-title">今日学习</h1>
        <p class="page-subtitle">{{ data.date }} · 每天一小步，闭环一大步</p>
      </div>
      <div class="streak-badge" :class="{ hot: data.streak_days >= 7 }">
        <span class="flame">🔥</span>
        <span>连续打卡 <b>{{ data.streak_days }}</b> 天</span>
      </div>
    </div>

    <!-- 打卡日历条 -->
    <div class="panel week-strip">
      <div v-for="d in weekCells" :key="d.date" class="day-cell" :class="{ checked: d.checked, today: d.isToday }">
        <span class="day-week">{{ d.weekLabel }}</span>
        <span class="day-mark">{{ d.checked ? '✓' : '·' }}</span>
        <span class="day-min">{{ d.checked ? (d.info.minutes || 0) + '分' : '' }}</span>
      </div>
    </div>

    <!-- 专注计时 + 打卡心情 -->
    <div class="grid-2">
      <div class="panel focus-panel">
        <div class="panel-head">
          <h3>专注计时 <el-tag v-if="focus.todaySec >= 60" size="small" type="success" effect="plain">今日 {{ Math.floor(focus.todaySec / 60) }} 分钟</el-tag></h3>
          <el-button v-if="!focus.running" size="small" text type="primary" @click="focus.showStats = !focus.showStats">近 14 天 →</el-button>
        </div>

        <template v-if="!focus.running">
          <div class="focus-setup">
            <el-radio-group v-model="focus.mode" size="small">
              <el-radio-button value="pomodoro">番茄钟</el-radio-button>
              <el-radio-button value="stopwatch">正计时</el-radio-button>
            </el-radio-group>
            <div class="focus-plans">
              <span v-for="m in (focus.mode === 'pomodoro' ? [15, 25, 45, 60] : [60])"
                    :key="m" :class="['plan-chip', { on: focus.plannedMin === m }]"
                    @click="focus.plannedMin = m">{{ m }} 分钟</span>
            </div>
            <el-input v-model="focus.topic" size="small" placeholder="专注主题（可选，如：复习线性代数）" maxlength="200" clearable />
            <el-button type="primary" size="small" @click="startFocus">开始专注</el-button>
          </div>
        </template>
        <template v-else>
          <div class="focus-running">
            <div class="focus-clock">{{ fmtClock(focus.mode === 'pomodoro' ? focus.remain : focus.elapsed) }}</div>
            <div class="focus-topic">{{ focus.topic || '专注学习中' }} · {{ focus.mode === 'pomodoro' ? `计划 ${focus.plannedMin} 分钟` : '正计时' }}</div>
            <div class="focus-actions">
              <el-button type="success" size="small" @click="finishFocus(false)">完成</el-button>
              <el-button type="danger" plain size="small" @click="finishFocus(true)">放弃</el-button>
            </div>
          </div>
        </template>

        <div v-if="focus.showStats && !focus.running" class="focus-stats">
          <div v-for="d in focus.stats" :key="d.day" class="fs-cell" :title="`${d.day}：${d.minutes} 分钟 / 计划 ${d.planned_minutes} 分钟`">
            <div class="fs-bar" :style="{ height: statBarH(d) + 'px' }"></div>
            <span class="fs-day">{{ d.day.slice(8) }}</span>
          </div>
          <div v-if="!focus.stats.length" class="fs-empty">暂无专注记录，开始第一个番茄吧</div>
        </div>
      </div>

      <div class="panel feel-panel">
        <div class="panel-head">
          <h3>今日心情</h3>
          <span v-if="data.today_note" class="feel-saved-tip">已记录 ✓</span>
        </div>
        <div class="mood-row">
          <span v-for="m in MOODS" :key="m.key"
                class="mood-chip" :class="{ on: feel.mood === m.key }"
                @click="feel.mood = feel.mood === m.key ? '' : m.key">
            <span class="mood-emoji">{{ m.emoji }}</span>
            <span class="mood-label">{{ m.label }}</span>
          </span>
        </div>
        <el-input v-model="feel.content" type="textarea" :rows="2" maxlength="300" show-word-limit
                  :placeholder="data.today_note ? data.today_note : '一句话记录今天的学习状态（可选）'"
                  style="margin-top: 10px" />
        <div style="margin-top: 10px">
          <el-button size="small" type="primary" plain :loading="feel.saving"
                     :disabled="!feel.mood && !feel.content.trim()" @click="saveFeel">
            {{ data.today_mood ? '更新打卡心情' : '记录今日心情' }}
          </el-button>
        </div>
      </div>
    </div>

    <div class="grid-2">
      <!-- 每日任务（自建 + AI 建议） -->
      <div class="panel">
        <div class="panel-head">
          <h3>每日任务</h3>
          <el-button size="small" type="primary" plain :loading="suggestLoading" @click="openSuggest">
            <el-icon><MagicStick /></el-icon>&nbsp;AI 学习建议
          </el-button>
        </div>

        <div class="task-add-row">
          <el-input v-model="newTaskTitle" size="small" placeholder="添加一条今日任务，回车确认" maxlength="200"
                    clearable @keyup.enter="addTask" :loading="addingTask">
            <template #append>
              <el-button size="small" :disabled="!newTaskTitle.trim()" @click="addTask">添加</el-button>
            </template>
          </el-input>
        </div>

        <div v-if="data.daily_tasks.length" class="task-list">
          <div v-for="t in data.daily_tasks" :key="t.id" class="task-item" :class="{ done: t.status === 'done' }">
            <el-checkbox :model-value="t.status === 'done'" @change="toggleTask(t)" />
            <span class="task-title">{{ t.title }}</span>
            <el-tag v-if="t.source === 'ai'" size="small" type="warning" effect="plain">AI</el-tag>
            <el-icon class="task-del" @click="removeTask(t)"><Delete /></el-icon>
          </div>
        </div>
        <el-empty v-else :image-size="52" description="还没有任务，自己建一条或让 AI 帮你出建议" />
      </div>

      <!-- 计划待办 -->
      <div class="panel">
        <div class="panel-head">
          <h3>计划待办</h3>
          <el-button size="small" text type="primary" @click="$router.push('/learning/plan')">全部计划 →</el-button>
        </div>
        <div v-if="data.todo_tasks.length" class="task-list">
          <div v-for="t in data.todo_tasks" :key="t.task_id" class="task-item plan-item">
            <el-tag size="small" :type="taskTypeColor(t.task_type)" effect="plain">{{ taskTypeLabel(t.task_type) }}</el-tag>
            <div class="plan-task-main">
              <span class="task-title">{{ t.title }}
                <el-tag v-if="t.material_count" size="small" type="success" effect="plain" class="mat-badge" title="该任务已产出学习资料">📄 ×{{ t.material_count }}</el-tag>
              </span>
              <span class="task-sub"><span class="plan-link" title="直达这份计划" @click="goPlan(t)">{{ t.plan_title }}</span>{{ t.estimated_minutes ? ` · 约 ${t.estimated_minutes} 分钟` : '' }}</span>
              <el-progress v-if="t.task_type === 'practice' && t.question_count"
                           :percentage="Math.min(100, Math.round(t.progress_count / t.question_count * 100))"
                           :stroke-width="5" :show-text="false" style="margin-top: 4px" />
            </div>
            <el-button size="small" @click="goTask(t)">去完成</el-button>
          </div>
        </div>
        <div v-if="data.todo_total > data.todo_tasks.length" class="todo-more-tip">已按逾期优先展示前 {{ data.todo_tasks.length }} 条，共 {{ data.todo_total }} 条待办</div>
        <el-empty v-else-if="!data.todo_tasks.length" :image-size="52" description="暂无未完成的计划任务">
          <el-button size="small" type="primary" plain @click="$router.push('/learning/repository')">从规划仓选模板</el-button>
        </el-empty>
      </div>
    </div>

    <!-- v7.43 方案 A2：我的学习资产带——今日页以前只有任务，看不到自己沉淀的资料 -->
    <div class="panel material-strip">
      <div class="panel-head">
        <h3>我的学习资产
          <el-tag v-if="data.material_stats?.today_new" size="small" type="success" effect="plain">今日 +{{ data.material_stats.today_new }}</el-tag>
          <span v-if="data.material_stats" class="ms-sub">近 7 天 +{{ data.material_stats.week_new }} · 共 {{ data.material_stats.total }} 份</span>
        </h3>
        <div class="ms-links">
          <el-button size="small" text type="primary" @click="$router.push('/learning/materials')">全部资料 →</el-button>
          <el-button size="small" text type="primary" @click="$router.push('/learning/my-knowledge')">我的知识 →</el-button>
        </div>
      </div>
      <div v-if="(data.recent_materials || []).length" class="mat-cards">
        <div v-for="m in data.recent_materials" :key="m.id" class="mat-card" @click="$router.push(`/learning/materials?material=${m.id}`)">
          <span class="mc-kind">{{ matKindLabel(m.kind) }}</span>
          <span class="mc-title">{{ m.title }}</span>
          <span class="mc-time">{{ (m.updated_at || '').slice(5, 10) }} 更新</span>
        </div>
      </div>
      <div v-else class="mat-strip-empty">
        还没有沉淀过资料——去学习计划点「生成学习文档」一键逐任务产出，或在资料库手写第一份
        <el-button size="small" text type="primary" @click="$router.push('/learning/materials')">去资料库 →</el-button>
      </div>
    </div>

    <!-- 继续学习路径 CTA -->
    <div v-if="data.next_node" class="panel next-node-cta" @click="$router.push(`/learning/node/${data.next_node.node_id}`)">
      <div class="cta-icon"><el-icon :size="22" color="white"><Reading /></el-icon></div>
      <div class="cta-main">
        <span class="cta-title">继续学习：{{ data.next_node.title }}</span>
        <span class="cta-sub">路径「{{ data.next_node.path_title }}」· 第 {{ data.next_node.order_num }} 站</span>
      </div>
      <el-button type="primary">进入学习 →</el-button>
    </div>

    <!-- 间隔复习 -->
    <div class="panel">
      <div class="panel-head">
        <h3>到期复习 <el-tag v-if="data.due_review_count" type="danger" size="small" round>{{ data.due_review_count }} 道</el-tag></h3>
        <el-button v-if="!review.active" size="small" type="warning" plain :disabled="!data.due_review_count" @click="startReview">
          开始复习
        </el-button>
      </div>

      <!-- 复习前：概览 -->
      <template v-if="!review.active">
        <div v-if="data.due_reviews.length" class="review-preview">
          <div v-for="r in data.due_reviews.slice(0, 4)" :key="r.review_id" class="review-prev-item">
            <el-tag size="small" :type="r.source_type === 'wrong' ? 'danger' : 'warning'" effect="plain">
              {{ r.source_type === 'wrong' ? '错题' : '遗忘' }}
            </el-tag>
            <span class="review-prev-text">{{ clip(r.question_content) }}</span>
          </div>
          <p v-if="data.due_review_count > 4" class="review-prev-more">…共 {{ data.due_review_count }} 道到期，点击「开始复习」逐张攻克</p>
        </div>
        <el-empty v-else :image-size="52" description="今日没有到期复习，去刷题积累吧" />
      </template>

      <!-- 复习中：卡片流 -->
      <div v-else-if="review.current" class="review-card">
        <div class="rc-head">
          <span class="rc-progress">第 {{ review.doneCount + 1 }} / {{ review.doneCount + review.queue.length }} 张</span>
          <el-tag size="small">{{ typeLabel(review.current.question?.type) }}</el-tag>
          <el-tag size="small" :type="review.current.source_type === 'wrong' ? 'danger' : 'warning'" effect="plain">
            {{ review.current.source_type === 'wrong' ? '错题重看' : '防遗忘' }}
          </el-tag>
        </div>
        <div class="rc-content"><RichContent :content="review.current.question?.content || ''" /></div>

        <!-- 答案未揭晓 -->
        <template v-if="!review.result">
          <div v-if="isChoiceType(review.current.question?.type)" class="rc-options">
            <div v-for="(opt, i) in (review.current.question?.options || [])" :key="i"
                 :class="['rc-option', { selected: isOptionSelected(i) }]" @click="selectOption(i)">
              <span class="opt-label">{{ optionLabel(i) }}</span>
              <span class="opt-text"><RichContent :content="String(opt ?? '')" /></span>
            </div>
          </div>
          <div v-else-if="review.current.question?.type === 'true_false'" class="rc-options">
            <div v-for="lab in ['A', 'B']" :key="lab" :class="['rc-option', { selected: review.answer === lab }]" @click="review.answer = lab">
              <span class="opt-label">{{ lab }}</span><span class="opt-text">{{ lab === 'A' ? '正确' : '错误' }}</span>
            </div>
          </div>
          <div v-else class="rc-text">
            <el-input v-model="review.answer" type="textarea" :rows="3" placeholder="写下你的答案（主观题将进入自评）" />
          </div>
          <div class="rc-actions">
            <el-button v-if="review.current.question?.type === 'essay'" @click="review.result = 'self'">回忆好了，开始自评</el-button>
            <el-button v-else type="primary" :disabled="!review.answer.trim()" :loading="review.submitting" @click="submitReview()">提交答案</el-button>
            <el-button text @click="quitReview">结束复习</el-button>
          </div>
        </template>

        <!-- 自评模式（主观题） -->
        <template v-else-if="review.result === 'self'">
          <div class="rc-answer">请对照自己刚才的答案与记忆，诚实自评；提交后会揭晓参考答案与解析。</div>
          <div class="rc-actions">
            <el-button type="success" :loading="review.submitting" @click="submitReview(true)">记住了，答对了</el-button>
            <el-button type="danger" plain :loading="review.submitting" @click="submitReview(false)">没答对</el-button>
          </div>
        </template>

        <!-- 判分结果 -->
        <template v-else>
          <div class="rc-result" :class="review.result.is_correct ? 'ok' : 'no'">
            <span class="rc-result-icon">{{ review.result.is_correct ? '✓' : '✗' }}</span>
            <div>
              <div v-if="!review.result.is_correct"><b>正确答案：</b><RichContent :content="String(review.result.correct_answer ?? '')" /></div>
              <div v-if="review.result.analysis" class="rc-analysis"><b>解析：</b><RichContent :content="review.result.analysis || ''" /></div>
              <div class="rc-next-plan">
                {{ review.result.status === 'retired' ? '🎉 该题已退休，无需再复习'
                   : `下次复习：${review.result.next_interval_days} 天后` }}
              </div>
            </div>
          </div>
          <div class="rc-actions">
            <el-button type="primary" :disabled="!review.queue.length" @click="nextCard">
              {{ review.queue.length ? '下一张 →' : '已完成今日复习 🎉' }}
            </el-button>
            <el-button text @click="quitReview">结束复习</el-button>
          </div>
        </template>
      </div>
    </div>

    <!-- 薄弱点专项练习 -->
    <div v-if="data.weak_recommendations && data.weak_recommendations.length" class="panel">
      <div class="panel-head">
        <h3>针对薄弱点 <el-tag size="small" type="danger" effect="plain">掌握度偏低</el-tag></h3>
        <el-button size="small" text type="primary" @click="$router.push('/learning/practice')">去练习 →</el-button>
      </div>
      <div class="weak-list">
        <div v-for="r in data.weak_recommendations" :key="r.question_id" class="weak-item"
             @click="$router.push('/learning/practice')">
          <span class="weak-mastery" :class="masteryClass(r.mastery)">{{ Math.round(r.mastery) }}</span>
          <div class="weak-main">
            <span class="weak-text">{{ clip(r.content) }}</span>
            <span class="weak-sub">
              {{ r.knowledge_point || '未标知识点' }} · {{ difficultyLabel(r.difficulty) }}
            </span>
          </div>
          <el-tag size="small" effect="plain">{{ typeLabel(r.type) }}</el-tag>
        </div>
      </div>
      <p class="weak-tip">根据你各知识点的掌握度，从题库中挑选尚未练过、最能补弱的题（推荐已有题，非生成）。</p>
    </div>

    <!-- v7.40 学习首页并入：模块导航固定放在每日闭环之后，侧边栏不再单列学习首页 -->
    <LearningModuleNav />

    <!-- AI 学习建议弹窗 -->
    <el-dialog v-model="suggestVisible" title="AI 学习建议" width="520px">
      <p v-if="suggest.source === 'ai'" class="suggest-tip">以下建议由 AI 根据你当前学习状态生成，勾选后加入今日任务：</p>
      <p v-else class="suggest-tip">AI 服务暂不可用，以下为根据学习状态自动整理的建议：</p>
      <el-checkbox-group v-model="suggest.picked">
        <div v-for="(s, i) in suggest.list" :key="i" class="suggest-item">
          <el-checkbox :value="s">{{ s }}</el-checkbox>
        </div>
      </el-checkbox-group>
      <template #footer>
        <el-button @click="suggestVisible = false">取消</el-button>
        <el-button type="primary" :disabled="!suggest.picked.length" :loading="adoptLoading" @click="adoptSuggestions">
          采纳 {{ suggest.picked.length }} 条
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import request from '../utils/request'
import RichContent from '../components/RichContent.vue'
import LearningModuleNav from '../components/LearningModuleNav.vue'

const router = useRouter()

const data = ref({
  date: '', streak_days: 0, checked_in_today: false, today_minutes: 0,
  week_days: {}, todo_tasks: [], daily_tasks: [], due_reviews: [],
  due_review_count: 0, next_node: null, active_plans: 0,
  weak_recommendations: [], todo_total: 0, recent_materials: [], material_stats: null,
})

// ── 打卡日历条：以接口 date 为终点排 7 格 ─────────────────────
const WEEK_CN = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']
const weekCells = computed(() => {
  const end = data.value.date ? new Date(data.value.date + 'T00:00:00') : new Date()
  const cells = []
  for (let i = 6; i >= 0; i--) {
    const d = new Date(end); d.setDate(end.getDate() - i)
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    const info = data.value.week_days[iso] || {}
    cells.push({ date: iso, weekLabel: WEEK_CN[d.getDay()], checked: !!data.value.week_days[iso], info, isToday: i === 0 })
  }
  return cells
})

async function load() {
  try {
    const res = await request.get('/api/learning/today')
    data.value = res.data
    focus.todaySec = res.data.focus_today_sec || 0
    // 刷新后恢复进行中的专注会话
    if (res.data.running_focus && !focus.running) restoreFocus(res.data.running_focus)
    if (res.data.today_mood && !feel.mood) feel.mood = res.data.today_mood
    if (res.data.today_note && !feel.content) feel.content = res.data.today_note
  } catch (e) { /* 拦截器已提示 */ }
}
onMounted(load)

// ── 专注计时（v4.4）─────────────────────────────────────────
const focus = reactive({
  mode: 'pomodoro', plannedMin: 25, topic: '',
  running: false, id: null, elapsed: 0, remain: 0,
  todaySec: 0, showStats: false, stats: [], timer: null,
})

function fmtClock(sec) {
  sec = Math.max(0, Math.round(sec || 0))
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60
  const pad = (n) => String(n).padStart(2, '0')
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`
}

function statBarH(d) {
  const max = Math.max(1, ...focus.stats.map(x => x.minutes))
  return 6 + Math.round((d.minutes || 0) / max * 30)
}

function startTicker() {
  stopTicker()
  focus.timer = setInterval(() => {
    focus.elapsed += 1
    if (focus.mode === 'pomodoro') {
      focus.remain -= 1
      if (focus.remain <= 0) { finishFocus(false, true) }
    }
  }, 1000)
}
function stopTicker() {
  if (focus.timer) { clearInterval(focus.timer); focus.timer = null }
}

function restoreFocus(rf) {
  focus.running = true
  focus.id = rf.id
  focus.mode = rf.mode
  focus.plannedMin = rf.planned_min
  focus.topic = rf.topic || ''
  focus.elapsed = rf.elapsed_sec || 0
  focus.remain = Math.max(0, (rf.planned_min || 25) * 60 - (rf.elapsed_sec || 0))
  startTicker()
}

async function startFocus() {
  try {
    const res = await request.post('/api/learning/focus/sessions', {
      mode: focus.mode, planned_min: focus.plannedMin, topic: focus.topic.trim() || null,
    })
    restoreFocus({ ...res.data.session, elapsed_sec: 0 })
    focus.remain = res.data.session.planned_min * 60
  } catch (e) { /* ignore */ }
}

async function finishFocus(abandoned, autoDone = false) {
  stopTicker()
  const id = focus.id
  focus.running = false
  focus.id = null
  try {
    const res = await request.post(`/api/learning/focus/sessions/${id}/finish`, { abandoned })
    const min = res.data.checkin_minutes || 0
    if (autoDone) ElMessage.success(`番茄完成 🎉 已计入今日打卡 ${min} 分钟`)
    else if (!abandoned) ElMessage.success(min ? `已专注 ${min} 分钟，计入今日打卡` : '专注不足 1 分钟，未计入打卡')
    else ElMessage.info('已放弃本次专注')
  } catch (e) { /* ignore */ }
  await load()
}

async function loadFocusStats() {
  try {
    const res = await request.get('/api/learning/focus/stats', { params: { days: 14 } })
    focus.stats = res.data.per_day || []
  } catch (e) { /* ignore */ }
}
watch(() => focus.showStats, (v) => { if (v && !focus.stats.length) loadFocusStats() })

// ── 打卡心情与总结（v4.4）────────────────────────────────
const MOODS = [
  { key: 'happy', emoji: '😄', label: '充实' },
  { key: 'calm', emoji: '🙂', label: '平静' },
  { key: 'tired', emoji: '😪', label: '疲惫' },
  { key: 'frustrated', emoji: '😣', label: '受挫' },
]
const feel = reactive({ mood: '', content: '', saving: false })

async function saveFeel() {
  feel.saving = true
  try {
    await request.post('/api/learning/checkin-feel', { mood: feel.mood || null, content: feel.content.trim() || null })
    ElMessage.success('已记录今日心情')
    data.value.today_mood = feel.mood
    data.value.today_note = feel.content.trim()
  } catch (e) { /* ignore */ }
  feel.saving = false
}

// ── 每日任务：自建 + AI 建议采纳 ─────────────────────────────
const newTaskTitle = ref('')
const addingTask = ref(false)

async function addTask() {
  const title = newTaskTitle.value.trim()
  if (!title) return
  addingTask.value = true
  try {
    await request.post('/api/learning/daily-tasks', { title })
    newTaskTitle.value = ''
    await load()
  } catch (e) { /* ignore */ }
  addingTask.value = false
}

async function toggleTask(t) {
  try {
    await request.post(`/api/learning/daily-tasks/${t.id}/toggle`)
    await load()
  } catch (e) { /* ignore */ }
}

async function removeTask(t) {
  try {
    await request.delete(`/api/learning/daily-tasks/${t.id}`)
    await load()
  } catch (e) { /* ignore */ }
}

const suggestVisible = ref(false)
const suggestLoading = ref(false)
const adoptLoading = ref(false)
const suggest = reactive({ list: [], picked: [], source: 'ai', basis: '' })

async function openSuggest() {
  suggestLoading.value = true
  try {
    const res = await request.post('/api/learning/daily-tasks/ai-suggest')
    suggest.list = res.data.suggestions || []
    suggest.picked = [...suggest.list]
    suggest.source = res.data.source
    suggest.basis = res.data.basis || ''
    suggestVisible.value = true
  } catch (e) { /* ignore */ }
  suggestLoading.value = false
}

async function adoptSuggestions() {
  adoptLoading.value = true
  try {
    const res = await request.post('/api/learning/daily-tasks/batch', { items: suggest.picked })
    ElMessage.success(`已采纳 ${res.data.added} 条建议`)
    suggestVisible.value = false
    await load()
  } catch (e) { /* ignore */ }
  adoptLoading.value = false
}

// ── 计划待办跳转 ─────────────────────────────────────────────
function taskTypeLabel(t) {
  return { knowledge_point: '知识点', practice: '刷题', resource: '资源', custom: '自定义' }[t] || t
}
function taskTypeColor(t) {
  return { knowledge_point: 'primary', practice: 'success', resource: 'warning', custom: 'info' }[t] || 'info'
}
function goTask(t) {
  if (t.task_type === 'practice') router.push('/learning/practice')
  // 带 plan 参数直达：回计划页不用在一堆卡片里自己找是哪一份
  else router.push(t.plan_id ? `/learning/plan?plan=${t.plan_id}` : '/learning/plan')
}

// 计划标题也可点：单看一条任务不够、要看整盘进度时用
function goPlan(t) {
  if (t.plan_id) router.push(`/learning/plan?plan=${t.plan_id}`)
}

// ── 间隔复习卡片流 ───────────────────────────────────────────
const review = reactive({
  active: false, queue: [], doneCount: 0, current: null,
  answer: '', submitting: false, result: null,
})

function clip(text, n = 46) {
  if (!text) return '（题目已删除）'
  return text.length > n ? text.slice(0, n) + '…' : text
}
// v4.6.1 枚举收敛：题型/选项题型单一来源 frontend/src/utils/enums.js
import { typeLabel, hasOptions, difficultyLabel } from '../utils/enums'
const isChoiceType = hasOptions
// 薄弱度分档着色：展示掌握度越低越红
function masteryClass(m) {
  if (m == null) return 'lv-mid'
  if (m < 40) return 'lv-low'
  if (m < 70) return 'lv-mid'
  return 'lv-ok'
}
function optionLabel(i) { return String.fromCharCode(65 + i) }
function isOptionSelected(i) {
  return (review.answer || '').includes(optionLabel(i))
}
function selectOption(i) {
  const label = optionLabel(i)
  if (review.current.question?.type === 'single_choice') {
    review.answer = label
  } else {
    const set = new Set((review.answer || '').split('').filter(Boolean))
    set.has(label) ? set.delete(label) : set.add(label)
    review.answer = Array.from(set).sort().join('')
  }
}

async function startReview() {
  try {
    const res = await request.get('/api/learning/reviews/due')
    review.queue = res.data.items || []
    if (!review.queue.length) { ElMessage.info('到期复习已完成'); await load(); return }
    review.active = true
    review.doneCount = 0
    nextCard()
  } catch (e) { /* ignore */ }
}

function nextCard() {
  review.current = review.queue.shift() || null
  review.answer = ''
  review.result = null
  if (!review.current) {
    ElMessage.success('复习队列已完成！')
    quitReview()
  }
}

async function submitReview(selfCorrect) {
  if (!review.current) return
  review.submitting = true
  try {
    const payload = { review_id: review.current.review_id, student_answer: review.answer.trim() }
    if (selfCorrect !== undefined) payload.self_correct = selfCorrect
    const res = await request.post('/api/learning/reviews/answer', payload)
    review.doneCount += 1
    review.result = res.data
  } catch (e) { /* ignore */ }
  review.submitting = false
}

async function quitReview() {
  review.active = false
  review.current = null
  review.queue = []
  review.result = null
  await load()
}

// ── v7.43 方案 A2：学习资产带（与 NodeLearnView 同源形态名单） ──
const MAT_KIND_NAMES = {
  mindmap: '讲义+导图', lesson_plan: '教案', lecture: '结构化讲义', summary: '摘要',
  quiz: '练习题集', video_script: '视频脚本', manual: '手写资料',
}
const matKindLabel = (k) => MAT_KIND_NAMES[k] || k
</script>

<style scoped>
.today-study { padding: 20px; max-width: 1100px; }

/* v7.43 A2：我的学习资产带 */
.material-strip { margin-top: 18px; }
.ms-sub { font-size: 12px; color: var(--text-muted); margin-left: 8px; font-weight: 400; }
.ms-links { display: flex; gap: 2px; }
.mat-cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 10px; }
.mat-card {
  display: flex; flex-direction: column; gap: 4px; padding: 10px 12px; cursor: pointer;
  border: 1px solid var(--border-color); border-radius: 10px;
  background: var(--bg-tertiary, rgba(100, 116, 139, 0.06)); transition: all 0.2s;
}
.mat-card:hover { border-color: rgba(6, 182, 212, 0.45); transform: translateY(-2px); }
.mc-kind { font-size: 11px; color: #8b5cf6; font-weight: 600; }
.mc-title { font-size: 13px; color: var(--text-primary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mc-time { font-size: 11px; color: var(--text-muted); }
.mat-strip-empty { font-size: 12.5px; color: var(--text-muted); display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.todo-more-tip { font-size: 11.5px; color: var(--text-muted); text-align: center; padding: 6px 0 2px; }
.mat-badge { margin-left: 6px; }

.page-header { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 18px; }
.page-title { font-size: 26px; font-weight: 700; margin: 0 0 6px; color: var(--text-primary); }
.page-subtitle { font-size: 13px; color: var(--text-muted); margin: 0; }

.streak-badge {
  display: flex; align-items: center; gap: 6px;
  background: var(--bg-card); border: 1px solid var(--border-color);
  border-radius: 999px; padding: 8px 16px; font-size: 14px; color: var(--text-primary);
}
.streak-badge.hot { border-color: rgba(245, 158, 11, 0.5); }
.streak-badge .flame { font-size: 17px; }
.streak-badge b { color: #f59e0b; }

.panel {
  background: var(--bg-card); border: 1px solid var(--border-color);
  border-radius: 14px; padding: 18px 20px; margin-bottom: 16px;
}
.panel-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }
.panel-head h3 { margin: 0; font-size: 16px; color: var(--text-primary); display: flex; align-items: center; gap: 8px; }

/* 打卡日历条 */
.week-strip { display: flex; gap: 8px; padding: 14px 16px; }
.day-cell {
  flex: 1; display: flex; flex-direction: column; align-items: center; gap: 3px;
  padding: 8px 4px; border-radius: 10px; background: var(--bg-tertiary); min-width: 0;
}
.day-cell.checked { background: rgba(16, 185, 129, 0.12); }
.day-cell.today { outline: 2px solid var(--primary-color, #6366f1); outline-offset: -2px; }
.day-week { font-size: 11px; color: var(--text-muted); }
.day-mark { font-size: 16px; font-weight: 700; color: var(--text-primary); line-height: 1.1; }
.day-cell.checked .day-mark { color: #10b981; }
.day-min { font-size: 10px; color: var(--text-muted); height: 14px; }

.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }

/* 专注计时 */
.focus-setup { display: flex; flex-direction: column; gap: 10px; align-items: flex-start; }
.focus-plans { display: flex; gap: 8px; }
.plan-chip {
  font-size: 12px; padding: 4px 12px; border-radius: 999px; cursor: pointer;
  border: 1px solid var(--border-color); color: var(--text-muted); transition: all 0.15s;
}
.plan-chip.on { border-color: #06b6d4; color: #0891b2; background: rgba(6, 182, 212, 0.08); font-weight: 600; }
.focus-running { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 6px 0; }
.focus-clock {
  font-size: 40px; font-weight: 700; letter-spacing: 2px; color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}
.focus-topic { font-size: 12px; color: var(--text-muted); }
.focus-actions { display: flex; gap: 10px; margin-top: 4px; }
.focus-stats { display: flex; align-items: flex-end; gap: 5px; margin-top: 14px; height: 48px; }
.fs-cell { display: flex; flex-direction: column; align-items: center; gap: 2px; flex: 1; min-width: 0; justify-content: flex-end; }
.fs-bar { width: 100%; max-width: 18px; border-radius: 3px; background: linear-gradient(180deg, #06b6d4, #3b82f6); opacity: 0.75; }
.fs-day { font-size: 9px; color: var(--text-muted); }
.fs-empty { font-size: 12px; color: var(--text-muted); width: 100%; text-align: center; }

/* 打卡心情 */
.mood-row { display: flex; gap: 10px; }
.mood-chip {
  flex: 1; display: flex; flex-direction: column; align-items: center; gap: 2px;
  padding: 8px 4px; border-radius: 10px; border: 1px solid var(--border-color);
  cursor: pointer; transition: all 0.15s; background: var(--bg-tertiary);
}
.mood-chip:hover { transform: translateY(-1px); }
.mood-chip.on { border-color: #f59e0b; background: rgba(245, 158, 11, 0.1); }
.mood-emoji { font-size: 20px; line-height: 1.2; }
.mood-label { font-size: 11px; color: var(--text-muted); }
.feel-saved-tip { font-size: 12px; color: #10b981; }

/* 任务列表 */
.task-add-row { margin-bottom: 10px; }
.task-list { display: flex; flex-direction: column; gap: 4px; }
.task-item {
  display: flex; align-items: center; gap: 10px; padding: 9px 10px;
  border-radius: 9px; transition: background 0.2s;
}
.task-item:hover { background: var(--bg-tertiary); }
.task-item.done .task-title { text-decoration: line-through; color: var(--text-muted); }
.task-title { flex: 1; font-size: 14px; color: var(--text-primary); word-break: break-all; }
.task-del { color: var(--text-muted); cursor: pointer; opacity: 0; transition: opacity 0.2s; }
.task-item:hover .task-del { opacity: 1; }
.task-del:hover { color: #ef4444; }
.plan-item { align-items: flex-start; }
.plan-task-main { flex: 1; display: flex; flex-direction: column; min-width: 0; }
.task-sub { font-size: 12px; color: var(--text-muted); margin-top: 2px; }
.plan-link { cursor: pointer; border-bottom: 1px dashed var(--border-color); }
.plan-link:hover { color: var(--primary-color, #06b6d4); border-bottom-color: currentColor; }

/* 继续学习 CTA */
.next-node-cta { display: flex; align-items: center; gap: 14px; cursor: pointer; transition: border-color 0.2s; }
.next-node-cta:hover { border-color: var(--primary-color, #6366f1); }
.cta-icon {
  width: 46px; height: 46px; border-radius: 12px; flex-shrink: 0;
  display: flex; align-items: center; justify-content: center;
  background: linear-gradient(135deg, #06b6d4 0%, #0891b2 100%);
}
.cta-main { flex: 1; display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.cta-title { font-size: 15px; font-weight: 600; color: var(--text-primary); }
.cta-sub { font-size: 12px; color: var(--text-muted); }

/* 复习 */
.review-preview { display: flex; flex-direction: column; gap: 8px; }
.review-prev-item { display: flex; align-items: center; gap: 10px; font-size: 13px; color: var(--text-primary); }
.review-prev-text { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-muted); }
.review-prev-more { margin: 4px 0 0; font-size: 12px; color: var(--text-muted); }

.review-card { max-width: 640px; }
.rc-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.rc-progress { font-size: 13px; color: var(--text-muted); }
.rc-content { font-size: 15px; line-height: 1.7; color: var(--text-primary); margin-bottom: 16px; white-space: pre-wrap; }
.rc-options { display: flex; flex-direction: column; gap: 8px; }
.rc-option {
  display: flex; gap: 10px; padding: 10px 14px; border: 1px solid var(--border-color);
  border-radius: 9px; cursor: pointer; transition: all 0.2s; font-size: 14px;
}
.rc-option:hover { border-color: var(--primary-color, #6366f1); }
.rc-option.selected { background: var(--primary-bg, rgba(99, 102, 241, 0.08)); border-color: var(--primary-color, #6366f1); }
.opt-label { font-weight: 600; color: var(--text-muted); }
.rc-actions { display: flex; gap: 10px; margin-top: 16px; }
.rc-answer { font-size: 14px; line-height: 1.7; color: var(--text-primary); background: var(--bg-tertiary); border-radius: 9px; padding: 12px 14px; }
.rc-analysis { font-size: 13px; color: var(--text-muted); margin-top: 6px; }
.rc-result { display: flex; gap: 12px; padding: 12px 14px; border-radius: 9px; font-size: 14px; line-height: 1.6; }
.rc-result.ok { background: rgba(16, 185, 129, 0.1); color: #10b981; }
.rc-result.no { background: rgba(239, 68, 68, 0.08); color: var(--text-primary); }
.rc-result-icon { font-size: 20px; font-weight: 700; }
.rc-next-plan { font-size: 12px; color: var(--text-muted); margin-top: 4px; }

/* 薄弱点推荐 */
.weak-list { display: flex; flex-direction: column; gap: 6px; }
.weak-item {
  display: flex; align-items: center; gap: 12px; padding: 10px 12px;
  border: 1px solid var(--border-color); border-radius: 10px; cursor: pointer;
  transition: border-color 0.2s, background 0.2s;
}
.weak-item:hover { border-color: var(--primary-color, #6366f1); background: var(--bg-tertiary); }
.weak-mastery {
  flex-shrink: 0; width: 40px; height: 40px; border-radius: 10px;
  display: flex; align-items: center; justify-content: center;
  font-size: 15px; font-weight: 700; color: #fff;
}
.weak-mastery.lv-low { background: #ef4444; }
.weak-mastery.lv-mid { background: #f59e0b; }
.weak-mastery.lv-ok { background: #10b981; }
.weak-main { flex: 1; display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.weak-text { font-size: 14px; color: var(--text-primary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.weak-sub { font-size: 12px; color: var(--text-muted); }
.weak-tip { margin: 10px 0 0; font-size: 12px; color: var(--text-muted); }

/* AI 建议 */
.suggest-tip { font-size: 13px; color: var(--text-muted); margin: 0 0 10px; }
.suggest-item { padding: 6px 4px; border-radius: 8px; }
.suggest-item:hover { background: var(--bg-tertiary); }

@media (max-width: 900px) {
  .grid-2 { grid-template-columns: 1fr; }
}
</style>
