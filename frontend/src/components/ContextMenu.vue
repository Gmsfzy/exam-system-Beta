<template>
  <Teleport to="body">
    <div v-if="state.visible" class="ctx-mask"
         @click="close" @contextmenu.prevent="close"
         @mousemove.stop @mousedown.stop>
      <ul class="ctx-menu" :style="posStyle" @click.stop @contextmenu.stop.prevent>
        <template v-for="(it, i) in state.items" :key="i">
          <li v-if="it.divided" class="ctx-divided" role="separator"></li>
          <li class="ctx-item" :class="{ danger: it.danger, disabled: it.disabled }"
              @click="fire(it)">
            <span class="ctx-check">
              <el-icon v-if="it.checked"><Check /></el-icon>
            </span>
            <span class="ctx-ico">
              <el-icon v-if="it.icon"><component :is="iconOf(it.icon)" /></el-icon>
            </span>
            <span class="ctx-label">{{ it.label }}</span>
            <span v-if="it.shortcut" class="ctx-kbd">{{ it.shortcut }}</span>
          </li>
        </template>
      </ul>
    </div>
  </Teleport>
</template>

<script setup>
// 全局右键菜单渲染层（v7.59）：单例状态来自 utils/contextMenu，整站只挂一份（在 App.vue）。
// 定位按鼠标点，并夹在视口内——菜单贴右/下边缘时自动往回收，绝不溢出屏幕。
import { computed, onMounted, onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { Check } from '@element-plus/icons-vue'
import * as ElIcons from '@element-plus/icons-vue'
import { menuState as state, closeMenu } from '../utils/contextMenu'

const MENU_W = 188

const posStyle = computed(() => {
  const vw = window.innerWidth
  const vh = window.innerHeight
  const left = Math.max(6, Math.min(state.x, vw - MENU_W - 8))
  const top = Math.max(6, Math.min(state.y, vh - 40))
  return { left: left + 'px', top: top + 'px' }
})

function iconOf(name) {
  return ElIcons[name] || null
}

function close() {
  closeMenu()
}

function fire(it) {
  if (it.disabled) return
  const fn = it.onClick
  closeMenu()
  try {
    fn && fn()
  } catch (e) {
    ElMessage.error('操作失败：' + (e && e.message ? e.message : e))
  }
}

// Esc 关闭；滚动时关闭（菜单锚在旧坐标会跟手错位，业界通行做法是滚动即收起）
function onKey(e) {
  if (e.key === 'Escape') closeMenu()
}
function onScroll() {
  if (state.visible) closeMenu()
}
onMounted(() => {
  window.addEventListener('keydown', onKey)
  window.addEventListener('resize', onScroll)
  window.addEventListener('scroll', onScroll, true)
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  window.removeEventListener('resize', onScroll)
  window.removeEventListener('scroll', onScroll, true)
})
</script>

<style scoped>
.ctx-mask {
  position: fixed; inset: 0; z-index: 3000;
}
.ctx-menu {
  position: fixed; min-width: 168px; max-width: 240px;
  background: var(--el-bg-color, #fff);
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 8px; padding: 5px; margin: 0; list-style: none;
  box-shadow: 0 6px 24px rgba(0, 0, 0, .16);
  font-size: 13px;
}
.ctx-item {
  display: flex; align-items: center; gap: 6px;
  padding: 7px 10px; border-radius: 6px; cursor: pointer;
  color: var(--el-text-color-regular, #303133); line-height: 1.4;
  user-select: none;
}
.ctx-item:hover { background: var(--el-fill-color-light, #f0f2f5); }
.ctx-item.danger { color: var(--el-color-danger, #f56c6c); }
.ctx-item.danger:hover { background: var(--el-color-danger-light-9, #fef0f0); }
.ctx-item.disabled { color: var(--el-text-color-disabled, #c0c4cc); cursor: not-allowed; }
.ctx-item.disabled:hover { background: transparent; }
.ctx-check { width: 14px; flex-shrink: 0; display: inline-flex; color: var(--el-color-primary, #409eff); }
.ctx-ico { width: 16px; flex-shrink: 0; display: inline-flex; }
.ctx-label { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ctx-kbd { color: var(--el-text-color-secondary, #909399); font-size: 12px; flex-shrink: 0; }
.ctx-divided { height: 1px; background: var(--el-border-color-lighter, #ebeef5); margin: 5px 4px; }
</style>
