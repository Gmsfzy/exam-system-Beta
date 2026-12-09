<template>
  <div class="mat-page">
    <div class="page-head">
      <h2>📚 资料库</h2>
      <div class="head-right">
        <el-tag v-if="quota" size="small" :type="quota.unlimited ? 'success' : (quota.remaining > 0 ? 'info' : 'danger')">
          {{ quota.unlimited ? 'AI 额度：教师不限量' : `今日 AI 剩 ${quota.remaining}/${quota.daily_limit}` }}
        </el-tag>
        <el-input v-model="filters.q" placeholder="搜索标题/内容" clearable style="width: 200px"
                  @keyup.enter="loadMaterials" @clear="loadMaterials" />
        <!-- v7.54 汇总检索：本页只搜「我的资料」，想找一篇写过的笔记得人先想起它不在这里 -->
        <el-button size="small" @click="openSearch">🔍 全域检索</el-button>
        <el-select v-model="filters.kind" placeholder="全部类型" clearable style="width: 150px" @change="loadMaterials">
          <el-option v-for="o in kindOptions" :key="o.kind" :value="o.kind" :label="o.name" />
        </el-select>
        <!-- v7.53：从「我的知识点」带 ?kp= 进来要看得见是被谁筛的，否则空页会被读成整个库被清了 -->
        <el-tag v-if="filters.kp" size="small" type="warning" effect="plain" closable
                @close="clearCat()">🎯 知识点：{{ kpFilterName || '#' + filters.kp }}</el-tag>
        <!-- v7.58 知识点索引：专业/课程/章节/未挂桶四个层级的当前选中态，同样可关 -->
        <el-tag v-if="catText" size="small" type="warning" effect="plain" closable
                @close="clearCat()">🗂 {{ catText }}</el-tag>
        <!-- v7.44 公开资料栏才有排序（沿用原学习广场的热度口径：浏览 + 收藏×5）-->
        <el-radio-group v-if="nav === 'public'" v-model="publicSort" size="small" @change="loadMaterials">
          <el-radio-button value="latest">最新</el-radio-button>
          <el-radio-button value="hot">最热</el-radio-button>
        </el-radio-group>
        <el-button v-if="canBatch" :type="batchMode ? 'warning' : 'default'" plain @click="toggleBatch">{{ batchMode ? '退出批量' : '批量管理' }}</el-button>
        <el-button @click="openFolderCreate">新建文件夹</el-button>
        <el-button @click="openEdit(null)">新建资料</el-button>
        <el-button type="primary" @click="genVisible = true">AI 生成</el-button>
      </div>
    </div>

    <!-- v7.54 批量工具条：只在批量态且有勾选时出现，删除这种不可逆动作靠 popconfirm 二次确认 -->
    <div v-if="batchMode && selected.length" class="batch-bar">
      <span class="batch-count">已选 {{ selected.length }} 份</span>
      <el-select v-model="batchFolder" size="small" placeholder="移到文件夹" style="width: 170px" clearable>
        <el-option label="未归类（移出文件夹）" :value="0" />
        <el-option v-for="f in folders" :key="f.id" :label="`移到「${f.name}」`" :value="f.id" />
      </el-select>
      <el-button size="small" :disabled="batchFolder === null || batchFolder === ''" :loading="batching" @click="batchMove">移动</el-button>
      <el-button size="small" :loading="batching" @click="batchPublic(true)">设为公开</el-button>
      <el-button size="small" :loading="batching" @click="batchPublic(false)">取消公开</el-button>
      <el-popconfirm title="删除选中的资料？收藏与作业引用一并清理，不可恢复" width="260" @confirm="batchDelete">
        <template #reference><el-button size="small" type="danger" :loading="batching">删除</el-button></template>
      </el-popconfirm>
      <el-button size="small" text @click="selected = []">清空选择</el-button>
    </div>

    <div class="mat-body">
      <!-- 左侧：文件夹/收藏导航 + 按生成类型归档 -->
      <div class="folder-panel" :style="{ width: colW.folder + 'px' }">
        <div class="folder-item" :class="{ active: nav === 'all' && !filters.kind }" @click="setNav('all')">
          <span>全部资料</span>
        </div>
        <div class="folder-item" :class="{ active: nav === 'fav' }" @click="setNav('fav')">
          <span>⭐ 我的收藏</span>
        </div>
        <!-- v7.44 学习广场下线后，公开资料浏览收敛到本栏：收藏要有「发现」入口，否则只剩取消收藏 -->
        <div class="folder-item" :class="{ active: nav === 'public' }" @click="setNav('public')">
          <span>🌐 公开资料</span>
        </div>
        <el-divider content-position="left">按类型归档</el-divider>
        <div v-for="g in kindGroups" :key="g.kind" class="folder-item kind-item"
             :class="{ active: filters.kind === g.kind, zero: !g.count }"
             @click="setKind(g.kind)">
          <span class="folder-name">{{ KIND_ICON[g.kind] || '📄' }} {{ g.name }}</span>
          <span class="folder-count">{{ g.count }}</span>
        </div>
        <el-divider content-position="left">知识点索引</el-divider>
        <!-- v7.58：专业→课程→章节→知识点 四级树，节点只从「真的沉淀过资料」的知识点聚合
             （新端点 /learning/materials/index），树上每个数字都点得出对应列表 -->
        <div v-loading="idxLoading" class="kp-tree">
          <template v-for="mj in idx.majors" :key="'m' + mj.major_id">
            <div class="tree-row lvl-major" :class="{ active: catKey === 'major:' + mj.major_id, dead: !mj.major_id }"
                 @click="pickCat('major', mj)">
              <span class="tree-caret" @click.stop="toggleOpen(openM, mj.major_id)">{{ openM[mj.major_id] ? '▾' : '▸' }}</span>
              <span class="tree-name">🏛 {{ mj.major_name }}</span>
              <span class="tree-count">{{ mj.material_count }}</span>
            </div>
            <template v-if="openM[mj.major_id]">
              <div v-for="co in mj.courses" :key="'c' + co.course_id">
                <div class="tree-row lvl-course" :class="{ active: catKey === 'course:' + co.course_id, dead: !co.course_id }"
                     @click="pickCat('course', co)">
                  <span class="tree-caret" @click.stop="toggleOpen(openC, co.course_id)">{{ openC[co.course_id] ? '▾' : '▸' }}</span>
                  <span class="tree-name">📘 {{ co.name }}</span>
                  <span class="tree-count">{{ co.material_count }}</span>
                </div>
                <template v-if="openC[co.course_id]">
                  <div v-for="ch in co.chapters" :key="'h' + ch.chapter_id">
                    <div class="tree-row lvl-chapter" :class="{ active: catKey === 'chapter:' + ch.chapter_id, dead: !ch.chapter_id }"
                         @click="pickCat('chapter', ch)">
                      <span class="tree-caret" @click.stop="toggleOpen(openH, ch.chapter_id)">{{ openH[ch.chapter_id] ? '▾' : '▸' }}</span>
                      <span class="tree-name">📂 {{ ch.name }}</span>
                      <span class="tree-count">{{ ch.material_count }}</span>
                    </div>
                    <template v-if="openH[ch.chapter_id]">
                      <div v-for="k in ch.knowledge_points" :key="'k' + k.knowledge_point_id"
                           class="tree-row lvl-kp" :class="{ active: catKey === 'kp:' + k.knowledge_point_id }"
                           @click="pickCat('kp', k)">
                        <span class="tree-name">🎯 {{ k.name }}<template v-if="k.kp_status !== 'active'">（已下线）</template></span>
                        <span class="tree-count">{{ k.material_count }}</span>
                      </div>
                    </template>
                  </div>
                </template>
              </div>
            </template>
          </template>
          <!-- 树尾「未挂知识点」桶：手写旧资料全在这里，不挂上就永远索引不到 -->
          <div class="tree-row lvl-untagged" :class="{ active: catKey === 'untagged' }" @click="pickUntagged()">
            <span class="tree-name">🗂 未挂知识点</span>
            <span class="tree-count">{{ idx.untagged_count }}</span>
          </div>
          <div v-if="!idxLoading && !idx.majors.length" class="tree-tip">还没有按知识点归档的资料，编辑资料挂上知识点后自动成树</div>
        </div>
        <el-divider content-position="left">文件夹</el-divider>
        <div v-for="f in folders" :key="f.id" class="folder-item"
             :class="{ active: nav === 'folder' && filters.folder_id === f.id }"
             @click="setNav('folder', f.id)">
          <span class="folder-name">📁 {{ f.name }}</span>
          <span class="folder-count">{{ f.material_count }}</span>
          <el-dropdown trigger="click" @command="cmd => onFolderCmd(cmd, f)">
            <span class="folder-more" @click.stop>⋯</span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="rename">重命名</el-dropdown-item>
                <el-dropdown-item command="delete" divided>删除文件夹</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
        <el-empty v-if="!folders.length" description="暂无文件夹" :image-size="52" />
      </div>

      <!-- v7.59 拖动条：改左侧导航栏宽 -->
      <div class="col-grip" @mousedown="startDrag('folder', $event)"></div>

      <!-- 右侧：资料列表 -->
      <div class="material-panel">
        <!-- v7.43 方案 A8：空态即引导——就地给动作按钮，不让用户只看见一句死文案 -->
        <el-empty v-if="!loading && !materials.length" :description="emptyText">
          <el-button v-if="nav !== 'fav' && nav !== 'public'" type="primary" @click="genVisible = true">✨ 用 AI 生成第一份学习文档</el-button>
          <el-button v-if="nav === 'fav'" @click="setNav('public')">去公开资料看看</el-button>
          <el-button v-if="nav === 'public'" @click="setNav('all')">回我的资料</el-button>
        </el-empty>
        <div v-for="m in materials" :key="m.id" class="mat-card" v-loading="loading"
             :class="{ 'mat-head': m.primary, 'mat-follow': m.group_id && !m.primary }"
             @contextmenu.prevent="matMenu($event, m)">
          <!-- 批量勾选只在「我的资料」视图出现：收藏栏与公开栏的删除/改档都不属于本人口径 -->
          <el-checkbox v-if="batchMode && canBatch" class="mat-check"
                       :model-value="selected.includes(m.id)" @click.stop
                       @change="v => toggleSel(m.id, v)" />
          <div class="mat-main" @click="openView(m)">
            <div class="mat-title">
              {{ m.title }}
              <el-tag size="small" :type="KIND_TAG[m.kind] || 'info'" effect="plain">{{ kindName(m.kind) }}</el-tag>
              <!-- v7.66 主文件：后端按组算好的首位（手动指定优先、其次讲义形态），习题/其它随其后不占首 -->
              <el-tag v-if="m.primary" size="small" type="warning" effect="dark">主文件</el-tag>
              <el-tag v-if="m.source === 'ai'" size="small" effect="plain">AI</el-tag>
              <el-tag v-if="m.is_public" size="small" type="success" effect="plain">已公开</el-tag>
              <el-tag v-if="m.status === 'removed'" size="small" type="danger">已下架</el-tag>
            </div>
            <div class="mat-excerpt">{{ m.excerpt || '（无正文）' }}</div>
            <div class="mat-meta">
              <!-- v7.43 方案 A6：KP/计划归属从死文本改可点，资料→知识点→计划三向锚点闭环 -->
              <span v-if="m.knowledge_point_name" class="mat-kp">
                所属知识点：<a v-if="m.knowledge_point_id" class="mat-anchor" @click.stop="goKp(m)">{{ m.knowledge_point_name }} →</a>
                <template v-else>{{ m.knowledge_point_name }}</template>
              </span>
              <a v-if="m.plan_id" class="mat-anchor meta-item" @click.stop="goPlan(m)">所属计划 →</a>
              <span v-if="m.subject">{{ m.subject }}</span>
              <span v-if="m.difficulty">· 难度 {{ m.difficulty }}</span>
              <span>· 👁 {{ m.views }}</span>
              <span>· ❤ {{ m.fav_count }}</span>
              <span>· {{ (m.updated_at || '').slice(0, 10) }}</span>
              <span v-if="m.author && (nav === 'fav' || nav === 'public')">· 作者
                <a class="mat-anchor" @click.stop="openProfile(m.owner_id)">{{ m.author }}</a></span>
            </div>
          </div>
          <div class="mat-ops">
            <!-- 分支顺序不可颠倒：public 栏若排在「非收藏」之后，会错拿到自己的编辑/删除按钮（v7.44 实测撞过）-->
            <template v-if="nav === 'public'">
              <el-button size="small" text @click="openView(m)">查看</el-button>
              <el-button v-if="m.owner_id !== myId" size="small" text type="warning" @click="favToggle(m)">
                {{ m.is_favorited ? '已收藏' : '收藏' }}
              </el-button>
              <el-button v-if="m.owner_id !== myId" size="small" text @click="openReport(m)">举报</el-button>
            </template>
            <template v-else-if="nav === 'fav'">
              <el-button size="small" text @click="openView(m)">查看</el-button>
              <el-button size="small" text type="warning" @click="favToggle(m)">
                {{ m.is_favorited ? '取消收藏' : '收藏' }}
              </el-button>
              <el-button size="small" text @click="openReport(m)">举报</el-button>
            </template>
            <template v-else>
              <el-button size="small" text @click="openEdit(m)">编辑</el-button>
              <el-button size="small" text @click="togglePublic(m)">{{ m.is_public ? '取消公开' : '公开' }}</el-button>
              <el-popconfirm title="删除该资料？" @confirm="removeMaterial(m)">
                <template #reference><el-button size="small" text type="danger">删除</el-button></template>
              </el-popconfirm>
            </template>
          </div>
        </div>
      </div>

      <!-- v7.59 拖动条：改右侧阅读/编辑面板宽（往右拖变窄） -->
      <div v-if="pane" class="col-grip" @mousedown="startDrag('reader', $event)"></div>

      <!-- v7.58 内嵌阅读/编辑面板：取代原「查看/编辑」两个 el-dialog（点卡片弹层挡整屏，
           关掉又回到列表原点）。左索引·中列表·右面板三栏并存，点哪份就地刷哪份。 -->
      <div v-if="pane" ref="readerEl" class="reader-panel" :style="{ width: colW.reader + 'px' }">
        <div class="rp-head">
          <span class="rp-title">{{ pane === 'edit' ? (editForm.id ? '编辑资料' : '新建资料') : (viewMat?.title || '阅读') }}</span>
          <span class="rp-tools">
            <el-button-group v-if="pane === 'view'" size="small">
              <el-button @click="setFont(-0.125)" title="缩小字号">A－</el-button>
              <el-button @click="setFont(0.125)" title="放大字号">A＋</el-button>
            </el-button-group>
            <el-button size="small" text @click="closePane">✕ 关闭</el-button>
          </span>
        </div>
        <div v-if="pane === 'view' && viewMat" class="rp-body">
          <div class="view-head">
            <el-tag size="small" effect="plain">{{ viewMat.kind_name || KINDS[viewMat.kind] || viewMat.kind }}</el-tag>
            <el-tag v-if="viewMat.is_public" size="small" type="success" effect="plain">已公开</el-tag>
            <span class="view-meta">作者 {{ viewMat.author }} · 👁 {{ viewMat.views }} · ❤ {{ viewMat.fav_count }}</span>
            <el-button v-if="viewMat.owner_id === myId" size="small" @click="openEdit(viewMat)">编辑</el-button>
            <el-button v-else-if="viewMat.is_public" size="small"
                       :type="viewMat.is_favorited ? 'warning' : 'default'" @click="favToggle(viewMat)">
              {{ viewMat.is_favorited ? '已收藏' : '收藏' }}
            </el-button>
            <el-button v-if="viewMat.owner_id !== myId" size="small" @click="openProfile(viewMat.owner_id)">TA 的主页</el-button>
          </div>
          <!-- 知识点面包屑：专业→课程→章节 逐级可点回筛选，索引与阅读双向联动 -->
          <div v-if="viewMat.major_name || viewMat.knowledge_point_name" class="rp-chain">
            <a v-if="viewMat.major_id" class="mat-anchor" @click="pickCatById('major', viewMat.major_id, viewMat.major_name)">{{ viewMat.major_name }}</a>
            <span v-if="viewMat.course_id">/</span>
            <a v-if="viewMat.course_id" class="mat-anchor" @click="pickCatById('course', viewMat.course_id, viewMat.course_name)">{{ viewMat.course_name }}</a>
            <span v-if="viewMat.chapter_id">/</span>
            <a v-if="viewMat.chapter_id" class="mat-anchor" @click="pickCatById('chapter', viewMat.chapter_id, viewMat.chapter_name)">{{ viewMat.chapter_name }}</a>
            <span class="rp-kp">🎯 {{ viewMat.knowledge_point_name || '未挂知识点' }}</span>
            <el-tag v-if="viewMat.kp_status === 'deprecated'" size="small" type="danger" effect="plain">已下线</el-tag>
            <a v-if="viewMat.knowledge_point_id" class="mat-anchor" @click="goKp(viewMat)">知识点详情 →</a>
          </div>
          <MdView :content="viewMat.content || ''" :font-scale="readerFont" />
          <MaterialAttachments :items="viewMat.attachments || []" />
        </div>
        <div v-else-if="pane === 'edit'" class="rp-body">
          <el-form label-width="72px">
            <el-form-item label="标题"><el-input v-model="editForm.title" maxlength="200" placeholder="资料标题" /></el-form-item>
            <el-form-item label="类型">
              <el-select v-model="editForm.kind" style="width: 150px">
                <el-option v-for="(label, k) in KINDS" :key="k" :value="k" :label="label" />
              </el-select>
            </el-form-item>
            <el-form-item label="知识点">
              <div class="kp-pick">
                <el-select v-model="editForm.major_id" placeholder="先选专业" clearable style="width: 150px" @change="onKpMajorChange">
                  <el-option v-for="mj in kpMajors" :key="mj.id" :value="mj.id" :label="mj.name" />
                </el-select>
                <el-select v-model="editForm.knowledge_point_id" filterable clearable placeholder="所属知识点（可不挂）" style="width: 200px">
                  <el-option v-for="k in kpOptions" :key="k.id" :value="k.id" :label="k.name" />
                </el-select>
                <span v-if="editForm.kp_name && !editForm.knowledge_point_id" class="tip">当前挂在：{{ editForm.kp_name }}</span>
              </div>
              <div class="tip-block">挂上知识点的资料才会进左侧「知识点索引」树；清空即解挂。只列本专业 active 知识点（与后端校验同源）。</div>
            </el-form-item>
            <el-form-item label="文件夹">
              <el-select v-model="editForm.folder_id" clearable placeholder="不归类" style="width: 200px">
                <el-option v-for="f in folders" :key="f.id" :value="f.id" :label="f.name" />
              </el-select>
            </el-form-item>
            <el-form-item label="学科"><el-input v-model="editForm.subject" maxlength="50" placeholder="选填" style="width: 200px" /></el-form-item>
            <el-form-item label="正文">
              <el-input v-model="editForm.content" type="textarea" :rows="10"
                        placeholder="支持 Markdown：公式 $…$ / $$…$$（含矩阵 bmatrix）、代码围栏、```mermaid 思维导图、表格" />
              <div class="tip-block">正文与附件同库保存：写公式用 LaTeX（行内 <code>$E=mc^2$</code>、矩阵 <code>$$\begin{bmatrix}1&2\\3&4\end{bmatrix}$$</code>），
                思维导图直接贴 <code>```mermaid mindmap```</code> 代码块，预览里可缩放。</div>
            </el-form-item>
            <el-form-item label="附件">
              <AttachmentEditor v-model="editForm.attachments" />
            </el-form-item>
            <el-form-item label="公开"><el-switch v-model="editForm.is_public" />
              <span class="tip">公开后他人可只读浏览，可被收藏/举报（附件同样对他人可读）</span></el-form-item>
            <el-form-item>
              <el-button type="primary" :loading="saving" @click="saveMaterial">保存</el-button>
              <el-button @click="closePane">取消</el-button>
            </el-form-item>
          </el-form>
        </div>
      </div>
    </div>

    <!-- v7.54 全域检索：一个关键词同时问资料 / 笔记 / 心得 / 论文 / 知识点，
         五路并行各取前 8 条，任一路挂掉不影响其余（否则一个慢接口把整屏拖白）-->
    <el-dialog v-model="searchVisible" :title="`全域检索：${searchKw}`" width="660px">
      <div v-loading="searching" class="gs-body">
        <div v-for="g in searchGroups" :key="g.key" class="gs-group">
          <div class="gs-head">
            <span class="gs-title">{{ g.icon }} {{ g.label }}</span>
            <span class="gs-count">{{ g.items.length ? `匹配 ${g.total} 条` : '无匹配' }}</span>
            <a v-if="g.path" class="gs-more" @click="goGroup(g)">到{{ g.label }}里看全部 →</a>
          </div>
          <ul v-if="g.items.length" class="gs-list">
            <li v-for="it in g.items" :key="it.id" @click="goItem(g, it)">
              <span class="gs-name">{{ it.title }}</span>
              <span class="gs-sub">{{ it.sub }}</span>
            </li>
          </ul>
        </div>
        <el-empty v-if="!searching && !searchHit" :image-size="60"
                  description="资料、笔记、心得、论文、知识点里都没有这个词，换个说法试试" />
      </div>
    </el-dialog>

    <!-- 举报对话框（v7.44 从已下线的学习广场迁入；教师处理在「AI 治理」面板）-->
    <el-dialog v-model="reportVisible" title="举报资料" width="420px">
      <p class="rp-hint">举报「{{ reportMat?.title }}」，教师核实后处理</p>
      <el-input v-model="reportReason" type="textarea" :rows="3" maxlength="200" show-word-limit
                placeholder="请说明违规原因（色情暴力/抄袭/虚假内容…）" />
      <template #footer>
        <el-button @click="reportVisible = false">取消</el-button>
        <el-button type="danger" :loading="reporting" @click="submitReport">提交举报</el-button>
      </template>
    </el-dialog>

    <!-- v7.58：原「查看对话框」（拖拽宽高/全屏）与「编辑对话框」已整块迁入右侧内嵌面板，
         弹窗两套 v-model/viewVisible/editVisible 同步逻辑一并拆除，不留双形态 -->

    <!-- AI 生成对话框 -->
    <el-dialog v-model="genVisible" title="AI 生成学习资料" width="560px">
      <el-form label-width="72px">
        <el-form-item label="主题">
          <el-input v-model="genForm.prompt" type="textarea" :rows="2" maxlength="500"
                    placeholder="想学什么？如：贝叶斯定理 / 数据结构期末总复习" />
        </el-form-item>
        <el-form-item label="形态">
          <el-select v-model="genForm.kind" style="width: 200px">
            <el-option value="auto" label="智能判断（推荐）" />
            <el-option v-for="k in AI_KINDS" :key="k" :value="k" :label="KINDS[k]" />
          </el-select>
        </el-form-item>
        <el-form-item label="学科"><el-input v-model="genForm.subject" maxlength="50" placeholder="选填" style="width: 200px" /></el-form-item>
        <el-form-item label="难度">
          <el-select v-model="genForm.difficulty" clearable placeholder="选填" style="width: 120px">
            <el-option value="easy" label="入门" /><el-option value="medium" label="进阶" /><el-option value="hard" label="挑战" />
          </el-select>
        </el-form-item>
        <el-form-item label="文件夹">
          <el-select v-model="genForm.folder_id" clearable placeholder="不归类" style="width: 200px">
            <el-option v-for="f in folders" :key="f.id" :value="f.id" :label="f.name" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="genVisible = false">取消</el-button>
        <el-button type="primary" :loading="generating" @click="doGenerate">
          {{ generating ? '生成中，约需十几秒…' : '开始生成' }}
        </el-button>
      </template>
    </el-dialog>

    <!-- v7.67 题集同步：推导不出专业时的兼容入口（资料未挂 KP 且无专业计划来源） -->
    <el-dialog v-model="majorPicker.show" title="选择题集归属专业" width="420px">
      <p style="margin:0 0 12px;color:#909399;font-size:13px">同步入库的题目挂到哪个专业？考试/作业选题时将按此专业可见。</p>
      <el-select v-model="majorPicker.chosen" filterable placeholder="搜索并选择专业" style="width:100%" :loading="majorPicker.loading">
        <el-option v-for="j in majorPicker.list" :key="j.id" :value="j.id" :label="j.name" />
      </el-select>
      <template #footer>
        <el-button @click="majorPicker.show = false">取消</el-button>
        <el-button type="primary" :loading="majorPicker.syncing" @click="doSyncWithMajor">同步入库</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '../utils/request'
import MdView from '../components/MdView.vue'
import MaterialAttachments from '../components/MaterialAttachments.vue'
import AttachmentEditor from '../components/AttachmentEditor.vue'
import { useAuthStore } from '../stores/auth'
import { openMenu } from '../utils/contextMenu'
import { useResizable } from '../utils/useResizable'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()
const myId = auth.user?.id
// v7.59 三栏可拖宽：左侧导航栏 + 右侧阅读/编辑面板固定宽可拖，中列表弹性
const { widths: colW, startDrag } = useResizable('materials_cols', [
  { key: 'folder', def: 224, min: 180, max: 420, edge: 'left' },
  { key: 'reader', def: 480, min: 340, max: 820, edge: 'right' },
])
// v7.43 方案 A6：KP 名跳知识库并定位（?kp= 深链由 MyKnowledge 实现）；计划归属走 v7.14 现成深链
const goKp = (m) => router.push(`/learning/my-knowledge?kp=${m.knowledge_point_id}`)
const goPlan = (m) => router.push(`/learning/plan?plan=${m.plan_id}`)
const KINDS = { video_script: '视频脚本', mindmap: '思维导图', lesson_plan: '教案', lecture: '讲解稿', summary: '总结要点', quiz: '自测题组', manual: '手写' }
// 分栏/下拉/卡片标签的正式名字以后端 kind_groups 为准（与「生成学习文档」下拉同源），
// 上面这张短名表只在后端没返时兜底（旧缓存/接口降级），不再自己添新名字。
const KIND_ICON = { mindmap: '📘', lesson_plan: '📔', lecture: '📗', summary: '📙',
                    quiz: '📕', video_script: '📺', manual: '✍️' }
const AI_KINDS = ['video_script', 'mindmap', 'lesson_plan', 'lecture', 'summary', 'quiz']
const KIND_TAG = { video_script: 'warning', mindmap: 'success', lesson_plan: '', lecture: 'primary', summary: 'info', quiz: 'danger', manual: 'info' }

const loading = ref(false)
const materials = ref([])
const folders = ref([])
const kindGroups = ref([])
const quota = ref(null)
const nav = ref('all')
const publicSort = ref('latest')   // v7.44 公开资料栏排序（最新 / 最热）
// v7.53：kp = 只看这份资料属于哪个知识点（后端 api_material_list L8050 早已支持
// knowledge_point_id，以前前端只读 ?material，从知识点页跳过来会落到整库）；
// kpFilterName 只给人看，不进请求参数
const filters = reactive({ q: '', kind: '', folder_id: null, kp: null })
const kpFilterName = ref('')

// ── v7.58 知识点索引树：数据来自新端点 /learning/materials/index，只收录真的
// 沉淀过资料的知识点（导航页宁准勿空，与 my-knowledge 的资产全景树不是一份）
const idx = ref({ majors: [], untagged_count: 0, kp_count: 0, total: 0 })
const idxLoading = ref(false)
const openM = reactive({})   // 三层展开态，按 id 记
const openC = reactive({})
const openH = reactive({})
// 层级筛选：点专业/课程/章节走 cat.*，点知识点走 filters.kp（与 v7.53 深链同一字段），
// 未挂桶走 untagged；四者互斥，后端同查询 AND
const cat = reactive({ major_id: null, major_name: '', course_id: null, course_name: '',
                       chapter_id: null, chapter_name: '', untagged: false })

async function loadIndex() {
  idxLoading.value = true
  try {
    const { data } = await request.get('/api/learning/materials/index')
    idx.value = { majors: data.majors || [], untagged_count: data.untagged_count || 0,
                  kp_count: data.kp_count || 0, total: data.total || 0 }
    hydrateCatNames()
    if (!treeExpandedOnce) { expandAllTree(); treeExpandedOnce = true }
  } catch (e) { /* 索引拉不到不拦列表，左树空态即可 */ }
  idxLoading.value = false
}

// v7.59 首次进页把四级全展开：用户要的是「以知识点为主索引」，
// 默认只露专业一层得连点三下才见 KP，全展开后知识点一眼可达（树只收有资料的 KP，不会爆量）
let treeExpandedOnce = false
function expandAllTree() {
  for (const mj of idx.value.majors) {
    if (mj.major_id) openM[mj.major_id] = true
    for (const co of mj.courses || []) {
      if (co.course_id) openC[co.course_id] = true
      for (const ch of co.chapters || []) {
        if (ch.chapter_id) openH[ch.chapter_id] = true
      }
    }
  }
}

// URL 带 ?major=12 进来时只有 id，树数据回来后把名字补进筛子，别让人看「专业：#12」
function hydrateCatNames() {
  for (const mj of idx.value.majors) {
    if (mj.major_id && mj.major_id === cat.major_id && !cat.major_name) cat.major_name = mj.major_name
    for (const co of mj.courses || []) {
      if (co.course_id && co.course_id === cat.course_id && !cat.course_name) cat.course_name = co.name
      for (const ch of co.chapters || []) {
        if (ch.chapter_id && ch.chapter_id === cat.chapter_id && !cat.chapter_name) cat.chapter_name = ch.name
      }
    }
  }
}

function toggleOpen(map, id) { map[id] = !map[id] }

const catKey = computed(() => {
  if (filters.kp) return 'kp:' + filters.kp
  if (cat.untagged) return 'untagged'
  if (cat.chapter_id) return 'chapter:' + cat.chapter_id
  if (cat.course_id) return 'course:' + cat.course_id
  if (cat.major_id) return 'major:' + cat.major_id
  return ''
})
const catText = computed(() => {
  if (cat.untagged) return '未挂知识点'
  if (cat.chapter_id) return `章节：${cat.chapter_name || '#' + cat.chapter_id}`
  if (cat.course_id) return `课程：${cat.course_name || '#' + cat.course_id}`
  if (cat.major_id) return `专业：${cat.major_name || '#' + cat.major_id}`
  return ''
})

function nodeKey(level, node) {
  if (level === 'kp') return 'kp:' + node.knowledge_point_id
  if (level === 'chapter') return 'chapter:' + node.chapter_id
  if (level === 'course') return 'course:' + node.course_id
  return 'major:' + node.major_id
}

// 公共出口：清掉其它筛子→设中新层级→回到「全部资料」栏（收藏/公开不吃层级）→
// 写 URL → 拉列表。再点一次已选中的节点 = 取消筛选
function applyCatPick(mutate, key) {
  if (catKey.value === key) { clearCat(); return }
  clearCat(false)
  mutate()
  nav.value = 'all'
  filters.folder_id = null
  syncCatQuery()
  loadMaterials()
}

function pickCat(level, node) {
  if (!node) return
  const dead = level === 'major' ? !node.major_id : level === 'course' ? !node.course_id
             : level === 'chapter' ? !node.chapter_id : !node.knowledge_point_id
  if (dead) { ElMessage.info('该节点缺上级链路，暂不支持筛选'); return }
  applyCatPick(() => {
    if (level === 'kp') {
      filters.kp = node.knowledge_point_id
      kpFilterName.value = node.name
    } else if (level === 'chapter') {
      cat.chapter_id = node.chapter_id; cat.chapter_name = node.name
    } else if (level === 'course') {
      cat.course_id = node.course_id; cat.course_name = node.name
      openC[node.course_id] = true
    } else {
      cat.major_id = node.major_id; cat.major_name = node.major_name
      openM[node.major_id] = true
    }
  }, nodeKey(level, node))
}

// 阅读面板面包屑的出口：树里可能根本没展开，顺手把上级点亮
function pickCatById(level, id, name) {
  if (!id) return
  applyCatPick(() => {
    if (level === 'chapter') { cat.chapter_id = id; cat.chapter_name = name || '' }
    else if (level === 'course') { cat.course_id = id; cat.course_name = name || ''; openC[id] = true }
    else { cat.major_id = id; cat.major_name = name || ''; openM[id] = true }
  }, level + ':' + id)
}

function pickUntagged() {
  applyCatPick(() => { cat.untagged = true }, 'untagged')
}

// 清掉整族知识点索引筛子（层级 + kp + 未挂桶）并同步地址栏；reload=false 给 setNav 用
function clearCat(reload = true) {
  const dirty = cat.major_id || cat.course_id || cat.chapter_id || cat.untagged || filters.kp
  cat.major_id = cat.course_id = cat.chapter_id = null
  cat.major_name = cat.course_name = cat.chapter_name = ''
  cat.untagged = false
  filters.kp = null
  kpFilterName.value = ''
  if (!dirty) return
  const q = { ...route.query }
  ;['kp', 'kp_name', 'major', 'course', 'chapter', 'untagged'].forEach(k => delete q[k])
  router.replace({ query: q })   // 地址栏要跟着清，否则刷新又筛回来了
  if (reload) loadMaterials()
}

function syncCatQuery() {
  const q = { ...route.query }
  ;['kp', 'kp_name', 'major', 'course', 'chapter', 'untagged'].forEach(k => delete q[k])
  if (cat.major_id) q.major = String(cat.major_id)
  if (cat.course_id) q.course = String(cat.course_id)
  if (cat.chapter_id) q.chapter = String(cat.chapter_id)
  if (cat.untagged) q.untagged = '1'
  if (filters.kp) {
    q.kp = String(filters.kp)
    if (kpFilterName.value) q.kp_name = kpFilterName.value
  }
  router.replace({ query: q })   // 刷新后筛子还在，也能把带筛选的链接直接发给别人
}

const kindOptions = computed(() => kindGroups.value.length
  ? kindGroups.value.map(g => ({ kind: g.kind, name: g.name }))
  : Object.entries(KINDS).map(([kind, name]) => ({ kind, name })))
const kindNameMap = computed(() => Object.fromEntries(kindOptions.value.map(o => [o.kind, o.name])))
const kindName = (k) => kindNameMap.value[k] || KINDS[k] || k
const currentKindName = computed(() => filters.kind ? kindName(filters.kind) : '')

// 筛空了得说清是哪一栏空：旧文案不分场景一律说“资料库空空如也”，
// 用户点了「教案」栏看到空页会误以为整个库被清了。
const emptyText = computed(() => {
  if (nav.value === 'fav') return '还没有收藏：在「公开资料」栏收藏他人资料后会出现在这里'
  if (nav.value === 'public') return '还没有人公开资料：在自己的资料卡片上点「公开」就会出现在这一栏'
  // v7.53：带 ?kp= 进来时“空”只意味着这个知识点没沉淀过资料，不能说成整库空
  if (filters.kp) return '该知识点下还没有关联资料'
  // v7.58：层级筛空了要说清是层级里没资料，不能让人以为整库被清
  if (cat.untagged) return '没有未挂知识点的资料——它们都已经挂进左侧索引树了'
  if (catKey.value) return '该分类层级下还没有沉淀过资料'
  if (filters.kind) return `「${currentKindName.value}」还没有资料，可在学习计划页选该类型生成，或新建一份手写资料`
  if (filters.q) return '没有匹配的资料，换个关键词试试'
  if (nav.value === 'folder') return '这个文件夹里还没有资料'
  return '资料库空空如也，点右上角 AI 生成或手写一条'
})

async function loadMaterials() {
  loading.value = true
  try {
    const params = { q: filters.q || undefined, kind: filters.kind || undefined }
    // v7.44 公开资料浏览从已下线的学习广场收进本栏，直接复用原只读接口，后端零改动
    if (nav.value === 'public') {
      const { data } = await request.get('/api/learning/explore', { params: { ...params, sort: publicSort.value } })
      materials.value = data.items || []
      return
    }
    if (nav.value === 'fav') params.favorite = 1
    if (nav.value === 'folder') params.folder_id = filters.folder_id
    if (filters.kp) params.knowledge_point_id = filters.kp
    // v7.58 层级筛选（只对「我的资料」分支生效，后端同口径忽略收藏/公开）；
    // untagged 与层级互斥：未挂桶的资料在任何 join 层级里都不存在
    if (cat.untagged) params.untagged = 1
    else {
      if (cat.major_id) params.major_id = cat.major_id
      if (cat.course_id) params.course_id = cat.course_id
      if (cat.chapter_id) params.chapter_id = cat.chapter_id
    }
    const { data } = await request.get('/api/learning/materials', { params })
    materials.value = data.items || []
    if (data.kind_groups) kindGroups.value = data.kind_groups   // 分栏计数不随筛选变
  } finally {
    loading.value = false
  }
}

async function loadFolders() {
  const { data } = await request.get('/api/learning/folders')
  folders.value = data.items || []
}

async function loadQuota() {
  try {
    const { data } = await request.get('/api/learning/ai-quota')
    quota.value = data
  } catch (e) { /* 忽略 */ }
}

function setNav(n, fid) {
  nav.value = n
  filters.folder_id = n === 'folder' ? fid : null
  // 三个入口互斥：选文件夹/收藏时清掉类型分栏，否则右侧空列表看不出是被谁筛空的
  filters.kind = ''
  // v7.53 同上：「按知识点」只对我的资料有意义——收藏栏走 MaterialFavorite、
  // 公开栏走 /explore，两者都不吃 knowledge_point_id，留着筛子只会让列表与筛子说法不一
  clearCat(false)
  loadMaterials()
}

// ── v7.54 全域检索（零新端点：五个 GET 都是现成接口，只把 q 传下去）──
const GS_LIMIT = 8
const searchVisible = ref(false)
const searchKw = ref('')
const searching = ref(false)
const searchRes = reactive({ mats: [], notes: [], insights: [], papers: [], kps: [],
                             totals: { mats: 0, notes: 0, insights: 0, papers: 0, kps: 0 } })

function openSearch() {
  const kw = (filters.q || '').trim()
  if (!kw) { ElMessage.warning('先在搜索框里输入关键词'); return }
  searchKw.value = kw
  searchVisible.value = true
  runSearch()
}

async function runSearch() {
  const kw = searchKw.value
  searching.value = true
  searchRes.mats = []; searchRes.notes = []; searchRes.insights = []
  searchRes.papers = []; searchRes.kps = []
  searchRes.totals = { mats: 0, notes: 0, insights: 0, papers: 0, kps: 0 }
  // 逐路 catch：一路挂掉不能把其余四路一起吞掉（拦截器已弹胶囊，这里只要不白屏）
  const safe = (p) => p.catch(() => null)
  const [rMat, rNote, rIns, rPap, rKp] = await Promise.all([
    safe(request.get('/api/learning/materials', { params: { q: kw } })),
    safe(request.get('/api/learning/notes', { params: { q: kw } })),
    safe(request.get('/api/learning/insights', { params: { q: kw, kind: 'insight', size: GS_LIMIT } })),
    safe(request.get('/api/learning/insights', { params: { q: kw, kind: 'paper', size: GS_LIMIT } })),
    safe(request.get('/api/learning/my-knowledge')),
  ])
  if (rMat) {
    searchRes.totals.mats = rMat.data.total || 0
    searchRes.mats = (rMat.data.items || []).slice(0, GS_LIMIT).map(m => ({
      id: m.id, title: m.title, raw: m,
      sub: `${m.kind_name || m.kind} · ${(m.updated_at || '').slice(0, 10)}`,
    }))
  }
  if (rNote) {
    searchRes.totals.notes = rNote.data.total || 0
    searchRes.notes = (rNote.data.items || []).slice(0, GS_LIMIT).map(n => ({
      id: n.id, title: n.title,
      sub: (n.tags || []).length ? n.tags.join(' / ') : (n.category || '笔记'),
    }))
  }
  const mapIns = (list) => (list || []).map(i => ({
    id: i.id, title: i.title,
    sub: `${i.kind_label || ''} ${i.period_label || ''}`.trim() || '成果',
  }))
  if (rIns) { searchRes.totals.insights = rIns.data.total || 0; searchRes.insights = mapIns(rIns.data.items) }
  if (rPap) { searchRes.totals.papers = rPap.data.total || 0; searchRes.papers = mapIns(rPap.data.items) }
  if (rKp) {
    // 知识点没有服务端 q 参数（api_my_knowledge 整棵树本就下发），前端按名筛
    const out = []
    for (const m of rKp.data.majors || []) {
      for (const c of m.courses || []) {
        for (const h of c.chapters || []) {
          for (const k of h.knowledge_points || []) {
            if (!String(k.name || '').includes(kw)) continue
            out.push({
              id: k.knowledge_point_id, title: k.name,
              sub: `${h.name} · ${k.level_status === 'untouched' ? '未触达' : `掌握度 ${Math.round(k.mastery_shown)}%`}`,
            })
          }
        }
      }
    }
    searchRes.totals.kps = out.length
    searchRes.kps = out.slice(0, GS_LIMIT)
  }
  searching.value = false
}

const searchGroups = computed(() => [
  { key: 'mats', label: '资料', icon: '📄', path: null, items: searchRes.mats, total: searchRes.totals.mats },
  { key: 'notes', label: '笔记', icon: '📝', path: '/learning/notes', items: searchRes.notes, total: searchRes.totals.notes },
  { key: 'insights', label: '学习心得', icon: '💡', path: '/learning/insights', items: searchRes.insights, total: searchRes.totals.insights },
  { key: 'papers', label: '学术论文', icon: '🎓', path: '/learning/papers', items: searchRes.papers, total: searchRes.totals.papers },
  { key: 'kps', label: '知识点', icon: '🎯', path: '/learning/my-knowledge', items: searchRes.kps, total: searchRes.totals.kps },
])
const searchHit = computed(() => searchGroups.value.reduce((s, g) => s + g.items.length, 0))

function goGroup(g) {
  if (!g.path) return
  searchVisible.value = false
  // 带同一个词跳过去筛选（笔记/心得页本版开始吃 ?q=，否则跳过去是全部列表）
  router.push({ path: g.path, query: { q: searchKw.value } })
}

function goItem(g, it) {
  searchVisible.value = false
  if (g.key === 'mats') return openView(it.raw)          // 资料就在本栏，直接开详情
  if (g.key === 'kps') return router.push(`/learning/my-knowledge?kp=${it.id}`)  // v7.43 现成深链
  goGroup(g)   // 笔记/心得/论文无单条深链，只能带着词跳到该页筛选态
}

// ── v7.54 批量管理（走新端点 POST /learning/materials/batch）──
// 收藏栏与公开栏不给批量：那里的行是别人的资料，batch 端点只认本人，
// 真按下去只会得出一排 skipped，不如不出现这个入口
const canBatch = computed(() => nav.value !== 'public' && nav.value !== 'fav')
const batchMode = ref(false)
const selected = ref([])
const batchFolder = ref(null)
const batching = ref(false)

// 切栏/切文件夹/换类型/改索引筛子后列表就换了内容，留着旧勾选会误伤看不见的行
watch([nav, () => filters.folder_id, () => filters.kind, () => filters.kp,
       () => cat.major_id, () => cat.course_id, () => cat.chapter_id, () => cat.untagged],
      () => { selected.value = [] })

function toggleBatch() {
  batchMode.value = !batchMode.value
  if (!batchMode.value) selected.value = []
}

function toggleSel(id, on) {
  const i = selected.value.indexOf(id)
  if (on && i < 0) selected.value.push(id)
  if (!on && i >= 0) selected.value.splice(i, 1)
}

async function postBatch(payload) {
  if (!selected.value.length) { ElMessage.warning('先勾选要操作的资料'); return }
  batching.value = true
  try {
    const { data } = await request.post('/api/learning/materials/batch', payload)
    const skipped = (data.skipped || []).length
    if (skipped) ElMessage.warning(`${data.message}，另有 ${skipped} 份不属于你或已不存在`)
    else ElMessage.success(data.message)
    selected.value = []
    await loadMaterials()
    loadFolders()   // 移动之后左侧文件夹计数必须跟着变，否则数字与画面不一致
    if (!materials.value.length) batchMode.value = false
  } catch (e) { /* 拦截器已提示 */ } finally {
    batching.value = false
  }
}

function batchMove() {
  // 0 = 显式选「未归类」，要传 null 给后端；clearable 清空则给 ''（不该当动作）
  if (batchFolder.value === null || batchFolder.value === '') return
  postBatch({ action: 'move', ids: selected.value, folder_id: batchFolder.value || null })
}

function batchPublic(v) { return postBatch({ action: 'public', ids: selected.value, is_public: v }) }
function batchDelete() { return postBatch({ action: 'delete', ids: selected.value }) }

// 按类型归档（需求 i）：点「教案」只看教案，再点一次取消回到全部
function setKind(k) {
  filters.kind = filters.kind === k ? '' : k
  nav.value = 'all'
  filters.folder_id = null
  loadMaterials()
}

// ── 查看 / 编辑 / 删除（v7.58：右侧内嵌面板，不再弹 dialog；原 viewVisible/
//    editVisible/viewSize/拖拽手柄整块拆除，字号偏好仍落 localStorage）──
const pane = ref('')          // '' | 'view' | 'edit'
const readerEl = ref(null)
const viewMat = ref(null)

const READER_FONT_KEY = 'mat_rea…ont'
const readerFont = ref(Math.min(1.8, Math.max(0.8, Number(localStorage.getItem(READER_FONT_KEY)) || 1)))
function setFont(d) {
  readerFont.value = Math.min(1.8, Math.max(0.8, Math.round((readerFont.value + d) * 1000) / 1000))
  try { localStorage.setItem(READER_FONT_KEY, String(readerFont.value)) } catch (e) { /* 隐私模式写不进就算了 */ }
}
function closePane() { pane.value = ''; viewMat.value = null }
// 窄屏下面板堆在列表下方，打开时滚到可见处；宽屏 sticky 栏本来就在视野里，滚动无感
function revealPane() { nextTick(() => readerEl.value && readerEl.value.scrollIntoView({ block: 'nearest' })) }

async function openView(m) {
  try {
    const { data } = await request.get(`/api/learning/materials/${m.id}`)
    viewMat.value = data.material
  } catch (e) { return }
  pane.value = 'view'
  revealPane()
}

const saving = ref(false)
const editForm = reactive({ id: null, title: '', kind: 'manual', content: '', subject: '',
                            folder_id: null, is_public: false, attachments: [],
                            knowledge_point_id: null, kp_name: '', major_id: null })
// 编辑面板的知识点候选：专业拉 /api/majors，候选拉 knowledge-points?major_id=
// （与后端 _material_kp_arg 的「同专业 active」校验同源，切专业必须重拉）
const kpMajors = ref([])
const kpOptions = ref([])
async function fetchKpOptions(majorId) {
  if (!majorId) { kpOptions.value = []; return }
  try {
    const { data } = await request.get('/api/learning/knowledge-points', { params: { major_id: majorId } })
    kpOptions.value = data || []
  } catch (e) { kpOptions.value = [] }
}
function onKpMajorChange(mid) {
  editForm.knowledge_point_id = null
  fetchKpOptions(mid)
}

async function openEdit(m) {
  if (m) {
    // 内嵌编辑要就地给正文与知识点链路，一律拉一次详情。旧写法只在
    // editForm.content 为空时才补拉，而列表行本来就没有 content 字段，
    // 连续编辑两份资料会残留上一份正文（本版顺手修掉）
    let detail = null
    try {
      const { data } = await request.get(`/api/learning/materials/${m.id}`)
      detail = data.material
    } catch (e) { detail = null }
    if (!detail) return
    Object.assign(editForm, {
      id: detail.id, title: detail.title, kind: detail.kind, content: detail.content || '',
      subject: detail.subject || '', folder_id: detail.folder_id, is_public: !!detail.is_public,
      attachments: (detail.attachments || []).map(a => ({ ...a })),
      knowledge_point_id: detail.knowledge_point_id || null,
      kp_name: detail.knowledge_point_name || '', major_id: detail.major_id || null })
    fetchKpOptions(detail.major_id || null)
  } else {
    Object.assign(editForm, { id: null, title: '', kind: 'manual', content: '', subject: '',
      folder_id: filters.folder_id || null, is_public: false, attachments: [],
      knowledge_point_id: null, kp_name: '', major_id: cat.major_id || null })
    if (cat.major_id) fetchKpOptions(cat.major_id)
    else kpOptions.value = []
  }
  pane.value = 'edit'
  revealPane()
}

async function saveMaterial() {
  if (!editForm.title.trim()) return ElMessage.warning('请填写标题')
  saving.value = true
  try {
    const payload = { title: editForm.title, kind: editForm.kind, content: editForm.content,
      subject: editForm.subject, folder_id: editForm.folder_id, is_public: editForm.is_public,
      // 显式传 null 即解挂（后端「in data 才动」语义）；未选时也发 null，别发空串——
      // Integer 外键列吃空串在 PostgreSQL 上是整请求 500（v7.56 收尾的同款坑）
      knowledge_point_id: editForm.knowledge_point_id || null,
      attachments: editForm.attachments || [] }
    let savedId = editForm.id
    if (editForm.id) await request.put(`/api/learning/materials/${editForm.id}`, payload)
    else {
      const { data } = await request.post('/api/learning/materials', payload)
      savedId = data.material?.id || null
    }
    ElMessage.success('已保存')
    loadMaterials(); loadFolders()
    loadIndex()                              // 挂/改/解挂后左树计数必须跟着变
    if (savedId) openView({ id: savedId })   // 保存后就地回阅读态，刚改的正文马上看得见
  } catch (e) { /* 知识点不存在/已下线等 400 由拦截器提示 */ } finally { saving.value = false }
}

async function togglePublic(m) {
  try {
    await request.put(`/api/learning/materials/${m.id}`, { is_public: !m.is_public })
    ElMessage.success(m.is_public ? '已取消公开' : '已设为公开，他人可只读浏览')
    // 阅读面板正开着这一份时同步标签，不然列表刷新了右侧还挂着旧状态
    if (viewMat.value && viewMat.value.id === m.id) viewMat.value.is_public = !m.is_public
    loadMaterials()
  } catch (e) { /* 拦截器提示 */ }
}

async function removeMaterial(m) {
  await request.delete(`/api/learning/materials/${m.id}`)
  ElMessage.success('已删除')
  // 右侧面板正开着这份时要就地关掉，不然挂着的是已删资料的空壳
  if ((viewMat.value && viewMat.value.id === m.id) || editForm.id === m.id) closePane()
  loadMaterials(); loadFolders(); loadIndex()
}

async function favToggle(m) {
  try {
    const { data } = await request.post(`/api/learning/materials/${m.id}/favorite`)
    m.is_favorited = data.favorited
    m.fav_count = data.fav_count
    ElMessage.success(data.message)
    // 收藏栏里取消收藏后这条就该从视图退掉，否则挂着一排“取消收藏”的假状态
    if (nav.value === 'fav' && !data.favorited) loadMaterials()
  } catch (e) { /* 拦截器提示 */ }
}

// ── 举报（v7.44 从已下线的学习广场迁入；教师处理入口在「AI 治理」面板）──
const reportVisible = ref(false)
const reportMat = ref(null)
const reportReason = ref('')
const reporting = ref(false)
function openReport(m) {
  reportMat.value = m
  reportReason.value = ''
  reportVisible.value = true
}
async function submitReport() {
  reporting.value = true
  try {
    const { data } = await request.post(`/api/learning/materials/${reportMat.value.id}/report`,
      { reason: reportReason.value })
    ElMessage.success(data.message)
    reportVisible.value = false
  } catch (e) { /* 409 重复举报等由拦截器提示 */ } finally { reporting.value = false }
}

// ── 右键菜单（v7.59）：卡片上点右键就地操作，按归属（本人 / 他人）给不同项 ──
async function copyMatTitle(m) {
  try {
    await navigator.clipboard.writeText(m.title || '')
    ElMessage.success('已复制标题')
  } catch (e) { ElMessage.warning('浏览器不允许写入剪贴板') }
}

// 卡片按钮走 el-popconfirm 二次确认；右键菜单没有那个组件，这里补一道 confirm
function removeMaterialConfirm(m) {
  ElMessageBox.confirm(`删除《${m.title}》？此操作不可恢复。`, '确认删除',
    { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' })
    .then(() => removeMaterial(m)).catch(() => {})
}

// v7.66 导出正文 Markdown：带 token 的私有接口，走 blob + createObjectURL（与 StudyInsights 同法）
async function exportMaterialMd(m) {
  try {
    const res = await request.get(`/api/learning/materials/${m.id}/export.md`, { responseType: 'blob' })
    const url = URL.createObjectURL(res.data)
    const a = document.createElement('a')
    a.href = url
    a.download = `${(m.title || 'material').replace(/[\\/:*?"<>|]/g, '_')}.md`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    ElMessage.success('已导出 Markdown 文件')
  } catch (e) { /* 拦截器已提示 */ }
}

// v7.66 设/取消主文件：成功后重拉列表，排序与组内徒章由后端重新计算
async function setPrimary(m) {
  try {
    const { data } = await request.post(`/api/learning/materials/${m.id}/primary`, { primary: !m.is_primary })
    ElMessage.success(data.message)
    loadMaterials()
  } catch (e) { /* 拦截器已提示 */ }
}

// v7.67 练习题集→题库：后端规则解析同 Word 导入单源，不耗 AI 额度，重复点按题干去重
async function syncToQuestions(m) {
  try {
    const { data } = await request.post(`/api/learning/materials/${m.id}/to-questions`, {})
    ElMessage.success(data.message)
  } catch (e) {
    // 拦截器已弹错；后端带 need_major 说明推导不出专业，补一个专业下拉重发
    if (e?.response?.data?.need_major) openMajorPicker(m)
  }
}

const majorPicker = reactive({ show: false, loading: false, syncing: false, list: [], material: null, chosen: null })

async function openMajorPicker(m) {
  majorPicker.material = m
  majorPicker.chosen = null
  majorPicker.show = true
  if (!majorPicker.list.length) {
    majorPicker.loading = true
    try {
      const { data } = await request.get('/api/majors')
      majorPicker.list = Array.isArray(data) ? data : (data.items || [])
    } catch (e) { /* 拦截器已提示 */ }
    majorPicker.loading = false
  }
}

async function doSyncWithMajor() {
  if (!majorPicker.chosen) { ElMessage.warning('请先选择专业'); return }
  majorPicker.syncing = true
  try {
    const { data } = await request.post(`/api/learning/materials/${majorPicker.material.id}/to-questions`, { major_id: majorPicker.chosen })
    ElMessage.success(data.message)
    majorPicker.show = false
  } catch (e) { /* 拦截器已提示 */ }
  majorPicker.syncing = false
}

function matMenu(e, m) {
  // 本人口径：收藏/公开栏里他人资料 owner_id≠myId；无 owner_id 的老数据按当前栏判
  const mine = m.owner_id == null ? (nav.value !== 'fav' && nav.value !== 'public')
             : m.owner_id === myId
  const items = [{ label: '阅读', icon: 'View', onClick: () => openView(m) }]
  if (mine) {
    items.push({ label: '编辑', icon: 'EditPen', onClick: () => openEdit(m) })
    // v7.66 主文件手动指定：同组互斥由后端保证，这里只发意图
    items.push({ label: m.is_primary ? '取消主文件' : '设为主文件', icon: 'Top',
      onClick: () => setPrimary(m) })
    // v7.67 仅练习题集卡可同步题库（拍板口径：讲义课后习题想入库先另存为练习题集）
    if (m.kind === 'quiz') {
      items.push({ label: '同步到题库', icon: 'Promotion', onClick: () => syncToQuestions(m) })
    }
    items.push({ label: m.is_public ? '取消公开' : '设为公开', icon: 'Share', divided: true,
      onClick: () => togglePublic(m) })
  } else {
    items.push({ label: m.is_favorited ? '取消收藏' : '收藏', icon: 'Star', divided: true,
      onClick: () => favToggle(m) })
    items.push({ label: '举报', icon: 'Warning', onClick: () => openReport(m) })
  }
  // v7.66 正文下载：补上附件 download 之外的 Markdown 导出口子，公开资料他人也能存
  items.push({ label: '导出 Markdown', icon: 'Download', divided: true, onClick: () => exportMaterialMd(m) })
  items.push({ label: '复制标题', icon: 'DocumentCopy', onClick: () => copyMatTitle(m) })
  if (mine) {
    items.push({ label: '删除', icon: 'Delete', danger: true, onClick: () => removeMaterialConfirm(m) })
  }
  openMenu(e, items)
}

function openProfile(uid) {
  if (!uid) return
  router.push(`/learning/user/${uid}`)
}

// ── 文件夹 ──
async function openFolderCreate() {
  try {
    const { value } = await ElMessageBox.prompt('文件夹名称', '新建文件夹', { inputPattern: /\S+/, inputErrorMessage: '名称不能为空' })
    await request.post('/api/learning/folders', { name: value.trim() })
    ElMessage.success('已创建')
    loadFolders()
  } catch (e) { /* 取消 */ }
}

async function onFolderCmd(cmd, f) {
  if (cmd === 'rename') {
    try {
      const { value } = await ElMessageBox.prompt('新名称', '重命名文件夹', { inputValue: f.name, inputPattern: /\S+/, inputErrorMessage: '名称不能为空' })
      await request.put(`/api/learning/folders/${f.id}`, { name: value.trim() })
      loadFolders()
    } catch (e) { /* 取消 */ }
  } else if (cmd === 'delete') {
    try {
      await ElMessageBox.confirm('删除后文件夹内资料将回到「全部资料」，不会丢失', '删除文件夹', { type: 'warning' })
      await request.delete(`/api/learning/folders/${f.id}`)
      if (filters.folder_id === f.id) setNav('all')
      ElMessage.success('已删除')
      loadFolders(); loadMaterials()
    } catch (e) { /* 取消 */ }
  }
}

// ── AI 生成 ──
const genVisible = ref(false)
const generating = ref(false)
const genForm = reactive({ prompt: '', kind: 'auto', subject: '', difficulty: '', folder_id: null })
async function doGenerate() {
  if (!genForm.prompt.trim()) return ElMessage.warning('请输入知识点主题')
  generating.value = true
  try {
    const { data } = await request.post('/api/learning/materials/generate', {
      prompt: genForm.prompt, kind: genForm.kind, subject: genForm.subject,
      difficulty: genForm.difficulty, folder_id: genForm.folder_id
    }, {
      // v7.53：原本这条调用没单独设超时，吃 request.js 默认的 30s，而后端
      // ai_generate_material 按 AI_DOC_TIMEOUT=180s 等模型（services.py L716-722 的注释就写着
      // “这类产出动辄几千字”）——超 30s 的文档在浏览器这侧必被中断，而后端会继续跑完
      // 并写库：用户看到一条错，刷一下资料却已在库里。按后端上限放宽到 200s（留网络余量）
      timeout: 200 * 1000
    })
    genVisible.value = false
    if (data.source === 'rule') ElMessage.warning('AI 服务暂不可用，已生成规则化框架大纲')
    else ElMessage.success(`已生成「${data.kind_name || KINDS[data.kind] || data.kind}」`)
    genForm.prompt = ''
    loadMaterials(); loadFolders(); loadQuota(); loadIndex()   // 生成可能按 prompt 自动命中 KP 回填，树要跟着变
    viewMat.value = data.material
    pane.value = 'view'
    revealPane()
  } catch (e) {
    if (e.response?.status === 429) ElMessage.error(e.response.data?.message || '今日 AI 额度已用完')
  } finally { generating.value = false }
}

// 通知直达：/learning/materials?material=<id> 打开那一份（v7.18 需求 b）。
// 单份 AI 生成的通知带 related_id，光落到列表页还得用户自己找刚才那份。
async function openMaterialFromQuery() {
  const mid = Number(route.query.material)
  if (mid) await openView({ id: mid })
}

// v7.53/7.58：/learning/materials?kp=&kp_name=&major=&course=&chapter=&untagged=1
// 由知识点页深链与左树点选写入。必须先于 loadMaterials 把 URL 筛子读进状态，
// 否则列表拉两次、谁后回来谁覆盖；hydrateCatNames 等树数据回来后补筛子显示名。
function applyCatQuery() {
  const kp = Number(route.query.kp)
  if (kp) {
    filters.kp = kp
    kpFilterName.value = String(route.query.kp_name || '')
  }
  cat.major_id = Number(route.query.major) || null
  cat.course_id = Number(route.query.course) || null
  cat.chapter_id = Number(route.query.chapter) || null
  cat.untagged = route.query.untagged === '1'
}

onMounted(() => {
  // v7.53：原先 loadMaterials() 与 openMaterialFromQuery() 并发，谁后回来谁覆盖列表，
  // 带 ?kp= 进来会闪回整库；现在先把 URL 里的筛子读进状态再拉一次
  // （旧的 onMounted 已合并到本处，不得再开第二个，否则列表会拉两次）
  applyCatQuery()
  loadMaterials(); loadFolders(); loadQuota(); loadIndex(); openMaterialFromQuery()
  // 知识点下拉的专业候选（v7.58 编辑面板用），拉不到不拦页面
  request.get('/api/majors').then(({ data }) => { kpMajors.value = data || [] }).catch(() => {})
})
</script>

<style scoped>
.mat-page { padding: 4px; }
.page-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }
.page-head h2 { margin: 0; }
.head-right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mat-body { display: flex; gap: 14px; align-items: flex-start; flex-wrap: wrap; }
/* v7.59 拖动条：6px 竖条，hover/拖动时高亮（左夹导航↔列表、右夹列表↔面板） */
.col-grip { width: 6px; align-self: stretch; cursor: col-resize; border-radius: 3px;
  background: transparent; transition: background .15s; flex-shrink: 0; margin-top: 4px; }
.col-grip:hover, .col-grip:active { background: var(--el-color-primary-light-7, #c6e2ff); }
.folder-panel { width: 224px; flex-shrink: 0; background: var(--el-bg-color, #fff); border: 1px solid var(--el-border-color-lighter, #ebeef5); border-radius: 8px; padding: 8px; }
.folder-item { display: flex; align-items: center; gap: 6px; padding: 8px 10px; border-radius: 6px; cursor: pointer; font-size: 14px; }
.kind-item .folder-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.kind-item.zero { opacity: .55; }   /* 0 份的档也列出（分栏骨架稳定），但压暗不抢眼 */
.folder-item:hover { background: var(--el-fill-color-light, #f5f7fa); }
.folder-item.active { background: var(--el-color-primary-light-9, #ecf5ff); color: var(--el-color-primary, #409eff); }
.folder-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.folder-count { color: #909399; font-size: 12px; }
.folder-more { color: #909399; padding: 0 4px; }
.material-panel { flex: 1; min-width: 260px; }
/* v7.58 知识点索引树：四级缩进，行内右侧计数，选中态与文件夹一致 */
.kp-tree { max-height: 320px; overflow-y: auto; margin-bottom: 4px; }
.tree-row { display: flex; align-items: center; gap: 4px; padding: 5px 6px; border-radius: 6px; cursor: pointer; font-size: 13px; }
.tree-row:hover { background: var(--el-fill-color-light, #f5f7fa); }
.tree-row.active { background: var(--el-color-primary-light-9, #ecf5ff); color: var(--el-color-primary, #409eff); }
.tree-row.dead { opacity: .55; cursor: not-allowed; }
.tree-caret { width: 14px; flex-shrink: 0; color: #909399; font-size: 11px; text-align: center; }
.tree-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tree-count { color: #909399; font-size: 12px; flex-shrink: 0; }
.lvl-course { padding-left: 16px; }
.lvl-chapter { padding-left: 28px; }
.lvl-kp { padding-left: 40px; }
.lvl-untagged { border-top: 1px dashed var(--el-border-color-lighter, #ebeef5); margin-top: 4px; padding-top: 7px; }
.tree-tip { color: #909399; font-size: 12px; padding: 6px; line-height: 1.6; }
/* v7.58 右侧内嵌阅读/编辑面板：sticky 随页滚动，窄屏换行后占整行（见底部 media） */
.reader-panel { flex: 0 0 auto; min-width: 0; background: var(--el-bg-color, #fff); border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 8px; padding: 10px 14px; position: sticky; top: 12px; max-height: calc(100vh - 120px); overflow-y: auto; }
.rp-head { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; padding-bottom: 8px; border-bottom: 1px solid var(--el-border-color-lighter, #ebeef5); }
.rp-title { flex: 1; min-width: 0; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rp-tools { flex-shrink: 0; display: flex; align-items: center; gap: 8px; }
.rp-chain { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; color: var(--el-text-color-secondary, #909399);
  background: var(--el-fill-color-light, #f5f7fa); border-radius: 6px; padding: 6px 10px; margin-bottom: 8px; }
.rp-kp { color: #6366f1; }
.kp-pick { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mat-card { display: flex; align-items: center; gap: 8px; background: var(--el-bg-color, #fff); border: 1px solid var(--el-border-color-lighter, #ebeef5); border-radius: 8px; padding: 12px 14px; margin-bottom: 10px; }
/* v7.66 主文件成组：主卡左侧色条标记，同组随附卡（习题/其它）缩进体现联动从属，不另起列表 */
.mat-head { border-left: 3px solid #e6a23c; }
.mat-follow { margin-left: 22px; border-left: 3px solid var(--el-border-color-lighter, #ebeef5); }
.mat-main { flex: 1; min-width: 0; cursor: pointer; }
.mat-title { font-weight: 600; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.mat-excerpt { color: #606266; font-size: 13px; margin: 4px 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mat-meta { color: #909399; font-size: 12px; display: flex; gap: 6px; flex-wrap: wrap; }
.mat-kp { color: #6366f1; }
/* v7.43 A6：资料卡 KP/计划可点锚 */
.mat-anchor {
  color: #06b6d4;
  cursor: pointer;
}
.mat-anchor:hover { text-decoration: underline; }
.meta-item { margin-left: 4px; }
.mat-ops { flex-shrink: 0; }
/* v7.54 批量态：工具条走 Element CSS 变量，暗色主题自动适配 */
.batch-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
  padding: 8px 12px;
  border: 1px solid var(--el-color-warning-light-5, #f3d19e);
  background: var(--el-color-warning-light-9, #fdf6ec);
  border-radius: 8px;
}
.batch-count { font-size: 13px; color: var(--el-color-warning, #e6a23c); font-weight: 600; }
.mat-check { flex-shrink: 0; }
/* v7.54 全域检索弹窗分区 */
.gs-body { min-height: 120px; }
.gs-group { margin-bottom: 14px; }
.gs-head { display: flex; align-items: center; gap: 8px; font-size: 13px; margin-bottom: 4px; }
.gs-title { font-weight: 600; }
.gs-count { color: var(--el-text-color-secondary, #909399); }
.gs-more { margin-left: auto; color: #06b6d4; cursor: pointer; }
.gs-list { list-style: none; margin: 0; padding: 0; }
.gs-list li {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 6px;
  cursor: pointer;
  font-size: 13px;
}
.gs-list li:hover { background: var(--el-fill-color-light, #f5f7fa); }
.gs-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.gs-sub { color: var(--el-text-color-secondary, #909399); font-size: 12px; flex-shrink: 0; }
.view-head { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; flex-wrap: wrap; }
.view-meta { color: #909399; font-size: 12px; flex: 1; }
/* v7.44 举报弹窗提示（走 Element CSS 变量，暗色主题自动适配）*/
.rp-hint { color: var(--el-text-color-secondary); font-size: 13px; margin: 0 0 10px; }
.tip { color: #909399; font-size: 12px; margin-left: 10px; }
.tip-block { color: #909399; font-size: 12px; line-height: 1.7; margin-top: 6px; }
.tip-block code { background: rgba(127, 127, 127, .15); border-radius: 3px; padding: 0 4px; }
.rp-body { font-size: 14px; }
/* v7.58：原弹窗的 vh 系列/dlg-grip/view-body 拖拽样式随 el-dialog 一并拆除 */
@media (max-width: 768px) { .mat-body { flex-direction: column; } .folder-panel { width: 100%; }
  .col-grip { display: none; }
  .reader-panel { position: static; width: 100%; min-width: 0; max-height: none; } }
</style>
