# -*- coding: utf-8 -*-
"""代码静态检查 API（v7.31 报错标红）

蓝图前缀：/api/notebooks/lint（随 app.register_blueprint 挂 /api）
定位：只读、纯静态、零风险——不执行任何用户代码：
- Python：compile(src, '<cell>', 'exec') 抓 SyntaxError（含 3.10+ 多行定位）
- Java/C/C++：复用 oj/adapters 现成 compile 链路，编译进临时目录后即删，
  解析 javac/gcc 诊断为 markers；工具链缺失返 available=false 前端静默降级
- JavaScript：前端 monaco ts worker 本地校验，不走后端（此处 unsupported）
- sql/asm/avr 等：本接口不支持，返 unsupported 语义由前端忽略

鉴权/限流对齐 notebook 执行链路口径：仅登录用户，30 per minute。
"""
import re
import shutil
import tempfile

from flask import Blueprint, request, jsonify

from utils.security import limiter, verify_token
from oj.adapters import get_adapter
from oj.adapters.base import _exec
from oj.adapters._toolchain import find_compiler
from config import Config

api_lint_bp = Blueprint('api_lint', __name__)

# 后端可检查的语言：python 纯 compile；java/c/cpp 走 adapter 只编译
BACKEND_LANGUAGES = ('python', 'java', 'c', 'cpp')

_MAX_MARKERS = 20        # 单次返回上限，防刷屏
_MAX_MSG_LEN = 300       # 单条消息截断


def _marker(line, column, message, end_line=None, end_column=None):
    line = max(int(line or 1), 1)
    end_line = max(int(end_line or line), line)
    column = max(int(column or 1), 1)
    end_column = max(int(end_column or column + 1), column + 1)
    return {
        'line': line, 'column': column,
        'endLine': end_line, 'endColumn': end_column,
        'message': (message or '')[:_MAX_MSG_LEN],
    }


# ── Python：纯静态语法检查（compile 不执行任何字节码）────────────────
def _lint_python(source):
    try:
        compile(source, '<cell>', 'exec')
        return []
    except SyntaxError as exc:
        # offset 可能为 None/0；end_* 为 3.10+ 才有，缺失时整行划线
        col = exc.offset if exc.offset and exc.offset > 0 else 1
        end_col = (exc.end_offset + 1) if getattr(exc, 'end_offset', None) else col + 1
        return [_marker(exc.lineno or 1, col,
                        f'语法错误：{exc.msg}',
                        getattr(exc, 'end_lineno', None),
                        end_col)]
    except Exception as exc:  # ValueError（空字节/含 null）等，同样归为语法层报错
        return [_marker(1, 1, f'代码无法解析：{exc}')]


# ── Java/C/C++：adapter 只编译 + 诊断解析 ───────────────────────────
def _raw_compile(adapter, workdir, source):
    """镜像 adapter.compile 的命令口径，但失败时返回 (包装文本, 原始 stderr)。

    不直接复用 compile 的返回值：它把 stderr 折进单行「编译失败：…」并截 500，
    逐行解析会失去行号；命令/超时/源文件名仍走 adapter 自身属性，保持单一出处。
    """
    adapter._write_source(workdir, source)
    if adapter.language == 'java':
        argv = ['javac', '-encoding', 'UTF-8', adapter.source_file]
    else:
        cc = find_compiler(adapter.compiler_exe, adapter.compiler_cfg, adapter.compiler_cfg)
        if not cc:
            return (f'{adapter.compiler_exe} 编译器不可用', '')
        argv = ([cc, '-O2', '-static', '-o', adapter.exe_name, adapter.source_file]
                + adapter._extra_flags())
    r = _exec(argv, workdir, stdin='', timeout=15.0)
    if r['error']:
        return (r['error'], r['error'])
    if r['exit_code'] not in (0, None):
        return ('编译失败：' + (r['stderr'] or '').strip(), r['stderr'] or '')
    return None


_JAVAC_ERR_RE = re.compile(r'^Main\.java:(\d+):\s*(.*)$')
_GCC_ERR_RE = re.compile(r'^main\.(?:c|cpp):(\d+):(\d+):\s*(.*)$')


def _parse_javac(stderr):
    markers, seen = [], set()
    for raw in (stderr or '').splitlines():
        # strip 后再去尾部 \r：javac 在 Windows 下输出 CRLF，行尾残留 \r 会让
        # 行首正则失配（冒烟实测踩过的坑）
        m = _JAVAC_ERR_RE.match(raw.strip().rstrip('\r'))
        if not m:
            continue
        lineno, text = int(m.group(1)), m.group(2)
        if text.startswith('警告') or text.lower().startswith('warning'):
            continue
        # 同一条错误 javac 会输出「位置: 变量 x」等续行，行号去重防刷屏
        if lineno in seen:
            continue
        seen.add(lineno)
        markers.append(_marker(lineno, 1, f'编译错误：{text}'))
    return markers


def _parse_gcc(stderr):
    markers, seen = [], set()
    for raw in (stderr or '').splitlines():
        m = _GCC_ERR_RE.match(raw.strip().rstrip('\r'))
        if not m:
            continue
        lineno, colno, text = int(m.group(1)), int(m.group(2)), m.group(3)
        if text.startswith('error:') or text.startswith('错误'):
            pass
        elif not re.match(r'^(\S+ )?error', text):
            continue  # warning/note 不进标红
        if (lineno, colno) in seen:
            continue
        seen.add((lineno, colno))
        markers.append(_marker(lineno, colno, f'编译错误：{text}',
                               end_column=colno + 1))
    return markers


def _lint_compiled(language, source):
    """编译进独立临时目录（即删），返回 (markers, unavailable_msg, parse_failed_msg)"""
    adapter = get_adapter(language)
    if not adapter or not adapter.available():
        return None, f'{language} 工具链不可用（未安装或未在项目 tools/mingw64 下）', None
    workdir = tempfile.mkdtemp(prefix=f'lint_{language}_')
    try:
        # 取原始 stderr 而非 adapter 的「编译失败：」截断文本：截断会把换行
        # 折成字面 \n 导致逐行解析失配，只能整段兑底（标红位置丢行号）
        r = _raw_compile(adapter, workdir, source)
    except Exception as exc:
        return [], None, f'编译检查异常：{exc}'
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    if r is None:
        return [], None, None  # 编译通过，零标红
    err_text, stderr = r
    markers = (_parse_javac(stderr) if language == 'java'
               else _parse_gcc(stderr))
    if not markers:
        # 解析不出行号（如超时、编译器内部崩溃）：整段作为单条消息
        return [], None, (stderr or err_text or '').strip()[:_MAX_MSG_LEN]
    return markers, None, None


# ── 路由 ──────────────────────────────────────────────────────────
@api_lint_bp.route('/notebooks/lint', methods=['POST'])
@limiter.limit('30 per minute')
def api_lint():
    if not verify_token():
        return jsonify({'message': '请先登录'}), 401
    body = request.get_json(silent=True) or {}
    # 不用 normalize_language 兑底：它把不认识的语言（sql 等）回落成 python，
    # 会把 SQL 源码当 Python 报错误导学生；只认字面值与 JS 系别名
    raw = (body.get('language') or '').lower().strip()
    lang = {'js': 'javascript', 'node': 'javascript', 'nodejs': 'javascript',
            'c++': 'cpp', 'cxx': 'cpp', 'python3': 'python'}.get(raw, raw)
    if lang not in BACKEND_LANGUAGES:
        return jsonify({'supported': False, 'reason': 'unsupported',
                        'language': lang, 'markers': []})
    source = body.get('source') or ''
    if not source.strip():
        return jsonify({'supported': True, 'language': lang, 'markers': []})
    if len(source) > Config.NOTEBOOK_MAX_SOURCE:
        return jsonify({'supported': True, 'language': lang,
                        'markers': [_marker(1, 1,
                                            f'代码超过 {Config.NOTEBOOK_MAX_SOURCE} 字符上限')]})

    if lang == 'python':
        markers = _lint_python(source)
        return jsonify({'supported': True, 'language': lang,
                        'available': True,
                        'markers': markers[:_MAX_MARKERS]})

    markers, unavailable, fallback = _lint_compiled(lang, source)
    if unavailable:
        return jsonify({'supported': True, 'language': lang,
                        'available': False, 'markers': []})
    if fallback:
        return jsonify({'supported': True, 'language': lang,
                        'available': True,
                        'markers': [_marker(1, 1, fallback)]})
    return jsonify({'supported': True, 'language': lang,
                    'available': True, 'markers': markers[:_MAX_MARKERS]})
