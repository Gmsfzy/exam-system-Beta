# -*- coding: utf-8 -*-
"""
v7.59 全局右键菜单 + 面板拖动调宽 —— 前端接线静态门

本轮是纯前端能力（零后端接口、零迁移、零新表），故全部为静态门：
钉住「组件/工具存在并导出正确符号」「两页都真的接上了右键菜单与拖动条」
「资料树默认展开」，防止接线漏挂或后续被回退。只扫非注释行——注释里如实
写了旧版命名，扫全文会误伤。
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _src(*parts):
    return os.path.join(ROOT, 'frontend', 'src', *parts)


def _code(path):
    """读文件并剥掉整行注释（//、/*、*、<!-- -->），避免注释里的字符串误命中断言"""
    keep = []
    for line in open(path, encoding='utf-8').read().splitlines():
        s = line.strip()
        if s.startswith('//') or s.startswith('/*') or s.startswith('*') \
                or s.startswith('<!--') or (s.startswith('<') and '-->' in s):
            continue
        keep.append(line)
    return '\n'.join(keep)


class TestGlobalWiring:
    """整站单例：菜单渲染层挂在 App.vue，状态与拖动工具各自导出正确符号"""

    def test_context_menu_store_exports(self):
        text = _code(_src('utils', 'contextMenu.js'))
        assert 'export function openMenu' in text
        assert 'export function closeMenu' in text
        assert 'export const menuState' in text

    def test_context_menu_component_teleports(self):
        text = _code(_src('components', 'ContextMenu.vue'))
        assert '<Teleport to="body">' in text, '菜单必须挂 body，否则被父级 overflow/transform 裁掉'
        assert 'class="ctx-menu"' in text
        assert 'function iconOf' in text, '图标按名解析（字符串 icon → Element Plus 组件）'

    def test_app_mounts_context_menu_once(self):
        text = _code(_src('App.vue'))
        assert 'import ContextMenu' in text
        assert '<ContextMenu />' in text, '整站只挂一份，逐页各挂会重复渲染/事件打架'

    def test_resizable_util_persists_width(self):
        text = _code(_src('utils', 'useResizable.js'))
        assert 'export function useResizable' in text
        assert 'localStorage.setItem(storageKey' in text, '拖动后的宽度必须记本机'
        assert "cursor = 'col-resize'" in text


class TestNotesWiring:
    """学习笔记页：三栏可拖 + 笔记列表右键菜单"""

    def test_note_item_has_contextmenu(self):
        text = _code(_src('views', 'StudyNotes.vue'))
        assert '@contextmenu.prevent="noteMenu($event, n)"' in text, \
            '右键必须 prevent 掉浏览器原生菜单，否则弹的是系统菜单'
        assert 'function noteMenu' in text
        assert "import { openMenu }" in text
        # 菜单项覆盖用户点名的删除/复制/导出
        assert "'复制 Markdown'" in text
        assert "'导出 .md'" in text
        assert "'删除'" in text

    def test_notes_three_col_resizable(self):
        text = _code(_src('views', 'StudyNotes.vue'))
        assert "useResizable('notes_cols'" in text
        assert "key: 'left'" in text and "key: 'right'" in text
        assert '@mousedown="startDrag(' in text
        assert 'class="col-grip"' in text
        assert "widths.left + 'px'" in text and "widths.right + 'px'" in text


class TestMaterialsWiring:
    """资料库页：面板可拖 + 卡片右键菜单 + 索引树默认展开（以知识点为主索引）"""

    def test_mat_card_has_contextmenu(self):
        text = _code(_src('views', 'MaterialLibrary.vue'))
        assert '@contextmenu.prevent="matMenu($event, m)"' in text
        assert 'function matMenu' in text
        assert "import { openMenu }" in text
        assert "'复制标题'" in text and "'删除'" in text
        # 删除走右键时补一道 confirm（卡片按钮原本靠 el-popconfirm，菜单没有那组件）
        assert 'removeMaterialConfirm' in text

    def test_materials_panels_resizable(self):
        text = _code(_src('views', 'MaterialLibrary.vue'))
        assert "useResizable('materials_cols'" in text
        assert "key: 'folder'" in text and "key: 'reader'" in text
        assert 'class="col-grip"' in text
        assert "colW.folder + 'px'" in text and "colW.reader + 'px'" in text

    def test_tree_expanded_by_default(self):
        """用户要「以知识点为主索引」：进页即四级全展开，不必连点三下箭头才见 KP"""
        text = _code(_src('views', 'MaterialLibrary.vue'))
        assert 'function expandAllTree' in text
        assert 'treeExpandedOnce' in text, '只在首次进页自动展开，之后保留用户手动折叠态'
        assert 'expandAllTree(); treeExpandedOnce = true' in text
        # 阅读面板改固定宽（inline 控制），不能再有会盖住宽度的 flex-grow
        assert 'flex: 1.25' not in text, 'reader-panel 已改固定可拖宽，不能再留 flex-grow'
