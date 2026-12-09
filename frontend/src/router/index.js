import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { ElMessage } from 'element-plus'

// 角色级路由保护（v4.11.1 前端权限护栏）
// - meta.public:           未登录可访问（登录/注册/欢迎页）
// - meta.requiresTeacher:  仅教师可访问（题库/考试管理/批改/AI治理/系统设置等）
// - meta.requiresStudent:  仅学生可访问（我的考试）
// - 未标 meta 的路由：登录后教师学生均可访问（页面内按 role 自行分支）
// 守卫层只做「堵 URL 直进」+提示，资源级权限仍由后端 RBAC（utils/permissions.py）兜底
const routes = [
  // ── 公开页（无需登录）──
  { path: '/login', name: 'Login', component: () => import('../views/Login.vue'), meta: { public: true } },
  { path: '/register', name: 'Register', component: () => import('../views/Register.vue'), meta: { public: true } },
  { path: '/home', name: 'Home', component: () => import('../views/Home.vue'), meta: { public: true } },
  { path: '/portal', name: 'Portal', component: () => import('../views/Portal.vue') },

  // ── 主应用（Layout 嵌套）──
  {
    path: '/',
    component: () => import('../views/Layout.vue'),
    // 动态 redirect：有 token 直奔 Portal，无 token 回 Home，避免「/ -> /portal -> /home」双跳
    redirect: () => {
      try {
        if (!localStorage.getItem('token')) return '/home'
        // v7.8 会话级记忆：登录状态下访问 / 时回上次访问的模块；sessionStorage 关浏览器自动清空 → 下次开浏览器回 Portal 门户
        const last = sessionStorage.getItem('lastModule')
        if (last && last.startsWith('/') && !last.startsWith('//') && last !== '/') return last
        return '/portal'
      } catch (e) {
        return '/home'
      }
    },
    children: [
      // ── 在线考试模块 ──
      { path: 'questions', name: 'Questions', component: () => import('../views/QuestionList.vue'), meta: { module: 'exam', requiresTeacher: true } },
      { path: 'questions/:id', name: 'QuestionDetail', component: () => import('../views/QuestionDetail.vue'), meta: { module: 'exam' } },
      { path: 'majors', name: 'Majors', component: () => import('../views/MajorList.vue'), meta: { module: 'exam', requiresTeacher: true } },
      { path: 'majors/:id', name: 'MajorDetail', component: () => import('../views/MajorDetail.vue'), meta: { module: 'exam', requiresTeacher: true } },
      { path: 'chapters/:id', name: 'ChapterList', component: () => import('../views/ChapterList.vue'), meta: { module: 'exam', requiresTeacher: true } },
      { path: 'ai-generate', name: 'AiGenerate', component: () => import('../views/AiGenerate.vue'), meta: { module: 'exam', requiresTeacher: true } },
      { path: 'exams', name: 'ExamDashboard', component: () => import('../views/ExamDashboard.vue'), meta: { module: 'exam', requiresTeacher: true } },
      { path: 'exams/:id', name: 'ExamDetail', component: () => import('../views/ExamDetail.vue'), meta: { module: 'exam' } },
      { path: 'exams/:id/edit', name: 'EditExam', component: () => import('../views/EditExam.vue'), meta: { module: 'exam', requiresTeacher: true } },
      { path: 'exams/:id/monitor', name: 'ExamMonitor', component: () => import('../views/ExamMonitor.vue'), meta: { module: 'exam', requiresTeacher: true } },
      { path: 'exams/:id/item-analysis', name: 'ExamItemAnalysis', component: () => import('../views/ExamItemAnalysis.vue'), meta: { module: 'exam', requiresTeacher: true } },
      { path: 'exams/:id/plagiarism', name: 'PlagiarismCheck', component: () => import('../views/PlagiarismCheck.vue'), meta: { module: 'exam', requiresTeacher: true } },
      { path: 'student', name: 'StudentDashboard', component: () => import('../views/StudentDashboard.vue'), meta: { module: 'exam', requiresStudent: true } },
      { path: 'results', name: 'ResultList', component: () => import('../views/ResultList.vue'), meta: { module: 'exam' } },
      { path: 'results/exam/:examId', name: 'ExamResults', component: () => import('../views/ExamResults.vue'), meta: { module: 'exam' } },
      { path: 'results/analysis', name: 'ResultAnalysis', component: () => import('../views/ResultAnalysis.vue'), meta: { module: 'exam', requiresTeacher: true } },
      { path: 'gradebook', name: 'CourseGradebook', component: () => import('../views/CourseGradebook.vue'), meta: { module: 'exam' } },
      { path: 'profile', name: 'UserProfile', component: () => import('../views/UserProfile.vue'), meta: { module: 'exam' } },
      { path: 'settings', name: 'SystemSettings', component: () => import('../views/SystemSettings.vue'), meta: { module: 'exam', requiresTeacher: true } },

      // ── 答题竞赛模块 ──
      { path: 'competitions', name: 'CompetitionHome', component: () => import('../views/CompetitionHome.vue'), meta: { module: 'competition' } },
      { path: 'competitions/pk', name: 'PkLobby', component: () => import('../views/PkLobby.vue'), meta: { module: 'competition' } },
      { path: 'competitions/pk/quick', name: 'QuickPk', component: () => import('../views/QuickPk.vue'), meta: { module: 'competition' } },
      { path: 'competitions/series', name: 'SeriesView', component: () => import('../views/SeriesView.vue'), meta: { module: 'competition' } },
      { path: 'competitions/:compId/leaderboard', name: 'CompetitionLeaderboard', component: () => import('../views/CompetitionLeaderboard.vue'), meta: { module: 'competition' } },
      { path: 'competitions/:compId/project', name: 'CompetitionProject', component: () => import('../views/CompetitionProject.vue'), meta: { module: 'competition' } },
      { path: 'competitions/:compId/ds', name: 'DsCompetition', component: () => import('../views/DsCompetition.vue'), meta: { module: 'competition' } },
      { path: 'competitions/:compId/ds-manage', name: 'DsManage', component: () => import('../views/DsManage.vue'), meta: { module: 'competition', requiresTeacher: true } },
      { path: 'competitions/pk/:battleId/replay', name: 'BattleReplay', component: () => import('../views/BattleReplay.vue'), meta: { module: 'competition' } },
      { path: 'competitions/certificates', name: 'CompetitionCertificates', component: () => import('../views/CompetitionCertificates.vue'), meta: { module: 'competition' } },
      { path: 'competitions/certificates/:id', name: 'CompetitionCertificateDetail', component: () => import('../views/CompetitionCertificates.vue'), meta: { module: 'competition' } },
      { path: 'rank', name: 'RankCenter', component: () => import('../views/RankCenter.vue'), meta: { module: 'competition' } },
      { path: 'rank/player/:userId', name: 'PublicProfile', component: () => import('../views/PublicProfile.vue'), meta: { module: 'competition' } },
      { path: 'teams', name: 'TeamCenter', component: () => import('../views/TeamCenter.vue'), meta: { module: 'competition' } },
      { path: 'study-profile', name: 'StudyProfile', component: () => import('../views/StudyProfile.vue'), meta: { module: 'competition' } },
      { path: 'achievements', name: 'Achievements', component: () => import('../views/Achievements.vue'), meta: { module: 'competition' } },

      // ── 征集悬赏模块 ──
      { path: 'bounties', name: 'BountyPlaza', component: () => import('../views/BountyPlaza.vue'), meta: { module: 'bounty' } },
      { path: 'bounties/publish', name: 'BountyPublish', component: () => import('../views/BountyPublish.vue'), meta: { module: 'bounty' } },
      { path: 'bounties/mine', name: 'BountyMine', component: () => import('../views/BountyMine.vue'), meta: { module: 'bounty' } },
      { path: 'bounties/wallet', name: 'BountyWallet', component: () => import('../views/BountyWallet.vue'), meta: { module: 'bounty' } },
      { path: 'bounties/leaderboard', name: 'BountyLeaderboard', component: () => import('../views/BountyLeaderboard.vue'), meta: { module: 'bounty' } },
      { path: 'bounties/:id', name: 'BountyDetail', component: () => import('../views/BountyDetail.vue'), meta: { module: 'bounty' } },

      // ── 自主学习模块 ──
      // v7.41 学习首页已并入今日学习：旧地址保留重定向，避免收藏链接 404
      { path: 'learning', redirect: '/learning/today', meta: { module: 'learning' } },
      { path: 'learning/dashboard', name: 'StudyDashboard', component: () => import('../views/StudyDashboard.vue'), meta: { module: 'learning' } },
      { path: 'learning/today', name: 'TodayStudy', component: () => import('../views/TodayStudy.vue'), meta: { module: 'learning' } },
      { path: 'learning/my-knowledge', name: 'MyKnowledge', component: () => import('../views/MyKnowledge.vue'), meta: { module: 'learning' } },
      { path: 'learning/certificates', name: 'Certificates', component: () => import('../views/CertificateView.vue'), meta: { module: 'learning' } },
      { path: 'learning/certificates/:kind/:id', name: 'CertificateDetail', component: () => import('../views/CertificateView.vue'), meta: { module: 'learning' } },
      // v7.19 证书广场：全站公开证书卡片墙（他人公开的那部分走脱敏视图，不展示编号与佐证）
      // v7.52 入口合并：广场并入「证书中心」的 ?tab=square 分区，旧地址保留重定向不 404
      { path: 'learning/cert-square', redirect: '/learning/certificates?tab=square', meta: { module: 'learning' } },
      { path: 'learning/paths', name: 'MajorPaths', component: () => import('../views/MajorPathsView.vue'), meta: { module: 'learning' } },
      // v7.21 学习规划仓：专业课程库 + 模板库，一键生成个人学习路径
      { path: 'learning/repository', name: 'PlanRepository', component: () => import('../views/PlanRepository.vue'), meta: { module: 'learning' } },
      { path: 'learning/paths/:id', name: 'PathDetail', component: () => import('../views/PathDetailView.vue'), meta: { module: 'learning' } },
      { path: 'learning/node/:nodeId', name: 'NodeLearn', component: () => import('../views/NodeLearnView.vue'), meta: { module: 'learning' } },
      // v7.49 知识图谱已结合进「我的知识点」第三视图；旧 /learning/graph 改 redirect（保留 path_id 等 query），历史深链不断
      { path: 'learning/graph', name: 'KnowledgeGraph', redirect: to => ({ path: '/learning/my-knowledge', query: { ...to.query, mode: 'graph' } }), meta: { module: 'learning' } },
      { path: 'learning/wrong', name: 'WrongNotebook', component: () => import('../views/WrongNotebook.vue'), meta: { module: 'learning' } },
      { path: 'learning/notes', name: 'StudyNotes', component: () => import('../views/StudyNotes.vue'), meta: { module: 'learning' } },
      // v7.19 学习心得：固定三段（感悟与收获 / 心得与总结 / 反思创造）+ 周期归档
      { path: 'learning/insights', name: 'StudyInsights', component: () => import('../views/StudyInsights.vue'), meta: { module: 'learning', insightKind: 'insight' } },
      // v7.26 学术论文：同一组件按七段模板承载，与心得共用 Markdown/附件/发布能力
      { path: 'learning/papers', name: 'StudyPapers', component: () => import('../views/StudyInsights.vue'), meta: { module: 'learning', insightKind: 'paper' } },
      // v6.6 代码笔记本（Jupyter 式持久 kernel 工作台）：无 id 为列表，带 id 为编辑/只读
      { path: 'learning/notebook', name: 'NotebookList', component: () => import('../views/NotebookWorkspace.vue'), meta: { module: 'learning' } },
      { path: 'learning/notebook/:id', name: 'NotebookDetail', component: () => import('../views/NotebookWorkspace.vue'), meta: { module: 'learning' } },
      { path: 'learning/practice', name: 'PracticeList', component: () => import('../views/PracticeList.vue'), meta: { module: 'learning' } },
      { path: 'learning/practice/:sessionId', name: 'PracticeDetail', component: () => import('../views/PracticeDetail.vue'), meta: { module: 'learning' } },
      { path: 'learning/plan', name: 'StudyPlan', component: () => import('../views/StudyPlan.vue'), meta: { module: 'learning' } },
      { path: 'learning/report', name: 'StudyReport', component: () => import('../views/StudyReport.vue'), meta: { module: 'learning' } },
      // 查看他人公开的学习报告（后端按 is_study_report_public 门控）
      { path: 'learning/report/:uid', name: 'StudyReportPublic', component: () => import('../views/StudyReport.vue'), meta: { module: 'learning' } },
      { path: 'learning/materials', name: 'MaterialLibrary', component: () => import('../views/MaterialLibrary.vue'), meta: { module: 'learning' } },
      // v7.65 结课归档：双门槛自动判定的结课课程 + 本程资料随课归集（挂在「资料空间」组下）
      { path: 'learning/completed-courses', name: 'CompletedCourses', component: () => import('../views/CompletedCourses.vue'), meta: { module: 'learning' } },
      // v7.44 学习广场已下线（公开资料浏览入口收敛回资料库，证书/心得入口已归入各自菜单）：旧地址重定向，收藏链接不 404
      { path: 'learning/explore', redirect: '/learning/materials', meta: { module: 'learning' } },
      { path: 'learning/user/:uid', name: 'LearningUserHome', component: () => import('../views/UserHome.vue'), meta: { module: 'learning' } },
      { path: 'learning/ai-governance', name: 'AiGovernance', component: () => import('../views/AiGovernance.vue'), meta: { module: 'learning', requiresTeacher: true } },

      // ── 作业练习模块（v5.0）──
      { path: 'homeworks/manage', name: 'HomeworkManage', component: () => import('../views/HomeworkManage.vue'), meta: { module: 'homework', requiresTeacher: true } },
      { path: 'homeworks/grading-workbench', name: 'HomeworkGradingWorkbench', component: () => import('../views/HomeworkGradingWorkbench.vue'), meta: { module: 'homework', requiresTeacher: true } },
      { path: 'homeworks/grading-scheme', name: 'HomeworkGradingScheme', component: () => import('../views/HomeworkGradingScheme.vue'), meta: { module: 'homework', requiresTeacher: true } },
      { path: 'homeworks/rubrics', name: 'HomeworkRubrics', component: () => import('../views/HomeworkRubrics.vue'), meta: { module: 'homework', requiresTeacher: true } },
      { path: 'homeworks/monitor', name: 'HomeworkMonitor', component: () => import('../views/HomeworkMonitor.vue'), meta: { module: 'homework', requiresTeacher: true } },
      { path: 'homeworks/analytics', name: 'HomeworkAnalytics', component: () => import('../views/HomeworkAnalytics.vue'), meta: { module: 'homework', requiresTeacher: true } },
      { path: 'homeworks/showcase', name: 'HomeworkShowcase', component: () => import('../views/HomeworkShowcase.vue'), meta: { module: 'homework' } },
      { path: 'homeworks/:id/grade', name: 'HomeworkGrade', component: () => import('../views/HomeworkGrade.vue'), meta: { module: 'homework', requiresTeacher: true } },
      { path: 'homeworks/my', name: 'HomeworkStudent', component: () => import('../views/HomeworkStudent.vue'), meta: { module: 'homework', requiresStudent: true } },
      { path: 'homeworks/dashboard', name: 'HomeworkDashboard', component: () => import('../views/HomeworkDashboard.vue'), meta: { module: 'homework', requiresStudent: true } },
      { path: 'homeworks/redo', name: 'HomeworkRedo', component: () => import('../views/HomeworkRedo.vue'), meta: { module: 'homework', requiresStudent: true } },
      { path: 'homeworks/peer-reviews', name: 'PeerReviewCenter', component: () => import('../views/PeerReviewCenter.vue'), meta: { module: 'homework', requiresStudent: true } },
      { path: 'homeworks/:id/take', name: 'HomeworkTake', component: () => import('../views/HomeworkTake.vue'), meta: { module: 'homework', requiresStudent: true } },

      // ── 社区中心模块（v5.29 论坛 MVP / v7.25 微博化动态）──
      { path: 'community', name: 'CommunityHome', component: () => import('../views/CommunityHome.vue'), meta: { module: 'community', public: true } },
      { path: 'community/forum', name: 'CommunityForum', component: () => import('../views/CommunityForum.vue'), meta: { module: 'community', public: true } },
      { path: 'community/moment/:id', name: 'CommunityMomentDetail', component: () => import('../views/CommunityMomentDetail.vue'), meta: { module: 'community', public: true } },
      { path: 'community/topic/:id', name: 'CommunityTopic', component: () => import('../views/CommunityTopic.vue'), meta: { module: 'community', public: true } },
      { path: 'community/messages', name: 'CommunityMessages', component: () => import('../views/CommunityMessages.vue'), meta: { module: 'community' } },
      { path: 'community/new', name: 'CommunityNewPost', component: () => import('../views/CommunityNewPost.vue'), meta: { module: 'community' } },
      { path: 'community/favorites', name: 'CommunityFavorites', component: () => import('../views/CommunityFavorites.vue'), meta: { module: 'community' } },
      { path: 'community/notifications', name: 'CommunityNotifications', component: () => import('../views/CommunityNotifications.vue'), meta: { module: 'community' } },
      { path: 'community/reports', name: 'CommunityReports', component: () => import('../views/CommunityReports.vue'), meta: { module: 'community', requiresTeacher: true } },
      { path: 'community/admin', name: 'CommunityAdmin', component: () => import('../views/CommunityAdmin.vue'), meta: { module: 'community', requiresTeacher: true } },
      { path: 'community/users/:id', name: 'CommunityUserProfile', component: () => import('../views/CommunityUserProfile.vue'), meta: { module: 'community', public: true } },
      { path: 'community/:id', name: 'CommunityPostDetail', component: () => import('../views/CommunityPostDetail.vue'), meta: { module: 'community', public: true } },
    ]
  },

  // ── 全屏答题/批改页（不套 Layout）──
  { path: '/pk/take/:battleId', name: 'PkTake', component: () => import('../views/PkTake.vue') },
  { path: '/competition/take/:compId', name: 'CompetitionTake', component: () => import('../views/CompetitionTake.vue') },
  { path: '/exam/take/:examId', name: 'ExamTake', component: () => import('../views/ExamTake.vue') },
  { path: '/results/:id', name: 'ResultDetail', component: () => import('../views/ResultDetail.vue') },
  { path: '/grading/:examId/:studentId', name: 'Grading', component: () => import('../views/GradingPage.vue'), meta: { requiresTeacher: true } },

  // ── 404 兜底（vue-router 4 的 catch-all 路由）──
  // 注：必须放在路由表末尾；pathMatch(.*)* 匹配所有未命中的路径
  { path: '/:pathMatch(.*)*', name: 'NotFound', component: () => import('../views/NotFound.vue') }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

router.beforeEach((to, from, next) => {
  const auth = useAuthStore()
  const role = auth.user?.role
  const isTeacher = role === 'teacher'
  const isStudent = role === 'student'

  // 1) 公开页：直接放行
  if (to.meta.public) {
    // 已登录用户访问登录/注册页：跳 Portal 避免重复登录
    if (auth.token && (to.path === '/login' || to.path === '/register')) {
      return next('/portal')
    }
    return next()
  }

  // 2) 未登录访问受保护页：回 Home，并带 redirect 参数供登录后跳回
  if (!auth.token) {
    return next({ path: '/home', query: { redirect: to.fullPath } })
  }

  // 3) 角色级保护：教师专属 / 学生专属
  if (to.meta.requiresTeacher && !isTeacher) {
    ElMessage.warning('该页面仅教师可访问')
    return next('/portal')
  }
  if (to.meta.requiresStudent && !isStudent) {
    ElMessage.warning('该页面仅学生可访问')
    return next('/portal')
  }

  // 4) 其他登录后路由：放行
  next()
})

// v7.8 会话级记忆：记录每次访问的模块路径（除登录/注册/Portal/Home 这些"框架页"）
// sessionStorage 关浏览器自动清空 → 下次开浏览器访问 / 时回 Portal 门户
router.afterEach((to) => {
  try {
    const skip = ['/', '/portal', '/home', '/login', '/register']
    if (!skip.includes(to.path) && !to.meta.public) {
      sessionStorage.setItem('lastModule', to.fullPath)
    }
  } catch (e) { /* sessionStorage 不可用时静默降级 */ }
})

export default router
