# -*- coding: utf-8 -*-
"""v7.45 运营参数取值层：库值 > 代码默认，且「生效值 + 来源」必须可见。

为什么要有这一层（《代码内置数据入库管理评估方案》P1-2）：作业积分、互评份数、
复习间隔、OJ 用例上限这类数，老师/运营想调一次就得改代码重部署。但直接把常量搬进
库里会造出新坑——改了库、代码还在读常量（或反过来），页面显示一个实际没生效的数，
比不调参数更糟。所以本层守三条：

1. **代码常量仍是默认值**（CONFIG_DEFAULTS.source 指向那个常量本身，运行时取，
   不在这里抄一份数，杜绝登记表与代码漂移）；库里没有这行 → 原样返回常量。
2. **取值只有一个入口** `cfg(key)`：接线点全部走它，未接线的参数不许登记（有护栏用例
   逐条校验 source 可解析、且接线文件里真的出现该 key）。
3. **来源可见**：`effective_rows()` 给管理页列出「生效值 / 来源(库|默认) / 改动人」，
   库里那行坏值（类型转换失败）不会抛异常打断业务，而是回退默认并在来源里标 broken。

缓存：走 utils.redis_cache（项目既有 Cache-Aside），TTL 60s 且写时整片失效——
别让每次发积分都查一遍配置表，也别在忘了失效时让改动永远不生效。

v7.46 审查后补的三条硬口径（都是实测出来的坑）：
4. **只读走独立连接，绝不碰业务 session**：`cfg()` 常被夹在业务事务中间调用
   （发积分前先读权重），用 `db.session.get()` 会触发 autoflush，把调用方还没提交
   的改动提前写库；一旦这次读还失败且不 rollback，PG 侧事务进 aborted，同一请求后面
   所有 SQL 全报 current transaction is aborted，真错误还被 except 吞了。
5. **非有限浮点/越界整数一律算坏值**：`float('inf')`、`nan` 语法上是合法的 float，
   但能让竞赛归一化权重算出 nan 分数直接写进成绩与排行，比类型错误毒得多。
6. **「表不在」不能当权威结论永久缓存**：探测失败（PG 重启、SQLite 正被写锁住）时缓存
   False，会让这个进程到死都读不到覆盖值，而管理页还提示「已保存立即生效」。
"""
import json
import logging
import math
import time

logger = logging.getLogger(__name__)

_CACHE_TTL = 60
_CACHE_MISS = '\x00__none__'      # 缓存里表示「库里确认没有这一行」
_MISSING = object()               # cfg() 未显式传 default 的哨兵
_VALUE_MAX_LEN = 4096             # 覆盖值文本上限：超长 JSON 会让每次取值都重解析一段大文本
_READY_RETRY = 30.0               # 「表不存在/探测失败」的重探间隔（秒），正结果不重探
_INT_BOUND = 2 ** 63 - 1          # PG bigint 域：越界值写进 limit()/offset 会在库侧抛错


def _cache_key(key):
    """覆盖值的缓存键：前缀取 CacheKey.SYS_CONFIG（项目缓存键单一来源）。

    这里延迟导入：与本模块其他库依赖一样，不在 import 阶段就把 Redis / 配置绑死。
    """
    from utils.redis_cache import CacheKey
    return '%s:%s' % (CacheKey.SYS_CONFIG, key)

# 登记即上线：只有在这里列出的 key 才允许被管理页编辑。
# source  = 代码默认常量的可读位置（真取值时按 dotted path 反射，改常量即改默认，不会两处不一致）
# wired   = 实际接线点（护栏用例据此核对文件里确有 cfg('key')）
CONFIG_DEFAULTS = {
    # ── 作业 ──────────────────────────────────────────────────
    'homework.submit_points': {
        'label': '作业提交基础分', 'group': '作业', 'type': 'int',
        'source': 'homework.services.HOMEWORK_SUBMIT_POINTS',
        'wired': 'homework/services.py',
        'note': '最终提交每人每份一次，重交不重复',
    },
    'homework.grade_bonus_max': {
        'label': '作业批改质量分上限', 'group': '作业', 'type': 'int',
        'source': 'homework.services.HOMEWORK_GRADE_BONUS_MAX',
        'wired': 'homework/services.py',
        'note': '按得分率等比补发',
    },
    'homework.weak_ratio': {
        'label': '薄弱判定线（得分率）', 'group': '作业', 'type': 'float',
        'source': 'homework.services.WEAK_RATIO',
        'wired': 'homework/services.py',
        'note': '低于该得分率算薄弱题/薄弱知识点',
    },
    'homework.max_weak_questions': {
        'label': '讲评聚焦薄弱题上限', 'group': '作业', 'type': 'int',
        'source': 'homework.services.MAX_WEAK_QUESTIONS',
        'wired': 'homework/services.py',
    },
    'homework.wrong_sync_ratio': {
        'label': '错题本收录线（得分率）', 'group': '作业', 'type': 'float',
        'source': 'homework.services.WRONG_SYNC_RATIO',
        'wired': 'homework/services.py',
        'note': '未满分但高于该线视为基本掌握，不收进错题本',
    },
    'homework.peer_review_slots': {
        'label': '互评默认分配份数', 'group': '作业', 'type': 'int',
        'source': 'homework.services.PEER_REVIEW_PER_SUBMISSION',
        'wired': 'homework/services.py',
    },
    'homework.peer_review_slots_max': {
        'label': '互评份数上限', 'group': '作业', 'type': 'int',
        'source': 'homework.services.PEER_REVIEW_MAX_PER_SUBMISSION',
        'wired': 'homework/services.py',
    },
    'homework.peer_review_remind_minutes': {
        'label': '互评提醒提前量（分钟）', 'group': '作业', 'type': 'int',
        'source': 'homework.services.PEER_REVIEW_REMIND_MINUTES',
        'wired': 'homework/services.py',
        'note': '默认 1440 = 截止前 24 小时',
    },
    'homework.peer_review_dimensions': {
        'label': '互评评分维度与权重', 'group': '作业', 'type': 'json',
        'source': 'homework.services.PEER_REVIEW_DIMENSIONS',
        'wired': 'homework/services.py',
        'note': '[{key,label,weight,hint}]；weight 必须为正有限数，整表覆盖出厂四维',
    },
    # ── 学习引擎 ───────────────────────────────────────────────
    'learning.review_intervals': {
        'label': '复习间隔序列（天）', 'group': '学习闭环', 'type': 'json',
        'source': 'api.learning_engine.REVIEW_INTERVALS',
        'wired': 'api/learning_engine.py',
        'note': '简化 SM-2：按连续答对次数取该位置的间隔天数',
    },
    'course.credit_defaults': {
        'label': '课程学分建议表', 'group': '课程', 'type': 'json',
        'source': 'utils.course_defaults.COURSE_CREDIT_DEFAULTS',
        'wired': 'utils/course_defaults.py',
        'note': '新建课程未填学分时的建议值（课程名 -> 学分）；改这里即整表覆盖出厂值',
    },
    # ── 出厂内置数据 ───────────────────────────────────────────
    'plan.retired_seed_keys': {
        'label': '已退役的出厂学习架构', 'group': '学习计划', 'type': 'json',
        'source': 'database.init_data.RETIRED_SEED_KEYS_DEFAULT',
        'wired': 'database/init_data.py',
        'note': '教师删掉的出厂框架 seed_key 写在这里，启动补种不重灌；'
                '清空白名单即恢复补种（相当于恢复出厂）',
    },
    # ── OJ ────────────────────────────────────────────────────
    'oj.max_cases': {
        'label': '单题用例数上限', 'group': 'OJ', 'type': 'int',
        'source': 'oj.services.MAX_CASES',
        'wired': 'oj/services.py',
        'note': '防单题评测过久；超出部分直接截断',
    },
    # ── 竞赛计分 ───────────────────────────────────────────────
    'contest.weight_base': {
        'label': '竞赛计分正确率权重', 'group': '竞赛', 'type': 'float',
        'source': 'competition.scoring.DEFAULT_SCORING_RULE.base_ratio',
        'wired': 'competition/scoring.py',
    },
    'contest.weight_speed': {
        'label': '竞赛计分速度权重', 'group': '竞赛', 'type': 'float',
        'source': 'competition.scoring.DEFAULT_SCORING_RULE.speed_ratio',
        'wired': 'competition/scoring.py',
    },
    # ── 批量讲义队列 ───────────────────────────────────────────
    'material.max_attempts': {
        'label': '单份文档最多生成次数', 'group': '资料批量生成', 'type': 'int',
        'source': 'ai_service.material_queue.MAX_ATTEMPTS',
        'wired': 'ai_service/material_queue.py',
        'note': '超限置 failed 终态，不再自动重试',
    },
    'material.batch_limit': {
        'label': '单轮最多处理条数', 'group': '资料批量生成', 'type': 'int',
        'source': 'ai_service.material_queue.BATCH_LIMIT',
        'wired': 'ai_service/material_queue.py',
    },
}

_VALUE_TYPES = ('str', 'int', 'float', 'bool', 'json')
_table_ready_cache = {}


def resolve_dotted(path):
    """按 'pkg.mod.NAME' / 'pkg.mod.NAME.key' 取代码默认常量（不抄数值，改常量即改默认）。

    允许末段是 dict 的键（如 competition.scoring.DEFAULT_SCORING_RULE.base_ratio）：
    有些运营参数本来就活在一个字典常量里，不允许它们就得先拆常量。
    """
    parts = path.split('.')
    obj = None
    for i in range(len(parts), 0, -1):
        mod = '.'.join(parts[:i])
        try:
            m = __import__(mod, fromlist=['__name__'])
        except ImportError:
            continue
        obj = m
        for attr in parts[i:]:
            if isinstance(obj, dict):
                if attr not in obj:
                    raise AttributeError('字典里无该键：%s（来自 %s）' % (attr, mod))
                obj = obj[attr]
            else:
                obj = getattr(obj, attr)
        return obj
    raise AttributeError('无法解析常量路径：%s' % path)


def _coerce(raw, vtype):
    """文本值 -> 目标类型；失败返回 ('bad', None)，由调用方回退默认。

    int/float 除了「能不能转」还要看「转出来是不是个数」：inf/nan 在 Python 里是合法
    float，能一路算进成绩（实测 contest.weight_base=inf → 每题得分 nan 落库），所以
    必须在这里就判坏，让来源显示 broken 而不是让业务带着 nan 继续跑。
    """
    if raw is None:
        return None, None
    try:
        if vtype == 'int':
            v = int(str(raw).strip())
            if not -_INT_BOUND <= v <= _INT_BOUND:
                return 'bad', None
            return 'ok', v
        if vtype == 'float':
            v = float(str(raw).strip())
            return ('ok', v) if math.isfinite(v) else ('bad', None)
        if vtype == 'bool':
            s = str(raw).strip().lower()
            if s in ('1', 'true', 'yes', 'on'):
                return 'ok', True
            if s in ('0', 'false', 'no', 'off'):
                return 'ok', False
            return 'bad', None
        if vtype == 'json':
            v = json.loads(raw) if isinstance(raw, str) else raw
            return 'ok', v
        return 'ok', str(raw)
    except (TypeError, ValueError):
        return 'bad', None


_warned_broken = set()


def code_default(key):
    """代码默认值（反射常量）。未登记或常量丢失时返回 None，不抛。

    不抛是为了「一行坏配置不许打断发积分」，但静默返回 None 会让调用方拿 None 去算数，
    所以首次反射失败记一条 warning（每个 key 只记一次，避免热路径刷日志）。
    """
    meta = CONFIG_DEFAULTS.get(key)
    if not meta:
        return None
    try:
        return resolve_dotted(meta['source'])
    except Exception as e:
        if key not in _warned_broken:
            _warned_broken.add(key)
            logger.warning('[运营参数] %s 的代码默认值反射失败（source=%s）：%s；'
                           '未显式传 default 的调用点会拿到 None', key, meta.get('source'), e)
        return None


def _table_ready():
    """sys_config 表是否已存在：确认存在即长期缓存，否定结论每隔 30s 重探一次。

    迁移未跑（老库、或只读镜像那份还没建表）时直接走代码默认，不去碰 session——
    在这里让查询报错会污染调用方尚未提交的事务。

    不能把「探测失败」和「表确实不存在」都缓存成永久 False：首探正赶上 PG 重启或
    SQLite 被写锁住，这个进程此后永远读不到覆盖值，而管理页照样提示保存成功——
    那是比报错更难发现的静默失效，所以否定态只缓存 _READY_RETRY 秒。
    """
    if _table_ready_cache.get('ready'):
        return True
    now = time.time()
    if now - _table_ready_cache.get('checked_at', 0.0) < _READY_RETRY:
        return False
    try:
        from database import db
        from sqlalchemy import inspect
        ready = bool(inspect(db.engine).has_table('sys_config'))
    except Exception:
        logger.warning('[运营参数] 探测 sys_config 表存在性失败，本窗口内按代码默认取值',
                       exc_info=True)
        ready = False
    _table_ready_cache['ready'] = ready
    _table_ready_cache['checked_at'] = now
    if not ready:
        logger.debug('[运营参数] sys_config 表不可用，取值回落代码默认')
    return ready


def reset_table_cache():
    """建表/迁移后让取值层重新探测（测试与运维脚本用）。"""
    _table_ready_cache.clear()


def _read_sql(sql, params=None):
    """只读走独立连接：不碰业务 session，因此不会 autoflush，也不会把读失败
    连带成调用方事务 aborted。表未就绪返回 None（等价于「没有覆盖」）。"""
    if not _table_ready():
        return None
    try:
        from database import db
        from sqlalchemy import text as _text
        with db.engine.connect() as conn:
            return conn.execute(_text(sql), params or {}).fetchall()
    except Exception:
        logger.warning('[运营参数] 读取覆盖值失败，本次按代码默认取值', exc_info=True)
        return None


def raw_override(key):
    """库内覆盖行的原始文本；无行/表未就绪返回 None。命中缓存不回库。"""
    ck = _cache_key(key)
    try:
        from utils.redis_cache import get_cache, set_cache
        cached = get_cache(ck)
    except Exception:
        cached = None
    if cached is not None:
        return None if cached == _CACHE_MISS else cached
    rows = _read_sql('select value from sys_config where key = :k', {'k': key})
    if rows is None:
        return None
    value = rows[0][0] if rows else None
    try:
        from utils.redis_cache import set_cache
        set_cache(ck, value if value is not None else _CACHE_MISS, expires=_CACHE_TTL)
    except Exception:
        pass
    return value


def cfg(key, default=_MISSING):
    """运营参数取值：库值优先，无覆盖/坏值回退代码默认。

    default 显式传入时优先用它（接线点保留自己的常量引用，读起来更直白）；
    不传则按登记表的 source 反射代码常量。
    """
    meta = CONFIG_DEFAULTS.get(key)
    fallback = code_default(key) if default is _MISSING else default
    raw = raw_override(key)
    if raw is None or meta is None:
        return fallback
    state, val = _coerce(raw, meta['type'])
    return val if state == 'ok' else fallback


def _read_all_rows():
    """一次读完全表覆盖行（含改动人用户名）：管理页要列全部登记参数，不能逐 key 回库。

    这里故意不读 Redis 缓存，直接看库：管理页展示的是「库里到底存了什么」，
    缓存滞后一瞬（最长 60s）让页面与库不一致会误导排查。
    """
    rows = _read_sql(
        'select s.key, s.value, s.updated_at, s.updated_by, u.username '
        'from sys_config s left join "user" u on u.id = s.updated_by')
    if not rows:
        return {}
    return {r[0]: r for r in rows}


def effective_rows():
    """管理页数据：每个登记参数一行，含生效值、来源、改动人。"""
    stored = _read_all_rows()
    rows = []
    for key, meta in CONFIG_DEFAULTS.items():
        default = code_default(key)
        raw = stored.get(key)[1] if key in stored else None
        state, val = (None, None) if raw is None else _coerce(raw, meta['type'])
        if state == 'ok':
            effective, source = val, 'db'
        elif state == 'bad':
            effective, source = default, 'broken'   # 库里能看见「这行没生效」，不是静默
        else:
            effective, source = default, 'default'
        row = stored.get(key)
        secret = bool(meta.get('secret'))
        rows.append({
            'key': key,
            'label': meta['label'],
            'group': meta['group'],
            'type': meta['type'],
            'note': meta.get('note') or '',
            'secret': secret,
            'effective': effective,
            'effective_text': '******' if secret else _as_text(effective, meta['type']),
            'source': source,
            'default': default,
            'default_text': '******' if secret else _as_text(default, meta['type']),
            # 密钥类参数不明文回页面（目前登记的全是数值，这一道是给以后预留的）
            'override': None if secret else raw,
            'updated_at': _ts_text(row[2]) if row else None,
            'updated_by': (row[4] or str(row[3])) if row and row[3] else None,
        })
    return rows


def _ts_text(value):
    """updated_at 统一走项目既有的本地时区格式化（与旧 _row_meta 口径一致）。"""
    if value is None:
        return None
    try:
        from utils.timeutil import iso_local
        return iso_local(value)
    except Exception:
        return str(value)


def _as_text(value, vtype):
    if value is None:
        return ''
    if vtype == 'json':
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def set_cfg(key, value, user=None):
    """写覆盖（登记过的 key、类型合法的 value）。返回存进去的文本。

    只写不提交：与调用方事务同进退，业务出错回滚时配置也不会半生效。
    """
    meta = CONFIG_DEFAULTS.get(key)
    if meta is None:
        raise ValueError('未登记的参数名：%s' % key)
    if meta['type'] not in _VALUE_TYPES:
        raise ValueError('未知的参数类型：%s' % meta['type'])
    text = value if isinstance(value, str) else _dump(value)
    if len(text) > _VALUE_MAX_LEN:
        # 值列是 Text、库里没有长度上限，但 cfg() 在发积分/评测的热路径上逐次解析这段文本，
        # 不定长度等于给每次取值埋一个正比于文本长度的开销
        raise ValueError('值过长（%d 字符），最多 %d 字符' % (len(text), _VALUE_MAX_LEN))
    state, _ = _coerce(text, meta['type'])
    if state != 'ok':
        raise ValueError('%s 需要 %s 型的值（且必须是有限数值）' % (key, meta['type']))
    from database import db
    from database.models import SysConfig
    from utils.timeutil import utcnow
    row = db.session.get(SysConfig, key)
    if row is None:
        row = SysConfig(key=key, value=text, value_type=meta['type'], scope='global')
        db.session.add(row)
    row.value = text
    row.value_type = meta['type']
    row.updated_at = utcnow()
    row.updated_by = user.id if user is not None else None
    return text


def unset_cfg(key):
    """删覆盖 → 回到代码默认。逐条 ORM 删除（镜像靠会话事件捕获）。"""
    from database import db
    from database.models import SysConfig
    row = db.session.get(SysConfig, key)
    if row is None:
        return False
    db.session.delete(row)
    return True


def _dump(value):
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return str(value)


def invalidate():
    """改完配置清缓存：整片前缀失效，防止漏掉某个 key 后一直读到旧值。

    失败必须留痕：这里吞掉异常等于「教师改了数、页面说已保存、业务还读旧值」，
    是本轮红线要防的那类静默失效，所以记 warning 而不是静默 pass。
    """
    try:
        from utils.redis_cache import CacheKey, delete_pattern
        delete_pattern('%s:*' % CacheKey.SYS_CONFIG)
    except Exception:
        logger.warning('[运营参数] 缓存失效失败，旧值最长会在 TTL(%ss) 内残留',
                       _CACHE_TTL, exc_info=True)
