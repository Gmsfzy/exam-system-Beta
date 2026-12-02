<template>
  <div class="mat-page">
    <div class="page-head">
      <h2>📚 资料库</h2>
      <div class="head-right">
        <el-tag v-if="quota" size="small" :type="quota.unlimited ? 'success' : (quota.remaining > 0 ? 'info' : 'danger')">
          {{ quota.unlimited ? 'AI 额度：教师不限量' : `今日 AI 剩 ${quota.remaining}/${quota.daily_limit}` }}
        </el-tag>
        <el-input v-model="filters.q" placeholder="搜索标题/内容" clearable style="width: 200px"
                  @keyup.enter="loadMaterials" @clear="loadMaterials" />
        <!-- v7.54 汇总检索：本页只搜「我的资料」，想找一篇写过的笔记得人先想起它不在这里 -->
        <el-button size="small" @click="openSearch">🔍 全域检索</el-button>
        <el-select v-model="filters.kind" placeholder="全部类型" clearable style="width: 150px" @change="loadMaterials">
          <el-option v-for="o in kindOptions" :key="o.kind" :value="o.kind" :label="o.name" />
        </el-select>
        <!-- v7.53：从「我的知识点」带 ?kp= 进来要看得见是被谁筛的，否则空页会被读成整个库被清了 -->
        <el-tag v-if="filters.kp" size="small" type="warning" effect="plain" closable
                @close="clearKpFilter()">🎯 知识点：{{ kpFilterName || '#' + filters.kp }}</el-tag>
        <!-- v7.44 公开资料栏才有排序（沿用原学习广场的热度口径：浏览 + 收藏×5）-->
        <el-radio-group v-if="nav === 'public'" v-model="publicSort" size="small" @change="loadMaterials">
          <el-radio-button value="latest">最新</el-radio-button>
          <el-radio-button value="hot">最热</el-radio-button>
        </el-radio-group>
        <el-button v-if="canBatch" :type="batchMode ? 'warning' : 'default'" plain @click="toggleBatch">{{ batchMode ? '退出批量' : '批量管理' }}</el-button>
        <el-button @click="openFolderCreate">新建文件夹</el-button>
        <el-button @click="openEdit(null)">新建资料</el-button>
        <el-button type="primary" @click="genVisible = true">AI 生成</el-button>
      </div>
    </div>

    <!-- v7.54 批量工具条：只在批量态且有勾选时出现，删除这种不可逆动作靠 popconfirm 二次确认 -->
    <div v-if="batchMode && selected.length" class="batch-bar">
      <span class="batch-count">已选 {{ selected.length }} 份</span>
      <el-select v-model="batchFolder" size="small" placeholder="移到文件夹" style="width: 170px" clearable>
        <el-option label="未归类（移出文件夹）" :value="0" />
        <el-option v-for="f in folders" :key="f.id" :label="`移到「${f.name}」`" :value="f.id" />
      </el-select>
      <el-button size="small" :disabled="batchFolder === null || batchFolder === ''" :loading="batching" @click="batchMove">移动</el-button>
      <el-button size="small" :loading="batching" @click="batchPublic(true)">设为公开</el-button>
      <el-button size="small" :loading="batching" @click="batchPublic(false)">取消公开</el-button>
      <el-popconfirm title="删除选中的资料？收藏与作业引用一并清理，不可恢复" width="260" @confirm="batchDelete">
        <template #reference><el-button size="small" type="danger" :loading="batching">删除</el-button></template>
      </el-popconfirm>
      <el-button size="small" text @click="selected = []">清空选择</el-button>
    </div>

    <div class="mat-body">
      <!-- 左侧：文件夹/收藏导航 + 按生成类型归档 -->
      <div class="folder-panel">
        <div class="folder-item" :class="{ active: nav === 'all' && !filters.kind }" @click="setNav('all')">
          <span>全部资料</span>
        </div>
        <div class="folder-item" :class="{ active: nav === 'fav' }" @click="setNav('fav')">
          <span>⭐ 我的收藏</span>
        </div>
        <!-- v7.44 学习广场下线后，公开资料浏览收敛到本栏：收藏要有「发现」入口，否则只剩取消收藏 -->
        <div class="folder-item" :class="{ active: nav === 'public' }" @click="setNav('public')">
          <span>🌐 公开资料</span>
        </div>
        <el-divider content-position="left">按类型归档</el-divider>
        <div v-for="g in kindGroups" :key="g.kind" class="folder-item kind-item"
             :class="{ active: filters.kind === g.kind, zero: !g.count }"
             @click="setKind(g.kind)">
          <span class="folder-name">{{ KIND_ICON[g.kind] || '📄' }} {{ g.name }}</span>
          <span class="folder-count">{{ g.count }}</span>
        </div>
        <el-divider content-position="left">文件夹</el-divider>
        <div v-for="f in folders" :key="f.id" class="folder-item"
             :class="{ active: nav === 'folder' && filters.folder_id === f.id }"
             @click="setNav('folder', f.id)">
          <span class="folder-name">📁 {{ f.name }}</span>
          <span class="folder-count">{{ f.material_count }}</span>
          <el-dropdown trigger="click" @command="cmd => onFolderCmd(cmd, f)">
            <span class="folder-more" @click.stop>⋯</span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="rename">重命名</el-dropdown-item>
                <el-dropdown-item command="delete" divided>删除文件夹</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
        <el-empty v-if="!folders.length" description="暂无文件夹" :image-size="52" />
      </div>

      <!-- 右侧：资料列表 -->
      <div class="material-panel">
        <!-- v7.43 方案 A8：空态即引导——就地给动作按钮，不让用户只看见一句死文案 -->
        <el-empty v-if="!loading && !materials.length" :description="emptyText">
          <el-button v-if="nav !== 'fav' && nav !== 'public'" type="primary" @click="genVisible = true">✨ 用 AI 生成第一份学习文档</el-button>
          <el-button v-if="nav === 'fav'" @click="setNav('public')">去公开资料看看</el-button>
          <el-button v-if="nav === 'public'" @click="setNav('all')">回我的资料</el-button>
        </el-empty>
        <div v-for="m in materials" :key="m.id" class="mat-card" v-loading="loading">
          <!-- 批量勾选只在「我的资料」视图出现：收藏栏与公开栏的删除/改档都不属于本人口径 -->
          <el-checkbox v-if="batchMode && canBatch" class="mat-check"
                       :model-value="selected.includes(m.id)" @click.stop
                       @change="v => toggleSel(m.id, v)" />
          <div class="mat-main" @click="openView(m)">
            <div class="mat-title">
              {{ m.title }}
              <el-tag size="small" :type="KIND_TAG[m.kind] || 'info'" effect="plain">{{ kindName(m.kind) }}</el-tag>
              <el-tag v-if="m.source === 'ai'" size="small" effect="plain">AI</el-tag>
              <el-tag v-if="m.is_public" size="small" type="success" effect="plain">已公开</el-tag>
              <el-tag v-if="m.status === 'removed'" size="small" type="danger">已下架</el-tag>
            </div>
            <div class="mat-excerpt">{{ m.excerpt || '（无正文）' }}</div>
            <div class="mat-meta">
              <!-- v7.43 方案 A6：KP/计划归属从死文本改可点，资料→知识点→计划三向锚点闭环 -->
              <span v-if="m.knowledge_point_name" class="mat-kp">
                所属知识点：<a v-if="m.knowledge_point_id" class="mat-anchor" @click.stop="goKp(m)">{{ m.knowledge_point_name }} →</a>
                <template v-else>{{ m.knowledge_point_name }}</template>
              </span>
              <a v-if="m.plan_id" class="mat-anchor meta-item" @click.stop="goPlan(m)">所属计划 →</a>
              <span v-if="m.subject">{{ m.subject }}</span>
              <span v-if="m.difficulty">· 难度 {{ m.difficulty }}</span>
              <span>· 👁 {{ m.views }}</span>
              <span>· ❤ {{ m.fav_count }}</span>
              <span>· {{ (m.updated_at || '').slice(0, 10) }}</span>
              <span v-if="m.author && (nav === 'fav' || nav === 'public')">· 作者
                <a class="mat-anchor" @click.stop="openProfile(m.owner_id)">{{ m.author }}</a></span>
            </div>
          </div>
          <div class="mat-ops">
            <!-- 分支顺序不可颠倒：public 栏若排在「非收藏」之后，会错拿到自己的编辑/删除按钮（v7.44 实测撞过）-->
            <template v-if="nav === 'public'">
              <el-button size="small" text @click="openView(m)">查看</el-button>
              <el-button v-if="m.owner_id !== myId" size="small" text type="warning" @click="favToggle(m)">
                {{ m.is_favorited ? '已收藏' : '收藏' }}
              </el-button>
              <el-button v-if="m.owner_id !== myId" size="small" text @click="openReport(m)">举报</el-button>
            </template>
            <template v-else-if="nav === 'fav'">
              <el-button size="small" text @click="openView(m)">查看</el-button>
              <el-button size="small" text type="warning" @click="favToggle(m)">
                {{ m.is_favorited ? '取消收藏' : '收藏' }}
              </el-button>
              <el-button size="small" text @click="openReport(m)">举报</el-button>
            </template>
            <template v-else>
              <el-button size="small" text @click="openEdit(m)">编辑</el-button>
              <el-button size="small" text @click="togglePublic(m)">{{ m.is_public ? '取消公开' : '公开' }}</el-button>
              <el-popconfirm title="删除该资料？" @confirm="removeMaterial(m)">
                <template #reference><el-button size="small" text type="danger">删除</el-button></template>
              </el-popconfirm>
            </template>
          </div>
        </div>
      </div>
    </div>

    <!-- v7.54 全域检索：一个关键词同时问资料 / 笔记 / 心得 / 论文 / 知识点，
         五路并行各取前 8 条，任一路挂掉不影响其余（否则一个慢接口把整屏拖白）-->
    <el-dialog v-model="searchVisible" :title="`全域检索：${searchKw}`" width="660px">
      <div v-loading="searching" class="gs-body">
        <div v-for="g in searchGroups" :key="g.key" class="gs-group">
          <div class="gs-head">
            <span class="gs-title">{{ g.icon }} {{ g.label }}</span>
            <span class="gs-count">{{ g.items.length ? `匹配 ${g.total} 条` : '无匹配' }}</span>
            <a v-if="g.path" class="gs-more" @click="goGroup(g)">到{{ g.label }}里看全部 →</a>
          </div>
          <ul v-if="g.items.length" class="gs-list">
            <li v-for="it in g.items" :key="it.id" @click="goItem(g, it)">
              <span class="gs-name">{{ it.title }}</span>
              <span class="gs-sub">{{ it.sub }}</span>
            </li>
          </ul>
        </div>
        <el-empty v-if="!searching && !searchHit" :image-size="60"
                  description="资料、笔记、心得、论文、知识点里都没有这个词，换个说法试试" />
      </div>
    </el-dialog>

    <!-- 举报对话框（v7.44 从已下线的学习广场迁入；教师处理在「AI 治理」面板）-->
    <el-dialog v-model="reportVisible" title="举报资料" width="420px">
      <p class="rp-hint">举报「{{ reportMat?.title }}」，教师核实后处理</p>
      <el-input v-model="reportReason" type="textarea" :rows="3" maxlength="200" show-word-limit
                placeholder="请说明违规原因（色情暴力/抄袭/虚假内容…）" />
      <template #footer>
        <el-button @click="reportVisible = false">取消</el-button>
        <el-button type="danger" :loading="reporting" @click="submitReport">提交举报</el-button>
      </template>
    </el-dialog>

    <!-- 查看对话框：宽/高可拖拽、可全屏、字号可调，选择记在本地（v7.18 需求 f）-->
    <el-dialog v-model="viewVisible" :title="viewMat?.title" :width="viewSize.w + 'px'"
               :top="viewSize.top + 'px'" :fullscreen="viewSize.full"
               :close-on-click-modal="false" class="mat-view-dlg">
      <template #header="{ close }">
        <div class="vh-row">
          <span class="vh-title">{{ viewMat?.title }}</span>
          <span class="vh-tools">
            <el-button-group size="small">
              <el-button @click="setFont(-0.125)" title="缩小字号">A－</el-button>
              <el-button @click="setFont(0.125)" title="放大字号">A＋</el-button>
              <el-button @click="resetView" title="窗口与字号回到默认">复位</el-button>
              <el-button @click="toggleFull" :title="viewSize.full ? '退出全屏' : '全屏阅读'">
                {{ viewSize.full ? '还原' : '全屏' }}
              </el-button>
            </el-button-group>
            <el-button size="small" text @click="close">✕</el-button>
          </span>
        </div>
        <div class="vh-tip">拖动窗口右下角可改宽高{{ viewSize.full ? '（全屏下已禁用）' : '，当前 ' + viewSize.w + '×' + viewSize.h }}，
          阅读字号 {{ Math.round(viewSize.font * 100) }}%</div>
      </template>
      <div v-if="viewMat" class="view-body" ref="viewBody" :style="viewBodyStyle">
        <div class="view-head">
          <el-tag size="small" effect="plain">{{ viewMat.kind_name || KINDS[viewMat.kind] || viewMat.kind }}</el-tag>
          <span class="view-meta">作者 {{ viewMat.author }} · 👁 {{ viewMat.views }} · ❤ {{ viewMat.fav_count }}
            <template v-if="viewMat.subject"> · {{ viewMat.subject }}</template></span>
          <el-button v-if="viewMat.owner_id !== myId && viewMat.is_public" size="small"
                     :type="viewMat.is_favorited ? 'warning' : 'default'" @click="favToggle(viewMat)">
            {{ viewMat.is_favorited ? '已收藏' : '收藏' }}
          </el-button>
          <el-button v-if="viewMat.owner_id !== myId" size="small" @click="openProfile(viewMat.owner_id)">TA 的主页</el-button>
        </div>
        <MdView :content="viewMat?.content || ''" :font-scale="viewSize.font" />
        <MaterialAttachments :items="viewMat.attachments || []" />
        <!-- 右下角拖拽手柄：el-dialog 没有自带 resize，自己拉一个 -->
        <div v-if="!viewSize.full" class="dlg-grip" @mousedown.stop="startGrip" title="拖动调节窗口大小"></div>
      </div>
    </el-dialog>

    <!-- 编辑/新建对话框 -->
    <el-dialog v-model="editVisible" :title="editForm.id ? '编辑资料' : '新建资料'" width="720px" top="6vh">
      <el-form label-width="72px">
        <el-form-item label="标题"><el-input v-model="editForm.title" maxlength="200" placeholder="资料标题" /></el-form-item>
        <el-form-item label="类型">
          <el-select v-model="editForm.kind" style="width: 150px">
            <el-option v-for="(label, k) in KINDS" :key="k" :value="k" :label="label" />
          </el-select>
        </el-form-item>
        <el-form-item label="文件夹">
          <el-select v-model="editForm.folder_id" clearable placeholder="不归类" style="width: 200px">
            <el-option v-for="f in folders" :key="f.id" :value="f.id" :label="f.name" />
          </el-select>
        </el-form-item>
        <el-form-item label="学科"><el-input v-model="editForm.subject" maxlength="50" placeholder="选填" style="width: 200px" /></el-form-item>
        <el-form-item label="正文">
          <el-input v-model="editForm.content" type="textarea" :rows="10"
                    placeholder="支持 Markdown：公式 $…$ / $$…$$（含矩阵 bmatrix）、代码围栏、```mermaid 思维导图、表格" />
          <div class="tip-block">正文与附件同库保存：写公式用 LaTeX（行内 <code>$E=mc^2$</code>、矩阵 <code>$$\begin{bmatrix}1&2\\3&4\end{bmatrix}$$</code>），
            思维导图直接贴 <code>```mermaid mindmap```</code> 代码块，预览里可缩放。</div>
        </el-form-item>
        <el-form-item label="附件">
          <AttachmentEditor v-model="editForm.attachments" />
        </el-form-item>
        <el-form-item label="公开"><el-switch v-model="editForm.is_public" />
          <span class="tip">公开后他人可只读浏览，可被收藏/举报（附件同样对他人可读）</span></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveMaterial">保存</el-button>
      </template>
    </el-dialog>

    <!-- AI 生成对话框 -->
    <el-dialog v-model="genVisible" title="AI 生成学习资料" width="560px">
      <el-form label-width="72px">
        <el-form-item label="主题">
          <el-input v-model="genForm.prompt" type="textarea" :rows="2" maxlength="500"
                    placeholder="想学什么？如：贝叶斯定理 / 数据结构期末总复习" />
        </el-form-item>
        <el-form-item label="形态">
          <el-select v-model="genForm.kind" style="width: 200px">
            <el-option value="auto" label="智能判断（推荐）" />
            <el-option v-for="k in AI_KINDS" :key="k" :value="k" :label="KINDS[k]" />
          </el-select>
        </el-form-item>
        <el-form-item label="学科"><el-input v-model="genForm.subject" maxlength="50" placeholder="选填" style="width: 200px" /></el-form-item>
        <el-form-item label="难度">
          <el-select v-model="genForm.difficulty" clearable placeholder="选填" style="width: 120px">
            <el-option value="easy" label="入门" /><el-option value="medium" label="进阶" /><el-option value="hard" label="挑战" />
          </el-select>
        </el-form-item>
        <el-form-item label="文件夹">
          <el-select v-model="genForm.folder_id" clearable placeholder="不归类" style="width: 200px">
            <el-option v-for="f in folders" :key="f.id" :value="f.id" :label="f.name" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="genVisible = false">取消</el-button>
        <el-button type="primary" :loading="generating" @click="doGenerate">
          {{ generating ? '生成中，约需十几秒…' : '开始生成' }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '../utils/request'
import MdView from '../components/MdView.vue'
import MaterialAttachments from '../components/MaterialAttachments.vue'
import AttachmentEditor from '../components/AttachmentEditor.vue'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()
const myId = auth.user?.id
// v7.43 方案 A6：KP 名跳知识库并定位（?kp= 深链由 MyKnowledge 实现）；计划归属走 v7.14 现成深链
const goKp = (m) => router.push(`/learning/my-knowledge?kp=${m.knowledge_point_id}`)
const goPlan = (m) => router.push(`/learning/plan?plan=${m.plan_id}`)
const KINDS = { video_script: '视频脚本', mindmap: '思维导图', lesson_plan: '教案', lecture: '讲解稿', summary: '总结要点', quiz: '自测题组', manual: '手写' }
// 分栏/下拉/卡片标签的正式名字以后端 kind_groups 为准（与「生成学习文档」下拉同源），
// 上面这张短名表只在后端没返时兜底（旧缓存/接口降级），不再自己添新名字。
const KIND_ICON = { mindmap: '📘', lesson_plan: '📔', lecture: '📗', summary: '📙',
                    quiz: '📕', video_script: '📺', manual: '✍️' }
const AI_KINDS = ['video_script', 'mindmap', 'lesson_plan', 'lecture', 'summary', 'quiz']
const KIND_TAG = { video_script: 'warning', mindmap: 'success', lesson_plan: '', lecture: 'primary', summary: 'info', quiz: 'danger', manual: 'info' }

const loading = ref(false)
const materials = ref([])
const folders = ref([])
const kindGroups = ref([])
const quota = ref(null)
const nav = ref('all')
const publicSort = ref('latest')   // v7.44 公开资料栏排序（最新 / 最热）
// v7.53：kp = 只看这份资料属于哪个知识点（后端 api_material_list L8050 早已支持
// knowledge_point_id，以前前端只读 ?material，从知识点页跳过来会落到整库）；
// kpFilterName 只给人看，不进请求参数
const filters = reactive({ q: '', kind: '', folder_id: null, kp: null })
const kpFilterName = ref('')

const kindOptions = computed(() => kindGroups.value.length
  ? kindGroups.value.map(g => ({ kind: g.kind, name: g.name }))
  : Object.entries(KINDS).map(([kind, name]) => ({ kind, name })))
const kindNameMap = computed(() => Object.fromEntries(kindOptions.value.map(o => [o.kind, o.name])))
const kindName = (k) => kindNameMap.value[k] || KINDS[k] || k
const currentKindName = computed(() => filters.kind ? kindName(filters.kind) : '')

// 筛空了得说清是哪一栏空：旧文案不分场景一律说“资料库空空如也”，
// 用户点了「教案」栏看到空页会误以为整个库被清了。
const emptyText = computed(() => {
  if (nav.value === 'fav') return '还没有收藏：在「公开资料」栏收藏他人资料后会出现在这里'
  if (nav.value === 'public') return '还没有人公开资料：在自己的资料卡片上点「公开」就会出现在这一栏'
  // v7.53：带 ?kp= 进来时“空”只意味着这个知识点没沉淀过资料，不能说成整库空
  if (filters.kp) return '该知识点下还没有关联资料'
  if (filters.kind) return `「${currentKindName.value}」还没有资料，可在学习计划页选该类型生成，或新建一份手写资料`
  if (filters.q) return '没有匹配的资料，换个关键词试试'
  if (nav.value === 'folder') return '这个文件夹里还没有资料'
  return '资料库空空如也，点右上角 AI 生成或手写一条'
})

async function loadMaterials() {
  loading.value = true
  try {
    const params = { q: filters.q || undefined, kind: filters.kind || undefined }
    // v7.44 公开资料浏览从已下线的学习广场收进本栏，直接复用原只读接口，后端零改动
    if (nav.value === 'public') {
      const { data } = await request.get('/api/learning/explore', { params: { ...params, sort: publicSort.value } })
      materials.value = data.items || []
      return
    }
    if (nav.value === 'fav') params.favorite = 1
    if (nav.value === 'folder') params.folder_id = filters.folder_id
    if (filters.kp) params.knowledge_point_id = filters.kp
    const { data } = await request.get('/api/learning/materials', { params })
    materials.value = data.items || []
    if (data.kind_groups) kindGroups.value = data.kind_groups   // 分栏计数不随筛选变
  } finally {
    loading.value = false
  }
}

async function loadFolders() {
  const { data } = await request.get('/api/learning/folders')
  folders.value = data.items || []
}

async function loadQuota() {
  try {
    const { data } = await request.get('/api/learning/ai-quota')
    quota.value = data
  } catch (e) { /* 忽略 */ }
}

function setNav(n, fid) {
  nav.value = n
  filters.folder_id = n === 'folder' ? fid : null
  // 三个入口互斥：选文件夹/收藏时清掉类型分栏，否则右侧空列表看不出是被谁筛空的
  filters.kind = ''
  // v7.53 同上：「按知识点」只对我的资料有意义——收藏栏走 MaterialFavorite、
  // 公开栏走 /explore，两者都不吃 knowledge_point_id，留着筛子只会让列表与筛子说法不一
  clearKpFilter(false)
  loadMaterials()
}

// 清掉知识点筛子（reload=false 给 setNav 用，它自己会 load）
function clearKpFilter(reload = true) {
  if (!filters.kp) return
  filters.kp = null
  kpFilterName.value = ''
  const q = { ...route.query }
  delete q.kp
  delete q.kp_name
  router.replace({ query: q })   // 地址栏要跟着清，否则刷新又筛回来了
  if (reload) loadMaterials()
}

// ── v7.54 全域检索（零新端点：五个 GET 都是现成接口，只把 q 传下去）──
const GS_LIMIT = 8
const searchVisible = ref(false)
const searchKw = ref('')
const searching = ref(false)
const searchRes = reactive({ mats: [], notes: [], insights: [], papers: [], kps: [],
                             totals: { mats: 0, notes: 0, insights: 0, papers: 0, kps: 0 } })

function openSearch() {
  const kw = (filters.q || '').trim()
  if (!kw) { ElMessage.warning('先在搜索框里输入关键词'); return }
  searchKw.value = kw
  searchVisible.value = true
  runSearch()
}

async function runSearch() {
  const kw = searchKw.value
  searching.value = true
  searchRes.mats = []; searchRes.notes = []; searchRes.insights = []
  searchRes.papers = []; searchRes.kps = []
  searchRes.totals = { mats: 0, notes: 0, insights: 0, papers: 0, kps: 0 }
  // 逐路 catch：一路挂掉不能把其余四路一起吞掉（拦截器已弹胶囊，这里只要不白屏）
  const safe = (p) => p.catch(() => null)
  const [rMat, rNote, rIns, rPap, rKp] = await Promise.all([
    safe(request.get('/api/learning/materials', { params: { q: kw } })),
    safe(request.get('/api/learning/notes', { params: { q: kw } })),
    safe(request.get('/api/learning/insights', { params: { q: kw, kind: 'insight', size: GS_LIMIT } })),
    safe(request.get('/api/learning/insights', { params: { q: kw, kind: 'paper', size: GS_LIMIT } })),
    safe(request.get('/api/learning/my-knowledge')),
  ])
  if (rMat) {
    searchRes.totals.mats = rMat.data.total || 0
    searchRes.mats = (rMat.data.items || []).slice(0, GS_LIMIT).map(m => ({
      id: m.id, title: m.title, raw: m,
      sub: `${m.kind_name || m.kind} · ${(m.updated_at || '').slice(0, 10)}`,
    }))
  }
  if (rNote) {
    searchRes.totals.notes = rNote.data.total || 0
    searchRes.notes = (rNote.data.items || []).slice(0, GS_LIMIT).map(n => ({
      id: n.id, title: n.title,
      sub: (n.tags || []).length ? n.tags.join(' / ') : (n.category || '笔记'),
    }))
  }
  const mapIns = (list) => (list || []).map(i => ({
    id: i.id, title: i.title,
    sub: `${i.kind_label || ''} ${i.period_label || ''}`.trim() || '成果',
  }))
  if (rIns) { searchRes.totals.insights = rIns.data.total || 0; searchRes.insights = mapIns(rIns.data.items) }
  if (rPap) { searchRes.totals.papers = rPap.data.total || 0; searchRes.papers = mapIns(rPap.data.items) }
  if (rKp) {
    // 知识点没有服务端 q 参数（api_my_knowledge 整棵树本就下发），前端按名筛
    const out = []
    for (const m of rKp.data.majors || []) {
      for (const c of m.courses || []) {
        for (const h of c.chapters || []) {
          for (const k of h.knowledge_points || []) {
            if (!String(k.name || '').includes(kw)) continue
            out.push({
              id: k.knowledge_point_id, title: k.name,
              sub: `${h.name} · ${k.level_status === 'untouched' ? '未触达' : `掌握度 ${Math.round(k.mastery_shown)}%`}`,
            })
          }
        }
      }
    }
    searchRes.totals.kps = out.length
    searchRes.kps = out.slice(0, GS_LIMIT)
  }
  searching.value = false
}

const searchGroups = computed(() => [
  { key: 'mats', label: '资料', icon: '📄', path: null, items: searchRes.mats, total: searchRes.totals.mats },
  { key: 'notes', label: '笔记', icon: '📝', path: '/learning/notes', items: searchRes.notes, total: searchRes.totals.notes },
  { key: 'insights', label: '学习心得', icon: '💡', path: '/learning/insights', items: searchRes.insights, total: searchRes.totals.insights },
  { key: 'papers', label: '学术论文', icon: '🎓', path: '/learning/papers', items: searchRes.papers, total: searchRes.totals.papers },
  { key: 'kps', label: '知识点', icon: '🎯', path: '/learning/my-knowledge', items: searchRes.kps, total: searchRes.totals.kps },
])
const searchHit = computed(() => searchGroups.value.reduce((s, g) => s + g.items.length, 0))

function goGroup(g) {
  if (!g.path) return
  searchVisible.value = false
  // 带同一个词跳过去筛选（笔记/心得页本版开始吃 ?q=，否则跳过去是全部列表）
  router.push({ path: g.path, query: { q: searchKw.value } })
}

function goItem(g, it) {
  searchVisible.value = false
  if (g.key === 'mats') return openView(it.raw)          // 资料就在本栏，直接开详情
  if (g.key === 'kps') return router.push(`/learning/my-knowledge?kp=${it.id}`)  // v7.43 现成深链
  goGroup(g)   // 笔记/心得/论文无单条深链，只能带着词跳到该页筛选态
}

// ── v7.54 批量管理（走新端点 POST /learning/materials/batch）──
// 收藏栏与公开栏不给批量：那里的行是别人的资料，batch 端点只认本人，
// 真按下去只会得出一排 skipped，不如不出现这个入口
const canBatch = computed(() => nav.value !== 'public' && nav.value !== 'fav')
const batchMode = ref(false)
const selected = ref([])
const batchFolder = ref(null)
const batching = ref(false)

// 切栏/切文件夹/换类型后列表就换了内容，留着旧勾选会误伤看不见的行
watch([nav, () => filters.folder_id, () => filters.kind], () => { selected.value = [] })

function toggleBatch() {
  batchMode.value = !batchMode.value
  if (!batchMode.value) selected.value = []
}

function toggleSel(id, on) {
  const i = selected.value.indexOf(id)
  if (on && i < 0) selected.value.push(id)
  if (!on && i >= 0) selected.value.splice(i, 1)
}

async function postBatch(payload) {
  if (!selected.value.length) { ElMessage.warning('先勾选要操作的资料'); return }
  batching.value = true
  try {
    const { data } = await request.post('/api/learning/materials/batch', payload)
    const skipped = (data.skipped || []).length
    if (skipped) ElMessage.warning(`${data.message}，另有 ${skipped} 份不属于你或已不存在`)
    else ElMessage.success(data.message)
    selected.value = []
    await loadMaterials()
    loadFolders()   // 移动之后左侧文件夹计数必须跟着变，否则数字与画面不一致
    if (!materials.value.length) batchMode.value = false
  } catch (e) { /* 拦截器已提示 */ } finally {
    batching.value = false
  }
}

function batchMove() {
  // 0 = 显式选「未归类」，要传 null 给后端；clearable 清空则给 ''（不该当动作）
  if (batchFolder.value === null || batchFolder.value === '') return
  postBatch({ action: 'move', ids: selected.value, folder_id: batchFolder.value || null })
}

function batchPublic(v) { return postBatch({ action: 'public', ids: selected.value, is_public: v }) }
function batchDelete() { return postBatch({ action: 'delete', ids: selected.value }) }

// 按类型归档（需求 i）：点「教案」只看教案，再点一次取消回到全部
function setKind(k) {
  filters.kind = filters.kind === k ? '' : k
  nav.value = 'all'
  filters.folder_id = null
  loadMaterials()
}

// ── 查看 / 编辑 / 删除 ──
const viewVisible = ref(false)
const viewMat = ref(null)
const viewBody = ref(null)

// 阅读窗口尺寸偏好：存 localStorage，下次打开还是用户自己调好的那一套（需求 f）
const VIEW_KEY = 'mat_v…Size'
const VIEW_DEF = { w: 900, h: 520, top: 48, font: 1, full: false }
function loadViewSize() {
  try {
    const s = JSON.parse(localStorage.getItem(VIEW_KEY) || '{}')
    return { ...VIEW_DEF, ...s, full: false }   // full 不持久化：刷新后全屏窗口回来会挡路
  } catch (e) { return { ...VIEW_DEF } }
}
const viewSize = reactive(loadViewSize())
const saveViewSize = () => {
  try { localStorage.setItem(VIEW_KEY, JSON.stringify({ w: viewSize.w, h: viewSize.h, top: viewSize.top, font: viewSize.font })) } catch (e) { /* 隐私模式写不进就算了 */ }
}
// 非全屏时给正文固定高度（而非 max-height）：拖拽手柄才能一直贴在窗口右下角
const viewBodyStyle = computed(() => ({
  height: viewSize.full ? 'calc(100vh - 150px)' : viewSize.h + 'px',
  overflowY: 'auto',
  paddingRight: '8px',
}))
function setFont(d) {
  viewSize.font = Math.min(1.8, Math.max(0.8, Math.round((viewSize.font + d) * 1000) / 1000))
  saveViewSize()
}
function toggleFull() { viewSize.full = !viewSize.full; saveViewSize() }
function resetView() { Object.assign(viewSize, VIEW_DEF, { full: false }); saveViewSize() }

// 右下角拖拽：改 w/h 两个数，el-dialog 的 width 与正文 maxHeight 直接跟着变
let grip = null
function startGrip(e) {
  grip = { x: e.clientX, y: e.clientY, w: viewSize.w, h: viewSize.h }
  window.addEventListener('mousemove', onGripMove)
  window.addEventListener('mouseup', stopGrip)
}
function onGripMove(e) {
  if (!grip) return
  const maxW = Math.max(520, window.innerWidth - 40)
  const maxH = Math.max(240, window.innerHeight - viewSize.top - 120)
  viewSize.w = Math.min(maxW, Math.max(520, grip.w + (e.clientX - grip.x)))
  viewSize.h = Math.min(maxH, Math.max(240, grip.h + (e.clientY - grip.y)))
}
function stopGrip() {
  grip = null
  window.removeEventListener('mousemove', onGripMove)
  window.removeEventListener('mouseup', stopGrip)
  saveViewSize()
}
onBeforeUnmount(stopGrip)

async function openView(m) {
  try {
    const { data } = await request.get(`/api/learning/materials/${m.id}`)
    viewMat.value = data.material
  } catch (e) { return }
  viewVisible.value = true
}

const editVisible = ref(false)
const saving = ref(false)
const editForm = reactive({ id: null, title: '', kind: 'manual', content: '', subject: '',
                            folder_id: null, is_public: false, attachments: [] })
function openEdit(m) {
  if (m) {
    Object.assign(editForm, { id: m.id, title: m.title, kind: m.kind, content: m.content || '',
      subject: m.subject || '', folder_id: m.folder_id, is_public: !!m.is_public,
      attachments: (m.attachments || []).map(a => ({ ...a })) })
    if (!editForm.content) {
      request.get(`/api/learning/materials/${m.id}`).then(({ data }) => {
        editForm.content = data.material.content || ''
        editForm.attachments = (data.material.attachments || []).map(a => ({ ...a }))
      })
    }
  } else {
    Object.assign(editForm, { id: null, title: '', kind: 'manual', content: '', subject: '',
      folder_id: filters.folder_id || null, is_public: false, attachments: [] })
  }
  editVisible.value = true
}

async function saveMaterial() {
  if (!editForm.title.trim()) return ElMessage.warning('请填写标题')
  saving.value = true
  try {
    const payload = { title: editForm.title, kind: editForm.kind, content: editForm.content,
      subject: editForm.subject, folder_id: editForm.folder_id, is_public: editForm.is_public,
      attachments: editForm.attachments || [] }
    if (editForm.id) await request.put(`/api/learning/materials/${editForm.id}`, payload)
    else await request.post('/api/learning/materials', payload)
    ElMessage.success('已保存')
    editVisible.value = false
    loadMaterials(); loadFolders()
  } catch (e) { /* 拦截器提示 */ } finally { saving.value = false }
}

async function togglePublic(m) {
  try {
    await request.put(`/api/learning/materials/${m.id}`, { is_public: !m.is_public })
    ElMessage.success(m.is_public ? '已取消公开' : '已设为公开，他人可只读浏览')
    loadMaterials()
  } catch (e) { /* 拦截器提示 */ }
}

async function removeMaterial(m) {
  await request.delete(`/api/learning/materials/${m.id}`)
  ElMessage.success('已删除')
  loadMaterials(); loadFolders()
}

async function favToggle(m) {
  try {
    const { data } = await request.post(`/api/learning/materials/${m.id}/favorite`)
    m.is_favorited = data.favorited
    m.fav_count = data.fav_count
    ElMessage.success(data.message)
    // 收藏栏里取消收藏后这条就该从视图退掉，否则挂着一排“取消收藏”的假状态
    if (nav.value === 'fav' && !data.favorited) loadMaterials()
  } catch (e) { /* 拦截器提示 */ }
}

// ── 举报（v7.44 从已下线的学习广场迁入；教师处理入口在「AI 治理」面板）──
const reportVisible = ref(false)
const reportMat = ref(null)
const reportReason = ref('')
const reporting = ref(false)
function openReport(m) {
  reportMat.value = m
  reportReason.value = ''
  reportVisible.value = true
}
async function submitReport() {
  reporting.value = true
  try {
    const { data } = await request.post(`/api/learning/materials/${reportMat.value.id}/report`,
      { reason: reportReason.value })
    ElMessage.success(data.message)
    reportVisible.value = false
  } catch (e) { /* 409 重复举报等由拦截器提示 */ } finally { reporting.value = false }
}

function openProfile(uid) {
  if (!uid) return
  router.push(`/learning/user/${uid}`)
}

// ── 文件夹 ──
async function openFolderCreate() {
  try {
    const { value } = await ElMessageBox.prompt('文件夹名称', '新建文件夹', { inputPattern: /\S+/, inputErrorMessage: '名称不能为空' })
    await request.post('/api/learning/folders', { name: value.trim() })
    ElMessage.success('已创建')
    loadFolders()
  } catch (e) { /* 取消 */ }
}

async function onFolderCmd(cmd, f) {
  if (cmd === 'rename') {
    try {
      const { value } = await ElMessageBox.prompt('新名称', '重命名文件夹', { inputValue: f.name, inputPattern: /\S+/, inputErrorMessage: '名称不能为空' })
      await request.put(`/api/learning/folders/${f.id}`, { name: value.trim() })
      loadFolders()
    } catch (e) { /* 取消 */ }
  } else if (cmd === 'delete') {
    try {
      await ElMessageBox.confirm('删除后文件夹内资料将回到「全部资料」，不会丢失', '删除文件夹', { type: 'warning' })
      await request.delete(`/api/learning/folders/${f.id}`)
      if (filters.folder_id === f.id) setNav('all')
      ElMessage.success('已删除')
      loadFolders(); loadMaterials()
    } catch (e) { /* 取消 */ }
  }
}

// ── AI 生成 ──
const genVisible = ref(false)
const generating = ref(false)
const genForm = reactive({ prompt: '', kind: 'auto', subject: '', difficulty: '', folder_id: null })
async function doGenerate() {
  if (!genForm.prompt.trim()) return ElMessage.warning('请输入知识点主题')
  generating.value = true
  try {
    const { data } = await request.post('/api/learning/materials/generate', {
      prompt: genForm.prompt, kind: genForm.kind, subject: genForm.subject,
      difficulty: genForm.difficulty, folder_id: genForm.folder_id
    }, {
      // v7.53：原本这条调用没单独设超时，吃 request.js 默认的 30s，而后端
      // ai_generate_material 按 AI_DOC_TIMEOUT=180s 等模型（services.py L716-722 的注释就写着
      // “这类产出动辄几千字”）——超 30s 的文档在浏览器这侧必被中断，而后端会继续跑完
      // 并写库：用户看到一条错，刷一下资料却已在库里。按后端上限放宽到 200s（留网络余量）
      timeout: 200 * 1000
    })
    genVisible.value = false
    if (data.source === 'rule') ElMessage.warning('AI 服务暂不可用，已生成规则化框架大纲')
    else ElMessage.success(`已生成「${data.kind_name || KINDS[data.kind] || data.kind}」`)
    genForm.prompt = ''
    loadMaterials(); loadFolders(); loadQuota()
    viewMat.value = data.material
    viewVisible.value = true
  } catch (e) {
    if (e.response?.status === 429) ElMessage.error(e.response.data?.message || '今日 AI 额度已用完')
  } finally { generating.value = false }
}

// 通知直达：/learning/materials?material=<id> 打开那一份（v7.18 需求 b）。
// 单份 AI 生成的通知带 related_id，光落到列表页还得用户自己找刚才那份。
async function openMaterialFromQuery() {
  const mid = Number(route.query.material)
  if (mid) await openView({ id: mid })
}

// v7.53：/learning/materials?kp=<id>&kp_name=<名> 由知识点页的「到资料库看全部」带上。
// 必须先写 filters 再拉列表，所以与 openMaterialFromQuery 分开；kp_name 只用于展示筛子。
function applyKpQuery() {
  const kp = Number(route.query.kp)
  if (!kp) return
  filters.kp = kp
  kpFilterName.value = String(route.query.kp_name || '')
}

onMounted(() => {
  // v7.53：原先 loadMaterials() 与 openMaterialFromQuery() 并发，谁后回来谁覆盖列表，
  // 带 ?kp= 进来会闪回整库；现在先把 URL 里的筛子读进状态再拉一次
  // （旧的 onMounted 已合并到本处，不得再开第二个，否则列表会拉两次）
  applyKpQuery()
  loadMaterials(); loadFolders(); loadQuota(); openMaterialFromQuery()
})
</script>

<style scoped>
.mat-page { padding: 4px; }
.page-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }
.page-head h2 { margin: 0; }
.head-right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mat-body { display: flex; gap: 14px; align-items: flex-start; }
.folder-panel { width: 200px; flex-shrink: 0; background: var(--el-bg-color, #fff); border: 1px solid var(--el-border-color-lighter, #ebeef5); border-radius: 8px; padding: 8px; }
.folder-item { display: flex; align-items: center; gap: 6px; padding: 8px 10px; border-radius: 6px; cursor: pointer; font-size: 14px; }
.kind-item .folder-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kind-item.zero { opacity: .55; }   /* 0 份的档也列出（分栏骨架稳定），但压暗不抢眼 */
.folder-item:hover { background: var(--el-fill-color-light, #f5f7fa); }
.folder-item.active { background: var(--el-color-primary-light-9, #ecf5ff); color: var(--el-color-primary, #409eff); }
.folder-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.folder-count { color: #909399; font-size: 12px; }
.folder-more { color: #909399; padding: 0 4px; }
.material-panel { flex: 1; min-width: 0; }
.mat-card { display: flex; align-items: center; gap: 8px; background: var(--el-bg-color, #fff); border: 1px solid var(--el-border-color-lighter, #ebeef5); border-radius: 8px; padding: 12px 14px; margin-bottom: 10px; }
.mat-main { flex: 1; min-width: 0; cursor: pointer; }
.mat-title { font-weight: 600; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.mat-excerpt { color: #606266; font-size: 13px; margin: 4px 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mat-meta { color: #909399; font-size: 12px; display: flex; gap: 6px; flex-wrap: wrap; }
.mat-kp { color: #6366f1; }
/* v7.43 A6：资料卡 KP/计划可点锚 */
.mat-anchor {
  color: #06b6d4;
  cursor: pointer;
}
.mat-anchor:hover { text-decoration: underline; }
.meta-item { margin-left: 4px; }
.mat-ops { flex-shrink: 0; }
/* v7.54 批量态：工具条走 Element CSS 变量，暗色主题自动适配 */
.batch-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
  padding: 8px 12px;
  border: 1px solid var(--el-color-warning-light-5, #f3d19e);
  background: var(--el-color-warning-light-9, #fdf6ec);
  border-radius: 8px;
}
.batch-count { font-size: 13px; color: var(--el-color-warning, #e6a23c); font-weight: 600; }
.mat-check { flex-shrink: 0; }
/* v7.54 全域检索弹窗分区 */
.gs-body { min-height: 120px; }
.gs-group { margin-bottom: 14px; }
.gs-head { display: flex; align-items: center; gap: 8px; font-size: 13px; margin-bottom: 4px; }
.gs-title { font-weight: 600; }
.gs-count { color: var(--el-text-color-secondary, #909399); }
.gs-more { margin-left: auto; color: #06b6d4; cursor: pointer; }
.gs-list { list-style: none; margin: 0; padding: 0; }
.gs-list li {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 6px;
  cursor: pointer;
  font-size: 13px;
}
.gs-list li:hover { background: var(--el-fill-color-light, #f5f7fa); }
.gs-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.gs-sub { color: var(--el-text-color-secondary, #909399); font-size: 12px; flex-shrink: 0; }
.view-head { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; flex-wrap: wrap; }
.view-meta { color: #909399; font-size: 12px; flex: 1; }
/* v7.44 举报弹窗提示（走 Element CSS 变量，暗色主题自动适配）*/
.rp-hint { color: var(--el-text-color-secondary); font-size: 13px; margin: 0 0 10px; }
.tip { color: #909399; font-size: 12px; margin-left: 10px; }
.tip-block { color: #909399; font-size: 12px; line-height: 1.7; margin-top: 6px; }
.tip-block code { background: rgba(127, 127, 127, .15); border-radius: 3px; padding: 0 4px; }
/* 查看窗口：头部工具条 + 右下角拖拽手柄（v7.18 需求 f） */
.vh-row { display: flex; align-items: center; gap: 12px; }
.vh-title { font-size: 16px; font-weight: 600; flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.vh-tools { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
.vh-tip { font-size: 12px; color: var(--el-text-color-secondary, #909399); margin-top: 4px; }
.view-body { position: relative; }
.dlg-grip {
  position: absolute; right: 0; bottom: 0; width: 16px; height: 16px; cursor: nwse-resize;
  border-right: 3px solid var(--el-color-primary, #409eff);
  border-bottom: 3px solid var(--el-color-primary, #409eff); border-radius: 0 0 6px 0; opacity: .55;
}
.dlg-grip:hover { opacity: 1; }
@media (max-width: 768px) { .mat-body { flex-direction: column; } .folder-panel { width: 100%; } }
</style>
