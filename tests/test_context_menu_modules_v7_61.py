# -*- coding: utf-8 -*-
"""v7.61 静态门：「为学空间」六大模块 12 页右键菜单接线。

用户要求：整个「为学空间」六大模块（在线考试/作业/竞赛/悬赏/自我学习/成绩册）
核心列表页全部加入鼠标右键功能菜单，动作 100% 复用各页既有函数，零新接口。

每页三条断言：
  1) 从 ../utils/contextMenu 导入 openMenu（全局单例菜单，v7.59 建立）
  2) 卡片绑 @contextmenu.prevent 或 el-table 绑 @row-contextmenu
  3) 菜单函数存在且调用 openMenu(e/event, ...）

用 git show 验牙：接线前基线（BASE 钉死 v7.57 提交）里各页菜单函数名全 0（本版新增），
不是「改不改都绿」。不能用浮动 HEAD——代码提交推送后 CI 的 HEAD 已含新接线，
对 HEAD 反向验牙必红（CI run #42/#43 即此根因），故钉死历史 commit。
"""
import os
import re
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIEWS = os.path.join(ROOT, 'frontend', 'src', 'views')
# v7.57 提交：v7.58～v7.63 接线前最后一个提交点，验牙基线钉死于此
BASE = '5dff3d6'

# (文件, 绑定标记, 菜单函数名)
PAGES = [
    ('ExamDashboard.vue', '@contextmenu.prevent="examMenu($event, exam)"', 'examMenu'),
    ('QuestionList.vue', '@contextmenu.prevent="qMenu($event, q)"', 'qMenu'),
    ('HomeworkManage.vue', '@row-contextmenu="hwRowMenu"', 'hwRowMenu'),
    ('HomeworkStudent.vue', '@contextmenu.prevent="hwMenu($event, hw)"', 'hwMenu'),
    ('CompetitionPlaza.vue', '@contextmenu.prevent="compMenu($event, comp)"', 'compMenu'),
    ('CompetitionManage.vue', '@contextmenu.prevent="compMenu($event, comp)"', 'compMenu'),
    ('BountyPlaza.vue', '@contextmenu.prevent="bountyMenu($event, b)"', 'bountyMenu'),
    ('MyKnowledge.vue', '@contextmenu.prevent="kpMenu($event, kp)"', 'kpMenu'),
    ('WrongNotebook.vue', '@contextmenu.prevent="wrongMenu($event, rec)"', 'wrongMenu'),
    ('StudyPlan.vue', '@contextmenu.prevent="planMenu($event, p)"', 'planMenu'),
    ('StudyInsights.vue', '@contextmenu.prevent="insMenu($event, i)"', 'insMenu'),
    ('CourseGradebook.vue', '@row-contextmenu="schemeMenu"', 'schemeMenu'),
]


def _src(name):
    with open(os.path.join(VIEWS, name), encoding='utf-8') as f:
        return f.read()


def _head(name):
    old = subprocess.run(['git', 'show', f'{BASE}:frontend/src/views/{name}'],
                         cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if old.returncode != 0:
        pytest.skip(f'基线 {BASE} 不可达（浅克隆环境），跳过反向验牙')
    return old.stdout


@pytest.mark.parametrize('name,binding,fn', PAGES)
def test_menu_wired(name, binding, fn):
    src = _src(name)
    assert "import { openMenu } from '../utils/contextMenu'" in src, f'{name} 未导入 openMenu'
    assert binding in src, f'{name} 未绑定右键事件 {binding}'
    m = re.search(rf'(?:async\s+)?(?:function\s+{fn}\s*\(|const\s+{fn}\s*=)', src)
    assert m, f'{name} 缺菜单函数 {fn}'
    # 菜单函数体内（至下一个顶层定义为止）必须调 openMenu
    tail = src[m.end():]
    nxt = re.search(r'\n(?:async )?(?:function|const)\s+\w+', tail)
    body = tail[:nxt.start()] if nxt else tail[:800]
    assert 'openMenu(' in body, f'{name} 的 {fn} 未调用 openMenu'


@pytest.mark.parametrize('name,binding,fn', PAGES)
def test_head_baseline_red(name, binding, fn):
    """验牙：接线前基线旧码里绑定标记与菜单函数名均不存在，本门改前必红。"""
    old = _head(name)
    assert binding not in old, f'{name} 的基线码竟已有该绑定，验牙失效'
    assert not re.search(rf'(?:async\s+)?(?:function\s+{fn}\s*\(|const\s+{fn}\s*=)', old), f'{name} 的基线码竟已有 {fn}，验牙失效'
