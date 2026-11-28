<template>
  <div class="gov-page">
    <div class="page-head">
      <h2>🛡️ AI 用量治理</h2>
      <div class="head-right">
        <el-select v-model="days" style="width: 120px" @change="loadSummary">
          <el-option :value="7" label="近 7 天" /><el-option :value="14" label="近 14 天" /><el-option :value="30" label="近 30 天" />
        </el-select>
      </div>
    </div>

    <el-row :gutter="12" class="stat-row">
      <el-col :span="6"><div class="stat-card"><div class="num">{{ summary.total_calls ?? '-' }}</div><div class="lbl">总调用次数</div></div></el-col>
      <el-col :span="6"><div class="stat-card ok"><div class="num">{{ sumStatus('success') }}</div><div class="lbl">成功</div></div></el-col>
      <el-col :span="6"><div class="stat-card warn"><div class="num">{{ sumStatus('degraded') }}</div><div class="lbl">降级（AI 不可用）</div></div></el-col>
      <el-col :span="6"><div class="stat-card bad"><div class="num">{{ sumStatus('fail') }}</div><div class="lbl">失败</div></div></el-col>
    </el-row>

    <div class="gov-grid">
      <div class="panel">
        <h3>每日用量</h3>
        <el-table :data="summary.per_day || []" size="small" max-height="300">
          <el-table-column prop="day" label="日期" width="110" />
          <el-table-column prop="total" label="调用" width="70" />
          <el-table-column label="成/降/败" width="110">
            <template #default="{ row }">
              <span class="c-ok">{{ row.success }}</span> / <span class="c-warn">{{ row.degraded }}</span> / <span class="c-bad">{{ row.fail }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="avg_cost_ms" label="均耗时(ms)" align="right" />
        </el-table>
      </div>
      <div class="panel">
        <h3>额度占用 TOP（默认学生 30 次/天，教师不限量）</h3>
        <el-table :data="summary.top_users || []" size="small" max-height="300">
          <el-table-column prop="username" label="用户" min-width="100" />
          <el-table-column prop="calls" label="期内调用" width="90" />
          <el-table-column label="当前上限" width="150" align="center">
            <template #default="{ row }">
              <el-input-number v-model="row._limit" size="small" :min="0" :max="1000" controls-position="right" style="width: 100px" />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="80" align="center">
            <template #default="{ row }">
              <el-button size="small" text type="primary" @click="saveQuota(row)">保存</el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>

    <div class="panel">
      <h3>调用日志明细</h3>
      <div class="log-filters">
        <el-input v-model="logAction" placeholder="按动作筛选，如 chat / material" clearable style="width: 220px" @keyup.enter="loadLogs(1)" @clear="loadLogs(1)" />
        <el-button size="small" @click="loadLogs(1)">查询</el-button>
      </div>
      <el-table :data="logs" size="small">
        <el-table-column prop="created_at" label="时间" width="160" :formatter="row => (row.created_at || '').replace('T', ' ').slice(0, 19)" />
        <el-table-column prop="user" label="用户" width="120" />
        <el-table-column prop="action" label="动作" min-width="130" />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="STATUS_TAG[row.status] || 'info'" effect="plain">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="cost_ms" label="耗时(ms)" width="90" align="right" />
      </el-table>
      <el-pagination class="pager" layout="prev, pager, next, total" :total="logTotal"
                     :page-size="logSize" :current-page="logPage" @current-change="loadLogs" />
    </div>

    <!-- v7.44 公开资料举报处理：原学习广场的教师入口迁入本页（提交入口在资料库「公开资料」栏）-->
    <div class="panel">
      <h3>公开资料举报处理
        <el-radio-group v-model="rpStatus" size="small" style="margin-left: 12px" @change="loadReports">
          <el-radio-button value="pending">待处理</el-radio-button>
          <el-radio-button value="removed">已下架</el-radio-button>
          <el-radio-button value="rejected">已驳回</el-radio-button>
        </el-radio-group>
        <el-button size="small" text type="primary" @click="loadReports">刷新</el-button>
      </h3>
      <el-empty v-if="!rpLoading && !reports.length" :description="rpEmptyText" />
      <div v-loading="rpLoading" class="rp-list">
        <div v-for="r in reports" :key="r.id" class="rp-item">
          <div class="rp-title">{{ r.material_title || '（资料已不存在）' }}
            <el-tag size="small" type="danger" effect="plain">被 {{ r.reporter }} 举报</el-tag>
            <el-tag size="small" :type="RP_TAG[r.status] || 'info'" effect="plain">{{ RP_LABEL[r.status] || r.status }}</el-tag>
          </div>
          <div class="rp-sub">原因：{{ r.reason || '未填写' }} · 作者 {{ r.author || '-' }} · {{ (r.created_at || '').slice(0, 16) }}</div>
          <div v-if="r.note" class="rp-sub">处理说明：{{ r.note }}</div>
          <div class="rp-ops">
            <el-button size="small" @click="openMaterial(r)">查看资料</el-button>
            <template v-if="r.status === 'pending'">
              <el-button size="small" type="danger" @click="handleReport(r, 'remove')">下架</el-button>
              <el-button size="small" @click="handleReport(r, 'reject')">驳回举报</el-button>
            </template>
          </div>
        </div>
      </div>
    </div>

    <!-- v7.45 运营参数：代码常量降级为默认值，库里这行才是生效值。页面必须同时给出
         「生效值 + 来源」，否则就是新造一类静默失效（改了库但没人读）--> 
    <div class="panel">
      <h3>运营参数
        <el-tag size="small" :type="cfgDbCount ? 'success' : 'info'" effect="plain" style="margin-left: 8px">
          {{ cfgDbCount }} / {{ configs.length }} 项用库值
        </el-tag>
        <el-tag v-if="cfgBrokenCount" size="small" type="danger" effect="plain" style="margin-left: 6px">
          {{ cfgBrokenCount }} 项库值无效
        </el-tag>
        <el-button size="small" text type="primary" style="margin-left: 8px" @click="loadConfigs">刷新</el-button>
      </h3>
      <div class="cfg-tip">默认值取自代码常量（改代码即改默认）；这里改过的以库值为准、重启不丢，「撤销」则回到代码默认。</div>
      <el-table :data="configs" size="small" v-loading="cfgLoading" max-height="460">
        <el-table-column prop="group" label="分组" width="104" />
        <el-table-column label="参数" min-width="200">
          <template #default="{ row }">
            <div class="cfg-name">{{ row.label }}</div>
            <div class="cfg-sub">{{ row.key }}<span v-if="row.note"> · {{ row.note }}</span></div>
          </template>
        </el-table-column>
        <el-table-column label="生效值（可改）" width="190">
          <template #default="{ row }">
            <el-input-number v-if="row.type === 'int' || row.type === 'float'" v-model="row._num" size="small"
                             :precision="row.type === 'float' ? 4 : 0" :step="row.type === 'float' ? 0.1 : 1"
                             controls-position="right" style="width: 158px" />
            <el-switch v-else-if="row.type === 'bool'" v-model="row._bool" />
            <el-input v-else v-model="row._text" size="small" :type="row.type === 'json' ? 'textarea' : 'text'"
                      :autosize="{ minRows: 1, maxRows: 3 }" placeholder="JSON 数组/对象或文本" />
          </template>
        </el-table-column>
        <el-table-column label="来源" width="104">
          <template #default="{ row }">
            <el-tooltip v-if="row.source === 'broken'" placement="top"
                        :content="`库值 ${row.override} 无法按 ${row.type} 解析，当前仍用代码默认`">
              <el-tag size="small" type="danger" effect="plain">库值无效</el-tag>
            </el-tooltip>
            <el-tag v-else size="small" :type="row.source === 'db' ? 'success' : 'info'" effect="plain">
              {{ row.source === 'db' ? '库值' : '代码默认' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="代码默认" min-width="110">
          <template #default="{ row }"><span class="cfg-sub">{{ row.default_text }}</span></template>
        </el-table-column>
        <el-table-column label="改动" width="130">
          <template #default="{ row }">
            <span v-if="row.updated_by" class="cfg-sub">{{ row.updated_by }}<br />{{ (row.updated_at || '').slice(0, 16).replace('T', ' ') }}</span>
            <span v-else class="cfg-sub">-</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="120" align="center">
          <template #default="{ row }">
            <el-button size="small" text type="primary" @click="saveConfig(row)">保存</el-button>
            <el-button v-if="row.source !== 'default'" size="small" text @click="unsetConfig(row)">撤销</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="rpViewVisible" :title="rpViewMat?.title" width="760px" top="6vh">
      <el-scrollbar max-height="60vh">
        <MdView :content="rpViewMat?.content || ''" />
      </el-scrollbar>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '../utils/request'
import MdView from '../components/MdView.vue'

const days = ref(14)
const summary = reactive({ per_day: [], top_users: [], total_calls: 0 })
const logs = ref([])
const logPage = ref(1)
const logSize = 20
const logTotal = ref(0)
const logAction = ref('')
const STATUS_TAG = { success: 'success', degraded: 'warning', fail: 'danger' }

function sumStatus(s) {
  return (summary.per_day || []).reduce((acc, d) => acc + (d[s] || 0), 0)
}

async function loadSummary() {
  try {
    const { data } = await request.get('/api/learning/ai-governance/summary', { params: { days: days.value } })
    Object.assign(summary, { per_day: data.per_day || [], total_calls: data.total_calls || 0,
      top_users: (data.top_users || []).map(u => ({ ...u, _limit: u.daily_limit })) })
  } catch (e) { /* 拦截器提示 */ }
}

async function saveQuota(row) {
  try {
    await request.put(`/api/learning/ai-governance/quota/${row.user_id}`, { daily_limit: row._limit })
    ElMessage.success(`已把 ${row.username} 的每日上限设为 ${row._limit}`)
  } catch (e) { /* 拦截器提示 */ }
}

async function loadLogs(page) {
  logPage.value = page || 1
  try {
    const { data } = await request.get('/api/learning/ai-governance/logs', {
      params: { page: logPage.value, size: logSize, action: logAction.value || undefined }
    })
    logs.value = data.items || []
    logTotal.value = data.total || 0
  } catch (e) { /* 拦截器提示 */ }
}

onMounted(() => { loadSummary(); loadLogs(1); loadReports(); loadConfigs() })

// ── 公开资料举报处理（v7.44 从已下线的学习广场迁入）──
const rpStatus = ref('pending')
const reports = ref([])
const rpLoading = ref(false)
const rpViewVisible = ref(false)
const rpViewMat = ref(null)
const RP_TAG = { pending: 'warning', removed: 'danger', rejected: 'info' }
const RP_LABEL = { pending: '待处理', removed: '已下架', rejected: '已驳回' }
const rpEmptyText = computed(() => rpStatus.value === 'pending' ? '没有待处理举报' : '该状态下暂无举报记录')

async function loadReports() {
  rpLoading.value = true
  try {
    const { data } = await request.get('/api/learning/material-reports', { params: { status: rpStatus.value } })
    reports.value = data.items || []
  } catch (e) { /* 拦截器提示 */ } finally { rpLoading.value = false }
}

function openMaterial(r) {
  request.get(`/api/learning/materials/${r.material_id}`).then(({ data }) => {
    rpViewMat.value = data.material
    rpViewVisible.value = true
  }).catch(() => ElMessage.warning('资料可能已被下架或删除'))
}

async function handleReport(r, action) {
  // 两个动作都是不可逆的治理处置（处理后该条就出了待处理队列），一律取说明 + 二次确认
  const title = action === 'remove' ? '下架资料' : '驳回举报'
  const hint = action === 'remove' ? '下架说明（将通知作者）' : '驳回理由（可选，留档备查）'
  let note = ''
  try {
    const { value } = await ElMessageBox.prompt(hint, title, action === 'remove'
      ? { inputPattern: /\S+/, inputErrorMessage: '请填写说明' }
      : { inputPlaceholder: '如：内容合规，不属举报情形' })
    note = value || ''
  } catch (e) { return }
  try {
    const { data } = await request.post(`/api/learning/material-reports/${r.id}/handle`, { action, note })
    ElMessage.success(data.message)
    loadReports()
  } catch (e) { /* 拦截器提示 */ }
}

// ── v7.45 运营参数（sys_config：库值 > 代码默认，来源必须可见）──
const configs = ref([])
const cfgLoading = ref(false)
const cfgDbCount = computed(() => configs.value.filter(x => x.source === 'db').length)
const cfgBrokenCount = computed(() => configs.value.filter(x => x.source === 'broken').length)

function toCfgRow(r) {
  const isNum = r.type === 'int' || r.type === 'float'
  return {
    ...r,
    _num: isNum ? Number(r.effective) : null,
    _bool: r.type === 'bool' ? !!r.effective : null,
    _text: (isNum || r.type === 'bool') ? ''
      : (typeof r.effective === 'string' ? r.effective : JSON.stringify(r.effective ?? '')),
  }
}

async function loadConfigs() {
  cfgLoading.value = true
  try {
    const { data } = await request.get('/api/system/configs')
    configs.value = (data.configs || []).map(toCfgRow)
  } catch (e) { /* 拦截器提示 */ } finally { cfgLoading.value = false }
}

function cfgDraft(row) {
  if (row.type === 'int' || row.type === 'float') return row._num
  if (row.type === 'bool') return row._bool
  if (row.type === 'json') {
    try {
      const v = JSON.parse(row._text)
      if (v === null || typeof v === 'number' || typeof v === 'boolean') {
        ElMessage.warning('该参数需要 JSON 数组或对象')
        return undefined
      }
      return v
    } catch (e) {
      ElMessage.warning('JSON 格式不对，请检查（如复习间隔应为 [1,3,7]）')
      return undefined
    }
  }
  return row._text
}

async function saveConfig(row) {
  const value = cfgDraft(row)
  if (value === undefined) return
  try {
    const { data } = await request.put(`/api/system/configs/${row.key}`, { value })
    ElMessage.success(data.message)
    Object.assign(row, toCfgRow(data.config))   // 后端下发的生效值/来源，不在前端自己拼
  } catch (e) { /* 拦截器提示 */ }
}

async function unsetConfig(row) {
  try {
    await ElMessageBox.confirm(
      `撤销「${row.label}」的库值覆盖，生效值回到代码默认 ${row.default_text}？`, '撤销覆盖',
      { type: 'warning' })
  } catch (e) { return }
  try {
    const { data } = await request.delete(`/api/system/configs/${row.key}`)
    ElMessage.success(data.message)
    Object.assign(row, toCfgRow(data.config))
  } catch (e) { /* 拦截器提示 */ }
}
</script>

<style scoped>
.gov-page { padding: 4px; }
.page-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.page-head h2 { margin: 0; }
.stat-row { margin-bottom: 12px; }
.stat-card { background: var(--el-bg-color, #fff); border: 1px solid var(--el-border-color-lighter, #ebeef5); border-radius: 10px; padding: 14px; text-align: center; }
.stat-card .num { font-size: 24px; font-weight: 700; }
.stat-card .lbl { color: #909399; font-size: 12px; margin-top: 2px; }
.stat-card.ok .num { color: #67c23a; } .stat-card.warn .num { color: #e6a23c; } .stat-card.bad .num { color: #f56c6c; }
.gov-grid { display: grid; grid-template-columns: 1fr 1.2fr; gap: 12px; margin-bottom: 12px; }
.panel { background: var(--el-bg-color, #fff); border: 1px solid var(--el-border-color-lighter, #ebeef5); border-radius: 10px; padding: 14px; margin-bottom: 12px; }
.panel h3 { margin: 0 0 10px; font-size: 15px; }
.c-ok { color: #67c23a; } .c-warn { color: #e6a23c; } .c-bad { color: #f56c6c; }
.log-filters { display: flex; gap: 8px; margin-bottom: 10px; }
.pager { margin-top: 10px; justify-content: flex-end; }
/* v7.44 举报处理列表 */
.rp-item { border: 1px solid var(--el-border-color-lighter, #ebeef5); border-radius: 8px; padding: 10px 12px; margin-bottom: 8px; }
.rp-title { font-weight: 600; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rp-sub { color: var(--el-text-color-secondary); font-size: 12px; margin-top: 4px; }
.rp-ops { margin-top: 8px; display: flex; gap: 8px; }
/* v7.45 运营参数面板 */
.cfg-tip { color: var(--el-text-color-secondary); font-size: 12px; margin-bottom: 8px; }
.cfg-name { font-weight: 600; }
.cfg-sub { color: var(--el-text-color-secondary); font-size: 12px; }
@media (max-width: 900px) { .gov-grid { grid-template-columns: 1fr; } }
</style>
