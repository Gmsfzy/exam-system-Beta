<template>
  <div class="kg-wrapper">
    <div ref="containerRef" v-show="nodes.length > 0" class="kg-container" :style="{ height }"></div>
    <div v-if="tip" class="kg-tip" :style="{ left: tip.x + 'px', top: tip.y + 'px' }">
      <div class="tip-name">{{ tip.name }}</div>
      <div v-if="tip.pct != null" class="tip-row">掌握度 {{ tip.pct }}%{{ tip.status ? ' · ' + tip.status : '' }}</div>
      <div v-if="tip.chapter" class="tip-row">章节：{{ tip.chapter }}</div>
      <div v-if="tip.difficulty" class="tip-row">难度：{{ tip.difficulty }}</div>
      <div v-if="tip.risk" class="tip-row tip-risk">⚠ 已有时日未温习</div>
    </div>
    <div v-if="nodes.length === 0" class="kg-empty" :style="{ height }">
      <div class="kg-empty-icon">
        <el-icon :size="30" color="#06b6d4"><Share /></el-icon>
      </div>
      <p>暂无图谱数据</p>
      <span v-if="emptyHint">{{ emptyHint }}</span>
      <span v-else-if="editable">请先创建知识点，再在知识点之间建立关系边</span>
      <span v-else>该范围内还没有知识点或关系</span>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount, watch } from 'vue'
import cytoscape from 'cytoscape'
import { difficultyLabel } from '../utils/enums'

const props = defineProps({
  nodes: { type: Array, default: () => [] },       // [{id,name,description,difficulty,chapter_id,chapter_name}]
  edges: { type: Array, default: () => [] },       // [{id,source,target,relation_type,weight}]
  layout: { type: String, default: 'cose' },       // cose / breadthfirst / circle
  height: { type: String, default: '560px' },
  highlightIds: { type: Array, default: () => [] }, // 高亮的知识点 id（如已掌握）
  editable: { type: Boolean, default: false },
  mastery: { type: Boolean, default: false },        // 掌握度着色模式（节点带 mastery/decay_risk 字段）
  emptyHint: { type: String, default: '' },          // 宿主给出的更具体空态引导（优先于通用文案）
  ownership: { type: Boolean, default: false },      // 掌握模式下区分「我的」与「仅范围内的」
})
const emit = defineEmits(['node-tap', 'edge-tap', 'background-tap'])

const containerRef = ref(null)
const tip = ref(null)
let cy = null
let themeObserver = null

const DIFF_COLORS = { easy: '#10b981', medium: '#f59e0b', hard: '#ef4444' }
const ACCENT = '#06b6d4'
// 掌握度着色：未学习灰 / 生疏红 / 学习中黄 / 已掌握绿
const MASTERY_COLORS = { untouched: '#94a3b8', low: '#ef4444', mid: '#f59e0b', high: '#10b981' }

function masteryColor(n) {
  const v = n.mastery ?? 0
  if (v >= 80) return MASTERY_COLORS.high
  if (v >= 40) return MASTERY_COLORS.mid
  if (v > 0) return MASTERY_COLORS.low
  return MASTERY_COLORS.untouched
}

const isDark = () => document.documentElement.classList.contains('dark')

// 标签长度随规模分档。不这么做的代价已实测两次：全名标签宽（~100px）与
// idealEdgeLength 同量级，5 个节点就会 2 对重叠、25 个节点 11 对重叠；
// 面拉大间距只会让 fit 把字缩得更小（文本随缩放同比变化，相对拥挤度不变）。
// 所以密集图只给「值得看的节点」留名，其余靠 hover 气泡补回完整信息。
const LABEL_MAX_DENSE = 5
// 稀疏态不截名（0 = 不限长）：实测 5 节点力导向已经 0 重叠，12 字封顶只会把
// 「<script setup>语法糖应用」这种长名切成「<script setu…」，读不懂又补不回信息；
// 长名交给 text-wrap: wrap + text-max-width 换行显示。
const LABEL_MAX_LOOSE = 0

function nodeLabel(n, dense, labeled) {
  if (dense && props.ownership && !labeled) return ''   // 全专业态：只给「我的」节点写名字
  const raw = (n.name || `#${n.id}`).trim()
  const max = dense ? LABEL_MAX_DENSE : LABEL_MAX_LOOSE
  const short = max > 0 && raw.length > max ? `${raw.slice(0, max)}…` : raw
  if (!props.mastery) return short
  if (dense) return short                              // 密集态不拼第二行，百分比走气泡
  return `${short}\n${Math.round(n.mastery ?? 0)}%`
}

const STATUS_TEXT = { mastered: '已掌握', learning: '学习中', untouched: '未学习' }

function showTip(ele) {
  const n = ele.data('raw')
  if (!n || !containerRef.value) return
  const p = ele.renderedPosition()
  tip.value = {
    x: Math.max(8, p.x + 14),
    y: Math.max(8, p.y + 10),
    name: n.name || `#${n.id}`,
    pct: props.mastery ? Math.round(n.mastery ?? 0) : null,
    status: props.mastery ? (STATUS_TEXT[n.level_status] || '') : '',
    chapter: n.chapter_name || '',
    difficulty: difficultyLabel(n.difficulty) || '',
    risk: !!n.decay_risk,
  }
}

// 按关联度（边数）计算节点尺寸：38px 起步，每多一条边 +3，封顶 62px
function buildElements() {
  const highlight = new Set(props.highlightIds)
  const dense = props.nodes.length > 12
  const deg = {}
  props.edges.forEach(e => {
    if (e.source == null || e.target == null) return
    deg[e.source] = (deg[e.source] || 0) + 1
    deg[e.target] = (deg[e.target] || 0) + 1
  })
  return [
    ...props.nodes.map(n => {
      const d = deg[n.id] || 0
      const fill = props.mastery ? masteryColor(n) : (DIFF_COLORS[n.difficulty] || '#10b981')
      // 掌握模式下遗忘风险节点用红色描边提示
      const riskEdge = props.mastery && n.decay_risk
      // 状态用 class 表达，不把样式值当数据塞进 node.data：
      // 原先 `background-opacity / border-width / border-color: data(...)` 会被渲染器
      // 逐条判为无效写法并回落默认值，掌握度淡化与风险描边其实一直没生效。
      const cls = []
      if (props.mastery && (n.mastery ?? 0) === 0) cls.push('unlearned')
      if (highlight.has(n.id)) cls.push('hl')
      if (riskEdge) cls.push('risk')
      if (props.mastery && props.ownership) cls.push(n.is_mine ? 'mine' : 'foreign')
      const mineNode = props.mastery && props.ownership && n.is_mine
      return {
        data: {
          id: `kp-${n.id}`,
          name: nodeLabel(n, dense, mineNode),
          color: fill,
          // 密集图节点缩一号，给标签腾横向空间（38/62 → 26/44）
          size: dense ? 26 + Math.min(d, 8) * 2.2 : 38 + Math.min(d, 8) * 3,
          raw: n,
        },
        classes: cls.join(' '),
      }
    }),
    ...props.edges
      .filter(e => e.source != null && e.target != null)
      .map(e => ({
        data: {
          id: `edge-${e.id}`,
          source: `kp-${e.source}`,
          target: `kp-${e.target}`,
          relation: e.relation_type || 'related',
          raw: e,
        },
      })),
  ]
}

function getLayout() {
  if (props.layout === 'breadthfirst') {
    return { name: 'breadthfirst', directed: true, spacingFactor: props.nodes.length > 12 ? 1.8 : 1.2,
      padding: 30, animate: true, animationDuration: 400 }
  }
  if (props.layout === 'circle') {
    return { name: 'circle', spacingFactor: 1.15, padding: 30, animate: true, animationDuration: 400 }
  }
  // 力导向间距按节点规模自适应：真库实测 25 节点 / 27 边时，固定
  // spacingFactor 1.1 + nodeRepulsion 9000 会把四个不连通子图挤成一堆、
  // 两行标签互相叠字完全不可读（v7.51 点测回报“标签严重重叠”）。
  const count = props.nodes.length
  const dense = count > 12
  return {
    name: 'cose', padding: 40, animate: true, animationDuration: 450,
    randomize: true, fit: true,
    spacingFactor: dense ? 1.8 : 1.4,
    idealEdgeLength: () => (dense ? 200 : 240),
    nodeOverlap: dense ? 60 : 40,
    nodeRepulsion: () => (dense ? 60000 : 30000),
  }
}

// ── hover 交互：聚焦邻域，淡出无关元素 ─────────────────────────────
const focusNeighborhood = (ele) => {
  if (!cy) return
  cy.elements().addClass('dimmed')
  ele.removeClass('dimmed')
  if (ele.isNode()) {
    ele.connectedEdges().removeClass('dimmed').addClass('edge-focus')
    ele.neighborhood('node').removeClass('dimmed')
  }
  ele.addClass('node-focus')
}

const clearFocus = () => {
  if (!cy) return
  cy.elements().removeClass('dimmed node-focus edge-focus')
}

const render = () => {
  if (!containerRef.value || props.nodes.length === 0) return
  const dark = isDark()
  if (cy) { cy.destroy(); cy = null }

  const edgeColor = dark ? 'rgba(148, 163, 184, 0.55)' : 'rgba(100, 116, 139, 0.45)'
  const labelColor = dark ? '#e2e8f0' : '#334155'
  const labelBg = dark ? 'rgba(15, 23, 42, 0.75)' : 'rgba(255, 255, 255, 0.85)'

  cy = cytoscape({
    container: containerRef.value,
    elements: buildElements(),
    layout: getLayout(),
    style: [
      {
        selector: 'node',
        style: {
          label: 'data(name)',
          width: 'data(size)',
          height: 'data(size)',
          'background-color': 'data(color)',
          // 基准态（原走 data 映射的三个属性改为级联常量，状态由下面的 class 规则覆盖）
          'background-opacity': 0.92,
          'border-width': 2.5,
          'border-color': dark ? '#334155' : '#ffffff',
          // 发光底层：掌握/聚焦节点泛青色光晕
          'underlay-color': ACCENT,
          'underlay-opacity': 0,
          'underlay-padding': 10,
          color: labelColor,
          'font-size': 11,
          'font-weight': 600,
          'text-valign': 'bottom',
          'text-margin-y': 6,
          'text-wrap': 'wrap',
          'text-max-width': 150,
          'text-opacity': 1,
          'text-background-color': labelBg,
          'text-background-opacity': 1,
          'text-background-padding': 3,
          'text-background-shape': 'roundrectangle',
          'overlay-padding': 4,
          'transition-property': 'width height border-width underlay-opacity overlay-opacity opacity',
          'transition-duration': '0.18s',
        },
      },
      {
        // 掌握模式下未学习的知识点：淡出但不隐藏，保留拓扑感
        selector: 'node.unlearned',
        style: { 'background-opacity': 0.45 },
      },
      {
        selector: 'node.hl',
        style: { 'underlay-opacity': 0.35, 'border-width': 4, 'border-color': ACCENT },
      },
      {
        // 遗忘风险优先于高亮：同特异性下靠级联顺序覆盖上面那条描边
        selector: 'node.risk',
        style: { 'border-width': 3.5, 'border-color': '#ef4444' },
      },
      {
        // 归属分层（v7.51）：「我的」节点青色描边，非我的淡到能看出拓扑但不抢读
        selector: 'node.mine',
        style: { 'border-width': 4, 'border-color': ACCENT },
      },
      {
        selector: 'node.foreign',
        style: {
          'background-opacity': 0.3,
          'text-opacity': 0.45,
          'border-width': 1.5,
        },
      },
      {
        selector: 'node.node-focus',
        style: { 'underlay-opacity': 0.4, 'border-color': ACCENT },
      },
      {
        // 抓取/按下反馈：青色光圈 + 加粗描边
        selector: 'node.grabbed',
        style: {
          'overlay-color': ACCENT,
          'overlay-opacity': 0.14,
          'border-width': 4,
          'border-color': ACCENT,
        },
      },
      {
        selector: 'node, edge',
        style: {
          'transition-property': 'opacity, line-color, width, underlay-opacity, overlay-opacity',
          'transition-duration': '0.18s',
        },
      },
      {
        // 非邻域淡出
        selector: '.dimmed',
        style: { opacity: 0.15 },
      },
      {
        selector: 'edge',
        style: {
          width: 2,
          'curve-style': 'bezier',
          'control-point-step-size': 64,
          'line-color': edgeColor,
          'target-arrow-color': edgeColor,
          'target-arrow-shape': 'none',
          'arrow-scale': 1.15,
          'overlay-padding': 3,
        },
      },
      {
        selector: 'edge.edge-focus',
        style: {
          width: 3.5,
          'line-color': ACCENT,
          'target-arrow-color': ACCENT,
          'overlay-color': ACCENT,
          'overlay-opacity': 0.08,
        },
      },
      {
        selector: 'edge[relation = "prerequisite"]',
        style: { 'line-style': 'solid', 'target-arrow-shape': 'triangle' },
      },
      {
        selector: 'edge[relation = "related"]',
        style: { 'line-style': 'dashed' },
      },
      {
        selector: 'edge[relation = "derived"]',
        style: { 'line-style': 'dotted', 'target-arrow-shape': 'triangle' },
      },
    ],
    minZoom: 0.25,
    maxZoom: 2.5,
    wheelSensitivity: 0.25,
    autoungrabify: false,
  })

  cy.on('tap', 'node', evt => emit('node-tap', evt.target.data('raw')))
  cy.on('tap', 'edge', evt => emit('edge-tap', evt.target.data('raw')))
  cy.on('tap', evt => { if (evt.target === cy) emit('background-tap') })

  // 布局结束后重新 fit：容器高度由宿主固定（600px），而力导向铺开的边界
  // 常常超出可视区，真库实测节点落在画布下方被裁，首屏看起来像“空图”（v7.51）。
  // 用 on 而非 one：切布局后还要再 fit 一次（one 只吃首次 layoutstop）。
  cy.on('layoutstop', () => {
    if (!cy) return
    cy.fit(undefined, 36)
    if (cy.zoom() > 1) cy.zoom(1)
    cy.center()
  })

  // hover 高亮：节点聚焦邻域、边加粗着色，光标跟随
  cy.on('mouseover', 'node', evt => {
    focusNeighborhood(evt.target)
    showTip(evt.target)
    containerRef.value.style.cursor = 'pointer'
  })
  cy.on('mouseout', 'node', () => {
    clearFocus()
    tip.value = null
    containerRef.value.style.cursor = ''
  })
  cy.on('mouseover', 'edge', evt => {
    evt.target.addClass('edge-focus')
    containerRef.value.style.cursor = 'pointer'
  })
  cy.on('mouseout', 'edge', evt => {
    evt.target.removeClass('edge-focus')
    containerRef.value.style.cursor = ''
  })
  cy.on('grabon', 'node', evt => evt.target.addClass('grabbed'))
  cy.on('graboff', 'node', evt => evt.target.removeClass('grabbed'))

  // 便于 E2E 调试：暴露实例供测试脚本读取节点坐标/触发事件
  containerRef.value.__kg_cy = cy
}

// 数据变化重建图谱；布局切换只重跑布局（保留已拖动的位置意义不大，直接重排）
watch(() => [props.nodes, props.edges, props.highlightIds], render, { deep: true })
// 切布局后同样要 fit：力导向铺开 25 个节点时边界远超 600px 容器，不 fit 的话
// 层次布局会把上下两层直接裁掉（v7.51 点测第二轮的节点被裁就是这个原因）
watch(() => props.layout, () => {
  if (!cy || !props.nodes.length) return
  cy.layout(getLayout()).run()
})

// 主题切换（明/暗）时重渲染，保证边与文字颜色随主题变化
const startThemeWatch = () => {
  themeObserver = new MutationObserver(() => render())
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
}

const onResize = () => {
  if (cy) { cy.resize(); cy.fit(undefined, 30) }
}

onMounted(() => {
  render()
  startThemeWatch()
  window.addEventListener('resize', onResize)
})

onBeforeUnmount(() => {
  if (themeObserver) themeObserver.disconnect()
  window.removeEventListener('resize', onResize)
  tip.value = null
  if (cy) { cy.destroy(); cy = null }
})
</script>

<style scoped>
.kg-wrapper {
  position: relative;
  width: 100%;
}

/* hover 气泡：标签被截短后，完整名称/章节/难度在这里补回 */
.kg-tip {
  position: absolute;
  z-index: 6;
  pointer-events: none;
  max-width: 260px;
  padding: 7px 10px;
  border-radius: 8px;
  background: var(--bg-card, #fff);
  border: 1px solid var(--border-color, #e2e8f0);
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.14);
  font-size: 12px;
  line-height: 1.55;
}

.tip-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 2px;
  word-break: break-all;
}

.tip-row { color: var(--text-muted); }
.tip-risk { color: #ef4444; }

.kg-container {
  width: 100%;
  background: var(--bg-card);
  border-radius: 12px;
}

.kg-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  background: var(--bg-card);
  border: 1px dashed var(--border-color);
  border-radius: 12px;
  color: var(--text-muted);
}

.kg-empty-icon {
  width: 64px;
  height: 64px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, rgba(6, 182, 212, 0.12), rgba(59, 130, 246, 0.12));
  box-shadow: 0 6px 18px rgba(6, 182, 212, 0.18);
}

.kg-empty p {
  margin: 0;
  font-size: 15px;
  font-weight: 500;
  color: var(--text-primary);
}

.kg-empty span {
  font-size: 12px;
  opacity: 0.8;
}
</style>
