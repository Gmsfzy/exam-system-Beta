<template>
  <div class="study-notes ws-root">
    <!-- 顶栏：保留原有入口，把空间让给下面的三栏工作区 -->
    <header class="ws-header">
      <div class="ws-brand">
        <h1 class="page-title">学习笔记</h1>
        <p class="page-subtitle">Obsidian 风格工作区：左侧导航、中间编辑与预览、右侧属性 / 大纲 / 反链 / 局部图谱</p>
      </div>
      <div class="header-actions">
        <el-button @click="explainVisible = true; loadCards()">
          <el-icon><MagicStick /></el-icon>&nbsp;即问即讲
        </el-button>
        <el-button @click="openGraphView">
          <el-icon><Share /></el-icon>&nbsp;全局图谱
        </el-button>
        <el-button @click="openQuickPicker">
          <el-icon><Search /></el-icon>&nbsp;快速打开
        </el-button>
        <el-button type="primary" @click="newDraft">
          <el-icon><Plus /></el-icon>&nbsp;新建笔记
        </el-button>
      </div>
    </header>

    <input ref="mdInput" type="file" accept=".md,.markdown,.txt" style="display: none"
           @change="onMdChange" />

    <div class="ws-body">
      <!-- ── 左栏：搜索 / 周期笔记 / 书签 / 标签 / 笔记列表 ── -->
      <aside class="ws-left" :style="{ width: widths.left + 'px' }">
        <div class="left-search">
          <el-input v-model="searchKey" placeholder="搜索标题或正文"
                    clearable :prefix-icon="Search" @keyup.enter="load" @clear="load" />
          <div class="search-help">语法：tag:数学 · title:矩阵 · alias:线代 · is:pinned · is:public</div>
        </div>

        <div class="left-quick">
          <el-button size="small" type="primary" plain @click="newDraft">新建</el-button>
          <el-button size="small" :loading="periodicLoading" @click="openPeriodic('day')">今日</el-button>
          <el-button size="small" :loading="periodicLoading" @click="openPeriodic('week')">周记</el-button>
          <el-button size="small" :loading="periodicLoading" @click="openPeriodic('month')">月记</el-button>
          <el-button size="small" :loading="importing" @click="pickMarkdown">导入</el-button>
          <el-popover v-model:visible="calVisible" placement="right-start" :width="292" trigger="click">
            <template #reference>
              <el-button size="small">日历</el-button>
            </template>
            <div class="cal-head">
              <el-button link size="small" @click="shiftMonth(-1)">‹</el-button>
              <span class="cal-title">{{ calTitle }}</span>
              <el-button link size="small" @click="shiftMonth(1)">›</el-button>
            </div>
            <div class="cal-grid">
              <span v-for="w in ['一', '二', '三', '四', '五', '六', '日']" :key="w" class="cal-wd">{{ w }}</span>
              <span v-for="d in calCells" :key="d.key" class="cal-cell"
                    :class="{ blank: !d.day, today: d.isToday, has: d.has, active: d.isActive }"
                    :title="d.has ? '已有笔记，点击打开' : '点击创建当天笔记'"
                    @click="onCalPick(d)">{{ d.day || '' }}</span>
            </div>
            <p class="cal-tip">有圆点的日期已有日报，点任意日期即可打开或创建。</p>
          </el-popover>
        </div>

        <div class="left-sec">
          <div class="sec-head" @click="bookmarkOpen = !bookmarkOpen">
            <span>书签（{{ bookmarkIds.length }}）</span>
            <el-icon class="sec-arrow" :class="{ open: bookmarkOpen }"><ArrowDown /></el-icon>
          </div>
          <div v-show="bookmarkOpen" class="bookmark-list">
            <div v-for="n in bookmarkNotes" :key="n.id" class="bm-item"
                 :class="{ active: isActive(n.id) }" @click="selectNote(n)">
              {{ n.title }}
            </div>
            <p v-if="!bookmarkNotes.length" class="empty-tip">在列表里点星标即可收藏</p>
          </div>
        </div>

        <div class="left-sec">
          <div class="sec-head" @click="tagOpen = !tagOpen">
            <span>标签{{ activeTag ? ' · ' + activeTag : '' }}</span>
            <span class="sec-right">
              <el-button v-if="activeTag" link size="small" @click.stop="clearTag">清除</el-button>
              <el-icon class="sec-arrow" :class="{ open: tagOpen }"><ArrowDown /></el-icon>
            </span>
          </div>
          <div v-show="tagOpen" class="tag-tree">
            <el-tree :data="tagTree" node-key="path" highlight-current
                     :current-node-key="activeTag" default-expand-all
                     :props="{ label: 'name', children: 'children' }" @node-click="onTagNode">
              <template #default="{ data }">
                <span class="tag-name">{{ data.name }}</span>
                <span class="tag-count">{{ data.count }}</span>
              </template>
            </el-tree>
            <p v-if="!tagTree.length" class="empty-tip">还没有标签</p>
          </div>
        </div>

        <div class="left-sec grow">
          <div class="sec-head">
            <span>笔记（{{ displayNotes.length }}）</span>
            <span class="sec-right">
              <el-select v-model="sortBy" size="small" style="width: 92px">
                <el-option label="最近更新" value="updated" />
                <el-option label="最近创建" value="created" />
                <el-option label="标题排序" value="title" />
              </el-select>
            </span>
          </div>
          <div v-loading="loading" class="note-list">
            <div v-for="n in sortedNotes" :key="n.id" class="note-item"
                 :class="{ active: isActive(n.id), pinned: n.pinned }" @click="selectNote(n)"
                 @contextmenu.prevent="noteMenu($event, n)">
              <div class="ni-top">
                <el-icon v-if="n.pinned" class="ni-pin" title="已置顶"><Top /></el-icon>
                <span class="ni-title">{{ n.title }}</span>
                <el-icon class="ni-star" :class="{ on: isBookmarked(n.id) }"
                         :title="isBookmarked(n.id) ? '取消书签' : '加书签'"
                         @click.stop="toggleBookmark(n.id)">
                  <StarFilled v-if="isBookmarked(n.id)" /><Star v-else />
                </el-icon>
              </div>
              <div v-if="n.excerpt" class="ni-ex">{{ n.excerpt }}</div>
              <div class="ni-meta">
                <span v-if="n.category" class="ni-cat">{{ n.category }}</span>
                <span v-for="t in (n.tags || []).slice(0, 2)" :key="t" class="ni-tag">#{{ t }}</span>
                <span v-if="backlinkCount(n.id)" class="ni-back" :title="`${backlinkCount(n.id)} 篇笔记链接到这里`">
                  ↩ {{ backlinkCount(n.id) }}
                </span>
                <span class="ni-time">{{ fmtTime(n.updated_at) }}</span>
              </div>
            </div>
            <p v-if="!loading && !displayNotes.length" class="empty-tip list-empty">
              没有匹配的笔记
            </p>
          </div>
        </div>
      </aside>

      <!-- v7.59 拖动条：按住左右拖改左栏宽，宽度记本机 -->
      <div class="col-grip" @mousedown="startDrag('left', $event)"></div>

      <!-- ── 中栏：编辑 / 分栏 / 预览 ── -->
      <main class="ws-main">
        <template v-if="hasActive">
          <div class="main-head">
            <el-input v-model="active.title" class="title-input" maxlength="200"
                      placeholder="笔记标题" @keyup.enter="saveActive" />
            <div class="main-tools">
              <span v-if="dirty" class="dirty-dot" title="有未保存修改">● 未保存</span>
              <el-radio-group v-model="viewMode" size="small">
                <el-radio-button value="write">编写</el-radio-button>
                <el-radio-button value="split">分栏</el-radio-button>
                <el-radio-button value="preview">预览</el-radio-button>
              </el-radio-group>
              <el-button size="small" type="primary" :loading="saving" :disabled="!dirty"
                         @click="saveActive">保存</el-button>
              <el-dropdown trigger="click" @command="onMoreCommand">
                <el-button size="small">
                  更多<el-icon class="el-icon--right"><ArrowDown /></el-icon>
                </el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="tpl">套用模板…</el-dropdown-item>
                    <el-dropdown-item command="export-md">导出 .md</el-dropdown-item>
                    <el-dropdown-item command="copy-md">复制 Markdown 全文</el-dropdown-item>
                    <el-dropdown-item command="export-html">导出 HTML</el-dropdown-item>
                    <el-dropdown-item command="print">打印 / 存为 PDF</el-dropdown-item>
                    <el-dropdown-item command="share" divided>发布到社区</el-dropdown-item>
                    <el-dropdown-item command="delete">删除这篇</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </div>
          <div class="main-sub">
            <el-tag v-if="active.draft" size="small" type="warning" effect="plain">未保存的新笔记</el-tag>
            <el-tag v-if="active.category" size="small" effect="plain">{{ active.category }}</el-tag>
            <el-tag v-for="t in active.tags" :key="t" size="small" type="info" effect="plain">{{ t }}</el-tag>
            <span class="sub-zoom">
              <el-button link size="small" title="缩小字号" @click="setFontScale(fontScale - 0.1)">A-</el-button>
              <span class="zoom-val">{{ Math.round(fontScale * 100) }}%</span>
              <el-button link size="small" title="放大字号" @click="setFontScale(fontScale + 0.1)">A+</el-button>
            </span>
            <span class="sub-words">{{ words }} 字</span>
            <span class="sub-time">{{ fmtTime(active.updated_at) }}</span>
          </div>

          <div class="main-edit" :class="'mode-' + viewMode">
            <div v-show="viewMode !== 'preview'" class="pane-edit">
              <MdField v-model="active.content" :wiki-titles="wikiTitles" :upload-enabled="true"
                       :min-rows="18" :max-rows="40" :maxlength="20000"
                       placeholder="支持 Markdown、公式、Callout、mermaid；敲 [[ 链接到其它笔记，粘贴/拖入图片可直接上传"
                       @upload-file="onUploadFile" />
            </div>
            <div v-show="viewMode !== 'write'" ref="previewEl" class="pane-preview">
              <MdView :content="active.content || '（空白笔记）'" :wiki-index="wikiIndex"
                      :attachments="active.attachments" :font-scale="fontScale"
                      @wiki-open="onWikiOpen" @wiki-hover="onWikiHover" @wiki-leave="hideHover" />
            </div>
          </div>

          <div v-if="active.attachments.length" class="main-attach">
            <span class="attach-label">附件：</span>
            <a v-for="(a, i) in active.attachments" :key="i" class="att-link"
               @click="downloadAttachment(i, a)">{{ a.name || a.filename }}（{{ fmtSize(a.size) }}）</a>
            <el-button v-for="(a, i) in active.attachments" :key="'d' + i" link type="danger"
                       size="small" @click="removeAttachment(i)">删{{ i + 1 }}</el-button>
          </div>
        </template>

        <div v-else class="main-empty">
          <el-empty description="从左侧选一篇笔记，或新建一篇开始写">
            <el-button type="primary" @click="newDraft">新建笔记</el-button>
          </el-empty>
        </div>
      </main>

      <!-- v7.59 拖动条：改右栏宽（往右拖变窄） -->
      <div class="col-grip" @mousedown="startDrag('right', $event)"></div>

      <!-- ── 右栏：属性 / 大纲 / 反链 / 局部图谱 ── -->
      <aside class="ws-right" :style="{ width: widths.right + 'px' }">
        <el-tabs v-model="rightTab" class="right-tabs">
          <el-tab-pane label="属性" name="props">
            <template v-if="hasActive">
              <div class="prop-group">
                <div class="prop-label">分类</div>
                <el-select v-model="active.category" size="small" clearable filterable allow-create
                           placeholder="未分类" style="width: 100%">
                  <el-option v-for="c in allCategories" :key="c" :label="c" :value="c" />
                </el-select>
              </div>
              <div class="prop-group">
                <div class="prop-label">标签</div>
                <el-select v-model="active.tags" size="small" multiple filterable allow-create
                           default-first-option placeholder="输入后回车" style="width: 100%">
                  <el-option v-for="t in allTags" :key="t" :label="t" :value="t" />
                </el-select>
              </div>
              <div class="prop-group">
                <div class="prop-label">别名（参与双链与图谱）</div>
                <div class="alias-list">
                  <el-tag v-for="a in activeAliases" :key="a" size="small" closable
                          @close="removeAlias(a)">{{ a }}</el-tag>
                </div>
                <div class="alias-add">
                  <el-input v-model="aliasInput" size="small" placeholder="加别名后回车"
                            @keyup.enter="addAlias" />
                </div>
              </div>
              <div class="prop-group">
                <div class="prop-label">状态</div>
                <div class="prop-switch">
                  <el-switch v-model="active.pinned" size="small" :disabled="!active.id" />
                  <span>置顶<span v-if="!active.id" class="empty-tip">（保存后可用）</span></span>
                </div>
                <div class="prop-switch">
                  <el-switch v-model="active.is_public" size="small" :disabled="!active.id"
                             @change="togglePublic" />
                  <span>公开给同学看</span>
                </div>
              </div>
              <div class="prop-group">
                <div class="prop-label">自定义属性</div>
                <div v-for="e in customProps" :key="e.key" class="prop-row">
                  <span class="prop-key">{{ e.key }}</span>
                  <el-input :model-value="String(e.value)" size="small" class="prop-val"
                            @update:model-value="v => setProp(e.key, v)" />
                  <el-button link type="danger" size="small" @click="removeProp(e.key)">删</el-button>
                </div>
                <div class="prop-row new-prop">
                  <el-input v-model="newProp.key" size="small" placeholder="属性名" style="width: 42%" />
                  <el-input v-model="newProp.value" size="small" placeholder="值" style="width: 42%"
                            @keyup.enter="addProp" />
                  <el-button size="small" @click="addProp">加</el-button>
                </div>
              </div>
              <div class="prop-group prop-stat">
                <div>字数：{{ words }}</div>
                <div>创建：{{ active.created_at ? fmtTime(active.created_at) : '—' }}</div>
                <div>更新：{{ active.updated_at ? fmtTime(active.updated_at) : '—' }}</div>
              </div>
            </template>
            <p v-else class="empty-tip">选中笔记后可编辑属性</p>
          </el-tab-pane>

          <el-tab-pane label="大纲" name="outline">
            <div v-if="outline.length" class="outline-list">
              <div v-for="(o, i) in outline" :key="i" class="outline-row">
                <a class="outline-item" :class="'lv' + o.level" @click="scrollToHeading(i)">{{ o.text }}</a>
                <el-icon class="outline-copy" title="复制小节链接" @click="copyHeadingLink(o)"><Link /></el-icon>
              </div>
            </div>
            <p v-else class="empty-tip">正文里用 # 标题就会出现在这里</p>
          </el-tab-pane>

          <el-tab-pane label="反链" name="links">
            <template v-if="hasActive && active.id">
              <div class="bl-group">
                <div class="bl-head">反向链接（{{ backlinks.length }}）</div>
                <div v-for="b in backlinks" :key="b.id" class="bl-item" @click="openById(b.id)">
                  <span class="bl-title">{{ b.title }}</span>
                  <span class="bl-sub">{{ b.excerpt }}</span>
                </div>
                <p v-if="!backlinks.length" class="empty-tip">还没有别的笔记链接到这篇</p>
              </div>
              <div class="bl-group">
                <div class="bl-head">本文链出（{{ outgoing.length }}）</div>
                <div v-for="o in outgoing" :key="o.id" class="bl-item" @click="openById(o.id)">
                  <span class="bl-title">{{ o.title }}</span>
                </div>
                <div v-for="m in missingLinks" :key="m" class="bl-item missing" @click="createByTitle(m)">
                  <span class="bl-title">{{ m }}</span>
                  <span class="bl-sub">尚未创建 · 点击新建</span>
                </div>
                <p v-if="!outgoing.length && !missingLinks.length" class="empty-tip">正文里敲 [[ 就会生成链接</p>
              </div>
              <div v-if="mentions.length" class="bl-group">
                <div class="bl-head">未链接提及（{{ mentions.length }}）</div>
                <div v-for="m in mentions" :key="m.id" class="mention-item">
                  <span class="bl-title" @click="openById(m.id)">{{ m.title }}</span>
                  <span class="mention-snip">{{ m.snippet }}</span>
                  <el-button size="small" link type="primary" @click="linkMention(m)">补成双链</el-button>
                </div>
              </div>
              <div v-if="linkMentions.length" class="bl-group">
                <div class="bl-head">待创建的引用</div>
                <p class="empty-tip">有 {{ linkMentions.length }} 篇笔记引用了「{{ active.title }}」，但目标还不存在</p>
              </div>
            </template>
            <p v-else class="empty-tip">保存后即可查看反向链接</p>
          </el-tab-pane>

          <el-tab-pane label="关系" name="local">
            <div class="local-tip">当前笔记及一跳邻居（双击节点打开）</div>
            <div ref="localGraphEl" class="local-graph"></div>
            <p v-if="!localNeighborCount" class="empty-tip">这篇还没有链接关系</p>
          </el-tab-pane>
        </el-tabs>
      </aside>
    </div>

    <!-- 悬停预览浮层 -->
    <div v-if="hover.visible" class="hover-card" :style="{ left: hover.x + 'px', top: hover.y + 'px' }">
      <div class="hc-title">{{ hover.title }}</div>
      <div class="hc-body">{{ hover.excerpt || (hover.missing ? '尚未创建这篇笔记，点击可新建' : '加载中…') }}</div>
      <div v-if="hover.meta" class="hc-meta">{{ hover.meta }}</div>
    </div>

    <!-- 模板管理 -->
    <el-dialog v-model="tplVisible" title="笔记模板" width="560px">
      <div class="tpl-list">
        <div v-for="t in templates" :key="t.id" class="tpl-row">
          <span class="tpl-name">{{ t.name }}<span v-if="!t.builtin" class="tpl-custom"> · 自定义</span></span>
          <div>
            <el-button size="small" @click="applyTemplate(t)">套用</el-button>
            <el-button v-if="!t.builtin" size="small" type="danger" plain
                       @click="deleteTemplate(t)">删除</el-button>
          </div>
        </div>
      </div>
      <div class="tpl-save">
        <el-input v-model="tplName" size="small" placeholder="模板名（同名覆盖）" style="width: 200px" />
        <el-button size="small" :disabled="!hasActive || !active.content.trim()"
                   @click="saveCurrentAsTemplate">把当前正文存为模板</el-button>
      </div>
      <p class="tpl-tip">模板只保存在本机浏览器；&#123;&#123;date&#125;&#125;、&#123;&#123;time&#125;&#125;、&#123;&#123;title&#125;&#125; 会在套用时替换。</p>
    </el-dialog>

    <!-- 即问即讲 -->
    <el-dialog v-model="explainVisible" title="即问即讲 · 知识点讲解卡" width="620px" top="6vh">
      <div class="explain-row">
        <el-input v-model="explainTopic" placeholder="输入任意知识点或问题，如：梯度下降、定积分的几何意义"
                  maxlength="200" clearable @keyup.enter="generateCard" />
        <el-button type="primary" :loading="explainLoading" @click="generateCard">讲解</el-button>
      </div>
      <div v-if="explainTip" class="explain-tip">{{ explainTip }}</div>
      <div v-if="currentCard" class="explain-card-box">
        <div class="explain-card-title">{{ currentCard.topic }}</div>
        <div class="explain-card-content">{{ currentCard.content }}</div>
        <el-button size="small" type="success" plain :loading="toNoteLoading" @click="cardToNote(currentCard)">
          转存为笔记
        </el-button>
      </div>
      <div v-if="cards.length" class="history-cards">
        <div class="history-label">历史讲解卡</div>
        <div v-for="c in cards" :key="c.id" class="history-card-item">
          <span class="hc-topic" @click="currentCard = c">{{ c.topic }}</span>
          <span class="hc-time">{{ fmtTime(c.created_at) }}</span>
          <el-button size="small" text @click="cardToNote(c)">转笔记</el-button>
          <el-button size="small" text type="danger" @click="removeCard(c.id)">删</el-button>
        </div>
      </div>
    </el-dialog>

    <!-- 发布到社区 -->
    <el-dialog v-model="shareVisible" title="发布到社区" width="440px"
               :close-on-click-modal="false" :close-on-press-escape="!sharing">
      <template v-if="!shareBlocked">
        <el-radio-group v-model="shareTarget" class="share-targets">
          <el-radio value="post" :disabled="!canSharePost">
            社区帖子（经验 / 资源区，可被检索与回复）{{ canSharePost ? '' : ' · 已发布' }}
          </el-radio>
          <el-radio value="moment" :disabled="!canShareMoment">
            微博动态（动态流，适合短阅读与转发）{{ canShareMoment ? '' : ' · 已发布' }}
          </el-radio>
        </el-radio-group>
        <div class="share-row">
          <el-switch v-model="shareAnonymous" />
          <span class="share-label">匿名发布</span>
        </div>
        <p class="share-tip">发布后会同时把这篇笔记设为公开，同学可只读查看。</p>
      </template>
      <div v-else class="share-done">
        <p class="share-done-text">这篇笔记已发布到社区：</p>
        <el-link v-if="active.share_post_id" type="primary" :underline="false"
                 @click="router.push(`/community/${active.share_post_id}`)">查看社区帖子</el-link>
        <el-link v-if="active.share_moment_id" type="primary" :underline="false"
                 @click="router.push(`/community/moments/${active.share_moment_id}`)">查看微博动态</el-link>
      </div>
      <template #footer>
        <el-button :disabled="sharing" @click="shareVisible = false">取消</el-button>
        <el-button v-if="!shareBlocked" type="primary" :loading="sharing" @click="doShare">发布</el-button>
      </template>
    </el-dialog>

    <!-- 全局图谱 -->
    <el-dialog v-model="graphVisible" title="笔记图谱" width="880px" top="6vh"
               :close-on-click-modal="false" @opened="renderGraph" @closed="destroyGraph">
      <div class="graph-tip">
        共 {{ graph.nodes.length }} 个节点 / {{ graph.edges.length }} 条双链；
        蓝点=有链接，灰点=孤点，双击节点直接打开该笔记。别名与标题一样参与解析。
      </div>
      <div ref="graphEl" class="graph-canvas"></div>
      <div v-if="graph.missing.length" class="graph-missing">
        <span class="missing-label">待创建的链接目标：</span>
        <el-tag v-for="m in graph.missing.slice(0, 12)" :key="m.title" size="small" type="warning"
               effect="plain" class="missing-tag" @click="createByTitle(m.title)">
          {{ m.title }}（被 {{ m.from.length }} 篇引用）
        </el-tag>
      </div>
    </el-dialog>

    <!-- 快速打开 / 命令面板 -->
    <el-dialog v-model="pickerVisible" width="560px" top="12vh" :show-close="false"
               :append-to-body="true" class="picker-dialog" @opened="focusPicker">
      <template #header><span></span></template>
      <el-input ref="pickerInputEl" v-model="pickerKey" placeholder="输入标题、正文或别名，回车打开"
                clearable :prefix-icon="Search" @keyup.enter="pickFirst" @keyup.down="movePick(1)"
                @keyup.up="movePick(-1)" />
      <div class="picker-list">
        <div v-if="!pickerHits.length" class="picker-empty">
          {{ pickerKey ? '没有匹配的笔记' : '输入关键词开始搜索' }}
        </div>
        <div v-for="(h, i) in pickerHits" :key="h.id" class="picker-item"
             :class="{ active: i === pickerIdx }" @click="openById(h.id)" @mouseenter="pickerIdx = i">
          <span class="pk-title">{{ h.title }}</span>
          <span class="pk-sub">{{ h.excerpt || '（空白）' }}</span>
        </div>
      </div>
    </el-dialog>
  </div>
</template>

<script setup>
// v7.34 Obsidian 风格工作区
//
// 为什么从「卡片列表 + 阅读弹窗 + 编辑弹窗」改成三栏：
// 1) 双链/反链/大纲这些信息只有和正文同时看见才有用，弹窗里点开一篇就看不到别的；
// 2) 属性（分类/标签/别名/frontmatter）需要一个常驻面板，塞进弹窗会把正文挤没；
// 3) 写作时最常做的是「左栏切笔记 → 中间改 → 右栏看反链」，三栏正好对应这个动线。
//
// 数据仍然完全走原有笔记接口：属性/别名存在正文 YAML frontmatter 里，不新增表。
import { ref, reactive, computed, onMounted, onBeforeUnmount, nextTick, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  Search, Plus, Top, MagicStick, Share, ArrowDown, Star, StarFilled, Link,
} from '@element-plus/icons-vue'
import request from '../utils/request'
import {
  buildOutline, extractWikiTitles, parseFrontmatter, stripFrontmatter, upsertFrontmatter,
} from '../utils/wiki'
import { listTemplates, renderTemplate, saveTemplate, removeTemplate } from '../utils/noteTemplates'
import MdView from '../components/MdView.vue'
import MdField from '../components/MdField.vue'
import { openMenu } from '../utils/contextMenu'
import { useResizable } from '../utils/useResizable'

// v7.59 三栏可拖宽：左/右栏固定宽可拖，中栏弹性
const { widths, startDrag } = useResizable('notes_cols', [
  { key: 'left', def: 268, min: 180, max: 520, edge: 'left' },
  { key: 'right', def: 288, min: 200, max: 560, edge: 'right' },
])

const router = useRouter()
const route = useRoute()   // v7.54 全域检索带 ?q= 进来

// ── 列表与索引 ─────────────────────────────────────────────
const notes = ref([])          // 当前筛选结果（左栏列表）
const fullNotes = ref([])      // 全量（双链索引 / 快速打开 / 书签），不受筛选影响
const allTags = ref([])
const allCategories = ref([])
const tagTree = ref([])
const loading = ref(false)
const searchKey = ref('')
const activeTag = ref('')
const sortBy = ref('updated')
const tagOpen = ref(true)
const bookmarkOpen = ref(true)
const importing = ref(false)
const periodicLoading = ref(false)
const mdInput = ref(null)

function fmtTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

const fmtSize = (n) => !n ? '0KB' : (n > 1048576 ? (n / 1048576).toFixed(1) + 'MB' : Math.max(1, Math.round(n / 1024)) + 'KB')

// 搜索语法：tag: / title: / alias: / is:pinned|public|private，其余词交给后端全文搜
function parseQuery(raw) {
  const out = { free: [], filters: [] }
  String(raw || '').trim().split(/\s+/).filter(Boolean).forEach((tok) => {
    const m = /^(tag|title|alias|is):(.+)$/i.exec(tok)
    if (m) out.filters.push({ k: m[1].toLowerCase(), v: m[2].toLowerCase() })
    else out.free.push(tok)
  })
  return { free: out.free.join(' '), filters: out.filters }
}

function matchFilter(n, f) {
  if (f.k === 'tag') {
    return (n.tags || []).some(t => {
      const s = String(t).toLowerCase()
      return s === f.v || s.startsWith(f.v + '/') || s.includes(f.v)
    })
  }
  if (f.k === 'title') return String(n.title || '').toLowerCase().includes(f.v)
  if (f.k === 'alias') return (n.aliases || []).some(a => String(a).toLowerCase().includes(f.v))
  if (f.k === 'is') {
    if (f.v === 'pinned') return !!n.pinned
    if (f.v === 'public') return !!n.is_public
    if (f.v === 'private') return !n.is_public
  }
  return true
}

const displayNotes = computed(() => {
  const { filters } = parseQuery(searchKey.value)
  if (!filters.length) return notes.value
  return notes.value.filter(n => filters.every(f => matchFilter(n, f)))
})

const sortedNotes = computed(() => {
  const list = [...displayNotes.value]
  if (sortBy.value === 'title') {
    return list.sort((a, b) => String(a.title || '').localeCompare(String(b.title || ''), 'zh'))
  }
  if (sortBy.value === 'created') {
    return list.sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
  }
  return list.sort((a, b) => {
    if (!!a.pinned !== !!b.pinned) return a.pinned ? -1 : 1
    return String(b.updated_at || '').localeCompare(String(a.updated_at || ''))
  })
})

async function load() {
  loading.value = true
  try {
    const { free } = parseQuery(searchKey.value)
    const params = {}
    if (free) params.q = free
    if (activeTag.value) params.tag_deep = activeTag.value
    const res = await request.get('/api/learning/notes', { params })
    notes.value = res.data.items || []
    allTags.value = res.data.tags || []
    allCategories.value = res.data.categories || []
  } catch (e) { /* 拦截器已提示 */ }
  loading.value = false
}

async function refreshIndex() {
  try {
    const res = await request.get('/api/learning/notes')
    fullNotes.value = res.data.items || []
    allTags.value = res.data.tags || allTags.value
    allCategories.value = res.data.categories || allCategories.value
  } catch (e) { /* 索引失败不阻塞主流程 */ }
}

async function loadTagTree() {
  try {
    const res = await request.get('/api/learning/notes/tags')
    tagTree.value = res.data.tree || []
  } catch (e) { /* 标签树失败不影响列表 */ }
}

function onTagNode(data) {
  activeTag.value = activeTag.value === data.path ? '' : data.path
  load()
}
function clearTag() {
  activeTag.value = ''
  load()
}

// ── 书签（本机） ───────────────────────────────────────────
const BOOKMARK_KEY = 'note_bookmarks_v1'
const bookmarkIds = ref(readBookmarks())

function readBookmarks() {
  try {
    const raw = JSON.parse(localStorage.getItem(BOOKMARK_KEY) || '[]')
    return Array.isArray(raw) ? raw.filter(x => Number.isFinite(Number(x))).map(Number) : []
  } catch (e) { return [] }
}
function isBookmarked(id) { return bookmarkIds.value.includes(id) }
function toggleBookmark(id) {
  const set = new Set(bookmarkIds.value)
  if (set.has(id)) set.delete(id)
  else set.add(id)
  bookmarkIds.value = [...set]
  try { localStorage.setItem(BOOKMARK_KEY, JSON.stringify(bookmarkIds.value)) } catch (e) { /* 隐私模式忽略 */ }
}
const bookmarkNotes = computed(() => {
  const pool = fullNotes.value.length ? fullNotes.value : notes.value
  return bookmarkIds.value.map(id => pool.find(n => n.id === id)).filter(Boolean)
})

// ── 当前笔记 ───────────────────────────────────────────────
const active = reactive({
  id: null, draft: false, title: '', content: '', category: '', tags: [], pinned: false,
  is_public: false, share_post_id: null, share_moment_id: null,
  attachments: [], created_at: '', updated_at: '',
})
const snapshot = ref('')
const viewMode = ref('split')
const saving = ref(false)
const rightTab = ref('props')

// ── v7.35 工作区偏好：字号 / 视图 / 右栏页签 / 上次打开的笔记都记在本机 ──
// 只存到 localStorage：这些是个人阅读习惯，没有跨设备一致性诉求，也不该增加服务端表。
const WS_KEY = 'note_workspace_v1'
function readWs() {
  try { return JSON.parse(localStorage.getItem(WS_KEY) || '{}') || {} } catch (e) { return {} }
}
function writeWs(patch) {
  try { localStorage.setItem(WS_KEY, JSON.stringify({ ...readWs(), ...patch })) } catch (e) { /* 隐私模式忽略 */ }
}
const wsPrefs = readWs()
const fontScale = ref(Math.min(1.8, Math.max(0.8, Number(wsPrefs.fontScale) || 1)))
function setFontScale(v) {
  fontScale.value = Math.min(1.8, Math.max(0.8, Math.round(v * 10) / 10))
  writeWs({ fontScale: fontScale.value })
}
if (['write', 'split', 'preview'].includes(wsPrefs.viewMode)) viewMode.value = wsPrefs.viewMode
if (['props', 'outline', 'links', 'local'].includes(wsPrefs.rightTab)) rightTab.value = wsPrefs.rightTab

const hasActive = computed(() => active.draft || !!active.id)
const isActive = (id) => !!id && active.id === id && !active.draft

function snap() {
  return JSON.stringify({
    id: active.id, title: active.title, content: active.content,
    category: active.category, tags: [...active.tags], pinned: active.pinned,
  })
}
const dirty = computed(() => {
  if (active.draft) return !!(active.title.trim() || active.content.trim())
  return !!active.id && snapshot.value !== snap()
})
const words = computed(() => stripFrontmatter(active.content || '').replace(/\s/g, '').length)

function resetActive() {
  active.id = null
  active.draft = false
  active.title = ''
  active.content = ''
  active.category = ''
  active.tags = []
  active.pinned = false
  active.is_public = false
  active.share_post_id = null
  active.share_moment_id = null
  active.attachments = []
  active.created_at = ''
  active.updated_at = ''
  snapshot.value = ''
  mentions.value = []
}

function fillActive(d) {
  active.id = d.id
  active.draft = false
  active.title = d.title || ''
  active.content = d.content || ''
  active.category = d.category || ''
  active.tags = [...(d.tags || [])]
  active.pinned = !!d.pinned
  active.is_public = !!d.is_public
  active.share_post_id = d.share_post_id || null
  active.share_moment_id = d.share_moment_id || null
  active.attachments = [...(d.attachments || [])]
  active.created_at = d.created_at || ''
  active.updated_at = d.updated_at || ''
  snapshot.value = snap()
  if (active.id) writeWs({ lastNoteId: active.id })
}

async function confirmLeave() {
  if (!dirty.value) return true
  try {
    await ElMessageBox.confirm('当前笔记有未保存的修改，是否先保存？', '未保存的修改', {
      confirmButtonText: '保存', cancelButtonText: '放弃修改', type: 'warning',
    })
  } catch (e) {
    return true          // 放弃修改，继续切换
  }
  return await saveActive()
}

async function selectNote(brief) {
  if (!brief || !brief.id) return false
  if (isActive(brief.id)) return true
  if (!(await confirmLeave())) return false
  try {
    const d = (await request.get(`/api/learning/notes/${brief.id}`)).data
    fillActive(d)
    viewMode.value = viewMode.value === 'write' ? 'split' : viewMode.value
    if (!graphLoaded.value) loadGraph()
    await loadMentions()
    nextTick(renderLocalGraph)
    return true
  } catch (e) {
    return false
  }
}

function newDraft(title = '') {
  if (dirty.value) {
    ElMessageBox.confirm('当前笔记有未保存的修改，继续会丢弃。确定新建？', '确认新建', {
      confirmButtonText: '丢弃并新建', cancelButtonText: '取消', type: 'warning',
    }).then(() => {
      resetActive()
      active.draft = true
      active.title = title
      viewMode.value = 'write'
      nextTick(() => {
        const el = document.querySelector('.ws-main .title-input input')
        if (el) el.focus()
      })
    }).catch(() => {})
    return
  }
  resetActive()
  active.draft = true
  active.title = title
  viewMode.value = 'write'
  nextTick(() => {
    const el = document.querySelector('.ws-main .title-input input')
    if (el) el.focus()
  })
}

async function saveActive() {
  if (!hasActive.value) return false
  if (!active.title.trim()) {
    ElMessage.warning('给这篇笔记起个标题')
    return false
  }
  if (active.content.length > 20000) {
    ElMessage.error('正文上限 20000 字，请拆分后再保存')
    return false
  }
  saving.value = true
  try {
    const payload = {
      title: active.title.trim(), content: active.content,
      category: active.category || null, tags: active.tags, pinned: active.pinned,
    }
    if (active.id) {
      const res = await request.put(`/api/learning/notes/${active.id}`, payload)
      active.draft = false
      active.updated_at = res.data.note?.updated_at || active.updated_at
      snapshot.value = snap()
      if (res.data.relinked) ElMessage.info(`已同步更新 ${res.data.relinked} 篇笔记里的双链`)
    } else {
      const res = await request.post('/api/learning/notes', payload)
      fillActive(res.data.note)
    }
    ElMessage.success('已保存')
    graphLoaded.value = false
    await Promise.all([load(), refreshIndex()])
    await loadTagTree()
    return true
  } catch (e) {
    return false
  } finally {
    saving.value = false
  }
}

async function removeActive() {
  if (!active.id) {
    resetActive()
    return
  }
  try {
    await ElMessageBox.confirm(`确定删除《${active.title}》？`, '确认删除')
    await request.delete(`/api/learning/notes/${active.id}`)
    ElMessage.success('已删除')
    resetActive()
    graphLoaded.value = false
    await Promise.all([load(), refreshIndex()])
    await loadTagTree()
  } catch (e) { /* 取消 */ }
}

async function togglePublic(on) {
  if (!active.id) return
  try {
    await request.put(`/api/learning/notes/${active.id}/public`, { is_public: !!on })
    ElMessage.success(on ? '已公开，同学可只读查看' : '已设为私有')
    await load()
  } catch (e) {
    active.is_public = !on
  }
}

// ── 右键菜单（v7.59）：在列表项上点右键就地操作，无需先选中再找按钮 ──
// 复制/导出/删除都依赖 active，故先 selectNote 把这篇灌进 active 再执行；已选中则 selectNote 直接返回 true
async function withNote(n, fn) {
  const ok = await selectNote(n)
  if (ok) await fn()
}

// 置顶：列表上直接改，不走「先打开再切开关再保存」的绕路
async function togglePinNote(n) {
  const to = !n.pinned
  try {
    await request.put(`/api/learning/notes/${n.id}`, { pinned: to })
    ElMessage.success(to ? '已置顶' : '已取消置顶')
    await load()
  } catch (e) { /* 拦截器已提示 */ }
}

function noteMenu(e, n) {
  openMenu(e, [
    { label: '打开编辑', icon: 'EditPen', onClick: () => selectNote(n) },
    { label: '复制 Markdown', icon: 'DocumentCopy', onClick: () => withNote(n, copyMarkdown) },
    { label: '导出 .md', icon: 'Download', onClick: () => withNote(n, exportNote) },
    { label: n.pinned ? '取消置顶' : '置顶', icon: 'Top', divided: true, checked: !!n.pinned,
      onClick: () => togglePinNote(n) },
    { label: isBookmarked(n.id) ? '移除书签' : '加书签', icon: 'Star', onClick: () => toggleBookmark(n.id) },
    { label: '删除', icon: 'Delete', danger: true, divided: true, onClick: () => withNote(n, removeActive) },
  ])
}

// ── 双链索引：标题 + 别名 ─────────────────────────────────
const wikiIndex = computed(() => {
  const map = {}
  const pool = fullNotes.value.length ? fullNotes.value : notes.value
  pool.forEach((n) => {
    if (n.title && !(n.title in map)) map[n.title] = n.id
    ;(n.aliases || []).forEach((a) => {
      if (a && !(a in map)) map[a] = n.id
    })
  })
  return map
})
const wikiTitles = computed(() => {
  const set = new Set()
  const pool = fullNotes.value.length ? fullNotes.value : notes.value
  pool.forEach((n) => {
    if (n.title) set.add(n.title)
    ;(n.aliases || []).forEach(a => { if (a) set.add(a) })
  })
  if (active.title) set.add(active.title)
  return [...set]
})

// ── 大纲 ──────────────────────────────────────────────────
const previewEl = ref(null)
const outline = computed(() => buildOutline(stripFrontmatter(active.content || '')))
function scrollToHeading(i) {
  if (viewMode.value === 'write') viewMode.value = 'split'
  nextTick(() => {
    const root = previewEl.value
    if (!root) return
    const hs = root.querySelectorAll('.md-body h1, .md-body h2, .md-body h3, .md-body h4, .md-body h5, .md-body h6')
    const target = hs[i]
    if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' })
  })
}

// ── 属性 / 别名（YAML frontmatter） ───────────────────────
const aliasInput = ref('')
const newProp = reactive({ key: '', value: '' })

const activeAliases = computed(() => {
  const v = parseFrontmatter(active.content).meta.aliases
  if (Array.isArray(v)) return v.filter(Boolean)
  return v ? [String(v)] : []
})

const customProps = computed(() =>
  parseFrontmatter(active.content).entries.filter(e => e.key && e.key !== 'aliases'))

function addAlias() {
  const v = aliasInput.value.trim()
  if (!v) return
  if (activeAliases.value.includes(v)) { aliasInput.value = ''; return }
  active.content = upsertFrontmatter(active.content, { aliases: [...activeAliases.value, v] })
  aliasInput.value = ''
}
function removeAlias(a) {
  active.content = upsertFrontmatter(active.content, { aliases: activeAliases.value.filter(x => x !== a) })
}
function setProp(key, value) {
  active.content = upsertFrontmatter(active.content, { [key]: value })
}
function removeProp(key) {
  active.content = upsertFrontmatter(active.content, { [key]: null })
}
function addProp() {
  const key = newProp.key.trim()
  if (!key) { ElMessage.warning('属性名不能为空'); return }
  setProp(key, newProp.value)
  newProp.key = ''
  newProp.value = ''
}

// ── 反链 / 提及 / 图谱 ────────────────────────────────────
const graph = reactive({ nodes: [], edges: [], missing: [], orphans: [] })
const graphLoaded = ref(false)
const mentions = ref([])

async function loadGraph() {
  try {
    const res = await request.get('/api/learning/notes/graph')
    graph.nodes = res.data.nodes || []
    graph.edges = res.data.edges || []
    graph.missing = res.data.missing || []
    graph.orphans = res.data.orphans || []
    graphLoaded.value = true
    nextTick(renderLocalGraph)
  } catch (e) { /* 图谱失败不阻塞 */ }
}

const nodeById = computed(() => {
  const map = {}
  graph.nodes.forEach(n => { map[n.id] = n })
  return map
})

const backlinkCounts = computed(() => {
  const map = {}
  graph.edges.forEach((e) => { map[e.target] = (map[e.target] || 0) + 1 })
  return map
})
const backlinkCount = (id) => backlinkCounts.value[id] || 0

const backlinks = computed(() => {
  if (!active.id) return []
  const seen = new Set()
  const out = []
  graph.edges.forEach((e) => {
    if (e.target !== active.id || seen.has(e.source)) return
    seen.add(e.source)
    const n = nodeById.value[e.source]
    if (n) out.push({ id: n.id, title: n.title, excerpt: [n.category, ...(n.tags || [])].filter(Boolean).join(' · ') || '未分类' })
  })
  return out
})

const outgoing = computed(() => {
  if (!active.id) return []
  const seen = new Set()
  const out = []
  graph.edges.forEach((e) => {
    if (e.source !== active.id || seen.has(e.target)) return
    seen.add(e.target)
    const n = nodeById.value[e.target]
    if (n) out.push({ id: n.id, title: n.title })
  })
  return out
})

const missingLinks = computed(() => {
  const targets = extractWikiTitles(stripFrontmatter(active.content || ''))
  return targets.filter(t => !(t in wikiIndex.value) && t !== active.title)
})

const linkMentions = computed(() => {
  if (!active.id) return []
  const hit = graph.missing.find(m => m.title === active.title)
  return hit ? hit.from : []
})

async function loadMentions() {
  mentions.value = []
  if (!active.id) return
  try {
    const res = await request.get(`/api/learning/notes/${active.id}/mentions`)
    mentions.value = res.data.items || []
  } catch (e) { /* 没提及不算错 */ }
}

async function linkMention(m) {
  let detail
  try {
    detail = (await request.get(`/api/learning/notes/${m.id}`)).data
  } catch (e) { return }
  const title = active.title
  const replaced = (detail.content || '').replace(title, `[[${title}]]`)
  if (replaced === detail.content) {
    ElMessage.warning('那篇正文里没找到可直接替换的标题片段')
    return
  }
  if (!(await selectNote(detail))) return
  active.content = replaced
  ElMessage.success(`已把一处「${title}」写成双链，确认后再保存`)}

// ── 局部图谱（当前节点 + 一跳邻居） ──────────────────────
const localGraphEl = ref(null)
let localCy = null

const localNeighborCount = computed(() => {
  if (!active.id) return 0
  return graph.edges.filter(e => e.source === active.id || e.target === active.id).length
})

async function renderLocalGraph() {
  if (!localGraphEl.value || !active.id || !graphLoaded.value) return
  const ids = new Set([active.id])
  graph.edges.forEach((e) => {
    if (e.source === active.id || e.target === active.id) {
      ids.add(e.source)
      ids.add(e.target)
    }
  })
  const elements = [
    ...graph.nodes.filter(n => ids.has(n.id)).map(n => ({
      data: { id: String(n.id), title: n.title || '未命名', center: n.id === active.id },
    })),
    ...graph.edges.filter(e => ids.has(e.source) && ids.has(e.target)).map((e, i) => ({
      data: { id: 'le' + i, source: String(e.source), target: String(e.target) },
    })),
  ]
  try {
    const { default: cytoscape } = await import('cytoscape')
    if (localCy) { localCy.destroy(); localCy = null }
    if (!localGraphEl.value) return
    localCy = cytoscape({
      container: localGraphEl.value,
      elements,
      style: [
        { selector: 'node', style: {
          'label': 'data(title)', 'font-size': 9, 'width': 16, 'height': 16,
          'background-color': '#06b6d4', 'color': '#334155',
          'text-valign': 'bottom', 'text-margin-y': 4,
        } },
        { selector: 'node[?center]', style: { 'background-color': '#f59e0b', 'width': 22, 'height': 22 } },
        { selector: 'edge', style: {
          'width': 1.2, 'line-color': '#94a3b8', 'target-arrow-shape': 'triangle',
          'target-arrow-color': '#94a3b8', 'curve-style': 'bezier',
        } },
      ],
      layout: { name: 'cose', animate: false, padding: 12 },
    })
    localCy.on('dbltap', 'node', evt => openById(Number(evt.target.id())))
  } catch (e) { /* 渲染失败不影响主流程 */ }
}

watch(rightTab, (v) => {
  writeWs({ rightTab: v })
  if (v === 'local') nextTick(renderLocalGraph)
})
watch(viewMode, (v) => writeWs({ viewMode: v }))

// ── 全局图谱弹窗 ─────────────────────────────────────────
const graphVisible = ref(false)
const graphEl = ref(null)
let cy = null

function openGraphView() {
  graphVisible.value = true
  if (!graphLoaded.value) loadGraph()
}

async function renderGraph() {
  if (!graphEl.value) return
  try {
    const { default: cytoscape } = await import('cytoscape')
    if (cy) { cy.destroy(); cy = null }
    cy = cytoscape({
      container: graphEl.value,
      elements: [
        ...graph.nodes.map(n => ({
          data: { id: String(n.id), title: n.title || '未命名', orphan: !n.degree },
        })),
        ...graph.edges.map((e, i) => ({
          data: { id: 'e' + i, source: String(e.source), target: String(e.target) },
        })),
      ],
      style: [
        { selector: 'node', style: {
          'label': 'data(title)', 'font-size': 10, 'width': 18, 'height': 18,
          'background-color': '#06b6d4', 'color': '#334155',
          'text-valign': 'bottom', 'text-margin-y': 5,
        } },
        { selector: 'node[?orphan]', style: { 'background-color': '#cbd5e1' } },
        { selector: 'edge', style: {
          'width': 1.5, 'line-color': '#94a3b8', 'target-arrow-shape': 'triangle',
          'target-arrow-color': '#94a3b8', 'curve-style': 'bezier',
        } },
      ],
      layout: { name: 'cose', animate: false },
    })
    cy.on('dbltap', 'node', evt => openById(Number(evt.target.id())))
  } catch (e) {
    ElMessage.error('图谱渲染失败，请重试')
  }
}

function destroyGraph() {
  if (cy) { cy.destroy(); cy = null }
}
onBeforeUnmount(() => {
  destroyGraph()
  if (localCy) { localCy.destroy(); localCy = null }
})

// ── 笔记打开 / 跳转 ──────────────────────────────────────
async function openById(id) {
  const brief = (fullNotes.value.length ? fullNotes.value : notes.value).find(n => n.id === id)
    || nodeById.value[id]
  if (!brief) return false
  pickerVisible.value = false
  graphVisible.value = false
  return await selectNote(brief)
}

function createByTitle(title) {
  const t = String(title || '').trim()
  if (!t) return
  graphVisible.value = false
  pickerVisible.value = false
  newDraft(t)
}

async function onWikiOpen({ title, anchor }) {
  const id = wikiIndex.value[title]
  if (!id) { createByTitle(title); return }
  const ok = await openById(id)
  // v7.35 [[笔记#小节]]：跳过去后滚到对应标题
  if (ok && anchor) nextTick(() => scrollToHeadingText(anchor))
}

function scrollToHeadingText(text) {
  if (viewMode.value === 'write') viewMode.value = 'split'
  nextTick(() => {
    const root = previewEl.value
    if (!root) return
    const hs = [...root.querySelectorAll('.md-body h1, .md-body h2, .md-body h3, .md-body h4, .md-body h5, .md-body h6')]
    const t = String(text || '').trim()
    if (!t) return
    const hit = hs.find(h => (h.textContent || '').trim() === t)
      || hs.find(h => (h.textContent || '').includes(t))
    if (hit) hit.scrollIntoView({ behavior: 'smooth', block: 'start' })
  })
}

async function copyHeadingLink(o) {
  const link = `[[${active.title}#${o.text}]]`
  try {
    await navigator.clipboard.writeText(link)
    ElMessage.success(`已复制 ${link}`)
  } catch (e) {
    ElMessage.info(`小节链接：${link}`)
  }
}

async function copyMarkdown() {
  if (!hasActive.value) return
  try {
    await navigator.clipboard.writeText(active.content || '')
    ElMessage.success('已复制 Markdown 全文')
  } catch (e) {
    ElMessage.warning('浏览器不允许写入剪贴板')
  }
}

// ── 悬停预览 ─────────────────────────────────────────────
const hover = reactive({ visible: false, title: '', excerpt: '', meta: '', missing: false, x: 0, y: 0 })
let mouseX = 0
let mouseY = 0
let hoverTimer = null

function onMouseMove(e) {
  mouseX = e.clientX
  mouseY = e.clientY
  if (hover.visible) {
    hover.x = Math.min(mouseX + 14, window.innerWidth - 300)
    hover.y = Math.min(mouseY + 16, window.innerHeight - 150)
  }
}

async function onWikiHover({ title, missing }) {
  if (!title) return
  clearTimeout(hoverTimer)
  hoverTimer = setTimeout(async () => {
    hover.title = title
    hover.missing = !!missing
    hover.excerpt = ''
    hover.meta = ''
    hover.visible = true
    hover.x = Math.min(mouseX + 14, window.innerWidth - 300)
    hover.y = Math.min(mouseY + 16, window.innerHeight - 150)
    const pool = fullNotes.value.length ? fullNotes.value : notes.value
    const brief = pool.find(n => n.title === title || (n.aliases || []).includes(title))
    if (brief) {
      hover.excerpt = brief.excerpt || '（空白笔记）'
      hover.meta = [brief.category, ...(brief.tags || [])].filter(Boolean).join(' · ')
      return
    }
    if (missing) { hover.excerpt = '尚未创建这篇笔记，点击即可新建'; return }
    try {
      const d = (await request.get(`/api/learning/notes/${wikiIndex.value[title]}`)).data
      hover.excerpt = (d.content || '').replace(/[#>*`-]/g, '').slice(0, 120)
      hover.meta = d.category || ''
    } catch (e) { hover.excerpt = '加载失败' }
  }, 220)
}

function hideHover() {
  clearTimeout(hoverTimer)
  hover.visible = false
}

// ── 上传（粘贴 / 拖拽 / 工具栏） ─────────────────────────
async function onUploadFile(file) {
  if (!file) return
  const isImg = /^image\//.test(file.type || '')
  if (isImg && file.size <= 5 * 1024 * 1024) {
    try {
      const fd = new FormData()
      fd.append('file', file)
      const res = await request.post('/api/learning/upload', fd, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
      active.content += `\n![${res.data.name}](${res.data.url})\n`
      ElMessage.success('图片已插入')
    } catch (e) { /* 拦截器已提示 */ }
    return
  }
  if (!active.id) {
    ElMessage.warning('先保存笔记，再上传非图片附件')
    return
  }
  try {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('note_id', String(active.id))
    await request.post('/api/learning/attachments', fd, { timeout: 15 * 60 * 1000 })
    const d = (await request.get(`/api/learning/notes/${active.id}`)).data
    active.attachments = d.attachments || []
    ElMessage.success(`附件「${file.name}」已上传`)
  } catch (e) { /* 拦截器已提示 */ }
}

async function downloadAttachment(idx, a) {
  if (!active.id) return
  try {
    const res = await request.get(`/api/learning/attachments/${active.id}/${idx}/download`,
      { responseType: 'blob' })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(res.data)
    link.download = a.name || a.filename || 'download'
    link.click()
    URL.revokeObjectURL(link.href)
  } catch (e) { /* ignore */ }
}

async function removeAttachment(idx) {
  if (!active.id) return
  try {
    await request.delete(`/api/learning/attachments/${active.id}/${idx}`)
    active.attachments.splice(idx, 1)
    ElMessage.success('已删除附件')
  } catch (e) { /* ignore */ }
}

// ── 周期笔记 ─────────────────────────────────────────────
async function openPeriodic(period, dateStr = '') {
  if (!(await confirmLeave())) return
  periodicLoading.value = true
  try {
    const payload = { period }
    if (dateStr) payload.date = dateStr
    const res = await request.post('/api/learning/notes/daily', payload)
    await Promise.all([load(), refreshIndex()])
    await loadTagTree()
    const note = res.data.note
    fillActive(note)
    viewMode.value = 'split'
    if (!graphLoaded.value) loadGraph()
    await loadMentions()
    ElMessage.success(res.data.message || '已打开周期笔记')
  } catch (e) { /* 拦截器已提示 */ }
  periodicLoading.value = false
}

// ── v7.35 日历：月历上标出已有日报，点任意日期打开或创建当天笔记 ──
const calVisible = ref(false)
const calCursor = ref(new Date(new Date().getFullYear(), new Date().getMonth(), 1))
const pad2 = (n) => String(n).padStart(2, '0')
const calTitle = computed(() => `${calCursor.value.getFullYear()} 年 ${calCursor.value.getMonth() + 1} 月`)
const dailyDays = computed(() => {
  const set = new Set()
  const pool = fullNotes.value.length ? fullNotes.value : notes.value
  pool.forEach((n) => { if (/^\d{4}-\d{2}-\d{2}$/.test(n.title || '')) set.add(n.title) })
  return set
})
const calCells = computed(() => {
  const y = calCursor.value.getFullYear()
  const m = calCursor.value.getMonth()
  const offset = (new Date(y, m, 1).getDay() + 6) % 7      // 周一作为第一列
  const days = new Date(y, m + 1, 0).getDate()
  const now = new Date()
  const today = `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())}`
  const cells = []
  for (let i = 0; i < offset; i += 1) cells.push({ key: `blank-${i}`, day: 0 })
  for (let d = 1; d <= days; d += 1) {
    const ds = `${y}-${pad2(m + 1)}-${pad2(d)}`
    cells.push({ key: ds, day: d, has: dailyDays.value.has(ds), isToday: ds === today, isActive: active.title === ds })
  }
  return cells
})
function shiftMonth(delta) {
  calCursor.value = new Date(calCursor.value.getFullYear(), calCursor.value.getMonth() + delta, 1)
}
async function onCalPick(d) {
  if (!d || !d.day) return
  calVisible.value = false
  await openPeriodic('day', d.key)
}

// ── 导入 / 导出 ──────────────────────────────────────────
function pickMarkdown() { mdInput.value?.click() }

async function onMdChange(ev) {
  const file = ev.target.files?.[0]
  ev.target.value = ''
  if (!file) return
  if (file.size > 2 * 1024 * 1024) {
    ElMessage.error('Markdown 文件超过 2MB，请拆分后再导入')
    return
  }
  importing.value = true
  try {
    const text = await file.text()
    const first = (text.split('\n').find(l => l.trim()) || '')
    const title = first.startsWith('# ') ? '' : (file.name || '').replace(/\.[^.]+$/, '').slice(0, 200)
    const res = await request.post('/api/learning/notes/import', { content: text, title })
    ElMessage.success(res.data.message || '已导入')
    await Promise.all([load(), refreshIndex()])
    await loadTagTree()
    if (res.data.note) {
      fillActive(res.data.note)
      viewMode.value = 'split'
    }
  } catch (e) { /* 拦截器已提示 */ }
  importing.value = false
}

function downloadBlob(content, filename, mime) {
  const blob = new Blob([content], { type: mime })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = filename
  link.click()
  URL.revokeObjectURL(link.href)
}

async function exportNote() {
  if (!active.id) {
    ElMessage.warning('先保存笔记再导出')
    return
  }
  try {
    const res = await request.get(`/api/learning/notes/${active.id}/export.md`, { responseType: 'blob' })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(res.data)
    link.download = ((active.title || 'note').replace(/[\\/:*?"<>|\r\n]+/g, '_') || 'note') + '.md'
    link.click()
    URL.revokeObjectURL(link.href)
  } catch (e) { /* 拦截器已提示 */ }
}

function buildStandaloneHtml() {
  const body = previewEl.value && previewEl.value.querySelector('.md-body')
  const inner = body ? body.innerHTML : `<pre>${escapeHtml(stripFrontmatter(active.content))}</pre>`
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8" />
<title>${escapeHtml(active.title || '笔记')}</title>
<style>
  body { max-width: 820px; margin: 40px auto; padding: 0 20px; color: #1e293b;
    font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; line-height: 1.75; }
  h1,h2,h3,h4 { line-height: 1.4; } h1 { font-size: 1.6em; } h2 { font-size: 1.3em; }
  img { max-width: 100%; border-radius: 8px; }
  blockquote { margin: 8px 0; padding: 6px 12px; border-left: 3px solid #cbd5e1;
    background: #f8fafc; color: #475569; }
  table { border-collapse: collapse; width: 100%; }
  th, td { border: 1px solid #cbd5e1; padding: 6px 10px; text-align: left; }
  th { background: #f1f5f9; }
  pre { background: #f1f5f9; padding: 12px; border-radius: 8px; overflow-x: auto; }
  code { background: #f1f5f9; padding: 1px 5px; border-radius: 3px; }
  .wiki-link { color: #0891b2; }
  .callout { margin: 10px 0; border-left: 4px solid #06b6d4; border-radius: 6px;
    background: rgba(6,182,212,.08); padding: 8px 12px; }
  .callout-title { font-weight: 700; }
</style></head><body><h1>${escapeHtml(active.title || '笔记')}</h1>${inner}</body></html>`
}

function escapeHtml(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

function exportHtml() {
  if (!hasActive.value) return
  downloadBlob(buildStandaloneHtml(),
    ((active.title || 'note').replace(/[\\/:*?"<>|\r\n]+/g, '_') || 'note') + '.html',
    'text/html;charset=utf-8')
}

function printPdf() {
  if (!hasActive.value) return
  const win = window.open('', '_blank')
  if (!win) { ElMessage.warning('浏览器拦截了新窗口，请允许弹窗后重试'); return }
  win.document.write(buildStandaloneHtml())
  win.document.close()
  win.onload = () => { win.focus(); win.print() }
}

// ── 模板 ─────────────────────────────────────────────────
const templates = ref(listTemplates())
const tplVisible = ref(false)
const tplName = ref('')

function openTemplates() {
  templates.value = listTemplates()
  tplName.value = active.title || ''
  tplVisible.value = true
}

async function applyTemplate(t) {
  if (!t) return
  if (!hasActive.value) newDraft()
  if ((active.content || '').trim() && !active.draft) {
    try {
      await ElMessageBox.confirm('套用模板会替换当前正文（未保存的修改会丢）。继续？', '确认套用模板')
    } catch (e) { return }
  }
  active.content = renderTemplate(t.content, { title: active.title })
  if (!active.title) active.title = t.name
  viewMode.value = 'write'
  tplVisible.value = false
  ElMessage.success(`已套用模板「${t.name}」`)
}

function saveCurrentAsTemplate() {
  const name = (tplName.value || active.title || '').trim()
  if (!name) { ElMessage.warning('给模板起个名字'); return }
  const ret = saveTemplate({ name, content: active.content })
  if (ret.ok) ElMessage.success(ret.message)
  else ElMessage.error(ret.message)
  templates.value = listTemplates()
}

function deleteTemplate(t) {
  removeTemplate(t.id)
  templates.value = listTemplates()
  ElMessage.success(`已删除模板「${t.name}」`)
}

function onMoreCommand(cmd) {
  if (cmd === 'tpl') openTemplates()
  else if (cmd === 'export-md') exportNote()
  else if (cmd === 'copy-md') copyMarkdown()
  else if (cmd === 'export-html') exportHtml()
  else if (cmd === 'print') printPdf()
  else if (cmd === 'share') openShare()
  else if (cmd === 'delete') removeActive()
}

// ── 分享到社区 ───────────────────────────────────────────
const shareVisible = ref(false)
const sharing = ref(false)
const shareTarget = ref('post')
const shareAnonymous = ref(true)
const canSharePost = computed(() => !active.share_post_id)
const canShareMoment = computed(() => !active.share_moment_id)
const shareBlocked = computed(() => !canSharePost.value && !canShareMoment.value)

function openShare() {
  if (!active.id) { ElMessage.warning('先保存笔记再发布'); return }
  if (!(active.content || '').trim()) { ElMessage.warning('空白笔记先写点内容再发布'); return }
  shareTarget.value = canSharePost.value ? 'post' : 'moment'
  shareAnonymous.value = true
  shareVisible.value = true
}

async function doShare() {
  if (shareBlocked.value) return
  if (shareTarget.value === 'post' && !canSharePost.value) shareTarget.value = 'moment'
  if (shareTarget.value === 'moment' && !canShareMoment.value) shareTarget.value = 'post'
  sharing.value = true
  try {
    const res = await request.post(`/api/learning/notes/${active.id}/share`,
      { target: shareTarget.value, anonymous: shareAnonymous.value })
    ElMessage.success(res.data.existed ? '这篇笔记已经发布过了'
      : (shareTarget.value === 'moment' ? '已发布为社区动态' : '已分享到社区中心'))
    if (res.data.post_id) active.share_post_id = res.data.post_id
    if (res.data.moment_id) active.share_moment_id = res.data.moment_id
    active.is_public = true
    shareVisible.value = false
    await load()
  } catch (e) { /* 拦截器已提示 */ }
  sharing.value = false
}

// ── 即问即讲 ─────────────────────────────────────────────
const explainVisible = ref(false)
const explainTopic = ref('')
const explainLoading = ref(false)
const explainTip = ref('')
const currentCard = ref(null)
const cards = ref([])
const toNoteLoading = ref(false)

async function loadCards() {
  try {
    const res = await request.get('/api/learning/explain/list')
    cards.value = res.data.items || []
  } catch (e) { /* ignore */ }
}

async function generateCard() {
  const topic = explainTopic.value.trim()
  if (!topic) return
  explainLoading.value = true
  explainTip.value = ''
  try {
    const res = await request.post('/api/learning/explain', { topic })
    currentCard.value = res.data.card
    if (res.data.source === 'rule') explainTip.value = 'AI 服务暂不可用，本卡片为系统框架提示，稍后可重新生成'
    await loadCards()
  } catch (e) {
    explainTip.value = '讲解卡生成失败，请稍后重试'
  }
  explainLoading.value = false
}

async function cardToNote(card) {
  toNoteLoading.value = true
  try {
    const res = await request.post(`/api/learning/explain/${card.id}/to-note`)
    ElMessage.success('已转存为笔记')
    explainVisible.value = false
    await Promise.all([load(), refreshIndex()])
    await loadTagTree()
    if (res.data.note) {
      fillActive(res.data.note)
      viewMode.value = 'split'
    }
  } catch (e) { /* ignore */ }
  toNoteLoading.value = false
}

async function removeCard(cid) {
  try {
    await request.delete(`/api/learning/explain/${cid}`)
    if (currentCard.value?.id === cid) currentCard.value = null
    await loadCards()
  } catch (e) { /* ignore */ }
}

// ── 快速打开 / 命令面板 ──────────────────────────────────
const pickerVisible = ref(false)
const pickerMode = ref('note')
const pickerKey = ref('')
const pickerIdx = ref(0)
const pickerInputEl = ref(null)

const COMMANDS = [
  { id: 'cmd-new', title: '新建笔记', hint: '开一篇空白笔记', act: () => newDraft() },
  { id: 'cmd-save', title: '保存当前笔记', hint: 'Ctrl+S', act: () => saveActive() },
  { id: 'cmd-daily', title: '今日笔记', hint: '按上海日历日 get-or-create', act: () => openPeriodic('day') },
  { id: 'cmd-weekly', title: '本周周记', hint: '按 ISO 周 get-or-create', act: () => openPeriodic('week') },
  { id: 'cmd-monthly', title: '本月月记', hint: '按自然月 get-or-create', act: () => openPeriodic('month') },
  { id: 'cmd-tpl', title: '笔记模板', hint: '套用 / 保存模板', act: openTemplates },
  { id: 'cmd-import', title: '导入 Markdown 文件', hint: '读 .md 建一篇新笔记', act: pickMarkdown },
  { id: 'cmd-graph', title: '打开笔记图谱', hint: '看双链织成的网', act: openGraphView },
  { id: 'cmd-explain', title: '即问即讲', hint: '让 AI 讲一个知识点并转存', act: () => { explainVisible.value = true; loadCards() } },
]

const pickerHits = computed(() => {
  const q = pickerKey.value.trim().toLowerCase()
  if (pickerMode.value === 'cmd') {
    return COMMANDS
      .filter(c => !q || c.title.toLowerCase().includes(q) || c.hint.toLowerCase().includes(q))
      .map(c => ({ id: c.id, title: c.title, excerpt: c.hint, cmd: c }))
  }
  const pool = fullNotes.value.length ? fullNotes.value : notes.value
  if (!q) return pool.slice(0, 12)
  return pool.filter(n => (n.title || '').toLowerCase().includes(q)
      || (n.excerpt || '').toLowerCase().includes(q)
      || (n.aliases || []).some(a => String(a).toLowerCase().includes(q)))
    .slice(0, 12)
})

watch(pickerKey, () => { pickerIdx.value = 0 })

function openPicker(mode) {
  pickerMode.value = mode
  pickerKey.value = ''
  pickerIdx.value = 0
  pickerVisible.value = true
}
function openQuickPicker() { openPicker('note') }
function focusPicker() {
  nextTick(() => pickerInputEl.value && pickerInputEl.value.focus && pickerInputEl.value.focus())
}
function movePick(d) {
  const n = pickerHits.value.length
  if (!n) return
  pickerIdx.value = (pickerIdx.value + d + n) % n
}
function pickFirst() {
  const hit = pickerHits.value[pickerIdx.value] || pickerHits.value[0]
  if (!hit) return
  if (hit.cmd) { pickerVisible.value = false; hit.cmd.act(); return }
  openById(hit.id)
}

function onGlobalKey(e) {
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return
  const k = (e.key || '').toLowerCase()
  if (k === 'o') { e.preventDefault(); openPicker('note') }
  else if (k === 'p') { e.preventDefault(); openPicker('cmd') }
  else if (k === 'd') { e.preventDefault(); openPeriodic('day') }
  else if (k === 's') { e.preventDefault(); saveActive() }
  else if (k === 'n') { e.preventDefault(); newDraft() }
}

onMounted(async () => {
  window.addEventListener('keydown', onGlobalKey)
  window.addEventListener('mousemove', onMouseMove)
  // v7.54：资料库页的「全域检索」跳过来要停在同一个词上，否则搜索结果点进去
  // 变成整份笔记列表。必须先灌搜索框再 load（顺序反过来会闪回全部）
  const q = String(route.query.q || '').trim()
  if (q) searchKey.value = q
  await Promise.all([load(), loadTagTree()])
  await refreshIndex()
  // v7.35 续接上次：优先恢复上次打开的笔记，找不到再退回首篇
  const pool = fullNotes.value.length ? fullNotes.value : notes.value
  const last = Number(wsPrefs.lastNoteId)
  const resume = last ? pool.find(n => n.id === last) : null
  if (!hasActive.value && resume) selectNote(resume)
  else if (!hasActive.value && notes.value.length) selectNote(notes.value[0])
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKey)
  window.removeEventListener('mousemove', onMouseMove)
  hideHover()
})
</script>

<style scoped>
.study-notes {
  padding: 14px 20px 20px;
  height: calc(100vh - 108px);
  min-height: 560px;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
}
.ws-header { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 12px; flex-shrink: 0; }
.page-title { font-size: 24px; font-weight: 700; margin: 0 0 4px; color: var(--text-primary); }
.page-subtitle { font-size: 13px; color: var(--text-muted); margin: 0; }
.header-actions { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }

.ws-body { flex: 1; display: flex; gap: 12px; min-height: 0; }

/* v7.59 拖动条：6px 竖条，hover/拖动时高亮；gap 由 grip 自身吸收，故两侧栏不另计 */
.col-grip { width: 6px; flex-shrink: 0; cursor: col-resize; border-radius: 3px;
  background: transparent; transition: background .15s; align-self: stretch; }
.col-grip:hover, .col-grip:active { background: var(--el-color-primary-light-7, #c6e2ff); }

/* 左栏 */
.ws-left {
  width: 268px; flex-shrink: 0; display: flex; flex-direction: column; gap: 8px;
  border-right: 1px solid var(--border-color); padding-right: 12px; min-height: 0;
}
.left-search { display: flex; flex-direction: column; gap: 4px; }
.search-help { font-size: 11px; color: var(--text-muted); line-height: 1.5; }
.left-quick { display: flex; flex-wrap: wrap; gap: 6px; }
.left-sec { border-top: 1px solid var(--border-color); padding-top: 6px; }
.left-sec.grow { flex: 1; display: flex; flex-direction: column; min-height: 0; }
.sec-head {
  display: flex; justify-content: space-between; align-items: center; cursor: pointer;
  font-size: 12px; font-weight: 600; color: var(--text-muted); padding: 4px 2px;
}
.sec-right { display: inline-flex; align-items: center; gap: 4px; cursor: default; }
.sec-arrow { transition: transform .2s; font-size: 12px; }
.sec-arrow.open { transform: rotate(180deg); }
.bookmark-list { max-height: 140px; overflow: auto; }
.bm-item { font-size: 13px; padding: 4px 8px; border-radius: 6px; cursor: pointer;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bm-item:hover, .bm-item.active { background: rgba(6, 182, 212, .1); color: #0891b2; }
.tag-tree { max-height: 190px; overflow: auto; }
.tag-tree :deep(.el-tree-node__content) { height: 24px; }
.tag-name { font-size: 12px; }
.tag-count { margin-left: 8px; font-size: 11px; color: var(--text-muted); }
.note-list { flex: 1; overflow: auto; margin-top: 2px; }
.note-item { padding: 7px 9px; border-radius: 8px; cursor: pointer; border: 1px solid transparent; }
.note-item:hover { background: rgba(6, 182, 212, .07); }
.note-item.active { background: rgba(6, 182, 212, .12); border-color: rgba(6, 182, 212, .35); }
.note-item.pinned .ni-title { color: #b45309; }
.ni-top { display: flex; align-items: center; gap: 5px; }
.ni-pin { color: #f59e0b; font-size: 12px; flex-shrink: 0; }
.ni-title { flex: 1; font-size: 13px; font-weight: 600; color: var(--text-primary);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ni-star { font-size: 13px; color: #cbd5e1; }
.ni-star:hover { color: #f59e0b; }
.ni-star.on { color: #f59e0b; }
.ni-ex { font-size: 12px; color: var(--text-muted); margin-top: 2px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ni-meta { display: flex; gap: 6px; align-items: center; margin-top: 3px; font-size: 11px; color: var(--text-muted); }
.ni-cat { background: rgba(6, 182, 212, .1); color: #0e7490; border-radius: 4px; padding: 0 4px; }
.ni-tag { color: #0891b2; }
.ni-time { margin-left: auto; }
.empty-tip { font-size: 12px; color: var(--text-muted); padding: 6px 2px; margin: 0; }
.list-empty { text-align: center; padding-top: 20px; }

/* 中栏 */
.ws-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 6px; }
.main-head { display: flex; align-items: center; gap: 8px; }
.title-input :deep(.el-input__inner) { font-size: 18px; font-weight: 700; }
.main-tools { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
.dirty-dot { font-size: 12px; color: #f59e0b; }
.main-sub { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; color: var(--text-muted); }
.sub-words { margin-left: auto; }
.sub-time { color: var(--text-muted); }
.main-edit { flex: 1; display: flex; gap: 12px; min-height: 0; }
.pane-edit, .pane-preview {
  flex: 1; min-width: 0; overflow: auto; border: 1px solid var(--border-color);
  border-radius: 10px; padding: 12px 14px; background: var(--bg-card);
}
.pane-edit :deep(.md-field) { height: 100%; }
.pane-edit :deep(textarea) { font-family: "SFMono-Regular", Consolas, "Liberation Mono", monospace; }
.main-edit.mode-write .pane-edit, .main-edit.mode-preview .pane-preview { flex: 1 1 100%; }
.main-edit.mode-split .pane-edit, .main-edit.mode-split .pane-preview { flex: 1 1 50%; }
.main-attach { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; font-size: 12px;
  color: var(--text-muted); flex-shrink: 0; }
.attach-label { color: var(--text-muted); }
.att-link { color: #0891b2; cursor: pointer; }
.att-link:hover { text-decoration: underline; }
.main-empty { flex: 1; display: flex; align-items: center; justify-content: center; }

/* 右栏 */
.ws-right {
  width: 288px; flex-shrink: 0; border-left: 1px solid var(--border-color);
  padding-left: 12px; min-height: 0; display: flex; flex-direction: column;
}
.right-tabs { flex: 1; display: flex; flex-direction: column; min-height: 0; }
.right-tabs :deep(.el-tabs__header) { margin-bottom: 8px; }
.right-tabs :deep(.el-tabs__content) { flex: 1; overflow: auto; }
.prop-group { margin-bottom: 12px; }
.prop-label { font-size: 12px; color: var(--text-muted); margin-bottom: 4px; }
.alias-list { display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 4px; }
.alias-add { margin-top: 4px; }
.prop-switch { display: flex; align-items: center; gap: 8px; font-size: 13px; margin-bottom: 6px; color: var(--text-primary); }
.prop-row { display: flex; align-items: center; gap: 6px; margin-bottom: 4px; }
.prop-key { width: 34%; font-size: 12px; color: #0e7490; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; }
.prop-val { flex: 1; }
.new-prop { margin-top: 6px; }
.prop-stat { font-size: 12px; color: var(--text-muted); line-height: 1.8; border-top: 1px dashed var(--border-color); padding-top: 8px; }
.outline-list { display: flex; flex-direction: column; gap: 2px; }
.outline-item { font-size: 13px; color: #0891b2; cursor: pointer; padding: 2px 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.outline-item:hover { text-decoration: underline; }
.outline-item.lv1 { font-weight: 700; font-size: 14px; }
.outline-item.lv2 { font-weight: 600; }
.outline-item.lv3 { padding-left: 10px; }
.outline-item.lv4, .outline-item.lv5, .outline-item.lv6 { padding-left: 20px; opacity: .85; }
.bl-group { margin-bottom: 14px; }
.bl-head { font-size: 12px; font-weight: 600; color: var(--text-muted); margin-bottom: 4px; }
.bl-item { display: flex; flex-direction: column; gap: 1px; padding: 4px 6px; border-radius: 6px; cursor: pointer; }
.bl-item:hover { background: rgba(6, 182, 212, .08); }
.bl-item.missing .bl-title { color: #b45309; }
.bl-title { font-size: 13px; color: #0891b2; }
.bl-sub { font-size: 11px; color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mention-item { padding: 5px 6px; border-radius: 6px; }
.mention-item:hover { background: rgba(6, 182, 212, .06); }
.mention-snip { display: block; font-size: 11px; color: var(--text-muted); margin: 2px 0; line-height: 1.5; }
.local-tip { font-size: 11px; color: var(--text-muted); margin-bottom: 6px; }
.local-graph { width: 100%; height: 240px; border: 1px solid var(--border-color);
  border-radius: 8px; background: var(--bg-card); }

/* 悬停预览 */
.hover-card {
  position: fixed; z-index: 3000; width: 280px; padding: 10px 12px; pointer-events: none;
  background: var(--bg-card, #fff); border: 1px solid rgba(6, 182, 212, .35);
  border-radius: 10px; box-shadow: 0 8px 24px rgba(15, 23, 42, .16);
}
.hc-title { font-size: 13px; font-weight: 700; color: var(--text-primary); margin-bottom: 4px; }
.hc-body { font-size: 12px; color: var(--text-muted); line-height: 1.6; max-height: 108px; overflow: hidden; }
.hc-meta { margin-top: 4px; font-size: 11px; color: #0891b2; }

/* 模板与通用 */
.tpl-list { max-height: 320px; overflow: auto; margin-bottom: 12px; }
.tpl-row { display: flex; align-items: center; justify-content: space-between; padding: 6px 4px;
  border-bottom: 1px dashed var(--border-color); }
.tpl-name { font-size: 13px; color: var(--text-primary); }
.tpl-custom { font-size: 11px; color: var(--text-muted); }
.tpl-save { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.tpl-tip { font-size: 12px; color: var(--text-muted); margin: 8px 0 0; }
.explain-row { display: flex; gap: 10px; margin-bottom: 10px; }
.explain-tip { font-size: 12px; color: #f59e0b; margin-bottom: 10px; }
.explain-card-box { background: rgba(6, 182, 212, 0.05); border: 1px solid rgba(6, 182, 212, 0.25);
  border-radius: 12px; padding: 16px 18px; margin-bottom: 14px; }
.explain-card-title { font-size: 15px; font-weight: 700; color: var(--text-primary); margin-bottom: 8px; }
.explain-card-content { font-size: 13px; line-height: 1.8; color: var(--text-primary); white-space: pre-wrap; margin-bottom: 12px; }
.history-cards { border-top: 1px solid var(--border-color); padding-top: 10px; }
.history-label { font-size: 12px; color: var(--text-muted); margin-bottom: 6px; }
.history-card-item { display: flex; align-items: center; gap: 8px; padding: 5px 4px; font-size: 13px; }
.hc-topic { flex: 1; color: var(--text-primary); cursor: pointer; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hc-topic:hover { color: #0891b2; }
.hc-time { font-size: 11px; color: var(--text-muted); }
.share-targets { display: flex; flex-direction: column; gap: 10px; align-items: flex-start; margin-bottom: 14px; }
.share-row { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.share-label { font-size: 13px; color: var(--text-muted); }
.share-tip { font-size: 12px; color: var(--text-muted); margin: 0; }
.share-done { display: flex; flex-direction: column; gap: 8px; }
.share-done-text { margin: 0; font-size: 13px; color: var(--text-primary); }
.graph-tip { font-size: 12px; color: var(--text-muted); margin-bottom: 8px; }
.graph-canvas { width: 100%; height: 460px; border: 1px solid var(--border-color);
  border-radius: 8px; background: var(--bg-card); }
.graph-missing { margin-top: 10px; font-size: 12px; color: var(--text-muted); }
.missing-label { margin-right: 6px; }
.missing-tag { cursor: pointer; margin: 2px 4px 2px 0; }
.picker-dialog :deep(.el-dialog__body) { padding-top: 0; }
.picker-list { margin-top: 10px; max-height: 320px; overflow: auto; }
.picker-item { display: flex; flex-direction: column; gap: 2px; padding: 7px 10px; border-radius: 6px; cursor: pointer; }
.picker-item.active { background: rgba(6, 182, 212, .12); }
.pk-title { font-size: 14px; color: var(--text-primary); }
.pk-sub { font-size: 12px; color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.picker-empty { padding: 16px 10px; font-size: 13px; color: var(--text-muted); text-align: center; }

/* v7.35 日历 / 字号 / 反链计数 / 大纲复制 */
.cal-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; }
.cal-title { font-size: 13px; font-weight: 600; color: var(--text-primary); }
.cal-grid { display: grid; grid-template-columns: repeat(7, 1fr); gap: 3px; }
.cal-wd { text-align: center; font-size: 11px; color: var(--text-muted); padding: 2px 0; }
.cal-cell {
  position: relative; text-align: center; font-size: 12px; line-height: 24px; height: 24px;
  border-radius: 6px; cursor: pointer; color: var(--text-primary);
}
.cal-cell:hover { background: rgba(6, 182, 212, .12); }
.cal-cell.blank { cursor: default; }
.cal-cell.blank:hover { background: transparent; }
.cal-cell.today { outline: 1px solid rgba(6, 182, 212, .6); }
.cal-cell.has::after {
  content: ''; position: absolute; left: 50%; bottom: 2px; width: 4px; height: 4px;
  margin-left: -2px; border-radius: 50%; background: #06b6d4;
}
.cal-cell.active { background: rgba(6, 182, 212, .2); font-weight: 700; }
.cal-tip { margin: 8px 0 0; font-size: 11px; color: var(--text-muted); line-height: 1.5; }
.sub-zoom { display: inline-flex; align-items: center; gap: 2px; }
.zoom-val { font-size: 11px; color: var(--text-muted); min-width: 34px; text-align: center; }
.ni-back { color: #0891b2; }
.outline-row { display: flex; align-items: center; gap: 4px; }
.outline-row .outline-item { flex: 1; min-width: 0; }
.outline-copy { font-size: 12px; color: var(--text-muted); cursor: pointer; flex-shrink: 0; }
.outline-copy:hover { color: #0891b2; }
</style>
