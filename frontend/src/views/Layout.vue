<template>
  <div class="layout-wrapper">
    <aside class="sidebar" :class="{ collapsed: isCollapsed }">
      <div class="sidebar-header">
        <div class="brand" @click="goPortal">
          <div class="brand-icon">
            <el-icon :size="28"><School /></el-icon>
          </div>
          <span v-if="!isCollapsed" class="brand-text">{{ brandName }}</span>
        </div>
        <el-button
          class="collapse-btn"
          text
          @click="isCollapsed = !isCollapsed"
        >
          <el-icon :size="18"><Fold v-if="!isCollapsed" /><Expand v-else /></el-icon>
        </el-button>
      </div>

      <div class="sidebar-menu">
        <div class="module-switch" @click="goPortal">
          <div class="menu-icon">
            <el-icon :size="20"><Grid /></el-icon>
          </div>
          <span v-if="!isCollapsed" class="menu-text">切换模块</span>
          <div v-if="isCollapsed" class="menu-tooltip">切换模块</div>
        </div>
        <div v-if="!isCollapsed" class="module-divider"></div>
        <!-- 普通项（无子菜单）：行为与改造前一致 -->
        <template v-for="item in menuItems" :key="item.key || item.path">
          <div
            v-if="!item.children"
            class="menu-item"
            :class="{ active: isChildActive(item.path) }"
            @click="$router.push(item.path)"
          >
            <div class="menu-icon">
              <el-icon :size="20">
                <component :is="item.icon" />
              </el-icon>
            </div>
            <span v-if="!isCollapsed" class="menu-text">{{ item.label }}</span>
            <div v-if="!isCollapsed && item.badge" class="menu-badge">{{ item.badge }}</div>
            <div v-if="isCollapsed" class="menu-tooltip">{{ item.label }}</div>
          </div>

          <!-- 分组项：展开态手风琴，收起态 hover 浮层 -->
          <div v-else class="menu-group">
            <!-- 收起态：只剩图标，子项放进浮层，避免被 sidebar-menu 的 overflow 裁掉 -->
            <el-popover
              v-if="isCollapsed"
              placement="right-start"
              :width="176"
              trigger="hover"
              :show-arrow="false"
              :offset="16"
              popper-class="sidebar-flyout"
            >
              <template #reference>
                <div
                  class="menu-item menu-parent"
                  :class="{ active: isGroupActive(item) }"
                  @click="onParentClick(item)"
                >
                  <div class="menu-icon">
                    <el-icon :size="20">
                      <component :is="item.icon" />
                    </el-icon>
                  </div>
                </div>
              </template>
              <div class="flyout-list">
                <div class="flyout-title">{{ item.label }}</div>
                <div
                  v-for="child in item.children"
                  :key="child.path"
                  class="flyout-item"
                  :class="{ active: isChildActive(child.path) }"
                  @click="$router.push(child.path)"
                >
                  {{ child.label }}
                </div>
              </div>
            </el-popover>

            <!-- 展开态：父项 + 箭头，点击箭头只做展开/收起 -->
            <div
              v-else
              class="menu-item menu-parent"
              :class="{ active: isGroupActive(item), expanded: expandedGroup === item.key }"
              @click="onParentClick(item)"
            >
              <div class="menu-icon">
                <el-icon :size="20">
                  <component :is="item.icon" />
                </el-icon>
              </div>
              <span class="menu-text">{{ item.label }}</span>
              <div v-if="item.badge" class="menu-badge">{{ item.badge }}</div>
              <el-icon class="menu-arrow" :size="13">
                <ArrowDown />
              </el-icon>
            </div>

            <div v-if="!isCollapsed" class="submenu" :class="{ open: expandedGroup === item.key }">
              <div
                v-for="child in item.children"
                :key="child.path"
                class="submenu-item"
                :class="{ active: isChildActive(child.path) }"
                @click.stop="$router.push(child.path)"
              >
                <span class="submenu-text">{{ child.label }}</span>
                <span v-if="child.badge" class="menu-badge">{{ child.badge }}</span>
              </div>
            </div>
          </div>
        </template>
      </div>

      <div class="sidebar-footer">
        <div class="user-card">
          <el-avatar :size="36" class="user-avatar">
            {{ auth.user?.username?.charAt(0)?.toUpperCase() }}
          </el-avatar>
          <div v-if="!isCollapsed" class="user-info">
            <div class="user-name">{{ auth.user?.username }}</div>
            <div class="user-role">{{ auth.user?.role === 'teacher' ? '教师' : '学生' }}</div>
          </div>
        </div>
      </div>
    </aside>

    <main class="main-content">
      <header class="top-header">
        <div class="breadcrumb" @click="goPortal">
          <el-icon :size="16" class="breadcrumb-icon"><HomeFilled /></el-icon>
          <span class="breadcrumb-text">{{ currentPageName }}</span>
        </div>
        <div class="header-actions">
          <el-dropdown trigger="click" class="action-item" @command="handleNotificationCommand">
            <div class="notification-btn">
              <el-icon :size="20"><Bell /></el-icon>
              <span v-if="unreadCount" class="notification-badge">{{ unreadCount }}</span>
            </div>
            <template #dropdown>
              <el-dropdown-menu style="width: 340px; padding: 0;">
                <div class="notification-header">
                  <span class="notification-title">通知消息</span>
                  <span class="notification-clear" @click.stop="markAllAsRead">全部已读</span>
                  <span class="notification-clear ml-2" @click.stop="clearAllNotifications">清空全部</span>
                </div>
                <div v-if="notifications.length" class="notification-list">
                  <div 
                    v-for="item in notifications" 
                    :key="item.id" 
                    class="notification-item"
                    :class="{ read: item.read }"
                    @click="handleNotificationClick(item)"
                  >
                    <div :class="['notification-icon', item.type]">
                      <el-icon :size="16"><Check v-if="item.type === 'success'" /><Warning v-else-if="item.type === 'warning'" /><InfoFilled v-else /></el-icon>
                    </div>
                    <div class="notification-content">
                      <div class="notification-title">{{ item.title }}</div>
                      <div v-if="item.content" class="notification-desc">{{ item.content }}</div>
                      <div class="notification-time">{{ item.time_ago }}</div>
                    </div>
                    <div class="notification-delete" @click.stop="deleteNotification(item)">
                      <el-icon :size="14"><Close /></el-icon>
                    </div>
                  </div>
                </div>
                <div v-else class="notification-empty">
                  <el-icon :size="32" class="empty-bell"><Bell /></el-icon>
                  <p>暂无通知消息</p>
                </div>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <el-button 
            text 
            circle 
            class="theme-toggle"
            :title="theme.isDark ? '切换到亮色模式' : '切换到暗色模式'"
            @click="theme.toggleTheme"
          >
            <el-icon :size="20"><Sunny v-if="theme.isDark" /><Moon v-else /></el-icon>
          </el-button>
          <el-dropdown @command="handleCommand">
            <div class="user-dropdown">
              <el-avatar :size="32" class="avatar-gradient">
                {{ auth.user?.username?.charAt(0)?.toUpperCase() }}
              </el-avatar>
              <span v-if="!isMobile" class="dropdown-name">{{ auth.user?.username }}</span>
              <el-icon><ArrowDown /></el-icon>
            </div>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="profile">
                  <el-icon><User /></el-icon>个人资料
                </el-dropdown-item>
                <el-dropdown-item command="settings">
                  <el-icon><Setting /></el-icon>系统设置
                </el-dropdown-item>
                <el-dropdown-item divided command="logout">
                  <el-icon><SwitchButton /></el-icon>退出登录
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <div class="page-content">
        <router-view v-slot="{ Component }">
          <transition name="fade-slide" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </div>
    </main>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { useThemeStore } from '../stores/theme'
import { ElMessage, ElNotification } from 'element-plus'
import { getSocket, joinUserRoom, leaveUserRoom } from '../utils/socket'
import {
  Document, Collection, HomeFilled, Bell, User, Setting,
  SwitchButton, ArrowDown, School, Fold, Expand, Grid,
  Star, Calendar, VideoPlay, TrendCharts, Medal, Trophy, Lightning,
  Sunny, Moon, Check, Warning, InfoFilled,
  Money, EditPen, Tickets, Close, Reading, Connection, Notebook, Memo, ChatDotRound, ChatLineSquare, Message, Compass
} from '@element-plus/icons-vue'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const theme = useThemeStore()
const isCollapsed = ref(false)
const isMobile = ref(false)

const checkMobile = () => {
  isMobile.value = window.innerWidth < 768
  if (isMobile.value) {
    isCollapsed.value = true
  }
}

onMounted(() => {
  checkMobile()
  window.addEventListener('resize', checkMobile)
  // 当前路由不属于任何分组时（如 /learning/user/:uid 个人主页），恢复上次展开的分组
  if (!expandedGroup.value) {
    try {
      const saved = localStorage.getItem(EXPAND_STORAGE_KEY)
      if (saved) expandedGroup.value = saved
    } catch (e) { /* 隐私模式下忽略 */ }
  }
})

onUnmounted(() => {
  window.removeEventListener('resize', checkMobile)
})

const notifications = ref([])
const notificationPolling = ref(null)

// 通知接口已改为 JWT 鉴权（身份取自 token，不再信任 user_id 参数）
const authFetch = (url, options = {}) => {
  const token = localStorage.getItem('token')
  return fetch(url, {
    ...options,
    credentials: 'include',
    headers: {
      ...(options.headers || {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {})
    }
  })
}

const unreadCount = ref(0)             // 角标以服务端计数为真值，推送/标记乐观更新，轮询对账纠偏
const lastListUnread = ref(null)       // 上次对账时的服务端未读数，仅在变化时才拉全量列表

// 统一安全解析：后端重启/热重载或 Vite 代理断开时可能回「空体」响应，
// 直接 response.json() 会抛 SyntaxError: Unexpected end of JSON input。空体或非 2xx 一律当瞬时失败
const readJson = async (response) => {
  const raw = await response.text()
  if (!response.ok || !raw) return null
  try { return JSON.parse(raw) } catch (e) { return null }
}

const fetchNotifications = async () => {
  if (!auth.user) return

  try {
    const response = await authFetch('/api/notifications')
    const data = await readJson(response)
    if (!data) return
    notifications.value = data.notifications || []
  } catch (error) {
    console.error('获取通知失败:', error)
  }
}

const markAsRead = async (notificationId) => {
  try {
    await authFetch(`/api/notifications/${notificationId}/read`, {
      method: 'PUT'
    })
    const notification = notifications.value.find(n => n.id === notificationId)
    if (notification && !notification.read) {
      notification.read = true
      unreadCount.value = Math.max(0, unreadCount.value - 1)
      if (lastListUnread.value != null) lastListUnread.value = Math.max(0, lastListUnread.value - 1)
    }
  } catch (error) {
    console.error('标记已读失败:', error)
  }
}

const markAllAsRead = async () => {
  if (!auth.user) return

  try {
    await authFetch('/api/notifications/read_all', {
      method: 'PUT',
    })
    notifications.value.forEach(n => n.read = true)
    unreadCount.value = 0
    lastListUnread.value = 0
    ElMessage.success('所有通知已标记为已读')
  } catch (error) {
    console.error('标记全部已读失败:', error)
  }
}

const clearAllNotifications = async () => {
  if (!auth.user) return

  try {
    await authFetch('/api/notifications/clear_all', {
      method: 'DELETE'
    })
    notifications.value = []
    unreadCount.value = 0
    lastListUnread.value = 0
    ElMessage.success('已清空所有通知')
  } catch (error) {
    console.error('清空通知失败:', error)
  }
}

const deleteNotification = async (notification) => {
  try {
    await authFetch(`/api/notifications/${notification.id}`, {
      method: 'DELETE'
    })
    if (!notification.read) {
      unreadCount.value = Math.max(0, unreadCount.value - 1)
      if (lastListUnread.value != null) lastListUnread.value = Math.max(0, lastListUnread.value - 1)
    }
    notifications.value = notifications.value.filter(n => n.id !== notification.id)
  } catch (error) {
    console.error('删除通知失败:', error)
  }
}

const handleNotificationClick = async (notification) => {
  await markAsRead(notification.id)
  
  if (notification.related_type === 'exam') {
    // v6.1 直达考试详情页（新建 exams/:id；非创建教师/未被邀请学生由 API 403 拦截）
    router.push(`/exams/${notification.related_id}`)
  } else if (notification.related_type === 'result') {
    // v6.2 成绩类通知直达成绩详情（related_id 即 Result.id，非本人由 API /api/results/:id 鉴权拦截）
    router.push(`/results/${notification.related_id}`)
  } else if (notification.related_type === 'homework') {
    // 作业通知：学生直奔作答页，教师去批改页
    router.push(auth.user?.role === 'teacher'
      ? `/homeworks/${notification.related_id}/grade`
      : `/homeworks/${notification.related_id}/take`)
  } else if (notification.related_type === 'bounty') {
    // v6.2 悬赏类通知：直达悬赏详情（非发布者/不在定向名单由 API 403 拦截）
    router.push(`/bounties/${notification.related_id}`)
  } else if (notification.related_type === 'competition') {
    // v6.2 竞赛类通知（开赛提醒/受限/讨论回复）：直达该竞赛榜单，对 timed/project/ds 三型均为通用落地页
    router.push(`/competitions/${notification.related_id}/leaderboard`)
  } else if (notification.related_type === 'competition_cert') {
    // v6.2 赛季证书通知：直达证书详情（related_id 即 CompetitionCertificate.id）
    router.push(`/competitions/certificates/${notification.related_id}`)
  } else if (notification.related_type === 'certificate') {
    // v6.4 社会/第三方证书核验结果通知：直达证书中心该证书详情（related_id 即 UserCertificate.id）
    router.push(`/learning/certificates/social/${notification.related_id}`)
  } else if (notification.related_type === 'question') {
    // AI 出题完成通知：直达题库页（不针对单题，生成的是批量新题）
    router.push('/questions')
  } else if (notification.related_type === 'community_post') {
    // v7.19 证书/心得分享到社区的回执：直达那篇帖（帖子详情公开可读，不需要再绕一层）
    router.push(notification.related_id ? `/community/${notification.related_id}` : '/community')
  } else if (notification.related_type === 'material') {
    // v7.9 批量讲义完成通知：直达我的资料库（一批多份，不针对单份）；
    // v7.18 单份生成完成的通知带 related_id，直接打开那一份
    router.push(notification.related_id
      ? `/learning/materials?material=${notification.related_id}`
      : '/learning/materials')
  } else if (notification.related_type === 'plan') {
    // v7.18 需求 a：学习规划应用成功的通知直达该计划（深链定位高亮，不丢回卡片海）
    router.push(notification.related_id
      ? `/learning/plan?plan=${notification.related_id}`
      : '/learning/plan')
  }
}

const handleNotificationCommand = () => {}

const startNotificationPolling = () => {
  if (notificationPolling.value) {
    clearInterval(notificationPolling.value)
  }
  // 定时器仍 30s 一拍，但 tick 内部按连接状态/页面可见性决定是否真正发请求
  notificationPolling.value = setInterval(pollTick, 30000)
}

// 对账：只取未读数（单列 COUNT），仅在数值变化时拉全量列表；旧逻辑每 30s 全量拉列表
// 单飞护栏：挂载/回到前台/socket 重连可能在同一秒内触发多次，重叠请求只留最新一次，
// 避免自己把前一个请求顶掉后在控制台留下 net::ERR_ABORTED
let syncingUnread = false
const syncUnread = async (force = false) => {
  if (syncingUnread) return
  syncingUnread = true
  try {
    const response = await authFetch('/api/notifications/unread')
    const data = await readJson(response)
    if (!data) return
    const serverUnread = data.unread_count ?? 0
    unreadCount.value = serverUnread
    if (force || serverUnread !== lastListUnread.value) {
      lastListUnread.value = serverUnread
      await fetchNotifications()
    }
  } catch (error) {
    // 网络瞬断/页面跳转中止(ERR_ABORTED / Failed to fetch)属正常噪声,静默即可;30s 后会自动重试对账
    if (error instanceof TypeError) return
    console.error('未读数对账失败:', error)
  } finally {
    syncingUnread = false
  }
}

// 推送链路在线时 5 分钟对账一次即可（实时性由 new_notification 保证）；
// 断线退回 30s 对账；后台标签页直接跳过，回到前台立即补一次
const RECONCILE_ONLINE_MS = 300000
const RECONCILE_OFFLINE_MS = 30000
let reconcileTs = 0
const pollTick = () => {
  // token 缺失说明会话已结束（他处登出/改密会吊销全部 token），不再发无凭证请求
  if (!auth.user || !auth.token || document.hidden) return
  let connected = false
  try { connected = getSocket().connected } catch (e) { /* socket 不可用则纯对账模式 */ }
  const now = Date.now()
  if (now - reconcileTs < (connected ? RECONCILE_ONLINE_MS : RECONCILE_OFFLINE_MS)) return
  reconcileTs = now
  syncUnread()
}

const onVisibilityChange = () => {
  if (!document.hidden) {
    reconcileTs = 0
    pollTick()
  }
}

const stopNotificationPolling = () => {
  if (notificationPolling.value) {
    clearInterval(notificationPolling.value)
    notificationPolling.value = null
  }
}

onMounted(() => {
  checkMobile()
  window.addEventListener('resize', checkMobile)
  if (auth.user) {
    syncUnread(true)
    startNotificationPolling()
    setupRealtimeProfile()
    document.addEventListener('visibilitychange', onVisibilityChange)
  }
})

// ── 个人实时推送：段位/积分/勋章变化 toast（Socket.IO 不可用时静默，仅影响提示）──
const setupRealtimeProfile = () => {
  try {
    joinUserRoom(auth.user.id, auth.token)
    const socket = getSocket()
    socket.on('profile_update', (data) => {
      if (data.tier_changed) {
        ElNotification({
          title: '段位变化',
          message: `段位 ${data.old_tier} → ${data.tier}（${data.points} 分）`,
          type: data.points > (data.old_points ?? 0) ? 'success' : 'info',
        })
      } else {
        ElMessage.info(`竞技积分 +${data.gained}，当前 ${data.points} 分`)
      }
    })
    socket.on('badge_granted', (badge) => {
      ElNotification({
        title: `获得勋章：${badge.name}`,
        message: badge.description,
        type: 'success',
      })
    })
    // 新站内通知实时推送：即时入列更新角标 + 弹提示（点击跳转），轮询仍作兜底对账
    socket.on('new_notification', (data) => {
      if (!data || data.id == null) return
      if (notifications.value.some(n => n.id === data.id)) return
      notifications.value.unshift(data)
      if (!data.read) {
        unreadCount.value += 1
        if (lastListUnread.value != null) lastListUnread.value += 1
      }
      const map = { success: 'success', error: 'error', warning: 'warning' }
      ElNotification({
        title: data.title || '新消息',
        message: data.content || '',
        type: map[data.type] || 'info',
        duration: 4000,
        onClick: () => handleNotificationClick(data),
      })
    })
  } catch (e) {
    console.warn('实时推送连接失败，已降级:', e)
  }
}

const teardownRealtimeProfile = () => {
  if (!auth.user) return
  try {
    const socket = getSocket()
    socket.off('profile_update')
    socket.off('badge_granted')
    socket.off('new_notification')
    leaveUserRoom(auth.user.id)
  } catch (e) { /* 忽略 */ }
}

onUnmounted(() => {
  window.removeEventListener('resize', checkMobile)
  document.removeEventListener('visibilitychange', onVisibilityChange)
  stopNotificationPolling()
  teardownRealtimeProfile()
})

const iconMap = {
  Document, Collection, HomeFilled, Bell, User, Setting,
  SwitchButton, ArrowDown, School, Fold, Expand, Grid,
  Star, Calendar, VideoPlay, TrendCharts, Medal, Trophy, Lightning,
  Money, EditPen, Tickets, Reading, Connection, Notebook, Memo, Warning, ChatDotRound, ChatLineSquare, Message, Compass
}

// 自主学习侧边栏：原本 18 个页面平铺太长，压缩为分组手风琴呈现（同时只开一组），父项点击只负责展开/收起，跳转一律由子项触发；
// 侧边栏收起时用浮层列出子项。
// 新增页面请归到对应分组的 children，不要再平铺回顶层。
// v7.40 瘦身：学习首页已并入今日学习（模块导航在页面底部）。
// v7.44 整合：证书归入「学习成果」（成果 = 心得 / 论文 / 证书同一心智）；学习广场（公开资料浏览页）下线。
// v7.49 归档：规划组收敛为两子项——学习规划仓（页内含 AI 主题规划向导入口）+ 专业路径；
// 学习计划移到「学习动态」组；AI 主题规划（/learning/dashboard）不再单列一级入口，改由学习规划仓页内按钮进入。
// v7.49 知识库：知识图谱（/learning/graph）结合进「我的知识点」第三视图，我的知识点（含图谱）并入「学习动态」，知识库组仅留资料库。
// v7.52 成果组收敛为三项：我的证书 + 证书广场 合并为「证书中心」（页内 ?tab=square 分区切换）。
// v7.53 本组改名「资料空间」（用户指定）：v7.49 图谱与知识点挪走后就剩「资料库」一个独子，
// 原 label「知识库」还容易被读成同名的「我的知识库」页（该页在「学习动态」组里叫「我的知识点」）。
// 只改用户可见 label，key/path 一律不动——key 是手风琴展开态的标识，改了会让收起状态错乱。
const learningGroups = [
  {
    key: 'plan', label: '学习规划', icon: iconMap.Compass,
    children: [
      { path: '/learning/repository', label: '学习规划仓' },
      { path: '/learning/paths', label: '专业路径' },
    ]
  },
  {
    key: 'overview', label: '学习动态', icon: iconMap.Reading,
    children: [
      { path: '/learning/today', label: '今日学习' },
      { path: '/learning/plan', label: '学习计划' },
      { path: '/learning/my-knowledge', label: '我的知识点' },
      { path: '/learning/report', label: '学习报告' },
    ]
  },
  {
    key: 'knowledge', label: '资料空间', icon: iconMap.Collection,
    children: [
      { path: '/learning/materials', label: '资料库' },
      // v7.65 结课归档：学完且及格的专业课程自动列入，本程资料随课归集
      { path: '/learning/completed-courses', label: '结课归档' },
    ]
  },
  {
    key: 'practice', label: '练习', icon: iconMap.EditPen,
    children: [
      { path: '/learning/practice', label: '自由刷题' },
      { path: '/learning/wrong', label: '错题本' },
    ]
  },
  {
    key: 'notes', label: '我的笔记', icon: iconMap.Notebook,
    children: [
      { path: '/learning/notes', label: '学习笔记' },
      { path: '/learning/notebook', label: '代码笔记本' },
    ]
  },
  {
    key: 'achievements', label: '学习成果', icon: iconMap.TrendCharts,
    children: [
      { path: '/learning/insights', label: '学习心得' },
      { path: '/learning/papers', label: '学术论文' },
      // v7.52 入口合并：「我的证书」与「证书广场」本就是同一堆证书的两个视角（自己的/别人公开的），
      // 分两行会让侧栏看起来还有两个不相干的功能；现收成一个「证书中心」，页内分区切换
      { path: '/learning/certificates', label: '证书中心' },
    ]
  },
]

const learningMenus = {
  teacher: [
    ...learningGroups,
    { path: '/learning/ai-governance', label: 'AI 治理', icon: iconMap.Setting },
  ],
  student: [...learningGroups]
}

// 按模块分组的菜单：与路由 meta.module 对应，新增模块只需在此加分组
const moduleMenus = {
  exam: {
    teacher: [
      { path: '/questions', label: '题库管理', icon: iconMap.Document },
      { path: '/majors', label: '专业管理', icon: iconMap.Collection },
      { path: '/ai-generate', label: 'AI出题', icon: iconMap.Star },
      { path: '/exams', label: '考试管理', icon: iconMap.Calendar },
      { path: '/results', label: '成绩管理', icon: iconMap.TrendCharts },
      { path: '/results/analysis', label: '成绩分析', icon: iconMap.Medal },
      { path: '/gradebook', label: '课程成绩册', icon: iconMap.Tickets },
    ],
    student: [
      { path: '/student', label: '我的考试', icon: iconMap.VideoPlay },
      { path: '/results', label: '成绩查询', icon: iconMap.Medal },
      { path: '/gradebook', label: '我的成绩册', icon: iconMap.Tickets },
    ]
  },
  competition: {
    teacher: [
      { path: '/competitions', label: '竞赛管理', icon: iconMap.Trophy },
      { path: '/competitions/series', label: '系列赛', icon: iconMap.Connection },
      { path: '/teams', label: '战队管理', icon: iconMap.User },
      { path: '/study-profile', label: '学情画像', icon: iconMap.TrendCharts },
      { path: '/achievements', label: '我的成就', icon: iconMap.Trophy },
    ],
    student: [
      { path: '/competitions', label: '竞赛广场', icon: iconMap.Trophy },
      { path: '/competitions/pk', label: 'PK对战', icon: iconMap.Lightning },
      { path: '/competitions/series', label: '系列赛', icon: iconMap.Connection },
      { path: '/rank', label: '我的段位', icon: iconMap.Medal },
      { path: '/teams', label: '战队', icon: iconMap.User },
      { path: '/study-profile', label: '学情画像', icon: iconMap.TrendCharts },
      { path: '/achievements', label: '我的成就', icon: iconMap.Trophy },
    ]
  },
  bounty: {
    teacher: [
      { path: '/bounties', label: '悬赏大厅', icon: iconMap.Money },
      { path: '/bounties/publish', label: '发布悬赏', icon: iconMap.EditPen },
      { path: '/bounties/mine', label: '我的悬赏', icon: iconMap.Tickets },
    ],
    student: [
      { path: '/bounties', label: '悬赏大厅', icon: iconMap.Money },
      { path: '/bounties/publish', label: '发布悬赏', icon: iconMap.EditPen },
      { path: '/bounties/mine', label: '我的悬赏', icon: iconMap.Tickets },
    ]
  },
  // 自主学习见上方 learningMenus（6 分组 + 2 独立入口）
  learning: learningMenus,
  homework: {
    teacher: [
      { path: '/homeworks/manage', label: '作业管理', icon: iconMap.Notebook },
      { path: '/homeworks/grading-workbench', label: '批改工作台', icon: iconMap.EditPen },
      { path: '/homeworks/grading-scheme', label: '评分制', icon: iconMap.Medal },
      { path: '/homeworks/rubrics', label: '评分量规', icon: iconMap.Memo },
      { path: '/homeworks/monitor', label: '防作弊监测', icon: iconMap.Warning },
      { path: '/homeworks/analytics', label: '学情分析', icon: iconMap.TrendCharts },
      { path: '/homeworks/showcase', label: '优秀展示', icon: iconMap.Trophy },
    ],
    student: [
      { path: '/homeworks/my', label: '我的作业', icon: iconMap.Notebook },
      { path: '/homeworks/dashboard', label: '作业中心', icon: iconMap.Reading },
      { path: '/homeworks/redo', label: '待订正', icon: iconMap.EditPen },
      { path: '/homeworks/showcase', label: '作业展示墙', icon: iconMap.Trophy },
    ]
  },
  community: {
    teacher: [
      { path: '/community', label: '社区动态', icon: iconMap.ChatDotRound },
      { path: '/community/forum', label: '论坛', icon: iconMap.ChatLineSquare },
      { path: '/community/messages', label: '私信', icon: iconMap.Message },
      { path: '/community/favorites', label: '我的收藏', icon: iconMap.Star },
      { path: '/community/notifications', label: '消息中心', icon: iconMap.Bell },
      { path: '/community/reports', label: '举报管理', icon: iconMap.Warning },
      { path: '/community/admin', label: '社区管理', icon: iconMap.Setting },
    ],
    student: [
      { path: '/community', label: '社区动态', icon: iconMap.ChatDotRound },
      { path: '/community/forum', label: '论坛', icon: iconMap.ChatLineSquare },
      { path: '/community/messages', label: '私信', icon: iconMap.Message },
      { path: '/community/favorites', label: '我的收藏', icon: iconMap.Star },
      { path: '/community/notifications', label: '消息中心', icon: iconMap.Bell },
    ]
  }
}

const currentModule = computed(() => route.meta?.module || 'exam')

// 侧边栏品牌名随当前模块动态切换（与 Portal 模块卡片命名一致）
const moduleBrandNames = {
  exam: '在线考试',
  competition: '答题竞赛',
  bounty: '征集悬赏',
  learning: '自我学习',
  homework: '作业练习',
  community: '社区中心'
}
const brandName = computed(() => moduleBrandNames[currentModule.value] || '为学空间')

const menuItems = computed(() => {
  const role = auth.user?.role === 'teacher' ? 'teacher' : 'student'
  return moduleMenus[currentModule.value]?.[role] || []
})

const currentPageName = computed(() => {
  const items = menuItems.value
  if (!Array.isArray(items)) return '首页'
  const p = activePath.value
  if (!p) return '首页'
  for (const item of items) {
    if (item.path === p) return item.label
    const child = (item.children || []).find(c => c.path === p)
    if (child) return child.label
  }
  return '首页'
})

// 当前高亮路径：在全部菜单路径中取「最长匹配」。
// 不能直接用 route.path === item.path，否则 /learning/report/5 这类详情页匹配不上，
// 且 /learning 会吞掉 /learning/today 等所有子页面。
const activePath = computed(() => {
  const paths = []
  menuItems.value.forEach(item => {
    if (item.path) paths.push(item.path)
    ;(item.children || []).forEach(c => paths.push(c.path))
  })
  const hit = paths
    .filter(p => route.path === p || route.path.startsWith(p + '/'))
    .sort((a, b) => b.length - a.length)[0]
  return hit || ''
})

const isChildActive = (path) => !!path && activePath.value === path
const isGroupActive = (item) => !!(item.children && item.children.some(c => activePath.value === c.path))

// 手风琴：同时只展开一个分组；记住上次展开项，跨刷新保持
const EXPAND_STORAGE_KEY = 'sidebar_expanded_group'
const expandedGroup = ref(null)

const onParentClick = (item) => {
  // 收起态看不到子项：点击先展开侧边栏并打开该组，不做跳转
  if (isCollapsed.value) {
    isCollapsed.value = false
    expandedGroup.value = item.key
  } else {
    // 展开态：父项只负责展开/收起，页面跳转一律交给子项
    expandedGroup.value = expandedGroup.value === item.key ? null : item.key
  }
  try {
    if (expandedGroup.value) localStorage.setItem(EXPAND_STORAGE_KEY, expandedGroup.value)
  } catch (e) { /* 隐私模式下忽略 */ }
}

watch(
  () => [route.path, currentModule.value],
  () => {
    const group = menuItems.value.find(i => i.children && i.children.some(c => activePath.value === c.path))
    if (group) {
      expandedGroup.value = group.key
      try { localStorage.setItem(EXPAND_STORAGE_KEY, group.key) } catch (e) { /* 隐私模式下忽略 */ }
    }
  },
  { immediate: true }
)

const handleCommand = (cmd) => {
  if (cmd === 'logout') {
    auth.logout()
    ElMessage.success('已安全退出')
    router.push('/home')
  } else if (cmd === 'profile') {
    router.push('/profile')
  } else if (cmd === 'settings') {
    router.push('/settings')
  }
}

const goPortal = () => {
  router.push('/portal')
}
</script>

<style scoped>
.layout-wrapper {
  display: flex;
  height: 100vh;
  background: var(--bg-secondary);
}

.sidebar {
  width: 260px;
  background: var(--bg-sidebar);
  display: flex;
  flex-direction: column;
  transition: width 0.35s cubic-bezier(0.4, 0, 0.2, 1);
  position: relative;
  z-index: 100;
  box-shadow: 4px 0 20px rgba(0, 0, 0, 0.1);
}

.sidebar.collapsed {
  width: 72px;
}

.sidebar-header {
  padding: 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}

.brand {
  display: flex;
  align-items: center;
  gap: 14px;
  cursor: pointer;
}

.brand-icon {
  width: 48px;
  height: 48px;
  background: linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%);
  border-radius: 14px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: white;
  flex-shrink: 0;
  box-shadow: 0 4px 15px rgba(99, 102, 241, 0.4);
}

.brand-text {
  color: white;
  font-size: 22px;
  font-weight: 700;
  white-space: nowrap;
  letter-spacing: 0.5px;
}

.collapse-btn {
  color: rgba(255, 255, 255, 0.5);
  padding: 10px;
  border-radius: 10px;
  transition: all 0.2s ease;
}

.collapse-btn:hover {
  color: white;
  background: rgba(255, 255, 255, 0.1);
}

.sidebar-menu {
  flex: 1;
  /* 菜单项多的模块（如自主学习 14 项）超出视口高度时内部滚动：
     不设 min-height:0 则 flex 子项不收缩，overflow 形同虚设，
     溢出项会直接画到页面背景上形成“鬼影”文字 */
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  scrollbar-width: thin;
  scrollbar-color: rgba(148, 163, 184, 0.35) transparent;
  padding: 20px 14px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.sidebar-menu::-webkit-scrollbar {
  width: 6px;
}

.sidebar-menu::-webkit-scrollbar-thumb {
  background: rgba(148, 163, 184, 0.35);
  border-radius: 3px;
}

.sidebar-menu::-webkit-scrollbar-track {
  background: transparent;
}

.module-switch {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 14px 18px;
  border-radius: 12px;
  cursor: pointer;
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
  color: rgba(255, 255, 255, 0.85);
  background: linear-gradient(135deg, rgba(99, 102, 241, 0.2) 0%, rgba(139, 92, 246, 0.2) 100%);
  border: 1px solid rgba(99, 102, 241, 0.3);
  position: relative;
  overflow: hidden;
}

.module-switch:hover {
  background: linear-gradient(135deg, rgba(99, 102, 241, 0.35) 0%, rgba(139, 92, 246, 0.35) 100%);
  color: white;
  transform: translateX(4px);
}

.module-divider {
  height: 1px;
  margin: 6px 4px 10px;
  background: linear-gradient(90deg, transparent 0%, rgba(255, 255, 255, 0.12) 20%, rgba(255, 255, 255, 0.12) 80%, transparent 100%);
}

.menu-item {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 14px 18px;
  border-radius: 12px;
  cursor: pointer;
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
  color: rgba(255, 255, 255, 0.6);
  position: relative;
  overflow: hidden;
}

.menu-item::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  width: 3px;
  height: 100%;
  background: linear-gradient(180deg, #6366f1 0%, #8b5cf6 100%);
  opacity: 0;
  transition: opacity 0.3s ease;
}

.menu-item:hover {
  background: rgba(255, 255, 255, 0.08);
  color: white;
  transform: translateX(4px);
}

.menu-item.active {
  background: linear-gradient(135deg, rgba(99, 102, 241, 0.25) 0%, rgba(139, 92, 246, 0.25) 100%);
  color: white;
  box-shadow: 0 4px 20px rgba(99, 102, 241, 0.3);
}

.menu-item.active::before {
  opacity: 1;
}

.menu-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.menu-text {
  font-size: 15px;
  font-weight: 500;
  white-space: nowrap;
}

.menu-badge {
  margin-left: auto;
  background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%);
  color: white;
  font-size: 11px;
  font-weight: 600;
  padding: 3px 10px;
  border-radius: 12px;
}

.menu-tooltip {
  position: absolute;
  left: 100%;
  top: 50%;
  transform: translateY(-50%);
  margin-left: 12px;
  padding: 8px 16px;
  background: #1e293b;
  color: white;
  font-size: 13px;
  font-weight: 500;
  border-radius: 10px;
  white-space: nowrap;
  opacity: 0;
  visibility: hidden;
  transition: all 0.25s ease;
  box-shadow: 0 4px 15px rgba(0, 0, 0, 0.3);
  pointer-events: none;
  z-index: 1000;
}

.menu-tooltip::before {
  content: '';
  position: absolute;
  right: 100%;
  top: 50%;
  transform: translateY(-50%);
  border: 6px solid transparent;
  border-right-color: #1e293b;
}

.menu-item:hover .menu-tooltip {
  opacity: 1;
  visibility: visible;
  margin-left: 16px;
}

/* ===== 分组菜单：父项 + 手风琴子菜单 ===== */
.menu-group {
  display: block;
}

.menu-parent {
  user-select: none;
}

.menu-arrow {
  margin-left: auto;
  flex-shrink: 0;
  color: rgba(255, 255, 255, 0.35);
  transition: transform 0.28s cubic-bezier(0.4, 0, 0.2, 1), color 0.2s ease;
}

.menu-parent.expanded .menu-arrow {
  transform: rotate(180deg);
  color: rgba(255, 255, 255, 0.85);
}

.submenu {
  overflow: hidden;
  max-height: 0;
  opacity: 0;
  transition: max-height 0.3s cubic-bezier(0.4, 0, 0.2, 1), opacity 0.2s ease;
}

.submenu.open {
  /* 子项最多 3 个，260px 足够容纳，超出时由父级滚动兜底 */
  max-height: 260px;
  opacity: 1;
}

.submenu-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px 10px 46px;
  margin-top: 2px;
  border-radius: 10px;
  cursor: pointer;
  color: rgba(255, 255, 255, 0.55);
  font-size: 14px;
  position: relative;
  transition: background 0.2s ease, color 0.2s ease;
}

.submenu-item::before {
  content: '';
  position: absolute;
  left: 30px;
  top: 50%;
  transform: translateY(-50%);
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.25);
  transition: background 0.2s ease, box-shadow 0.2s ease;
}

.submenu-item:hover {
  background: rgba(255, 255, 255, 0.07);
  color: rgba(255, 255, 255, 0.95);
}

.submenu-item:hover::before {
  background: rgba(255, 255, 255, 0.55);
}

.submenu-item.active {
  background: rgba(99, 102, 241, 0.18);
  color: #fff;
  font-weight: 500;
}

.submenu-item.active::before {
  background: linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%);
  box-shadow: 0 0 8px rgba(139, 92, 246, 0.8);
}

.submenu-text {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.submenu-item .menu-badge {
  margin-left: auto;
  padding: 2px 8px;
}

/* 收起态：图标居中，给浮层留出干净的锚点 */
.sidebar.collapsed .menu-item,
.sidebar.collapsed .module-switch {
  padding-left: 12px;
  padding-right: 12px;
}

/* 收起态浮层（teleport 到 body，需用全局选择器） */
:global(.sidebar-flyout) {
  background: #1e293b !important;
  border: 1px solid rgba(255, 255, 255, 0.08) !important;
  border-radius: 12px !important;
  padding: 6px !important;
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.45) !important;
}

.flyout-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.flyout-title {
  padding: 6px 10px 8px;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.5px;
  color: rgba(255, 255, 255, 0.45);
}

.flyout-item {
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.72);
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.18s ease, color 0.18s ease;
}

.flyout-item:hover {
  background: rgba(255, 255, 255, 0.08);
  color: #fff;
}

.flyout-item.active {
  background: rgba(99, 102, 241, 0.22);
  color: #fff;
  font-weight: 500;
}

.sidebar-footer {
  padding: 20px;
  border-top: 1px solid rgba(255, 255, 255, 0.06);
}

.user-card {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 12px 14px;
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.04);
  transition: all 0.3s ease;
}

.user-card:hover {
  background: rgba(255, 255, 255, 0.08);
}

.user-avatar {
  background: linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%);
  color: white;
  font-weight: 600;
  flex-shrink: 0;
}

.user-info {
  overflow: hidden;
}

.user-name {
  color: white;
  font-size: 15px;
  font-weight: 600;
  white-space: nowrap;
}

.user-role {
  color: rgba(255, 255, 255, 0.5);
  font-size: 12px;
  margin-top: 3px;
}

.main-content {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.top-header {
  height: 72px;
  background: var(--bg-card);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 32px;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.06);
  z-index: 50;
  border-bottom: 1px solid var(--border-color);
}

.breadcrumb {
  display: flex;
  align-items: center;
  gap: 12px;
  cursor: pointer;
  padding: 10px 16px;
  border-radius: 10px;
  transition: all 0.25s ease;
}

.breadcrumb:hover {
  background: var(--bg-tertiary);
}

.breadcrumb-icon {
  color: var(--text-light);
}

.breadcrumb-text {
  font-size: 18px;
  font-weight: 600;
  color: var(--text-primary);
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 18px;
}

.action-item {
  cursor: pointer;
}

.notification-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 46px;
  height: 46px;
  border-radius: 12px;
  background: var(--bg-tertiary);
  color: var(--text-muted);
  position: relative;
  transition: all 0.3s ease;
}

.notification-btn:hover {
  background: var(--bg-secondary);
  color: var(--text-primary);
  transform: translateY(-2px);
}

.notification-badge {
  position: absolute;
  top: -4px;
  right: -4px;
  background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%);
  color: white;
  font-size: 11px;
  font-weight: 600;
  min-width: 20px;
  height: 20px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0 6px;
  box-shadow: 0 2px 8px rgba(239, 68, 68, 0.4);
}

.theme-toggle {
  transition: all 0.3s ease;
  padding: 10px;
}

.theme-toggle:hover {
  background: var(--bg-tertiary);
  transform: rotate(180deg);
}

.user-dropdown {
  display: flex;
  align-items: center;
  gap: 12px;
  cursor: pointer;
  padding: 8px 14px;
  border-radius: 12px;
  transition: all 0.25s ease;
}

.user-dropdown:hover {
  background: var(--bg-tertiary);
}

.avatar-gradient {
  background: linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%);
  color: white;
  font-weight: 600;
}

.dropdown-name {
  font-size: 15px;
  font-weight: 500;
  color: var(--text-secondary);
}

.notification-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 18px;
  border-bottom: 1px solid var(--border-color);
}

.notification-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
}

.notification-clear {
  font-size: 13px;
  color: var(--text-light);
  cursor: pointer;
  transition: color 0.2s ease;
}

.notification-clear:hover {
  color: #667eea;
}

.notification-list {
  padding: 8px;
  max-height: 320px;
  overflow-y: auto;
}

.notification-item {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  padding: 14px;
  border-radius: 10px;
  cursor: pointer;
  transition: all 0.25s ease;
}

.notification-item:hover {
  background: var(--bg-tertiary);
}

.notification-delete {
  flex-shrink: 0;
  margin-left: auto;
  width: 28px;
  height: 28px;
  border-radius: 6px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text-muted);
  opacity: 0;
  transition: all 0.2s ease;
}

.notification-item:hover .notification-delete {
  opacity: 1;
}

.notification-delete:hover {
  background: rgba(239, 68, 68, 0.12);
  color: #ef4444;
}

.notification-icon {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.notification-icon.success {
  background: linear-gradient(135deg, #dcfce7 0%, #bbf7d0 100%);
  color: #16a34a;
}

.notification-icon.warning {
  background: linear-gradient(135deg, #fef3c7 0%, #fde68a 100%);
  color: #d97706;
}

.notification-icon.info {
  background: linear-gradient(135deg, #dbeafe 0%, #bfdbfe 100%);
  color: #2563eb;
}

.notification-content {
  flex: 1;
  min-width: 0;
}

.notification-content .notification-title {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-secondary);
  margin-bottom: 4px;
}

.notification-desc {
  font-size: 13px;
  color: var(--text-light);
  margin-bottom: 4px;
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
}

.notification-time {
  font-size: 12px;
  color: var(--text-light);
}

.notification-item.read {
  opacity: 0.65;
}

.notification-item.read .notification-content .notification-title {
  font-weight: 400;
}

.notification-empty {
  padding: 40px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: var(--text-light);
}

.empty-bell {
  margin-bottom: 14px;
}

.notification-empty p {
  font-size: 14px;
  margin: 0;
}

.page-content {
  flex: 1;
  padding: 28px 32px;
  overflow-y: auto;
}

.fade-slide-enter-active,
.fade-slide-leave-active {
  transition: all 0.35s cubic-bezier(0.4, 0, 0.2, 1);
}

.fade-slide-enter-from {
  opacity: 0;
  transform: translateY(20px);
}

.fade-slide-leave-to {
  opacity: 0;
  transform: translateY(-20px);
}

.dark .layout-wrapper {
  background: var(--bg-secondary);
  position: relative;
}

.dark .layout-wrapper::before {
  content: '';
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: 
    radial-gradient(ellipse at top left, rgba(99, 102, 241, 0.08) 0%, transparent 50%),
    radial-gradient(ellipse at bottom right, rgba(139, 92, 246, 0.06) 0%, transparent 50%);
  pointer-events: none;
  z-index: 0;
}

.dark .sidebar {
  background: var(--bg-sidebar);
  border-right: 1px solid var(--glass-border);
  backdrop-filter: blur(20px);
  -webkit-backdrop-filter: blur(20px);
  position: relative;
}

.dark .sidebar::before {
  content: '';
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: 1px;
  background: linear-gradient(180deg, 
    transparent 0%, 
    rgba(99, 102, 241, 0.2) 30%, 
    rgba(99, 102, 241, 0.2) 70%, 
    transparent 100%);
}

.dark .sidebar-header {
  border-bottom: 1px solid var(--glass-border);
  background: rgba(15, 23, 42, 0.5);
}

.dark .sidebar-footer {
  border-top: 1px solid var(--glass-border);
  background: rgba(15, 23, 42, 0.5);
}

.dark .menu-item {
  position: relative;
  transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
}

.dark .menu-item::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: var(--gradient-primary);
  opacity: 0;
  transition: opacity 0.3s ease;
  border-radius: 0 4px 4px 0;
}

.dark .menu-item:hover {
  background: rgba(99, 102, 241, 0.08);
  color: #a5b4fc;
}

.dark .menu-item:hover::before {
  opacity: 0.5;
}

.dark .menu-item.active::before {
  opacity: 1;
}

.dark .menu-item.active {
  background: linear-gradient(90deg, rgba(99, 102, 241, 0.15) 0%, rgba(99, 102, 241, 0.02) 100%);
  box-shadow: inset 0 0 30px rgba(99, 102, 241, 0.05);
}

.dark .user-card {
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid var(--glass-border);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
}

.dark .main-content {
  background: transparent;
  position: relative;
  z-index: 1;
}

.dark .top-header {
  background: var(--glass-bg);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  border-bottom: 1px solid var(--glass-border);
  box-shadow: 0 4px 20px rgba(0, 0, 0, 0.2);
}

.dark .breadcrumb-text {
  color: var(--text-primary);
}

.dark .breadcrumb-icon {
  color: var(--text-light);
}

.dark .dropdown-name {
  color: var(--text-secondary);
}

.dark .user-dropdown:hover {
  background: var(--glass-bg-strong);
}

.dark .page-content {
  background: transparent;
}

.dark .theme-toggle:hover {
  background: var(--glass-bg-strong);
}

.dark .collapse-btn {
  color: rgba(255, 255, 255, 0.5);
}

.dark .collapse-btn:hover {
  color: white;
  background: rgba(255, 255, 255, 0.1);
}

.dark .notification-header {
  background: var(--bg-card);
  border-bottom-color: var(--border-color);
}

.dark .notification-title {
  color: var(--text-primary);
}

.dark .notification-clear {
  color: var(--text-light);
}

.dark .notification-list {
  background: var(--bg-card);
}

.dark .notification-item:hover {
  background: var(--bg-tertiary);
}

.dark .notification-content .notification-title {
  color: var(--text-secondary);
}

.dark .notification-time {
  color: var(--text-light);
}

.dark .el-dropdown-menu {
  background: var(--bg-card);
  border-color: var(--border-color);
}

.dark .el-dropdown-item {
  color: var(--text-secondary);
}

.dark .el-dropdown-item:hover {
  background: var(--bg-tertiary);
}

.dark .menu-tooltip {
  background: #334155;
  border: 1px solid #475569;
}

.dark .menu-tooltip::before {
  border-right-color: #334155;
}

@media (max-width: 768px) {
  .sidebar {
    position: fixed;
    left: 0;
    top: 0;
    height: 100vh;
    z-index: 1000;
    transform: translateX(0);
    transition: transform 0.35s cubic-bezier(0.4, 0, 0.2, 1);
  }

  .sidebar.collapsed {
    transform: translateX(-100%);
  }

  .sidebar-header {
    padding: 16px;
  }

  .brand-icon {
    width: 40px;
    height: 40px;
  }

  .brand-text {
    font-size: 18px;
  }

  .sidebar-menu {
    padding: 16px 8px;
  }

  .menu-item {
    padding: 12px 16px;
    border-radius: 10px;
  }

  .sidebar-footer {
    padding: 16px;
  }

  .user-card {
    padding: 10px 12px;
    border-radius: 12px;
  }

  .top-header {
    padding: 0 16px;
    height: 64px;
  }

  .breadcrumb-text {
    font-size: 16px;
  }

  .header-actions {
    gap: 8px;
  }

  .notification-btn {
    width: 40px;
    height: 40px;
  }

  .page-content {
    padding: 16px;
  }

  .mobile-overlay {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.5);
    z-index: 900;
    display: none;
  }

  .sidebar:not(.collapsed) + .mobile-overlay {
    display: block;
  }
}
</style>