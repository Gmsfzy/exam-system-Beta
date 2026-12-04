<template>
  <div class="page-wrapper">
    <div class="page-header">
      <div class="header-title">
        <h2>竞赛广场</h2>
        <p>参与限时积分赛，挑战速度与准确率</p>
      </div>
      <el-button type="warning" plain @click="router.push('/competitions/pk')">
        <el-icon :size="16" style="margin-right: 4px"><Trophy /></el-icon>
        PK对战大厅
      </el-button>
    </div>

    <div class="code-join">
      <el-input v-model="joinCode" placeholder="输入邀请码报名受限竞赛" clearable style="max-width: 260px" @keyup.enter="joinByCode">
        <template #prefix><el-icon><Key /></el-icon></template>
      </el-input>
      <el-button type="primary" plain :loading="joining" @click="joinByCode">邀请码报名</el-button>
    </div>

    <div v-if="loading" class="loading-box">
      <el-skeleton :rows="4" animated />
    </div>

    <el-empty v-else-if="!competitions.length" description="暂无进行中的竞赛，敬请期待" />

    <div v-else class="comp-grid">
      <div v-for="comp in competitions" :key="comp.id" class="comp-card" @contextmenu.prevent="compMenu($event, comp)">
        <div class="card-top">
          <el-tag :type="statusTag(comp.status)" effect="dark" size="small">
            {{ statusLabel(comp.status) }}
          </el-tag>
          <el-tag v-if="comp.competition_type === 'project'" size="small" type="warning" effect="plain">作品赛</el-tag>
          <el-tag v-if="comp.competition_type === 'ds'" size="small" type="primary" effect="plain">数据赛</el-tag>
          <el-tag v-if="comp.prize_points" size="small" type="danger" effect="plain">冠军 {{ comp.prize_points }} 积分</el-tag>
          <span v-if="comp.my_rank" class="my-rank">我的最佳：第{{ comp.my_rank }}名</span>
        </div>
        <h3 class="comp-title">{{ comp.title }}</h3>
        <p class="comp-desc">{{ comp.description || '暂无描述' }}</p>
        <div class="comp-meta">
          <span class="meta-tag"><el-icon :size="14"><Calendar /></el-icon>{{ fmtTime(comp.start_time) }} ~ {{ fmtTime(comp.end_time) }}</span>
          <template v-if="comp.competition_type === 'project'">
            <span class="meta-tag"><el-icon :size="14"><EditPen /></el-icon>提交作品 · 人工评审</span>
          </template>
          <template v-else-if="comp.competition_type === 'ds'">
            <span class="meta-tag"><el-icon :size="14"><EditPen /></el-icon>在线运行 · 自动评分</span>
          </template>
          <template v-else>
            <span class="meta-tag"><el-icon :size="14"><Clock /></el-icon>限时{{ comp.duration }}分钟</span>
            <span class="meta-tag"><el-icon :size="14"><List /></el-icon>{{ comp.question_count }}题 / {{ comp.total_score }}分</span>
          </template>
          <span class="meta-tag"><el-icon :size="14"><User /></el-icon>{{ comp.participant_count }}人参与</span>
        </div>
        <div class="card-footer">
          <div v-if="comp.my_score !== null" class="my-score">
            我的得分：<b>{{ comp.my_score }}</b>
          </div>
          <div class="card-actions">
            <el-button v-if="!comp.my_status && comp.status !== 'ended'" size="small" type="primary" @click="join(comp)">
              报名
            </el-button>
            <el-button v-if="comp.competition_type === 'project'" size="small" type="success" @click="openProject(comp)">
              {{ comp.my_status ? '我的作品' : '去提交作品' }}
            </el-button>
            <el-button v-if="comp.competition_type === 'ds'" size="small" type="success" @click="openDs(comp)">
              {{ comp.my_status ? '进入数据赛' : '去参与' }}
            </el-button>
            <el-button v-if="canTake(comp)" size="small" type="success" @click="takeCompetition(comp)">
              {{ comp.my_status === 'playing' ? '继续答题' : '开始答题' }}
            </el-button>
            <el-button v-if="canPk(comp)" size="small" type="warning" @click="createPk(comp)">
              发起PK
            </el-button>
            <el-button size="small" @click="viewLeaderboard(comp)">
              排行榜
            </el-button>
          </div>
        </div>
      </div>
    </div>

    <!-- 系列赛分区 -->
    <div v-if="seriesList.length" class="series-section">
      <div class="series-head">
        <h3><el-icon :size="18"><Connection /></el-icon> 多轮系列赛</h3>
        <el-button text type="primary" @click="router.push('/competitions/series')">查看全部 ›</el-button>
      </div>
      <div class="series-strip">
        <div v-for="s in seriesList" :key="s.id" class="series-chip" @click="router.push('/competitions/series')">
          <div class="chip-top">
            <span class="chip-title">{{ s.title }}</span>
            <el-tag v-if="s.ongoing" size="small" type="success" effect="dark">进行中</el-tag>
          </div>
          <div class="chip-meta">{{ s.round_count }} 轮 · {{ s.scoring_mode === 'best_n' ? (s.best_n > 0 ? `最佳${s.best_n}场` : '全部场次') : '总积分' }}</div>
          <div v-if="s.my_rank" class="chip-rank">我的系列排名：第 {{ s.my_rank }} 名</div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { openMenu } from '../utils/contextMenu'
import request from '../utils/request'
import { Calendar, Clock, List, User, Trophy, Connection, Key, EditPen } from '@element-plus/icons-vue'

const router = useRouter()
const competitions = ref([])
const seriesList = ref([])
const loading = ref(true)
const joinCode = ref('')
const joining = ref(false)

const statusLabel = (s) => ({ published: '未开始', ongoing: '进行中', ended: '已结束' }[s] || s)
const statusTag = (s) => ({ published: 'primary', ongoing: 'success', ended: 'danger' }[s] || 'info')

const fmtTime = (iso) => {
  if (!iso) return ''
  return new Date(iso).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

const canTake = (comp) => {
  return comp.competition_type === 'timed' && (comp.my_status === 'joined' || comp.my_status === 'playing')
}

const canPk = (comp) => {
  return comp.competition_type === 'timed' && comp.status === 'ongoing' &&
    (comp.my_status === 'joined' || comp.my_status === 'playing' || comp.my_status === 'finished')
}

const createPk = async (comp) => {
  const res = await request.post(`/api/competitions/${comp.id}/pk`)
  ElMessage.success(res.data.message || '挑战已创建')
  router.push(`/pk/take/${res.data.battle_id}`)
}

const loadCompetitions = async () => {
  loading.value = true
  try {
    const res = await request.get('/api/competitions/lobby')
    competitions.value = res.data
  } finally {
    loading.value = false
  }
}

const join = async (comp) => {
  await request.post(`/api/competitions/${comp.id}/join`)
  ElMessage.success('报名成功，开赛后即可答题')
  loadCompetitions()
}

const joinByCode = async () => {
  const code = (joinCode.value || '').trim()
  if (!code) return ElMessage.warning('请输入邀请码')
  joining.value = true
  try {
    const res = await request.post('/api/competitions/join-by-code', { code })
    ElMessage.success(`已报名「${res.data.title}」`)
    joinCode.value = ''
    loadCompetitions()
  } catch (e) { /* 拦截器已提示 */ } finally {
    joining.value = false
  }
}

const takeCompetition = (comp) => {
  router.push(`/competition/take/${comp.id}`)
}

const openProject = (comp) => {
  router.push(`/competitions/${comp.id}/project`)
}

const openDs = (comp) => {
  router.push(`/competitions/${comp.id}/ds`)
}

const viewLeaderboard = (comp) => {
  router.push(`/competitions/${comp.id}/leaderboard`)
}

// v7.61 竞赛卡片右键菜单：动作全部复用卡底既有按钮函数与 canTake/canPk 条件，零新逻辑
const compMenu = (e, comp) => {
  const items = []
  if (!comp.my_status && comp.status !== 'ended') {
    items.push({ label: '报名参赛', icon: 'UserFilled', onClick: () => join(comp) })
  }
  if (canTake(comp)) {
    items.push({ label: comp.my_status === 'playing' ? '继续答题' : '开始答题', icon: 'EditPen', divided: true, onClick: () => takeCompetition(comp) })
  }
  if (canPk(comp)) {
    items.push({ label: '发起 PK', icon: 'Connection', divided: true, onClick: () => createPk(comp) })
  }
  if (comp.competition_type === 'project') {
    items.push({ label: comp.my_status ? '我的作品' : '去提交作品', icon: 'Tickets', divided: true, onClick: () => openProject(comp) })
  }
  if (comp.competition_type === 'ds') {
    items.push({ label: comp.my_status ? '进入数据赛' : '去参与', icon: 'DataLine', divided: true, onClick: () => openDs(comp) })
  }
  items.push({ label: '排行榜', icon: 'Trophy', divided: !items.length, onClick: () => viewLeaderboard(comp) })
  openMenu(e, items)
}

const loadSeries = async () => {
  try {
    const res = await request.get('/api/series/available')
    seriesList.value = res.data || []
  } catch (e) { /* ignore */ }
}

onMounted(() => {
  loadCompetitions()
  loadSeries()
})
</script>

<style scoped>
.page-wrapper {
  max-width: 1200px;
  margin: 0 auto;
}

.page-header {
  margin-bottom: 28px;
}

.header-title h2 {
  font-size: 26px;
  font-weight: 700;
  color: var(--text-primary);
  margin: 0 0 8px 0;
}

.header-title p {
  font-size: 15px;
  color: var(--text-muted);
  margin: 0;
}

.loading-box {
  padding: 20px;
}

.code-join {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 22px;
}

.comp-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
  gap: 20px;
}

.comp-card {
  display: flex;
  flex-direction: column;
  padding: 22px 24px;
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 16px;
  transition: all 0.3s ease;
}

.comp-card:hover {
  transform: translateY(-3px);
  border-color: rgba(245, 158, 11, 0.45);
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.1);
}

.card-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}

.my-rank {
  font-size: 12.5px;
  font-weight: 600;
  color: #d97706;
}

.comp-title {
  font-size: 17px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0 0 6px 0;
}

.comp-desc {
  font-size: 13px;
  color: var(--text-muted);
  margin: 0 0 12px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.comp-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}

.meta-tag {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 12.5px;
  color: var(--text-secondary);
}

.card-footer {
  margin-top: auto;
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.my-score {
  font-size: 13px;
  color: var(--text-secondary);
}

.my-score b {
  color: #d97706;
  font-size: 16px;
}

.dark .comp-card {
  background: var(--glass-bg);
  border-color: var(--glass-border);
}

.series-section {
  margin-top: 34px;
}

.series-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
}

.series-head h3 {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 18px;
  font-weight: 700;
  color: var(--text-primary);
  margin: 0;
}

.series-strip {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 14px;
}

.series-chip {
  padding: 16px 18px;
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 14px;
  cursor: pointer;
  transition: all 0.25s ease;
}

.series-chip:hover {
  transform: translateY(-2px);
  border-color: rgba(245, 158, 11, 0.5);
}

.chip-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
}

.chip-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--text-primary);
}

.chip-meta {
  font-size: 12.5px;
  color: var(--text-muted);
}

.chip-rank {
  margin-top: 8px;
  font-size: 12.5px;
  font-weight: 600;
  color: #d97706;
}

.dark .series-chip {
  background: var(--glass-bg);
  border-color: var(--glass-border);
}

@media (max-width: 768px) {
  .comp-grid {
    grid-template-columns: 1fr;
  }
}
</style>
