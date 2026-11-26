<template>
  <div ref="host" class="code-editor" :style="{ height }"></div>
</template>

<script setup>
// Monaco 封装（v6.6 起用于笔记本单元 / OJ 作答 / 竞赛评分脚本）。
// v7.30 加入 IDE 式编辑手感：Tab 智能分派 + 代码块联想 + 运行/保存快捷键。
// v7.31 报错标红：JS 走 monaco ts worker 纯前端语法检查；Python/Java/C/C++
//   走后端只读 /api/notebooks/lint（静态 compile / 只编译，不执行代码）。
//
// 为什么 Tab 不直接绑成一条自定义命令了之：
//   Monaco 原生已经能把「补全列表可见则接受」「多行选区整体缩进」两件事做对，
//   真正缺的只有「光标紧跟闭合括号/引号时跳出」和「光标前正好是一个完整片段缩写时展开」。
//   所以这里接管 Tab 只做**分派**：能交给原生的统统 trigger('tab') 交回，
//   判定不了的情形一律退回原生缩进——宁可少一个便利，不可让 Tab 变得不可预期。
import { ref, onMounted, onBeforeUnmount, watch } from 'vue'
import * as monaco from 'monaco-editor'
import axios from 'axios'
// Vite 原生 ?worker：基座 worker 供 Monarch 语言（python/java/c/...），
// ts worker 让 javascript 单元获得纯前端语法标红（v7.31）
import editorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker'
import tsWorker from 'monaco-editor/esm/vs/language/typescript/ts.worker?worker'
import jsonWorker from 'monaco-editor/esm/vs/language/json/json.worker?worker'
import { buildSuggestions, exactSnippet, normalizeLang, stripPlaceholders } from '../utils/codeSnippets'

self.MonacoEnvironment = {
  getWorker(_, label) {
    if (label === 'javascript' || label === 'typescript') return new tsWorker()
    if (label === 'json') return new jsonWorker()
    return new editorWorker()
  },
}

const props = defineProps({
  modelValue: { type: String, default: '' },
  language: { type: String, default: 'python' },
  readonly: { type: Boolean, default: false },
  height: { type: String, default: '360px' },
  // 关掉则退回 v7.29 之前的纯高亮行为（个别嵌入场景不想弹提示时用）
  intellisense: { type: Boolean, default: true },
})
const emit = defineEmits(['update:modelValue', 'run', 'save'])

const host = ref(null)
let editor = null
let silent = false

const theme = () =>
  (document.documentElement.classList.contains('dark') ? 'vs-dark' : 'vs')

// ─────────────── 片段/术语补全 provider（模块级，每种语言只注册一次）───────────────

const registered = new Set()

/** 光标前紧邻的完整单词（无则空串）；provider 与 Tab 分派共用同一识别口径。 */
function word_of(textBefore) {
  return (/([A-Za-z_][A-Za-z0-9_-]*)$/.exec(textBefore) || ['', ''])[1]
}

function ensureProviders() {
  for (const lang of ['python', 'java', 'c', 'cpp', 'javascript', 'sql', 'asm']) {
    if (registered.has(lang)) continue
    registered.add(lang)
    monaco.languages.registerCompletionItemProvider(lang, {
      triggerCharacters: ['.'],
      provideCompletionItems(model, position) {
        const key = normalizeLang(lang)
        // 取光标前的完整单词：`fo` → 命中 for；`print(` 后的空词 → 给全量清单
        const line = model.getLineContent(position.lineNumber)
        const before = line.slice(0, position.column - 1)
        // 刚输入点号时不给清单（复查发现）：我们没有成员数据，返回全量片段会被
        // snippetSuggestions:'top' 顶到最前，把真正有用的文档词候选淹没
        if (!word_of(before) && /\.$/.test(before)) return { suggestions: [] }
        const word = word_of(before)
        const wordRange = before.length >= word.length
          ? new monaco.Range(position.lineNumber, before.length - word.length + 1,
                             position.lineNumber, position.column)
          : new monaco.Range(position.lineNumber, position.column,
                             position.lineNumber, position.column)
        const items = buildSuggestions(key, word).map((s, i) => ({
          ...s,
          kind: s.isSnippet && s.detail && s.detail.startsWith('代码块')
            ? monaco.languages.CompletionItemKind.Snippet
            : monaco.languages.CompletionItemKind.Text,
          insertTextRules: s.isSnippet
            ? monaco.languages.CompletionItemInsertTextRule.InsertAsSnippet
            : monaco.languages.CompletionItemInsertTextRule.None,
          range: wordRange,
        }))
        return { suggestions: items }
      },
    })
  }
}

// ─────────────── Tab 分派所需的两个小判定 ───────────────

const CLOSERS = { ')': '(', ']': '[', '}': '{' }

/** 光标是否紧贴一个「与前面某开括号配对」的闭合括号。按当前行的括号栈判断。 */
function sitAtClosingBracket(lineBefore, charAfter) {
  if (!CLOSERS[charAfter]) return false
  const stack = []
  let inStr = null
  for (let i = 0; i < lineBefore.length; i++) {
    const ch = lineBefore[i]
    if (inStr) {
      if (ch === '\\') { i++; continue }
      if (ch === inStr) inStr = null
      continue
    }
    if (ch === '"' || ch === "'" || ch === '`') { inStr = ch; continue }
    if (ch === '(' || ch === '[' || ch === '{') stack.push(ch)
    else if (CLOSERS[ch]) {
      if (stack[stack.length - 1] === CLOSERS[ch]) stack.pop()
    }
  }
  return stack.length > 0 && stack[stack.length - 1] === CLOSERS[charAfter]
}

/** 光标是否紧贴引号右半边（同行引号数为奇数 → 说明仍在串内）。 */
function sitInsideQuote(lineBefore, charAfter) {
  if (charAfter !== '"' && charAfter !== "'") return false
  let count = 0
  for (let i = 0; i < lineBefore.length; i++) {
    if (lineBefore[i] === '\\') { i++; continue }
    if (lineBefore[i] === charAfter) count++
  }
  return count % 2 === 1
}

/**
 * suggest 列表是否可见。两个坑（都是浏览器实测+源码取证）：
 * ① fixedOverflowWidgets 会把面板挂到编辑器子树外，从 getDomNode() 往下找永远命中不了；
 * ② 页面上同时开着多个编辑器（笔记本每单元一个），全局找 .suggest-widget 会拿到其他
 *   单元那个隐藏的面板误判。所以走 per-editor 的 suggestController 拿自己实例的面板节点，
 *   看它自己的 visible class（suggestWidget.js 的 _setState 加/remove）。
 * 取不到一律按不可见处理——Tab 退化为原生缩进，安全。
 */
function suggestWidgetVisible(ed) {
  try {
    const c = ed.getContribution('editor.contrib.suggestController')
    const node = c && c.widget && c.widget.value && c.widget.value.element && c.widget.value.element.domNode
    if (node) return node.classList.contains('visible')
  } catch (e) { /* 版本结构漂移，退回 DOM 查找 */ }
  try {
    const node = ed.getDomNode()
    const w = node && node.querySelector('.suggest-widget')
    return !!(w && w.classList.contains('visible'))
  } catch (e) {
    return false
  }
}

// ─────────────── 后端报错标红（v7.31）───────────────
// 只对后端四语言发请求；javascript 由 ts worker 本地完成，其余（sql/asm…）不检查。
// 全部失败路径静默清标记：lint 是锦上添花，绝不允许它弹 toast 或拦编辑。
const BACKEND_LINT_LANGS = ['python', 'java', 'c', 'cpp']
const LINT_DEBOUNCE_MS = 600
let lintTimer = null
let lintSeq = 0   // 竞态守卫：只采纳最后一次请求的结果

async function runBackendLint(ed) {
  const model = ed.getModel()
  if (!model) return
  const lang = model.getLanguageId()
  if (!BACKEND_LINT_LANGS.includes(lang)) return
  const source = model.getValue()
  if (!source.trim()) {
    monaco.editor.setModelMarkers(model, 'lint', [])
    return
  }
  const seq = ++lintSeq
  try {
    // 用裸 axios 而非 utils/request：后者的拦截器会在 401 跳登录、429 弹 toast，
    // 对一个输入防抖的静默检查接口全是灾难；Bearer 手工挂，CSRF 由 Bearer 豁免
    const resp = await axios.post('/api/notebooks/lint',
      { language: lang, source },
      { headers: localStorage.getItem('token')
          ? { Authorization: `Bearer ${localStorage.getItem('token')}` }
          : {},
        timeout: 10000 })
    if (seq !== lintSeq) return  // 已有更新的一次输入在飞（或编辑器已卸载），丢弃旧响应
    if (model.isDisposed()) return
    const markers = (resp.data?.markers || []).map(m => ({
      severity: monaco.MarkerSeverity.Error,
      startLineNumber: m.line, endLineNumber: m.endLine || m.line,
      startColumn: m.column, endColumn: m.endColumn || (m.column + 1),
      message: m.message,
    }))
    monaco.editor.setModelMarkers(model, 'lint', markers)
  } catch (e) {
    // 网络/服务异常：清掉旧标记继续编辑，不报错不打扰
    if (seq === lintSeq && model) monaco.editor.setModelMarkers(model, 'lint', [])
  }
}

function scheduleLint(ed) {
  if (lintTimer) clearTimeout(lintTimer)
  lintTimer = setTimeout(() => runBackendLint(ed), LINT_DEBOUNCE_MS)
}

// ─────────────── 编辑器装配 ───────────────

onMounted(() => {
  if (props.intellisense) ensureProviders()

  editor = monaco.editor.create(host.value, {
    value: props.modelValue || '',
    language: props.language,
    theme: theme(),
    readOnly: props.readonly,
    minimap: { enabled: false },
    fontSize: 13,
    lineNumbers: 'on',
    scrollBeyondLastLine: false,
    automaticLayout: true,
    tabSize: 4,
    wordWrap: 'off',
    padding: { top: 8, bottom: 8 },

    // ── 联想与 Tab（IDEA 手感的四个开关）──
    tabCompletion: 'on',                       // 列表可见时 Tab 接受补全项
    snippetSuggestions: 'top',                 // 代码块片段排在最前
    suggestSelection: 'first',                 // 默认高亮第一项，Tab 不用先按方向键
    acceptSuggestionOnEnter: 'on',             // Enter 也可接受（与 Tab 并存）
    acceptSuggestionOnCommitCharacter: true,   // 输入 . ( 等直接落定
    quickSuggestions: { other: true, comments: false, strings: true },
    suggest: { showWords: true, snippetsSupported: true, locality: true },
    wordBasedSuggestions: 'currentLanguage',   // 文档内已有标识符补全，零后端
    // ── 缩进与括号视觉辅助 ──
    autoIndent: 'advanced',                    // Python 冒号后回车自动缩进一级
    insertSpaces: true,
    detectIndentation: false,                  // 别因为片段带 Tab 就整体改缩进策略
    matchingBrackets: 'always',
    bracketPairColorization: { enabled: true },
    guides: { bracketPairs: 'active', indentation: true },
    renderLineHighlight: 'all',
    highlightActiveLineGutter: true,
    smoothScrolling: true,
    // 关键：笔记本单元外层是 overflow:hidden 的圆角卡片，不开这个补全列表会被裁一半
    fixedOverflowWidgets: true,
    scrollbar: { verticalScrollbarSize: 8, horizontalScrollbarSize: 8 },
    overviewRulerLanes: 0,
  })

  editor.onDidChangeModelContent(() => {
    if (silent) return
    emit('update:modelValue', editor.getValue())
    if (props.intellisense && !props.readonly) scheduleLint(editor)
  })

  // 首次打开就把存量代码查一遍（只读回显/已有错误也要标红）
  if (props.intellisense) runBackendLint(editor)

  if (props.intellisense && !props.readonly) bindKeybindings(editor)
})

/**
 * 快捷键绑定。addCommand 是 per-editor 的，宿主没监听 run/save 时点了没反应，
 * 但 Ctrl+S 仍会被编辑器吃掉——这正是想要的：浏览器「收藏此网页」弹窗很烦人。
 */
function bindKeybindings(ed) {
  const KEY = monaco.KeyMod
  const CODE = monaco.KeyCode

  // Ctrl/Cmd + Enter 运行当前单元；Ctrl/Cmd + S 保存
  ed.addCommand(KEY.CtrlCmd | CODE.Enter, () => emit('run'))
  ed.addCommand(KEY.CtrlCmd | CODE.KeyS, () => emit('save'))

  // Tab 智能分派：交回原生的场景占多数，只有两种情形自己处理
  ed.addCommand(CODE.Tab, () => {
    const selection = ed.getSelection()
    if (!selection) { ed.trigger('keyboard', 'tab', null); return }

    // 1) 补全列表可见 → 显式接受高亮项。不能 trigger('tab')：命令分发不走
    //    suggestWidgetVisible+Tab 的键位解析，实测会插成缩进；
    //    acceptSelectedSuggestion 自带前置条件（可见且有焦点项），误调即空操作。
    if (suggestWidgetVisible(ed)) { ed.trigger('keyboard', 'acceptSelectedSuggestion', null); return }
    // 1.5) snippet 展开中（接受代码块后还有多停靠点）→ 跳下一个。
    //      我们的 addCommand 权重高于原生 jumpToNextSnippetPlaceholder 键位，必须显式分派；
    //      _session 是内部字段，读不到就继续往下走（退化为普通缩进）。
    try {
      const sc = ed.getContribution('snippetController2')
      if (sc && sc._session) { ed.trigger('keyboard', 'jumpToNextSnippetPlaceholder', null); return }
    } catch (e) { /* 忽略，不拦 Tab */ }
    // 2) 有选区 → 交回 Monaco（多行整体缩进 / 反缩进由 Shift+Tab 承担）
    if (!selection.isEmpty()) { ed.trigger('keyboard', 'tab', null); return }

    const model = ed.getModel()
    const line = model.getLineContent(selection.positionLineNumber)
    const col = selection.positionColumn
    const before = line.slice(0, col - 1)
    const charAfter = line[col - 1] || ''

    // 3) 光标紧贴闭合括号或引号右半边 → 跳出（IDEA 的「将光标移出括号」）
    if (sitAtClosingBracket(before, charAfter) || sitInsideQuote(before, charAfter)) {
      ed.trigger('keyboard', 'cursorRight', null)
      return
    }

    // 4) 光标前正好是唯一匹配的片段缩写，且光标后紧跟的不是单词字符 → 直接展开
    //    （复查补的守卫：`if|else` 中间按 Tab 若照常展开，残留的 `else` 会吊在
    //    展开结果末行变成 `    passelse` 脏文本；IDEA 也只在词尾展开）
    const word = word_of(before)
    const snip = (word && !/[A-Za-z0-9_-]/.test(charAfter))
      ? exactSnippet(normalizeLang(model.getLanguageId()), word) : null
    if (snip) {
      // 自定义片段走原文插入：与补全列表路径（InsertAsText）保持同一语义，
      // 正文里的 `${1:}` 字面量（正则/金额）两条路径要么都保留要么都展开，不能一头一尾两套文本
      let text, stops
      if (snip.custom) {
        text = snip.body
        stops = []
      } else {
        ({ text, stops } = stripPlaceholders(snip.body))
      }
      const startColumn = col - word.length
      ed.executeEdits('code-snippet', [{
        range: new monaco.Range(selection.positionLineNumber, startColumn,
                                selection.positionLineNumber, col),
        text,
      }])
      const first = stops.find(s => s.len > 0) || stops[0]
      if (first) {
        ed.setSelection(new monaco.Range(selection.positionLineNumber,
                                         startColumn + first.start,
                                         selection.positionLineNumber,
                                         startColumn + first.start + first.len))
      }
      ed.focus()
      return
    }

    // 5) 其余一律正常缩进
    ed.trigger('keyboard', 'tab', null)
  })

  // Shift+Tab 反缩进交回原生即可，但我们要保证它不被上面这条抢走：显式绑一条空的
  // 处理会把原生行为也吃掉，故这里什么都不做——Monaco 的 shiftTab 是独立键位。
}

watch(
  () => props.modelValue,
  (val) => {
    if (!editor) return
    const cur = editor.getValue()
    if (val !== cur) {
      silent = true
      editor.setValue(val || '')
      silent = false
    }
  }
)

watch(
  () => props.language,
  (lang) => {
    // v7.23 多语言：单元/题目切换语言时同步 Monaco 高亮（java/c/cpp/javascript 内置支持）
    const model = editor && editor.getModel()
    if (model) monaco.editor.setModelLanguage(model, lang || 'python')
    // 切语言后旧语言的 markers 不再成立：立即清掉并按新语言重查（v7.31）
    if (model) monaco.editor.setModelMarkers(model, 'lint', [])
    if (editor && props.intellisense) runBackendLint(editor)
  }
)

watch(
  () => props.readonly,
  (v) => editor && editor.updateOptions({ readOnly: !!v })
)

onBeforeUnmount(() => {
  if (lintTimer) { clearTimeout(lintTimer); lintTimer = null }
  lintSeq++  // 作废在飞请求，卸载后回调不再碰 model
  if (editor) {
    const model = editor.getModel()
    if (model) monaco.editor.setModelMarkers(model, 'lint', [])
    editor.dispose()
    editor = null
  }
})
</script>

<style scoped>
.code-editor {
  width: 100%;
  border: 1px solid var(--border-color, #dcdfe6);
  border-radius: 10px;
  overflow: hidden;
}
</style>
