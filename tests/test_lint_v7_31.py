# -*- coding: utf-8 -*-
"""v7.31 报错标红 lint 接口测试

覆盖：Python 纯静态语法（含 3.10+ 多行定位、零执行证明）、javac/gcc 诊断解析
（含 Windows CRLF 回归）、HTTP 鉴权/超长/空码/不支持语言、工具链缺失静默降级、
真编译（本机有 javac/gcc 才跑，否则 skip）、限流装饰器登记。
"""
import os

import pytest

from api.lint_routes import (BACKEND_LANGUAGES, _lint_python, _parse_javac,
                             _parse_gcc)


# ───────────────────────── 单元层：纯解析，不依赖工具链 ─────────────────────────
def test_python_valid_source_no_markers():
    assert _lint_python('x = 1\nprint(x)\n') == []


def test_python_syntax_error_position():
    markers = _lint_python('def f(:\n    pass\n')
    assert len(markers) == 1
    m = markers[0]
    assert m['line'] == 1 and m['column'] == 7
    assert '语法错误' in m['message']


def test_python_multiline_error_has_end_position():
    """3.10+ 的 SyntaxError 带 end_lineno/end_offset，应给出跨行 endLine。"""
    markers = _lint_python('x = (\n1 +\n)\n')
    assert len(markers) == 1
    m = markers[0]
    assert m['endLine'] >= m['line']
    assert m['endColumn'] > m['column']


def test_python_lint_does_not_execute():
    """零执行证明：lint 只 compile 不 run，落盘语句不应产生文件。"""
    path = os.path.join(os.getcwd(), '_lint_should_not_exist.txt')
    try:
        markers = _lint_python(f"open(r'{path}', 'w').write('x')\n")
        assert markers == []  # 语法合法
        assert not os.path.exists(path), 'lint 不得执行用户代码'
    finally:
        if os.path.exists(path):
            os.remove(path)
            pytest.fail('lint 执行了用户代码')


def test_parse_javac_basic_and_warnings():
    out = _parse_javac(
        'Main.java:3: 错误: 需要\';\'\r\n'
        '        int x = 1\r\n'
        '                 ^\r\n'
        'Main.java:3: 警告: [deprecation] 已过时\r\n'
        '1 个错误\r\n')
    assert len(out) == 1               # 警告行不进标红
    assert out[0]['line'] == 3
    assert '编译错误' in out[0]['message']


def test_parse_javac_crlf_regression():
    """javac 在 Windows 输出 CRLF：行尾残留 \r 曾让行首正则失配（冒烟实测踩坑）。"""
    out = _parse_javac('Main.java:4: 错误: 非法的表达式开始\r\n    }\r\n    ^\r\n')
    assert len(out) == 1 and out[0]['line'] == 4


def test_parse_gcc_errors_only_and_columns():
    out = _parse_gcc(
        'main.c:5:12: error: expected \';\' before \'}\' token\n'
        'main.c:7:3: warning: unused variable\n'
        'main.cpp:2:1: error: \'foo\' was not declared in this scope\n')
    assert len(out) == 2               # warning 不进标红；cpp 也认
    assert out[0]['line'] == 5 and out[0]['column'] == 12
    assert out[1]['line'] == 2


# ───────────────────────── HTTP 层 ─────────────────────────
@pytest.fixture(scope='module')
def client():
    """复用 e2e 装配口径：跳 bootstrap、关限流、建全表 + 注册用户取 token。"""
    import app as prod
    from database import db

    prod._boot_done.set()
    prod.app.config['TESTING'] = True
    from utils import security as sec
    if sec.limiter is not None:
        sec.limiter.enabled = False

    with prod.app.app_context():
        import database.models        # noqa: F401
        import competition.models     # noqa: F401
        import bounty.models          # noqa: F401
        import ledger.models          # noqa: F401
        import dsci.models            # noqa: F401
        import homework.models        # noqa: F401
        db.create_all()

    c = prod.app.test_client()
    r = c.post('/api/register', json={'username': 'lint_user',
                                      'password': 'pw-123456', 'role': 'student'})
    assert r.status_code == 200, r.get_json()
    tok = r.get_json()['token']
    yield c, {'Authorization': f'Bearer {tok}'}


def _lint(c, hdr, **body):
    return c.post('/api/notebooks/lint', json=body, headers=hdr)


def test_http_requires_login(client):
    c, _hdr = client
    r = c.post('/api/notebooks/lint', json={'language': 'python', 'source': 'def f(:\n'},
               headers={'Authorization': 'Bearer garbage'})
    assert r.status_code == 401


def test_http_python_markers(client):
    c, hdr = client
    r = _lint(c, hdr, language='python', source='def f(:\n    pass\n')
    body = r.get_json()
    assert r.status_code == 200 and body['supported'] and body['available']
    assert body['markers'] and body['markers'][0]['line'] == 1


def test_http_python_clean_and_empty(client):
    c, hdr = client
    assert _lint(c, hdr, language='python', source='x = 1\n').get_json()['markers'] == []
    assert _lint(c, hdr, language='python', source='   \n').get_json()['markers'] == []


def test_http_empty_code_never_executes(client):
    """执行侧效果探测：带副作用的合法代码 lint 后零标红、零执行。"""
    c, hdr = client
    marker = os.path.join(os.getcwd(), '_lint_http_should_not_exist.txt')
    try:
        r = _lint(c, hdr, language='python', source=f"open(r'{marker}', 'w')\n")
        assert r.get_json()['markers'] == []
        assert not os.path.exists(marker)
    finally:
        if os.path.exists(marker):
            os.remove(marker)


def test_http_oversize_source(client):
    c, hdr = client
    from config import Config
    r = _lint(c, hdr, language='python', source='a' * (Config.NOTEBOOK_MAX_SOURCE + 1))
    markers = r.get_json()['markers']
    assert len(markers) == 1 and '上限' in markers[0]['message']


def test_http_unsupported_languages(client):
    c, hdr = client
    # 未知字面值（sql/brainfuck）必须 unsupported 而不是被 normalize_language 回落成 python
    for lang in ('javascript', 'sql', 'brainfuck'):
        r = _lint(c, hdr, language=lang, source='whatever')
        body = r.get_json()
        assert body['supported'] is False and body['markers'] == []
        assert body['reason'] == 'unsupported'


def test_http_language_alias_normalized(client):
    """JS 别名（node/js）经 normalize_language 收敛后同样走 unsupported。"""
    c, hdr = client
    r = _lint(c, hdr, language='node', source='let a = (;')
    assert r.get_json()['supported'] is False


def test_lint_route_has_rate_limit_declared():
    """限流口径核对：与 cell run 一致登记 30 per minute（不实际打满 429）。

    flask-limiter 4.1 把 RouteLimit 登在 limiter 内部登记表，视图函数上只留
    __wrapper-limiter-instance；两条路径任一命中即视为登记成功。
    """
    from app import app as prod
    from utils import security as sec
    view = prod.view_functions['api_lint.api_lint']
    endpoint = 'api_lint.api_lint'
    registry = getattr(sec.limiter, '_route_limits', None) or {}
    entries = [v for k, v in registry.items()
               if k == endpoint or getattr(k, 'endpoint', None) == endpoint]
    if entries:
        blobs = [str(getattr(e, 'limit', '')) + str(getattr(e, 'limit_value', ''))
                 for e in entries]
        assert any('30' in b and 'minute' in b.replace('per 1 minutes', 'minute')
                   for b in blobs), blobs
    else:
        # flask-limiter 4.1：@limiter.limit 包装后视图只留这个标记属性
        assert hasattr(view, '__wrapper-limiter-instance')


# ───────────────────────── 真编译层（工具链缺失自动 skip） ─────────────────────────
def test_java_real_compile_markers(client):
    from oj.adapters import get_adapter
    adapter = get_adapter('java')
    if not adapter or not adapter.available():
        pytest.skip('本机无 javac/java，跳过 Java 真编译')
    c, hdr = client
    r = _lint(c, hdr, language='java', source=(
        'public class Main {\n'
        '    public static void main(String[] args) {\n'
        '        int x =\n'
        '    }\n'
        '}\n'))
    body = r.get_json()
    assert body['available'] is True
    assert body['markers'], body
    # 必须走行解析路径；javac 实测把不完整赋值的报错定在下一个记号（第 4 行 `}`）
    assert body['markers'][0]['line'] == 4
    assert '编译错误' in body['markers'][0]['message']


def test_c_real_compile_markers(client):
    from oj.adapters import get_adapter
    adapter = get_adapter('c')
    if not adapter or not adapter.available():
        pytest.skip('本机无 gcc，跳过 C 真编译')
    c, hdr = client
    r = _lint(c, hdr, language='c', source=(
        '#include <stdio.h>\n'
        'int main(){\n'
        '    int x =\n'
        '    return 0;\n'
        '}\n'))
    body = r.get_json()
    assert body['available'] is True
    assert body['markers'] and '编译错误' in body['markers'][0]['message']


def test_cpp_valid_source_clean(client):
    from oj.adapters import get_adapter
    adapter = get_adapter('cpp')
    if not adapter or not adapter.available():
        pytest.skip('本机无 g++，跳过 C++ 真编译')
    c, hdr = client
    r = _lint(c, hdr, language='cpp', source=(
        '#include <iostream>\n'
        'int main(){\n'
        '    std::cout << 1;\n'
        '    return 0;\n'
        '}\n'))
    assert r.get_json()['markers'] == []


def test_backend_languages_registry():
    assert set(BACKEND_LANGUAGES) == {'python', 'java', 'c', 'cpp'}
