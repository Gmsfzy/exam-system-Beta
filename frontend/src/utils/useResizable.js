/**
 * 分栏拖动调整宽度（v7.59）
 *
 * 页面里「固定宽的侧栏 + 弹性的主区」两栏布局，用户想自己决定侧栏多宽——
 * 在两栏之间放一条细拖动条，按住左右拖即可实时改宽，宽度记本机 localStorage，
 * 下次进来还是自己调好的那一套（沿用 dialogSize.js 的持久化思路）。
 *
 * 用法：
 *   const { widths, startDrag } = useResizable('notes_cols', [
 *     { key: 'left',  def: 268, min: 180, max: 520, edge: 'left'  },  // 侧栏在左，拖动条在其右缘
 *     { key: 'right', def: 288, min: 200, max: 560, edge: 'right' },  // 侧栏在右，拖动条在其左缘
 *   ])
 *   <aside :style="{ width: widths.left + 'px' }">…</aside>
 *   <div class="col-grip" @mousedown="startDrag('left', $event)" />   // 夹在两栏之间
 *   <main>…</main>
 *   <div class="col-grip" @mousedown="startDrag('right', $event)" />
 *   <aside :style="{ width: widths.right + 'px' }">…</aside>
 *
 * edge 语义：'left' = 该列在容器左侧、拖动条在其右缘（往右拖变宽）；
 *           'right' = 该列在容器右侧、拖动条在其左缘（往右拖变窄）。
 */
import { reactive, onBeforeUnmount } from 'vue'

function clamp(v, min, max) {
  return Math.min(max, Math.max(min, v))
}

export function useResizable(storageKey, cols) {
  function load() {
    const out = {}
    let saved = {}
    try { saved = JSON.parse(localStorage.getItem(storageKey) || '{}') } catch (e) { /* 隐私模式读不到就算了 */ }
    for (const c of cols) {
      const v = Number(saved[c.key])
      out[c.key] = clamp(v || c.def, c.min, c.max)
    }
    return out
  }

  const widths = reactive(load())

  function save() {
    try { localStorage.setItem(storageKey, JSON.stringify({ ...widths })) } catch (e) { /* 写不进去不影响当下 */ }
  }

  let drag = null
  function onMove(e) {
    if (!drag) return
    const c = drag.col
    const dx = e.clientX - drag.x0
    const delta = c.edge === 'right' ? -dx : dx
    widths[c.key] = clamp(drag.w0 + delta, c.min, c.max)
  }
  function onUp() {
    drag = null
    window.removeEventListener('mousemove', onMove)
    window.removeEventListener('mouseup', onUp)
    document.body.style.cursor = ''
    document.body.style.userSelect = ''
    save()
  }
  function startDrag(colKey, e) {
    const col = cols.find(c => c.key === colKey)
    if (!col) return
    drag = { col, x0: e.clientX, w0: widths[colKey] }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    // 拖动期间把光标和禁选锁到 body：鼠标滑出细条也不掉 resizer、不会误选中文字
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    e.preventDefault()
  }

  onBeforeUnmount(() => { if (drag) onUp() })

  return { widths, startDrag }
}
