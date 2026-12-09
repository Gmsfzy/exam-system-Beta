<template>
  <div class="page-wrapper">
    <div class="page-header">
      <div class="header-title">
        <h2>考试管理</h2>
        <p>管理您创建的所有考试</p>
      </div>
      <div class="header-actions">
        <el-button type="primary" @click="showCreateModal = true">
          <el-icon><Plus /></el-icon>
          创建考试
        </el-button>
      </div>
    </div>

    <!-- v7.67 规划应用跨模块引导条（只读，无 active 计划时不渲染） -->
    <PlanContextBar />

    <div class="stats-row">
      <div class="stat-card">
        <div class="stat-icon" style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%)">
          <el-icon :size="24" color="white"><Document /></el-icon>
        </div>
        <div class="stat-info">
          <div class="stat-value">{{ exams.length }}</div>
          <div class="stat-label">考试总数</div>
        </div>
      </div>
      <div class="stat-card">
        <div class="stat-icon" style="background: linear-gradient(135deg, #f59e0b 0%, #d97706 100%)">
          <el-icon :size="24" color="white"><Clock /></el-icon>
        </div>
        <div class="stat-info">
          <div class="stat-value">{{ draftCount }}</div>
          <div class="stat-label">草稿状态</div>
        </div>
      </div>
      <div class="stat-card">
        <div class="stat-icon" style="background: linear-gradient(135deg, #10b981 0%, #059669 100%)">
          <el-icon :size="24" color="white"><VideoPlay /></el-icon>
        </div>
        <div class="stat-info">
          <div class="stat-value">{{ publishedCount }}</div>
          <div class="stat-label">进行中</div>
        </div>
      </div>
      <div class="stat-card">
        <div class="stat-icon" style="background: linear-gradient(135deg, #8b5cf6 0%, #7c3aed 100%)">
          <el-icon :size="24" color="white"><Check /></el-icon>
        </div>
        <div class="stat-info">
          <div class="stat-value">{{ endedCount }}</div>
          <div class="stat-label">已结束</div>
        </div>
      </div>
    </div>

    <div class="filter-bar">
      <el-select v-model="statusFilter" placeholder="筛选状态" clearable>
        <el-option value="draft" label="草稿" />
        <el-option value="published" label="进行中" />
        <el-option value="ended" label="已结束" />
      </el-select>
      <el-input v-model="searchText" placeholder="搜索考试名称" prefix-icon="Search" />
    </div>

    <div class="exam-grid">
      <div
        v-for="exam in filteredExams"
        :key="exam.id"
        class="exam-card"
        :class="exam.status"
        @contextmenu.prevent="examMenu($event, exam)"
      >
        <div class="card-header">
          <span :class="['badge-status', exam.status]">{{ statusLabels[exam.status] }}</span>
          <div style="display: flex; align-items: center; gap: 8px">
            <span v-if="exam.results_published === false" class="unpublished-tag">成绩未发布</span>
            <el-dropdown @command="(action) => handleDropdownAction(action, exam)">
              <el-button text>
                <el-icon><MoreFilled /></el-icon>
              </el-button>
              <template #dropdown>
                <el-dropdown-menu>
                <el-dropdown-item command="smart">智能组卷</el-dropdown-item>
                <el-dropdown-item command="questions">管理题目</el-dropdown-item>
                <el-dropdown-item command="discuss">讨论区</el-dropdown-item>
                <el-dropdown-item command="students">邀请学生</el-dropdown-item>
                <el-dropdown-item command="monitor">实时监考</el-dropdown-item>
                <el-dropdown-item command="analysis">试题分析</el-dropdown-item>
                <el-dropdown-item command="plagiarism">代码查重</el-dropdown-item>
                <el-dropdown-item command="inspect">AI 试卷质检</el-dropdown-item>
                <el-dropdown-item command="export">导出成绩</el-dropdown-item>
                <el-dropdown-item command="publishResults" divided>
                  {{ exam.results_published === false ? '发布成绩' : '撤回成绩' }}
                </el-dropdown-item>
                <el-dropdown-item divided command="edit">编辑</el-dropdown-item>
                <el-dropdown-item command="delete" divided>删除考试</el-dropdown-item>
              </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </div>
        <h3 class="exam-title">{{ exam.title }}</h3>
        <p class="exam-desc">{{ exam.description }}</p>
        <div class="exam-meta">
          <div class="meta-item">
            <el-icon :size="14"><Calendar /></el-icon>
            <span>{{ formatDate(exam.start_time) }}</span>
          </div>
          <div class="meta-item">
            <el-icon :size="14"><Clock /></el-icon>
            <span>{{ exam.duration }}分钟</span>
          </div>
        </div>
        <div class="card-footer">
          <el-button
            v-if="exam.status === 'draft' || exam.status === 'ended'"
            type="primary"
            @click="publishExam(exam.id)"
          >
            <el-icon><Star /></el-icon>{{ exam.status === 'ended' ? '重新发布' : '发布考试' }}
          </el-button>
          <el-button
            v-if="exam.status === 'published'"
            type="danger"
            @click="endExam(exam.id)"
          >
            <el-icon><Bell /></el-icon>结束考试
          </el-button>
          <el-button
            v-if="exam.status === 'ended'"
            type="success"
            @click="viewResults(exam.id)"
          >
            <el-icon><User /></el-icon>查看成绩
          </el-button>
        </div>
      </div>
    </div>

    <div v-if="filteredExams.length === 0" class="empty-state">
      <div class="empty-icon">
        <el-icon :size="64" color="#cbd5e1"><Document /></el-icon>
      </div>
      <h3>暂无考试</h3>
      <p>点击右上角按钮创建您的第一场考试</p>
    </div>

    <el-dialog v-model="showCreateModal" title="创建考试" width="600px" @closed="resetForm">
      <el-form :model="createForm" label-width="100px">
        <el-form-item label="考试名称" required>
          <el-input v-model="createForm.title" placeholder="请输入考试名称" />
        </el-form-item>
        <el-form-item label="考试描述">
          <el-input v-model="createForm.description" type="textarea" placeholder="请输入考试描述" />
        </el-form-item>
        <el-form-item label="开始时间" required>
          <el-date-picker
            v-model="createForm.start_time"
            type="datetime"
            placeholder="选择开始时间"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="结束时间" required>
          <el-date-picker
            v-model="createForm.end_time"
            type="datetime"
            placeholder="选择结束时间"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="考试时长" required>
          <el-input-number v-model="createForm.duration" :min="5" :max="480" />
          <span style="margin-left: 8px">分钟</span>
        </el-form-item>
        <el-form-item label="所属课程">
          <el-select v-model="createForm.course_id" clearable filterable placeholder="不关联（仅成绩册需要）" style="width: 240px">
            <el-option v-for="cs in courses" :key="cs.id" :label="courseLabel(cs)" :value="cs.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showCreateModal = false">取消</el-button>
        <el-button type="primary" @click="createExam">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showSmartModal" title="智能组卷" width="800px">
      <el-form :model="smartForm" label-width="100px">
        <el-row :gutter="20">
          <el-col :span="12">
            <el-form-item label="选择专业">
              <el-select v-model="smartForm.major_id" placeholder="全部专业" clearable style="width: 100%"
                         @change="onSmartMajorChange">
                <template #header>
                  <div v-if="majorSelfAll.length" style="padding: 4px 12px; font-size: 12px; color: #909399; cursor: pointer;"
                       @click.stop="majorExpanded = !majorExpanded">
                    {{ majorExpanded ? '▾ 收起自由学习空间' : '▸ 展开自由学习空间（' + majorSelfAll.length + '）' }}
                  </div>
                </template>
                <el-option-group label="专业课程">
                  <el-option v-for="m in majorReal" :key="m.id" :label="m.name" :value="m.id" />
                </el-option-group>
                <el-option-group v-if="majorSelfShown.length" :label="SELF_LEARN_GROUP_LABEL(majorSelfAll.length)">
                  <el-option v-for="m in majorSelfShown" :key="m.id" :label="m.name" :value="m.id" />
                </el-option-group>
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="题目来源">
              <el-select v-model="smartForm.source_filter" placeholder="全部来源" style="width: 100%">
                <el-option label="全部来源" value="all" />
                <el-option label="手动输入" value="manual" />
                <el-option label="AI生成" value="ai" />
                <el-option label="历年真题" value="past_exam" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="20">
          <el-col :span="12">
            <el-form-item label="限定课程">
              <el-select v-model="smartForm.course_id" placeholder="不限（按专业抽题）" clearable filterable
                         style="width: 100%" @change="onSmartCourseChange">
                <el-option v-for="cs in smartCourses" :key="cs.id" :label="courseLabel(cs)" :value="cs.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="限定章节">
              <el-select v-model="smartForm.chapter_id" placeholder="不限（按课程抽题）" clearable
                         style="width: 100%">
                <el-option v-for="ch in smartChapters" :key="ch.id" :label="ch.name" :value="ch.id" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="题目总数">
          <el-input-number v-model="smartForm.total_questions" :min="1" :max="50" />
          <span style="margin-left: 8px">道</span>
          <span style="margin-left: 16px; color: #94a3b8; font-size: 13px">不设置题型数量时使用</span>
        </el-form-item>
        <el-divider content-position="left">按题型分配</el-divider>
        <el-row :gutter="16">
          <el-col :span="8">
            <el-form-item label="单选题">
              <el-input-number v-model="smartForm.type_single_choice" :min="0" :max="50" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="多选题">
              <el-input-number v-model="smartForm.type_multiple_choice" :min="0" :max="50" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="填空题">
              <el-input-number v-model="smartForm.type_fill_blank" :min="0" :max="50" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="16">
          <el-col :span="8">
            <el-form-item label="判断题">
              <el-input-number v-model="smartForm.type_true_false" :min="0" :max="50" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="问答题">
              <el-input-number v-model="smartForm.type_short_answer" :min="0" :max="50" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="编程题">
              <el-input-number v-model="smartForm.type_programming" :min="0" :max="50" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-row :gutter="16">
          <el-col :span="8">
            <el-form-item label="应用题">
              <el-input-number v-model="smartForm.type_application" :min="0" :max="50" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="计算题">
              <el-input-number v-model="smartForm.type_calculation" :min="0" :max="50" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="题型小计">
              <div style="padding-top: 2px; color: #6366f1; font-weight: 600">
                {{ (smartForm.type_single_choice || 0) + (smartForm.type_multiple_choice || 0) + (smartForm.type_fill_blank || 0) + (smartForm.type_true_false || 0) + (smartForm.type_short_answer || 0) + (smartForm.type_programming || 0) + (smartForm.type_application || 0) + (smartForm.type_calculation || 0) }} 道
              </div>
            </el-form-item>
          </el-col>
        </el-row>
        <el-divider content-position="left">难度分布（百分比）</el-divider>
        <el-row :gutter="16">
          <el-col :span="8">
            <el-form-item label="简单">
              <el-input-number v-model="smartForm.diff_easy" :min="0" :max="100" style="width: 100%" />
              <span style="margin-left: 8px">%</span>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="中等">
              <el-input-number v-model="smartForm.diff_medium" :min="0" :max="100" style="width: 100%" />
              <span style="margin-left: 8px">%</span>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="困难">
              <el-input-number v-model="smartForm.diff_hard" :min="0" :max="100" style="width: 100%" />
              <span style="margin-left: 8px">%</span>
            </el-form-item>
          </el-col>
        </el-row>
      </el-form>
      <template #footer>
        <el-button @click="showSmartModal = false">取消</el-button>
        <el-button type="primary" @click="doSmartComposition">智能组卷</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showQuestionsModal" title="管理题目" width="900px" :close-on-click-modal="false">
      <div class="questions-modal">
        <div class="questions-section">
          <div class="section-header">
            <h4>已添加题目</h4>
            <div class="header-info">
              <span class="count-badge">{{ examQuestions.length }} 道</span>
              <span class="score-badge">总分 {{ totalScore }} 分</span>
            </div>
          </div>
          
          <div v-if="examQuestions.length === 0" class="empty-tip">
            <div class="empty-icon-wrap">
              <el-icon :size="48" color="#94a3b8"><Document /></el-icon>
            </div>
            <p>暂无题目，点击下方"添加题目"按钮从题库中选择</p>
          </div>

          <div v-else class="question-list">
            <div v-for="(q, index) in examQuestions" :key="q.id" class="question-item">
              <div class="question-main">
                <span class="question-order">{{ index + 1 }}</span>
                <div class="question-content-wrap">
                  <p class="question-text">{{ q.content }}</p>
                  <div class="question-meta">
                    <span :class="['type-tag', q.type]">{{ typeLabels[q.type] || q.type }}</span>
                    <span :class="['diff-tag', q.difficulty]">{{ diffLabels[q.difficulty] || q.difficulty }}</span>
                    <span class="score-tag">{{ q.score }}分</span>
                  </div>
                </div>
              </div>
              <div class="question-actions">
                <el-button size="small" text @click="editQuestionScore(index)">编辑分数</el-button>
                <el-button size="small" text type="danger" @click="removeExamQuestion(q.id)">移除</el-button>
              </div>
            </div>
          </div>
        </div>

        <el-divider content-position="left">从题库添加题目</el-divider>

        <div class="add-section">
          <div class="add-header">
            <h4>题库题目</h4>
            <span class="available-count">可添加 {{ availableQuestions.length }} 道</span>
          </div>
          
          <div class="search-bar">
            <el-input
              v-model="questionSearchText"
              placeholder="搜索题目内容..."
              prefix-icon="Search"
              clearable
              @input="searchAvailableQuestions"
              style="width: 100%"
            />
          </div>

          <div class="question-table-wrap">
            <el-table
              :data="availableQuestions"
              :row-key="(row) => row.id"
              border
              :height="250"
              size="small"
              @selection-change="handleQuestionSelection"
            >
              <el-table-column type="selection" width="40" />
              <el-table-column prop="content" label="题目" min-width="200" show-overflow-tooltip>
                <template #default="{ row }">
                  <span>{{ row.content.substring(0, 60) }}{{ row.content.length > 60 ? '...' : '' }}</span>
                </template>
              </el-table-column>
              <el-table-column prop="type" label="题型" width="100">
                <template #default="{ row }">
                  <span :class="['type-tag', row.type]">{{ typeLabels[row.type] || row.type }}</span>
                </template>
              </el-table-column>
              <el-table-column prop="difficulty" label="难度" width="80">
                <template #default="{ row }">
                  <span :class="['diff-tag', row.difficulty]">{{ diffLabels[row.difficulty] || row.difficulty }}</span>
                </template>
              </el-table-column>
              <el-table-column prop="score" label="默认分数" width="80" />
            </el-table>
          </div>

          <div class="add-footer">
            <span class="selected-info">已选择 {{ addQuestionsForm.question_ids.length }} 道题目</span>
            <el-button type="primary" @click="addExamQuestions" :disabled="addQuestionsForm.question_ids.length === 0">
              <el-icon><Plus /></el-icon>
              添加选中的题目
            </el-button>
          </div>
        </div>
      </div>
      <template #footer>
        <el-button @click="showQuestionsModal = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showStudentsModal" title="邀请学生" width="900px" :close-on-click-modal="false">
      <div class="students-modal">
        <div class="students-section">
          <div class="section-header">
            <h4>已邀请学生</h4>
            <div class="header-info">
              <span class="count-badge">{{ examStudents.length }} 人</span>
              <span class="submit-count">已提交 {{ submittedCount }} 人</span>
            </div>
          </div>
          
          <div v-if="examStudents.length === 0" class="empty-tip">
            <div class="empty-icon-wrap">
              <el-icon :size="48" color="#94a3b8"><User /></el-icon>
            </div>
            <p>暂无邀请的学生，点击下方"邀请学生"按钮添加</p>
          </div>

          <div v-else class="student-list">
            <div v-for="s in examStudents" :key="s.id" class="student-item">
              <div class="student-main">
                <div class="student-avatar">
                  {{ s.username.charAt(0).toUpperCase() }}
                </div>
                <div class="student-info">
                  <span class="student-name">{{ s.username }}</span>
                  <span class="student-email">{{ s.email }}</span>
                </div>
              </div>
              <div class="student-status">
                <span :class="['submit-status', s.has_submitted ? 'submitted' : 'pending']">
                  {{ s.has_submitted ? '已提交' : '未提交' }}
                </span>
                <span v-if="s.score !== null" class="score-display">{{ s.score }}分</span>
              </div>
              <el-button size="small" text type="danger" @click="removeStudent(s.id)">移除</el-button>
            </div>
          </div>
        </div>

        <el-divider content-position="left">邀请学生</el-divider>

        <div class="invite-section">
          <div class="add-header">
            <h4>可选学生</h4>
            <span class="available-count">可邀请 {{ allStudents.length }} 人</span>
          </div>
          
          <div class="search-bar">
            <!-- v7.7 按课程筛选（隐式"班级"：该课程的历史考生群） -->
            <el-select
              v-model="studentCourseFilter"
              placeholder="按课程筛选（显示该课程历史考生）"
              clearable
              filterable
              @change="loadAllStudents"
              style="width: 100%; margin-bottom: 10px"
            >
              <el-option v-for="c in courses" :key="c.id" :label="courseLabel(c)" :value="c.id" />
            </el-select>
            <el-input
              v-model="studentSearchText"
              placeholder="搜索用户名或邮箱（与课程筛选可叠加）..."
              prefix-icon="Search"
              clearable
              @input="searchStudents"
              style="width: 100%"
            />
          </div>

          <div class="student-table-wrap">
            <el-table
              :data="filteredStudents"
              :row-key="(row) => row.id"
              border
              :height="250"
              size="small"
              @selection-change="handleStudentSelection"
            >
              <el-table-column type="selection" width="40" />
              <el-table-column prop="username" label="用户名" min-width="120" />
              <el-table-column prop="email" label="邮箱" min-width="200" show-overflow-tooltip />
            </el-table>
          </div>

          <div class="add-footer">
            <span class="selected-info">已选择 {{ selectedStudents.length }} 名学生</span>
            <el-button type="primary" @click="inviteStudents" :disabled="selectedStudents.length === 0">
              <el-icon><Plus /></el-icon>
              邀请选中的学生
            </el-button>
          </div>
        </div>
      </div>
      <template #footer>
        <el-button @click="showStudentsModal = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showInspectModal" title="AI 试卷质检" width="720px">
      <div v-loading="inspecting" style="min-height: 120px">
        <template v-if="inspectResult">
          <div class="inspect-summary">
            <el-tag :type="inspectResult.overall_score >= 85 ? 'success' : inspectResult.overall_score >= 60 ? 'warning' : 'danger'" size="large">
              质检得分 {{ inspectResult.overall_score ?? '—' }}
            </el-tag>
            <p class="inspect-text">{{ inspectResult.summary }}</p>
          </div>
          <el-divider content-position="left">发现的问题（{{ (inspectResult.issues || []).length }}）</el-divider>
          <div v-for="(iss, i) in (inspectResult.issues || [])" :key="i" class="issue-item">
            <el-tag :type="severityTagType[iss.severity] || 'info'" size="small">{{ severityLabels[iss.severity] || iss.severity }}</el-tag>
            <div class="issue-body">
              <p class="issue-problem">第 {{ iss.question_id }} 题：{{ iss.problem }}</p>
              <p class="issue-suggest">建议：{{ iss.suggestion }}</p>
            </div>
          </div>
          <el-empty v-if="!(inspectResult.issues || []).length" description="未发现问题，试卷质量良好" :image-size="60" />
        </template>
      </div>
      <template #footer>
        <el-button @click="showInspectModal = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import PlanContextBar from '../components/PlanContextBar.vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { openMenu } from '../utils/contextMenu'
import { Plus, Search, MoreFilled, Calendar, Clock, Document, Star, Bell, User, Delete } from '@element-plus/icons-vue'
import request from '../utils/request'
import { useCatalogGroups, isSelfLearnItem, SELF_LEARN_GROUP_LABEL } from '../utils/catalog'

const router = useRouter()

const exams = ref([])
const majors = ref([])
const statusFilter = ref('')
const searchText = ref('')
const showCreateModal = ref(false)
const showSmartModal = ref(false)
const showQuestionsModal = ref(false)
const showStudentsModal = ref(false)
const currentExamId = ref(null)
const currentExam = ref(null)   // v7.7 存当前考试完整对象（拿 course_id）
const examQuestions = ref([])
const examStudents = ref([])
const allStudents = ref([])
const selectedStudents = ref([])
const studentCourseFilter = ref(null)  // v7.7 邀请弹窗课程筛选
const addQuestionsForm = ref({ question_ids: [] })
const availableQuestions = ref([])
const allAvailableQuestions = ref([])
const questionSearchText = ref('')
const editingScoreIndex = ref(-1)
const editingScore = ref(10)
const studentSearchText = ref('')

const createForm = ref({
  title: '',
  description: '',
  start_time: null,
  end_time: null,
  duration: 60,
  course_id: null
})
const courses = ref([])
const courseLabel = (c) => (isSelfLearnItem(c) ? `${c.name}（自由学习）` : c.name)

const smartForm = ref({
  major_id: '',
  course_id: '',
  chapter_id: '',
  source_filter: 'all',
  total_questions: 10,
  type_single_choice: '',
  type_multiple_choice: '',
  type_fill_blank: '',
  type_true_false: '',
  type_short_answer: '',
  type_programming: '',
  type_application: '',
  type_calculation: '',
  diff_easy: 30,
  diff_medium: 50,
  diff_hard: 20
})

// v7.47 主数据跨模块互通：专业/课程列表已含自我学习容器的项（origin=self_learn），
// 真实专业在上、容器专业默认收起可展开（下拉头部切换）。
const { realItems: majorReal, selfLearnItems: majorSelfAll,
        shownSelfItems: majorSelfShown, showSelfLearn: majorExpanded } =
  useCatalogGroups(majors, { keepId: () => smartForm.value.major_id })

// v7.47 主数据互通：组卷范围按「专业→课程→章节」逐级收窄，后端会校验三级归属，
// 所以换专业时必须清掉下级选择，否则会把不一致组合发过去。
const smartChapters = ref([])
const smartCourses = computed(() => {
  if (!smartForm.value.major_id) return courses.value
  return courses.value.filter(c => c.major_id === smartForm.value.major_id)
})
const onSmartMajorChange = () => {
  smartForm.value.course_id = ''
  smartForm.value.chapter_id = ''
  smartChapters.value = []
}
const onSmartCourseChange = async (id) => {
  smartForm.value.chapter_id = ''
  if (!id) { smartChapters.value = []; return }
  try {
    const res = await request.get('/api/chapters', { params: { course_id: id } })
    smartChapters.value = Array.isArray(res.data) ? res.data : []
  } catch (e) { smartChapters.value = [] }
}

const statusLabels = {
  draft: '草稿',
  published: '进行中',
  ended: '已结束'
}

// v4.6.1 枚举收敛：题型/难度单一来源 frontend/src/utils/enums.js
import { QUESTION_TYPE_LABELS, DIFFICULTY_LABELS } from '../utils/enums'

const typeLabels = QUESTION_TYPE_LABELS

const diffLabels = DIFFICULTY_LABELS

const totalScore = computed(() => {
  return examQuestions.value.reduce((sum, q) => sum + (q.score || 0), 0)
})

const submittedCount = computed(() => examStudents.value.filter(s => s.has_submitted).length)

const filteredStudents = computed(() => {
  const keyword = studentSearchText.value
  if (!keyword) {
    return allStudents.value
  }
  return allStudents.value.filter(s =>
    s.username.includes(keyword) || s.email.includes(keyword)
  )
})

const draftCount = computed(() => exams.value.filter(e => e.status === 'draft').length)
const publishedCount = computed(() => exams.value.filter(e => e.status === 'published').length)
const endedCount = computed(() => exams.value.filter(e => e.status === 'ended').length)

const filteredExams = computed(() => {
  let result = exams.value
  if (statusFilter.value) {
    result = result.filter(e => e.status === statusFilter.value)
  }
  if (searchText.value) {
    result = result.filter(e => e.title.includes(searchText.value))
  }
  return result
})

onMounted(async () => {
  await loadExams()
  await loadMajors()
  try {
    const res = await request.get('/api/courses')
    courses.value = Array.isArray(res.data) ? res.data : []
  } catch (e) { /* 课程列表加载失败不阻断 */ }
})

const loadExams = async () => {
  try {
    const res = await request.get('/api/exams')
    exams.value = res.data
  } catch (e) {
    console.error('加载考试失败', e)
  }
}

const loadMajors = async () => {
  try {
    const res = await request.get('/api/majors')
    majors.value = res.data
  } catch (e) {
    console.error('加载专业失败', e)
  }
}

const createExam = async () => {
  if (!createForm.value.title) {
    ElMessage.warning('请输入考试名称')
    return
  }
  if (!createForm.value.start_time || !createForm.value.end_time) {
    ElMessage.warning('请选择时间')
    return
  }

  try {
    await request.post('/api/exams', {
      title: createForm.value.title,
      description: createForm.value.description,
      start_time: createForm.value.start_time.toISOString(),
      end_time: createForm.value.end_time.toISOString(),
      duration: createForm.value.duration,
      course_id: createForm.value.course_id ?? null
    })
    ElMessage.success('创建成功')
    showCreateModal.value = false
    resetForm()
    await loadExams()
  } catch (e) {
    ElMessage.error(e.response?.data?.message || '创建失败')
  }
}

const resetForm = () => {
  createForm.value = {
    title: '',
    description: '',
    start_time: '',
    end_time: '',
    duration: 60,
    course_id: null
  }
}

const publishExam = async (id) => {
  try {
    await request.post(`/api/exams/${id}/publish`)
    ElMessage.success('发布成功')
    await loadExams()
  } catch (e) {
    ElMessage.error(e.response?.data?.message || '发布失败')
  }
}

const endExam = async (id) => {
  await ElMessageBox.confirm('确定要结束这场考试吗？', '提示', { type: 'warning' })
  try {
    await request.post(`/api/exams/${id}/end`)
    ElMessage.success('结束成功')
    await loadExams()
  } catch (e) {
    ElMessage.error(e.response?.data?.message || '结束失败')
  }
}

const deleteExam = async (id, title) => {
  await ElMessageBox.confirm(
    `确定要删除考试「${title}」吗？此操作不可恢复，相关成绩数据也将被删除！`,
    '删除确认',
    { type: 'warning' }
  )
  try {
    await request.delete(`/api/exams/${id}`)
    ElMessage.success('删除成功')
    await loadExams()
  } catch (e) {
    ElMessage.error(e.response?.data?.message || '删除失败')
  }
}

const viewResults = (id) => {
  router.push(`/results/exam/${id}`)
}

// v4.3 成绩发布/撤回
const togglePublishResults = async (exam) => {
  const target = exam.results_published === false
  try {
    await ElMessageBox.confirm(
      target ? `确认发布「${exam.title}」的全部成绩？学生将可见分数并收到通知` :
               `确认撤回「${exam.title}」的成绩？学生将暂时无法查看分数`,
      '成绩发布', { type: 'warning' }
    )
  } catch (e) { return }
  try {
    const res = await request.post(`/api/exams/${exam.id}/publish_results`, { published: target })
    ElMessage.success(res.data.message || '操作成功')
    await loadExams()
  } catch (e) {
    console.error(e)
  }
}

// v4.3 成绩导出 Excel
const exportResults = async (exam) => {
  try {
    const res = await request.get(`/api/exams/${exam.id}/results/export`, { responseType: 'blob' })
    const url = URL.createObjectURL(new Blob([res.data]))
    const a = document.createElement('a')
    a.href = url
    a.download = `exam_${exam.id}_results.xlsx`
    a.click()
    URL.revokeObjectURL(url)
    ElMessage.success('导出成功')
  } catch (e) {
    console.error('导出失败', e)
  }
}

// v4.3 AI 试卷质检
const inspectResult = ref(null)
const showInspectModal = ref(false)
const inspecting = ref(false)
const aiInspectExam = async (exam) => {
  inspecting.value = true
  showInspectModal.value = true
  inspectResult.value = null
  try {
    const res = await request.post(`/api/exams/${exam.id}/ai_inspect`)
    inspectResult.value = res.data.inspection
  } catch (e) {
    showInspectModal.value = false
  } finally {
    inspecting.value = false
  }
}

const severityLabels = { high: '严重', medium: '中等', low: '提示' }
const severityTagType = { high: 'danger', medium: 'warning', low: 'info' }

// v7.61 考试卡片右键菜单：动作全部转发既有 handleDropdownAction / 页内函数，零新逻辑
const examMenu = (e, exam) => {
  const items = [
    { label: '智能组卷', icon: 'MagicStick', onClick: () => handleDropdownAction('smart', exam) },
    { label: '管理题目', icon: 'Tickets', onClick: () => handleDropdownAction('questions', exam) },
    { label: '编辑', icon: 'EditPen', onClick: () => handleDropdownAction('edit', exam) },
  ]
  if (exam.status === 'draft' || exam.status === 'ended') {
    items.push({ label: exam.status === 'ended' ? '重新发布' : '发布考试', icon: 'Star', divided: true,
      onClick: () => publishExam(exam.id) })
  }
  if (exam.status === 'published') {
    items.push({ label: '结束考试', icon: 'Bell', divided: true, onClick: () => endExam(exam.id) })
    items.push({ label: '实时监考', icon: 'VideoCamera', onClick: () => handleDropdownAction('monitor', exam) })
  }
  if (exam.status === 'ended') {
    items.push({ label: '查看成绩', icon: 'User', divided: true, onClick: () => viewResults(exam.id) })
  }
  items.push({ label: '导出成绩', icon: 'Download', onClick: () => handleDropdownAction('export', exam) })
  items.push({ label: '删除考试', icon: 'Delete', danger: true, divided: true, onClick: () => handleDropdownAction('delete', exam) })
  openMenu(e, items)
}

const handleDropdownAction = async (action, exam) => {
  switch (action) {
    case 'edit':
      router.push(`/exams/${exam.id}/edit`)
      break
    case 'monitor':
      router.push(`/exams/${exam.id}/monitor`)
      break
    case 'discuss':
      // v5.29 社区轻联动:跳社区论坛按该考试过滤的讨论列表
      router.push({ path: '/community', query: { linked_type: 'exam', linked_id: exam.id } })
      break
    case 'analysis':
      router.push(`/exams/${exam.id}/item-analysis`)
      break
    case 'plagiarism':
      router.push(`/exams/${exam.id}/plagiarism`)
      break
    case 'inspect':
      aiInspectExam(exam)
      break
    case 'export':
      exportResults(exam)
      break
    case 'publishResults':
      togglePublishResults(exam)
      break
    case 'smart':
      currentExamId.value = exam.id
      showSmartModal.value = true
      break
    case 'questions':
      currentExamId.value = exam.id
      loadExamQuestions()
      loadAvailableQuestions()
      showQuestionsModal.value = true
      break
    case 'students':
      currentExamId.value = exam.id
      currentExam.value = exam    // v7.7 存完整对象拿 course_id
      // v7.7 如果考试本身关联了课程，默认按该课程筛选
      studentCourseFilter.value = exam.course_id || null
      loadExamStudents()
      loadAllStudents()
      showStudentsModal.value = true
      break
    case 'delete':
      deleteExam(exam.id, exam.title)
      break
  }
}

const loadExamQuestions = async () => {
  try {
    const res = await request.get(`/api/exams/${currentExamId.value}/questions`)
    examQuestions.value = res.data
  } catch (e) {
    console.error('加载题目失败', e)
  }
}

const loadAvailableQuestions = async () => {
  try {
    const res = await request.get('/api/questions')
    const existingIds = examQuestions.value.map(q => q.id)
    allAvailableQuestions.value = res.data.filter(q => !existingIds.includes(q.id)).map(q => ({
      ...q,
      label: `${q.content.substring(0, 40)}${q.content.length > 40 ? '...' : ''}`
    }))
    availableQuestions.value = allAvailableQuestions.value
  } catch (e) {
    console.error('加载题库失败', e)
  }
}

const searchAvailableQuestions = () => {
  const keyword = questionSearchText.value
  if (!keyword) {
    availableQuestions.value = allAvailableQuestions.value
  } else {
    availableQuestions.value = allAvailableQuestions.value.filter(q =>
      q.content.includes(keyword)
    )
  }
}

const handleQuestionSelection = (selectedItems) => {
  addQuestionsForm.value.question_ids = selectedItems.map(item => item.id)
}

const editQuestionScore = (index) => {
  editingScoreIndex.value = index
  editingScore.value = examQuestions.value[index].score || 10
  ElMessageBox.prompt('请输入题目分数', '编辑分数', {
    inputValue: editingScore.value.toString(),
    inputPattern: /^[1-9]\d*$/,
    inputErrorMessage: '请输入有效的正整数',
    confirmButtonText: '确定',
    cancelButtonText: '取消'
  }).then(({ value }) => {
    examQuestions.value[index].score = parseInt(value)
    ElMessage.success('分数已更新')
  }).catch(() => {})
}

const addExamQuestions = async () => {
  if (addQuestionsForm.value.question_ids.length === 0) {
    ElMessage.warning('请选择题目')
    return
  }
  try {
    await request.post(`/api/exams/${currentExamId.value}/add_questions`, {
      question_ids: addQuestionsForm.value.question_ids
    })
    ElMessage.success('添加成功')
    addQuestionsForm.value.question_ids = []
    await loadExamQuestions()
    await loadAvailableQuestions()
  } catch (e) {
    ElMessage.error(e.response?.data?.message || '添加失败')
  }
}

const removeExamQuestion = async (questionId) => {
  await ElMessageBox.confirm('确定要移除这道题目吗？', '提示', { type: 'warning' })
  try {
    await request.post(`/api/exams/${currentExamId.value}/remove_question/${questionId}`)
    ElMessage.success('移除成功')
    await loadExamQuestions()
    await loadAvailableQuestions()
  } catch (e) {
    ElMessage.error(e.response?.data?.message || '移除失败')
  }
}

const loadExamStudents = async () => {
  try {
    const res = await request.get(`/api/exams/${currentExamId.value}/students`)
    examStudents.value = res.data
  } catch (e) {
    console.error('加载学生列表失败', e)
  }
}

const loadAllStudents = async () => {
  try {
    const params = {}
    if (studentCourseFilter.value) params.course_id = studentCourseFilter.value
    if (studentSearchText.value.trim()) params.search = studentSearchText.value.trim()
    const res = await request.get('/api/students', { params })
    const existingIds = examStudents.value.map(s => s.id)
    allStudents.value = res.data.filter(s => !existingIds.includes(s.id))
    selectedStudents.value = []
  } catch (e) {
    console.error('加载所有学生失败', e)
  }
}

const inviteStudents = async () => {
  if (selectedStudents.value.length === 0) {
    ElMessage.warning('请选择学生')
    return
  }
  try {
    await request.post(`/api/exams/${currentExamId.value}/invite`, {
      student_ids: selectedStudents.value
    })
    ElMessage.success('邀请成功')
    selectedStudents.value = []
    await loadExamStudents()
    await loadAllStudents()
  } catch (e) {
    ElMessage.error(e.response?.data?.message || '邀请失败')
  }
}

const searchStudents = () => {
  // v7.7 空函数改为真正触发后端加载（带 search 参数）
  loadAllStudents()
}

const handleStudentSelection = (selectedItems) => {
  selectedStudents.value = selectedItems.map(item => item.id)
}

const removeStudent = async (studentId) => {
  await ElMessageBox.confirm('确定要移除该学生吗？', '提示', { type: 'warning' })
  try {
    await request.post(`/api/exams/${currentExamId.value}/remove_student/${studentId}`)
    ElMessage.success('移除成功')
    await loadExamStudents()
    await loadAllStudents()
  } catch (e) {
    ElMessage.error(e.response?.data?.message || '移除失败')
  }
}

const formatDate = (dateStr) => {
  if (!dateStr) return ''
  const date = new Date(dateStr)
  return date.toLocaleString('zh-CN')
}

const doSmartComposition = async () => {
  if (!currentExamId.value) {
    ElMessage.warning('请选择考试')
    return
  }

  try {
    const res = await request.post(`/api/exams/${currentExamId.value}/smart_composition`, smartForm.value)
    ElMessage.success(res.data.message)
    showSmartModal.value = false
    await loadExams()
  } catch (e) {
    ElMessage.error(e.response?.data?.message || '组卷失败')
  }
}
</script>

<style scoped>
.page-wrapper {
  max-width: 1400px;
  margin: 0 auto;
}

.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 32px;
  padding-bottom: 20px;
  border-bottom: 1px solid var(--border-color);
}

.header-title h2 {
  font-size: 28px;
  font-weight: 700;
  color: var(--text-primary);
  margin: 0;
}

.header-title p {
  color: var(--text-muted);
  margin: 6px 0 0;
  font-size: 15px;
}

.header-actions {
  display: flex;
  gap: 12px;
}

.header-actions .el-button--primary {
  border-radius: 12px;
  padding: 0 28px;
  height: 44px;
  background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
  border: none;
  font-weight: 600;
  box-shadow: 0 4px 15px rgba(102, 126, 234, 0.35);
  transition: all 0.3s ease;
}

.header-actions .el-button--primary:hover {
  transform: translateY(-2px);
  box-shadow: 0 8px 25px rgba(102, 126, 234, 0.45);
}

.stats-row {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 20px;
  margin-bottom: 32px;
}

.stat-card {
  background: var(--bg-card);
  border-radius: 20px;
  padding: 28px;
  display: flex;
  align-items: center;
  gap: 20px;
  border: 1px solid var(--border-color);
  transition: all 0.4s cubic-bezier(0.4, 0, 0.2, 1);
  position: relative;
  overflow: hidden;
}

.stat-card::before {
  content: '';
  position: absolute;
  top: -50%;
  right: -50%;
  width: 100%;
  height: 100%;
  background: radial-gradient(circle, rgba(99, 102, 241, 0.05) 0%, transparent 70%);
  opacity: 0;
  transition: opacity 0.4s ease;
}

.stat-card:hover {
  transform: translateY(-6px) scale(1.02);
  box-shadow: 0 20px 40px rgba(0, 0, 0, 0.1);
  border-color: rgba(99, 102, 241, 0.15);
}

.stat-card:hover::before {
  opacity: 1;
}

.stat-icon {
  width: 64px;
  height: 64px;
  border-radius: 20px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  position: relative;
  z-index: 1;
  transition: transform 0.3s ease;
}

.stat-card:hover .stat-icon {
  transform: scale(1.1);
}

.stat-info {
  flex: 1;
  position: relative;
  z-index: 1;
}

.stat-value {
  font-size: 36px;
  font-weight: 700;
  color: var(--text-primary);
  line-height: 1;
  position: relative;
}

.stat-value::after {
  content: '';
  position: absolute;
  bottom: -4px;
  left: 0;
  width: 30px;
  height: 3px;
  background: var(--gradient-primary);
  border-radius: 2px;
  opacity: 0;
  transition: opacity 0.3s ease;
}

.stat-card:hover .stat-value::after {
  opacity: 1;
}

.stat-label {
  font-size: 14px;
  color: var(--text-muted);
  margin-top: 8px;
  font-weight: 500;
}

.filter-bar {
  display: flex;
  gap: 16px;
  margin-bottom: 28px;
  padding: 16px 20px;
  background: var(--bg-card);
  border-radius: 12px;
  border: 1px solid var(--border-color);
}

.filter-bar .el-select {
  width: 180px;
}

.filter-bar .el-input {
  flex: 1;
  max-width: 320px;
}

.filter-bar :deep(.el-input__wrapper),
.filter-bar :deep(.el-select .el-input__wrapper) {
  border-radius: 10px;
  background: var(--bg-tertiary);
  border-color: transparent;
}

.filter-bar :deep(.el-input__wrapper):focus-within,
.filter-bar :deep(.el-select .el-input__wrapper):focus-within {
  border-color: #6366f1;
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1);
}

.exam-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
  gap: 24px;
}

.exam-card {
  background: var(--bg-card);
  border-radius: 24px;
  padding: 32px;
  border: 1px solid var(--border-color);
  transition: all 0.4s cubic-bezier(0.4, 0, 0.2, 1);
  position: relative;
  overflow: hidden;
}

.exam-card::before {
  content: '';
  position: absolute;
  top: 0;
  left: 0;
  width: 6px;
  height: 100%;
  transition: width 0.3s ease;
}

.exam-card::after {
  content: '';
  position: absolute;
  top: -60px;
  right: -60px;
  width: 120px;
  height: 120px;
  border-radius: 50%;
  opacity: 0;
  transition: opacity 0.4s ease;
}

.exam-card.draft::before { background: linear-gradient(180deg, #f59e0b 0%, #d97706 100%); }
.exam-card.published::before { background: linear-gradient(180deg, #10b981 0%, #059669 100%); }
.exam-card.ended::before { background: linear-gradient(180deg, #8b5cf6 0%, #7c3aed 100%); }

.exam-card.draft::after { background: radial-gradient(circle, rgba(245, 158, 11, 0.15) 0%, transparent 70%); }
.exam-card.published::after { background: radial-gradient(circle, rgba(16, 185, 129, 0.15) 0%, transparent 70%); }
.exam-card.ended::after { background: radial-gradient(circle, rgba(139, 92, 246, 0.15) 0%, transparent 70%); }

.exam-card:hover {
  transform: translateY(-8px) scale(1.01);
  box-shadow: 0 24px 50px rgba(0, 0, 0, 0.12);
  border-color: rgba(99, 102, 241, 0.15);
}

.exam-card:hover::after {
  opacity: 1;
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
}

.unpublished-tag {
  padding: 3px 10px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
  background: rgba(239, 68, 68, 0.1);
  color: #ef4444;
}

.inspect-summary {
  display: flex;
  align-items: center;
  gap: 16px;
}

.inspect-text {
  flex: 1;
  color: var(--text-secondary);
  font-size: 14px;
  margin: 0;
}

.issue-item {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  padding: 12px;
  background: var(--bg-tertiary);
  border-radius: 10px;
  margin-bottom: 10px;
}

.issue-body {
  flex: 1;
}

.issue-problem {
  margin: 0 0 4px;
  font-size: 14px;
  color: var(--text-primary);
}

.issue-suggest {
  margin: 0;
  font-size: 13px;
  color: var(--text-muted);
}

.badge-status {
  padding: 6px 16px;
  border-radius: 20px;
  font-size: 12px;
  font-weight: 600;
  position: relative;
  overflow: hidden;
}

.badge-status::before {
  content: '';
  position: absolute;
  inset: 0;
  background: linear-gradient(180deg, rgba(255,255,255,0.3) 0%, transparent 50%);
}

.badge-status.draft { 
  background: linear-gradient(135deg, #fef3c7 0%, #fde68a 100%); 
  color: #d97706;
  box-shadow: 0 2px 8px rgba(245, 158, 11, 0.2);
}
.badge-status.published { 
  background: linear-gradient(135deg, #dcfce7 0%, #bbf7d0 100%); 
  color: #059669;
  box-shadow: 0 2px 8px rgba(16, 185, 129, 0.2);
}
.badge-status.ended { 
  background: linear-gradient(135deg, #ede9fe 0%, #ddd6fe 100%); 
  color: #7c3aed;
  box-shadow: 0 2px 8px rgba(139, 92, 246, 0.2);
}

.exam-title {
  font-size: 20px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0 0 10px;
}

.exam-desc {
  font-size: 14px;
  color: var(--text-muted);
  margin: 0 0 20px;
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.exam-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin-bottom: 20px;
}

.meta-item {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--text-light);
  padding: 8px 12px;
  background: var(--bg-tertiary);
  border-radius: 10px;
}

.card-footer {
  border-top: 1px solid var(--border-color);
  padding-top: 20px;
}

.card-footer .el-button {
  border-radius: 10px;
  padding: 10px 24px;
  font-weight: 500;
  transition: all 0.3s ease;
}

.card-footer .el-button:hover {
  transform: translateY(-2px);
}

.empty-state {
  text-align: center;
  padding: 80px 20px;
  background: var(--bg-card);
  border-radius: 20px;
  border: 1px dashed var(--border-color);
}

.empty-icon {
  margin-bottom: 20px;
}

.empty-state h3 {
  font-size: 20px;
  color: var(--text-primary);
  margin: 0 0 10px;
}

.empty-state p {
  color: var(--text-muted);
  margin: 0;
  font-size: 15px;
}

.dark .page-wrapper {
  background: var(--bg-secondary);
}

.dark .page-header {
  border-bottom-color: var(--glass-border);
}

.dark .header-title h2 {
  color: var(--text-primary);
}

.dark .header-title p {
  color: var(--text-light);
}

.dark .stat-card {
  background: var(--bg-card);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  border: 1px solid var(--glass-border);
  box-shadow: var(--shadow-card);
  position: relative;
  overflow: hidden;
}

.dark .stat-card::before {
  content: '';
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 1px;
  background: linear-gradient(90deg, transparent, rgba(99, 102, 241, 0.4), transparent);
}

.dark .stat-card:hover {
  border-color: var(--border-glow);
  box-shadow: var(--shadow-glow), var(--shadow-card);
  transform: translateY(-4px);
}

.dark .stat-value {
  color: var(--text-primary);
}

.dark .stat-label {
  color: var(--text-light);
}

.dark .stat-icon {
  background: rgba(99, 102, 241, 0.15);
}

.dark .filter-bar {
  background: var(--bg-card);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  border: 1px solid var(--glass-border);
  box-shadow: var(--shadow-card);
}

.dark .filter-bar :deep(.el-input__wrapper),
.dark .filter-bar :deep(.el-select .el-input__wrapper) {
  background: var(--bg-input);
  border: 1px solid var(--border-color);
}

.dark .filter-bar :deep(.el-input__inner),
.dark .filter-bar :deep(.el-select .el-input__inner) {
  color: var(--text-primary);
}

.dark .filter-bar :deep(.el-input__placeholder),
.dark .filter-bar :deep(.el-select__placeholder) {
  color: var(--text-disabled);
}

.dark .filter-bar :deep(.el-select-dropdown) {
  background: var(--bg-tertiary);
  border-color: var(--border-color);
}

.dark .filter-bar :deep(.el-option) {
  color: var(--text-secondary);
}

.dark .filter-bar :deep(.el-option:hover) {
  background: var(--bg-hover);
}

.dark .exam-card {
  background: var(--bg-card);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  border: 1px solid var(--glass-border);
  box-shadow: var(--shadow-card);
  position: relative;
  overflow: hidden;
}

.dark .exam-card::before {
  content: '';
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 1px;
  background: linear-gradient(90deg, transparent, rgba(99, 102, 241, 0.2), transparent);
}

.dark .exam-card:hover {
  border-color: var(--border-glow);
  box-shadow: var(--shadow-glow), var(--shadow-card);
  transform: translateY(-4px);
}

.dark .exam-title {
  color: var(--text-primary);
}

.dark .exam-desc {
  color: var(--text-secondary);
}

.dark .meta-item {
  color: var(--text-secondary);
  background: rgba(255,255,255,0.06);
  border: 1px solid var(--glass-border);
}

.dark .card-footer {
  border-top: 1px solid var(--glass-border);
  background: rgba(255,255,255,0.03);
}

.dark .badge-status.draft { 
  background: rgba(245, 158, 11, 0.15); 
  color: #fbbf24;
  border: 1px solid rgba(245, 158, 11, 0.25);
}

.dark .badge-status.published { 
  background: rgba(16, 185, 129, 0.15); 
  color: #34d399;
  border: 1px solid rgba(16, 185, 129, 0.25);
}

.dark .badge-status.ended { 
  background: rgba(139, 92, 246, 0.15); 
  color: #a78bfa;
  border: 1px solid rgba(139, 92, 246, 0.25);
}

.dark .badge-status::before {
  background: linear-gradient(180deg, rgba(255,255,255,0.15) 0%, transparent 50%);
}

.dark .empty-state {
  background: var(--bg-card);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  border: 1px dashed var(--glass-border);
}

.dark .empty-state h3 {
  color: var(--text-primary);
}

.dark .empty-state p {
  color: var(--text-light);
}

.dark .empty-icon {
  color: var(--border-color);
}

.dark .el-dialog {
  background: var(--bg-card);
  backdrop-filter: blur(24px);
  -webkit-backdrop-filter: blur(24px);
  border: 1px solid var(--glass-border);
  box-shadow: var(--shadow-xl);
}

.dark .el-dialog__header {
  border-bottom: 1px solid var(--glass-border);
  background: rgba(0, 0, 0, 0.1);
}

.dark .el-dialog__title {
  color: var(--text-primary);
}

.dark .el-form-item__label {
  color: var(--text-light);
}

.dark .el-input__wrapper {
  background: var(--bg-input);
  border: 1px solid var(--border-color);
}

.dark .el-input__inner {
  color: var(--text-primary);
}

.dark .el-textarea__inner {
  background: var(--bg-input);
  border: 1px solid var(--border-color);
  color: var(--text-primary);
}

.dark .el-date-picker {
  background: var(--bg-card);
}

.dark .el-input-number {
  background: var(--bg-input);
}

.dark .el-input-number__decrease,
.dark .el-input-number__increase {
  background: var(--bg-tertiary);
  border-color: var(--border-color);
  color: var(--text-secondary);
}

.dark .el-dropdown-menu {
  background: var(--bg-tertiary);
  border-color: var(--border-color);
}

.dark .el-dropdown-menu__item {
  color: var(--text-secondary);
}

.dark .el-dropdown-menu__item:hover {
  background: var(--bg-hover);
}

.dark .el-select .el-input__wrapper {
  background: var(--bg-input) !important;
  border-color: var(--border-color) !important;
}

.dark .el-select .el-input__inner {
  color: var(--text-primary) !important;
}

.dark .el-select .el-input__placeholder {
  color: var(--text-disabled) !important;
}

.dark .el-select-dropdown {
  background: var(--bg-tertiary) !important;
  border-color: var(--border-color) !important;
}

.dark .el-select-dropdown__item {
  color: var(--text-secondary) !important;
}

.dark .el-select-dropdown__item:hover {
  background: var(--bg-hover) !important;
}

.dark .el-select-dropdown__item.selected {
  background: rgba(99, 102, 241, 0.2) !important;
  color: #818cf8 !important;
}

.dark .el-dialog__body {
  background: var(--bg-card);
}

.dark .el-dialog__footer {
  background: rgba(0, 0, 0, 0.1);
  border-top: 1px solid var(--glass-border);
}

.dark .el-button {
  background: var(--bg-tertiary) !important;
  border-color: var(--border-color) !important;
  color: var(--text-secondary) !important;
}

.dark .el-button:hover {
  background: var(--bg-hover) !important;
}

.dark .el-button--primary {
  background: var(--gradient-primary) !important;
  border-color: transparent !important;
}

.questions-modal,
.students-modal {
  max-height: 650px;
  overflow-y: auto;
}

.section-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
}

.section-header h4 {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0;
}

.header-info {
  display: flex;
  gap: 12px;
}

.count-badge {
  padding: 4px 12px;
  background: rgba(99, 102, 241, 0.1);
  color: #6366f1;
  border-radius: 12px;
  font-size: 13px;
  font-weight: 600;
}

.score-badge {
  padding: 4px 12px;
  background: rgba(16, 185, 129, 0.1);
  color: #10b981;
  border-radius: 12px;
  font-size: 13px;
  font-weight: 600;
}

.empty-tip {
  padding: 40px 24px;
  text-align: center;
  background: var(--bg-tertiary);
  border-radius: 12px;
  margin-bottom: 16px;
}

.empty-icon-wrap {
  margin-bottom: 12px;
}

.empty-tip p {
  color: var(--text-muted);
  font-size: 14px;
  margin: 0;
}

.question-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-bottom: 20px;
}

.question-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 16px;
  background: var(--bg-tertiary);
  border-radius: 12px;
  border: 1px solid var(--border-color);
  transition: all 0.3s ease;
}

.question-item:hover {
  border-color: rgba(99, 102, 241, 0.3);
  box-shadow: 0 2px 8px rgba(99, 102, 241, 0.08);
}

.question-main {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  flex: 1;
  min-width: 0;
}

.question-order {
  width: 28px;
  height: 28px;
  background: var(--gradient-primary);
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: white;
  font-size: 13px;
  font-weight: 600;
  flex-shrink: 0;
}

.question-content-wrap {
  flex: 1;
  min-width: 0;
}

.question-text {
  font-size: 14px;
  color: var(--text-primary);
  margin: 0 0 8px;
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.question-meta {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.type-tag {
  padding: 3px 10px;
  background: rgba(99, 102, 241, 0.1);
  color: #6366f1;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
}

.diff-tag {
  padding: 3px 10px;
  background: rgba(245, 158, 11, 0.1);
  color: #f59e0b;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
}

.score-tag {
  padding: 3px 10px;
  background: rgba(16, 185, 129, 0.1);
  color: #10b981;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
}

.question-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.add-section {
  margin-top: 8px;
}

.add-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
}

.add-header h4 {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0;
}

.available-count {
  font-size: 13px;
  color: var(--text-muted);
}

.search-bar {
  margin-bottom: 12px;
}

.question-table-wrap {
  margin-bottom: 12px;
}

.add-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.selected-info {
  font-size: 13px;
  color: var(--text-muted);
}

.student-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-bottom: 20px;
}

.student-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 16px;
  background: var(--bg-tertiary);
  border-radius: 12px;
  border: 1px solid var(--border-color);
  transition: all 0.3s ease;
}

.student-item:hover {
  border-color: rgba(99, 102, 241, 0.3);
  box-shadow: 0 2px 8px rgba(99, 102, 241, 0.08);
}

.student-main {
  display: flex;
  align-items: center;
  gap: 12px;
  flex: 1;
  min-width: 0;
}

.student-avatar {
  width: 36px;
  height: 36px;
  background: var(--gradient-primary);
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: white;
  font-size: 14px;
  font-weight: 600;
  flex-shrink: 0;
}

.student-info {
  flex: 1;
  min-width: 0;
}

.student-name {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
  display: block;
  margin-bottom: 2px;
}

.student-email {
  font-size: 13px;
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.student-status {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-right: 12px;
}

.submit-status {
  padding: 3px 10px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
}

.submit-status.submitted {
  background: rgba(16, 185, 129, 0.1);
  color: #10b981;
}

.submit-status.pending {
  background: rgba(245, 158, 11, 0.1);
  color: #f59e0b;
}

.score-display {
  padding: 3px 10px;
  background: rgba(99, 102, 241, 0.1);
  color: #6366f1;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
}

.submit-count {
  padding: 4px 12px;
  background: rgba(16, 185, 129, 0.1);
  color: #10b981;
  border-radius: 12px;
  font-size: 13px;
  font-weight: 600;
}

.student-table-wrap {
  margin-bottom: 12px;
}

.dark .questions-modal,
.dark .students-modal {
  background: var(--bg-card);
}

.dark .questions-section h4,
.dark .students-section h4 {
  color: var(--text-primary);
}

.dark .add-section h4,
.dark .invite-section h4 {
  color: var(--text-primary);
}

.dark .empty-tip {
  background: rgba(255, 255, 255, 0.04);
  color: var(--text-light);
}

.dark .question-item {
  background: rgba(255, 255, 255, 0.04);
}

.dark .question-text {
  color: var(--text-primary);
}

.dark .student-item {
  background: rgba(255, 255, 255, 0.04);
}

.dark .student-name {
  color: var(--text-primary);
}

.dark .student-email {
  color: var(--text-secondary);
}

.dark .submit-status.submitted {
  background: rgba(16, 185, 129, 0.15);
  color: #34d399;
}

.dark .submit-status.pending {
  background: rgba(245, 158, 11, 0.15);
  color: #fbbf24;
}

.dark .el-table {
  background: var(--bg-tertiary);
}

.dark .el-table th {
  background: rgba(0, 0, 0, 0.2);
  color: var(--text-light);
  border-color: var(--glass-border);
}

.dark .el-table td {
  background: var(--bg-tertiary);
  color: var(--text-secondary);
  border-color: var(--glass-border);
}

.dark .el-table tr:hover > td {
  background: var(--bg-hover);
}

@media (max-width: 768px) {
  .stats-row {
    grid-template-columns: repeat(2, 1fr);
  }
  .exam-grid {
    grid-template-columns: 1fr;
  }
  .filter-bar {
    flex-wrap: wrap;
  }
}
</style>