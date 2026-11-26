/**
 * v7.28 选项归一单一来源：题目 options 到「可渲染 + 可提交」列表的唯一转换器。
 *
 * 背景（教授报告条目 3 与 5 的共同上游）：
 * - 后端 Question.options / CompetitionQuestion.options 都是 database/types.py 的
 *   JSONType 列，process_result_value 会 json.loads，因此**接口下发到前端的一律是数组**，
 *   不是 JSON 字符串。
 * - 旧写法 JSON.parse(optionsStr) 传入数组会先 String(arr) 再解析，必然抛异常，
 *   被 catch 静默吞成 [] → 选择题选项区整个不渲染。
 *
 * 约定：
 * - 数组形态按位置编号 A/B/C…，与 exam_engine.display_options 的重新编号口径一致，
 *   学生提交的字母即「位置」，判分时由后端 map_letters 反映射回原始索引，
 *   所以本函数只负责展示，绝不改变键的语义。
 * - 文本自带 "A. " / "A、" / "A)" 前缀时剥掉，避免与位置标签重复显示；
 *   正则与后端 exam_engine._OPT_PREFIX 保持同一口径。
 * - 对象形态 {A: "..."} 为历史兜底，原样取其键，不做剥前缀处理。
 */

const OPT_PREFIX = /^\s*[A-Za-z]\s*[.、:：)]\s*/
const LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'

export function normalizeOptions(options) {
  if (options == null || options === '') return []

  let parsed = options
  if (typeof parsed === 'string') {
    try {
      parsed = JSON.parse(parsed)
    } catch {
      return []
    }
  }

  if (Array.isArray(parsed)) {
    return parsed
      .filter(v => v !== null && v !== undefined && String(v).trim() !== '')
      .map((raw, i) => ({
        key: LETTERS[i] || String(i + 1),
        value: String(raw).replace(OPT_PREFIX, ''),
      }))
  }

  if (typeof parsed === 'object') {
    return Object.entries(parsed).map(([key, value]) => ({ key, value }))
  }

  return []
}

/** 标签字母 → 下标，供多选题回显与提交时还原顺序 */
export function optionIndexByKey(key) {
  const idx = LETTERS.indexOf(String(key || '').toUpperCase())
  return idx
}

/**
 * 取「原文数组」，不剥字母前缀、不编 key。
 * 用于题库管理页的选项编辑回填：那里回填的内容会被直接写回数据库，
 * 剥前缀等于篡改教师录入的原始选项文本，因此必须保真。
 */
export function toOptionTexts(options) {
  if (options == null || options === '') return []

  let parsed = options
  if (typeof parsed === 'string') {
    try {
      parsed = JSON.parse(parsed)
    } catch {
      return []
    }
  }

  if (Array.isArray(parsed)) {
    return parsed.map(v => (v == null ? '' : String(v)))
  }
  if (typeof parsed === 'object') {
    return Object.values(parsed).map(v => (v == null ? '' : String(v)))
  }
  return []
}

export default normalizeOptions
