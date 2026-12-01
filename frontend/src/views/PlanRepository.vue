<template>
  <div class="repo-page">
    <div class="page-header">
      <div>
        <h1 class="page-title">学习规划仓</h1>
        <p class="page-subtitle">不会规划也能开始：按学段选一套学习架构，导入即生成你的学习计划</p>
      </div>
      <div class="header-actions">
        <el-button type="primary" plain @click="$router.push('/learning/dashboard?mode=free')">
          <el-icon style="margin-right: 4px"><MagicStick /></el-icon>AI 主题规划
        </el-button>
        <el-button text @click="$router.push('/learning/plan')">我的学习计划</el-button>
        <el-button text @click="$router.push('/learning/paths')">专业路径</el-button>
        <el-button type="primary" @click="openCreate()">
          <el-icon style="margin-right: 4px"><Plus /></el-icon>新建模板
        </el-button>
      </div>
    </div>

    <el-tabs v-model="activeTab" @tab-change="onTabChange">
      <!-- ── 学习架构（按学段分类）────────────────────────── -->
      <el-tab-pane label="学习架构" name="frameworks">
        <div class="framework-guide">
          <span class="fg-step"><b>1</b> 选学段</span>
          <span class="fg-arrow">→</span>
          <span class="fg-step"><b>2</b> 选学科/专业</span>
          <span class="fg-arrow">→</span>
          <span class="fg-step"><b>3</b> 导入架构并设置周投入</span>
          <span class="fg-tip">只提供阶段骨架，不含具体讲义；导入后会按你的时间自动排好起止日期</span>
        </div>
        <div class="segment-row">
          <div v-for="c in categories" :key="c.key"
            :class="['seg-chip', { active: activeCategory === c.key }]"
            @click="switchCategory(c.key)">
            {{ c.label }}<span class="seg-count">{{ c.count }}</span>
          </div>
          <el-button class="add-subject-btn" text type="primary" @click="openSubjectDlg()">
            <el-icon style="margin-right: 4px"><Plus /></el-icon>添加学科/专业
          </el-button>
        </div>

        <div v-loading="subjectLoading" class="subject-row">
          <span :class="['subject-chip', { active: !activeSubjectId }]" @click="selectSubject(null)">
            全部学科
          </span>
          <span v-for="s in subjects" :key="s.id"
            :class="['subject-chip', { active: activeSubjectId === s.id }]"
            :title="subjectTip(s)"
            @click="selectSubject(s.id)">
            {{ s.name }}<em class="chip-count">{{ s.templates_count }}</em>
            <span v-if="s.major_name" class="chip-tag linked"
                  @click.stop="openMajorDlg(s)">专业·{{ s.major_name }}</span>
            <span v-else class="chip-tag suggest"
                  @click.stop="openMajorDlg(s)">{{ s.suggested_major_name ? '可关联' : '未关联' }}</span>
            <span v-if="s.is_mine" class="chip-del" title="删除该学科" @click.stop="removeSubject(s)">×</span>
          </span>
          <span v-if="!subjectLoading && !subjects.length" class="subject-empty">
            该分类还没有学科，点右上角「添加学科/专业」
          </span>
        </div>

        <div class="filter-row fw-filter">
          <el-input v-model="frameworkQ" placeholder="搜索架构名称 / 简介" clearable style="width: 240px"
                    :prefix-icon="Search" @change="loadFrameworks" @clear="loadFrameworks" />
          <el-select v-model="frameworkSource" style="width: 150px">
            <el-option label="全部来源" value="all" />
            <el-option label="系统内置" value="builtin" />
            <el-option label="我的架构" value="mine" />
          </el-select>
          <el-button type="primary" plain class="ai-plan-btn" @click="openAiDraft">
            <el-icon><MagicStick /></el-icon>&nbsp;AI 帮我规划
          </el-button>
          <span class="filter-count">共 {{ shownFrameworks.length }} 套学习架构</span>
        </div>

        <div v-loading="frameworkLoading">
          <el-empty v-if="!frameworkLoading && !shownFrameworks.length" :description="emptyFrameworkText">
            <el-button type="primary" @click="createFrameworkForCurrent">为当前分类创建学习架构</el-button>
          </el-empty>
          <div v-else class="tpl-grid">
            <div v-for="t in shownFrameworks" :key="t.id" class="tpl-card">
              <div class="tc-top">
                <span class="tc-title">{{ t.title }}</span>
                <el-tag v-if="t.is_builtin" size="small" type="success" effect="plain">内置</el-tag>
              </div>
              <p class="tc-desc">{{ t.description || '暂无简介' }}</p>
              <div v-if="t.stages?.length" class="tc-stages">
                <div v-for="(s, i) in t.stages" :key="i" class="tc-stage">
                  <span class="ts-no">{{ i + 1 }}</span>
                  <span class="ts-name">{{ s.title }}</span>
                  <span v-if="s.required === false" class="ts-opt">选修</span>
                  <span class="ts-min">{{ fmtStageHours(s.minutes) }}</span>
                </div>
                <span v-if="t.stages_more" class="ts-more">还有 {{ t.stages_more }} 个阶段，点「详情」查看全部</span>
              </div>
              <div class="tc-tags">
                <el-tag size="small" effect="plain">{{ t.category_label }}</el-tag>
                <el-tag v-if="t.subject_name" size="small" effect="plain" type="info">{{ t.subject_name }}</el-tag>
                <el-tag v-if="t.is_mine" size="small" type="warning" effect="plain">我的</el-tag>
              </div>
              <div class="tc-meta">
                <span>{{ t.items_count }} 个阶段</span>
                <span>建议投入约 {{ formatMinutes(t.total_minutes) }}</span>
                <span>被使用 {{ t.use_count }} 次</span>
              </div>
              <div class="tc-footer">
                <span class="tc-owner">
                  {{ t.is_builtin ? '系统内置框架' : (t.is_mine ? '我的模板' : '来自 ' + (t.owner_name || '-')) }}
                </span>
                <div class="tc-ops">
                  <el-button size="small" text @click="viewTemplate(t)">详情</el-button>
                  <!-- 能不能改由后端 can_edit 下发：内置框架教师可直改（保存即本地化），学生只读 -->
                  <template v-if="t.can_edit">
                    <el-button size="small" text type="primary" @click="openEdit(t)">编辑</el-button>
                    <el-button v-if="!t.is_builtin" size="small" text type="danger" @click="removeTemplate(t)">删除</el-button>
                    <el-button v-if="t.can_restore && !t.is_builtin" size="small" text @click="restoreBuiltin(t)">恢复内置</el-button>
                  </template>
                  <el-button v-if="!t.is_mine" size="small" text @click="forkTemplate(t)">复制</el-button>
                  <el-button size="small" type="primary" @click="askUse(t)">使用</el-button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </el-tab-pane>

      <!-- ── 专业课程库 ───────────────────────────────────── -->
      <el-tab-pane label="专业课程库" name="catalog">
        <div class="stat-row">
          <div v-for="s in catalogStats" :key="s.label" class="stat-chip">
            <span class="stat-num">{{ s.value }}</span>
            <span class="stat-label">{{ s.label }}</span>
          </div>
          <el-input
            v-model="catalogKw" placeholder="搜索课程名称" clearable
            style="width: 220px; margin-left: auto" @change="loadCatalog"
          />
        </div>

        <div v-loading="catalogLoading">
          <el-empty v-if="!catalog.majors.length" description="暂无课程数据" />
          <el-collapse v-else v-model="openMajors">
            <el-collapse-item v-for="m in catalog.majors" :key="m.id" :name="String(m.id)">
              <template #title>
                <span class="major-name">{{ m.name }}</span>
                <el-tag size="small" effect="plain">{{ m.department_name || '未分系' }}</el-tag>
                <el-tag size="small" type="info">{{ m.courses_count }} 门课程</el-tag>
              </template>
              <div class="course-grid">
                <div v-for="c in m.courses" :key="c.id" class="course-card">
                  <div class="cc-top">
                    <span class="cc-name">{{ c.name }}</span>
                    <el-tag v-if="c.credit" size="small" effect="plain">{{ c.credit }} 学分</el-tag>
                  </div>
                  <p class="cc-desc">{{ c.description || '暂无课程简介' }}</p>
                  <div class="cc-meta">
                    <span>{{ c.chapters_count }} 章节</span>
                    <span>{{ c.knowledge_points_count }} 知识点</span>
                  </div>
                  <div class="cc-actions">
                    <el-button size="small" type="primary" plain
                      @click="openCreate({
                        major_id: m.id,
                        items: [{ item_type: 'course', course_id: c.id, title: c.name, estimated_minutes: 120 }]
                      })">用此课程建模板</el-button>
                    <el-button size="small" text @click="openCreate({ major_id: m.id })">
                      新建该专业模板
                    </el-button>
                  </div>
                </div>
              </div>
            </el-collapse-item>
          </el-collapse>
        </div>
      </el-tab-pane>

      <!-- ── 模板广场 / 我的模板 ──────────────────────────── -->
      <el-tab-pane v-for="tab in listTabs" :key="tab.name" :label="tab.label" :name="tab.name">
        <div class="filter-row">
          <el-input
            v-model="filters.q" placeholder="搜索模板标题/简介" clearable
            style="width: 240px" @change="loadTemplates"
          />
          <el-select v-model="filters.major_id" placeholder="全部专业" clearable
            style="width: 180px" @change="loadTemplates">
            <el-option v-for="m in majors" :key="m.id" :label="majorLabel(m)" :value="m.id" />
          </el-select>
          <el-select v-model="filters.type" placeholder="全部类型" clearable
            style="width: 150px" @change="loadTemplates">
            <el-option label="结构化" value="structured" />
            <el-option label="非结构化" value="unstructured" />
          </el-select>
          <span class="filter-count">共 {{ listTotal }} 个模板</span>
        </div>

        <div v-loading="listLoading">
          <el-empty v-if="!listLoading && !currentList.length" :description="tab.name === 'mine' ? '你还没有创建模板' : '还没有公开模板'" />
          <div v-else class="tpl-grid">
            <div v-for="t in currentList" :key="t.id" class="tpl-card">
              <div class="tc-top">
                <span class="tc-title">{{ t.title }}</span>
                <el-tag size="small" :type="t.visibility === 'public' ? 'success' : 'info'">
                  {{ t.visibility === 'public' ? '公开' : '私有' }}
                </el-tag>
              </div>
              <p class="tc-desc">{{ t.description || '暂无简介' }}</p>
              <div class="tc-tags">
                <el-tag v-if="t.is_framework" size="small" effect="plain" type="success">学习架构</el-tag>
                <el-tag v-else size="small" effect="plain">
                  {{ t.template_type === 'structured' ? '结构化' : '非结构化' }}
                </el-tag>
                <el-tag size="small" effect="plain">{{ t.category_label }}</el-tag>
                <el-tag v-if="t.subject_name" size="small" type="info" effect="plain">{{ t.subject_name }}</el-tag>
                <el-tag v-if="t.major_name" size="small" effect="plain">{{ t.major_name }}</el-tag>
                <el-tag size="small" type="warning" effect="plain">{{ diffLabel(t.difficulty) }}</el-tag>
              </div>
              <div class="tc-meta">
                <span>{{ t.items_count }} 个条目</span>
                <span>约 {{ formatMinutes(t.total_minutes) }}</span>
                <span v-if="t.target_hours">目标 {{ t.target_hours }} 学时</span>
              </div>
              <div class="tc-footer">
                <span class="tc-owner">
                  {{ t.is_mine ? '我的模板' : (t.is_builtin ? '系统内置框架' : '来自 ' + (t.owner_name || '-')) }} · 被使用 {{ t.use_count }} 次
                </span>
                <div class="tc-ops">
                  <el-button size="small" text @click="viewTemplate(t)">详情</el-button>
                  <template v-if="t.can_edit">
                    <el-button size="small" text type="primary" @click="openEdit(t)">编辑</el-button>
                    <el-button v-if="!t.is_builtin" size="small" text type="danger" @click="removeTemplate(t)">删除</el-button>
                    <el-button v-if="t.can_restore && !t.is_builtin" size="small" text @click="restoreBuiltin(t)">恢复内置</el-button>
                  </template>
                  <el-button size="small" type="primary" @click="askUse(t)">使用</el-button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </el-tab-pane>
    </el-tabs>

    <!-- ── 模板详情抽屉 ────────────────────────────────────── -->
    <el-drawer v-model="detailDlg" :title="detail?.title || '模板详情'" size="520px">
      <template v-if="detail">
        <p class="detail-desc">{{ detail.description || '暂无简介' }}</p>
        <div class="detail-meta">
          <el-tag size="small" effect="plain">{{ detail.category_label }}</el-tag>
          <el-tag v-if="detail.subject_name" size="small" type="info" effect="plain">{{ detail.subject_name }}</el-tag>
          <el-tag size="small" effect="plain">{{ detail.major_name || '未关联专业' }}</el-tag>
          <el-tag v-if="detail.is_framework" size="small" type="success" effect="plain">学习架构（仅框架）</el-tag>
          <el-tag size="small" type="warning" effect="plain">{{ diffLabel(detail.difficulty) }}</el-tag>
          <span>{{ detail.items_count }} 个条目</span>
          <span>约 {{ formatMinutes(detail.total_minutes) }}</span>
        </div>
        <div class="detail-items">
          <div v-for="(it, i) in detail.items" :key="it.id" class="detail-item">
            <span class="di-order">{{ i + 1 }}</span>
            <div class="di-body">
              <div class="di-title-row">
                <span class="di-title">{{ it.title }}</span>
                <el-tag size="small" :type="typeTag(it.item_type)">{{ typeLabel(it.item_type) }}</el-tag>
                <el-tag v-if="!it.required" size="small" type="info">选修</el-tag>
              </div>
              <div class="di-meta">
                <span>建议约 {{ it.estimated_minutes || 60 }} 分钟</span>
                <el-link v-if="it.url" type="primary" :href="it.url" target="_blank" rel="noopener">打开外链</el-link>
                <el-link v-if="it.file_url" type="primary" :href="it.file_url" target="_blank" rel="noopener">下载附件</el-link>
              </div>
              <p v-if="it.content" class="di-content">{{ it.content }}</p>
            </div>
          </div>
        </div>
      </template>
      <template #footer>
        <el-button @click="detailDlg = false">关闭</el-button>
        <el-button v-if="detail && !detail.is_mine" @click="forkTemplate(detail)">复制为我的架构</el-button>
        <el-button v-if="detail && detail.can_restore && !detail.is_builtin" @click="restoreBuiltin(detail)">恢复内置</el-button>
        <el-button v-if="detail && detail.can_edit" @click="openEdit(detail)">编辑</el-button>
        <el-button type="primary" @click="detail && askUse(detail)">使用此模板</el-button>
      </template>
    </el-drawer>

    <!-- ── 使用模板（生成个人路径）────────────────────────── -->
    <el-dialog v-model="useDlg" title="使用模板生成学习计划" width="520px">
      <el-form label-width="90px">
        <el-form-item v-if="!useTarget?.is_framework" label="所属专业" required>
          <el-select v-model="useMajorId" placeholder="选择专业" filterable style="width: 100%">
            <el-option v-for="m in majors" :key="m.id" :label="majorLabel(m)" :value="m.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="计划标题">
          <el-input v-model="useTitle" maxlength="100" placeholder="留空则沿用模板标题" />
        </el-form-item>
        <template v-if="useTarget?.is_framework">
          <el-form-item label="开始日期">
            <el-date-picker v-model="useStartDate" type="date" value-format="YYYY-MM-DD"
                            placeholder="默认今天" style="width: 100%" />
          </el-form-item>
          <el-form-item label="每周投入">
            <el-input-number v-model="useWeeklyHours" :min="1" :max="80" :step="1" />
            <span class="form-inline-tip">小时 / 周，按真实可支配时间填</span>
            <div class="hour-presets">
              <span v-for="h in [5, 10, 15, 20]" :key="h" class="hour-chip"
                    :class="{ active: useWeeklyHours === h }" @click="useWeeklyHours = h">{{ h }}h</span>
            </div>
          </el-form-item>
          <el-form-item label="阶段范围">
            <el-checkbox v-model="useIncludeOptional">包含选修阶段</el-checkbox>
            <span class="form-inline-tip">关闭后只把必修阶段排进计划</span>
          </el-form-item>
        </template>
      </el-form>
      <div v-if="usePreview" class="use-preview">
        <div class="up-sum">
          <span>{{ usePreview.stages.length }} 个阶段</span>
          <span>约 {{ usePreview.total_hours }} 小时</span>
          <span>预计 {{ usePreview.weeks }} 周 · {{ usePreview.end_date }} 完成</span>
        </div>
        <div class="up-stages">
          <div v-for="(s, i) in usePreview.stages" :key="i" class="up-stage">
            <span class="ups-week">第{{ s.start_week }}-{{ s.end_week }}周</span>
            <span class="ups-title">{{ s.title }}</span>
            <span class="ups-date">{{ s.start_date.slice(5) }} ~ {{ s.end_date.slice(5) }}</span>
          </div>
        </div>
      </div>
      <el-alert v-if="useTooLong" type="warning" :closable="false" show-icon class="use-warn"
                title="预计超过 52 周"
                description="按当前每周投入，这套架构要一年以上。建议提高每周投入，或在编辑架构时合并阶段。" />
      <p class="form-hint">
        <template v-if="useTarget?.is_framework">
          学习架构只包含阶段与模块骨架，生成后会放进你的「自由学习空间」，可按自己的进度补充资料。
        </template>
        <template v-else>
          生成的是你自己的独立路径草稿，可在「专业路径」里继续调整节点。
        </template>
      </p>
      <template #footer>
        <el-button @click="useDlg = false">取消</el-button>
        <el-button type="primary" :loading="using" @click="doUse">生成计划</el-button>
      </template>
    </el-dialog>

    <!-- ── 添加学科/专业 ──────────────────────────────────── -->
    <el-dialog v-model="subjectDlg" title="添加学科/专业" width="420px">
      <el-form label-width="80px">
        <el-form-item label="所属分类" required>
          <el-select v-model="subjectForm.category" style="width: 100%" @change="loadEditorSubjects(subjectForm.category)">
            <el-option v-for="c in categories" :key="c.key" :label="c.label" :value="c.key" />
          </el-select>
        </el-form-item>
        <el-form-item label="名称" required>
          <el-input v-model="subjectForm.name" maxlength="50" placeholder="如：数据结构、考研数学、电工证" />
        </el-form-item>
        <el-form-item label="关联专业">
          <el-select v-model="subjectForm.major_id" placeholder="留空则同名时自动关联" clearable filterable
                     style="width: 100%">
            <el-option v-for="m in majorOptions" :key="m.id" :label="m.label" :value="m.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <p class="form-hint">添加后即可在该分类下创建学习架构；学科只属于你自己，不会影响他人目录。</p>
      <p class="form-hint">这里的「关联专业」指向在线考试/作业共用的那套专业，选上后两边数据直接互通。</p>
      <template #footer>
        <el-button @click="subjectDlg = false">取消</el-button>
        <el-button type="primary" :loading="subjectSaving" @click="saveSubject">添加</el-button>
      </template>
    </el-dialog>

    <!-- ── 学科关联教学专业 ──────────────────────────────── -->
    <el-dialog v-model="majorDlg" :title="`关联专业 · ${majorTarget ? majorTarget.name : ''}`" width="460px">
      <el-select v-model="majorPick" placeholder="选择要关联的教学专业" clearable filterable style="width: 100%">
        <el-option v-for="m in majorOptions" :key="m.id" :label="m.label" :value="m.id" />
      </el-select>
      <p class="form-hint">专业与在线考试、作业、练习共用同一套目录；关联后这里能直接看到该专业下的课程与章节。</p>
      <p class="form-hint">清空并确定即解除关联，模板本身不受影响。</p>
      <template #footer>
        <el-button @click="majorDlg = false">取消</el-button>
        <el-button type="primary" :loading="majorSaving" @click="saveMajorBind">确定</el-button>
      </template>
    </el-dialog>

    <!-- ── 模板编辑器 ─────────────────────────────────────── -->
    <el-dialog v-model="editor.visible" :title="editor.id ? '编辑模板' : '新建模板'" width="860px" top="6vh">
      <el-form :model="editor.form" label-width="90px">
        <div class="form-grid">
          <el-form-item label="模板标题" required>
            <el-input v-model="editor.form.title" maxlength="100" placeholder="如：数据结构期末冲刺路线" />
          </el-form-item>
          <el-form-item label="所属分类">
            <el-select v-model="editor.form.category" style="width: 100%" @change="onEditorCategoryChange">
              <el-option v-for="c in categories" :key="c.key" :label="c.label" :value="c.key" />
            </el-select>
          </el-form-item>
          <el-form-item label="学科/专业">
            <div class="subject-pick">
              <el-select v-model="editor.form.subject_id" placeholder="可选择或先添加学科" clearable filterable style="flex: 1">
                <el-option v-for="s in editorSubjects" :key="s.id" :label="s.name" :value="s.id" />
              </el-select>
              <el-button size="small" text type="primary" @click="openSubjectDlg(editor.form.category)">添加</el-button>
            </div>
          </el-form-item>
          <el-form-item label="关联专业">
            <el-select v-model="editor.form.major_id" placeholder="仅大学专业库需要（可不选）" clearable filterable style="width: 100%">
              <el-option v-for="m in majors" :key="m.id" :label="majorLabel(m)" :value="m.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="模板形态">
            <el-switch
              v-model="editor.form.is_framework"
              active-text="学习架构"
              inactive-text="素材模板"
              @change="onFrameworkChange"
            />
          </el-form-item>
          <el-form-item v-if="!editor.form.is_framework" label="模板类型">
            <el-radio-group v-model="editor.form.template_type">
              <el-radio-button value="structured">结构化</el-radio-button>
              <el-radio-button value="unstructured">非结构化</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="可见性">
            <el-radio-group v-model="editor.form.visibility">
              <el-radio-button value="private">私有</el-radio-button>
              <el-radio-button value="public">公开</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="难度">
            <el-select v-model="editor.form.difficulty" style="width: 100%">
              <el-option label="简单" value="easy" />
              <el-option label="中等" value="medium" />
              <el-option label="困难" value="hard" />
            </el-select>
          </el-form-item>
          <el-form-item label="目标学时">
            <el-input-number v-model="editor.form.target_hours" :min="1" :max="999" />
          </el-form-item>
        </div>
        <el-form-item label="模板简介">
          <el-input v-model="editor.form.description" type="textarea" :rows="2" maxlength="500" show-word-limit
            :placeholder="editor.form.is_framework ? '说明这套架构适合谁、覆盖哪个阶段，不要写具体知识点' : '这套模板适合谁、解决什么问题'" />
        </el-form-item>
      </el-form>

      <div class="editor-items-head">
        <span class="ei-title">
          {{ editor.form.is_framework ? '阶段/模块（顺序即学习顺序，只写框架）' : '学习条目（顺序即学习顺序）' }}
        </span>
        <div class="ei-tools">
          <span class="ei-sum">
            合计 {{ formatMinutes(editorTotalMinutes) }}
            <template v-if="editor.form.target_hours"> · 目标 {{ editor.form.target_hours }} 小时</template>
          </span>
          <el-button size="small" plain @click="openAiItems">
            <el-icon style="margin-right: 4px"><MagicStick /></el-icon>
            AI 生成{{ editor.form.is_framework ? '阶段' : '条目' }}
          </el-button>
          <el-dropdown v-if="editor.form.is_framework" trigger="click" @command="insertStagePreset">
            <el-button size="small" plain>常用阶段 ▾</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-for="p in STAGE_PRESETS" :key="p.key" :command="p.key">
                  {{ p.label }} · {{ formatMinutes(p.minutes) }}
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <el-button v-if="editor.form.is_framework" size="small" @click="distributeTargetHours">
            按目标学时分配
          </el-button>
          <el-button size="small" type="primary" plain @click="openItemDlg">
            <el-icon style="margin-right: 4px"><Plus /></el-icon>
            {{ editor.form.is_framework ? '添加阶段' : '添加条目' }}
          </el-button>
        </div>
      </div>
      <el-empty v-if="!editor.items.length"
        :description="editor.form.is_framework ? '还没有阶段，先添加一个阶段（只写目标与产出）' : '还没有条目，先添加课程/章节/外链/富文本/附件'"
        :image-size="70" />
      <div v-else class="editor-items">
        <div v-for="(it, i) in editor.items" :key="i" class="ei-row">
          <span class="ei-order">{{ i + 1 }}</span>
          <el-tag size="small" :type="typeTag(it.item_type)">{{ typeLabel(it.item_type) }}</el-tag>
          <span class="ei-name">{{ it.title || it.url || it.file_name || '未命名条目' }}</span>
          <span class="ei-min">{{ it.estimated_minutes || 60 }} 分钟</span>
          <el-switch v-model="it.required" size="small" active-text="必修" inline-prompt />
          <div class="ei-ops">
            <el-button size="small" text type="primary" @click="openRefine(i)">AI</el-button>
            <el-button size="small" text :disabled="i === 0" @click="moveItem(i, -1)">上移</el-button>
            <el-button size="small" text :disabled="i === editor.items.length - 1" @click="moveItem(i, 1)">下移</el-button>
            <el-button size="small" text @click="duplicateItem(i)">复制</el-button>
            <el-button size="small" text type="danger" @click="editor.items.splice(i, 1)">删除</el-button>
          </div>
        </div>
      </div>

      <template #footer>
        <el-button @click="editor.visible = false">取消</el-button>
        <el-button v-if="editor.items.length" :loading="revising" @click="openRevise()">AI 调整</el-button>
        <el-button v-if="editor.form.is_framework && editor.items.length" :loading="reviewing"
                   @click="aiReview">AI 体检</el-button>
        <el-button type="primary" :loading="editor.saving" @click="saveTemplate">保存模板</el-button>
      </template>
    </el-dialog>

    <!-- ── AI 生成模板条目（架构/素材通用）───────────────────── -->
    <el-dialog v-model="aiItemsDlg" :title="editor.form.is_framework ? 'AI 生成阶段' : 'AI 生成学习条目'"
               width="520px" append-to-body>
      <el-alert type="info" :closable="false" show-icon class="ai-alert"
                title="AI 只给结构（标题 / 学习要点 / 时长），不会编造课程、网址或文件；确认后才会写入编辑器。" />
      <el-form label-width="90px" class="ai-form">
        <el-form-item label="主题/目标">
          <el-input v-model="aiItemForm.goal" type="textarea" :rows="2" maxlength="300"
                    placeholder="可补充考试时间、薄弱模块、使用场景；留空则按模板标题生成" />
        </el-form-item>
        <el-form-item label="生成数量">
          <el-input-number v-model="aiItemForm.count" :min="3" :max="10" />
          <span class="form-inline-tip">条</span>
        </el-form-item>
        <el-form-item label="每周投入">
          <el-input-number v-model="aiItemForm.weeklyHours" :min="1" :max="60" />
          <span class="form-inline-tip">小时 / 周，用于估时长</span>
        </el-form-item>
        <el-form-item label="写入方式">
          <el-checkbox v-model="aiItemForm.replace" :disabled="!editor.items.length">覆盖现有条目</el-checkbox>
          <span class="form-inline-tip">不勾选则追加到末尾</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="aiItemsDlg = false">取消</el-button>
        <el-button type="primary" :loading="aiItemsLoading" @click="generateAiItems">
          生成并写入
        </el-button>
      </template>
    </el-dialog>

    <!-- ── AI 调整单条 ─────────────────────────────────────── -->
    <el-dialog v-model="refineDlg" title="AI 调整这一条" width="540px" append-to-body>
      <el-alert type="info" :closable="false" show-icon class="ai-alert"
                title="只改这一条、保留学习目标；不新增课程、网址或文件。" />
      <div class="rf-chips">
        <span v-for="c in REFINE_CHIPS" :key="c" class="hour-chip"
              @click="refineForm.instruction = c">{{ c }}</span>
      </div>
      <el-form label-width="80px" class="ai-form">
        <el-form-item label="调整要求">
          <el-input v-model="refineForm.instruction" type="textarea" :rows="2" maxlength="300"
                    placeholder="如：更具体一些；压缩到两周内；补上验收检查点" />
        </el-form-item>
        <el-form-item label="标题">
          <el-input v-model="refineForm.title" maxlength="200" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="refineForm.content" type="textarea" :rows="4" maxlength="1000" />
        </el-form-item>
        <el-form-item label="预计时长">
          <el-input-number v-model="refineForm.minutes" :min="15" :max="6000" :step="30" />
          <span class="form-inline-tip">分钟</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="refineDlg = false">取消</el-button>
        <el-button :loading="refining" @click="generateRefine">生成建议</el-button>
        <el-button type="primary" @click="applyRefine">应用到条目</el-button>
      </template>
    </el-dialog>

    <!-- ── AI 整体调整 ─────────────────────────────────────── -->
    <el-dialog v-model="reviseDlg" title="AI 调整整份模板" width="600px" append-to-body>
      <el-alert type="info" :closable="false" show-icon class="ai-alert"
                title="按一句话要求整体调整顺序、粒度与时长；结果先预览，应用后才写入编辑器。" />
      <div class="rf-chips">
        <span v-for="c in REVISE_CHIPS" :key="c" class="hour-chip"
              @click="reviseForm.instruction = c">{{ c }}</span>
      </div>
      <el-input v-model="reviseForm.instruction" type="textarea" :rows="3" maxlength="300"
                placeholder="如：压缩到一半时间；每阶段补检查点；把练习阶段提前" />
      <div v-if="revisePreview.length" class="rv-preview">
        <div class="rpp-head">
          调整后 {{ revisePreview.length }} 条 · 合计 {{ previewMinutes }} 分钟
        </div>
        <div v-for="(it, i) in revisePreview" :key="i" class="rpp-row">
          <span class="rpp-no">{{ i + 1 }}</span>
          <span class="rpp-title">{{ it.title }}</span>
          <span class="rpp-min">{{ it.estimated_minutes }} 分钟</span>
        </div>
      </div>
      <template #footer>
        <el-button @click="reviseDlg = false">取消</el-button>
        <el-button :loading="revising" @click="generateRevise">生成调整方案</el-button>
        <el-button type="primary" :disabled="!revisePreview.length" @click="applyRevise">
          应用到编辑器
        </el-button>
      </template>
    </el-dialog>

    <!-- ── AI 生成学习架构 ─────────────────────────────────── -->
    <el-dialog v-model="aiDlg" title="AI 帮我规划学习架构" width="580px" append-to-body>
      <el-alert type="info" :closable="false" show-icon class="ai-alert"
                title="AI 只生成阶段骨架（目标 / 产出 / 时长），不写具体知识点；生成后先放进编辑器，确认再保存。" />
      <el-form :model="aiForm" label-width="90px" class="ai-form">
        <el-form-item label="学段分类">
          <el-select v-model="aiForm.category" style="width: 100%" @change="loadAiSubjects">
            <el-option v-for="c in categories" :key="c.key" :label="c.label" :value="c.key" />
          </el-select>
        </el-form-item>
        <el-form-item label="学科/主题" required>
          <div class="subject-pick">
            <el-select v-model="aiForm.subjectId" placeholder="选已有学科" clearable filterable
                       style="flex: 1" @change="onAiSubjectPick">
              <el-option v-for="s in aiSubjects" :key="s.id" :label="s.name" :value="s.id" />
            </el-select>
            <el-input v-model="aiForm.subject" placeholder="或直接输入，如 考研数学" maxlength="60"
                      style="flex: 1" @input="aiForm.subjectId = null" />
          </div>
        </el-form-item>
        <el-form-item label="当前基础">
          <el-select v-model="aiForm.level" style="width: 100%">
            <el-option label="零基础 / 刚入门" value="零基础" />
            <el-option label="学过一遍，基础一般" value="学过一遍" />
            <el-option label="有基础，需要强化冲刺" value="有基础待强化" />
          </el-select>
        </el-form-item>
        <el-form-item label="学习目标">
          <el-input v-model="aiForm.goal" type="textarea" :rows="2" maxlength="300" show-word-limit
                    placeholder="如：3 个月后通过期末考试，目标 85 分" />
        </el-form-item>
        <el-form-item label="计划周期">
          <el-input-number v-model="aiForm.weeks" :min="1" :max="104" :step="1" />
          <span class="form-inline-tip">周</span>
          <span class="hour-presets ai-ticks">
            <span v-for="w in [4, 8, 12, 16]" :key="w" class="hour-chip"
                  :class="{ active: aiForm.weeks === w }" @click="aiForm.weeks = w">{{ w }}周</span>
          </span>
        </el-form-item>
        <el-form-item label="每周投入">
          <el-input-number v-model="aiForm.weeklyHours" :min="1" :max="60" :step="1" />
          <span class="form-inline-tip">小时 / 周</span>
          <span class="hour-presets ai-ticks">
            <span v-for="h in [5, 10, 15, 20]" :key="h" class="hour-chip"
                  :class="{ active: aiForm.weeklyHours === h }" @click="aiForm.weeklyHours = h">{{ h }}h</span>
          </span>
        </el-form-item>
        <el-form-item label="补充要求">
          <el-input v-model="aiForm.extra" type="textarea" :rows="2" maxlength="200"
                    placeholder="如：只有周末能多学 2 小时；不想刷太多题；需要包含实验" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="aiDlg = false">取消</el-button>
        <el-button type="primary" :loading="aiDrafting" @click="generateAiDraft">
          <el-icon><MagicStick /></el-icon>&nbsp;生成架构草稿
        </el-button>
      </template>
    </el-dialog>

    <!-- ── AI 学习架构体检 ─────────────────────────────────── -->
    <el-dialog v-model="reviewDlg" title="AI 学习架构体检" width="560px" append-to-body>
      <div class="rv-config">
        <span>每周可投入</span>
        <el-input-number v-model="reviewWeeklyHours" :min="1" :max="80" size="small" style="width: 110px" />
        <span>小时</span>
        <el-button size="small" type="primary" plain :loading="reviewing" @click="runAiReview">
          重新体检
        </el-button>
      </div>
      <div v-loading="reviewing" class="rv-body">
        <template v-if="review">
          <div class="rv-head">
            <el-progress type="dashboard" :percentage="review.score" :width="92"
                         :color="review.score >= 80 ? '#06b6d4' : '#f59e0b'" />
            <div class="rv-sum">
              <p>{{ review.summary || '已完成检查' }}</p>
              <el-tag v-if="reviewSource === 'rule'" size="small" type="info" effect="plain">
                AI 暂不可用 · 规则检查
              </el-tag>
            </div>
          </div>
          <div v-if="review.suggestions?.length" class="rv-list">
            <div v-for="(s, i) in review.suggestions" :key="i" class="rv-item" :class="'lv-' + s.level">
              <span class="rv-dot"></span><span>{{ s.text }}</span>
            </div>
          </div>
          <div v-if="review.risks?.length" class="rv-risks">
            <h4>风险提示</h4>
            <p v-for="(r, i) in review.risks" :key="i">• {{ r }}</p>
          </div>
        </template>
        <p v-else-if="!reviewing" class="rv-empty">暂无检查结果</p>
      </div>
      <template #footer>
        <el-button v-if="review" @click="applyReviewSuggestions">按建议优化架构</el-button>
        <el-button @click="reviewDlg = false">关闭</el-button>
      </template>
    </el-dialog>

    <!-- ── 添加条目 ───────────────────────────────────────── -->
    <el-dialog v-model="itemDlg" :title="editor.form.is_framework ? '添加阶段/模块' : '添加学习条目'" width="560px" append-to-body>
      <el-form label-width="90px">
        <el-form-item v-if="!editor.form.is_framework" label="条目类型">
          <el-radio-group v-model="itemForm.item_type" @change="resetItemPickers">
            <el-radio-button value="course">课程</el-radio-button>
            <el-radio-button value="chapter">章节</el-radio-button>
            <el-radio-button value="knowledge_point">知识点</el-radio-button>
            <el-radio-button value="link">外链</el-radio-button>
            <el-radio-button value="text">富文本</el-radio-button>
            <el-radio-button value="file">附件</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <!-- 学习架构：只写阶段框架 -->
        <template v-if="itemForm.item_type === 'module'">
          <el-form-item label="阶段名称" required>
            <el-input v-model="itemForm.title" maxlength="200" placeholder="如：第1阶段 · 基础梳理（4周）" />
          </el-form-item>
          <el-form-item label="框架说明" required>
            <el-input v-model="itemForm.content" type="textarea" :rows="5" maxlength="2000" show-word-limit
              placeholder="写清这一阶段的目标、重点与产出，不要写具体讲义或知识点&#10;例：目标：完成一轮通读；产出：各科框架笔记" />
          </el-form-item>
        </template>

        <template v-else>
          <el-form-item v-if="['course', 'chapter', 'knowledge_point'].includes(itemForm.item_type)" label="专业">
            <el-select v-model="picker.majorId" filterable placeholder="选择专业" style="width: 100%" @change="loadPickerCourses">
              <el-option v-for="m in majors" :key="m.id" :label="majorLabel(m)" :value="m.id" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="['course', 'chapter', 'knowledge_point'].includes(itemForm.item_type)" label="课程" required>
            <el-select v-model="picker.courseId" filterable placeholder="选择课程" style="width: 100%"
              :disabled="!picker.majorId" @change="loadPickerChapters">
              <el-option v-for="c in picker.courses" :key="c.id" :label="courseLabel(c)" :value="c.id" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="['chapter', 'knowledge_point'].includes(itemForm.item_type)" label="章节" required>
            <el-select v-model="picker.chapterId" filterable placeholder="选择章节" style="width: 100%"
              :disabled="!picker.courseId" @change="loadPickerKps">
              <el-option v-for="c in picker.chapters" :key="c.id" :label="c.name" :value="c.id" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="itemForm.item_type === 'knowledge_point'" label="知识点" required>
            <el-select v-model="picker.kpId" filterable placeholder="选择知识点" style="width: 100%"
              :disabled="!picker.chapterId">
              <el-option v-for="k in picker.kps" :key="k.id" :label="k.name" :value="k.id" />
            </el-select>
          </el-form-item>

          <el-form-item v-if="itemForm.item_type === 'link'" label="链接地址" required>
            <el-input v-model="itemForm.url" placeholder="https://..." maxlength="500" />
          </el-form-item>
          <el-form-item v-if="itemForm.item_type === 'text'" label="文字内容" required>
            <el-input v-model="itemForm.content" type="textarea" :rows="4" maxlength="5000" show-word-limit
              placeholder="写清这一步要学什么、看哪些要点" />
          </el-form-item>
          <el-form-item v-if="itemForm.item_type === 'file'" label="附件" required>
            <el-upload :show-file-list="false" :http-request="uploadItemFile">
              <el-button size="small" :loading="itemUploading">
                {{ itemForm.file_name ? '重新上传' : '选择文件上传' }}
              </el-button>
            </el-upload>
            <div v-if="itemForm.file_name" class="form-hint">
              已上传：{{ itemForm.original_name || itemForm.file_name }}
              <el-link type="primary" :href="'/uploads/' + itemForm.file_name" target="_blank" rel="noopener">查看</el-link>
            </div>
          </el-form-item>

          <el-form-item label="展示标题">
            <el-input v-model="itemForm.title" maxlength="200" placeholder="留空则用课程/章节/知识点名称" />
          </el-form-item>
        </template>

        <el-form-item label="预计分钟">
          <el-input-number v-model="itemForm.estimated_minutes" :min="5" :max="6000" :step="10" />
          <el-checkbox v-model="itemForm.required" style="margin-left: 16px">必修</el-checkbox>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="itemDlg = false">取消</el-button>
        <el-button type="primary" :loading="itemAdding" @click="addItem">添加</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Search, MagicStick } from '@element-plus/icons-vue'
import request from '../utils/request'
import { isSelfLearnItem } from '../utils/catalog'

const router = useRouter()

const activeTab = ref('frameworks')
const majors = ref([])

// ── 学习架构：分类 / 学科 / 框架列表 ─────────────────────
const DEFAULT_CATEGORIES = [
  { key: 'university', label: '大学', count: 0 },
  { key: 'middle', label: '中学', count: 0 },
  { key: 'primary', label: '小学', count: 0 },
  { key: 'social', label: '社会学科', count: 0 },
  { key: 'exam', label: '等级考试', count: 0 },
]
const categories = ref(DEFAULT_CATEGORIES.map(c => ({ ...c })))
const activeCategory = ref('university')
const subjects = ref([])
const subjectLoading = ref(false)
const activeSubjectId = ref(null)
const frameworkList = ref([])
const frameworkLoading = ref(false)
const frameworkQ = ref('')
const frameworkSource = ref('all')

const shownFrameworks = computed(() => frameworkList.value.filter(t => {
  if (frameworkSource.value === 'builtin') return !!t.is_builtin
  if (frameworkSource.value === 'mine') return !!t.is_mine
  return true
}))

const emptyFrameworkText = computed(() => {
  if (frameworkQ.value.trim()) return `没有找到与「${frameworkQ.value.trim()}」匹配的学习架构`
  if (frameworkSource.value !== 'all') return '当前来源筛选下没有学习架构，换个筛选试试'
  const subj = subjects.value.find(s => s.id === activeSubjectId.value)
  if (subj) return `「${subj.name}」还没有学习架构`
  return '该分类还没有可用的学习架构'
})

const activeSubjectName = computed(() => {
  const subj = subjects.value.find(s => s.id === activeSubjectId.value)
  return subj ? subj.name : ''
})

const loadCategories = async () => {
  try {
    const res = await request.get('/api/learning/plan-templates/categories',
      { params: { framework: '1' } })
    const rows = res.data || []
    if (rows.length) categories.value = rows
  } catch (e) { /* 拦截器已提示 */ }
}

const loadSubjects = async (category) => {
  subjectLoading.value = true
  try {
    const res = await request.get('/api/learning/plan-templates/subjects',
      { params: { category, framework: '1' } })
    subjects.value = res.data || []
  } catch (e) { subjects.value = [] }
  subjectLoading.value = false
}

const loadFrameworks = async () => {
  frameworkLoading.value = true
  try {
    const res = await request.get('/api/learning/plan-templates', {
      params: {
        scope: 'all',
        framework: '1',
        category: activeCategory.value,
        subject_id: activeSubjectId.value || undefined,
        q: frameworkQ.value.trim() || undefined,
        per_page: 100,
      }
    })
    frameworkList.value = res.data.items || []
  } catch (e) { frameworkList.value = [] }
  frameworkLoading.value = false
}

const switchCategory = (key) => {
  if (activeCategory.value === key) return
  activeCategory.value = key
  activeSubjectId.value = null
  loadSubjects(key)
  loadFrameworks()
}

const selectSubject = (id) => {
  activeSubjectId.value = id
  loadFrameworks()
}

// ── 专业课程库 ──────────────────────────────────────────
const catalog = ref({ majors: [], totals: {} })
const catalogKw = ref('')
const catalogLoading = ref(false)
const openMajors = ref([])

const catalogStats = computed(() => {
  const t = catalog.value.totals || {}
  return [
    { label: '专业', value: t.majors || 0 },
    { label: '课程', value: t.courses || 0 },
    { label: '章节', value: t.chapters || 0 },
    { label: '知识点', value: t.knowledge_points || 0 },
  ]
})

const loadCatalog = async () => {
  catalogLoading.value = true
  try {
    const res = await request.get('/api/learning/plan-templates/catalog',
      { params: { q: catalogKw.value || undefined } })
    catalog.value = res.data || { majors: [], totals: {} }
    // 默认展开第一个专业，避免一屏全折叠看不出有内容
    if (!openMajors.value.length && catalog.value.majors.length) {
      openMajors.value = [String(catalog.value.majors[0].id)]
    }
  } catch (e) {
    catalog.value = { majors: [], totals: {} }
  }
  catalogLoading.value = false
}

// ── 模板列表 ────────────────────────────────────────────
const listTabs = [
  { name: 'market', label: '模板广场' },
  { name: 'mine', label: '我的模板' },
]
const filters = reactive({ q: '', major_id: null, type: '' })
const marketList = ref([])
const mineList = ref([])
const listTotal = ref(0)
const listLoading = ref(false)

const currentList = computed(() => (activeTab.value === 'mine' ? mineList.value : marketList.value))

const loadTemplates = async () => {
  const scope = activeTab.value === 'mine' ? 'mine' : 'market'
  listLoading.value = true
  try {
    const res = await request.get('/api/learning/plan-templates', {
      params: {
        scope,
        q: filters.q || undefined,
        major_id: filters.major_id || undefined,
        type: filters.type || undefined,
        per_page: 100,
      }
    })
    if (scope === 'mine') mineList.value = res.data.items || []
    else marketList.value = res.data.items || []
    listTotal.value = res.data.total || 0
  } catch (e) { /* 拦截器已提示 */ }
  listLoading.value = false
}

const onTabChange = (name) => {
  if (name === 'catalog') {
    if (!catalog.value.majors.length) loadCatalog()
    return
  }
  if (name === 'frameworks') {
    loadFrameworks()
    return
  }
  loadTemplates()
}

// ── 学科/专业添加 ───────────────────────────────────────
const subjectDlg = ref(false)
const subjectSaving = ref(false)
const subjectForm = reactive({ name: '', category: 'university', major_id: null })
const editorSubjects = ref([])

const loadEditorSubjects = async (category) => {
  if (!category) { editorSubjects.value = []; return }
  try {
    const res = await request.get('/api/learning/plan-templates/subjects',
      { params: { category } })
    editorSubjects.value = res.data || []
  } catch (e) { editorSubjects.value = [] }
}

const openSubjectDlg = async (category) => {
  subjectForm.name = ''
  subjectForm.category = category || activeCategory.value
  subjectForm.major_id = null
  if (!majors.value.length) await loadMajors()
  subjectDlg.value = true
}

const saveSubject = async () => {
  const name = subjectForm.name.trim()
  if (!name) { ElMessage.warning('请填写学科名称'); return }
  subjectSaving.value = true
  try {
    const res = await request.post('/api/learning/plan-templates/subjects', {
      name, category: subjectForm.category, major_id: subjectForm.major_id || undefined,
    })
    ElMessage.success(res.data.message || '学科已添加')
    subjectDlg.value = false
    if (subjectForm.category === activeCategory.value) {
      await loadSubjects(activeCategory.value)
      await loadFrameworks()
    }
    if (subjectForm.category === editor.form.category) {
      await loadEditorSubjects(editor.form.category)
      if (editor.visible) editor.form.subject_id = res.data.id
    }
    loadCategories()
  } catch (e) { /* 拦截器已提示 */ }
  subjectSaving.value = false
}

const removeSubject = async (s) => {
  try {
    await ElMessageBox.confirm(
      `删除学科「${s.name}」？${s.templates_count ? '该学科下还有模板，需先移走模板。' : ''}`,
      '删除学科', { type: 'warning' })
  } catch (e) { return }
  try {
    await request.delete(`/api/learning/plan-templates/subjects/${s.id}`)
    ElMessage.success('学科已删除')
    if (activeSubjectId.value === s.id) activeSubjectId.value = null
    loadSubjects(activeCategory.value)
    loadFrameworks()
    loadCategories()
  } catch (e) { /* 拦截器已提示 */ }
}

// ── 学科 ↔ 教学专业映射（v7.47 主数据互通）─────────────────
const majorDlg = ref(false)
const majorTarget = ref(null)
const majorPick = ref(null)
const majorSaving = ref(false)

// 复用页面已有的 majors（/api/majors 六模块同一套）；容器专业也列在里面：
// 它下面挂的就是自我学习自建的课程，规划时同样能选，只在后缀上标清来源
const majorOptions = computed(() => majors.value.map(m => ({
  id: m.id,
  label: isSelfLearnItem(m)
    ? `${m.name}（自我学习空间）`
    : `${m.name} · ${m.courses_count || 0} 门课程`,
})))

// 六模块共用一套专业/课程，自我学习容器的条目不再屏蔽，只在后缀上标清来源
const majorLabel = (m) => (isSelfLearnItem(m) ? `${m.name}（自我学习空间）` : m.name)
const courseLabel = (c) => (isSelfLearnItem(c) ? `${c.name}（自我学习空间）` : c.name)

const subjectTip = (s) => {
  if (s.major_name) return `已关联专业「${s.major_name}」，${s.major_courses || 0} 门课程，点击调整`
  if (s.suggested_major_name) return `发现同名专业「${s.suggested_major_name}」，点击关联`
  return '未关联教学专业，点击可选择关联'
}

const openMajorDlg = async (s) => {
  majorTarget.value = s
  majorPick.value = s.major_id || s.suggested_major_id || null
  if (!majors.value.length) await loadMajors()
  majorDlg.value = true
}

const saveMajorBind = async () => {
  const s = majorTarget.value
  if (!s) return
  majorSaving.value = true
  try {
    const res = await request.put(`/api/learning/plan-templates/subjects/${s.id}/major`,
      { major_id: majorPick.value || null })
    ElMessage.success(res.data.message || '专业映射已更新')
    majorDlg.value = false
    await loadSubjects(activeCategory.value)
  } catch (e) { /* 拦截器已提示 */ }
  majorSaving.value = false
}

// ── 详情 ────────────────────────────────────────────────
const detailDlg = ref(false)
const detail = ref(null)

const viewTemplate = async (t) => {
  try {
    const res = await request.get(`/api/learning/plan-templates/${t.id}`)
    detail.value = res.data
    detailDlg.value = true
  } catch (e) { /* 拦截器已提示 */ }
}

// ── 使用模板 ────────────────────────────────────────────
const useDlg = ref(false)
const useTarget = ref(null)
const useMajorId = ref(null)
const useTitle = ref('')
const useStartDate = ref('')
const useWeeklyHours = ref(10)
const useIncludeOptional = ref(true)
const useDetail = ref(null)
const using = ref(false)

function todayStr() {
  const d = new Date()
  const p = (x) => String(x).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function parseLocalDate(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(s || ''))
  return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : null
}

function fmtLocalDate(d) {
  const p = (x) => String(x).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

// 与后端 _framework_schedule 保持同一口径：累计分钟按周向上取整，每阶段至少 1 周
function buildSchedule(items, startStr, weeklyHours) {
  const totalMinutes = (items || []).reduce((s, it) => s + (it.estimated_minutes || 0), 0)
  const perWeek = Math.max(1, Number(weeklyHours) || 10) * 60
  const start = parseLocalDate(startStr) || parseLocalDate(todayStr())
  const stages = []
  let cum = 0
  let prevEnd = 0
  ;(items || []).forEach(it => {
    cum += it.estimated_minutes || 0
    const endWeek = Math.max(prevEnd + 1, cum ? Math.ceil(cum / perWeek) : prevEnd + 1)
    stages.push({
      title: it.title || it.raw_title || '未命名阶段',
      hours: Math.round(((it.estimated_minutes || 0) / 60) * 10) / 10,
      start_week: prevEnd + 1,
      end_week: endWeek,
      start_date: fmtLocalDate(new Date(start.getFullYear(), start.getMonth(), start.getDate() + prevEnd * 7)),
      end_date: fmtLocalDate(new Date(start.getFullYear(), start.getMonth(), start.getDate() + endWeek * 7 - 1)),
    })
    prevEnd = endWeek
  })
  const weeks = prevEnd || 1
  return {
    weeks,
    total_hours: Math.round((totalMinutes / 60) * 10) / 10,
    end_date: fmtLocalDate(new Date(start.getFullYear(), start.getMonth(), start.getDate() + weeks * 7 - 1)),
    stages,
  }
}

const usePreview = computed(() => {
  const d = useDetail.value
  if (!d || !d.is_framework || !(d.items || []).length) return null
  // 与后端 use_items 同口径：关闭「包含选修」时只排必修，预览才对得上生成结果
  const items = d.items.filter(it => useIncludeOptional.value || it.required)
  if (!items.length) return null
  return buildSchedule(items, useStartDate.value, useWeeklyHours.value)
})

const useTooLong = computed(() => !!usePreview.value && usePreview.value.weeks > 52)

const askUse = async (t) => {
  useTarget.value = t
  useMajorId.value = t.major_id || null
  useTitle.value = ''
  useStartDate.value = todayStr()
  useWeeklyHours.value = 10
  useIncludeOptional.value = true
  useDetail.value = null
  useDlg.value = true
  if (!t.is_framework) return
  // 卡片只带前 6 个阶段预览；排期需要全量条目，打开时补拉一次详情
  try {
    if (detail.value && detail.value.id === t.id && detail.value.items) {
      useDetail.value = detail.value
    } else {
      useDetail.value = (await request.get(`/api/learning/plan-templates/${t.id}`)).data
    }
  } catch (e) { /* 拉不到详情的降级：不显示排期预览，仍可生成基础计划 */ }
}

const doUse = async () => {
  if (!useTarget.value.is_framework && !useMajorId.value) {
    ElMessage.warning('请选择所属专业')
    return
  }
  using.value = true
  try {
    const payload = {
      major_id: useMajorId.value || undefined,
      title: useTitle.value || undefined,
    }
    if (useTarget.value.is_framework) {
      payload.start_date = useStartDate.value || undefined
      payload.weekly_hours = useWeeklyHours.value || undefined
      payload.include_optional = !!useIncludeOptional.value
    }
    const res = await request.post(`/api/learning/plan-templates/${useTarget.value.id}/use`, payload)
    ElMessage.success(res.data.message || '已生成学习计划')
    useDlg.value = false
    detailDlg.value = false
    router.push(`/learning/paths/${res.data.path_id}`)
  } catch (e) { /* 拦截器已提示 */ }
  using.value = false
}

// 内置/他人公开架构不可改：复制成自己的私有副本后再编辑
const forkTemplate = async (t) => {
  try {
    const res = await request.post(`/api/learning/plan-templates/${t.id}/fork`)
    ElMessage.success(res.data.message || '已复制为我的架构')
    detailDlg.value = false
    await loadFrameworks()
    if (res.data.template) openEdit(res.data.template)
  } catch (e) { /* 拦截器已提示 */ }
}

// ── 编辑器 ──────────────────────────────────────────────
const emptyForm = () => ({
  title: '', description: '', major_id: null,
  category: 'university', subject_id: null, is_framework: false,
  template_type: 'structured', visibility: 'private',
  difficulty: 'medium', target_hours: null,
})
const editor = reactive({ visible: false, id: null, saving: false, form: emptyForm(), items: [] })

const openCreate = (preset = {}) => {
  editor.id = null
  editor.form = {
    ...emptyForm(),
    major_id: preset.major_id || null,
    category: preset.category || activeCategory.value,
    subject_id: preset.subject_id || null,
    is_framework: !!preset.is_framework,
  }
  loadEditorSubjects(editor.form.category)
  editor.items = (preset.items || []).map(it => ({
    item_type: it.item_type, title: it.title || '',
    course_id: it.course_id || null, chapter_id: it.chapter_id || null,
    knowledge_point_id: it.knowledge_point_id || null,
    url: it.url || '', content: it.content || '',
    file_name: it.file_name || null, file_size: it.file_size || null,
    required: it.required !== false,
    estimated_minutes: it.estimated_minutes || 60,
  }))
  editor.visible = true
}

const createFrameworkForCurrent = () => {
  openCreate({
    category: activeCategory.value,
    subject_id: activeSubjectId.value || null,
    is_framework: true,
  })
}

// ── v7.37 AI 规划与体检 ─────────────────────────────────
const aiDlg = ref(false)
const aiDrafting = ref(false)
const aiSubjects = ref([])
const aiForm = reactive({
  category: 'university', subjectId: null, subject: '', level: '学过一遍',
  goal: '', weeks: 8, weeklyHours: 10, extra: '',
})
const aiItemsDlg = ref(false)
const aiItemsLoading = ref(false)
const aiItemForm = reactive({ goal: '', count: 6, weeklyHours: 10, replace: false })
const refineDlg = ref(false)
const refining = ref(false)
const refineIdx = ref(-1)
const refineForm = reactive({ instruction: '', title: '', content: '', minutes: 60 })
const REFINE_CHIPS = ['更具体', '更精简', '补上检查点', '压缩到两周内', '降低难度']
const reviseDlg = ref(false)
const revising = ref(false)
const revisePreview = ref([])
const reviseForm = reactive({ instruction: '' })
const REVISE_CHIPS = ['压缩到一半时间', '每阶段补检查点', '补一个复盘阶段', '把练习阶段提前', '拆细基础阶段']
const previewMinutes = computed(() => revisePreview.value.reduce(
  (s, it) => s + (Number(it.estimated_minutes) || 0), 0))
const reviewDlg = ref(false)
const reviewing = ref(false)
const review = ref(null)
const reviewSource = ref('')
const reviewWeeklyHours = ref(10)

const loadAiSubjects = async (category) => {
  aiForm.subjectId = null
  if (!category) { aiSubjects.value = []; return }
  try {
    const res = await request.get('/api/learning/plan-templates/subjects', { params: { category } })
    aiSubjects.value = res.data || []
  } catch (e) { aiSubjects.value = [] }
}

const onAiSubjectPick = (id) => {
  const s = aiSubjects.value.find(x => x.id === id)
  if (s) aiForm.subject = s.name
}

const openAiDraft = async () => {
  aiForm.category = activeCategory.value
  aiForm.level = '学过一遍'
  aiForm.goal = ''
  aiForm.weeks = 8
  aiForm.weeklyHours = activeCategory.value === 'primary' ? 4 : 10
  aiForm.extra = ''
  const current = subjects.value.find(s => s.id === activeSubjectId.value)
  aiForm.subject = current ? current.name : ''
  aiDlg.value = true
  await loadAiSubjects(aiForm.category)
  aiForm.subjectId = current ? current.id : null
}

const generateAiDraft = async () => {
  const subject = (aiForm.subject || '').trim()
  if (!subject) { ElMessage.warning('请填写学科或学习主题'); return }
  aiDrafting.value = true
  try {
    const res = await request.post('/api/learning/plan-templates/ai-draft', {
      category: aiForm.category,
      subject,
      level: aiForm.level,
      goal: aiForm.goal,
      weeks: aiForm.weeks,
      weekly_hours: aiForm.weeklyHours,
      extra: aiForm.extra,
    })
    const draft = res.data.draft || {}
    // 只回填到编辑器，不直接保存：阶段名/时长/顺序都要用户过目
    openCreate({
      category: aiForm.category,
      subject_id: aiForm.subjectId || null,
      is_framework: true,
      items: (draft.stages || []).map(s => ({
        item_type: 'module',
        title: s.title,
        content: s.content,
        estimated_minutes: s.estimated_minutes,
        required: s.required !== false,
      })),
    })
    editor.form.title = draft.title || ''
    editor.form.description = draft.description || ''
    editor.form.target_hours = draft.target_hours || null
    aiDlg.value = false
    ElMessage.success(res.data.message || '已生成架构草稿，请确认后保存')
  } catch (e) { /* 拦截器已提示 */ }
  aiDrafting.value = false
}

const aiReview = () => {
  reviewWeeklyHours.value = aiForm.weeklyHours || 10
  reviewDlg.value = true
  runAiReview()
}

const runAiReview = async () => {
  if (!editor.items.length) return
  reviewing.value = true
  review.value = null
  reviewSource.value = ''
  try {
    const res = await request.post('/api/learning/plan-templates/ai-review', {
      subject: editor.form.title || '未命名学习架构',
      weekly_hours: reviewWeeklyHours.value || undefined,
      stages: editor.items.map(it => ({
        title: it.title || it.url || it.file_name || '未命名阶段',
        content: it.content || '',
        estimated_minutes: it.estimated_minutes || 60,
        required: it.required !== false,
      })),
    })
    review.value = res.data.review
    reviewSource.value = res.data.source
    if (res.data.source === 'rule') ElMessage.info('AI 暂不可用，已用规则检查')
  } catch (e) { /* 拦截器已提示 */ }
  reviewing.value = false
}

const openAiItems = () => {
  aiItemForm.goal = ''
  aiItemForm.count = editor.form.is_framework ? 5 : 6
  aiItemForm.weeklyHours = 10
  aiItemForm.replace = false
  aiItemsDlg.value = true
}

const generateAiItems = async () => {
  const title = (editor.form.title || '').trim()
  const goal = (aiItemForm.goal || '').trim()
  if (!title && !goal) {
    ElMessage.warning('先填写模板标题，或在「主题/目标」里说明要学什么')
    return
  }
  aiItemsLoading.value = true
  try {
    const res = await request.post('/api/learning/plan-templates/ai-items', {
      title,
      subject: title || goal,
      description: [editor.form.description, goal].filter(Boolean).join('\n'),
      is_framework: editor.form.is_framework,
      count: aiItemForm.count,
      weekly_hours: aiItemForm.weeklyHours,
    })
    const mapped = (res.data.items || []).map(it => ({
      item_type: 'module',
      title: it.title || '',
      course_id: null, chapter_id: null, knowledge_point_id: null,
      url: '', content: it.content || '',
      file_name: null, file_size: null,
      required: it.required !== false,
      estimated_minutes: it.estimated_minutes || 60,
    }))
    if (!mapped.length) { ElMessage.warning('AI 没有返回可用条目，请稍后重试'); return }
    if (aiItemForm.replace && editor.items.length) editor.items = mapped
    else editor.items.push(...mapped)
    if (editor.form.is_framework && !editor.form.target_hours) {
      const mins = mapped.reduce((s, it) => s + (Number(it.estimated_minutes) || 0), 0)
      editor.form.target_hours = Math.max(1, Math.round(mins / 60))
    }
    aiItemsDlg.value = false
    ElMessage.success(res.data.message || '已生成条目，确认后保存模板')
  } catch (e) { /* 拦截器已提示 */ }
  aiItemsLoading.value = false
}

const openRefine = (idx) => {
  const it = editor.items[idx]
  if (!it) return
  refineIdx.value = idx
  refineForm.instruction = ''
  refineForm.title = it.title || ''
  refineForm.content = it.content || ''
  refineForm.minutes = Number(it.estimated_minutes) || 60
  refineDlg.value = true
}

const generateRefine = async () => {
  if (!refineForm.instruction.trim()) { ElMessage.warning('先写一句调整要求'); return }
  refining.value = true
  try {
    const res = await request.post('/api/learning/plan-templates/ai-refine', {
      subject: editor.form.title || '',
      instruction: refineForm.instruction,
      item: {
        title: refineForm.title,
        content: refineForm.content,
        estimated_minutes: refineForm.minutes,
        required: true,
      },
    })
    const it = res.data.item || {}
    if (it.title) refineForm.title = it.title
    if (it.content !== undefined) refineForm.content = it.content
    if (it.estimated_minutes) refineForm.minutes = it.estimated_minutes
    if (res.data.source === 'rule') ElMessage.info('AI 暂不可用，已按关键词做保守调整')
  } catch (e) { /* 拦截器已提示 */ }
  refining.value = false
}

const applyRefine = () => {
  const it = editor.items[refineIdx.value]
  if (!it) return
  it.title = refineForm.title
  it.content = refineForm.content
  it.estimated_minutes = refineForm.minutes
  refineDlg.value = false
  ElMessage.success('已应用到这个条目')
}

const openRevise = (preset = '') => {
  reviseForm.instruction = preset
  revisePreview.value = []
  reviseDlg.value = true
}

const generateRevise = async () => {
  if (!reviseForm.instruction.trim()) { ElMessage.warning('先写一句调整要求'); return }
  if (!editor.items.length) { ElMessage.warning('还没有条目可调整'); return }
  revising.value = true
  try {
    const res = await request.post('/api/learning/plan-templates/ai-revise', {
      subject: editor.form.title || '',
      instruction: reviseForm.instruction,
      items: editor.items.map(it => ({
        title: it.title || it.url || it.file_name || '未命名条目',
        content: it.content || '',
        estimated_minutes: it.estimated_minutes || 60,
        required: it.required !== false,
      })),
    })
    revisePreview.value = res.data.items || []
    if (res.data.source === 'rule') ElMessage.info('AI 暂不可用，已按关键词做保守调整')
  } catch (e) { /* 拦截器已提示 */ }
  revising.value = false
}

const applyRevise = async () => {
  if (!revisePreview.value.length) return
  try {
    await ElMessageBox.confirm(
      '将用 AI 清单替换当前全部条目，原有课程/章节/附件绑定会丢失，是否继续？',
      '应用调整方案', { type: 'warning' })
  } catch (e) { return }
  editor.items = revisePreview.value.map(it => ({
    item_type: 'module',
    title: it.title || '',
    course_id: null, chapter_id: null, knowledge_point_id: null,
    url: '', content: it.content || '',
    file_name: null, file_size: null,
    required: it.required !== false,
    estimated_minutes: it.estimated_minutes || 60,
  }))
  reviseDlg.value = false
  ElMessage.success('已应用到编辑器，保存后生效')
}

const applyReviewSuggestions = () => {
  const lines = []
  ;(review.value?.suggestions || []).forEach((s) => {
    if (s.level !== 'ok') lines.push(`- ${s.text}`)
  })
  ;(review.value?.risks || []).forEach((r) => lines.push(`- 风险：${r}`))
  if (!lines.length) { ElMessage.info('这条架构没有需要调整的建议'); return }
  reviewDlg.value = false
  openRevise(['请根据以下体检结果优化架构：', ...lines].join('\n'))
}

const onEditorCategoryChange = (category) => {
  editor.form.subject_id = null
  loadEditorSubjects(category)
}

const onFrameworkChange = async (val) => {
  if (!val) return
  const others = editor.items.filter(it => it.item_type !== 'module')
  if (!others.length) return
  try {
    await ElMessageBox.confirm(
      `学习架构只保留阶段/模块条目，现有 ${others.length} 个其他类型条目将被移除，是否继续？`,
      '切换为学习架构', { type: 'warning' })
    editor.items = editor.items.filter(it => it.item_type === 'module')
  } catch (e) {
    editor.form.is_framework = false
  }
}

const openEdit = async (t) => {
  try {
    const res = await request.get(`/api/learning/plan-templates/${t.id}`)
    const d = res.data
    editor.id = d.id
    editor.form = {
      title: d.title, description: d.description || '',
      major_id: d.major_id, template_type: d.template_type,
      category: d.category || 'university', subject_id: d.subject_id,
      is_framework: !!d.is_framework,
      visibility: d.visibility, difficulty: d.difficulty || 'medium',
      target_hours: d.target_hours,
    }
    loadEditorSubjects(editor.form.category)
    editor.items = (d.items || []).map(it => ({
      item_type: it.item_type, title: it.raw_title || '',
      course_id: it.course_id, chapter_id: it.chapter_id,
      knowledge_point_id: it.knowledge_point_id,
      url: it.url || '', content: it.content || '',
      file_name: it.file_name, file_size: it.file_size,
      required: it.required,
      estimated_minutes: it.estimated_minutes || 60,
    }))
    editor.visible = true
  } catch (e) { /* 拦截器已提示 */ }
}

const saveTemplate = async () => {
  if (!editor.form.title.trim()) {
    ElMessage.warning('请填写模板标题')
    return
  }
  if (editor.form.is_framework && !editor.items.length) {
    ElMessage.warning('学习架构至少需要一个阶段/模块')
    return
  }
  editor.saving = true
  const payload = { ...editor.form, items: editor.items }
  try {
    const res = editor.id
      ? await request.put(`/api/learning/plan-templates/${editor.id}`, payload)
      : await request.post('/api/learning/plan-templates', payload)
    // 教师改内置框架时后端会返回「已转为本地版本」的提示，直接用它的口径
    ElMessage.success((res && res.data && res.data.message) || '模板已保存')
    editor.visible = false
    if (activeTab.value === 'catalog') activeTab.value = 'mine'
    loadCategories()
    if (activeTab.value === 'frameworks') {
      loadFrameworks()
      loadSubjects(activeCategory.value)
    } else {
      await loadTemplates()
    }
  } catch (e) { /* 拦截器已提示 */ }
  editor.saving = false
}

const removeTemplate = async (t) => {
  try {
    await ElMessageBox.confirm(
      `删除模板「${t.title}」？已用它生成的学习计划不受影响。`, '删除模板',
      { type: 'warning' })
  } catch (e) { return }
  try {
    await request.delete(`/api/learning/plan-templates/${t.id}`)
    ElMessage.success('模板已删除')
    loadCategories()
    if (activeTab.value === 'frameworks') {
      loadFrameworks()
      loadSubjects(activeCategory.value)
    } else {
      loadTemplates()
    }
  } catch (e) { /* 拦截器已提示 */ }
}

const restoreBuiltin = async (t) => {
  try {
    await ElMessageBox.confirm(
      `把「${t.title}」恢复为出厂内容？你本地改过的阶段与条目会被覆盖。`, '恢复内置',
      { type: 'warning' })
  } catch (e) { return }
  try {
    const res = await request.post(`/api/learning/plan-templates/${t.id}/restore-builtin`)
    ElMessage.success(res.data.message || '已恢复为出厂内容')
    detailDlg.value = false
    loadCategories()
    loadFrameworks()
    loadSubjects(activeCategory.value)
  } catch (e) { /* 拦截器已提示 */ }
}

const moveItem = (idx, delta) => {
  const target = idx + delta
  if (target < 0 || target >= editor.items.length) return
  const list = editor.items
  const [it] = list.splice(idx, 1)
  list.splice(target, 0, it)
}

const duplicateItem = (idx) => {
  const src = editor.items[idx]
  if (!src) return
  editor.items.splice(idx + 1, 0, {
    ...src,
    title: src.title ? `${src.title}（副本）` : '',
  })
}

// ── v7.36 规划辅助：常用阶段 + 按目标学时分配 ─────────────
// 目标画像很明确：「很多人不知道怎么规划」。给的是阶段骨架的起手式，不是知识点，
// 标题与说明都只写目标/产出；插入后仍可逐条改名与调时长，不锁死。
const STAGE_PRESETS = [
  { key: 'base', label: '基础梳理', minutes: 900,
    title: '基础梳理', content: '目标：完成一轮通读，建立知识地图。\n产出：章节框架笔记、术语表。' },
  { key: 'drill', label: '强化训练', minutes: 900,
    title: '强化训练', content: '目标：分专题刷题，暴露薄弱环节。\n产出：错题清单、解题模板。' },
  { key: 'exam', label: '真题冲刺', minutes: 600,
    title: '真题冲刺', content: '目标：按考试节奏做真题，训练时间分配。\n产出：真题得分记录与复盘。' },
  { key: 'review', label: '查漏补缺', minutes: 480,
    title: '查漏补缺', content: '目标：回炉高频错题与易忘点。\n产出：个人易错点清单。' },
  { key: 'summary', label: '复盘总结', minutes: 300,
    title: '复盘总结', content: '目标：回顾阶段目标完成度，沉淀可复用方法。\n产出：阶段复盘笔记。' },
]

const insertStagePreset = (key) => {
  const p = STAGE_PRESETS.find(x => x.key === key)
  if (!p) return
  editor.items.push({
    item_type: 'module',
    title: `第${editor.items.length + 1}阶段 · ${p.title}`,
    content: p.content,
    required: true,
    estimated_minutes: p.minutes,
    url: '',
    file_name: null, file_size: null,
    course_id: null, chapter_id: null, knowledge_point_id: null,
  })
}

const editorTotalMinutes = computed(() =>
  editor.items.reduce((s, it) => s + (Number(it.estimated_minutes) || 0), 0))

const distributeTargetHours = () => {
  const targetHours = Number(editor.form.target_hours) || 0
  if (!targetHours) { ElMessage.warning('先在表单里填写「目标学时」'); return }
  if (!editor.items.length) { ElMessage.warning('还没有阶段可以分配'); return }
  const target = targetHours * 60
  // 按现有分钟占比分配，最后一段吃差值；每段至少 15 分钟，避免出现 0 分钟阶段
  const weights = editor.items.map(it => Number(it.estimated_minutes) || 0)
  const sum = weights.reduce((a, b) => a + b, 0)
  let allocated = 0
  editor.items.forEach((it, i) => {
    const share = sum > 0 ? weights[i] / sum : 1 / editor.items.length
    const raw = i === editor.items.length - 1 ? target - allocated : Math.round((target * share) / 5) * 5
    const v = Math.max(15, raw)
    it.estimated_minutes = v
    allocated += v
  })
  ElMessage.success('已按目标学时重新分配各阶段时长')
}

// ── 添加条目 ────────────────────────────────────────────
const itemDlg = ref(false)
const itemAdding = ref(false)
const itemUploading = ref(false)
const emptyItemForm = () => ({
  item_type: 'course', title: '', url: '', content: '',
  file_name: null, original_name: '', file_size: null,
  required: true, estimated_minutes: 60,
})
const itemForm = reactive(emptyItemForm())
const picker = reactive({ majorId: null, courseId: null, chapterId: null, kpId: null, courses: [], chapters: [], kps: [] })

const openItemDlg = () => {
  const isFramework = editor.form.is_framework
  Object.assign(itemForm, emptyItemForm())
  itemForm.item_type = isFramework ? 'module' : 'course'
  if (isFramework) {
    itemForm.estimated_minutes = 600
  }
  resetItemPickers()
  itemDlg.value = true
}

const resetItemPickers = () => {
  picker.majorId = editor.form.major_id || null
  picker.courseId = null
  picker.chapterId = null
  picker.kpId = null
  picker.courses = []
  picker.chapters = []
  picker.kps = []
  if (picker.majorId) loadPickerCourses(picker.majorId)
}

const loadPickerCourses = async (majorId) => {
  picker.courseId = null
  picker.chapterId = null
  picker.kpId = null
  picker.chapters = []
  picker.kps = []
  picker.courses = []
  if (!majorId) return
  try {
    const res = await request.get('/api/courses', { params: { major_id: majorId } })
    picker.courses = res.data || []
  } catch (e) { /* 拦截器已提示 */ }
}

const loadPickerChapters = async (courseId) => {
  picker.chapterId = null
  picker.kpId = null
  picker.kps = []
  picker.chapters = []
  if (!courseId) return
  try {
    const res = await request.get('/api/chapters', { params: { course_id: courseId } })
    picker.chapters = res.data || []
  } catch (e) { /* 拦截器已提示 */ }
}

const loadPickerKps = async (chapterId) => {
  picker.kpId = null
  picker.kps = []
  if (!chapterId) return
  try {
    const res = await request.get('/api/learning/knowledge-points', { params: { chapter_id: chapterId } })
    picker.kps = res.data || []
  } catch (e) { /* 拦截器已提示 */ }
}

const uploadItemFile = async (options) => {
  const fd = new FormData()
  fd.append('file', options.file)
  itemUploading.value = true
  try {
    const res = await request.post('/api/learning/plan-templates/upload', fd,
      { headers: { 'Content-Type': 'multipart/form-data' } })
    itemForm.file_name = res.data.file_name
    itemForm.original_name = res.data.original_name
    itemForm.file_size = res.data.file_size
    if (!itemForm.title) itemForm.title = res.data.original_name
    ElMessage.success('附件已上传')
  } catch (e) { /* 拦截器已提示 */ }
  itemUploading.value = false
}

const addItem = () => {
  const t = itemForm.item_type
  const item = {
    item_type: t, title: itemForm.title || '',
    required: itemForm.required,
    estimated_minutes: itemForm.estimated_minutes || 60,
    url: '', content: '', file_name: null, file_size: null,
    course_id: null, chapter_id: null, knowledge_point_id: null,
  }
  if (t === 'module') {
    if (!itemForm.title.trim()) { ElMessage.warning('请填写阶段名称'); return }
    if (!itemForm.content.trim()) { ElMessage.warning('请填写阶段框架说明（目标与产出）'); return }
    item.title = itemForm.title.trim()
    item.content = itemForm.content.trim()
  }
  if (t === 'course' || t === 'chapter' || t === 'knowledge_point') {
    if (!picker.courseId) { ElMessage.warning('请选择课程'); return }
    item.course_id = picker.courseId
  }
  if (t === 'chapter' || t === 'knowledge_point') {
    if (!picker.chapterId) { ElMessage.warning('请选择章节'); return }
    item.chapter_id = picker.chapterId
    item.course_id = null
  }
  if (t === 'knowledge_point') {
    if (!picker.kpId) { ElMessage.warning('请选择知识点'); return }
    item.knowledge_point_id = picker.kpId
    item.chapter_id = null
  }
  if (t === 'link') {
    if (!itemForm.url.trim()) { ElMessage.warning('请填写链接地址'); return }
    item.url = itemForm.url.trim()
  }
  if (t === 'text') {
    if (!itemForm.content.trim()) { ElMessage.warning('请填写文字内容'); return }
    item.content = itemForm.content.trim()
  }
  if (t === 'file') {
    if (!itemForm.file_name) { ElMessage.warning('请先上传附件'); return }
    item.file_name = itemForm.file_name
    item.file_size = itemForm.file_size
  }
  editor.items.push(item)
  itemDlg.value = false
}

// ── 展示工具 ────────────────────────────────────────────
const typeLabel = (t) => ({
  course: '课程', chapter: '章节', knowledge_point: '知识点',
  link: '外链', text: '富文本', file: '附件', module: '阶段',
}[t] || t)

const typeTag = (t) => ({
  course: 'primary', chapter: 'success', knowledge_point: 'warning',
  link: 'info', text: 'info', file: 'danger', module: 'success',
}[t] || 'info')

const diffLabel = (d) => ({ easy: '简单', medium: '中等', hard: '困难' }[d] || d || '中等')

const formatMinutes = (m) => {
  const v = Number(m || 0)
  if (v < 60) return `${v} 分钟`
  const h = Math.floor(v / 60)
  const rest = v % 60
  return rest ? `${h} 小时 ${rest} 分钟` : `${h} 小时`
}

const fmtStageHours = (m) => {
  const v = Number(m || 0)
  if (!v) return '—'
  return v < 60 ? `${v}分钟` : `${Math.round((v / 60) * 10) / 10}小时`
}

const loadMajors = async () => {
  try {
    const res = await request.get('/api/majors')
    majors.value = res.data || []
  } catch (e) { majors.value = [] }
}

onMounted(() => {
  loadMajors()
  loadCategories()
  loadSubjects(activeCategory.value)
  loadFrameworks()
})
</script>

<style scoped>
.repo-page {
  padding: 20px;
  max-width: 1240px;
}

.page-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.page-title {
  font-size: 26px;
  font-weight: 700;
  margin: 0 0 6px;
  color: var(--text-primary);
}

.page-subtitle {
  font-size: 14px;
  color: var(--text-muted);
  margin: 0;
}

/* ── 学习架构分类/学科 ─────────────────────────────── */
.segment-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.seg-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  border-radius: 999px;
  border: 1px solid var(--border-color);
  background: var(--bg-card);
  color: var(--text-secondary, var(--text-muted));
  font-size: 14px;
  cursor: pointer;
  transition: all 0.15s;
}

.seg-chip:hover {
  border-color: var(--brand-primary, #06b6d4);
}

.seg-chip.active {
  background: var(--brand-primary, #06b6d4);
  border-color: var(--brand-primary, #06b6d4);
  color: #fff;
}

.seg-count {
  font-size: 12px;
  opacity: 0.8;
}

.add-subject-btn {
  margin-left: auto;
}

.subject-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 16px;
  min-height: 32px;
}

.subject-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 12px;
  border-radius: 8px;
  border: 1px solid var(--border-color);
  background: var(--bg-card);
  color: var(--text-primary);
  font-size: 13px;
  cursor: pointer;
}

.subject-chip:hover {
  border-color: var(--brand-primary, #06b6d4);
}

.subject-chip.active {
  border-color: var(--brand-primary, #06b6d4);
  color: var(--brand-primary, #06b6d4);
  background: color-mix(in srgb, var(--brand-primary, #06b6d4) 10%, transparent);
}

.chip-count {
  font-style: normal;
  font-size: 11px;
  color: var(--text-muted);
}

.chip-del {
  margin-left: 2px;
  font-size: 14px;
  line-height: 1;
  color: var(--text-muted);
  border-radius: 50%;
  padding: 0 3px;
}

.chip-del:hover {
  color: #f56c6c;
}

.chip-tag {
  font-size: 11px;
  line-height: 1.5;
  padding: 0 6px;
  border-radius: 6px;
  cursor: pointer;
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chip-tag.linked {
  color: var(--brand-primary, #06b6d4);
  background: color-mix(in srgb, var(--brand-primary, #06b6d4) 12%, transparent);
}

.chip-tag.suggest {
  color: var(--text-muted);
  border: 1px dashed var(--border-color);
}

.subject-empty {
  font-size: 13px;
  color: var(--text-muted);
}

.subject-pick {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
}

/* ── 学习架构引导与筛选（v7.33）────────────────────── */
.framework-guide {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  margin-bottom: 14px;
  border-radius: 10px;
  border: 1px dashed var(--border-color);
  background: color-mix(in srgb, var(--brand-primary, #06b6d4) 6%, transparent);
  font-size: 13px;
  color: var(--text-secondary, var(--text-muted));
}

.fg-step {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-primary);
}

.fg-step b {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--brand-primary, #06b6d4);
  color: #fff;
  font-size: 11px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.fg-arrow {
  color: var(--text-muted);
}

.fg-tip {
  margin-left: auto;
  color: var(--text-muted);
  font-size: 12px;
}

.fw-filter {
  margin-bottom: 14px;
}

.form-inline-tip {
  margin-left: 10px;
  font-size: 12px;
  color: var(--text-muted);
}

/* ── 架构卡片阶段预览（v7.33）────────────────────────── */
.tc-stages {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border-radius: 8px;
  background: color-mix(in srgb, var(--brand-primary, #06b6d4) 4%, transparent);
}

.tc-stage {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-secondary, var(--text-muted));
}

.ts-no {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: color-mix(in srgb, var(--brand-primary, #06b6d4) 18%, transparent);
  color: var(--brand-primary, #06b6d4);
  font-size: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.ts-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ts-min {
  color: var(--text-muted);
  flex-shrink: 0;
}

.ts-more {
  font-size: 11px;
  color: var(--text-muted);
  padding-left: 22px;
}

/* ── 生成计划排期预览（v7.33）────────────────────────── */
.use-preview {
  margin: 4px 0 10px;
  border: 1px solid var(--border-color);
  border-radius: 10px;
  overflow: hidden;
}

.up-sum {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  padding: 8px 12px;
  font-size: 12px;
  color: var(--text-primary);
  background: color-mix(in srgb, var(--brand-primary, #06b6d4) 8%, transparent);
}

.up-stages {
  max-height: 180px;
  overflow-y: auto;
  padding: 6px 12px;
}

.up-stage {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 0;
  font-size: 12px;
  color: var(--text-secondary, var(--text-muted));
  border-bottom: 1px dashed var(--border-color);
}

.up-stage:last-child {
  border-bottom: none;
}

.ups-week {
  flex-shrink: 0;
  color: var(--brand-primary, #06b6d4);
  font-weight: 600;
}

.ups-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ups-date {
  flex-shrink: 0;
  color: var(--text-muted);
  font-size: 11px;
}

.stat-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.stat-chip {
  display: flex;
  align-items: baseline;
  gap: 6px;
  padding: 8px 16px;
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 10px;
}

.stat-num {
  font-size: 20px;
  font-weight: 700;
  color: var(--brand-primary, #06b6d4);
}

.stat-label {
  font-size: 13px;
  color: var(--text-muted);
}

.major-name {
  font-size: 15px;
  font-weight: 600;
  margin-right: 10px;
  color: var(--text-primary);
}

.course-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 14px;
  padding: 4px 0 8px;
}

.course-card {
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 12px;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.cc-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.cc-name {
  font-weight: 600;
  color: var(--text-primary);
}

.cc-desc {
  margin: 0;
  font-size: 13px;
  color: var(--text-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-height: 36px;
}

.cc-meta {
  display: flex;
  gap: 14px;
  font-size: 12px;
  color: var(--text-muted);
}

.cc-actions {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: auto;
}

.filter-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.filter-count {
  margin-left: auto;
  font-size: 13px;
  color: var(--text-muted);
}

.tpl-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 16px;
}

.tpl-card {
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 14px;
  padding: 18px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.tc-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}

.tc-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
}

.tc-desc {
  margin: 0;
  font-size: 13px;
  color: var(--text-muted);
  min-height: 38px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.tc-tags {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.tc-meta {
  display: flex;
  gap: 14px;
  font-size: 12px;
  color: var(--text-muted);
  flex-wrap: wrap;
}

.tc-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  border-top: 1px dashed var(--border-color);
  padding-top: 10px;
  margin-top: auto;
}

.tc-owner {
  font-size: 12px;
  color: var(--text-muted);
}

.tc-ops {
  display: flex;
  gap: 2px;
  flex-wrap: wrap;
}

.detail-desc {
  margin: 0 0 10px;
  color: var(--text-muted);
  font-size: 13px;
  line-height: 1.6;
}

.detail-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-muted);
  margin-bottom: 16px;
}

.detail-item {
  display: flex;
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px dashed var(--border-color);
}

.di-order {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: var(--brand-primary, #06b6d4);
  color: #fff;
  font-size: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.di-body {
  flex: 1;
  min-width: 0;
}

.di-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.di-title {
  font-weight: 600;
  color: var(--text-primary);
}

.di-meta {
  display: flex;
  gap: 12px;
  align-items: center;
  font-size: 12px;
  color: var(--text-muted);
  margin-top: 4px;
}

.di-content {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--text-secondary, var(--text-muted));
  white-space: pre-wrap;
}

.form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0 16px;
}

.editor-items-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin: 4px 0 10px;
}

.ei-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}

.editor-items {
  max-height: 320px;
  overflow-y: auto;
  border: 1px solid var(--border-color);
  border-radius: 10px;
}

.ei-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-bottom: 1px dashed var(--border-color);
}

.ei-row:last-child {
  border-bottom: none;
}

.ei-order {
  width: 20px;
  text-align: center;
  color: var(--text-muted);
  font-size: 12px;
}

.ei-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  color: var(--text-primary);
}

.ei-min {
  font-size: 12px;
  color: var(--text-muted);
}

.ei-ops {
  display: flex;
  gap: 0;
}

/* v7.36 规划辅助 */
.ei-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.ei-sum {
  font-size: 12px;
  color: var(--text-muted);
}

.ts-opt {
  flex-shrink: 0;
  font-size: 10px;
  color: #b45309;
  background: rgba(245, 158, 11, 0.14);
  border-radius: 4px;
  padding: 0 4px;
}

.hour-presets {
  display: flex;
  gap: 6px;
  margin-left: 12px;
}

.hour-chip {
  font-size: 12px;
  padding: 1px 9px;
  border: 1px solid var(--border-color);
  border-radius: 999px;
  color: var(--text-muted);
  cursor: pointer;
  line-height: 20px;
}

.hour-chip:hover {
  border-color: #06b6d4;
  color: #0891b2;
}

.hour-chip.active {
  border-color: #06b6d4;
  background: rgba(6, 182, 212, 0.12);
  color: #0e7490;
  font-weight: 600;
}

.use-warn {
  margin-top: 10px;
}

.form-hint {
  font-size: 12px;
  color: var(--text-muted);
  line-height: 1.6;
}

/* v7.37 AI 规划与体检 */
.ai-plan-btn {
  margin-left: auto;
}

.ai-alert {
  margin-bottom: 14px;
}

.ai-form .el-form-item {
  margin-bottom: 14px;
}

.ai-ticks {
  margin-left: 10px;
}

.rv-body {
  min-height: 120px;
}

.rv-config {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--text-muted);
  margin-bottom: 12px;
}

/* v7.39 单条改写 / 整体调整 */
.rf-chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin: 10px 0;
}

.rv-preview {
  margin-top: 12px;
  border: 1px solid var(--border-color);
  border-radius: 8px;
  padding: 8px 10px;
  max-height: 240px;
  overflow-y: auto;
}

.rpp-head {
  font-size: 12px;
  color: var(--text-muted);
  margin-bottom: 6px;
}

.rpp-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  padding: 4px 0;
  border-top: 1px dashed var(--border-color);
}

.rpp-no {
  width: 18px;
  color: var(--text-muted);
  flex-shrink: 0;
}

.rpp-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-primary);
}

.rpp-min {
  color: var(--text-muted);
  flex-shrink: 0;
}

.rv-head {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-bottom: 12px;
}

.rv-sum {
  flex: 1;
  font-size: 13px;
  color: var(--text-primary);
}

.rv-sum p {
  margin: 0 0 6px;
  line-height: 1.6;
}

.rv-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 10px 0;
}

.rv-item {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.6;
  background: rgba(148, 163, 184, 0.09);
  color: var(--text-primary);
}

.rv-item .rv-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  margin-top: 7px;
  flex-shrink: 0;
  background: #06b6d4;
}

.rv-item.lv-warn {
  background: rgba(245, 158, 11, 0.1);
}

.rv-item.lv-warn .rv-dot {
  background: #f59e0b;
}

.rv-item.lv-ok {
  background: rgba(16, 185, 129, 0.1);
}

.rv-item.lv-ok .rv-dot {
  background: #10b981;
}

.rv-risks h4 {
  margin: 12px 0 6px;
  font-size: 13px;
  color: var(--text-primary);
}

.rv-risks p {
  margin: 0 0 4px;
  font-size: 12px;
  color: #b45309;
  line-height: 1.6;
}

.rv-empty {
  text-align: center;
  color: var(--text-muted);
  font-size: 13px;
  padding: 20px 0;
}

@media (max-width: 640px) {
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
