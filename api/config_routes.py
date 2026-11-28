# -*- coding: utf-8 -*-
"""v7.45 运营参数管理 API（P1-2 sys_config）。

为什么要有这三个接口（《代码内置数据入库管理评估方案》5.2）：作业积分、互评份数、
复习间隔、OJ 用例上限、竞赛计分权重、批量生成上限这类数，以前调一次就要改代码重部署。
现在库里可以覆盖，但覆盖表本身有个新坑——**改了库、代码还在读常量**（或反过来），
页面显示一个实际没生效的数，比不调参数更糟。所以本接口只暴露一件事：**生效值 + 来源**。
来源只会是三档：db（库里那行生效）/ default（还没覆盖，用代码常量）/ broken（库里有
那行但类型不对，已回退默认，需要改回来）。

红线：
1. 只有 CONFIG_DEFAULTS 登记过的 key 能写，且登记的前提是接线点真的在调 cfg()——
   不许出现「管理页能改、业务读的是常量」的假开关（护栏用例逐条核对）。
2. 教师门（require_teacher）：这些是全局运营参数，不是个人偏好，学生一律 403。
3. 写后立即 invalidate()，且顺序是「先 commit 再清缓存」——反过来会让并发读
   在提交前把旧值重新填回缓存，改动看起来"没生效"。
4. 值只作类型校验（int/float/bool/json/str），不校验业务合理性；语义回退由各接线点
   自己兜（例如用例数 ≤0 时代码退回常量），管理页因此要能显示来源，坏了看得见。
挂载：app.py 统一 url_prefix='/api'，本蓝图路径以 /system/configs 起。
"""
import logging

from flask import Blueprint, request, jsonify

from database import db
from database.models import SysConfig
from utils.permissions import require_teacher
from utils.security import limiter
from utils.sys_config import (
    CONFIG_DEFAULTS, effective_rows, invalidate, set_cfg, unset_cfg,
)

logger = logging.getLogger(__name__)

api_config_bp = Blueprint('api_config', __name__)

_KEY_MAX_LEN = 96          # 与 SysConfig.key 列宽一致


def _find_row(key, rows):
    for r in rows:
        if r['key'] == key:
            return r
    return None


@api_config_bp.route('/system/configs', methods=['GET'])
@limiter.limit('60/minute')
def api_config_list():
    """列出全部登记参数：生效值、来源(库/默认/坏值)、代码默认、覆盖原文、改动人。"""
    user, err = require_teacher(deny_msg='仅教师可查看运营参数')
    if err:
        return err
    rows = effective_rows()
    return jsonify({
        'configs': rows,
        'total': len(rows),
        'overridden': sum(1 for r in rows if r['source'] != 'default'),
    })


@api_config_bp.route('/system/configs/<key>', methods=['PUT'])
@limiter.limit('30/minute')
def api_config_set(key):
    """设覆盖值：{value: ...}。类型不符 400，未登记 404。"""
    user, err = require_teacher(deny_msg='仅教师可修改运营参数')
    if err:
        return err
    if not key or len(key) > _KEY_MAX_LEN:
        return jsonify({'message': '参数名不合法'}), 400
    if key not in CONFIG_DEFAULTS:
        return jsonify({'message': '该参数未登记，不可修改；需要新增请改代码接线后再登记'}), 404
    payload = request.get_json(silent=True) or {}
    if 'value' not in payload:
        return jsonify({'message': '缺少 value'}), 400
    old = db.session.get(SysConfig, key)
    old_text = old.value if old is not None else None
    try:
        text = set_cfg(key, payload['value'], user=user)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    db.session.commit()
    invalidate()
    logger.info('[运营参数] 教师 %s(id=%s) 将 %s：%r -> %r',
                user.username, user.id, key, old_text, text)
    return jsonify({
        'message': '已保存，立即生效',
        'config': _find_row(key, effective_rows()),
    })


@api_config_bp.route('/system/configs/<key>', methods=['DELETE'])
@limiter.limit('30/minute')
def api_config_unset(key):
    """撤掉覆盖，回到代码默认值。库里本来没有这行时返回 404（不是错误删除）。"""
    user, err = require_teacher(deny_msg='仅教师可修改运营参数')
    if err:
        return err
    if not key or len(key) > _KEY_MAX_LEN:
        return jsonify({'message': '参数名不合法'}), 400
    if key not in CONFIG_DEFAULTS:
        return jsonify({'message': '该参数未登记，不可修改'}), 404
    if not unset_cfg(key):
        return jsonify({'message': '该参数当前用的是代码默认值，无需撤销'}), 404
    db.session.commit()
    invalidate()
    logger.info('[运营参数] 教师 %s(id=%s) 撤销覆盖 %s，回到代码默认',
                user.username, user.id, key)
    return jsonify({
        'message': '已撤销覆盖，回到代码默认值',
        'config': _find_row(key, effective_rows()),
    })
