<template>
  <div class="kg-view" :class="{ 'kg-embedded': embedded }">
    <div v-if="!embedded" class="page-header">
      <h1 class="page-title">知识图谱</h1>
      <p class="page-subtitle">知识点关系全景 · 前置依赖一目了然 · 点击节点查看详情</p>
    </div>

    <!-- v7.51：选维度期间只给一行占位，不把半成品状态端给用户——旧版先闪一下
         「按专业 + 0 个知识点 + 当前范围下还没有知识点」，再自己跳成有内容的
         路径图，用户读到的是两句自相矛盾的引导 -->
    <div v-if="bootstrapping" class="kg-booting">正在为你定位有内容的范围…</div>
    <template v-else>
    <!-- 工具栏 -->
    <div class="toolbar">
      <div class="toolbar-row">
        <el-radio-group v-model="mode" @change="onModeChange">
          <el-radio-button value="major">按专业</el-radio-button>
          <el-radio-button value="path">按路径</el-radio-button>
        </el-radio-group>

        <el-select
          v-if="mode === 'major'" v-model="majorId" filterable placeholder="选择专业"
          style="width: 200px" @change="loadGraph"
        >
          <el-option v-for="m in majors" :key="m.id" :label="m.name" :value="m.id" />
        </el-select>
        <el-select
          v-else v-model="pathId" filterable placeholder="选择学习路径"
          style="width: 240px" @change="loadGraph"
        >
          <el-option
            v-for="p in paths" :key="p.id"
            :label="p.title + (p.status !== 'published' ? `（${statusLabel(p.status)}）` : '')"
            :value="p.id"
          />
        </el-select>

        <el-radio-group v-model="layoutName">
          <el-radio-button value="cose">力导向</el-radio-button>
          <el-radio-button value="breadthfirst">层次</el-radio-button>
          <el-radio-button value="circle">环形</el-radio-button>
        </el-radio-group>

        <div class="toolbar-spacer"></div>
        <span class="stat-text">{{ graphLoading ? '加载中…' : `${nodes.length} 个知识点 · ${edges.length} 条关系` }}</span>
        <el-button type="primary" plain @click="openCreateKp">
          <el-icon><Plus /></el-icon> 新建知识点
        </el-button>
        <el-button type="primary" plain @click="openCreateEdge">
          <el-icon><Connection /></el-icon> 新建关系
        </el-button>
      </div>

      <!-- 图例 -->
      <div class="legend-row">
        <span class="legend-title">难度：</span>
        <span class="legend-item"><i class="dot" style="background:#10b981"></i>简单</span>
        <span class="legend-item"><i class="dot" style="background:#f59e0b"></i>中等</span>
        <span class="legend-item"><i class="dot" style="background:#ef4444"></i>困难</span>
        <el-divider direction="vertical" />
        <span class="legend-item"><i class="line solid"></i>前置依赖</span>
        <span class="legend-item"><i class="line dashed"></i>相关</span>
        <span class="legend-item"><i class="line dotted"></i>衍生</span>
        <el-divider direction="vertical" />
        <span class="legend-tip">拖拽节点调整位置 · 滚轮缩放 · 点击节点/边查看详情</span>
      </div>
    </div>

    <!-- 图谱：空态只留引导条一处（旧版它与组件内的「暂无图谱数据」上下叠在
         一起，两句话讲同一件事还互相矛盾）；el-alert 默认插槽会顶替 description，
         所以正文写在插槽里 -->
      <el-alert v-if="!nodes.length" class="kg-empty" type="info" :closable="false" show-icon
                :title="graphLoading ? '正在加载图谱…' : `「${scopeName}」下还没有知识点`">
        <p class="kg-empty-desc">{{ emptyDesc }}</p>
        <el-button v-if="fallbackCandidate && !graphLoading" size="small" type="primary" plain @click="useFallback">
          改看{{ fallbackCandidate.kind }}「{{ fallbackCandidate.title }}」（{{ fallbackCandidate.count }} 个知识点）
        </el-button>
      </el-alert>
      <div v-else class="graph-card">
        <KnowledgeGraph
          :nodes="nodes" :edges="edges" :layout="layoutName"
          height="560px" :editable="true"
          @node-tap="onNodeTap" @edge-tap="onEdgeTap"
        />
        <div v-if="!edges.length" class="edge-none">这 {{ nodes.length }} 个知识点之间还没有建立任何关系</div>
      </div>
    </template>

    <!-- 节点详情对话框 -->
    <el-dialog v-model="nodeDlg" :title="currentNode?.name || '知识点详情'" width="480px">
      <template v-if="currentNode">
        <div class="detail-meta">
          <el-tag size="small" :type="diffTagType(currentNode.difficulty)">{{ diffLabel(currentNode.difficulty) }}</el-tag>
          <el-tag v-if="currentNode.chapter_name" size="small" effect="plain">{{ currentNode.chapter_name }}</el-tag>
        </div>
        <p class="detail-desc">{{ currentNode.description || '暂无简介' }}</p>
        <div class="detail-questions" v-loading="loadingQ">
          <template v-if="nodeQuestions.length">
            <div class="dq-head">关联题目（{{ nodeQuestions.length }}）</div>
            <div v-for="q in nodeQuestions.slice(0, 5)" :key="q.id" class="dq-item">
              <span class="q-type">{{ typeLabel(q.type) }}</span>
              <span class="q-content">{{ q.content }}</span>
            </div>
            <div v-if="nodeQuestions.length > 5" class="dq-more">等 {{ nodeQuestions.length }} 道题</div>
          </template>
          <div v-else-if="!loadingQ" class="dq-empty">
            该知识点暂无关联题目
            <el-button size="small" text type="warning" @click="openBind">去挂题 →</el-button>
          </div>
        </div>
        <!-- v7.43 方案 A5：节点弹层露出本人资产（资料/笔记），全部复用现端点，后端零改动 -->
        <div class="detail-assets" v-loading="loadingAssets">
          <div class="da-block" v-if="nodeMaterials.length">
            <div class="dq-head">我的资料（{{ nodeMaterials.length }}）</div>
            <div v-for="m in nodeMaterials.slice(0, 3)" :key="'mat' + m.id" class="da-item" @click="openNodeMaterial(m)">
              <span class="da-kind">{{ matKindLabel(m) }}</span>
              <span class="da-title">{{ m.title }}</span>
            </div>
            <div v-if="nodeMaterials.length > 3" class="dq-more">等 {{ nodeMaterials.length }} 份，去资料库查看全部</div>
          </div>
          <div class="da-block" v-else-if="!loadingAssets">
            <div class="dq-head">我的资料</div>
            <div class="da-empty">
              该知识点暂无你的资料
              <el-button size="small" text type="primary" @click="goMaterialLib">去资料库生成 →</el-button>
            </div>
          </div>
          <div class="da-block" v-if="nodeNote">
            <div class="dq-head">我的笔记</div>
            <p class="da-note">{{ nodeNote.content.slice(0, 120) }}{{ nodeNote.content.length > 120 ? '…' : '' }}</p>
            <div class="da-note-meta">更新于 {{ nodeNote.updated_at || '未知' }} · 完整笔记请到知识库查看</div>
          </div>
        </div>
      </template>
      <template #footer>
        <!-- v7.55 没题就别说「练习」：该 KP 在 question_knowledge_point 里没行时
             practice/start 必回 404（与 v7.54「我的知识点」同一根因），这里改成给挂题入口 -->
        <el-button v-if="currentNode && nodeQuestions.length" type="primary"
                   @click="practiceFromKp">针对此知识点练习（可选 {{ nodeQuestions.length }} 题）</el-button>
        <el-button v-if="currentNode && !loadingQ && !nodeQuestions.length" type="warning"
                   @click="openBind">先给该知识点挂题</el-button>
        <el-button type="danger" plain :disabled="!currentNode" @click="deprecateKp">下线该知识点</el-button>
        <el-button @click="nodeDlg = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 边详情对话框 -->
    <el-dialog v-model="edgeDlg" title="知识点关系" width="440px">
      <template v-if="currentEdge">
        <div class="edge-flow">
          <div class="edge-node">
            <span class="edge-node-label">{{ sourceName(currentEdge.source) }}</span>
            <span class="edge-node-role">源 · {{ relationLabel(currentEdge.relation_type) }}</span>
          </div>
          <el-icon class="edge-arrow" :size="22" color="#06b6d4"><Right /></el-icon>
          <div class="edge-node">
            <span class="edge-node-label">{{ sourceName(currentEdge.target) }}</span>
            <span class="edge-node-role">目标</span>
          </div>
        </div>
        <p class="detail-desc">关系类型：{{ relationLabel(currentEdge.relation_type) }} · 强度 {{ currentEdge.weight ?? 1 }}</p>
      </template>
      <template #footer>
        <el-button type="danger" plain @click="removeEdge">删除该关系</el-button>
        <el-button @click="edgeDlg = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- 新建知识点（全民共建） -->
    <el-dialog v-model="kpDlg" title="新建知识点" width="520px">
      <el-form :model="kpForm" label-width="90px">
        <el-form-item label="专业" required>
          <el-select v-model="kpForm.major_id" filterable style="width: 100%" @change="onKpMajorChange">
            <el-option v-for="m in majors" :key="m.id" :label="m.name" :value="m.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="课程" required>
          <el-select v-model="kpForm.course_id" filterable :disabled="!kpForm.major_id" style="width: 100%" @change="onKpCourseChange">
            <el-option v-for="c in kpCourses" :key="c.id" :label="c.name" :value="c.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="章节" required>
          <el-select v-model="kpForm.chapter_id" filterable :disabled="!kpForm.course_id" style="width: 100%">
            <el-option v-for="ch in kpChapters" :key="ch.id" :label="ch.name" :value="ch.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="名称" required>
          <el-input v-model="kpForm.name" maxlength="80" placeholder="知识点名称" />
        </el-form-item>
        <el-form-item label="难度">
          <el-radio-group v-model="kpForm.difficulty">
            <el-radio value="easy">简单</el-radio>
            <el-radio value="medium">中等</el-radio>
            <el-radio value="hard">困难</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="简介">
          <el-input v-model="kpForm.description" type="textarea" :rows="3" placeholder="一句话描述该知识点" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="kpDlg = false">取消</el-button>
        <el-button type="primary" :loading="savingKp" @click="createKp">创建</el-button>
      </template>
    </el-dialog>

    <!-- 新建关系（全民共建） -->
    <el-dialog v-model="edgeCreateDlg" title="新建知识点关系" width="520px">
      <el-alert
        v-if="nodes.length < 2" type="warning" :closable="false"
        title="当前图谱知识点不足 2 个，请先创建知识点" style="margin-bottom: 14px"
      />
      <el-form :model="edgeForm" label-width="110px">
        <el-form-item label="源知识点（前）" required>
          <el-select v-model="edgeForm.source_id" filterable style="width: 100%">
            <el-option
              v-for="n in nodes" :key="n.id"
              :label="`${n.name}（${n.chapter_name || ''}）`" :value="n.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="目标知识点" required>
          <el-select v-model="edgeForm.target_id" filterable style="width: 100%">
            <el-option
              v-for="n in nodes" :key="n.id"
              :label="`${n.name}（${n.chapter_name || ''}）`" :value="n.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="关系类型">
          <el-radio-group v-model="edgeForm.relation_type">
            <el-radio value="prerequisite">前置依赖</el-radio>
            <el-radio value="related">相关</el-radio>
            <el-radio value="derived">衍生</el-radio>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <div class="form-hint">前置依赖：源知识点是目标知识点的基础，箭头由源指向目标</div>
      <template #footer>
        <el-button @click="edgeCreateDlg = false">取消</el-button>
        <el-button type="primary" :loading="savingEdge" :disabled="nodes.length < 2" @click="createEdge">创建</el-button>
      </template>
    </el-dialog>

    <!-- AI 学习助手 -->
    <AIChatDialog :context="aiContext" :suggestions="aiSuggestions" />

    <!-- v7.55 挂题面板（与「我的知识点」、节点学习页共用）：只有专业维度才拿 majorId 筛候选，
         路径维度下 majorId 是不相关的残留值（实测它默认停在 majors[0]），传进去会把候选筛空 -->
    <KpQuestionBindDialog ref="bindRef" :major-id="mode === 'major' ? majorId : null" @bound="onQuestionsBound" />
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Connection, Right } from '@element-plus/icons-vue'
import request from '../utils/request'
import KnowledgeGraph from '../components/KnowledgeGraph.vue'
import AIChatDialog from '../components/AIChatDialog.vue'
import KpQuestionBindDialog from '../components/KpQuestionBindDialog.vue'

const router = useRouter()
const route = useRoute()

// v7.49 知识图谱结合进「我的知识点」：内嵌于宿主页时隐去本页页头，标题交由宿主统一给出
const props = defineProps({ embedded: { type: Boolean, default: false } })

// ── 数据源与图谱 ──
const mode = ref('major')
const majorId = ref(null)
const pathId = ref(null)
const majors = ref([])
const paths = ref([])
const nodes = ref([])
const edges = ref([])
const layoutName = ref('cose')
const graphLoading = ref(false)
// 首屏维度未定前先不渲染图谱（避开“空图→自动跳路径”的闪烁）
const bootstrapping = ref(true)

// 空态要说清「看的到底是哪个范围」与「下一步去哪」：真库实测 21 个专业里
// 只有一个专业挂了知识点（其余 20 个选了就是一片空），光写“换个专业/路径看看”
// 等于没说（v7.51）。
const scopeName = computed(() => mode.value === 'path'
  ? (paths.value.find(p => p.id === pathId.value)?.title || '当前路径')
  : (majors.value.find(m => m.id === majorId.value)?.name || '当前专业'))
const emptyDesc = computed(() => mode.value === 'path'
  ? '这条路径还没有引用知识点，可先去路径详情加入学习节点，或改看下方有内容的范围。'
  : '该专业下还没有沉淀知识点，可改看下方有内容的范围，或用「新建知识点」为一个章节沉淀第一个节点。')
// 挑一份真能看出关系的路径做候选（bestPath 同源：按 nodes_count 降序）
const fallbackCandidate = computed(() => {
  const p = bestPath()
  if (!p || (mode.value === 'path' && p.id === pathId.value)) return null
  return { kind: '路径', title: p.title, count: p.nodes_count, run: () => pickPath(p.id) }
})

function pickPath(id) {
  mode.value = 'path'
  pathId.value = id
  loadGraph()
}

const useFallback = () => fallbackCandidate.value?.run?.()

// ── AI 助手上下文 ──
const aiContext = computed(() => {
  const scope = mode.value === 'path'
    ? `路径「${paths.value.find(p => p.id === pathId.value)?.title || ''}」`
    : `专业「${majors.value.find(m => m.id === majorId.value)?.name || ''}」`
  const diffs = nodes.value.reduce((acc, n) => { acc[n.difficulty] = (acc[n.difficulty] || 0) + 1; return acc }, {})
  return `学习者正在「知识图谱」页查看${scope}的知识图谱，共 ${nodes.value.length} 个知识点、${edges.value.length} 条关系边` +
    `（简单 ${diffs.easy || 0} / 中等 ${diffs.medium || 0} / 困难 ${diffs.hard || 0}）。想弄懂知识点之间的关系和学习顺序。`
})
const aiSuggestions = [
  '结合图谱帮我规划复习顺序',
  '先学哪个知识点收益最大？',
  '图谱里的依赖关系怎么看？',
]

const loadMajors = async () => {
  try {
    const res = await request.get('/api/majors')
    majors.value = res.data || []
    if (!majorId.value && majors.value.length) {
      majorId.value = majors.value[0].id
    }
  } catch (e) { /* 拦截器已提示 */ }
}

const loadPaths = async () => {
  try {
    const res = await request.get('/api/learning/paths')
    paths.value = res.data || []
  } catch (e) { paths.value = [] }
}

const loadGraph = async () => {
  if (mode.value === 'major' && !majorId.value) return
  if (mode.value === 'path' && !pathId.value) return
  graphLoading.value = true
  try {
    const params = mode.value === 'major' ? { major_id: majorId.value } : { path_id: pathId.value }
    const res = await request.get('/api/learning/knowledge-graph', { params })
    nodes.value = res.data.nodes || []
    edges.value = res.data.edges || []
  } catch (e) {
    nodes.value = []
    edges.value = []
  }
  graphLoading.value = false
}

const onModeChange = async () => {
  if (mode.value === 'path' && paths.value.length === 0) {
    await loadPaths()
    if (paths.value.length && !pathId.value) pathId.value = paths.value[0].id
  }
  loadGraph()
}

// ── 节点详情 ──
const nodeDlg = ref(false)
const currentNode = ref(null)
const nodeQuestions = ref([])
const loadingQ = ref(false)

// v7.43 方案 A5：弹层资产区 —— 复用 A1 的 materials?knowledge_point_id 与现成 kp-notes，两请求并行不阻塞题目加载
const nodeMaterials = ref([])
const nodeNote = ref(null)
const loadingAssets = ref(false)
// v7.45：形态中文名改取资料行的 kind_name（后端 material_kind_name 单一来源），
// 原本地表与后端全名不一致，已删
const matKindLabel = (m) => m.kind_name || m.kind

const loadNodeAssets = async (kpId) => {
  loadingAssets.value = true
  try {
    const [matRes, noteRes] = await Promise.all([
      request.get('/api/learning/materials', { params: { knowledge_point_id: kpId } }),
      request.get('/api/learning/kp-notes', { params: { knowledge_point_id: kpId } }),
    ])
    nodeMaterials.value = matRes.data.items || []
    nodeNote.value = noteRes.data?.content ? noteRes.data : null
  } catch (e) {
    nodeMaterials.value = []
    nodeNote.value = null
  }
  loadingAssets.value = false
}

const openNodeMaterial = (m) => {
  nodeDlg.value = false
  router.push(`/learning/materials?material=${m.id}`)
}
const goMaterialLib = () => {
  nodeDlg.value = false
  router.push('/learning/materials')
}

const onNodeTap = async (n) => {
  currentNode.value = n
  nodeQuestions.value = []
  nodeMaterials.value = []
  nodeNote.value = null
  nodeDlg.value = true
  loadingQ.value = true
  loadNodeAssets(n.id)
  try {
    const res = await request.get(`/api/learning/knowledge-points/${n.id}/questions`)
    nodeQuestions.value = res.data || []
  } catch (e) { nodeQuestions.value = [] }
  loadingQ.value = false
}

const practiceFromKp = async () => {
  if (!currentNode.value) return
  try {
    const res = await request.post('/api/learning/practice/start', {
      knowledge_point_id: currentNode.value.id,
      count: Math.min(10, nodeQuestions.value.length || 10),
      title: `知识点练习 · ${currentNode.value.name}`,
    })
    nodeDlg.value = false
    router.push(`/learning/practice/${res.data.session_id}`)
  } catch (e) { /* 拦截器已提示 */ }
}

// v7.55 就地挂题：挂完重拉本节点题集，按钮文案从「先挂题」切回「针对此知识点练习」
const bindRef = ref(null)
const openBind = () => { if (currentNode.value) bindRef.value?.open(currentNode.value) }
const onQuestionsBound = async () => {
  if (!currentNode.value) return
  loadingQ.value = true
  try {
    const res = await request.get(`/api/learning/knowledge-points/${currentNode.value.id}/questions`)
    nodeQuestions.value = res.data || []
  } catch (e) { nodeQuestions.value = [] }
  loadingQ.value = false
  // 不再补第二条 toast：组件内部已报「已挂 N 道题」，叠两条只会遮挡画面
}

const deprecateKp = async () => {
  if (!currentNode.value) return
  try {
    await ElMessageBox.confirm(
      `下线后「${currentNode.value.name}」将不再出现在图谱与新路径中（历史数据保留），确定下线？`,
      '下线知识点', { type: 'warning' }
    )
  } catch { return }
  try {
    await request.delete(`/api/learning/knowledge-points/${currentNode.value.id}`)
    ElMessage.success('已下线')
    nodeDlg.value = false
    loadGraph()
  } catch (e) { /* 拦截器已提示 */ }
}

// ── 边详情 ──
const edgeDlg = ref(false)
const currentEdge = ref(null)

const onEdgeTap = (e) => {
  currentEdge.value = e
  edgeDlg.value = true
}

const sourceName = (kpId) => nodes.value.find(n => n.id === kpId)?.name || `#${kpId}`

const removeEdge = async () => {
  if (!currentEdge.value) return
  try {
    await ElMessageBox.confirm('确定删除该知识点关系？', '删除关系', { type: 'warning' })
  } catch { return }
  try {
    await request.delete(`/api/learning/knowledge-edges/${currentEdge.value.id}`)
    ElMessage.success('已删除')
    edgeDlg.value = false
    loadGraph()
  } catch (e) { /* 拦截器已提示 */ }
}

// ── 新建知识点（教师） ──
const kpDlg = ref(false)
const savingKp = ref(false)
const kpCourses = ref([])
const kpChapters = ref([])
const kpForm = ref({ major_id: null, course_id: null, chapter_id: null, name: '', difficulty: 'easy', description: '' })

const openCreateKp = () => {
  kpForm.value = { major_id: majorId.value, course_id: null, chapter_id: null, name: '', difficulty: 'easy', description: '' }
  kpCourses.value = []
  kpChapters.value = []
  if (kpForm.value.major_id) loadKpCourses()
  kpDlg.value = true
}

const loadKpCourses = async () => {
  try {
    const res = await request.get('/api/courses', { params: { major_id: kpForm.value.major_id } })
    kpCourses.value = res.data || []
  } catch (e) { kpCourses.value = [] }
}

const loadKpChapters = async () => {
  try {
    const res = await request.get('/api/chapters', { params: { course_id: kpForm.value.course_id } })
    kpChapters.value = res.data || []
  } catch (e) { kpChapters.value = [] }
}

const onKpMajorChange = () => {
  kpForm.value.course_id = null
  kpForm.value.chapter_id = null
  kpCourses.value = []
  kpChapters.value = []
  if (kpForm.value.major_id) loadKpCourses()
}

const onKpCourseChange = () => {
  kpForm.value.chapter_id = null
  kpChapters.value = []
  if (kpForm.value.course_id) loadKpChapters()
}

const createKp = async () => {
  const f = kpForm.value
  if (!f.chapter_id) { ElMessage.warning('请选择章节'); return }
  if (!f.name.trim()) { ElMessage.warning('请填写知识点名称'); return }
  savingKp.value = true
  try {
    await request.post('/api/learning/knowledge-points', {
      chapter_id: f.chapter_id,
      name: f.name.trim(),
      difficulty: f.difficulty,
      description: f.description.trim() || null,
    })
    ElMessage.success('知识点已创建')
    kpDlg.value = false
    loadGraph()
  } catch (e) { /* 拦截器已提示 */ }
  savingKp.value = false
}

// ── 新建关系（教师） ──
const edgeCreateDlg = ref(false)
const savingEdge = ref(false)
const edgeForm = ref({ source_id: null, target_id: null, relation_type: 'prerequisite' })

const openCreateEdge = () => {
  edgeForm.value = { source_id: null, target_id: null, relation_type: 'prerequisite' }
  edgeCreateDlg.value = true
}

const createEdge = async () => {
  const f = edgeForm.value
  if (!f.source_id || !f.target_id) { ElMessage.warning('请选择两个知识点'); return }
  if (f.source_id === f.target_id) { ElMessage.warning('不能选择同一个知识点'); return }
  savingEdge.value = true
  try {
    await request.post('/api/learning/knowledge-edges', f)
    ElMessage.success('关系已创建')
    edgeCreateDlg.value = false
    loadGraph()
  } catch (e) { /* 拦截器已提示 */ }
  savingEdge.value = false
}

// ── 文案工具 ──（题型/难度 v4.6.1 收敛至 utils/enums 单一来源，简称统一为全称）
import { difficultyLabel, typeLabel } from '../utils/enums'
const diffLabel = difficultyLabel
const diffTagType = (d) => ({ easy: 'success', medium: 'warning', hard: 'danger' }[d] || 'info')
const statusLabel = (s) => ({ draft: '草稿', published: '已发布', archived: '已归档' }[s] || s)
const relationLabel = (t) => ({ prerequisite: '前置依赖', related: '相关', derived: '衍生' }[t] || t)

// 按节点数挑一份最能看出关系的路径（paths[0] 常是刚建的空路径）
const bestPath = () => (paths.value || [])
  .filter(p => (p.nodes_count || 0) > 0)
  .sort((a, b) => (b.nodes_count || 0) - (a.nodes_count || 0))[0] || null

onMounted(async () => {
  // 整个选维度过程不渲染，结束后才把图谱交给用户：否则首屏会先闪一下
  // 「0 个知识点 + 空态引导」再自动跳成有内容的路径图（v7.51）。
  try {
    // 支持 ?path_id= 直达：自动切到“按路径”模式并加载该路径的知识图谱（自由主题闭环会导流到这里）
    const qpid = Number(route.query.path_id)
    if (qpid) {
      mode.value = 'path'
      await loadPaths()
      pathId.value = qpid
      await loadGraph()
      return
    }
    // 默认维度不再写死「按专业」：专业树未必挂过知识点，图谱多由学习路径产生，
    // 落错维度首屏就是一片空图，看着像功能坏了。先试专业，空了再取有节点的路径。
    await Promise.all([loadMajors(), loadPaths()])
    if (majorId.value) await loadGraph()
    if (!nodes.value.length) {
      const p = bestPath()
      if (p) {
        mode.value = 'path'
        pathId.value = p.id
        await loadGraph()
      }
    }
  } finally {
    bootstrapping.value = false
  }
})
</script>

<style scoped>
.kg-view {
  padding: 20px;
  max-width: 1200px;
}
.kg-embedded { padding: 0; max-width: none; }

.page-header {
  margin-bottom: 20px;
}

.page-title {
  font-size: 26px;
  font-weight: 700;
  margin: 0 0 6px;
  color: var(--text-primary);
}

.page-subtitle {
  font-size: 14px;
  color: var(--text-muted);
  margin: 0;
}

.toolbar {
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 14px;
  padding: 14px 18px;
  margin-bottom: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.toolbar-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.toolbar-spacer {
  flex: 1;
}

.stat-text {
  font-size: 13px;
  color: var(--text-muted);
  white-space: nowrap;
}

.legend-row {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-muted);
}

.legend-title {
  font-weight: 600;
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  display: inline-block;
}

.line {
  width: 22px;
  height: 0;
  border-top: 2px solid #64748b;
  display: inline-block;
}

.line.dashed { border-top-style: dashed; }
.line.dotted { border-top-style: dotted; }

.legend-tip {
  opacity: 0.85;
}

.graph-card {
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 14px;
  padding: 8px;
  box-shadow: 0 4px 20px rgba(0, 0, 0, 0.05);
}

.kg-empty { margin-bottom: 12px; }

.kg-booting {
  padding: 26px 18px;
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 14px;
  color: var(--text-muted);
  font-size: 13px;
}

.kg-empty-desc { margin: 0 0 8px; font-size: 13px; line-height: 1.6; }

.edge-none {
  font-size: 12px;
  color: var(--text-muted);
  text-align: center;
  padding: 4px 8px 6px;
}

.detail-meta {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}

.detail-desc {
  font-size: 14px;
  color: var(--text-muted);
  line-height: 1.7;
  margin: 0 0 14px;
}

.detail-questions {
  border-top: 1px dashed var(--border-color);
  padding-top: 12px;
  min-height: 40px;
}

.dq-head {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 8px;
}

.dq-item {
  display: flex;
  gap: 8px;
  align-items: baseline;
  padding: 5px 0;
}

.q-type {
  font-size: 11px;
  color: #06b6d4;
  background: rgba(6, 182, 212, 0.1);
  border-radius: 4px;
  padding: 1px 6px;
  flex-shrink: 0;
}

.q-content {
  font-size: 13px;
  color: var(--text-primary);
  display: -webkit-box;
  -webkit-line-clamp: 1;
  line-clamp: 1;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.dq-more {
  font-size: 12px;
  color: var(--text-muted);
  margin-top: 4px;
}

.dq-empty {
  font-size: 13px;
  color: var(--text-muted);
}

/* v7.43 A5：节点弹层资产区 */
.detail-assets {
  border-top: 1px dashed var(--border-color);
  margin-top: 12px;
  padding-top: 12px;
  min-height: 32px;
}
.da-block + .da-block { margin-top: 10px; }
.da-item {
  display: flex;
  gap: 8px;
  align-items: baseline;
  padding: 5px 8px;
  border-radius: 6px;
  cursor: pointer;
}
.da-item:hover { background: var(--bg-hover, rgba(6, 182, 212, 0.08)); }
.da-kind {
  flex-shrink: 0;
  font-size: 12px;
  color: #06b6d4;
}
.da-title {
  font-size: 13px;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.da-empty {
  font-size: 13px;
  color: var(--text-muted);
}
.da-note {
  font-size: 13px;
  color: var(--text-primary);
  margin: 0;
  white-space: pre-wrap;
  word-break: break-all;
}
.da-note-meta {
  font-size: 12px;
  color: var(--text-muted);
  margin-top: 4px;
}

.edge-flow {
  display: flex;
  align-items: center;
  gap: 14px;
  justify-content: center;
  margin-bottom: 14px;
}

.edge-node {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 14px 10px;
  background: linear-gradient(135deg, rgba(6, 182, 212, 0.08), rgba(8, 145, 178, 0.04));
  border: 1px solid rgba(6, 182, 212, 0.25);
  border-radius: 10px;
}

.edge-node-label {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  text-align: center;
}

.edge-node-role {
  font-size: 11px;
  color: var(--text-muted);
}

.edge-arrow {
  flex-shrink: 0;
}

.form-hint {
  font-size: 12px;
  color: var(--text-muted);
  line-height: 1.5;
}
</style>
