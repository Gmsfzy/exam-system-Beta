/**
 * 全局右键菜单（v7.59）
 *
 * 系统级能力：在列表项 / 卡片上点鼠标右键，就地弹出功能菜单（删除 / 复制 / 导出 / 置顶…），
 * 免去「先选中再去找按钮」的绕路。采用模块级单例 reactive store + <Teleport> 渲染组件：
 * 任何页面 import { openMenu } 即可用，不必逐层 provide/inject，也不必每页各挂一份 DOM。
 *
 * 用法（在业务组件里）：
 *   import { openMenu } from '../utils/contextMenu'
 *   <div @contextmenu.prevent="openMenu($event, [
 *     { label: '编辑', icon: 'EditPen', onClick: () => openEdit(n) },
 *     { label: '删除', icon: 'Delete', danger: true, divided: true, onClick: () => remove(n) },
 *   ])">
 *
 * items 字段：
 *   label      显示文本（必填）
 *   icon       Element Plus 图标组件名（可选，字符串，由渲染层解析）
 *   onClick     点击回调（必填）
 *   danger     红色危险项（删除类）
 *   disabled   置灰不可点
 *   divided    该项上方插入一条分隔线
 *   checked    显示左侧勾选标记（开关型菜单项，如「已置顶」）
 */
import { reactive, readonly } from 'vue'

const state = reactive({
  visible: false,
  x: 0,
  y: 0,
  items: [],
})

// seq 保证多次连续 openMenu 时，关闭只认最新一次，避免竞态把新菜单关掉
let seq = 0

export function openMenu(e, items) {
  if (!items || !items.length) return
  const ev = e && e.clientX != null ? e : null
  state.x = ev ? ev.clientX : 0
  state.y = ev ? ev.clientY : 0
  state.items = items
  state.visible = true
  return ++seq
}

export function closeMenu() {
  state.visible = false
  state.items = []
}

export const menuState = readonly(state)
