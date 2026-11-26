<template>
  <div class="md-field">
    <div class="mf-bar">
      <button v-for="t in TOOLS" :key="t.key" type="button" class="mf-btn"
              :title="t.title" @click="apply(t)">{{ t.label }}</button>
      <!-- v7.28 Obsidian 式双链：敲 [[ 弹候选，也可点工具栏直接插一对括号 -->
      <button v-if="wikiTitles" type="button" class="mf-btn mf-btn-wiki"
              title="插入笔记双链 [[标题]]" @click="insertWikiPair">[[链]]</button>
      <span class="mf-spacer"></span>
      <el-button v-if="previewable" link size="small" @click="showPreview = !showPreview">
        {{ showPreview ? '收起预览' : '预览效果' }}
      </el-button>
    </div>
    <div class="mf-input-wrap" @paste="onPaste" @dragover.prevent="dragging = true"
         @dragleave="dragging = false" @drop.prevent="onDrop">
      <el-input ref="inputRef" :model-value="modelValue"
                type="textarea" :autosize="{ minRows, maxRows }" :maxlength="maxlength" :placeholder="placeholder"
                @update:model-value="v => emit('update:modelValue', v)" @keyup="onKeyUp" />
      <div v-if="dragging" class="mf-drop">松开即上传附件</div>
      <div v-if="wikiTitles && wikiPop.show" class="mf-wiki">
        <div class="mf-wiki-head">链接到笔记（↑↓ 已简化为直接点选，回车选首个）</div>
        <div v-for="t in wikiFiltered" :key="t" class="mf-wiki-item" @mousedown.prevent="pickWiki(t)">{{ t }}</div>
        <div v-if="!wikiFiltered.length" class="mf-wiki-empty" @mousedown.prevent="pickWiki(wikiPop.query)">
          无匹配，回车将新建笔记 [[{{ wikiPop.query }}]]
        </div>
      </div>
    </div>
    <div v-if="previewable && showPreview" class="mf-preview">
      <MdView :content="modelValue || '（暂无内容）'" />
    </div>
  </div>
</template>

<script setup>
// v7.24 文档字段编辑器：Markdown 工具栏 + 实时预览
// 覆盖需求里的富文本（粗体/标题/列表/表格/引用）、数学公式、化学式(mhchem)、
// 代码片段、流程图与思维导图（后端统一按 mermaid 围栏渲染），以及附件由外层组件负责。
import { ref, computed, reactive } from 'vue'
import MdView from './MdView.vue'

const props = defineProps({
  modelValue: { type: String, default: '' },
  minRows: { type: Number, default: 6 },
  maxRows: { type: Number, default: 14 },
  maxlength: { type: Number, default: 20000 },
  placeholder: { type: String, default: '支持 Markdown；工具栏可插入公式、化学式、代码、流程图与思维导图' },
  previewable: { type: Boolean, default: true },
  // v7.28 Obsidian 式双链候选标题；不传（默认 null）时本组件行为与以前完全一致
  wikiTitles: { type: Array, default: null },
  // v7.34 允许把粘贴/拖入的文件交给外层上传（图片走笔记配图，其它走附件）
  uploadEnabled: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'upload-file'])

const inputRef = ref(null)
const showPreview = ref(false)
const dragging = ref(false)

// ── v7.34 粘贴 / 拖拽文件：只把 File 抛给外层，上传与插入文本由页面决定 ──
function pickFiles(files) {
  if (!props.uploadEnabled || !files || !files.length) return false
  let hit = false
  for (const f of files) {
    if (f && f.size != null) { emit('upload-file', f); hit = true }
  }
  return hit
}

function onPaste(e) {
  const items = e.clipboardData && e.clipboardData.items
  if (!items) return
  const files = []
  for (const it of items) {
    if (it.kind === 'file') {
      const f = it.getAsFile()
      if (f) files.push(f)
    }
  }
  if (files.length && pickFiles(files)) e.preventDefault()
}

function onDrop(e) {
  dragging.value = false
  const files = e.dataTransfer && e.dataTransfer.files
  if (files && files.length) {
    pickFiles(files)
    e.preventDefault()
  }
}

const TOOLS = [
  { key: 'bold', label: 'B', title: '加粗 **文本**', wrap: ['**', '**'], sample: '加粗文本' },
  { key: 'italic', label: 'I', title: '斜体 *文本*', wrap: ['*', '*'], sample: '斜体文本' },
  { key: 'code', label: '</>', title: '行内代码 `code`', wrap: ['`', '`'], sample: 'code' },
  { key: 'h2', label: 'H2', title: '二级标题', prefix: '## ' },
  { key: 'list', label: '•', title: '项目列表', prefix: '- ' },
  { key: 'quote', label: '❝', title: '引用', prefix: '> ' },
  { key: 'table', label: '▦', title: '插入表格', block: '\n| 列 1 | 列 2 |\n| --- | --- |\n| 内容 | 内容 |\n' },
  { key: 'math', label: '∑', title: '行内数学公式 $...$', wrap: ['$', '$'], sample: 'E = mc^2' },
  { key: 'mathblock', label: '∑块', title: '块级数学公式 $$...$$', block: '\n$$\n\\int_0^1 x^2\\,dx = \\frac{1}{3}\n$$\n' },
  { key: 'chem', label: '⚗', title: '化学式 $\\ce{...}$', wrap: ['$\\ce{', '}$'], sample: 'H2SO4' },
  { key: 'codeblock', label: '{ }', title: '代码块', block: '\n```python\nprint("hello")\n```\n' },
  { key: 'flow', label: '流程', title: '流程图（mermaid）', block: '\n```mermaid\ngraph TD\n  A[开始] --> B{判断}\n  B -->|是| C[执行]\n  B -->|否| D[结束]\n```\n' },
  { key: 'mind', label: '导图', title: '思维导图（mermaid mindmap）', block: '\n```mermaid\nmindmap\n  root((主题))\n    分支一\n      要点\n    分支二\n      要点\n```\n' },
  { key: 'callout', label: '💡', title: '提示块 Callout', block: '\n> [!tip] 提示\n> 这里写提示内容，支持 Markdown。\n' },
  { key: 'embed', label: '嵌入', title: '嵌入图片 ![[图片名]]', wrap: ['![[', ']]'], sample: '图片名.png' },
]

function apply(tool) {
  const el = inputRef.value && inputRef.value.textarea
  const text = props.modelValue || ''
  const start = el ? el.selectionStart : text.length
  const end = el ? el.selectionEnd : text.length
  const selected = text.slice(start, end)
  let insert, caret

  if (tool.wrap) {
    const body = selected || tool.sample || ''
    insert = tool.wrap[0] + body + tool.wrap[1]
    caret = start + tool.wrap[0].length + body.length
  } else if (tool.prefix) {
    const lines = (selected || '列表项').split('\n')
    insert = lines.map(l => tool.prefix + l).join('\n')
    caret = start + insert.length
  } else {
    insert = tool.block || ''
    caret = start + insert.length
  }

  emit('update:modelValue', text.slice(0, start) + insert + text.slice(end))
  requestAnimationFrame(() => {
    if (!el) return
    el.focus()
    el.setSelectionRange(caret, caret)
  })
}

// ── v7.28 双链输入：只靠光标前的 [[ 片段判定是否弹候选，不改写任何已有输入逻辑 ──
const wikiPop = reactive({ show: false, query: '', from: -1 })

const wikiFiltered = computed(() => {
  const titles = props.wikiTitles || []
  const q = (wikiPop.query || '').trim()
  const hit = q
    ? titles.filter(t => t.toLowerCase().includes(q.toLowerCase()))
    : titles
  return hit.slice(0, 12)
})

function insertWikiPair() {
  const el = inputRef.value && inputRef.value.textarea
  const text = props.modelValue || ''
  const start = el ? el.selectionStart : text.length
  const end = el ? el.selectionEnd : text.length
  const selected = text.slice(start, end)
  const insert = '[[' + (selected || '') + ']]'
  emit('update:modelValue', text.slice(0, start) + insert + text.slice(end))
  requestAnimationFrame(() => {
    if (!el) return
    el.focus()
    const caret = start + insert.length
    el.setSelectionRange(caret, caret)
  })
}

function onKeyUp(e) {
  if (!props.wikiTitles) return
  if (e.key === 'Escape') { wikiPop.show = false; return }
  if (e.key === 'Enter') {
    if (wikiPop.show) {
      e.preventDefault()
      pickWiki(wikiFiltered.value[0] || wikiPop.query)
    }
    return
  }
  if (e.key.length > 1 && e.key !== 'Backspace' && e.key !== 'Delete') return
  const el = inputRef.value && inputRef.value.textarea
  if (!el) return
  const before = (props.modelValue || '').slice(0, el.selectionStart)
  const m = /\[\[([^\[\]]{0,40})$/.exec(before)
  if (m) {
    wikiPop.show = true
    wikiPop.query = m[1]
    wikiPop.from = before.length - m[0].length
  } else {
    wikiPop.show = false
  }
}

function pickWiki(title) {
  const t = String(title || '').trim()
  wikiPop.show = false
  if (!t) return
  const el = inputRef.value && inputRef.value.textarea
  const text = props.modelValue || ''
  const pos = el ? el.selectionStart : text.length
  let from = wikiPop.from
  if (from < 0 || text.slice(from, from + 2) !== '[[') from = text.lastIndexOf('[[', pos)
  if (from < 0) from = pos
  const next = text.slice(0, from) + '[[' + t + ']]' + text.slice(pos)
  emit('update:modelValue', next)
  const caret = from + t.length + 4
  requestAnimationFrame(() => {
    if (!el) return
    el.focus()
    el.setSelectionRange(caret, caret)
  })
}
</script>

<style scoped>
.md-field { width: 100%; }
.mf-input-wrap { position: relative; }
.mf-drop {
  position: absolute; inset: 0; z-index: 30; display: flex; align-items: center; justify-content: center;
  border: 2px dashed #06b6d4; border-radius: 8px; background: rgba(6, 182, 212, .1);
  color: #0e7490; font-size: 13px; pointer-events: none;
}
.mf-btn-wiki { color: #0891b2; border-color: #06b6d4; }
.mf-wiki {
  position: absolute; left: 12px; bottom: 8px; z-index: 20; min-width: 240px;
  max-height: 220px; overflow: auto; padding: 4px 0;
  border: 1px solid var(--el-border-color, #dcdfe6); border-radius: 8px;
  background: var(--el-bg-color, #fff); box-shadow: 0 6px 18px rgba(0, 0, 0, .12);
}
.mf-wiki-head { padding: 2px 10px 6px; font-size: 11px; color: var(--el-text-color-secondary, #909399); }
.mf-wiki-item { padding: 4px 10px; font-size: 13px; cursor: pointer; }
.mf-wiki-item:hover { background: rgba(6, 182, 212, .1); color: #0891b2; }
.mf-wiki-empty { padding: 4px 10px; font-size: 12px; cursor: pointer;
  color: var(--el-text-color-secondary, #909399); }
.mf-bar { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; margin-bottom: 6px; }
.mf-btn {
  min-width: 28px; height: 24px; padding: 0 6px; cursor: pointer;
  border: 1px solid var(--el-border-color, #dcdfe6); border-radius: 4px;
  background: var(--el-bg-color, #fff); color: var(--el-text-color-regular, #606266);
  font-size: 12px; line-height: 1;
}
.mf-btn:hover { color: var(--el-color-primary, #409eff); border-color: var(--el-color-primary, #409eff); }
.mf-spacer { flex: 1; }
.mf-preview {
  margin-top: 8px; padding: 10px 12px; max-height: 360px; overflow: auto;
  border: 1px dashed var(--el-border-color, #dcdfe6); border-radius: 8px;
  background: var(--el-fill-color-lighter, #fafafa);
}
</style>
