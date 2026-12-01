<template>
  <div class="practice-detail">
    <div v-if="!session && !loading" class="empty">
      <el-empty description="练习不存在或已结束" />
      <el-button @click="$router.push('/learning/practice')">返回列表</el-button>
    </div>

    <template v-else-if="session">
      <div class="header">
        <div>
          <h2>{{ session.title }}</h2>
          <p class="meta">
            <span>{{ session.questions_count }} 题</span>
            <span class="dot">·</span>
            <span>{{ answeredCount }}/{{ session.questions_count }} 已答</span>
            <span class="dot">·</span>
            <span v-if="session.status === 'completed'" class="success">已完成</span>
            <span v-else class="warning">进行中</span>
          </p>
        </div>
        <div class="header-actions">
          <el-button v-if="session.status !== 'completed'" @click="submitAll" type="primary">完成练习</el-button>
          <el-button @click="$router.push('/learning/practice')">返回</el-button>
        </div>
      </div>

      <!-- 题目导航 -->
      <div class="nav-panel">
        <div class="nav-grid">
          <div v-for="(_, idx) in questions" :key="idx"
               :class="['nav-item', { answered: isAnswered(idx), active: currentIdx === idx }]"
               @click="goTo(idx)">{{ idx + 1 }}</div>
        </div>
        <div class="progress">
          进度 {{ answeredCount }} / {{ questions.length }}
        </div>
      </div>

      <!-- 答题区 -->
      <div v-if="currentQ && session.status !== 'completed'" class="question-panel">
        <div class="q-header">
          <span class="q-num">第 {{ currentIdx + 1 }} 题</span>
          <el-tag size="small" v-if="currentQ.type">{{ typeLabel(currentQ.type) }}</el-tag>
        </div>
        <div class="q-content"><RichContent :content="currentQ.content || ''" /></div>

        <!-- 选择题：点击即时高亮选中，点「提交此题」才入库（单选可改主意后再提，多选需选完再提） -->
        <div v-if="isChoiceType(currentQ.type)" class="q-options">
          <!-- v7.50 脏数据兜底：题库存在有单选标签但 options 为空的题（如 id=21），旧版无可交互元素卡死 -->
          <div v-if="!currentQ.options || !currentQ.options.length" class="q-no-options">
            该题选项数据缺失，请用「上一题/下一题」跳过，或向教师反馈补录
          </div>
          <template v-else>
            <div v-for="(opt, i) in currentQ.options" :key="i"
                 :class="['q-option', { selected: isOptionSelected(i) }]"
                 @click="selectOption(i)">
              <span class="opt-label">{{ optionLabel(i) }}</span>
              <span class="opt-text"><RichContent :content="String(opt ?? '')" /></span>
            </div>
            <div class="q-choice-actions">
              <el-button type="primary" :disabled="!currentAnswer" @click="submitCurrent">提交此题</el-button>
            </div>
          </template>
        </div>

        <!-- 判断题 -->
        <div v-else-if="currentQ.type === 'true_false'" class="q-tf">
          <el-radio-group v-model="currentAnswer" @change="submitCurrent" size="large">
            <el-radio-button value="A">正确</el-radio-button>
            <el-radio-button value="B">错误</el-radio-button>
          </el-radio-group>
        </div>

        <!-- 填空/简答 -->
        <div v-else class="q-text">
          <el-input v-model="currentAnswer" type="textarea" :rows="4" placeholder="请输入你的答案" />
          <el-button type="primary" @click="submitCurrent" style="margin-top:10px">提交此题</el-button>
        </div>

        <div class="q-footer">
          <el-button :disabled="currentIdx === 0" @click="goTo(currentIdx - 1)">上一题</el-button>
          <el-button :disabled="currentIdx >= questions.length - 1" @click="goTo(currentIdx + 1)">下一题</el-button>
        </div>
      </div>

      <!-- 已完成视图：显示所有答案 + 解析 -->
      <div v-else-if="session.status === 'completed'" class="result-panel">
        <div class="result-summary">
          <div class="summary-item">
            <span class="val">{{ session.correct_count }}</span>
            <span class="lbl">答对</span>
          </div>
          <div class="summary-item">
            <span class="val">{{ wrongCount }}</span>
            <span class="lbl">答错</span>
          </div>
          <div class="summary-item" v-if="unansweredCount">
            <span class="val">{{ unansweredCount }}</span>
            <span class="lbl">未答</span>
          </div>
          <div class="summary-item">
            <span class="val">{{ session.score_ratio != null ? (session.score_ratio * 100).toFixed(1) + '%' : '-' }}</span>
            <span class="lbl">正确率</span>
          </div>
          <div class="summary-item">
            <span class="val">{{ formatTime(session.total_time_sec) }}</span>
            <span class="lbl">用时</span>
          </div>
        </div>

        <div v-for="(ans, idx) in session.answers" :key="idx" class="result-card">
          <div class="res-header">
            <span>第 {{ idx + 1 }} 题</span>
            <el-tag v-if="!String(ans.student_answer || '').trim() && ans.is_correct == null" type="info" size="small">未答</el-tag>
            <el-tag v-else-if="ans.is_correct == null" type="warning" size="small">待批改</el-tag>
            <el-tag v-else :type="ans.is_correct ? 'success' : 'danger'" size="small">
              {{ ans.is_correct ? '答对' : '答错' }}
            </el-tag>
          </div>
          <div class="res-q"><RichContent :content="ans.question_content || ''" /></div>
          <div class="res-a">
            <div class="res-row"><span class="label">你的作答：</span>{{ ans.student_answer || '（空）' }}</div>
            <div class="res-row correct"><span class="label">正确答案：</span><RichContent :content="String(ans.correct_answer ?? '')" /></div>
          </div>
          <div v-if="ans.analysis" class="res-analysis">
            <el-divider content-position="left">解析</el-divider>
            <div><RichContent :content="ans.analysis || ''" /></div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import request from '../utils/request'
import RichContent from '../components/RichContent.vue'
import { ElMessage, ElMessageBox } from 'element-plus'

const route = useRoute()
const router = useRouter()

const sessionId = computed(() => route.params.sessionId)
const session = ref(null)
const questions = ref([])  // 会话创建时返回的题目列表
const answers = ref({})   // { idx: { student_answer, is_correct } } 本地缓存
const currentIdx = ref(0)
const currentAnswer = ref('')
const loading = ref(true)

const currentQ = computed(() => questions.value[currentIdx.value])
// 创建会话时后端为每题预建了空 PracticeAnswer 行（占位用），不能算已答：
// 仅统计真正写了内容的作答，否则进度会恒显「N/N 已答」、导航全绿
function isAnswered(idx) {
  return !!(answers.value[idx] && String(answers.value[idx].student_answer || '').trim())
}
const answeredCount = computed(() =>
  Object.keys(answers.value).filter(k => isAnswered(Number(k))).length)

// 已完成视图：预建空行未答不应计入「答错」，按作答记录分类统计
const wrongCount = computed(() =>
  (session.value?.answers || []).filter(a => a.is_correct === false).length)
const unansweredCount = computed(() =>
  (session.value?.answers || []).filter(a =>
    !String(a.student_answer || '').trim() && a.is_correct == null).length)

// v4.6.1 枚举收敛：题型/选项题型单一来源 frontend/src/utils/enums.js
import { typeLabel, hasOptions } from '../utils/enums'
function isChoiceType(t) { return hasOptions(t) }
function optionLabel(i) { return String.fromCharCode(65 + i) }
function isOptionSelected(i) {
  // 读本地缓冲 currentAnswer（点击即时高亮），而不是已提交的 answers 存档
  return (currentAnswer.value || '').includes(optionLabel(i))
}

function selectOption(i) {
  const label = optionLabel(i)
  if (currentQ.value.type === 'single_choice') {
    currentAnswer.value = label
  } else if (currentQ.value.type === 'multiple_choice') {
    let set = new Set((currentAnswer.value || '').split('').filter(Boolean))
    set.has(label) ? set.delete(label) : set.add(label)
    currentAnswer.value = Array.from(set).sort().join('')
  }
}

function goTo(idx) {
  currentIdx.value = idx
  currentAnswer.value = answers.value[idx]?.student_answer || ''
}

async function submitCurrent() {
  if (!currentQ.value) return
  const student_answer = (currentAnswer.value || '').trim()
  const idx = currentIdx.value
  try {
    const res = await request.post(`/api/learning/practice/${sessionId.value}/answer`, {
      question_id: currentQ.value.id,
      student_answer,
      time_spent_sec: 0,
    })
    answers.value[idx] = { student_answer, is_correct: res.data.is_correct, detail: res.data }
    // v4.10 编程题 OJ 自动评测：展示用例通过情况，其余题型保持原反馈
    const oj = res.data.oj
    const ok = oj ? oj.verdict === 'AC' : res.data.is_correct
    // v7.50 主观题/无 OJ 编程题 is_correct=null，不能误报「答错了」
    const msg = oj ? `OJ：${oj.verdict}（通过 ${oj.passed}/${oj.total} 用例）`
      : (ok === null || ok === undefined) ? '已提交，待批改' : (ok ? '✓ 答对了！' : '✗ 答错了')
    const mtype = (ok === null || ok === undefined) && !oj ? 'info' : (ok ? 'success' : 'error')
    ElMessage({ message: msg, type: mtype })
    // 自动跳到下一题
    if (idx < questions.value.length - 1) goTo(idx + 1)
  } catch (e) { /* ignore */ }
}

async function submitAll() {
  try {
    await ElMessageBox.confirm(`确认完成练习？已答 ${answeredCount.value}/${questions.value.length} 题`, '完成练习')
    const res = await request.post(`/api/learning/practice/${sessionId.value}/submit`)
    ElMessage.success(`练习完成！正确率 ${(res.data.score_ratio * 100).toFixed(1)}%`)
    loadDetail()  // 刷新为已完成视图
  } catch (e) { /* 用户取消或请求错误 */ }
}

function formatTime(sec) {
  if (!sec) return '-'
  const m = Math.floor(sec / 60); const s = sec % 60
  return `${m}分${s}秒`
}

async function loadDetail() {
  loading.value = true
  try {
    const res = await request.get(`/api/learning/practice/${sessionId.value}`)
    session.value = res.data
    // 后端 detail 接口同时返回 questions（完整带 options）和 answers（答题记录）
    // v7.7 修复：优先使用后端返回的完整 questions，不再强制重建（之前只要 answers 存在就把 options 设为 []）
    if (res.data.questions && res.data.questions.length) {
      questions.value = res.data.questions
    }
    // 从 answers 恢复答题记录
    if (res.data.answers) {
      res.data.answers.forEach((a, i) => {
        answers.value[i] = { student_answer: a.student_answer, is_correct: a.is_correct, detail: a }
      })
    }
  } catch (e) {}
  loading.value = false
}

onMounted(async () => {
  // 尝试直接加载（如果是已有会话），失败则回退到待新创建
  await loadDetail()
  // 如果 questions 为空，可能是直接从 URL 进来的，返回列表
})
</script>

<style scoped>
.practice-detail { padding: 20px; max-width: 880px; }
.empty { text-align: center; padding: 80px 0; }

.header { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px; }
.header h2 { margin: 0 0 6px; font-size: 20px; color: var(--text-primary); }
.meta { font-size: 13px; color: var(--text-muted); margin: 0; }
.meta .dot { margin: 0 6px; }
.meta .success { color: #10b981; }
.meta .warning { color: #f59e0b; }

.nav-panel {
  background: var(--bg-card); border: 1px solid var(--border-color);
  border-radius: 12px; padding: 14px 16px; margin-bottom: 18px;
}
.nav-grid { display: flex; flex-wrap: wrap; gap: 6px; }
.nav-item {
  width: 32px; height: 32px; border-radius: 6px; display: flex;
  align-items: center; justify-content: center;
  background: var(--bg-tertiary); font-size: 13px; cursor: pointer;
  color: var(--text-muted); transition: all 0.2s;
}
/* v7.50 修复：全局变量实为 --primary-50/500 系列（style.css），--primary-bg/--primary-color 未定义
   导致选中无背景高亮、当前题白字白底不可见 */
.nav-item.answered { background: var(--primary-50); color: var(--primary-500); }
.nav-item.active { background: var(--primary-500); color: white; }
.progress { margin-top: 10px; font-size: 12px; color: var(--text-muted); }

.question-panel {
  background: var(--bg-card); border: 1px solid var(--border-color);
  border-radius: 12px; padding: 24px;
}
.q-header { display: flex; gap: 10px; align-items: center; margin-bottom: 12px; }
.q-num { font-size: 14px; color: var(--text-muted); }
.q-content { font-size: 15px; line-height: 1.7; color: var(--text-primary); margin-bottom: 20px; white-space: pre-wrap; }

.q-options { display: flex; flex-direction: column; gap: 10px; }
.q-option {
  display: flex; align-items: flex-start; gap: 12px; padding: 12px 16px;
  border: 1px solid var(--border-color); border-radius: 10px;
  cursor: pointer; transition: all 0.2s;
}
.q-option:hover { border-color: var(--primary-500); }
.q-option.selected { background: var(--primary-50); border-color: var(--primary-500); }
.opt-label { font-weight: 600; color: var(--text-muted); min-width: 20px; }
.opt-text { flex: 1; font-size: 14px; }
.q-choice-actions { margin-top: 14px; }
.q-no-options { padding: 14px 16px; border: 1px dashed var(--border-color); border-radius: 10px;
  font-size: 13px; color: var(--text-muted); }

.q-tf { margin: 20px 0; }

.q-footer { display: flex; justify-content: space-between; margin-top: 24px; }

.result-summary {
  display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 24px;
}
.summary-item {
  background: var(--bg-card); border: 1px solid var(--border-color);
  border-radius: 10px; padding: 16px; text-align: center;
}
.summary-item .val { display: block; font-size: 22px; font-weight: 700; color: var(--text-primary); }
.summary-item .lbl { font-size: 12px; color: var(--text-muted); margin-top: 4px; }

.result-card {
  background: var(--bg-card); border: 1px solid var(--border-color);
  border-radius: 10px; padding: 18px 20px; margin-bottom: 12px;
}
.res-header { display: flex; gap: 10px; align-items: center; font-size: 13px; color: var(--text-muted); margin-bottom: 10px; }
.res-q { font-size: 14px; line-height: 1.6; color: var(--text-primary); margin-bottom: 10px; white-space: pre-wrap; }
.res-row { font-size: 13px; color: var(--text-muted); margin-bottom: 4px; }
.res-row.correct { color: var(--text-primary); }
.res-row .label { color: var(--text-muted); }
.res-analysis { font-size: 13px; color: var(--text-secondary); }
</style>
