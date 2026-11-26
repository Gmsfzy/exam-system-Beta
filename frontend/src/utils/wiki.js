/**
 * v7.28 Obsidian 式双向链接的前端单一来源。
 *
 * 书写形态（与后端 api/learning_routes.py 的 _WIKI_RE 保持同一口径，改一处要同步另一处）：
 *   [[笔记标题]]            链接到同名笔记
 *   [[笔记标题|显示别名]]    链接但显示别名
 *   [[笔记标题#小节]]        定位到标题内小节（第一期只解析到笔记级，# 后内容忽略）
 *
 * 为什么不在 MdView 里写 markdown-it 自定义规则：
 *   双链依赖「该用户有哪些笔记」这份索引，而索引只有页面持有；把解析做成纯字符串替换，
 *   渲染层只负责把已解析好的 HTML 交给 markdown-it（它允许 HTML），比在 md 管道里塞
 *   业务依赖更干净，也不会污染教案/讲义等其它 MdView 调用方。
 */

const WIKI_RE = /\[\[([^\]\|#]{1,200})(?:#([^\]\|]*))?(?:\|([^\]]{1,200}))?\]\]/g

const escapeHtml = (s) => String(s)
  .replace(/&/g, '&amp;')
  .replace(/</g, '&lt;')
  .replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;')

/** 抽取正文里引用的所有目标标题（去重、保序），供图谱与反链在前端兜底计算 */
export function extractWikiTitles(text) {
  const out = []
  const seen = new Set()
  const src = String(text == null ? '' : text)
  let m
  WIKI_RE.lastIndex = 0
  while ((m = WIKI_RE.exec(src)) !== null) {
    const target = (m[1] || '').trim()
    if (target && !seen.has(target)) {
      seen.add(target)
      out.push(target)
    }
  }
  return out
}

/**
 * 把 [[...]] 替换成可点击的 wiki 链接 HTML。
 * index: Map/对象 { 标题: id }，命中即内部链接；未命中渲染为「待创建」，
 * 点击时抛给调用方去新建同名笔记 —— 这正是 Obsidian 里最上瘾的那一步。
 */
export function renderWikiLinks(text, index) {
  const src = String(text == null ? '' : text)
  if (!src.includes('[[')) return src
  const map = index || {}
  return src.replace(WIKI_RE, (raw, target, anchor, alias) => {
    const t = (target || '').trim()
    if (!t) return raw
    const sec = String(anchor || '').trim()
    // v7.35 小节链接：显示为「标题 › 小节」，并带 data-anchor 供页面精确滚动
    const label = escapeHtml((alias || (sec ? `${t} › ${sec}` : t)).trim())
    const known = Object.prototype.hasOwnProperty.call(map, t)
    const cls = known ? 'wiki-link' : 'wiki-link wiki-missing'
    // 用 span 不用 <a href>：DOMPurify 会剥掉 javascript: 协议，这里只靠 class +
    // data-wiki 做事件委托，不依赖链接语义
    return `<span class="${cls}" role="link" data-wiki="${escapeHtml(t)}"`
      + (sec ? ` data-anchor="${escapeHtml(sec)}"` : '')
      + ` title="${known ? '跳转到笔记：' : '尚未创建笔记：'}${escapeHtml(t)}`
      + `${sec ? ' › ' + escapeHtml(sec) : ''}">${label}</span>`
  })
}

/** 供事件委托读取被点击链接的目标标题 */
export function wikiTargetOf(el) {
  if (!el || !el.classList) return ''
  if (!el.classList.contains('wiki-link')) return ''
  return el.getAttribute('data-wiki') || ''
}

/** 从 Markdown 正文抽取标题大纲（Obsidian 右侧 Outline 面板） */
export function buildOutline(text) {
  const lines = String(text == null ? '' : text).split('\n')
  const out = []
  let inFence = false
  lines.forEach((line, i) => {
    if (/^\s*(```|~~~)/.test(line)) { inFence = !inFence; return }
    if (inFence) return
    const m = /^(#{1,6})\s+(.+?)\s*#*\s*$/.exec(line)
    if (!m) return
    out.push({
      level: m[1].length,
      text: m[2].trim(),
      line: i,
      slug: `h-${i}`,
    })
  })
  return out
}

// ── v7.34 属性面板：正文开头 YAML frontmatter 的读写（与后端 _parse_frontmatter 同口径） ──
// 只支持 Obsidian 常用的三种写法：`键: 值`、`键: [a, b]`、`键:\n  - a`。解析失败的键
// 原样保留在 entries 里（serialize 时按原行输出），避免用户手写的少数复杂结构被清掉。
const FM_RE = /^---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/
const FM_KEY_RE = /^([A-Za-z0-9_\-\u4e00-\u9fa5]+)\s*:\s*(.*)$/

function stripQuotes(s) {
  const t = String(s || '').trim()
  if ((t.startsWith('"') && t.endsWith('"')) || (t.startsWith("'") && t.endsWith("'"))) {
    return t.slice(1, -1)
  }
  return t
}

/** 解析 frontmatter：返回 { has, entries:[{key,value,raw?}], meta, body } */
export function parseFrontmatter(text) {
  const src = String(text == null ? '' : text)
  const m = FM_RE.exec(src)
  if (!m) return { has: false, entries: [], meta: {}, body: src }
  const lines = m[1].split('\n')
  const entries = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    i += 1
    if (!line.trim() || line.trim().startsWith('#')) continue
    const km = FM_KEY_RE.exec(line.trim())
    if (!km) { entries.push({ key: '', value: '', raw: line }); continue }
    const key = km[1]
    let raw = km[2].trim()
    if (!raw) {
      const arr = []
      while (i < lines.length && /^\s*-\s+/.test(lines[i])) {
        const item = stripQuotes(lines[i].replace(/^\s*-\s+/, ''))
        if (item) arr.push(item)
        i += 1
      }
      entries.push({ key, value: arr })
      continue
    }
    if (raw.startsWith('[') && raw.endsWith(']')) {
      raw = raw.slice(1, -1).split(',').map(s => stripQuotes(s)).filter(Boolean)
    } else {
      raw = stripQuotes(raw)
    }
    entries.push({ key, value: raw })
  }
  const meta = {}
  entries.forEach(e => { if (e.key) meta[e.key] = e.value })
  return { has: true, entries, meta, body: src.slice(m[0].length) }
}

export function stripFrontmatter(text) {
  return parseFrontmatter(text).body
}

function fmtValue(key, value) {
  const arr = Array.isArray(value)
  if (!arr && !String(value).trim()) return ''
  if (arr) {
    return `${key}:\n` + value.map(v => `  - ${String(v).trim()}`).join('\n')
  }
  const v = String(value).trim()
  // 含冒号/井号/引号的值加引号，避免被解析成键值或截断
  return `${key}: ${/[:#"']/.test(v) ? `"${v.replace(/"/g, '\\"')}"` : v}`
}

/**
 * 改写 frontmatter 中的若干键：值传 null / 空串 / 空数组表示删除该键。
 * 没有 frontmatter 且新值全为空时，正文原样返回（不多加一个空 --- 块）。
 */
export function upsertFrontmatter(text, patch = {}) {
  const { has, entries, body } = parseFrontmatter(text)
  const list = entries.map(e => ({ ...e }))
  Object.keys(patch).forEach((key) => {
    const value = patch[key]
    const idx = list.findIndex(e => e.key === key)
    const empty = value == null || value === ''
      || (Array.isArray(value) && !value.filter(Boolean).length)
    if (empty) {
      if (idx >= 0) list.splice(idx, 1)
      return
    }
    if (idx >= 0) list[idx].value = value
    else list.push({ key, value })
  })
  if (!has && !list.length) return body
  if (!list.length) return body
  const block = list.map((e) => {
    if (e.raw != null && !e.key) return e.raw
    return fmtValue(e.key, e.value)
  }).filter(Boolean).join('\n')
  return `---\n${block}\n---\n${body}`
}

export default {
  extractWikiTitles, renderWikiLinks, wikiTargetOf, buildOutline,
  parseFrontmatter, stripFrontmatter, upsertFrontmatter,
}
