# -*- coding: utf-8 -*-
"""v7.63 静态门：右键菜单补删除功能（用户截图指认 MyKnowledge KP 卡菜单无删除）。

范围取证结论（14 个接线页中 10 页本就有删除项，缺口 4 页）：
  - MyKnowledge.kpMenu    → 补「删除本知识点资料」：删本人挂在该 KP 下的资料
    （KnowledgePoint 是共享主数据不可删；走现成 GET /materials?knowledge_point_id=
     拉全量 id + POST /materials/batch action=delete，50 条一组避 DATA_WRITE 限流）
  - BountyPlaza.bountyMenu → 补「删除悬赏」：仅发布者本人（b.publisher_id ===
    auth.user?.id），与 BountyDetail 页内删除同一 DELETE /bounties/<id> 与文案
  - CompetitionPlaza / HomeworkStudent 不加：删除语义不在参与侧页面，
    已分别由 CompetitionManage / HomeworkManage 的菜单覆盖（如实登记）

用 git show 验牙：基线钉在接线前最后一个提交点（BASE），上述新字符串全不存在，改前必红。
注意：不能用浮动 HEAD——本分支代码提交推送后 CI 的 HEAD 已含新接线，
对 HEAD 反向验牙必红（CI run #42/#43 即此根因），故钉死历史 commit。
"""
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIEWS = os.path.join(ROOT, 'frontend', 'src', 'views')
# v7.57 提交：v7.58～v7.63 接线前最后一个提交点，验牙基线钉死于此
BASE = '5dff3d6'

MK_NEW = [
    "import { ElMessage, ElMessageBox } from 'element-plus'",
    "{ label: '删除本知识点资料', icon: 'Delete', danger: true, divided: true,"
    " onClick: () => delKpMaterials(kp) }",
    'async function delKpMaterials(kp)',
    "ElMessage.info('该知识点下没有你的资料')",
    "{ action: 'delete', ids: ids.slice(i, i + 50) }",
]
BP_NEW = [
    "if (b.publisher_id === auth.user?.id)",
    "{ label: '删除悬赏', icon: 'Delete', danger: true, divided: true,"
    " onClick: () => delBounty(b) }",
    'const delBounty = async (b) =>',
    'await request.delete(`/api/bounties/${b.id}`)',
]


def _read(name):
    with open(os.path.join(VIEWS, name), encoding='utf-8') as f:
        return f.read()


def _head(name):
    old = subprocess.run(['git', 'show', f'{BASE}:frontend/src/views/{name}'],
                         cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if old.returncode != 0:
        pytest.skip(f'基线 {BASE} 不可达（浅克隆环境），跳过反向验牙')
    return old.stdout


def test_myknowledge_kp_menu_delete_wired():
    src = _read('MyKnowledge.vue')
    for s in MK_NEW:
        assert s in src, f'MyKnowledge.vue 缺接线：{s}'


def test_bountyplaza_menu_delete_wired():
    src = _read('BountyPlaza.vue')
    for s in BP_NEW:
        assert s in src, f'BountyPlaza.vue 缺接线：{s}'


def test_head_baseline_red():
    """验牙：接线前基线旧码里没有这些删除接线，本门改前必红。"""
    mk = _head('MyKnowledge.vue')
    for s in MK_NEW:
        assert s not in mk, f'MyKnowledge.vue 的基线码竟已有 {s}，验牙失效'
    bp = _head('BountyPlaza.vue')
    for s in BP_NEW:
        assert s not in bp, f'BountyPlaza.vue 的基线码竟已有 {s}，验牙失效'
