<template>
  <div class="cc-page">
    <div class="page-head">
      <h2>🎓 结课归档</h2>
      <div class="head-right">
        <el-tag size="small" type="info" effect="plain">
          判定口径：已学知识点掌握度全 ≥ {{ masteryLine }}% 且平均得分率 ≥ {{ passLinePct }}%
        </el-tag>
        <el-button :loading="loading" @click="loadAll">刷新</el-button>
      </div>
    </div>

    <!-- 未归类提示：资料没挂 KP 就进不了课程归集，缺口要让人看见并且一步能修 -->
    <el-alert v-if="untagged > 0" type="warning" show-icon :closable="false" class="cc-alert">
      有 {{ untagged }} 份资料还没有关联知识点，暂不会随课程归档。
      <el-link type="primary" style="vertical-align: baseline" @click="goMaterials">去资料库补挂 →</el-link>
    </el-alert>

    <div v-loading="loading" class="cc-body">
      <section class="cc-sec">
        <h3>已结课 <span class="cc-count">{{ completed.length }}</span></h3>
        <div v-if="!completed.length && !loading" class="cc-empty">
          还没有满足结课门槛的课程。把在修课程的知识点学达标、考核平均分过 {{ passLinePct }}%，会自动进入这里。
        </div>
        <div class="cc-grid">
          <div v-for="c in completed" :key="c.course_id" class="cc-card done"
               @contextmenu.prevent="courseMenu($event, c)">
            <div class="cc-card-head">
              <span class="cc-name">{{ c.course_name }}</span>
              <el-tag size="small" type="success" effect="dark">已结课</el-tag>
            </div>
            <div class="cc-major">{{ c.major_name }}</div>
            <div class="cc-metrics">
              <div class="cc-metric"><b>{{ c.kp_learned }}/{{ c.kp_total }}</b><span>知识点达标</span></div>
              <div class="cc-metric"><b>{{ c.mastery_avg.toFixed(0) }}%</b><span>当前掌握度</span></div>
              <div class="cc-metric"><b>{{ pct(c.pass_ratio) }}</b><span>平均得分率</span></div>
              <div class="cc-metric"><b>{{ c.material_count }}</b><span>本程资料</span></div>
            </div>
            <div class="cc-foot">
              <span class="cc-time">结课于 {{ (c.last_grade_at || '').slice(0, 10) || '—' }}</span>
              <span>
                <el-button size="small" @click="openDetail(c)">查看档案</el-button>
                <el-button size="small" type="primary" plain :loading="archiving === c.course_id"
                           @click="archive(c)">导出档案</el-button>
              </span>
            </div>
          </div>
        </div>
      </section>

      <section class="cc-sec">
        <h3>在修 / 未达门槛 <span class="cc-count">{{ pending.length }}</span></h3>
        <div class="cc-grid">
          <div v-for="c in pending" :key="c.course_id" class="cc-card"
               @contextmenu.prevent="courseMenu($event, c)">
            <div class="cc-card-head">
              <span class="cc-name">{{ c.course_name }}</span>
              <el-tag size="small" type="warning" effect="plain">未结课</el-tag>
            </div>
            <div class="cc-major">{{ c.major_name }}</div>
            <div class="cc-metrics">
              <div class="cc-metric"><b>{{ c.kp_learned }}/{{ c.kp_total }}</b><span>已学知识点</span></div>
              <div class="cc-metric"><b>{{ c.mastery_avg.toFixed(0) }}%</b><span>当前掌握度</span></div>
              <div class="cc-metric"><b>{{ pct(c.pass_ratio) }}</b><span>平均得分率</span></div>
              <div class="cc-metric"><b>{{ c.material_count }}</b><span>本程资料</span></div>
            </div>
            <div class="cc-gaps">
              <el-tag v-for="g in c.gaps" :key="g" size="small" type="danger" effect="plain">{{ g }}</el-tag>
            </div>
            <div class="cc-foot">
              <span class="cc-time">最近成绩 {{ (c.last_grade_at || '').slice(0, 10) || '暂无' }}</span>
              <el-button size="small" @click="openDetail(c)">查看详情</el-button>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- 档案抽屉：概览 / 考核明细 / 知识点明细 / 本程资料，与导出 Markdown 同一份数 -->
    <el-drawer v-model="detailVisible" :title="`📁 ${detail?.course?.course_name || ''} · 结课档案`" size="64%">
      <div v-if="detail" v-loading="detailLoading">
        <div class="cc-digest">
          <el-descriptions :column="3" size="small" border>
            <el-descriptions-item label="专业">{{ detail.course.major_name }}</el-descriptions-item>
            <el-descriptions-item label="判定">
              <el-tag size="small" :type="detail.course.completed ? 'success' : 'warning'" effect="dark">
                {{ detail.course.completed ? '已结课' : '未结课' }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="平均得分率">{{ pct(detail.course.pass_ratio) }}</el-descriptions-item>
            <el-descriptions-item label="知识点达标">{{ detail.course.kp_learned }}/{{ detail.course.kp_total }}</el-descriptions-item>
            <el-descriptions-item label="掌握度 均/低">{{ detail.course.mastery_avg.toFixed(1) }}% / {{ detail.course.mastery_min.toFixed(1) }}%</el-descriptions-item>
            <el-descriptions-item label="本程资料">{{ detail.course.material_count }} 份</el-descriptions-item>
          </el-descriptions>
          <div v-if="detail.course.gaps.length" class="cc-gaps" style="margin-top: 8px">
            <el-tag v-for="g in detail.course.gaps" :key="g" size="small" type="danger" effect="plain">{{ g }}</el-tag>
          </div>
        </div>

        <el-tabs v-model="detailTab" class="cc-tabs">
          <el-tab-pane label="考核明细" name="grades">
            <el-table :data="detail.grades" size="small" empty-text="暂无可计入的考核成绩"
                      @row-contextmenu="(row) => gradeMenu($event, row)">
              <el-table-column prop="type" label="类型" width="70">
                <template #default="{ row }">{{ row.type === 'exam' ? '考试' : '作业' }}</template>
              </el-table-column>
              <el-table-column prop="title" label="名称" min-width="180" show-overflow-tooltip />
              <el-table-column label="得分" width="110">
                <template #default="{ row }">{{ row.score }} / {{ row.total }}</template>
              </el-table-column>
              <el-table-column label="得分率" width="90">
                <template #default="{ row }">{{ pct(row.ratio) }}</template>
              </el-table-column>
              <el-table-column label="时间" width="110">
                <template #default="{ row }">{{ (row.at || '').slice(0, 10) || '—' }}</template>
              </el-table-column>
            </el-table>
          </el-tab-pane>

          <el-tab-pane label="知识点明细" name="kps">
            <el-table :data="detail.kps" size="small" empty-text="本课程下暂无知识点">
              <el-table-column prop="chapter" label="章节" width="130" show-overflow-tooltip />
              <el-table-column prop="name" label="知识点" min-width="160" show-overflow-tooltip />
              <el-table-column label="原始掌握度" width="110">
                <template #default="{ row }">
                  <span v-if="row.level_raw == null" class="cc-mute">未学</span>
                  <span v-else :class="row.level_raw >= masteryLine ? 'cc-good' : 'cc-bad'">
                    {{ row.level_raw.toFixed(1) }}%
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="当前水位" width="100">
                <template #default="{ row }">{{ row.level_shown == null ? '—' : row.level_shown.toFixed(1) + '%' }}</template>
              </el-table-column>
              <el-table-column label="最近验证" width="110">
                <template #default="{ row }">{{ (row.last_verified_at || '').slice(0, 10) || '—' }}</template>
              </el-table-column>
            </el-table>
          </el-tab-pane>

          <el-tab-pane :label="`本程资料 (${detail.materials.length})`" name="materials">
            <el-table :data="detail.materials" size="small" empty-text="本课程下暂无归档资料"
                      @row-click="(row) => viewMaterial(row.id)">
              <el-table-column prop="title" label="标题" min-width="200" show-overflow-tooltip />
              <el-table-column label="类型" width="100">
                <template #default="{ row }">{{ KIND_LABEL[row.kind] || row.kind }}</template>
              </el-table-column>
              <el-table-column label="来源" width="70">
                <template #default="{ row }">{{ row.source === 'ai' ? 'AI' : '手写' }}</template>
              </el-table-column>
              <el-table-column prop="kp_name" label="关联知识点" width="150" show-overflow-tooltip />
              <el-table-column label="时间" width="110">
                <template #default="{ row }">{{ (row.created_at || '').slice(0, 10) || '—' }}</template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
        </el-tabs>

        <div class="cc-drawer-foot">
          <el-button type="primary" :disabled="!detail.course.completed"
                     :loading="archiving === detail.course.course_id"
                     @click="archive(detail.course)">
            {{ detail.course.completed ? '导出结课档案' : '未达结课门槛，暂不能导出' }}
          </el-button>
        </div>
      </div>
    </el-drawer>

    <!-- 资料阅读窗：与资料库同款 Markdown 渲染 -->
    <el-dialog v-model="matVisible" :title="matDetail?.title || '资料'" width="760px" top="6vh">
      <div v-loading="matLoading" class="cc-mat-body">
        <MdView v-if="matDetail" :content="matDetail.content || ''" />
      </div>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import request from '../utils/request'
import MdView from '../components/MdView.vue'
import { openMenu } from '../utils/contextMenu'

const router = useRouter()
const KIND_LABEL = {
  video_script: '视频脚本', mindmap: '思维导图', lecture: '讲义', summary: '摘要',
  quiz: '练习题集', lesson_plan: '教案', manual: '手写',
}

const loading = ref(false)
const completed = ref([])
const pending = ref([])
const untagged = ref(0)
const masteryLine = ref(80)
const passLinePct = ref(60)
const archiving = ref(null)

const detailVisible = ref(false)
const detailLoading = ref(false)
const detail = ref(null)
const detailTab = ref('grades')

const matVisible = ref(false)
const matLoading = ref(false)
const matDetail = ref(null)

function pct(v) {
  return v == null ? '—' : (v * 100).toFixed(1) + '%'
}

async function loadAll() {
  loading.value = true
  try {
    const { data } = await request.get('/api/learning/completed-courses')
    completed.value = data.completed || []
    pending.value = data.pending || []
    untagged.value = data.untagged_count || 0
    masteryLine.value = data.mastery_line || 80
    passLinePct.value = Math.round((data.pass_line || 0.6) * 100)
  } finally {
    loading.value = false
  }
}

async function openDetail(c) {
  detailVisible.value = true
  detailLoading.value = true
  detail.value = null
  detailTab.value = 'grades'
  try {
    const { data } = await request.get(`/api/learning/completed-courses/${c.course_id}`)
    detail.value = data
  } catch (e) {
    detailVisible.value = false
  } finally {
    detailLoading.value = false
  }
}

async function archive(c) {
  archiving.value = c.course_id
  try {
    const { data } = await request.post(`/api/learning/completed-courses/${c.course_id}/archive-doc`)
    ElMessage.success(data.message)
    loadAll()
    if (detail.value && detail.value.course.course_id === c.course_id) openDetail(c)
  } catch (e) {
    // 400 未达门槛 / 404 无关联：错误消息由拦截器统一提示，gaps 已呈现在卡片上
  } finally {
    archiving.value = null
  }
}

async function viewMaterial(mid) {
  matVisible.value = true
  matLoading.value = true
  matDetail.value = null
  try {
    const { data } = await request.get(`/api/learning/materials/${mid}`)
    matDetail.value = data.material || data
  } finally {
    matLoading.value = false
  }
}

function goMaterials() {
  router.push('/learning/materials')
}

// 右键菜单（v7.65 沿用 v7.59 全局体系）：卡片就地查看/导出/跳资料库
function courseMenu(e, c) {
  const items = [
    { label: '查看档案', icon: 'View', onClick: () => openDetail(c) },
    { label: '导出结课档案', icon: 'Download', divided: c.gaps && c.gaps.length,
      disabled: !c.completed, onClick: () => archive(c) },
    { label: '到资料库看本程资料', icon: 'Collection', divided: true,
      onClick: () => router.push('/learning/materials') },
  ]
  openMenu(e, items)
}

function gradeMenu(e, g) {
  openMenu(e, [
    { label: '复制名称', icon: 'DocumentCopy', onClick: async () => {
      try {
        await navigator.clipboard.writeText(g.title || '')
        ElMessage.success('已复制')
      } catch (err) { ElMessage.warning('浏览器不允许写入剪贴板') }
    } },
  ])
}

onMounted(loadAll)
</script>

<style scoped>
.cc-page { padding: 16px 20px; }
.page-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.page-head h2 { margin: 0; font-size: 20px; }
.head-right { display: flex; align-items: center; gap: 10px; }
.cc-alert { margin-bottom: 12px; }
.cc-sec { margin-bottom: 22px; }
.cc-sec h3 { font-size: 15px; margin: 0 0 10px; }
.cc-count { color: #909399; font-weight: normal; font-size: 13px; }
.cc-empty { color: #909399; font-size: 13px; padding: 18px; background: #fafafa; border-radius: 8px; }
.cc-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 12px; }
.cc-card { background: #fff; border: 1px solid #ebeef5; border-radius: 10px; padding: 14px 16px;
           transition: box-shadow .15s; }
.cc-card:hover { box-shadow: 0 2px 12px rgba(0, 0, 0, .08); }
.cc-card.done { border-left: 3px solid #67c23a; }
.cc-card-head { display: flex; align-items: center; justify-content: space-between; }
.cc-name { font-weight: 600; font-size: 15px; }
.cc-major { color: #909399; font-size: 12px; margin: 4px 0 10px; }
.cc-metrics { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; margin-bottom: 10px; }
.cc-metric { text-align: center; background: #f5f7fa; border-radius: 6px; padding: 6px 2px; }
.cc-metric b { display: block; font-size: 15px; }
.cc-metric span { font-size: 11px; color: #909399; }
.cc-gaps { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
.cc-foot { display: flex; align-items: center; justify-content: space-between; }
.cc-time { font-size: 12px; color: #909399; }
.cc-digest { margin-bottom: 6px; }
.cc-tabs { margin-top: 12px; }
.cc-mute { color: #c0c4cc; }
.cc-good { color: #67c23a; font-weight: 600; }
.cc-bad { color: #f56c6c; font-weight: 600; }
.cc-drawer-foot { margin-top: 16px; text-align: right; }
.cc-mat-body { min-height: 200px; max-height: 66vh; overflow: auto; }
</style>
