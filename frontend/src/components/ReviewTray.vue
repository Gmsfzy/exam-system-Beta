<template>
  <!-- v7.53 温习卡片流抽出：原先只长在 TodayStudy.vue 页面里（模板 L208-271 + startReview
       /nextCard/submitReview/quitReview），「我的知识点」页要接同一个到期队列时只能整段复制。
       现收成本组件，两页共用同一套判分/自评/下次间隔展示，改一处两边都生效。 -->
  <div v-if="review.active" class="review-tray">
    <div v-if="review.current" class="review-card">
      <div class="rc-head">
        <span class="rc-progress">第 {{ review.done + 1 }} / {{ review.done + review.queue.length + 1 }} 张</span>
        <el-tag size="small">{{ typeLabel(review.current.question?.type) }}</el-tag>
        <el-tag size="small" :type="review.current.source_type === 'wrong' ? 'danger' : 'warning'" effect="plain">
          {{ review.current.source_type === 'wrong' ? '错题重看' : '防遗忘' }}
        </el-tag>
        <span v-if="scopeLabel" class="rc-scope">{{ scopeLabel }}</span>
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
          <div v-for="lab in ['A', 'B']" :key="lab" :class="['rc-option', { selected: review.answer === lab }]"
               @click="review.answer = lab">
            <span class="opt-label">{{ lab }}</span><span class="opt-text">{{ lab === 'A' ? '正确' : '错误' }}</span>
          </div>
        </div>
        <div v-else class="rc-text">
          <el-input v-model="review.answer" type="textarea" :rows="3" placeholder="写下你的答案（主观题将进入自评）" />
        </div>
        <div class="rc-actions">
          <el-button v-if="review.current.question?.type === 'essay'" @click="review.result = 'self'">回忆好了，开始自评</el-button>
          <el-button v-else type="primary" :disabled="!review.answer.trim()" :loading="review.submitting" @click="submit()">提交答案</el-button>
          <el-button text @click="quit">结束{{ termWord }}</el-button>
        </div>
      </template>

      <!-- 自评模式（主观题：后端无法本地判分，必须回传 self_correct，见 learning_routes L4740-4745） -->
      <template v-else-if="review.result === 'self'">
        <div class="rc-answer">请对照自己刚才的答案与记忆，诚实自评；提交后会揭晓参考答案与解析。</div>
        <div class="rc-actions">
          <el-button type="success" :loading="review.submitting" @click="submit(true)">记住了，答对了</el-button>
          <el-button type="danger" plain :loading="review.submitting" @click="submit(false)">没答对</el-button>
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
            {{ review.queue.length ? '下一张 →' : (review.scopeKp ? '已完成本节温习 🎉' : '已完成今日复习 🎉') }}
          </el-button>
          <el-button text @click="quit">结束{{ termWord }}</el-button>
        </div>
      </template>
    </div>

    <!-- 队列取空：可能是这一节没到期卡，也可能是整组已温习完，两者要分开口径说 -->
    <div v-else class="rc-empty">
      <span>{{ reviewedOnce ? (review.scopeKp ? '本节到期温习已完成 🎉' : '今日到期复习已完成 🎉') : '没有取到到期复习卡' }}</span>
      <el-button size="small" text type="primary" @click="quit">关闭</el-button>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import request from '../utils/request'
import RichContent from './RichContent.vue'
// v4.6.1 枚举收敛：题型名与「哪些题型带选项」的单一来源，不在组件里另立一张表
import { typeLabel, hasOptions } from '../utils/enums'

const props = defineProps({
  // 页面默认口径：start() 不传参时用它。null = 整份到期队列（今日学习页）
  knowledgePointId: { type: [Number, String], default: null },
  // 只有知识点页会传，用来在卡片上写清「这一节」而不是让用户以为在看全库
  scopeLabel: { type: String, default: '' },
  // 用词（复习/温习）：不传则按口径自动选词；宿主页自身叫法不同时可用它覆盖
  term: { type: String, default: '' },
})
const emit = defineEmits(['finished', 'empty', 'loaded', 'active-change'])

const review = reactive({
  active: false, queue: [], current: null, answer: '', result: null,
  submitting: false, done: 0, scopeKp: null,
})
const reviewedOnce = ref(false)

// 宿主页需要知道卡片流占不占屏（今日学习页靠它隐/显「开始复习」按钮与概览），
// 不能只靠它自己在 start/quit 里记——队列自己走完是在组件内部收尾的
watch(() => review.active, (v) => emit('active-change', v))

// 措辞默认跟着口径走：整份队列时沿用今日学习页原话「复习」，锁定单节时说「温习」，
// 这样本组件替掉 TodayStudy 那段卡片流后不会顺带改掉它原本的按钮文案；宿主页也可用 term 属性直接指定
const termWord = computed(() => props.term || (review.scopeKp ? '温习' : '复习'))

const isChoiceType = hasOptions
const optionLabel = (i) => String.fromCharCode(65 + i)
const isOptionSelected = (i) => (review.answer || '').includes(optionLabel(i))
function selectOption(i) {
  const label = optionLabel(i)
  if (review.current.question?.type === 'single_choice') {
    review.answer = label
  } else {
    // 多选：同一个字母再点一次是取消，答案串按字典序拼（与后端 _check_answer 的多切口径一致）
    const set = new Set((review.answer || '').split('').filter(Boolean))
    set.has(label) ? set.delete(label) : set.add(label)
    review.answer = Array.from(set).sort().join('')
  }
}

/**
 * 取到期队列并开始。kpId 传数字则只温习该知识点关联的题（走 reviews/due 的
 * knowledge_point_id 过滤），传 null/不传即整份队列。
 * @returns {Promise<boolean>} 是否真的进入了温习态（空队列返回 false，让调用方决定提示语）
 */
async function start(kpId) {
  const kp = kpId === undefined ? props.knowledgePointId : kpId
  review.scopeKp = kp || null
  let items = []
  let total = 0
  try {
    const res = await request.get('/api/learning/reviews/due',
      { params: review.scopeKp ? { knowledge_point_id: review.scopeKp } : {} })
    items = res.data.items || []
    total = res.data.total || 0
  } catch (e) {
    ElMessage.error('温习队列加载失败，请稍后再试')
    return false
  }
  emit('loaded', { total, scopeKp: review.scopeKp })
  if (!items.length) {
    emit('empty', { total, scopeKp: review.scopeKp })
    return false
  }
  review.queue = items
  review.done = 0
  reviewedOnce.value = false
  review.active = true
  nextCard()
  return true
}

function nextCard() {
  review.current = review.queue.shift() || null
  review.answer = ''
  review.result = null
  if (!review.current) {
    reviewedOnce.value = true
    ElMessage.success('复习队列已完成！')
    quit()
  }
}

async function submit(selfCorrect) {
  if (!review.current) return
  review.submitting = true
  try {
    const payload = { review_id: review.current.review_id, student_answer: review.answer.trim() }
    if (selfCorrect !== undefined) payload.self_correct = selfCorrect
    const res = await request.post('/api/learning/reviews/answer', payload)
    review.done += 1
    review.result = res.data
  } catch (e) { /* 拦截器已提示；主观题漏传自评时后端返回 400 也走这里 */ }
  review.submitting = false
}

function quit() {
  const done = review.done
  review.active = false
  review.current = null
  review.queue = []
  review.result = null
  review.answer = ''
  // 答过题就必须让父页重拉：答对答错都会改掌握度（reviews/answer 里 update_mastery），
  // 不重拉的话卡片上的百分比与环色就停在答题前
  if (done) emit('finished', { done, scopeKp: review.scopeKp })
  else if (reviewedOnce.value) emit('finished', { done: 0, scopeKp: review.scopeKp })
}

defineExpose({ start, active: () => review.active, done: () => review.done })
</script>

<style scoped>
/* 下列 .review-card 、 .rc-xx 、 .opt-label 规则从 TodayStudy.vue 原样搬过来（不是重写），
   否则今日学习页迁到本组件后会视觉上变样；只多了 .review-tray/.rc-scope/.rc-empty 三条 */
.review-tray { margin-top: 12px; }
.review-card { max-width: 640px; }
.rc-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; flex-wrap: wrap; }
.rc-progress { font-size: 13px; color: var(--text-muted); }
.rc-scope { font-size: 12px; color: var(--text-muted); }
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
.rc-empty {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 10px 14px; border: 1px dashed var(--border-color); border-radius: 10px;
  font-size: 14px; color: var(--text-muted); max-width: 640px;
}
</style>
