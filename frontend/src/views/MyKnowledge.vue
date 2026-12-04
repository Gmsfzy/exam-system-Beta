 <template>
  <div class="my-knowledge">
    <div class="page-header">
      <div>
        <h1 class="page-title">我的知识库</h1>
        <p class="page-subtitle">你积累下来的知识点 · 总结笔记 · 熟悉程度 · 温习提醒 · 关联文档</p>
      </div>
      <div class="header-right">
        <el-tag v-if="total" type="info" effect="plain">共 {{ total }} 个知识点</el-tag>
        <el-radio-group v-model="mode" size="default">
          <el-radio-button value="list">列表</el-radio-button>
          <el-radio-button value="map">掌握地图</el-radio-button>
          <el-radio-button value="graph">知识图谱</el-radio-button>
        </el-radio-group>
      </div>
    </div>

    <!-- v7.49 知识图谱结合进本页：第三视图直接内嵌完整图谱，按专业/路径取数，独立于「我的知识点」总数 -->
    <div v-if="mode === 'graph'" class="graph-embed">
      <KnowledgeGraphView embedded />
    </div>

    <!-- v7.43 方案 A8：空态即引导——说清点亮来源（刷题/生成教案/写笔记）并给直达入口 -->
    <el-empty v-else-if="!loading && !total"
              description="还没有积累：刷几道题、用 AI 生成 1 份教案或写一篇总结笔记，即可点亮第一个知识点" :image-size="80">
      <el-button type="primary" @click="$router.push('/learning/materials')">去资料库生成</el-button>
      <el-button @click="$router.push('/learning/paths')">去学习路径</el-button>
      <el-button @click="$router.push('/learning/practice')">去自由刷题</el-button>
    </el-empty>

    <template v-else>
      <!-- 列表模式 -->
      <div v-if="mode === 'list'" v-loading="loading" class="list-layout">
        <div class="panel tree-panel">
          <el-tree ref="treeRef" :data="treeData" node-key="key" highlight-current default-expand-all
                   :expand-on-click-node="false" @node-click="onTreeClick">
            <template #default="{ data: node }">
              <span class="tree-node">
                <span class="tree-label">{{ node.label }}</span>
                <span v-if="node.count != null" class="tree-count">{{ node.count }}</span>
              </span>
            </template>
          </el-tree>
        </div>

        <div class="cards-area">
          <!-- v7.53 温习闭环：本页此前只有一个点了没反应的「需温习」标签，到期队列只能去
               今日学习页做；现在本页直接取队列，答完当场回写掌握度 -->
          <div v-if="dueTotal" class="panel review-bar">
            <span class="rb-text">今日到期温习 <b>{{ dueTotal }}</b> 题 · 答对答错都会改掌握度</span>
            <el-button size="small" type="warning" plain @click="startAllReview">开始温习</el-button>
          </div>
          <ReviewTray ref="trayRef" term="温习" :scope-label="trayScope" @empty="loadDue" @finished="onReviewDone" />

          <!-- v7.54 补因引导：nfpz 这类账号整页都是「未触达 / 0%」，以前只摆一排空环
               不说明为什么，用户读成「这个页面坏了」；现在说清掌握度从哪来并给直达 -->
          <el-alert v-if="allUntouched" class="panel kp-hint" type="info" :closable="false" show-icon
                    title="这一屏知识点全是 0%——掌握度只在刷题、作业订正与温习时写入，光生成教案不会让它动">
            <div class="hint-body">
              <!-- v7.54 实测纠偏：当时以为点「练 5 题」就能产生数据，真机发现该知识点
                   底下一道题都没挂时这个入口只会回 404，文案不能承诺一个做不到的动作 -->
              先把卡片上的题挂上再点「练 N 题」当场产生数据，或
              <a class="hint-link" @click="$router.push('/learning/practice')">去自由刷题</a> ·
              <a class="hint-link" @click="$router.push('/learning/wrong')">重做错题本</a>
            </div>
          </el-alert>

          <div v-if="!filteredKps.length" class="panel"><el-empty :image-size="52" description="该范围暂无知识点" /></div>
          <div class="kp-grid">
            <div v-for="kp in filteredKps" :key="kp.knowledge_point_id" class="panel kp-card"
                 :data-kp="kp.knowledge_point_id" :class="{ 'kp-focus': kp.knowledge_point_id === focusKpId }"
                 @contextmenu.prevent="kpMenu($event, kp)">
              <div class="kp-top">
                <el-progress type="circle" :width="58" :stroke-width="5"
                             :percentage="Math.round(kp.mastery_shown)" :color="masteryColor(kp.mastery_shown)" />
                <div class="kp-info">
                  <div class="kp-name" :title="kp.name">{{ kp.name }}</div>
                  <div class="kp-tags">
                    <el-tag size="small" :type="statusType(kp.level_status)" effect="plain">
                      {{ statusLabel(kp.level_status) }}
                    </el-tag>
                    <!-- v7.53：这个标签此前是纯展示、点了什么也不发生；现在就地取该知识点的到期卡 -->
                    <el-tag v-if="kp.decay_risk" size="small" type="danger" class="tag-btn"
                            title="只温习这个知识点到期的复习卡" @click.stop="startKpReview(kp)">⚠ 需温习</el-tag>
                    <!-- v7.54：wrong_count 后端 v7.9 起就在下发，卡片一直没显——
                         它是「未触达 ≠ 没得练」的唯一线索 -->
                    <el-tag v-if="kp.wrong_count" size="small" type="danger" effect="plain"
                            :title="`该知识点下有 ${kp.wrong_count} 道未掌握的错题，点下方「练 N 题」可一并练到`">错题 {{ kp.wrong_count }}</el-tag>
                  </div>
                </div>
              </div>
              <div class="kp-note" :class="{ empty: !kp.note_excerpt }" @click="openNote(kp)">
                <template v-if="kp.note_excerpt">
                  <el-icon size="13"><Notebook /></el-icon> {{ kp.note_excerpt }}
                </template>
                <template v-else>＋ 点击为此知识点写总结笔记</template>
              </div>
              <!-- 知识库↔资料库：同一个知识点下沉的教案/讲义/总结就地可看，不必去资料库再找 -->
              <div v-if="kp.material_count" class="kp-mats">
                <span class="kp-mats-head" @click="toggleMats(kp)">
                  <el-icon size="13"><Tickets /></el-icon>
                  关联文档 {{ kp.material_count }} 份
                  <span class="kp-mats-caret">{{ isExpanded(kp) ? '▲' : '▼' }}</span>
                  <!-- v7.53：后端下发的是该知识点的全量资料，material_count 恒等于
                       materials.length，原先挂在列表末尾的「看全部」一行实测永不渲染；
                       深链改放在标题行，只要有关联文档就可达 -->
                  <span class="kp-mats-link" @click.stop="goMaterials(kp)">在资料库筛选 →</span>
                </span>
                <ul v-if="isExpanded(kp)" class="kp-mats-list">
                  <li v-for="m in kp.materials" :key="m.id" @click="openMaterial(m)">
                    <em class="mat-kind">{{ m.kind_name || m.kind }}</em>
                    <span class="mat-title" :title="m.title">{{ m.title }}</span>
                  </li>
                </ul>
              </div>
              <!-- v7.43 方案 A6：KP→路径反链，点击直达路径详情 -->
              <div v-if="kp.in_paths && kp.in_paths.length" class="kp-paths">
                <span v-for="p in kp.in_paths" :key="p.path_id" class="kp-path-tag"
                      @click="$router.push(`/learning/paths/${p.path_id}`)">🛤 属于路径「{{ p.title }}」→</span>
              </div>
              <!-- v7.62 「我的知识点」↔「学习计划」联动：该 KP 挂在哪些进行中计划的未完成任务上，点击直达计划 -->
              <div v-if="kp.in_plans && kp.in_plans.length" class="kp-plans">
                <span v-for="pl in kp.in_plans" :key="pl.task_id" class="kp-plan-tag"
                      :class="{ 'plan-over': pl.overdue }"
                      :title="pl.title"
                      @click="$router.push(`/learning/plan?plan=${pl.plan_id}`)">📅 {{ pl.plan_title }}{{ pl.due_date ? ' · ' + pl.due_date.slice(5) : '' }}{{ pl.overdue ? ' (逾期)' : '' }} →</span>
              </div>
              <div class="kp-foot">
                <span class="kp-time">{{ kp.last_verified_at ? '上次学习 ' + kp.last_verified_at.slice(0, 10) : '尚未学习' }}</span>
                <div class="kp-acts">
                  <!-- v7.54：掌握度一直来不了是因为本页只能看不能动——这里直接按
                       该知识点关联的题建一个真练习会话（practice/start 早就吃 knowledge_point_id）。
                       但实站发现 question_knowledge_point 在真实库里是 0 行，无题时该端点按设计
                       回 404，所以按钮改成只在真挂着题时出现，没题时给教师一个「挂题」入口 -->
                  <el-button v-if="kp.question_count" size="small" text type="success"
                             :loading="practiceKpId === kp.knowledge_point_id"
                             :title="`从该知识点关联的 ${kp.question_count} 道题里抽题做一次小练习，交卷即写掌握度`"
                             @click="startPractice(kp)">练 {{ practiceCount(kp) }} 题</el-button>
                  <el-button size="small" text type="warning"
                            :title="kp.question_count ? '管理该知识点关联的题目' : '该知识点还没挂题，练不了；先从题库选几道挂上来'"
                            @click="openLink(kp)">{{ kp.question_count ? '题目 ' + kp.question_count : '挂题' }}</el-button>
                  <!-- v7.53：以前要给某个知识点生成教案，得整页跳去资料库、在主题框里重打一遍名字；
                       就地生成会把该 KP 的 id 一并提交（后端从本版起按 id 锚定，不再拿名字去碰） -->
                  <el-dropdown size="small" trigger="click" @command="kind => genForKp(kp, kind)">
                    <el-button size="small" text type="warning" :loading="genKpId === kp.knowledge_point_id">
                      生成文档<el-icon size="11"><ArrowDown /></el-icon>
                    </el-button>
                    <template #dropdown>
                      <el-dropdown-menu>
                        <el-dropdown-item command="auto">自动选形态</el-dropdown-item>
                        <el-dropdown-item v-for="g in GEN_KINDS" :key="g.v" :command="g.v">{{ g.n }}</el-dropdown-item>
                      </el-dropdown-menu>
                    </template>
                  </el-dropdown>
                  <el-button size="small" text type="primary" @click="openNote(kp)">
                    {{ kp.has_note ? '编辑笔记' : '写笔记' }}
                  </el-button>
                  <!-- v7.62 联动：一键把本知识点排进一个进行中计划（复用 POST /plans/<id>/tasks） -->
                  <el-button size="small" text type="success" @click="openPlanPick(kp)">加入计划</el-button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 掌握地图模式 -->
      <div v-else class="map-layout">
        <div class="map-toolbar panel">
          <span class="map-label">专业范围</span>
          <el-select v-model="mapMajorId" size="small" style="width: 190px" @change="loadGraph">
            <el-option v-for="m in majors" :key="m.major_id" :label="m.major_name" :value="m.major_id" />
          </el-select>
          <!-- v7.51：默认只看自己的 5 个，而不是整个专业的 25 个——旧版 mine=1 只叠字段
               不过滤，顶标说「共 5 个」、地图画 25 个，两个数在同一屏互相打脸 -->
          <el-radio-group v-model="mapScope" size="small" @change="loadGraph">
            <el-radio-button value="mine">只看我的</el-radio-button>
            <el-radio-button value="all">全专业</el-radio-button>
          </el-radio-group>
          <!-- v7.51：密集图给一个换排版的口子。力导向适合看聚簇，层次适合看前置链；
               同一批节点换布局后重叠表现差异很大，不内置切换就只能手动拖 -->
          <el-radio-group v-model="mapLayout" size="small">
            <el-radio-button value="cose">力导向</el-radio-button>
            <el-radio-button value="breadthfirst">层次</el-radio-button>
          </el-radio-group>
          <span class="map-stat">{{ mapStatText }}</span>
          <div class="legend">
            <span class="legend-item"><i style="background:#ef4444"></i>生疏</span>
            <span class="legend-item"><i style="background:#f59e0b"></i>学习中</span>
            <span class="legend-item"><i style="background:#10b981"></i>已掌握</span>
            <span class="legend-item"><i style="background:#94a3b8"></i>未学习</span>
            <span class="legend-item"><i class="ring"></i>⚠ 需温习</span>
          </div>
        </div>

        <!-- v7.51：全图只剩灰色时，先说清“为什么灰”与“怎么点亮”，而不是让用户自己猜功能坏了。
             注：el-alert 的默认插槽会顶替 description，所以正文与按钮一起放在插槽里 -->
        <el-alert v-if="mapAllUntouched" class="map-hint" type="info" :closable="false" show-icon
                  title="节点全是灰色：这些知识点还没有你的作答记录">
          <p class="map-hint-desc">掌握度只来自刷题 / 作业 / 错题重做的判分结果，生成教案与写笔记不会改变颜色。
            做过题之后，节点会按生疏（红）→ 学习中（橙）→ 已掌握（绿）着色，悬停节点可看到具体百分比。</p>
          <div class="map-hint-actions">
            <el-button size="small" type="primary" @click="$router.push('/learning/practice')">去刷题</el-button>
            <el-button size="small" @click="$router.push('/learning/wrong')">重做错题</el-button>
            <el-button v-if="mapScope === 'mine' && graph.total" size="small" text type="primary"
                       @click="switchToAllScope">本专业的完整关系在这里 →</el-button>
          </div>
        </el-alert>

        <div class="panel graph-panel" v-loading="graphLoading">
          <KnowledgeGraph :nodes="graph.nodes" :edges="graph.edges" :mastery="true"
                          :ownership="mapScope === 'all'" :empty-hint="mapEmptyHint"
                          :layout="mapLayout" height="600px" @node-tap="onGraphTap" />
          <div class="map-foot">{{ mapFootText }}</div>
        </div>
      </div>
    </template>

    <!-- 笔记编辑弹窗 -->
    <el-dialog v-model="noteVisible" :title="`笔记：${noteKp?.name || ''}`" width="620px" destroy-on-close>
      <el-input v-model="noteText" type="textarea" :rows="10" maxlength="5000" show-word-limit
                placeholder="用自己的话总结这个知识点：核心概念、常见误区、记忆方法…（仅自己可见）" />
      <div class="note-toolbar">
        <el-button size="small" type="primary" plain :loading="polishing" @click="polishNote">
          <el-icon><MagicStick /></el-icon>&nbsp;AI 润色提炼
        </el-button>
        <span class="note-tip">润色基于当前输入，保留原意仅做结构化整理</span>
      </div>
      <template #footer>
        <el-button @click="noteVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveNote">保存</el-button>
      </template>
    </el-dialog>

    <!-- 文档预览：就地读完整内容，与资料库同一个渲染器 -->
    <el-dialog v-model="matVisible" :title="mat?.title" width="760px" top="6vh" destroy-on-close>
      <div v-if="mat" class="mat-head">
        <el-tag size="small" effect="plain">{{ mat.kind_name || mat.kind }}</el-tag>
        <span class="mat-head-meta">{{ mat.updated_at ? '更新于 ' + mat.updated_at.slice(0, 10) : '' }}</span>
        <el-button size="small" text type="primary" @click="matVisible = false">收起</el-button>
      </div>
      <el-scrollbar max-height="60vh">
        <MdView :content="mat?.content || ''" />
      </el-scrollbar>
    </el-dialog>

    <!-- v7.62 联动：选一个进行中计划，把本知识点排成一个「掌握…并完成配套练习」任务 -->
    <el-dialog v-model="planPick.visible" :title="`加入学习计划：${planPick.kp?.name || ''}`" width="480px" destroy-on-close>
      <div v-loading="planPick.loading">
        <el-empty v-if="!planPick.loading && !planPick.plans.length" description="还没有进行中的计划，先去「学习计划」建一个" />
        <div v-else class="plan-pick-list">
          <el-button v-for="pl in planPick.plans" :key="pl.id" class="plan-pick-item"
                     :loading="planPick.addingId === pl.id" @click="addKpToPlan(pl)">
            <span class="ppi-title">{{ pl.title }}</span>
            <span class="ppi-meta">{{ pl.tasks_done || 0 }}/{{ pl.tasks_total || 0 }} · {{ pl.status === 'paused' ? '已暂停' : '进行中' }}</span>
          </el-button>
        </div>
      </div>
    </el-dialog>

    <!-- v7.54 挂题 / v7.55 抽成共用组件（知识图谱与路径节点页现在也接同一个面板） -->
    <KpQuestionBindDialog ref="bindRef" :major-id="scope?.majorId || null" @bound="load" />
  </div>
</template>

<script setup>
import { ref, computed, onMounted, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { openMenu } from '../utils/contextMenu'
import request from '../utils/request'
import KnowledgeGraph from '../components/KnowledgeGraph.vue'
import KnowledgeGraphView from './KnowledgeGraphView.vue'
import MdView from '../components/MdView.vue'
import ReviewTray from '../components/ReviewTray.vue'
import KpQuestionBindDialog from '../components/KpQuestionBindDialog.vue'

// v7.45：资料形态名改取接口下发的 kind_name（后端 material_kind_name 单一来源），原本地短名表已删

const loading = ref(false)
const mode = ref('list')
const majors = ref([])
const total = ref(0)

// ── 数据加载：majors→courses→chapters→kps 层级 ──────────────────
async function load() {
  loading.value = true
  try {
    const res = await request.get('/api/learning/my-knowledge')
    majors.value = res.data.majors || []
    total.value = res.data.total || 0
    if (mapMajorId.value == null && majors.value.length) {
      mapMajorId.value = majors.value[0].major_id
    }
  } catch (e) { /* ignore */ }
  loading.value = false
}
onMounted(async () => {
  await load()
  if (route.query.mode === 'graph') mode.value = 'graph'
  focusFromQuery()
  loadDue()
})

// v7.43 方案 A6：/learning/my-knowledge?kp=<id> 深链定位（参照 v7.14 计划深链高亮同款模式），
// 资料库/错题本的「去学」链接都落在 cards 视图里滚动高亮 5s
const route = useRoute()
const focusKpId = ref(null)
function focusFromQuery() {
  const kp = Number(route.query.kp)
  if (!kp) return
  mode.value = 'list'
  scope.value = null
  focusKpId.value = kp
  nextTick(() => {
    const el = document.querySelector(`[data-kp="${kp}"]`)
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    setTimeout(() => { focusKpId.value = null }, 5000)
  })
}

// 左树数据
const treeData = computed(() => majors.value.map(m => ({
  key: `m-${m.major_id}`, label: m.major_name, scope: { majorId: m.major_id },
  count: countKps(m),
  children: (m.courses || []).map(c => ({
    key: `c-${c.course_id}`, label: c.name, scope: { majorId: m.major_id, courseId: c.course_id },
    count: (c.chapters || []).reduce((s, h) => s + h.knowledge_points.length, 0),
    children: (c.chapters || []).map(h => ({
      key: `h-${h.chapter_id}`, label: h.name,
      scope: { majorId: m.major_id, courseId: c.course_id, chapterId: h.chapter_id },
      count: h.knowledge_points.length,
    })),
  })),
})))

function countKps(m) {
  return (m.courses || []).reduce((s, c) =>
    s + (c.chapters || []).reduce((s2, h) => s2 + h.knowledge_points.length, 0), 0)
}

// 树筛选
const scope = ref(null)
function onTreeClick(node) { scope.value = node.scope || null }

const filteredKps = computed(() => {
  const s = scope.value
  const out = []
  for (const m of majors.value) {
    if (s && s.majorId && m.major_id !== s.majorId) continue
    for (const c of m.courses || []) {
      if (s && s.courseId && c.course_id !== s.courseId) continue
      for (const h of c.chapters || []) {
        if (s && s.chapterId && h.chapter_id !== s.chapterId) continue
        out.push(...h.knowledge_points)
      }
    }
  }
  return out
})

function masteryColor(v) {
  if (v >= 80) return '#10b981'
  if (v > 0) return '#f59e0b'
  return '#cbd5e1'
}
function statusLabel(s) { return { mastered: '已掌握', learning: '学习中', untouched: '未触达' }[s] || s }
function statusType(s) { return { mastered: 'success', learning: 'warning', untouched: 'info' }[s] || 'info' }

// ── 笔记编辑 + AI 润色 ─────────────────────────────────────────
const noteVisible = ref(false)
const noteKp = ref(null)
const noteText = ref('')
const saving = ref(false)
const polishing = ref(false)

async function openNote(kp) {
  noteKp.value = kp
  noteVisible.value = true
  noteText.value = ''
  try {
    const res = await request.get('/api/learning/kp-notes', { params: { knowledge_point_id: kp.knowledge_point_id } })
    noteText.value = res.data.content || ''
  } catch (e) { /* ignore */ }
}

async function saveNote() {
  if (!noteKp.value) return
  saving.value = true
  try {
    await request.put(`/api/learning/kp-notes/${noteKp.value.knowledge_point_id}`, { content: noteText.value })
    ElMessage.success('笔记已保存')
    noteVisible.value = false
    await load()
  } catch (e) { /* ignore */ }
  saving.value = false
}

async function polishNote() {
  if (!noteText.value.trim()) { ElMessage.warning('请先输入笔记内容'); return }
  if (!noteKp.value) return
  polishing.value = true
  try {
    const res = await request.post(`/api/learning/kp-notes/${noteKp.value.knowledge_point_id}/ai-polish`,
      { content: noteText.value })
    noteText.value = res.data.polished
    ElMessage.success('已用 AI 润色结果替换草稿')
  } catch (e) { /* 拦截器已提示（AI 不可用时后端返回 500 + 提示语） */ }
  polishing.value = false
}

// ── 掌握地图 ───────────────────────────────────────────────────
const mapMajorId = ref(null)
const mapScope = ref('mine')       // mine=只画我的知识点（与顶部计数同口径）/ all=整个专业拓扑
const mapLayout = ref('cose')      // 密集图排版切换（v7.51）
const graph = ref({ nodes: [], edges: [], total: 0, mine_total: 0 })
const graphLoading = ref(false)
const graphLoaded = ref(false)

async function loadGraph() {
  if (!mapMajorId.value) return
  graphLoading.value = true
  try {
    const res = await request.get('/api/learning/knowledge-graph',
      { params: { major_id: mapMajorId.value, mine: 1, only_mine: mapScope.value === 'mine' ? 1 : 0 } })
    graph.value = { nodes: [], edges: [], total: 0, mine_total: 0, ...res.data }
    graphLoaded.value = true
  } catch (e) { /* ignore */ }
  graphLoading.value = false
}

function switchToAllScope() { mapScope.value = 'all'; loadGraph() }

// 当前图里有作答记录的节点数（决定要不要弹“为什么全是灰色”）
const touchedCount = computed(() => graph.value.nodes.filter(n => (n.mastery ?? 0) > 0).length)
const mapAllUntouched = computed(() => graphLoaded.value && !graphLoading.value
  && graph.value.nodes.length > 0 && touchedCount.value === 0)

const mapStatText = computed(() => {
  const g = graph.value
  if (!g.nodes.length) return mapScope.value === 'mine' ? '我的知识点在本专业里还没有节点' : '该专业暂无知识点'
  const head = mapScope.value === 'mine'
    ? `我的 ${g.nodes.length} 个 · 本专业共 ${g.total} 个`
    : `本专业 ${g.nodes.length} 个（其中我的 ${g.nodes.filter(n => n.is_mine).length} 个）`
  return `${head} · 关系 ${g.edges.length} 条 · 有着色 ${touchedCount.value} 个`
})

const mapEmptyHint = computed(() => mapScope.value === 'mine'
  ? '你在该专业下还没有知识资产：刷题、写笔记或用 AI 生成教案后会出现在这里；也可切到「全专业」看完整关系网'
  : '该专业还没有沉淀过知识点，换一个专业或用上方「列表」里的知识点写篇笔记')

// 底部说明必须与画面一致：密集态（>12 节点）标签不拼百分比、全专业态只给
// 「我的」节点写名字，这些靠 hover 气泡补回，所以写“鼠标悬停”而不是“标签第二行”
const mapFootText = computed(() => {
  const dense = graph.value.nodes.length > 12
  const labelHint = dense
    ? (mapScope.value === 'all' ? '密集态只给「我的」节点标名，其余看悬停气泡' : '密集态标签已截短，完整名称/百分比看悬停气泡')
    : '标签第二行为掌握度百分比'
  return `圆圈大小＝关联关系数 · 节点填色＝掌握度 · ${labelHint} · 点击节点＝写/编辑总结笔记`
    + (mapScope.value === 'all' ? ' · 青色描边＝我的知识点，淡灰＝仅属于专业目录' : '')
})

watch(mode, (m) => { if (m === 'map' && !graphLoaded.value) loadGraph() })

function onGraphTap(node) {
  if (node && node.id && node.name) {
    openNote({ knowledge_point_id: node.id, name: node.name, has_note: node.has_note })
  }
}

// ── 关联文档（知识库↔资料库）───────────────────────────
// v7.53 关联文档跳转需要一个 router 实例（本页以前只在模板里用 $router）
const router = useRouter()
const trayRef = ref(null)
const dueTotal = ref(0)
const trayScope = ref('')

// v7.53：「到资料库看全部」以前只 push('/learning/materials')，不带上是哪个知识点，
// 于是跳过去落在整库列表，用户得自己翻——后端 api_material_list 早就支持
// knowledge_point_id 筛选，现在把 kp 与名字一起带过去，资料库页显一个可关的筛子
function goMaterials(kp) {
  router.push({ path: '/learning/materials', query: { kp: kp.knowledge_point_id, kp_name: kp.name } })
}

// ── v7.54 按知识点开练（掌握度数据链路的入口）──
// `POST /learning/practice/start` 早就支持 knowledge_point_id（经 question_knowledge_point
// 筛题，NodeLearnView 的「节点练习」用的就是它），本页以前却没给这个按钮
const practiceKpId = ref(null)
function practiceCount(kp) { return Math.min(5, kp.question_count || 0) }
async function startPractice(kp) {
  if (practiceKpId.value) return
  practiceKpId.value = kp.knowledge_point_id
  try {
    const res = await request.post('/api/learning/practice/start', {
      knowledge_point_id: kp.knowledge_point_id, count: practiceCount(kp), title: `知识点练习 · ${kp.name}`,
    })
    router.push(`/learning/practice/${res.data.session_id}`)
  } catch (e) {
    // 该知识点一道题也没挂时后端回 404，拦截器已给文案，这里不把失败静默掉
    practiceKpId.value = null
  }
  practiceKpId.value = null
}

// 当前一屏是否「全未触达」：只统计当前范围，选了章节就按该章节判
const untouchedCount = computed(() => filteredKps.value.filter(k => k.level_status === 'untouched').length)
const allUntouched = computed(() => filteredKps.value.length > 0 && untouchedCount.value === filteredKps.value.length)

// ── v7.54 挂题：把题库里的题接到知识点上（v7.55 起面板抽进 KpQuestionBindDialog）──
// 后端 api_kp_bind_questions（早就有）是全量覆盖语义，写门与同组「下线知识点」
// 一致（登录可写）；候选池按当前左树选中的专业筛，没选专业则给全库
const bindRef = ref(null)
function openLink(kp) { bindRef.value?.open(kp) }

// ── v7.62 联动：KP 卡一键加入进行中计划（选单 → POST /plans/<id>/tasks，后端早支持 knowledge_point_id）──
const planPick = ref({ visible: false, kp: null, plans: [], loading: false, addingId: 0 })
async function openPlanPick(kp) {
  planPick.value = { visible: true, kp, plans: [], loading: true, addingId: 0 }
  try {
    const res = await request.get('/api/learning/plans')
    // 只给未完成的计划（active/paused）可选，completed 不受理
    planPick.value.plans = (res.data || []).filter(p => p.status !== 'completed')
  } catch (e) { /* 拦截器已提示 */ }
  planPick.value.loading = false
}
async function addKpToPlan(pl) {
  const kp = planPick.value.kp
  if (!kp || planPick.value.addingId) return
  planPick.value.addingId = pl.id
  try {
    await request.post(`/api/learning/plans/${pl.id}/tasks`, {
      title: `掌握「${kp.name}」并完成配套练习`, task_type: 'knowledge_point',
      knowledge_point_id: kp.knowledge_point_id, question_count: 5, estimated_minutes: 45,
    })
    ElMessage.success(`已加入计划「${pl.title}」`)
    planPick.value.visible = false
    await load()   // 重拉 in_plans，卡上立即出现新任务反链
  } catch (e) { /* 拦截器已提示 */ }
  planPick.value.addingId = 0
}

// v7.61 卡片右键菜单：六大模块统一接入全局 ContextMenu，动作全部复用卡上既有函数，零新接口
function kpMenu(e, kp) {
  const items = [{ label: kp.has_note ? '编辑笔记' : '写总结笔记', icon: 'EditPen', onClick: () => openNote(kp) }]
  if (kp.question_count) {
    items.push({ label: `练 ${practiceCount(kp)} 题`, icon: 'Odometer', divided: true, onClick: () => startPractice(kp) })
    items.push({ label: `题目管理（${kp.question_count}）`, icon: 'Link', onClick: () => openLink(kp) })
  } else {
    items.push({ label: '挂题（从题库选题关联）', icon: 'Link', divided: true, onClick: () => openLink(kp) })
  }
  items.push({ label: '生成文档（自动选形态）', icon: 'MagicStick', onClick: () => genForKp(kp, 'auto') })
  if (kp.material_count) items.push({ label: '在资料库筛选', icon: 'Tickets', onClick: () => goMaterials(kp) })
  items.push({ label: '加入学习计划', icon: 'Calendar', divided: true, onClick: () => openPlanPick(kp) })
  if (kp.decay_risk) items.push({ label: '立即温习', icon: 'Refresh', divided: true, onClick: () => startKpReview(kp) })
  // v7.63 菜单补删除：删的是「我挂在本 KP 下的资料」（共享主数据不可删），
  // 删完后若无笔记/错题/掌握度资产，卡片才会离开知识库——确认文案如实告知
  if (kp.material_count) items.push({ label: '删除本知识点资料', icon: 'Delete', danger: true, divided: true, onClick: () => delKpMaterials(kp) })
  openMenu(e, items)
}

// v7.63 按 KP 整删本人资料：先拉全量 id（卡片上的 materials 是截断预览），
// 再走批量接口 50 条一组（DATA_WRITE 限流 20/min，逐条删必撞 429，v7.54 同形口径）
async function delKpMaterials(kp) {
  let ids = []
  try {
    const res = await request.get('/api/learning/materials',
      { params: { knowledge_point_id: kp.knowledge_point_id } })
    ids = (res.data.items || []).map((m) => m.id)
  } catch (e) { return /* 拦截器已提示 */ }
  if (!ids.length) {
    ElMessage.info('该知识点下没有你的资料')
    return
  }
  try {
    await ElMessageBox.confirm(
      `将删除「${kp.name}」下你的全部 ${ids.length} 份资料；笔记、错题与掌握度不受影响。`,
      '确认删除', { type: 'warning' })
  } catch { return }
  try {
    let msg = ''
    for (let i = 0; i < ids.length; i += 50) {
      const res = await request.post('/api/learning/materials/batch',
        { action: 'delete', ids: ids.slice(i, i + 50) })
      msg = res.data.message || msg
    }
    ElMessage.success(msg || '已删除')
    await load()
  } catch (e) { /* 拦截器已提示 */ }
}

// ── v7.53 温习闭环 ──
// 到期队列是「题」级的（ReviewItem 按题存），而卡片上的 decay_risk 是「知识点」级的
// 遗忘风险，两者不同口径；所以页内给两个入口：顶部条＝整份队列，标签＝只看这一节
async function loadDue() {
  try {
    const res = await request.get('/api/learning/reviews/due')
    dueTotal.value = res.data.total || 0
  } catch (e) { /* 拉不到就不把失败当成“今日无待温习”的假信息 */ }
}

async function startAllReview() {
  trayScope.value = ''
  const ok = await trayRef.value?.start(null)
  if (!ok) ElMessage.info('此刻没有到期的复习卡，先去刷题或重做错题积累几张')
}

async function startKpReview(kp) {
  trayScope.value = `知识点：${kp.name}`
  const ok = await trayRef.value?.start(kp.knowledge_point_id)
  if (!ok) ElMessage.info(`「${kp.name}」此刻没有到期的复习卡（温习卡按题的到期时间排，可能还没轮到）`)
}

function onReviewDone() {
  // 答题会改掌握度，列表不重拉的话卡片上的百分比与环色停在答题前；地图已加载过也一并刷
  load(); loadDue()
  if (graphLoaded.value) loadGraph()
}

// ── v7.53 知识点就地生成文档 ──
// 形态名与后端 MATERIAL_TEMPLATES 对齐（与资料库生成同一批 kind）；不提供 video_script，
// 那个需要剧本上下文，拿知识点名字去生只会得一份空壳
const GEN_KINDS = [
  { v: 'lesson_plan', n: '教案' }, { v: 'lecture', n: '讲义' },
  { v: 'summary', n: '总结要点' }, { v: 'mindmap', n: '思维导图' }, { v: 'quiz', n: '自测题组' },
]
const genKpId = ref(null)

async function genForKp(kp, kind = 'auto') {
  if (genKpId.value) return            // 同一时刻只允许一份在生，防连点白烧额度
  genKpId.value = kp.knowledge_point_id
  const label = kind === 'auto' ? '文档' : (GEN_KINDS.find(g => g.v === kind)?.n || '文档')
  ElMessage.info(`正在为「${kp.name}」生成${label}，长文档可能要一两分钟…`)
  try {
    const res = await request.post('/api/learning/materials/generate',
      { prompt: kp.name, kind, knowledge_point_id: kp.knowledge_point_id },
      // 后端 ai_generate_material 按 AI_DOC_TIMEOUT=180s 等模型，前端默认 30s 会先断
      { timeout: 200 * 1000 })
    if (res.data.source === 'rule') ElMessage.warning('AI 服务暂不可用，已生成规则化框架大纲')
    else ElMessage.success(`已生成「${res.data.kind_name || res.data.kind}」并挂到该知识点`)
    await load()
    // 重拉后把这张卡的关联文档直接展开，让用户看到刚那份真挂上了
    const s = new Set(expanded.value)
    s.add(kp.knowledge_point_id)
    expanded.value = s
  } catch (e) {
    if (e.response?.status === 429) ElMessage.error(e.response.data?.message || '今日 AI 额度已用完')
  } finally {
    genKpId.value = null
  }
}

// 展开态用 Set 记 kp id（只存本地视图状态，不随后端数据走），默认全闭合不堆长列表
const expanded = ref(new Set())
const matVisible = ref(false)
const mat = ref(null)

function toggleMats(kp) {
  const s = new Set(expanded.value)
  if (s.has(kp.knowledge_point_id)) s.delete(kp.knowledge_point_id)
  else s.add(kp.knowledge_point_id)
  expanded.value = s
}
function isExpanded(kp) {
  return expanded.value.has(kp.knowledge_point_id)
}

async function openMaterial(m) {
  try {
    const res = await request.get(`/api/learning/materials/${m.id}`)
    mat.value = res.data.material
    matVisible.value = true
  } catch (e) { /* 拦截器已提示 */ }
}
</script>

<style scoped>
.my-knowledge { padding: 20px; max-width: 1200px; }

.page-header { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 18px; }
.page-title { font-size: 26px; font-weight: 700; margin: 0 0 6px; color: var(--text-primary); }
.page-subtitle { font-size: 13px; color: var(--text-muted); margin: 0; }
.header-right { display: flex; align-items: center; gap: 14px; }

.panel { background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 14px; }

.list-layout { display: grid; grid-template-columns: 250px 1fr; gap: 16px; align-items: start; }
.tree-panel { padding: 12px 8px; max-height: 72vh; overflow: auto; position: sticky; top: 16px; }
.tree-node { display: flex; align-items: center; gap: 8px; font-size: 13px; }
.tree-count { font-size: 11px; color: var(--text-muted); background: var(--bg-tertiary); border-radius: 8px; padding: 0 6px; }

.kp-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 14px; }
.kp-card { padding: 16px; display: flex; flex-direction: column; gap: 10px; }
/* v7.43 A6：深链定位高亮 + 路径反链胶囊 */
.kp-card.kp-focus { border-color: #06b6d4; box-shadow: 0 0 0 2px rgba(6, 182, 212, 0.25); }
.kp-paths { display: flex; flex-direction: column; gap: 4px; }
.kp-path-tag {
  font-size: 12px; color: #06b6d4; cursor: pointer;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
/* v7.62 KP↔计划联动：计划反链标签（与路径标签同构，另用绿色区分） */
.kp-plans { display: flex; flex-direction: column; gap: 3px; margin: 2px 0 4px; }
.kp-plan-tag {
  font-size: 12px; color: #10b981; cursor: pointer;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.kp-plan-tag.plan-over { color: #ef4444; }
.plan-pick-list { display: flex; flex-direction: column; gap: 8px; }
.plan-pick-item {
  display: flex; justify-content: space-between; align-items: center;
  width: 100%; margin: 0 !important; text-align: left;
}
.ppi-title { font-weight: 600; }
.ppi-meta { font-size: 12px; color: var(--text-muted); margin-left: 12px; }
.kp-path-tag:hover { text-decoration: underline; }
.kp-top { display: flex; gap: 12px; align-items: center; }
.kp-info { flex: 1; min-width: 0; }
.kp-name { font-size: 14px; font-weight: 600; color: var(--text-primary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-bottom: 6px; }
.kp-tags { display: flex; flex-wrap: wrap; gap: 5px; }
.kp-note {
  font-size: 12px; color: var(--text-secondary, var(--text-muted)); background: var(--bg-tertiary);
  border-radius: 8px; padding: 8px 10px; cursor: pointer; line-height: 1.5;
  display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
  min-height: 34px;
}
.kp-note.empty { color: var(--text-muted); opacity: 0.8; }
.kp-note:hover { outline: 1px solid var(--primary-color, #6366f1); }
.kp-mats { font-size: 12px; }
.kp-mats-head { display: flex; align-items: center; gap: 5px; color: var(--text-secondary, var(--text-muted)); cursor: pointer; }
.kp-mats-head:hover { color: var(--primary-color, #6366f1); }
.kp-mats-caret { margin-left: auto; font-size: 10px; opacity: 0.7; }
.kp-mats-list { list-style: none; margin: 6px 0 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.kp-mats-list li {
  display: flex; align-items: center; gap: 6px; cursor: pointer;
  background: var(--bg-tertiary); border-radius: 6px; padding: 4px 8px;
}
.kp-mats-list li:hover { outline: 1px solid var(--primary-color, #6366f1); }
.mat-kind {
  font-style: normal; font-size: 10px; flex: none; padding: 0 5px; border-radius: 4px;
  background: var(--bg-card); border: 1px solid var(--border-color); color: var(--text-muted);
}
.mat-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-primary); }
.kp-mats-link { margin-left: auto; font-size: 11px; color: var(--primary-color, #6366f1); }
.kp-mats-link:hover { text-decoration: underline; }
/* v7.60：脚部由单行 space-between 改上下两行——卡片最窄 250px，扣掉 padding 只剩 ~218px，
   四个按钮挤不下就把「尚未学习」压成竖排、把「编辑笔记」顶出卡片外；按钮区改可换行兼带兜底 */
.kp-foot { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; width: 100%; }
.kp-acts { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 6px; width: 100%; }
/* 清掉 Element Plus 相邻按钮默认 margin-left:12px，间距统一由 gap 控制；
   dropdown 里的按钮不吃 + 选择器，故直接 :deep 全部归零 */
.kp-acts :deep(.el-button) { margin-left: 0; padding: 4px 8px; }
.kp-time { font-size: 11px; color: var(--text-muted); white-space: nowrap; }
/* v7.53：「需温习」从纯展示标签改成可点入口，得给出手形与可点提示 */
.tag-btn { cursor: pointer; }
.tag-btn:hover { opacity: .82; }
.review-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 10px 14px; margin-bottom: 12px;
  background: rgba(245, 158, 11, 0.06); border-color: rgba(245, 158, 11, 0.35);
}
.rb-text { font-size: 13px; color: var(--text-secondary, var(--text-muted)); }

/* v7.54 未触达补因引导（与掌握地图的 .map-hint 同范式，只是挂在列表视图）*/
.kp-hint { margin-bottom: 12px; padding: 9px 12px; }
.hint-body { font-size: 13px; line-height: 1.7; color: var(--text-secondary, var(--text-muted)); }
.hint-link { color: #6366f1; cursor: pointer; }
.hint-link:hover { text-decoration: underline; }

.mat-head { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.mat-head-meta { font-size: 12px; color: var(--text-muted); }

.map-layout { display: flex; flex-direction: column; gap: 14px; }
.map-toolbar { display: flex; align-items: center; gap: 12px; padding: 12px 16px; flex-wrap: wrap; }
.map-label { font-size: 13px; color: var(--text-muted); }
.map-stat { font-size: 12px; color: var(--text-muted); white-space: nowrap; }
.map-hint-desc { margin: 0 0 8px; font-size: 13px; line-height: 1.6; }
.map-hint-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.map-foot { font-size: 12px; color: var(--text-muted); padding: 6px 8px 2px; line-height: 1.6; }
.legend { display: flex; gap: 12px; margin-left: auto; flex-wrap: wrap; }
.legend-item { display: flex; align-items: center; gap: 5px; font-size: 12px; color: var(--text-muted); }
.legend-item i { width: 12px; height: 12px; border-radius: 50%; display: inline-block; }
.legend-item i.ring { background: transparent; border: 2px solid #ef4444; }
.graph-panel { padding: 8px; }

.note-toolbar { display: flex; align-items: center; gap: 12px; margin-top: 12px; }
.note-tip { font-size: 12px; color: var(--text-muted); }

@media (max-width: 900px) {
  .list-layout { grid-template-columns: 1fr; }
  .tree-panel { position: static; max-height: 220px; }
}
</style>
