// 主数据跨模块互通（v7.47）：/api/majors、/api/courses 现在都带 origin 标记，
// 自我学习代建的「自由学习空间」容器不再被后端屏蔽，改由前端分组呈现：
// 真实专业在前，自由学习空间独立成组且默认收起，需要时手动展开。
import { computed, ref } from 'vue'

export const ORIGIN_SELF_LEARN = 'self_learn'

export const isSelfLearnItem = (item) => !!item && item.origin === ORIGIN_SELF_LEARN

/**
 * 按 origin 把目录列表分成两组。
 * @param {import('vue').Ref<Array>|Function} listRef 列表 ref 或取值函数
 * @param {{keepId?: Function}} options keepId 返回当前选中 id：选中项属于收起组时
 *        自动展开该组，否则下拉框会退化成显示裸 id。
 */
export function useCatalogGroups(listRef, options = {}) {
  const showSelfLearn = ref(false)

  const all = computed(() => {
    const raw = typeof listRef === 'function' ? listRef() : (listRef && listRef.value)
    return Array.isArray(raw) ? raw : []
  })
  const realItems = computed(() => all.value.filter((x) => !isSelfLearnItem(x)))
  const selfLearnItems = computed(() => all.value.filter(isSelfLearnItem))

  // 收起状态下默认不显示容器组；但当前选中项就在容器组里时必须露出来，
  // 否则 label 找不到匹配 option，下拉框会直接显示 id。
  const shownSelfItems = computed(() => {
    if (showSelfLearn.value) return selfLearnItems.value
    const keep = options.keepId ? options.keepId() : null
    if (keep != null && keep !== '' && selfLearnItems.value.some((x) => x.id === keep)) {
      return selfLearnItems.value
    }
    return []
  })

  return {
    showSelfLearn,
    realItems,
    selfLearnItems,
    shownSelfItems,
    hasSelfLearn: computed(() => selfLearnItems.value.length > 0),
  }
}

/** 分组下拉的组标题，带上来源说明与数量。 */
export const SELF_LEARN_GROUP_LABEL = (count) =>
  `自由学习空间 · ${count} 项（来自自我学习）`
