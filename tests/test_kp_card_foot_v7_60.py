# -*- coding: utf-8 -*-
"""v7.60 静态门：「我的知识库」卡片脚部溢出修复。

用户截图反馈：卡片底部按钮整排挤出卡片外（「编辑笔记」被裁）、
左侧「尚未学习」被压成竖排一字一行。
修法全部在 MyKnowledge.vue 的 <style scoped> 里：
  .kp-foot 单行 space-between → flex-direction: column（时间一行、按钮一行）
  .kp-acts 补 flex-wrap: wrap（窄卡自动折行兜底）
  :deep(.el-button) margin-left 归零（EP 相邻按钮默认 12px 是溢出主力）
  .kp-time 补 white-space: nowrap（不再被挤成竖排）

断言只扫 CSS 段，且用 git show 反向验过牙：接线前基线（BASE 钉死 v7.57 提交）
旧码三条旧规则原样在、新标记全 0（见 test_old_rules_gone_from_head），不是「改不改都绿」。
验牙不能用浮动 HEAD——代码提交后 CI 的 HEAD 已含新样式，对 HEAD 验牙必红（CI run #42/#43）。
"""
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VUE = os.path.join(ROOT, 'frontend', 'src', 'views', 'MyKnowledge.vue')
# v7.57 提交：v7.58～v7.63 接线前最后一个提交点，验牙基线钉死于此
BASE = '5dff3d6'


def _text():
    with open(VUE, encoding='utf-8') as f:
        return f.read()


def _style():
    text = _text()
    i = text.index('<style scoped>')
    return text[i:]


def _head_style():
    old = subprocess.run(
        ['git', 'show', f'{BASE}:frontend/src/views/MyKnowledge.vue'],
        cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if old.returncode != 0:
        pytest.skip(f'基线 {BASE} 不可达（浅克隆环境），跳过反向验牙')
    t = old.stdout
    i = t.index('<style scoped>')
    return t[i:]


class TestKpCardFootV760:
    def test_foot_is_column(self):
        s = _style()
        assert '.kp-foot { display: flex; flex-direction: column' in s, \
            '脚部必须上下两行，单行 space-between 会把按钮顶出卡片'
        assert '.kp-foot { display: flex; justify-content: space-between' not in s, \
            '旧单行布局不能残留'

    def test_acts_can_wrap(self):
        s = _style()
        assert '.kp-acts' in s and 'flex-wrap: wrap' in s.split('.kp-acts')[1][:200], \
            '按钮区必须可换行，否则最窄 250px 卡永远溢出'

    def test_ep_button_margin_neutralized(self):
        s = _style()
        assert '.kp-acts :deep(.el-button)' in s and 'margin-left: 0' in s, \
            'Element Plus 相邻按钮默认 margin-left:12px 必须归零，间距交给 gap'

    def test_time_no_vertical_collapse(self):
        s = _style()
        assert '.kp-time' in s and 'white-space: nowrap' in s.split('.kp-time')[1][:120], \
            '时间不加 nowrap 会被按钮区挤成「尚未学习」竖排'

    def test_old_rules_gone_from_head(self):
        """验牙：接线前基线旧码里这三条旧规则原样在、新标记全 0"""
        old = _head_style()
        assert '.kp-foot { display: flex; justify-content: space-between; align-items: center; }' in old
        assert '.kp-acts { display: flex; align-items: center; gap: 2px; }' in old
        assert 'flex-wrap: wrap' not in old.split('.kp-acts')[1][:200]
        assert ':deep(.el-button)' not in old
