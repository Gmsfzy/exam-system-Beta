// 笔记模板（v7.29 Obsidian Templates 轻量版）
//
// 为什么放 localStorage 而不是建模板表：模板是「我个人开头怎么写」的写作偏好，
// 没有跨人共享/权限/统计需求，为它建表要多背一套镜像对账与级联清理；而且服务端
// 存模板会带来「换设备静默覆盖用户自己改过的模板」这类更难收拾的问题。
// 代价如实写清：模板只在本机浏览器，换浏览器/清站点数据即回到内置三套。
const KEY = 'note_templates_v1'

// 内置模板：正文都是 Markdown，`{{...}}` 占位符在插入时替换
export const BUILTIN_TEMPLATES = [
  {
    id: 'builtin-class',
    name: '课堂笔记',
    builtin: true,
    content: [
      '# {{title}}',
      '',
      '> {{date}} · 课程：',
      '',
      '## 这节课讲了什么',
      '',
      '- ',
      '',
      '## 关键概念与公式',
      '',
      '行内公式写法：$E = mc^2$；独立一行用 `$$` 包起来。',
      '',
      '## 没听懂的地方',
      '',
      '- ',
      '',
      '## 关联笔记',
      '',
      '- [[',
    ].join('\n'),
  },
  {
    id: 'builtin-mistake',
    name: '错题复盘',
    builtin: true,
    content: [
      '# {{title}}',
      '',
      '> {{date}}',
      '',
      '## 题目',
      '',
      '（贴题干或截图）',
      '',
      '## 我当时怎么做的',
      '',
      '- ',
      '',
      '## 正解与卡点',
      '',
      '- ',
      '',
      '## 下次怎么避免',
      '',
      '- ',
    ].join('\n'),
  },
  {
    id: 'builtin-concept',
    name: '概念卡',
    builtin: true,
    content: [
      '# {{title}}',
      '',
      '**一句话定义**：',
      '',
      '**为什么需要它**：',
      '',
      '**最小例子**：',
      '',
      '**容易混的东西**：[[]]',
      '',
      '**出处**：',
    ].join('\n'),
  },
]

function todayStr() {
  const d = new Date()
  const p = (x) => String(x).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function timeStr() {
  const d = new Date()
  const p = (x) => String(x).padStart(2, '0')
  return `${p(d.getHours())}:${p(d.getMinutes())}`
}

/** 占位符替换：{{date}} {{time}} {{title}}；标题为空时留占位让用户自己填 */
export function renderTemplate(content, ctx = {}) {
  const map = {
    date: ctx.date || todayStr(),
    time: ctx.time || timeStr(),
    title: ctx.title || '未命名',
  }
  return String(content || '').replace(/\{\{(date|time|title)\}\}/g,
    (_, k) => map[k])
}

function readCustom() {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || '[]')
    return Array.isArray(raw) ? raw.filter(t => t && t.name && typeof t.content === 'string') : []
  } catch (e) {
    return []
  }
}

function writeCustom(list) {
  try {
    localStorage.setItem(KEY, JSON.stringify(list))
  } catch (e) { /* 隐私模式写不进，内置模板仍可用 */ }
}

/** 内置 + 自定义，统一按「可直接给 el-dropdown 渲染」的形状给出 */
export function listTemplates() {
  return [
    ...BUILTIN_TEMPLATES,
    ...readCustom().map(t => ({ ...t, builtin: false })),
  ]
}

export function saveTemplate(tpl) {
  const name = String((tpl && tpl.name) || '').trim().slice(0, 30)
  const content = String((tpl && tpl.content) || '')
  if (!name) return { ok: false, message: '模板名不能为空' }
  if (!content.trim()) return { ok: false, message: '模板正文不能为空' }
  if (content.length > 4000) return { ok: false, message: '模板正文上限 4000 字' }
  const list = readCustom()
  const hit = list.find(t => t.name === name)
  if (hit) {
    hit.content = content
  } else {
    list.push({ id: 'custom-' + Date.now(), name, content })
  }
  writeCustom(list)
  return { ok: true, message: hit ? `已更新模板「${name}」` : `已保存模板「${name}」` }
}

export function removeTemplate(id) {
  const list = readCustom()
  const next = list.filter(t => t.id !== id)
  if (next.length === list.length) return false   // 内置模板不可删，直接不动
  writeCustom(next)
  return true
}
