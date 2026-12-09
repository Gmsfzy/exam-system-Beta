<template>
  <!-- v7.67 规划应用跨模块引导条：只读展示当前生效计划，不代建考试/作业。
       答题推进仍由后端 auto_complete_tasks 在既有答题链路自动核销，这里不算第二套账。 -->
  <div v-if="ctx.has_plan" class="plan-context-bar">
    <el-icon class="pcb-icon"><Compass /></el-icon>
    <span class="pcb-text">
      当前正应用学习计划「{{ ctx.title }}」：
      {{ ctx.kp_count }} 个知识点<template v-if="ctx.practice_total">，刷题任务 {{ ctx.practice_done }}/{{ ctx.practice_total }}</template><template v-if="ctx.end_date">，截止 {{ ctx.end_date }}</template>
    </span>
    <span class="pcb-links">
      <el-link type="primary" :underline="false" @click="router.push('/learning/practice')">按计划去刷题</el-link>
      <el-link :underline="false" @click="router.push('/learning/plan')">查看计划</el-link>
    </span>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import request from '../utils/request'

const router = useRouter()
const ctx = ref({ has_plan: false })

onMounted(async () => {
  try {
    const { data } = await request.get('/api/learning/active-plan-context')
    ctx.value = data
  } catch (e) { /* 引导条尽力而为：拉不到就不显示，不打扰页面主流程 */ }
})
</script>

<style scoped>
/* 用 Element 主题变量取色：暗色下自动跟随，不再出现 v7.24 修过的整块发白问题 */
.plan-context-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
  padding: 8px 14px;
  border-radius: 8px;
  background: var(--el-fill-color-light);
  border: 1px solid var(--el-border-color-lighter);
  font-size: 13px;
  color: var(--el-text-color-secondary);
}
.pcb-icon { color: var(--el-color-primary); }
.pcb-text { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pcb-links { display: flex; gap: 12px; flex-shrink: 0; }
</style>
