<template>
  <div class="study-notes">
    <div class="page-header">
      <div>
        <h1 class="page-title">学习笔记</h1>
        <p class="page-subtitle">随手记下每一个灵感与总结，日积月累就是你的知识资产</p>
      </div>
      <div class="header-actions">
        <el-button @click="explainVisible = true; loadCards()">
          <el-icon><MagicStick /></el-icon>&nbsp;即问即讲
        </el-button>
        <el-button type="primary" @click="openEditor(null)">
          <el-icon><Plus /></el-icon>&nbsp;新建笔记
        </el-button>
      </div>
    </div>

    <!-- 筛选 -->
    <div class="filter-bar">
      <el-input v-model="searchKey" placeholder="搜索标题 / 内容" clearable style="width: 220px"
                :prefix-icon="Search" @keyup.enter="load" @clear="load" />
      <el-select v-model="filterTag" placeholder="全部标签" clearable style="width: 150px" @change="load">
        <el-option v-for="t in allTags" :key="t" :label="t" :value="t" />
      </el-select>
      <el-select v-model="filterCategory" placeholder="全部分类" clearable style="width: 150px" @change="load">
        <el-option v-for="c in allCategories" :key="c" :label="c" :value="c" />
      </el-select>
      <el-button @click="load">刷新</el-button>
      <span class="count-tip">共 {{ notes.length }} 篇</span>
    </div>

    <el-empty v-if="!loading && !notes.length" description="还没有笔记，写一篇或让 AI 讲一个知识点转存吧" />

    <div class="note-grid">
      <!-- 单击卡片进阅读视图；编辑入口在阅读视图内（不绑双击，避免 click+dblclick 连发弹两层） -->
      <div v-for="n in notes" :key="n.id" class="note-card" :class="{ pinned: n.pinned }"
           @click="openViewer(n)">
        <div class="note-card-head">
          <span class="note-title">{{ n.title }}</span>
          <el-icon v-if="n.pinned" class="pin-icon" title="已置顶" @click.stop="togglePin(n)"><Top /></el-icon>
          <el-icon v-else class="pin-icon hidden" @click.stop="togglePin(n)"><Top /></el-icon>
        </div>
        <div class="note-excerpt">{{ n.excerpt || '（空白笔记）' }}</div>
        <div class="note-meta">
          <el-tag v-if="n.category" size="small" effect="plain">{{ n.category }}</el-tag>
          <el-tag v-for="t in (n.tags || [])" :key="t" size="small" type="info" effect="plain">{{ t }}</el-tag>
          <el-tag v-if="n.source === 'explain'" size="small" type="warning" effect="plain">AI 讲解</el-tag>
          <el-tag v-if="n.is_public" size="small" type="success" effect="plain">已公开</el-tag>
          <el-tag v-else size="small" type="info" effect="plain">私有</el-tag>
          <el-tag v-if="n.attachments?.length" size="small" type="info" effect="dark">📎 {{ n.attachments.length }}</el-tag>
          <span v-if="n.share_post_id || n.share_moment_id" class="note-shared"
                title="已发布到社区">🔗</span>
          <span class="note-time">{{ fmtTime(n.updated_at) }}</span>
        </div>
      </div>
    </div>

    <!-- 笔记阅读视图（单击卡片：直接看渲染后的正文；窗口可拖拽缩放，内容区独立滚动） -->
    <el-dialog v-model="viewerVisible" :width="viewerSize.w + 'px'" :top="viewerSize.top + 'px'"
               :fullscreen="viewerSize.full" :close-on-click-modal="false" :show-close="false"
               draggable class="editor-dialog">
      <template #header="{ close }">
        <div class="ed-head">
          <div class="ed-head-main">
            <span class="ed-title">{{ viewer.title || '笔记' }}</span>
            <span class="ed-sub">拖动右下角可调整窗口大小{{ viewerSize.full ? '（放大模式下已禁用）' : '' }}，正文可滚动阅读</span>
          </div>
          <div class="ed-tools">
            <el-button size="small" text @click="resetViewerSize">复位</el-button>
            <el-button size="small" text @click="toggleViewerFull">
              {{ viewerSize.full ? '还原' : '放大' }}
            </el-button>
            <el-button size="small" text @click="close">✕</el-button>
          </div>
        </div>
      </template>
      <div class="viewer-shell">
        <div v-loading="viewerLoading" class="viewer-body viewer-scroll" :style="viewerBodyStyle">
          <div class="viewer-meta">
            <el-tag v-if="viewer.category" size="small" effect="plain">{{ viewer.category }}</el-tag>
            <el-tag v-for="t in (viewer.tags || [])" :key="t" size="small" type="info" effect="plain">{{ t }}</el-tag>
            <el-tag v-if="viewer.source === 'explain'" size="small" type="warning" effect="plain">AI 讲解</el-tag>
            <span class="note-time">{{ fmtTime(viewer.updated_at) }}</span>
          </div>
          <MdView :content="viewer.content || '（空白笔记）'" class="viewer-content" />
          <MaterialAttachments :items="viewer.attachments || []" />
          <div v-if="viewer.share_post_id || viewer.share_moment_id" class="viewer-shared">
            <el-link v-if="viewer.share_post_id" type="primary" :underline="false"
                     @click="router.push(`/community/${viewer.share_post_id}`)">已发布为社区帖子，查看该帖</el-link>
            <el-link v-if="viewer.share_moment_id" type="primary" :underline="false"
                     @click="router.push(`/community/moments/${viewer.share_moment_id}`)">已发布为社区动态，查看动态</el-link>
          </div>
        </div>
        <span v-if="!viewerSize.full" class="dlg-grip" title="拖动调节窗口大小"
              @mousedown.stop="startViewerGrip"></span>
      </div>
      <template #footer>
        <el-button type="danger" plain @click="removeNoteFromViewer">删除</el-button>
        <span class="switch-box">
          <el-switch v-model="viewer.is_public" @change="toggleNotePublic" />
          <span class="switch-label">公开给同学看</span>
        </span>
        <el-button @click="openShare">发布到社区</el-button>
        <el-button @click="viewerVisible = false">关闭</el-button>
        <el-button type="primary" @click="editFromViewer">编辑</el-button>
      </template>
    </el-dialog>

    <!-- 笔记编辑弹窗（与心得编辑器同一套：居中、可拖拽缩放、可放大还原） -->
    <el-dialog v-model="editorVisible" :width="editorSize.w + 'px'" :top="editorSize.top + 'px'"
               :fullscreen="editorSize.full" :close-on-click-modal="false" :show-close="false"
               draggable class="editor-dialog">
      <template #header="{ close }">
        <div class="ed-head">
          <div class="ed-head-main">
            <span class="ed-title">{{ editor.id ? '编辑笔记' : '新建笔记' }}</span>
            <span class="ed-sub">支持 Markdown 与 LaTeX；写完切到预览就是最终阅读效果</span>
          </div>
          <div class="ed-tools">
            <el-button size="small" text @click="resetEditorSize">复位</el-button>
            <el-button size="small" text @click="toggleEditorFull">
              {{ editorSize.full ? '还原' : '放大' }}
            </el-button>
            <el-button size="small" text @click="close">✕</el-button>
          </div>
        </div>
      </template>

      <div class="editor-shell">
        <div class="editor-body" :style="editorBodyStyle">
        <el-form :model="editor" label-position="top" class="editor-form">
          <el-form-item label="标题">
            <el-input v-model="editor.title" placeholder="给这篇笔记起个名字" maxlength="200" show-word-limit />
          </el-form-item>
          <div class="meta-grid">
            <el-form-item label="分类">
              <el-select v-model="editor.category" placeholder="可选" clearable filterable allow-create style="width: 100%">
                <el-option v-for="c in allCategories" :key="c" :label="c" :value="c" />
              </el-select>
            </el-form-item>
            <el-form-item label="标签">
              <el-select v-model="editor.tags" multiple filterable allow-create default-first-option
                         placeholder="输入后回车创建" style="width: 100%">
                <el-option v-for="t in allTags" :key="t" :label="t" :value="t" />
              </el-select>
            </el-form-item>
          </div>
        </el-form>
        <div class="editor-tools">
          <el-button size="small" :loading="uploading" @click="pickImage">
            <el-icon><Picture /></el-icon>&nbsp;插入图片
          </el-button>
          <el-button size="small" :loading="attaching" @click="pickAttachment">
            <el-icon><Paperclip /></el-icon>&nbsp;上传附件
          </el-button>
          <el-checkbox v-model="editor.pinned" size="small">置顶</el-checkbox>
          <input ref="fileInput" type="file" accept="image/png,image/jpeg,image/gif,image/webp"
                 style="display: none" @change="onFileChange" />
          <input ref="attachInput" type="file" style="display: none"
                 accept=".pdf,.doc,.docx,.txt,.md,.ppt,.pptx,.xls,.xlsx,.csv,.zip,.rar,.7z,.png,.jpg,.jpeg,.gif,.webp,.mp4,.webm,.py,.java,.c,.cpp,.js,.ts,.html,.css,.sql"
                 @change="onAttachChange" />
        </div>
        <div v-if="editorAttachments.length" class="editor-attach">
          <span class="img-label">附件：</span>
          <a v-for="(a, i) in editorAttachments" :key="i" class="att-link" @click="downloadAttachment(i, a)">
            {{ a.name || a.filename }}（{{ fmtSize(a.size) }}）
          </a>
          <el-button v-for="(a, i) in editorAttachments" :key="'d' + i" link type="danger" size="small"
                     @click="removeAttachment(i)">删{{ i + 1 }}</el-button>
        </div>
        <div v-else-if="!editor.id" class="attach-hint">附件可传 PDF/Word/Excel/PPT/图片/视频/代码，≤500MB；新建笔记需先保存后再上传附件</div>
        <div class="editor-mode">
          <el-radio-group v-model="editMode" size="small">
            <el-radio-button value="write">编写</el-radio-button>
            <el-radio-button value="preview">预览</el-radio-button>
          </el-radio-group>
          <span class="mode-hint">正文支持 Markdown、公式与化学式（$...$、$\ce{...}$）、代码块、mermaid 流程图/思维导图，预览即最终阅读效果</span>
        </div>
        <MdField v-show="editMode === 'write'" v-model="editor.content" :previewable="false"
                 :min-rows="12" :max-rows="26" :maxlength="20000"
                 placeholder="支持 Markdown 语法；工具栏可插入公式、化学式、代码、流程图与思维导图" />
        <el-scrollbar v-if="editMode === 'preview'" class="editor-preview"
                      :style="{ maxHeight: editorSize.full ? 'calc(100vh - 300px)' : Math.max(240, editorSize.h - 280) + 'px' }">
          <MdView :content="editor.content || '（暂无内容）'" />
        </el-scrollbar>
        <div v-if="editorImages.length" class="editor-images">
          <span class="img-label">已插入图片：</span>
          <a v-for="(u, i) in editorImages" :key="i" :href="u" target="_blank" class="img-link">图 {{ i + 1 }}</a>
        </div>
        </div>
        <span v-if="!editorSize.full" class="dlg-grip" title="拖动调节窗口大小"
              @mousedown.stop="startGrip"></span>
      </div>
      <template #footer>
        <div class="editor-footer">
          <span class="foot-words">正文 {{ editorWords }} 字<span class="foot-tip"> ·
            {{ editorSize.full ? '放大模式，点“还原”可继续拖拽缩放' : '拖动右下角可调窗口大小' }}</span></span>
          <div>
            <el-button v-if="editor.id" type="danger" plain @click="removeNote">删除</el-button>
            <el-button @click="editorVisible = false">取消</el-button>
            <el-button type="primary" :loading="saving" :disabled="!editor.title.trim()" @click="saveNote">保存</el-button>
          </div>
        </div>
      </template>
    </el-dialog>

    <!-- 即问即讲弹窗 -->
    <el-dialog v-model="explainVisible" title="即问即讲 · 知识点讲解卡" width="620px" top="6vh">
      <div class="explain-row">
        <el-input v-model="explainTopic" placeholder="输入任意知识点或问题，如：梯度下降、定积分的几何意义"
                  maxlength="200" clearable @keyup.enter="generateCard" />
        <el-button type="primary" :loading="explainLoading" @click="generateCard">讲解</el-button>
      </div>
      <div v-if="explainTip" class="explain-tip">{{ explainTip }}</div>
      <div v-if="currentCard" class="explain-card-box">
        <div class="explain-card-title">{{ currentCard.topic }}</div>
        <div class="explain-card-content">{{ currentCard.content }}</div>
        <el-button size="small" type="success" plain :loading="toNoteLoading" @click="cardToNote(currentCard)">
          转存为笔记
        </el-button>
      </div>
      <div v-if="cards.length" class="history-cards">
        <div class="history-label">历史讲解卡</div>
        <div v-for="c in cards" :key="c.id" class="history-card-item">
          <span class="hc-topic" @click="currentCard = c">{{ c.topic }}</span>
          <span class="hc-time">{{ fmtTime(c.created_at) }}</span>
          <el-button size="small" text @click="cardToNote(c)">转笔记</el-button>
          <el-button size="small" text type="danger" @click="removeCard(c.id)">删</el-button>
        </div>
      </div>
    </el-dialog>

    <!-- 发布到社区：帖子 / 微博动态二选一（已发过的通道置灰） -->
    <el-dialog v-model="shareVisible" title="发布到社区" width="440px"
               :close-on-click-modal="false" :close-on-press-escape="!sharing">
      <template v-if="!shareBlocked">
        <el-radio-group v-model="shareTarget" class="share-targets">
          <el-radio value="post" :disabled="!canSharePost">
            社区帖子（经验 / 资源区，可被检索与回复）{{ canSharePost ? '' : ' · 已发布' }}
          </el-radio>
          <el-radio value="moment" :disabled="!canShareMoment">
            微博动态（动态流，适合短阅读与转发）{{ canShareMoment ? '' : ' · 已发布' }}
          </el-radio>
        </el-radio-group>
        <div class="share-row">
          <el-switch v-model="shareAnonymous" />
          <span class="share-label">匿名发布</span>
        </div>
        <p class="share-tip">发布后会同时把这篇笔记设为公开，同学可只读查看。</p>
      </template>
      <div v-else class="share-done">
        <p class="share-done-text">这篇笔记已发布到社区：</p>
        <el-link v-if="viewer.share_post_id" type="primary" :underline="false"
                 @click="router.push(`/community/${viewer.share_post_id}`)">查看社区帖子</el-link>
        <el-link v-if="viewer.share_moment_id" type="primary" :underline="false"
                 @click="router.push(`/community/moments/${viewer.share_moment_id}`)">查看微博动态</el-link>
      </div>
      <template #footer>
        <el-button :disabled="sharing" @click="shareVisible = false">取消</el-button>
        <el-button v-if="!shareBlocked" type="primary" :loading="sharing" @click="doShare">发布</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search, Plus, Top, Picture, Paperclip, MagicStick } from '@element-plus/icons-vue'
import request from '../utils/request'
import { useDialogSize } from '../utils/dialogSize'
import MdView from '../components/MdView.vue'

const router = useRouter()
import MdField from '../components/MdField.vue'
import MaterialAttachments from '../components/MaterialAttachments.vue'

const notes = ref([])
const allTags = ref([])
const allCategories = ref([])
const loading = ref(false)
const searchKey = ref('')
const filterTag = ref('')
const filterCategory = ref('')

function fmtTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

async function load() {
  loading.value = true
  try {
    const params = {}
    if (searchKey.value.trim()) params.q = searchKey.value.trim()
    if (filterTag.value) params.tag = filterTag.value
    if (filterCategory.value) params.category = filterCategory.value
    const res = await request.get('/api/learning/notes', { params })
    notes.value = res.data.items || []
    allTags.value = res.data.tags || []
    allCategories.value = res.data.categories || []
  } catch (e) { /* 拦截器已提示 */ }
  loading.value = false
}
onMounted(load)

// ── 阅读视图（单击卡片）：正文走全站统一 RichContent 渲染，不直接进编辑器 ──
const viewerVisible = ref(false)
const viewerLoading = ref(false)
const viewer = reactive({ id: null, title: '', content: '', category: '', tags: [], source: '', pinned: false, is_public: false, share_post_id: null, share_moment_id: null, attachments: [], updated_at: '' })

async function openViewer(n) {
  viewer.id = n.id
  viewer.title = n.title
  viewer.content = ''
  viewer.category = n.category || ''
  viewer.tags = [...(n.tags || [])]
  viewer.source = n.source || ''
  viewer.pinned = !!n.pinned
  viewer.is_public = !!n.is_public
  viewer.share_post_id = n.share_post_id || null
  viewer.share_moment_id = n.share_moment_id || null
  viewer.attachments = [...(n.attachments || [])]
  viewer.updated_at = n.updated_at || ''
  viewerVisible.value = true
  viewerLoading.value = true
  try {
    // 列表只给 excerpt，正文需拉详情
    const res = await request.get(`/api/learning/notes/${n.id}`)
    const d = res.data
    viewer.content = d.content || ''
    viewer.is_public = !!d.is_public
    viewer.share_post_id = d.share_post_id || null
    viewer.share_moment_id = d.share_moment_id || null
    viewer.attachments = [...(d.attachments || [])]
    viewer.updated_at = d.updated_at || viewer.updated_at
  } catch (e) { /* 拦截器已提示 */ }
  viewerLoading.value = false
}

async function toggleNotePublic(on) {
  try {
    await request.put(`/api/learning/notes/${viewer.id}/public`, { is_public: !!on })
    ElMessage.success(on ? '已公开，同学可只读查看' : '已设为私有')
    await load()
  } catch (e) {
    viewer.is_public = !on
  }
}

// ── 发布到社区：帖子 / 动态二选一；已发过的通道置灰 ──
const shareVisible = ref(false)
const sharing = ref(false)
const shareTarget = ref('post')
const shareAnonymous = ref(true)
const canSharePost = computed(() => !viewer.share_post_id)
const canShareMoment = computed(() => !viewer.share_moment_id)
const shareBlocked = computed(() => !canSharePost.value && !canShareMoment.value)

function openShare() {
  if (!(viewer.content || '').trim()) {
    ElMessage.warning('空白笔记先写点内容再发布')
    return
  }
  shareTarget.value = canSharePost.value ? 'post' : 'moment'
  shareAnonymous.value = true
  shareVisible.value = true
}

async function doShare() {
  if (shareBlocked.value) return
  if (shareTarget.value === 'post' && !canSharePost.value) shareTarget.value = 'moment'
  if (shareTarget.value === 'moment' && !canShareMoment.value) shareTarget.value = 'post'
  sharing.value = true
  try {
    const res = await request.post(`/api/learning/notes/${viewer.id}/share`,
      { target: shareTarget.value, anonymous: shareAnonymous.value })
    ElMessage.success(res.data.existed ? '这篇笔记已经发布过了'
      : (shareTarget.value === 'moment' ? '已发布为社区动态' : '已分享到社区中心'))
    if (res.data.post_id) viewer.share_post_id = res.data.post_id
    if (res.data.moment_id) viewer.share_moment_id = res.data.moment_id
    viewer.is_public = true
    shareVisible.value = false
    await load()
  } catch (e) { /* 拦截器已提示 */ }
  sharing.value = false
}

function editFromViewer() {
  const n = { ...viewer, attachments: viewer.attachments }
  viewerVisible.value = false
  openEditor(n)
}

async function removeNoteFromViewer() {
  try {
    await ElMessageBox.confirm('确定删除这篇笔记？', '确认')
    await request.delete(`/api/learning/notes/${viewer.id}`)
    ElMessage.success('已删除')
    viewerVisible.value = false
    await load()
  } catch (e) { /* 取消或失败 */ }
}

// ── 编辑器 ──
const editorVisible = ref(false)
const saving = ref(false)
const uploading = ref(false)
const fileInput = ref(null)
const editMode = ref('write')
const editor = reactive({ id: null, title: '', content: '', category: '', tags: [], pinned: false })

// 弹窗尺寸偏好：居中弹窗 + 右下角拖拽改宽高 + 放大/还原，记在本机
const {
  size: editorSize, bodyStyle: editorBodyStyle,
  startGrip, toggleFull: toggleEditorFull, reset: resetEditorSize,
} = useDialogSize('note_editor_size', { w: 960, h: 640 })

// 阅读视图同一套尺寸能力：只读时也希望能拖大窗口、通读长文
const {
  size: viewerSize, bodyStyle: viewerBodyStyle,
  startGrip: startViewerGrip, toggleFull: toggleViewerFull, reset: resetViewerSize,
} = useDialogSize('note_viewer_size', { w: 880, h: 640 })

const editorWords = computed(() => (editor.content || '').replace(/\s/g, '').length)

const editorImages = computed(() =>
  (editor.content.match(/\/uploads\/[\w.\-/]+/g) || []))

function openEditor(n) {
  editMode.value = 'write'
  editor.id = n ? n.id : null
  editor.title = n ? n.title : ''
  editor.content = ''
  editor.category = n ? (n.category || '') : ''
  editor.tags = n ? [...(n.tags || [])] : []
  editor.pinned = n ? !!n.pinned : false
  editorAttachments.value = n ? [...(n.attachments || [])] : []
  if (n) {
    request.get(`/api/learning/notes/${n.id}`)
      .then(res => { editor.content = res.data.content || '' })
      .catch(() => {})
  }
  editorVisible.value = true
}

async function saveNote() {
  saving.value = true
  try {
    const payload = {
      title: editor.title.trim(), content: editor.content,
      category: editor.category || null, tags: editor.tags,
    }
    if (editor.id) {
      payload.pinned = editor.pinned
      await request.put(`/api/learning/notes/${editor.id}`, payload)
    } else {
      await request.post('/api/learning/notes', payload)
    }
    ElMessage.success('已保存')
    editorVisible.value = false
    await load()
  } catch (e) { /* ignore */ }
  saving.value = false
}

async function removeNote() {
  try {
    await ElMessageBox.confirm('确定删除这篇笔记？', '确认')
    await request.delete(`/api/learning/notes/${editor.id}`)
    ElMessage.success('已删除')
    editorVisible.value = false
    await load()
  } catch (e) { /* 取消或失败 */ }
}

async function togglePin(n) {
  try {
    await request.put(`/api/learning/notes/${n.id}`, { title: n.title, pinned: !n.pinned })
    await load()
  } catch (e) { /* ignore */ }
}

// ── 图片上传（笔记配图） ──
function pickImage() {
  fileInput.value?.click()
}

async function onFileChange(ev) {
  const file = ev.target.files?.[0]
  ev.target.value = ''
  if (!file) return
  if (file.size > 5 * 1024 * 1024) {
    ElMessage.error('图片大小不能超过 5MB')
    return
  }
  uploading.value = true
  try {
    const fd = new FormData()
    fd.append('file', file)
    const res = await request.post('/api/learning/upload', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
    editor.content += `\n![${res.data.name}](${res.data.url})\n`
    ElMessage.success('图片已插入')
  } catch (e) { /* ignore */ }
  uploading.value = false
}

// ── 附件上传（v4.6 统一白名单：文档/表格/压缩包/图片/视频/代码，≤50MB）──
const attaching = ref(false)
const attachInput = ref(null)
const editorAttachments = ref([])
const fmtSize = (n) => !n ? '0KB' : (n > 1048576 ? (n / 1048576).toFixed(1) + 'MB' : Math.max(1, Math.round(n / 1024)) + 'KB')

function pickAttachment() {
  if (!editor.id) {
    ElMessage.warning('请先保存笔记，再上传附件')
    return
  }
  attachInput.value?.click()
}

async function onAttachChange(ev) {
  const file = ev.target.files?.[0]
  ev.target.value = ''
  if (!file || !editor.id) return
  attaching.value = true
  try {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('note_id', String(editor.id))
    await request.post('/api/learning/attachments', fd, { timeout: 15 * 60 * 1000 })
    editorAttachments.value.push({ filename: file.name, size: file.size })
    ElMessage.success(`附件「${file.name}」已上传`)
    await load()
    // 重载后拿服务端归一化的附件（含名称/大小/类型），保证阅读视图能预览 PDF/图片/视频
    const fresh = notes.value.find(x => x.id === editor.id)
    if (fresh) editorAttachments.value = [...(fresh.attachments || [])]
  } catch (e) { /* 拦截器已提示 */ }
  attaching.value = false
}

async function downloadAttachment(idx, a) {
  try {
    const res = await request.get(`/api/learning/attachments/${editor.id}/${idx}/download`, { responseType: 'blob' })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(res.data)
    link.download = a.name || a.filename || 'download'
    link.click()
    URL.revokeObjectURL(link.href)
  } catch (e) { /* ignore */ }
}

async function removeAttachment(idx) {
  try {
    await request.delete(`/api/learning/attachments/${editor.id}/${idx}`)
    editorAttachments.value.splice(idx, 1)
    ElMessage.success('已删除附件')
    await load()
  } catch (e) { /* ignore */ }
}

// ── 即问即讲讲解卡 ──
const explainVisible = ref(false)
const explainTopic = ref('')
const explainLoading = ref(false)
const explainTip = ref('')
const currentCard = ref(null)
const cards = ref([])
const toNoteLoading = ref(false)

async function loadCards() {
  try {
    const res = await request.get('/api/learning/explain/list')
    cards.value = res.data.items || []
  } catch (e) { /* ignore */ }
}

async function generateCard() {
  const topic = explainTopic.value.trim()
  if (!topic) return
  explainLoading.value = true
  explainTip.value = ''
  try {
    const res = await request.post('/api/learning/explain', { topic })
    currentCard.value = res.data.card
    if (res.data.source === 'rule') explainTip.value = 'AI 服务暂不可用，本卡片为系统框架提示，稍后可重新生成'
    await loadCards()
  } catch (e) {
    explainTip.value = '讲解卡生成失败，请稍后重试'
  }
  explainLoading.value = false
}

async function cardToNote(card) {
  toNoteLoading.value = true
  try {
    const res = await request.post(`/api/learning/explain/${card.id}/to-note`)
    ElMessage.success('已转存为笔记')
    explainVisible.value = false
    await load()
    if (res.data.note) {
      // 打开刚转存的笔记确认（转存结果以阅读视图呈现，不直接进编辑态）
      openViewer({ id: res.data.note.id, title: res.data.note.title, category: res.data.note.category, tags: res.data.note.tags, pinned: false, attachments: [] })
    }
  } catch (e) { /* ignore */ }
  toNoteLoading.value = false
}

async function removeCard(cid) {
  try {
    await request.delete(`/api/learning/explain/${cid}`)
    if (currentCard.value?.id === cid) currentCard.value = null
    await loadCards()
  } catch (e) { /* ignore */ }
}
</script>

<style scoped>
.study-notes { padding: 20px; max-width: 1100px; }
.page-header { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 18px; }
.page-title { font-size: 26px; font-weight: 700; margin: 0 0 6px; color: var(--text-primary); }
.page-subtitle { font-size: 13px; color: var(--text-muted); margin: 0; }
.header-actions { display: flex; gap: 10px; flex-shrink: 0; }

.filter-bar { display: flex; gap: 10px; align-items: center; margin-bottom: 16px; flex-wrap: wrap; }
.count-tip { font-size: 13px; color: var(--text-muted); margin-left: auto; }

.note-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 14px; }
.note-card {
  background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 12px;
  padding: 16px 18px; cursor: pointer; transition: border-color 0.2s, transform 0.2s;
  display: flex; flex-direction: column; gap: 8px; min-width: 0;
}
.note-card:hover { border-color: #06b6d4; transform: translateY(-2px); }
.note-card.pinned { border-left: 3px solid #f59e0b; }
.note-card-head { display: flex; align-items: flex-start; gap: 8px; }
.note-title {
  flex: 1; font-size: 15px; font-weight: 600; color: var(--text-primary);
  overflow: hidden; text-overflow: ellipsis; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
}
.pin-icon { color: #f59e0b; flex-shrink: 0; }
.pin-icon.hidden { opacity: 0; }
.note-card:hover .pin-icon.hidden { opacity: 0.6; }
.note-excerpt { font-size: 13px; color: var(--text-muted); line-height: 1.6; flex: 1;
  overflow: hidden; text-overflow: ellipsis; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; }
.note-meta { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.note-time { font-size: 11px; color: var(--text-muted); margin-left: auto; }

/* 编辑弹窗皮肤见 style.css .editor-dialog / .editor-body / .editor-form */
.meta-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 0 12px;
}
.foot-tip { color: var(--text-muted); }
.editor-tools { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.editor-mode { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.mode-hint { font-size: 12px; color: var(--text-muted); }
.editor-preview { border: 1px solid var(--border-color); border-radius: 8px; padding: 12px 14px; min-height: 180px; }

.viewer-shell { position: relative; }
.viewer-body { display: flex; flex-direction: column; gap: 10px; }
.viewer-meta { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.viewer-content { font-size: 14px; color: var(--text-primary); padding-right: 12px; }
/* 阅读区滚动条：加宽并常显配色，长文浏览时能一眼看到还能往下翻 */
.viewer-scroll::-webkit-scrollbar { width: 10px; }
.viewer-scroll::-webkit-scrollbar-track { background: transparent; }
.viewer-scroll::-webkit-scrollbar-thumb {
  background: rgba(139, 92, 246, 0.35); border-radius: 6px; border: 2px solid transparent;
  background-clip: padding-box;
}
.viewer-scroll::-webkit-scrollbar-thumb:hover { background: rgba(139, 92, 246, 0.6); background-clip: padding-box; }
.viewer-scroll { scrollbar-width: thin; scrollbar-color: rgba(139, 92, 246, 0.45) transparent; }
.viewer-attach { font-size: 12px; color: var(--text-muted); display: flex; align-items: center; flex-wrap: wrap; gap: 6px; border-top: 1px solid var(--border-color); padding-top: 10px; }
.editor-images { font-size: 12px; color: var(--text-muted); }
.img-label { margin-right: 6px; }
.img-link { color: #0891b2; margin-right: 10px; }
.editor-attach { font-size: 12px; color: var(--text-muted); display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.att-link { color: #0891b2; cursor: pointer; }
.att-link:hover { text-decoration: underline; }
.attach-hint { font-size: 12px; color: var(--text-muted); }

.explain-row { display: flex; gap: 10px; margin-bottom: 10px; }
.explain-tip { font-size: 12px; color: #f59e0b; margin-bottom: 10px; }
.explain-card-box {
  background: rgba(6, 182, 212, 0.05); border: 1px solid rgba(6, 182, 212, 0.25);
  border-radius: 12px; padding: 16px 18px; margin-bottom: 14px;
}
.explain-card-title { font-size: 15px; font-weight: 700; color: var(--text-primary); margin-bottom: 8px; }
.explain-card-content { font-size: 13px; line-height: 1.8; color: var(--text-primary); white-space: pre-wrap; margin-bottom: 12px; }
.history-cards { border-top: 1px solid var(--border-color); padding-top: 10px; }
.history-label { font-size: 12px; color: var(--text-muted); margin-bottom: 6px; }
.history-card-item { display: flex; align-items: center; gap: 8px; padding: 5px 4px; font-size: 13px; }
.hc-topic { flex: 1; color: var(--text-primary); cursor: pointer; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hc-topic:hover { color: #0891b2; }
.hc-time { font-size: 11px; color: var(--text-muted); }

/* v7.27 公开与社区发布：与心得页同一套控件外观 */
.switch-box { display: inline-flex; align-items: center; gap: 6px; margin: 0 4px; }
.switch-label { font-size: 13px; color: var(--text-muted); }
.viewer-shared { display: flex; flex-direction: column; gap: 6px; margin-top: 14px; }
.share-targets { display: flex; flex-direction: column; gap: 10px; align-items: flex-start; margin-bottom: 14px; }
.share-row { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.share-label { font-size: 13px; color: var(--text-muted); }
.share-tip { font-size: 12px; color: var(--text-muted); margin: 0; }
.share-done { display: flex; flex-direction: column; gap: 8px; }
.share-done-text { margin: 0; font-size: 13px; color: var(--text-primary); }
.note-shared { font-size: 12px; }
</style>
