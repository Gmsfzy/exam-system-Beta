<template>
  <div class="module-nav">
    <div class="module-nav-head">
      <h3>学习模块</h3>
      <span class="module-nav-sub">规划仓选架构 → 学习计划排任务 → 今日学习闭环；其它入口按需进入</span>
    </div>
    <div class="module-grid">
      <div v-for="m in MODULES" :key="m.path" class="module-card" @click="router.push(m.path)">
        <div class="module-icon" :style="{ background: m.bg }">
          <el-icon :size="26" color="white"><component :is="m.icon" /></el-icon>
        </div>
        <h3>{{ m.title }}</h3>
        <p>{{ m.desc }}</p>
        <span class="module-action">进入 →</span>
      </div>
    </div>
  </div>
</template>

<script setup>
// v7.40 自我学习瘦身：模块导航从原学习首页抽出，供今日学习底部复用，
// 这样今日学习既能做每日闭环，也保留原来的模块入口。
import { useRouter } from 'vue-router'

const router = useRouter()

const MODULES = [
  {
    title: '学习规划仓', path: '/learning/repository', icon: 'Compass',
    bg: 'linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%)',
    desc: '不会规划也能开始：按学段选架构，导入即生成计划',
  },
  // v7.43 方案 A2：资料库/知识库以前不在模块导航里，今日页无路径抵达用户已产出的资料
  {
    title: '学习资料库', path: '/learning/materials', icon: 'FolderOpened',
    bg: 'linear-gradient(135deg, #8b5cf6 0%, #6366f1 100%)',
    desc: 'AI 生成与手写的讲义/教案/导图，公开可被全站收藏',
  },
  {
    title: '我的知识库', path: '/learning/my-knowledge', icon: 'Collection',
    bg: 'linear-gradient(135deg, #10b981 0%, #06b6d4 100%)',
    desc: '掌握度∪笔记∪资料沉淀过的知识点，按专业课程章节归位',
  },
  {
    title: '专业路径', path: '/learning/paths', icon: 'School',
    bg: 'linear-gradient(135deg, #06b6d4 0%, #0891b2 100%)',
    desc: '为自己规划学习目标与周期，按结构化节点一步步学完',
  },
  {
    title: '学习计划', path: '/learning/plan', icon: 'Flag',
    bg: 'linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%)',
    desc: '设定练习目标，AI 拆解任务并追踪完成进度',
  },
  {
    title: '知识图谱', path: '/learning/graph', icon: 'Connection',
    bg: 'linear-gradient(135deg, #3b82f6 0%, #8b5cf6 100%)',
    desc: '全景可视化知识点关系，理清前置依赖再学习',
  },
  {
    title: '错题本', path: '/learning/wrong', icon: 'CollectionTag',
    bg: 'linear-gradient(135deg, #ef4444 0%, #dc2626 100%)',
    desc: '自动收录答错的题目，重做练习直到掌握',
  },
  {
    title: '学习笔记', path: '/learning/notes', icon: 'Notebook',
    bg: 'linear-gradient(135deg, #06b6d4 0%, #0891b2 100%)',
    desc: 'Obsidian 式三栏工作区，支持双链、图谱与 AI 讲解',
  },
  {
    title: '自由刷题', path: '/learning/practice', icon: 'EditPen',
    bg: 'linear-gradient(135deg, #10b981 0%, #059669 100%)',
    desc: '按专业/课程/章节筛选，随时练习不计分',
  },
  {
    title: '学习报告', path: '/learning/report', icon: 'PieChart',
    bg: 'linear-gradient(135deg, #f59e0b 0%, #d97706 100%)',
    desc: '聚合历史数据，查看能力雷达与薄弱项',
  },
]
</script>

<style scoped>
.module-nav {
  margin-top: 24px;
}

.module-nav-head {
  display: flex;
  align-items: baseline;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.module-nav-head h3 {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0;
}

.module-nav-sub {
  font-size: 12px;
  color: var(--text-muted);
}

.module-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 16px;
}

.module-card {
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 14px;
  padding: 20px 18px;
  cursor: pointer;
  transition: all 0.3s ease;
}

.module-card:hover {
  transform: translateY(-4px);
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.12);
  border-color: rgba(99, 102, 241, 0.4);
}

.module-icon {
  width: 48px;
  height: 48px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 14px;
}

.module-card h3 {
  font-size: 15px;
  font-weight: 600;
  margin: 0 0 6px;
  color: var(--text-primary);
}

.module-card p {
  font-size: 12px;
  color: var(--text-muted);
  margin: 0 0 12px;
  line-height: 1.6;
}

.module-action {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-light);
  transition: color 0.3s ease;
}

.module-card:hover .module-action {
  color: #6366f1;
}

@media (max-width: 1100px) {
  .module-grid {
    grid-template-columns: repeat(2, 1fr);
  }
}

@media (max-width: 640px) {
  .module-grid {
    grid-template-columns: 1fr;
  }
}
</style>
