<template>
  <!-- v7.55 挂题面板抽出：v7.54 只给「我的知识点」卡片接上了 api_kp_bind_questions，
       但「针对此知识点练习」（KnowledgeGraphView）与「开始本节点练习」（NodeLearnView）
       仍是同源问题——知识点没挂题时点了必然 404，却没有任何就地补救的口子。
       抽成组件后三页共用同一套候选/勾选/全量覆盖提交，改一处三处生效。 -->
  <el-dialog v-model="visible" :title="`给「${kpName}」挂题`" width="640px" append-to-body destroy-on-close>
    <div class="lk-tip">
      已勾选 <b>{{ linkIds.length }}</b> 道题。挂上后该知识点就能直接开练，交卷会写掌握度；不挂题它永远停在 0%。
    </div>
    <div class="lk-bar">
      <el-input v-model="linkKey" size="small" placeholder="搜题干筛下面的候选列表" clearable />
      <span class="lk-count">候选 {{ filteredPool.length }}<template v-if="scoped">（按本专业筛）</template></span>
    </div>
    <!-- v7.55 实测纠偏：按专业筛经常筛出一个空列表（路径/图谱带进来的专业与题库专业不同源），
         用户只能读成「题库是空的」——自动放宽后必须说清为什么突然多出一堆题 -->
    <div v-if="relaxed" class="lk-relaxed">
      本专业下一道题都没有，已放宽到全部题库（共 {{ pool.length }} 道）可选
    </div>
    <div v-loading="loading" class="lk-list">
      <label v-for="q in filteredPool" :key="q.id" class="lk-item">
        <el-checkbox :model-value="linkIds.includes(q.id)" @change="toggle(q.id)" />
        <span class="lk-text">{{ q.content }}</span>
        <el-tag v-if="q.outOfScope" size="small" type="warning" effect="plain">本专业外·已挂</el-tag>
        <el-tag size="small" effect="plain">{{ typeLabel(q.type) }}</el-tag>
        <el-tag v-if="q.difficulty" size="small" type="info" effect="plain">{{ difficultyLabel(q.difficulty) }}</el-tag>
      </label>
      <div v-if="!loading && !filteredPool.length" class="lk-empty">题库里没有匹配的题目</div>
    </div>
    <template #footer>
      <el-button size="small" @click="visible = false">取消</el-button>
      <el-button size="small" type="primary" :loading="saving" @click="save">保存</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref, computed } from 'vue'
import { ElMessage } from 'element-plus'
import request from '../utils/request'
import { typeLabel, difficultyLabel } from '../utils/enums'

// majorId：候选池按专业筛（题库接口本就支持 major_id）。不传则取全库；传了但这个
// 专业下确实一道题也没有时也会自动退到全库（v7.55 实测：路径/图谱的专业常常
// 与题库专业不同源，筛空等于把挂题这一步堵死），并在面板上说明已放宽。
const props = defineProps({ majorId: { type: [Number, String], default: null } })
const emit = defineEmits(['bound'])

const visible = ref(false)
const kpId = ref(null)
const kpName = ref('')
const linkIds = ref([])
const linkIds0 = ref([])
const linkKey = ref('')
const loading = ref(false)
const saving = ref(false)
const pool = ref([])
// 题库候选单独缓存（不带任何「已挂」标记，否则上个知识点的标记会漏到下个）：
// bankAll=池子是全库；bankFetched=已按当前专业取过一次（哪怕取回空）
const bank = ref([])
const bankAll = ref(false)
const bankFetched = ref(false)

// 候选池是全库且调用方传了专业 → 说明本次靠的是自动放宽，要给提示
const relaxed = computed(() => !!props.majorId && bankAll.value)
const scoped = computed(() => !!props.majorId && !bankAll.value)

const filteredPool = computed(() => {
  const k = linkKey.value.trim().toLowerCase()
  return k ? pool.value.filter(q => (q.content || '').toLowerCase().includes(k)) : pool.value
})

// 三页的知识点主键字段名不同（my-knowledge 卡片是 knowledge_point_id，
// 图谱节点是 id，路径节点是 knowledge_point_id），这里一次归一，别让调用方记
function pickId(kp) { return kp?.knowledge_point_id ?? kp?.id ?? null }
function pickName(kp) { return kp?.name || kp?.title || '' }

async function fetchBank() {
  // 全库池是任何专业的超集，永远可复用；本专业池非空也可复用
  if (bankAll.value || (bankFetched.value && bank.value.length)) return bank.value
  if (bankFetched.value) return []          // 已知这个池是空的，不再白打一次
  if (props.majorId) {
    const scopedRes = await request.get('/api/questions', { params: { major_id: props.majorId } })
    bank.value = scopedRes.data || []
    bankFetched.value = true
    if (bank.value.length) return bank.value
    // v7.55 实测纠偏：挂题这一步卡住，后面的掌握度/节点练习/小测全走不通，
    // 不能给一个看似「题库空了」的死面板，空了就自动放宽到全部题库
    const wide = await request.get('/api/questions')
    bank.value = wide.data || []
    bankAll.value = bank.value.length > 0
    return bank.value
  }
  const all = await request.get('/api/questions')
  bank.value = all.data || []
  bankAll.value = true
  bankFetched.value = true
  return bank.value
}

async function open(kp) {
  const id = pickId(kp)
  if (!id) { ElMessage.warning('该节点没有关联知识点，无法挂题'); return }
  kpId.value = id
  kpName.value = pickName(kp)
  linkIds.value = []
  linkIds0.value = []
  linkKey.value = ''
  loading.value = true
  visible.value = true
  try {
    // 已挂集合走现成同路径 GET（回裸数组，含 content/type），题库候选走 fetchBank（带缓存）
    const [cur, cand] = await Promise.all([
      request.get(`/api/learning/knowledge-points/${id}/questions`),
      fetchBank(),
    ])
    const linked = cur.data || []
    linkIds.value = linked.map(q => q.id)
    linkIds0.value = linkIds.value.slice()
    // 已挂但不在候选池里的题（跳专业挂的 / 不属当前筛子）必须仍然可见可取消：
    // 否则用户看到「已勾选 3 道」却找不到那 3 道，根本摘不掉
    const inCand = new Set(cand.map(q => q.id))
    pool.value = [...linked.filter(q => !inCand.has(q.id)).map(q => ({ ...q, outOfScope: true })), ...cand]
  } catch (e) {
    // 拉不到就保持空列表并允许重试，不把 401/网络错伪装成「题库是空的」
    ElMessage.error('题目列表加载失败，请稍后重试')
  }
  loading.value = false
}

function toggle(id) {
  const i = linkIds.value.indexOf(id)
  if (i >= 0) linkIds.value.splice(i, 1)
  else linkIds.value.push(id)
}

async function save() {
  if (!kpId.value || saving.value) return
  const add = linkIds.value.filter(i => !linkIds0.value.includes(i))
  const del = linkIds0.value.filter(i => !linkIds.value.includes(i))
  if (!add.length && !del.length) { visible.value = false; return }
  saving.value = true
  try {
    // 全量覆盖语义：一次提交当前勾选集合就是最终关联（后端本就如此，不拆挂/摘两次发）
    const res = await request.post(`/api/learning/knowledge-points/${kpId.value}/questions`,
                                   { question_ids: linkIds.value })
    ElMessage.success(`已挂 ${res.data.count ?? linkIds.value.length} 道题（新增 ${add.length}、摘除 ${del.length}）`)
    visible.value = false
    emit('bound', { kpId: kpId.value, count: res.data.count ?? linkIds.value.length })
  } catch (e) { /* 拦截器已给后端文案，不把失败静默掉 */ }
  saving.value = false
}

defineExpose({ open })
</script>

<style scoped>
.lk-tip { font-size: 13px; line-height: 1.7; color: var(--text-secondary, var(--text-muted)); margin-bottom: 10px; }
.lk-bar { display: flex; align-items: center; gap: 10px; }
.lk-count { font-size: 12px; color: var(--text-muted); white-space: nowrap; }
.lk-relaxed { margin-top: 8px; font-size: 12px; color: #b88230; }
.lk-list { max-height: 46vh; overflow: auto; margin-top: 10px; }
.lk-item { display: flex; align-items: center; gap: 8px; padding: 6px 4px; border-bottom: 1px solid var(--border-color, rgba(0, 0, 0, .06)); cursor: pointer; }
.lk-item:hover { background: rgba(99, 102, 241, .06); }
.lk-text { flex: 1; font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-primary); }
.lk-empty { padding: 18px 0; text-align: center; font-size: 13px; color: var(--text-muted); }
</style>
