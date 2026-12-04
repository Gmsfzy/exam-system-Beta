<template>
  <div class="insight-page">
    <div class="page-header">
      <div>
        <h1 class="page-title">{{ pageCopy.title }}</h1>
        <p class="page-subtitle">{{ pageCopy.subtitle }}</p>
      </div>
      <div class="header-actions">
        <el-button v-if="!isPaper" @click="openDraft">
          <el-icon><MagicStick /></el-icon>&nbsp;AI 帮我起稿
        </el-button>
        <el-button @click="pickMd">
          <el-icon><Upload /></el-icon>&nbsp;导入 .md
        </el-button>
        <el-button type="primary" @click="openEditor(null)">
          <el-icon><Plus /></el-icon>&nbsp;{{ pageCopy.newLabel }}
        </el-button>
        <input ref="mdInput" type="file" accept=".md,.markdown,text/markdown" hidden @change="importMd" />
      </div>
    </div>

    <div class="filter-bar">
      <el-radio-group v-if="!isPaper" v-model="filterPeriod" @change="load">
        <el-radio-button v-for="t in periodTabs" :key="t.key" :value="t.key">
          {{ t.label }}<span class="tab-num">{{ t.count }}</span>
        </el-radio-button>
      </el-radio-group>
      <el-input v-model="q" placeholder="搜标题 / 正文 / 标签" clearable style="width: 220px"
                :prefix-icon="Search" @keyup.enter="load" @clear="load" />
      <el-select v-model="filterTag" placeholder="全部标签" clearable style="width: 140px" @change="load">
        <el-option v-for="t in allTags" :key="t" :label="t" :value="t" />
      </el-select>
      <el-button @click="load">刷新</el-button>
      <span class="count-tip">共 {{ total }} 篇</span>
    </div>

    <!-- 失败态与空态分开：接口 404 / 服务没起时说「还没有心得」会把人引向错误方向 -->
    <el-empty v-if="!loading && loadError" :description="`${kindName}列表加载失败`">
      <p class="err-tip">{{ loadError }}</p>
      <el-button type="primary" @click="load">重试</el-button>
    </el-empty>

    <el-empty v-else-if="!loading && !items.length" :description="emptyText">
      <el-button type="primary" @click="openEditor(null)">{{ pageCopy.firstLabel }}</el-button>
    </el-empty>

    <div v-loading="loading" class="insight-grid">
      <div v-for="i in items" :key="i.id" class="ins-card" @click="openViewer(i)" @contextmenu.prevent="insMenu($event, i)">
        <div class="ins-head">
          <span class="ins-title">{{ i.title }}</span>
          <el-tag v-if="i.is_public" size="small" type="success" effect="plain">已公开</el-tag>
          <el-tag v-else size="small" type="info" effect="plain">私有</el-tag>
        </div>
        <div v-if="!isPaper" class="ins-period">
          <span class="per-label">{{ i.period_label }}</span>
          <span class="per-text">{{ i.period_text }}</span>
          <span v-if="i.source === 'ai_draft'" class="ai-chip">AI 起稿</span>
        </div>
        <div class="ins-sections">
          <div v-for="(label, key) in (i.section_labels || SECTION_LABELS)" :key="key" class="sec-line"
               :class="{ blank: !(i.previews || {})[key] }">
            <span class="sec-name">{{ label }}</span>
            <span class="sec-text">{{ (i.previews || {})[key] || '（未填写）' }}</span>
          </div>
        </div>
        <div class="ins-meta">
          <el-tag v-for="t in (i.tags || [])" :key="t" size="small" effect="plain">{{ t }}</el-tag>
          <span class="m-word">{{ i.word_count }} 字</span>
          <span v-if="i.share_post_id || i.share_moment_id" class="m-share" title="已发布到社区">🔗</span>
          <span v-if="i.is_public" class="m-view">👁 {{ i.views }}</span>
          <span class="m-time">{{ fmtTime(i.updated_at) }}</span>
        </div>
      </div>
    </div>

    <el-pagination v-if="total > size" v-model:current-page="page" :page-size="size" :total="total"
                   layout="prev, pager, next" class="pager" @current-change="load" />

    <!-- ══ 阅读视图：三段并列渲染，公开/分享/编辑都在这里（窗口可拖拽缩放，正文可滚动） ══ -->
    <el-dialog v-model="viewerVisible" :width="viewerSize.w + 'px'" :top="viewerSize.top + 'px'"
               :fullscreen="viewerSize.full" :close-on-click-modal="false" :show-close="false"
               draggable class="editor-dialog">
      <template #header="{ close }">
        <div class="ed-head">
          <div class="ed-head-main">
            <span class="ed-title">{{ viewer.title || kindName }}</span>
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
            <el-tag v-if="!isPaper" size="small" effect="plain">{{ viewer.period_label }}</el-tag>
            <span v-if="!isPaper" class="per-text">{{ viewer.period_text }}</span>
            <el-tag v-for="t in (viewer.tags || [])" :key="t" size="small" type="info" effect="plain">{{ t }}</el-tag>
            <span class="v-owner" v-if="viewer.owner">· {{ viewer.owner.username }}</span>
            <span class="v-time">{{ fmtTime(viewer.updated_at) }}</span>
          </div>
          <!-- 论文段多：顶部紧凑目录，点一段直达对应正文（阅读窗口可滚动/缩放） -->
          <div v-if="isPaper" class="v-toc">
            <button v-for="(label, key, i) in (viewer.section_labels || SECTION_LABELS)" :key="key"
                    type="button" class="v-toc-chip" @click="scrollToSection(key)">{{ i + 1 }}. {{ label }}</button>
          </div>
          <div v-for="(label, key) in (viewer.section_labels || SECTION_LABELS)" :key="key" :id="`vsec-${key}`" class="v-section">
            <div class="v-sec-head">
              <span class="v-sec-title">{{ label }}</span>
              <span v-if="!viewer[key]" class="v-sec-empty">这一段还没写</span>
            </div>
            <MdView :content="viewer[key] || ''" class="v-sec-body" />
          </div>
          <MaterialAttachments :items="viewer.attachments || []" class="v-attachments" />
          <div v-if="isMine && (viewer.share_post_id || viewer.share_moment_id)" class="v-shared">
            <el-link v-if="viewer.share_post_id" type="primary" :underline="false" @click="goPost(viewer.share_post_id)">
              已分享到社区帖子，查看该帖
            </el-link>
            <el-link v-if="viewer.share_moment_id" type="primary" :underline="false" @click="goMoment(viewer.share_moment_id)">
              已发布为社区动态，查看动态
            </el-link>
          </div>
        </div>
        <span v-if="!viewerSize.full" class="dlg-grip" title="拖动调节窗口大小"
              @mousedown.stop="startViewerGrip"></span>
      </div>
      <template #footer>
        <template v-if="isMine">
          <el-button type="danger" plain @click="removeInsight">删除</el-button>
          <span class="switch-box">
            <el-switch v-model="viewer.is_public" @change="togglePublic" />
            <span class="switch-label">公开给同学看</span>
          </span>
          <el-button @click="exportMd">导出 .md</el-button>
          <el-button @click="openShare">发布到社区</el-button>
          <el-button type="primary" @click="editFromViewer">编辑</el-button>
        </template>
        <el-button v-else @click="viewerVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- ══ 编辑弹窗（v7.22）：居中、可拖拽改宽高、可放大还原，尺寸记在本机 ══ -->
    <el-dialog v-model="editorVisible" :width="editorSize.w + 'px'" :top="editorSize.top + 'px'"
               :fullscreen="editorSize.full" :close-on-click-modal="false" :show-close="false"
               draggable class="editor-dialog">
      <template #header="{ close }">
        <div class="ed-head">
          <div class="ed-head-main">
            <span class="ed-title">{{ editor.id ? `编辑${kindName}` : pageCopy.newLabel }}</span>
            <span class="ed-sub">{{ isPaper ? '按论文结构逐段填写，留空的段落不会出现在导出文件里' : '按周期回看，三段各写一点就好，留空也能存' }}</span>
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
          <!-- 论文：标题常驻，七段折叠为标签页一次专写一段，标签/附件收进末尾「信息」页 -->
          <template v-if="isPaper">
            <el-form :model="editor" label-position="top" class="editor-form">
              <el-form-item label="标题">
                <el-input v-model="editor.title" placeholder="留空会命名为「学术论文」" maxlength="200" show-word-limit />
              </el-form-item>
            </el-form>
            <el-tabs v-model="activeSec" type="border-card" class="sec-tabs">
              <el-tab-pane v-for="(label, key, i) in SECTION_LABELS" :key="key" :name="key">
                <template #label>
                  <span class="sec-tab-label">
                    <span class="sec-tab-num">{{ i + 1 }}</span>{{ label }}
                    <span v-if="editor[key]" class="sec-tab-dot" title="这段已写"></span>
                  </span>
                </template>
                <p class="sec-tab-hint">{{ SECTION_HINT[key] }}</p>
                <MdField v-model="editor[key]" :min-rows="10" :max-rows="18" :maxlength="4000" />
              </el-tab-pane>
              <el-tab-pane name="__meta" label="标签 · 附件">
                <el-form :model="editor" label-position="top" class="editor-form">
                  <el-form-item label="标签">
                    <el-select v-model="editor.tags" multiple filterable allow-create default-first-option
                               placeholder="输入后回车创建，最多 8 个" style="width: 100%">
                      <el-option v-for="t in allTags" :key="t" :label="t" :value="t" />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="附件（可选）">
                    <AttachmentEditor v-model="editor.attachments" />
                  </el-form-item>
                </el-form>
              </el-tab-pane>
            </el-tabs>
          </template>

          <!-- 心得：三段量小，沿用标题+周期+标签+附件再纵向堆叠的原布局 -->
          <template v-else>
            <el-form :model="editor" label-position="top" class="editor-form">
              <el-form-item label="标题">
                <el-input v-model="editor.title" placeholder="留空会按周期自动起名" maxlength="200" show-word-limit />
              </el-form-item>
              <div class="period-grid">
                <el-form-item label="周期类型">
                  <el-select v-model="editor.period_type" style="width: 100%">
                    <el-option v-for="(label, k) in PERIOD_LABELS" :key="k" :label="label" :value="k" />
                  </el-select>
                </el-form-item>
                <el-form-item label="日期范围">
                  <el-date-picker v-model="editor.range" type="daterange" value-format="YYYY-MM-DD"
                                  start-placeholder="起始日" end-placeholder="结束日" style="width: 100%" />
                </el-form-item>
                <el-form-item label="阶段名">
                  <el-input v-model="editor.period_note" placeholder="可留空" maxlength="80" />
                </el-form-item>
              </div>
              <p class="period-hint">
                {{ PERIOD_HINT[editor.period_type] || '按日/周/月不选日期时，自动取到最近的整周期' }}
              </p>
              <el-form-item label="标签">
                <el-select v-model="editor.tags" multiple filterable allow-create default-first-option
                           placeholder="输入后回车创建，最多 8 个" style="width: 100%">
                  <el-option v-for="t in allTags" :key="t" :label="t" :value="t" />
                </el-select>
              </el-form-item>
              <el-form-item label="附件（可选）">
                <AttachmentEditor v-model="editor.attachments" />
              </el-form-item>
            </el-form>

            <div class="section-list">
              <div v-for="(label, key, i) in SECTION_LABELS" :key="key" class="sec-block">
                <div class="sec-block-head">
                  <span class="sec-step">{{ String(i + 1).padStart(2, '0') }}</span>
                  <span class="sec-block-title">{{ label }}</span>
                  <span class="sec-block-hint">{{ SECTION_HINT[key] }}</span>
                </div>
                <MdField v-model="editor[key]" :min-rows="4" :max-rows="12" :maxlength="4000" />
              </div>
            </div>
          </template>

          <p class="tip">{{ isPaper ? '七段都允许留空，但至少写一段才能保存。' : '三段都允许留空，但至少写一段才能保存。' }}</p>
          <div v-if="!isPaper && pendingDraft" class="draft-ask">
            <span class="draft-ask-text">
              本机还有一份 {{ fmtTime(new Date(pendingDraft.at).toISOString()) }} 没保存的内容（{{ pendingWords }} 字）
            </span>
            <el-button size="small" type="primary" plain @click="usePendingDraft">接着写</el-button>
            <el-button size="small" text @click="dropPendingDraft">丢掉</el-button>
          </div>
          <p v-if="draftState" class="tip draft-state">{{ draftState }}</p>
        </div>
        <span v-if="!editorSize.full" class="dlg-grip" title="拖动调节窗口大小"
              @mousedown.stop="startGrip"></span>
      </div>

      <template #footer>
        <div class="editor-footer">
          <span class="foot-words">已写 {{ editorWords }} 字<span class="foot-tip"> ·
            {{ editorSize.full ? '放大模式，点“还原”可继续拖拽缩放' : '拖动右下角可调窗口大小' }}</span></span>
          <div>
            <el-button @click="editorVisible = false">取消</el-button>
            <el-button type="primary" :loading="saving" @click="save">{{ isPaper ? '保存论文' : '保存心得' }}</el-button>
          </div>
        </div>
      </template>
    </el-dialog>

    <!-- ══ AI 起稿：只喂聚合数据，草稿回来由本人改 ══ -->
    <el-dialog v-model="draftVisible" title="AI 依据学习数据起稿" width="560px">
      <div class="draft-row">
        <span class="draft-label">回看区间</span>
        <el-select v-model="draftDays" style="width: 130px">
          <el-option :value="3" label="最近 3 天" />
          <el-option :value="7" label="最近 7 天" />
          <el-option :value="14" label="最近 14 天" />
          <el-option :value="30" label="最近 30 天" />
        </el-select>
      </div>
      <el-input v-model="draftFocus" type="textarea" :rows="2" maxlength="200" show-word-limit
                placeholder="想重点聊什么？（可选，如：这周卡在矩阵那部分）" />
      <p class="draft-hint">只把你的题量、正确率、打卡、任务与薄弱知识点等聚合数据交给 AI，题目正文与笔记原文不会外传。</p>
      <div v-if="draftTip" class="draft-tip">{{ draftTip }}</div>
      <template #footer>
        <el-button @click="draftVisible = false">取消</el-button>
        <el-button type="primary" :loading="draftLoading" @click="runDraft">生成初稿</el-button>
      </template>
    </el-dialog>

    <!-- ══ 发布到社区：帖子与微博动态二选一（发布即公开；已发过的通道置灰） ══ -->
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
        <p class="tip">发布后会同时把这篇{{ kindName }}设为公开，同学可在你的主页看到。</p>
      </template>
      <div v-else class="share-done">
        <p class="share-done-text">这篇{{ kindName }}已发布到社区：</p>
        <el-link v-if="viewer.share_post_id" type="primary" :underline="false"
                 @click="goPost(viewer.share_post_id)">查看社区帖子</el-link>
        <el-link v-if="viewer.share_moment_id" type="primary" :underline="false"
                 @click="goMoment(viewer.share_moment_id)">查看微博动态</el-link>
      </div>
      <template #footer>
        <el-button :disabled="sharing" @click="shareVisible = false">取消</el-button>
        <el-button v-if="!shareBlocked" type="primary" :loading="sharing" @click="doShare">发布</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, watch, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { openMenu } from '../utils/contextMenu'
import { Search, Plus, MagicStick, Upload } from '@element-plus/icons-vue'
import request from '../utils/request'
import { errTip } from '../utils/errs'
import { useDialogSize } from '../utils/dialogSize'
import MdView from '../components/MdView.vue'
import MdField from '../components/MdField.vue'
import AttachmentEditor from '../components/AttachmentEditor.vue'
import MaterialAttachments from '../components/MaterialAttachments.vue'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()

// 同一组件承载两种成果：路由 meta 决定 kind，/learning/papers 即论文页
const kind = computed(() => (route.meta.insightKind === 'paper' ? 'paper' : 'insight'))
const isPaper = computed(() => kind.value === 'paper')
const kindName = computed(() => (isPaper.value ? '学术论文' : '学习心得'))
const pageCopy = computed(() => (isPaper.value
  ? {
      title: '学术论文',
      subtitle: '按摘要、关键词、引言、方法、结果、结论、参考文献七段组织——同一套 Markdown、附件与发布能力',
      newLabel: '写论文',
      firstLabel: '写第一篇论文',
    }
  : {
      title: '学习心得',
      subtitle: '回望一段周期，把感悟与收获、心得与总结、反思创造写下来——笔记记的是知识，心得留的是方法',
      newLabel: '写心得',
      firstLabel: '写第一篇心得',
    }))

const INSIGHT_SECTION_LABELS = { gains: '学习感悟与收获', summary: '我的心得与总结', reflection: '反思创造' }
const PAPER_SECTION_LABELS = {
  abstract: '摘要', keywords: '关键词', intro: '引言', method: '研究方法',
  result: '结果与分析', conclusion: '讨论与结论', references: '参考文献',
}
// 段名与周期名以后端为单一来源，本地这份只做兜底（首帧不至于空标题）
const SECTION_LABELS = ref(isPaper.value ? { ...PAPER_SECTION_LABELS } : { ...INSIGHT_SECTION_LABELS })
const PERIOD_LABELS = ref({ day: '按日', week: '按周', month: '按月', stage: '阶段', custom: '自定义' })
const INSIGHT_HINT = {
  gains: '这段周期真实学到了什么？尽量落到具体的一件事、一个方法上',
  summary: '把这段周期概括成能回看的结论：做到了什么、还欠什么',
  reflection: '下一步可执行的动作与创造：拆题、编口诀、给同学讲、自己出题……',
}
const PAPER_HINT = {
  abstract: '用 3-5 句话说明研究问题、方法与主要结论',
  keywords: '3-6 个关键词，用顿号或逗号分隔',
  intro: '研究背景、问题意义与已有研究的不足',
  method: '研究对象、数据来源、方法与具体步骤',
  result: '实测数据、对比结果与关键发现',
  conclusion: '结论、局限与后续可继续做的事',
  references: '按「作者. 题名. 来源. 年份」逐条列出',
}
const SECTION_HINT = computed(() => (isPaper.value ? PAPER_HINT : INSIGHT_HINT))
const PERIOD_HINT = {
  day: '按日：不选日期就是今天',
  week: '按周：不选日期就是最近 7 天（含今天）',
  month: '按月：不选日期就是最近 30 天（含今天）',
  stage: '阶段：请填写起止日期，或给这一段起个名字',
  custom: '自定义：请填写起止日期，或写明这一段是什么',
}

const loading = ref(false)
const loadError = ref('')
const items = ref([])
const total = ref(0)
const page = ref(1)
const size = ref(12)
const q = ref('')
const filterPeriod = ref('all')
const filterTag = ref('')
const allTags = ref([])
const tabs = ref({})

const periodTabs = computed(() => {
  const rows = [{ key: 'all', label: '全部', count: tabs.value.all || 0 }]
  if (isPaper.value) return rows
  for (const [k, label] of Object.entries(PERIOD_LABELS.value)) {
    rows.push({ key: k, label, count: tabs.value[k] || 0 })
  }
  return rows.filter(r => r.key === 'all' || r.count)
})
const emptyText = computed(() => (filterPeriod.value === 'all' && !q.value
  ? `还没有${kindName.value}：${isPaper.value ? '按论文结构写下第一篇吧' : '写完一段时间的学习，回来复盘三段吧'}`
  : `这个筛选下暂无${kindName.value}`))

function fmtTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso
    : `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

// v7.54 全域检索：本页只新增一个入口 `?q=`。setup 阶段先把它灌进搜索框，
// onMounted 里的 load() 才能按同一个词拉列表（反过来先拉后灌会闪回全部）
function applyQuery() {
  const v = String(route.query.q || '').trim()
  if (v && v !== q.value) q.value = v
}
applyQuery()

async function load() {
  // 地址栏要跟搜索框对上：用户清了词又 F5，不该把已经清掉的筛选恢复回来
  const want = q.value.trim()
  if (want !== String(route.query.q || '')) {
    router.replace({ query: { ...route.query, q: want || undefined } })
  }
  loading.value = true
  try {
    const params = { page: page.value, size: size.value, kind: kind.value }
    if (!isPaper.value && filterPeriod.value !== 'all') params.period = filterPeriod.value
    if (filterTag.value) params.tag = filterTag.value
    if (q.value.trim()) params.q = q.value.trim()
    const res = await request.get('/api/learning/insights', { params })
    const d = res.data
    items.value = d.items || []
    total.value = d.total || 0
    tabs.value = d.tabs || {}
    if (d.section_labels) SECTION_LABELS.value = d.section_labels
    if (d.period_labels) PERIOD_LABELS.value = d.period_labels
    const seen = new Set()
    for (const it of items.value) for (const t of (it.tags || [])) seen.add(t)
    allTags.value = [...seen].sort()
    loadError.value = ''
  } catch (e) {
    // 拦截器已经弹了红色胶囊，这里只负责把页面从「假装没数据」改成「明说挂了」
    items.value = []
    total.value = 0
    loadError.value = errTip(e)
  }
  loading.value = false
}
onMounted(load)

// 同组件在两个路由间复用：切到论文页时重置筛选与段名，再按新 kind 拉一次
watch(kind, (k) => {
  SECTION_LABELS.value = k === 'paper' ? { ...PAPER_SECTION_LABELS } : { ...INSIGHT_SECTION_LABELS }
  filterPeriod.value = 'all'
  filterTag.value = ''
  q.value = ''
  page.value = 1
  load()
})

// ── 阅读 ──
const viewerVisible = ref(false)
const viewerLoading = ref(false)
const viewer = ref({})
const isMine = computed(() => !viewer.value.owner || viewer.value.owner.id === auth.user?.id)

// v7.61 六大模块右键菜单：心得卡片。导出/公私/发布/删除均作用于 viewer，先 openViewer 拉回详情再执行（同笔记页 withNote 模式）
async function withInsight(row, fn) {
  await openViewer(row)
  fn()
}

function insMenu(e, i) {
  openMenu(e, [
    { label: '查看全文', icon: 'View', onClick: () => openViewer(i) },
    { label: '编辑', icon: 'EditPen', divided: true, onClick: () => withInsight(i, editFromViewer) },
    { label: '导出 Markdown', icon: 'Download', onClick: () => withInsight(i, exportMd) },
    { label: i.is_public ? '设为私有' : '公开', icon: 'Share', onClick: () => withInsight(i, () => togglePublic(!i.is_public)) },
    { label: '发布到社区', icon: 'ChatLineSquare', onClick: () => withInsight(i, openShare) },
    { label: '删除', icon: 'Delete', danger: true, divided: true, onClick: () => withInsight(i, removeInsight) },
  ])
}

async function openViewer(row) {
  viewer.value = { ...row }
  viewerVisible.value = true
  viewerLoading.value = true
  try {
    // 列表只有 60 字预览，全文要拉详情（顺带把 owner/plan/kp 取回来）
    const res = await request.get(`/api/learning/insights/${row.id}`)
    viewer.value = res.data
  } catch (e) { /* 拦截器已提示 */ }
  viewerLoading.value = false
}

function editFromViewer() {
  const i = { ...viewer.value }
  viewerVisible.value = false
  openEditor(i)
}

// 阅读窗口顶部目录：按段 id 定位到正文（viewer-body 为滚动容器）
function scrollToSection(key) {
  const el = document.getElementById(`vsec-${key}`)
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function goPost(pid) {
  router.push(`/community/${pid}`)
}

function goMoment(mid) {
  router.push(`/community/moments/${mid}`)
}

async function togglePublic(on) {
  try {
    const res = await request.put(`/api/learning/insights/${viewer.value.id}/public`,
      { is_public: !!on })
    ElMessage.success(on ? '已公开，同学可在你的主页看到' : '已设为私有')
    viewer.value.views = res.data.views ?? viewer.value.views
    await load()
  } catch (e) {
    viewer.value.is_public = !on        // 失败回弹，别让开关显示成没生效的样子
  }
}

// ── 发布到社区：帖子 / 动态二选一，发布即公开；已发过的通道置灰 ──
const shareVisible = ref(false)
const sharing = ref(false)
const shareTarget = ref('post')
const shareAnonymous = ref(true)
const canSharePost = computed(() => !viewer.value.share_post_id)
const canShareMoment = computed(() => !viewer.value.share_moment_id)
const shareBlocked = computed(() => !canSharePost.value && !canShareMoment.value)

function openShare() {
  // 默认落在还没发过的通道；两条都发过则直接展示回链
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
    const res = await request.post(`/api/learning/insights/${viewer.value.id}/share`,
      { target: shareTarget.value, anonymous: shareAnonymous.value })
    if (res.data.existed) {
      ElMessage.success('这篇内容已经发布过了')
    } else {
      ElMessage.success(shareTarget.value === 'moment' ? '已发布为社区动态' : '已分享到社区中心')
    }
    if (res.data.post_id) viewer.value.share_post_id = res.data.post_id
    if (res.data.moment_id) viewer.value.share_moment_id = res.data.moment_id
    viewer.value.is_public = true       // 发布即公开
    shareVisible.value = false
    await load()
  } catch (e) { /* 拦截器已提示 */ }
  sharing.value = false
}

// ── Markdown 导出 / 导入 ──
async function exportMd() {
  try {
    const res = await request.get(`/api/learning/insights/${viewer.value.id}/export.md`,
      { responseType: 'blob' })
    const url = URL.createObjectURL(res.data)
    const a = document.createElement('a')
    a.href = url
    a.download = `${(viewer.value.title || kindName.value).replace(/[\\/:*?"<>|]/g, '_')}.md`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    ElMessage.success('已导出 Markdown 文件')
  } catch (e) { /* 拦截器已提示 */ }
}

const mdInput = ref(null)

function pickMd() {
  mdInput.value?.click()
}

async function importMd(e) {
  const file = e.target.files?.[0]
  e.target.value = ''                 // 允许连续导入同一个文件
  if (!file) return
  if (file.size > 1024 * 1024) {
    ElMessage.warning('Markdown 文件请控制在 1MB 以内')
    return
  }
  try {
    const content = await file.text()
    const res = await request.post('/api/learning/insights/import', { content, kind: kind.value })
    ElMessage.success(res.data.message || '已导入')
    page.value = 1
    await load()
  } catch (err) { /* 拦截器已提示 */ }
}

async function removeInsight() {
  try {
    await ElMessageBox.confirm(`确定删除这篇${kindName.value}？已发布到社区的内容不会跟着删除，需要的话请到社区里删。`, '确认')
  } catch (e) { return }
  await request.delete(`/api/learning/insights/${viewer.value.id}`)
  clearDraft(viewer.value.id)      // 顺手清掉这篇的本地暂存，免得留下没有主人的键
  ElMessage.success('已删除')
  viewerVisible.value = false
  await load()
}

// ── 编辑 ──
const editorVisible = ref(false)
const saving = ref(false)
const editor = reactive({
  id: null, title: '', period_type: 'week', range: null, period_note: '',
  tags: [], source: 'manual', attachments: [],
  gains: '', summary: '', reflection: '',
  abstract: '', keywords: '', intro: '', method: '', result: '', conclusion: '', references: '',
})
// 论文编辑器当前展开的段标签（七段折叠为 Tab，一次只编一段）
const activeSec = ref('abstract')

// 底部实时字数：当前形态所有段落合并计数（不计空白），让「写了多少」不用自己数
const editorWords = computed(() =>
  Object.keys(SECTION_LABELS.value)
    .map(k => editor[k] || '').join('').replace(/\s/g, '').length)

// 弹窗尺寸偏好：居中弹窗 + 右下角拖拽改宽高 + 放大/还原，记在本机
const {
  size: editorSize, bodyStyle: editorBodyStyle,
  startGrip, toggleFull: toggleEditorFull, reset: resetEditorSize,
} = useDialogSize('insight_editor_size', { w: 900, h: 600 })

// 阅读视图同一套尺寸能力：只读时也希望能拖大窗口、通读三段长文
const {
  size: viewerSize, bodyStyle: viewerBodyStyle,
  startGrip: startViewerGrip, toggleFull: toggleViewerFull, reset: resetViewerSize,
} = useDialogSize('insight_viewer_size', { w: 900, h: 640 })

// ── 本机暂存（v7.20）──
// AI 起的稿子当时没点保存就找不回来了：服务端只在校验通过后才写 study_insight，
// ai_usage_log 又只有 action/status/cost_ms 不存正文。用 localStorage 兜住没提交的内容，
// 代价只是一句「回来接着写」。刻意不加后端 status='draft'：study_insight 没有状态列，
// 多一个草稿态，列表/广场/统计每处都要多挡一个条件，等真有跨设备续写需求再说。
const DRAFT_PREFIX = 'insight_draft:'
const draftState = ref('')
const pendingDraft = ref(null)   // 还没决定「接着写还是丢掉」的本机暂存，挂着时先不写，免得把那份盖掉
let draftTimer = null

function draftKeyFor(id) {
  return `${DRAFT_PREFIX}${auth.user?.id || 0}:${id || 'new'}`
}

function draftPayload() {
  return {
    title: editor.title, period_type: editor.period_type, range: editor.range,
    period_note: editor.period_note, tags: editor.tags, gains: editor.gains,
    summary: editor.summary, reflection: editor.reflection, source: editor.source,
    at: Date.now(),
  }
}

function hasWords(d) {
  return !!d && !!(String(d.gains || '') + String(d.summary || '') + String(d.reflection || '')).trim()
}

// 打开编辑器时那三段的快照：用来分辨「用户真的改过」与「只是把已存内容灌进来」。
// 少了这道判断，每点开一篇已存心得都会被 writeDraft 存一份跟库里一模一样的「暂存」，
// 下次再打开就弹横幅骗人说有份没保存的内容。
let editorBaseline = ''
function wordsSnapshot() {
  return Object.keys(SECTION_LABELS.value).map(k => editor[k] || '').join('\u0001')
}

function readDraft(id) {
  try {
    const raw = localStorage.getItem(draftKeyFor(id))
    return raw ? JSON.parse(raw) : null
  } catch (e) { return null }      // 坏 JSON 当成没有，不能因此挡住编辑器
}

function clearDraft(id) {
  try { localStorage.removeItem(draftKeyFor(id ?? editor.id)) } catch (e) { /* 清不掉也无害 */ }
}

function writeDraft() {
  if (isPaper.value) return        // 论文段落多，暂存只服务于心得＋AI 初稿这条线
  if (pendingDraft.value) return
  const p = draftPayload()
  if (!hasWords(p)) { clearDraft(); draftState.value = ''; return }
  // 内容还是打开时那份（没动过），本机键里不该留「暂存」，存了反倒误导下一次打开的人
  if (wordsSnapshot() === editorBaseline) { clearDraft(); draftState.value = ''; return }
  try {
    localStorage.setItem(draftKeyFor(editor.id), JSON.stringify(p))
    draftState.value = `未保存的内容已留在本机 · ${fmtTime(new Date(p.at).toISOString())}`
  } catch (e) {
    // 隐私模式或超额写不进去，是本机的临时便利，不该打断用户打字
    draftState.value = ''
  }
}

watch(editor, () => {
  if (!editorVisible.value) return
  clearTimeout(draftTimer)
  draftTimer = setTimeout(writeDraft, 600)
}, { deep: true })

function applyDraft(d) {
  editor.title = d.title || ''
  editor.period_type = d.period_type || 'week'
  editor.range = Array.isArray(d.range) ? d.range : null
  editor.period_note = d.period_note || ''
  editor.tags = Array.isArray(d.tags) ? [...d.tags] : []
  editor.gains = d.gains || ''
  editor.summary = d.summary || ''
  editor.reflection = d.reflection || ''
  editor.source = d.source || 'manual'
}

// 恢复不静默做：暂存盖到刚点开的已保存内容上，等于替用户做了一个他没看见的决定。
// 所以只在编辑器里挂一条横幅，本人亲手点「接着写」才倒灌，不点就一直留着。
function showPendingDraft(id) {
  const d = readDraft(id)
  pendingDraft.value = hasWords(d) ? { ...d, _for: id } : null
}

const pendingWords = computed(() => {
  const d = pendingDraft.value
  if (!d) return 0
  return String(d.gains || '').length + String(d.summary || '').length + String(d.reflection || '').length
})

function usePendingDraft() {
  const d = pendingDraft.value
  if (!d) return
  applyDraft(d)
  pendingDraft.value = null
  draftState.value = '已恢复本机暂存，改成自己的话再保存'
  writeDraft()
}

function dropPendingDraft() {
  const d = pendingDraft.value
  if (!d) return
  clearDraft(d._for)
  pendingDraft.value = null
  draftState.value = ''
}

function openEditor(i, opts = {}) {
  editor.id = i ? i.id : null
  editor.source = i ? (i.source || 'manual') : 'manual'
  editor.title = i ? (i.title || '') : ''
  editor.period_type = i ? (i.period_type || 'week') : 'week'
  editor.range = i && i.period_start && i.period_end
    ? [i.period_start.slice(0, 10), i.period_end.slice(0, 10)] : null
  editor.period_note = i ? (i.period_note || '') : ''
  editor.tags = i ? [...(i.tags || [])] : []
  editor.attachments = i ? [...(i.attachments || [])] : []
  // 先清空两种形态的全部段落，避免从论文页切回心得页时残留上一份内容
  const allKeys = new Set([...Object.keys(INSIGHT_SECTION_LABELS), ...Object.keys(PAPER_SECTION_LABELS)])
  for (const key of allKeys) editor[key] = i ? (i[key] || '') : ''
  editorBaseline = wordsSnapshot()
  if (isPaper.value) activeSec.value = Object.keys(SECTION_LABELS.value)[0] || 'abstract'
  draftState.value = ''
  clearTimeout(draftTimer)
  editorVisible.value = true
  // 论文段多且不走本机暂存；AI 起稿也会马上灌内容，横幅这时只会自相矛盾
  if (isPaper.value || opts.skipDraft) { pendingDraft.value = null; return }
  showPendingDraft(editor.id)
}

async function save() {
  const keys = Object.keys(SECTION_LABELS.value)
  if (!keys.some(k => String(editor[k] || '').trim())) {
    ElMessage.warning(isPaper.value ? '七段里至少要填写一段' : '三段里至少要填写一段')
    return
  }
  saving.value = true
  const payload = {
    kind: kind.value,
    title: editor.title.trim(), period_type: editor.period_type,
    period_start: editor.range?.[0] || null, period_end: editor.range?.[1] || null,
    period_note: editor.period_note.trim() || null, tags: editor.tags,
    attachments: editor.attachments || [],
  }
  for (const key of keys) payload[key] = editor[key] || ''
  try {
    if (editor.id) {
      await request.put(`/api/learning/insights/${editor.id}`, payload)
    } else {
      payload.source = editor.source
      await request.post('/api/learning/insights', payload)
    }
    // 保存成功才清暂存：失败时用户写的字比什么都金贵
    clearDraft(editor.id)
    draftState.value = ''
    ElMessage.success(isPaper.value ? '论文已保存' : '心得已保存')
    editorVisible.value = false
    await load()
  } catch (e) { /* 拦截器已提示 */ }
  saving.value = false
}

// ── AI 起稿 ──
const draftVisible = ref(false)
const draftLoading = ref(false)
const draftTip = ref('')
const draftDays = ref(7)
const draftFocus = ref('')

function openDraft() {
  draftTip.value = ''
  draftVisible.value = true
}

async function runDraft() {
  // 新初稿会盖掉本机那份没保存的暂存，覆盖用户已经写下的字不能是静默的。
  // 先问再调 AI：等初稿跑完几十秒再问，一取消就白烧一次额度；生成失败时旧暂存也原样留着。
  const old = readDraft(null)
  if (hasWords(old)) {
    try {
      await ElMessageBox.confirm(
        `本机还有一份 ${fmtTime(new Date(old.at).toISOString())} 没保存的内容，生成新初稿会把它覆盖掉。`,
        '确认', { confirmButtonText: '继续生成', cancelButtonText: '取消', type: 'warning' })
    } catch (e) { return }
  }
  draftLoading.value = true
  draftTip.value = ''
  try {
    // 后端 AI 读超时 180s，浏览器侧放宽到 200s，避免前端先 ERR_ABORTED
    const res = await request.post('/api/learning/insights/ai-draft',
      { days: draftDays.value, focus: draftFocus.value.trim() || null }, { timeout: 200000 })
    const d = res.data.draft || {}
    draftVisible.value = false
    openEditor(null, { skipDraft: true })
    editor.title = d.title || ''
    editor.gains = d.gains || ''
    editor.summary = d.summary || ''
    editor.reflection = d.reflection || ''
    editor.source = 'ai_draft'
    ElMessage.success(res.data.degraded
      ? 'AI 暂不可用，已按你的学习数据列出待填写框架'
      : '初稿已填进编辑器，改成自己的话再保存')
  } catch (e) {
    draftTip.value = '生成失败，可稍后重试或直接自己写'
  }
  draftLoading.value = false
}
</script>

<style scoped>
.insight-page { padding: 20px; max-width: 1120px; }
.page-header { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 16px; }
.page-title { font-size: 26px; font-weight: 700; margin: 0 0 6px; color: var(--text-primary); }
.page-subtitle { font-size: 13px; color: var(--text-muted); margin: 0; }
.header-actions { display: flex; gap: 10px; flex-shrink: 0; }

.filter-bar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-bottom: 16px; }
.tab-num { margin-left: 4px; font-size: 11px; opacity: 0.7; }
.count-tip { font-size: 13px; color: var(--text-muted); margin-left: auto; }
.err-tip { color: var(--el-text-color-regular, #606266); font-size: 13px; margin: 0 0 10px; }

.insight-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 14px; min-height: 60px; }
.ins-card {
  background: var(--bg-card); border: 1px solid var(--border-color); border-radius: 12px;
  padding: 15px 17px; cursor: pointer; transition: border-color 0.2s, transform 0.2s;
  display: flex; flex-direction: column; gap: 9px;
}
.ins-card:hover { border-color: #8b5cf6; transform: translateY(-2px); }
.ins-head { display: flex; align-items: center; gap: 8px; }
.ins-title { flex: 1; font-size: 15px; font-weight: 600; color: var(--text-primary);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ins-period { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--text-muted); flex-wrap: wrap; }
.per-label { background: rgba(139, 92, 246, 0.1); color: #7c3aed; border-radius: 4px; padding: 1px 6px; }
.per-text { color: var(--text-muted); }
.ai-chip { font-size: 11px; color: #0891b2; }
.ins-sections { display: flex; flex-direction: column; gap: 5px; }
.sec-line { display: flex; gap: 8px; font-size: 12px; line-height: 1.6; }
.sec-line.blank .sec-text { color: var(--text-muted); opacity: 0.6; }
.sec-name { flex-shrink: 0; width: 88px; color: #7c3aed; }
.sec-text { flex: 1; color: var(--text-primary); overflow: hidden; text-overflow: ellipsis;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
.ins-meta { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; font-size: 11px; color: var(--text-muted); }
.m-time { margin-left: auto; }
.pager { margin-top: 18px; justify-content: center; }

.viewer-shell { position: relative; }
.viewer-body { display: flex; flex-direction: column; gap: 12px; }
/* 阅读区滚动条：加宽并常显配色，三段长文浏览时更容易发现可滚动 */
.viewer-scroll::-webkit-scrollbar { width: 10px; }
.viewer-scroll::-webkit-scrollbar-track { background: transparent; }
.viewer-scroll::-webkit-scrollbar-thumb {
  background: rgba(139, 92, 246, 0.35); border-radius: 6px; border: 2px solid transparent;
  background-clip: padding-box;
}
.viewer-scroll::-webkit-scrollbar-thumb:hover { background: rgba(139, 92, 246, 0.6); background-clip: padding-box; }
.viewer-scroll { scrollbar-width: thin; scrollbar-color: rgba(139, 92, 246, 0.45) transparent; }
.viewer-meta { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: 12px; color: var(--text-muted); }
.v-time { margin-left: auto; }
.v-section { border: 1px solid var(--border-color); border-radius: 10px; padding: 12px 14px; }
.v-sec-head { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.v-sec-title { font-size: 13px; font-weight: 700; color: #7c3aed; }
.v-sec-empty { font-size: 11px; color: var(--text-muted); }
.v-sec-body { font-size: 14px; color: var(--text-primary); }
.v-shared { border-top: 1px solid var(--border-color); padding-top: 8px; font-size: 12px; }
.switch-box { display: inline-flex; align-items: center; gap: 8px; margin-right: 10px; }
.switch-label { font-size: 12px; color: var(--text-muted); }

/* ── 编辑弹窗（v7.22 居中可缩放，通用皮肤见 style.css .editor-dialog）── */
.foot-tip { color: var(--text-muted); }
.period-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 0 12px;
}
.period-hint { font-size: 12px; color: var(--text-muted); margin: -8px 0 8px; line-height: 1.6; }
.section-list { display: flex; flex-direction: column; gap: 14px; }
.sec-block {
  border: 1px solid var(--border-color); border-radius: 10px; padding: 12px 14px;
  background: var(--bg-card); transition: border-color .2s, box-shadow .2s;
}
.sec-block:focus-within {
  border-color: rgba(139, 92, 246, .5);
  box-shadow: 0 0 0 3px rgba(139, 92, 246, .1);
}
.sec-block-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.sec-step {
  width: 20px; height: 20px; border-radius: 6px; flex-shrink: 0;
  background: rgba(139, 92, 246, .12); color: #7c3aed;
  font-size: 11px; font-weight: 700; display: flex;
  align-items: center; justify-content: center;
}
.sec-block-title { font-size: 13px; font-weight: 700; color: #7c3aed; flex-shrink: 0; }
.sec-block-hint { font-size: 11px; color: var(--text-muted); line-height: 1.5; }
/* ── 论文编辑：七段折叠为标签页，一次专注写一段，绿点标记已填段 ── */
.sec-tabs { margin-top: 2px; }
.sec-tabs :deep(.el-tabs__content) { padding: 12px 14px; }
.sec-tabs :deep(.el-tabs__header) { margin-bottom: 0; }
.sec-tab-hint { font-size: 12px; color: var(--text-muted); margin: 0 0 10px; line-height: 1.5; }
.sec-tab-label { display: inline-flex; align-items: center; gap: 6px; }
.sec-tab-num {
  width: 18px; height: 18px; border-radius: 5px; flex-shrink: 0; font-size: 11px; font-weight: 700;
  background: rgba(139, 92, 246, .12); color: #7c3aed;
  display: inline-flex; align-items: center; justify-content: center;
}
.sec-tab-dot { width: 6px; height: 6px; border-radius: 50%; background: #10b981; flex-shrink: 0; }
/* ── 论文阅读：顶部紧凑目录，点击定位各段 ── */
.v-toc { display: flex; flex-wrap: wrap; gap: 6px; padding-bottom: 8px; border-bottom: 1px dashed var(--border-color); }
.v-toc-chip {
  border: 1px solid var(--border-color); background: var(--bg-card); color: #7c3aed;
  border-radius: 999px; padding: 3px 10px; font-size: 12px; cursor: pointer;
  transition: border-color .2s, background .2s;
}
.v-toc-chip:hover { border-color: #8b5cf6; background: rgba(139, 92, 246, .08); }
.tip { font-size: 12px; color: var(--text-muted); margin: 0; }
.editor-footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.foot-words { font-size: 12px; color: var(--text-muted); }

.draft-row { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.draft-label { font-size: 13px; color: var(--text-primary); }
.draft-hint { font-size: 12px; color: var(--text-muted); margin: 10px 0 0; }
.draft-tip { font-size: 12px; color: #f59e0b; margin-top: 8px; }
.draft-state { color: #0891b2; }
.draft-ask {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  background: rgba(8, 145, 178, 0.08); border: 1px solid rgba(8, 145, 178, 0.3);
  border-radius: 8px; padding: 8px 10px;
}
.draft-ask-text { font-size: 12px; color: #0e7490; flex: 1; min-width: 180px; }

.share-targets { display: flex; flex-direction: column; gap: 10px; align-items: flex-start; margin-bottom: 14px; }
.share-row { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.share-label { font-size: 13px; color: var(--text-muted); }
.share-done { display: flex; flex-direction: column; gap: 8px; }
.share-done-text { margin: 0; font-size: 13px; color: var(--text-primary); }
</style>
