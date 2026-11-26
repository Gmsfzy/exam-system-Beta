<template>
  <el-dialog v-model="visible" title="代码片段管理" width="820px" :close-on-click-modal="false"
             append-to-body @open="refresh">
    <el-tabs v-model="lang">
      <el-tab-pane v-for="(label, key) in LANG_LABELS" :key="key" :name="key" :label="label" />
    </el-tabs>

    <div class="sn-bar">
      <el-button size="small" type="primary" :icon="Plus" @click="startCreate">新增自定义片段</el-button>
      <span class="sn-count">
        内置 {{ builtinCount }} 条 · 自定义 {{ customList.length }} 条 ·
        补全时自定义优先，同缩写会盖掉内置
      </span>
    </div>

    <el-table :data="rows" size="small" max-height="300" class="sn-table">
      <el-table-column prop="prefix" label="缩写" width="110" />
      <el-table-column prop="name" label="名称" width="150" />
      <el-table-column label="来源" width="86">
        <template #default="{ row }">
          <el-tag size="small" :type="row.custom ? 'success' : 'info'">{{ row.custom ? '自定义' : '内置' }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="desc" label="说明" min-width="180" show-overflow-tooltip />
      <el-table-column label="操作" width="130" align="right">
        <template #default="{ row }">
          <template v-if="row.custom">
            <el-button size="small" text @click="startEdit(row)">编辑</el-button>
            <el-button size="small" text type="danger" @click="askRemove(row)">删除</el-button>
          </template>
          <el-button v-else size="small" text @click="startFork(row)">存为自定义</el-button>
        </template>
      </el-table-column>
    </el-table>

    <!-- 编辑区：新建 / 编辑 / 从内置派生（会覆盖同缩写的自定义条目） -->
    <div v-if="form" class="sn-form">
      <div class="sn-form-row">
        <el-input v-model="form.prefix" size="small" class="sn-prefix" placeholder="缩写，如 myfor" />
        <el-input v-model="form.name" size="small" class="sn-name" placeholder="名称，可留空" />
        <el-input v-model="form.desc" size="small" class="sn-desc" placeholder="说明，显示在补全列表里" />
      </div>
      <el-input v-model="form.body" type="textarea" :rows="7" class="sn-body"
                placeholder="展开后的代码，按普通文本插入" />
      <div class="sn-form-tip">
        自定义片段按<b>纯文本</b>插入：正文里的 <code v-pre>${1:...}</code> 不会被当成 Tab 占位符（内置片段才是），
        适合贴你自己那套写法。缩进请直接用空格，运行前按语言自身语法即可。
      </div>
      <div class="sn-form-actions">
        <el-button size="small" @click="form = null">取消</el-button>
        <el-button size="small" type="primary" @click="doSave">保存</el-button>
      </div>
    </div>

    <p class="sn-boundary">
      片段存在本机浏览器（localStorage），换浏览器或清站点数据后只剩内置清单；
      不随项目目录交付，也不进数据库。
    </p>

    <template #footer>
      <el-button @click="visible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
// 代码片段管理（v7.30）：内置清单只读，自定义增删改在本机 localStorage
// 与 v7.29 笔记模板同口径：个人编码偏好不建表，代价（换浏览器即丢）在弹窗里写明白。
import { ref, computed } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import {
  LANG_LABELS, BUILTIN_SNIPPETS,
  loadCustomSnippets, upsertCustomSnippet, removeCustomSnippet, normalizeLang,
} from '../utils/codeSnippets'

const visible = defineModel({ type: Boolean, default: false })

const lang = ref('python')
const custom = ref({})
const form = ref(null)

const customList = computed(() => custom.value[normalizeLang(lang.value)] || [])
const builtinCount = computed(() => (BUILTIN_SNIPPETS[normalizeLang(lang.value)] || []).length)
const rows = computed(() => customList.value.concat(
  (BUILTIN_SNIPPETS[normalizeLang(lang.value)] || [])
    .filter(b => !customList.value.some(c => c.prefix.toLowerCase() === b.prefix.toLowerCase()))
))

function refresh() {
  custom.value = loadCustomSnippets()
}

function startCreate() {
  form.value = { prefix: '', name: '', desc: '', body: '', origin: 'custom' }
}

function startEdit(row) {
  form.value = { ...row }
}

// 从内置派生：把正文抄进表单再改，比让用户从零敲一版骨架省事
function startFork(row) {
  form.value = {
    prefix: row.prefix, name: row.name, desc: row.desc, body: row.body, origin: 'fork',
  }
}

function doSave() {
  const res = upsertCustomSnippet(form.value, lang.value)
  if (!res.ok) { ElMessage.error(res.error); return }
  form.value = null
  refresh()
  ElMessage.success('已保存到本机')
}

async function askRemove(row) {
  try {
    await ElMessageBox.confirm(`删除自定义片段「${row.prefix}」？内置的同名片段会重新生效`, '提示', { type: 'warning' })
  } catch (e) {
    return
  }
  const res = removeCustomSnippet(lang.value, row.prefix)
  if (!res.ok) { ElMessage.error(res.error); return }
  refresh()
  ElMessage.success('已删除')
}
</script>

<style scoped>
.sn-bar { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.sn-count { font-size: 12px; color: var(--text-muted, #909399); }
.sn-table { margin-bottom: 10px; }
.sn-form {
  border: 1px solid var(--border-color, #dcdfe6);
  border-radius: 8px;
  padding: 10px;
  background: rgba(127, 127, 127, 0.04);
}
.sn-form-row { display: flex; gap: 8px; margin-bottom: 8px; }
.sn-prefix { width: 150px; }
.sn-name { width: 190px; }
.sn-desc { flex: 1; }
.sn-body :deep(textarea) { font-family: Consolas, Menlo, monospace; font-size: 12.5px; }
.sn-form-tip { font-size: 12px; line-height: 1.6; color: var(--text-muted, #909399); margin: 6px 0; }
.sn-form-tip code { background: rgba(127, 127, 127, 0.14); padding: 0 4px; border-radius: 3px; }
.sn-form-actions { display: flex; justify-content: flex-end; gap: 8px; }
.sn-boundary { font-size: 12px; color: var(--text-muted, #909399); margin: 10px 0 0; }
</style>
