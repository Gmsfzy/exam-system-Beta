// 代码片段库（v7.30 IDE 式补全）
//
// 为什么把片段写在本地而不是走 AI：
//   ① 笔记本的使用场景里有大量「刚学语法」的学生，要的是 0 延迟把 for/try 铺成骨架，
//      AI 补全的往返延迟与额度成本对这种高频击键完全不划算；
//   ② 离线交付机（DB_BACKEND=sqlite 那份 .env）未必连得上后端，AI 补全会静默失败，
//      而语法骨架必须永远在；
//   ③ 片段正文是要真进 kernel 执行的，写得对不对可以逐条人工核对，比让模型现生成可控。
// 代价如实说清：这里不会给出「超出清单的智能建议」，成员级真 IntelliSense 仍靠 Monaco
// 自带的文档词补全（wordBasedSuggestions）兜住。
//
// body 用 Monaco snippet 语法：${1:说明} 是 Tab 停靠点（Tab/Shift+Tab 前后跳），$0 是终点。
// 需要字面量 $ 时写成 \\$，需要字面量 } 时注意与占位符配对。

// 自定义片段存 localStorage：与 v7.29 笔记模板同一口径（个人写作/编码偏好，
// 没有跨人共享、权限与统计需求，为它建表要背镜像对账与级联清理）。
// 换浏览器 / 清站点数据即回到内置清单。
const CUSTOM_KEY = 'code_snippets_custom_v1'

// 校验上限：片段正文要进 Monaco 建议列表并可能被真执行，给个明确天花板
export const LIMITS = { prefix: 32, body: 2000, total: 200, perLang: 80 }

export const LANG_LABELS = {
  python: 'Python',
  java: 'Java',
  c: 'C',
  cpp: 'C++',
  javascript: 'JavaScript',
}

// ─────────────────────────── 内置片段 ───────────────────────────

const PYTHON_SNIPPETS = [
  {
    prefix: 'for', name: 'for 遍历',
    desc: '按序列遍历并取元素',
    body: [
      'for ${1:item} in ${2:seq}:',
      '    print(${1:item})',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'fori', name: 'for 按下标',
    desc: 'range(len()) 形式，需要下标时用',
    body: [
      'for ${1:i} in range(len(${2:items})):',
      '    print(${1:i}, ${2:items}[${1:i}])',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'enum', name: 'for 同时拿下标与元素',
    desc: 'enumerate()，比 range(len()) 更 Pythonic',
    body: [
      'for ${1:i}, ${2:item} in enumerate(${3:items}):',
      '    print(${1:i}, ${2:item})',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'while', name: 'while 循环',
    desc: '带哨兵值的条件循环',
    body: [
      '${1:cond} = True',
      'while ${1:cond}:',
      '    ${2:# 循环体}',
      '    ${1:cond} = ${3:False}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'if', name: 'if 分支',
    desc: '条件 + 分支体',
    body: [
      'if ${1:condition}:',
      '    ${2:pass}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'ifelse', name: 'if / else',
    desc: '二选一分支',
    body: [
      'if ${1:condition}:',
      '    ${2:pass}',
      'else:',
      '    ${3:pass}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'try', name: 'try / except',
    desc: '捕获异常并打印，学习期排错必备',
    body: [
      'try:',
      '    ${1:pass}',
      'except ${2:Exception} as ${3:e}:',
      '    print("出错了:", ${3:e})',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'def', name: '函数定义',
    desc: '带 docstring 与返回',
    body: [
      'def ${1:name}(${2:args}):',
      '    """${3:一句话说明}"""',
      '    ${4:pass}',
      '    return ${5:None}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'class', name: '类定义',
    desc: '__init__ + 一个方法',
    body: [
      'class ${1:Name}:',
      '    def __init__(self, ${2:value}):',
      '        self.${2:value} = ${2:value}',
      '',
      '    def ${3:show}(self):',
      '        return self.${2:value}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'main', name: '程序入口',
    desc: 'if __name__ == "__main__"',
    body: [
      'def main():',
      '    ${1:pass}',
      '',
      '',
      'if __name__ == "__main__":',
      '    main()',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'with', name: 'with 读写文件',
    desc: '自动关闭文件句柄',
    body: [
      'with open(${1:"data.txt"}, "${2:r}", encoding="utf-8") as ${3:f}:',
      '    ${4:content} = ${3:f}.read()',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'comp', name: '列表推导式',
    desc: '一行生成列表',
    body: '${1:result} = [${2:expr} for ${3:x} in ${4:seq}]$0',
  },
  {
    prefix: 'dict', name: '字典与遍历',
    desc: '构造 + items() 遍历',
    body: [
      '${1:info} = {"${2:key}": ${3:value}}',
      'for ${4:k}, ${5:v} in ${1:info}.items():',
      '    print(${4:k}, "=", ${5:v})',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'sort', name: '排序',
    desc: 'sorted() 不改原表；按字段排序用 key',
    body: [
      '${1:items} = sorted(${2:data}, key=lambda x: ${3:x}, reverse=${4:True})',
      'print(${1:items})',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'input', name: '读一行输入',
    desc: 'input() 拿到的是字符串，转数要显式 int/float',
    body: [
      '${1:line} = input("${2:请输入:}")',
      '${3:num} = int(${1:line})',
      'print(${3:num})',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'np', name: 'numpy 起步',
    desc: '导入 + 建数组 + 基本统计',
    body: [
      'import numpy as np',
      '',
      '${1:a} = np.array([${2:1, 2, 3}])',
      'print(${1:a}.shape, ${1:a}.mean(), ${1:a}.sum())',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'pd', name: 'pandas 读表看头部',
    desc: 'DataFrame 最常用的前几步',
    body: [
      'import pandas as pd',
      '',
      '${1:df} = pd.DataFrame({${2:"列A": [1, 2, 3], "列B": [4, 5, 6]}})',
      'print(${1:df}.head())',
      'print(${1:df}.describe())',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'group', name: 'pandas 分组聚合',
    desc: 'groupby 后取某列均值',
    body: [
      '${1:stat} = ${2:df}.groupby("${3:类别}")["${4:数值}"].mean().reset_index()',
      'print(${1:stat})',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'plt', name: 'matplotlib 画图',
    desc: '笔记本内会直接输出图片；中文需设字体',
    body: [
      'import matplotlib.pyplot as plt',
      '',
      "plt.rcParams['axes.unicode_minus'] = False",
      '${1:x} = [${2:1, 2, 3}]',
      '${3:y} = [${4:1, 4, 9}]',
      'plt.plot(${1:x}, ${3:y}, marker="o")',
      'plt.title("${5:标题}")',
      'plt.show()',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'timer', name: '计时一段代码',
    desc: 'time.perf_counter()，比 time.time() 更适合测耗时',
    body: [
      'import time',
      '',
      '${1:t0} = time.perf_counter()',
      '${2:# 要计时的代码}',
      'print("耗时 %.4f 秒" % (time.perf_counter() - ${1:t0}))',
      '$0',
    ].join('\n'),
  },
]

const JAVA_SNIPPETS = [
  {
    prefix: 'main', name: 'Main 类与入口',
    desc: 'Java 单元必须是一个完整程序',
    body: [
      'public class Main {',
      '    public static void main(String[] args) {',
      '        ${1:System.out.println("hello");}',
      '    }',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'sout', name: '打印一行',
    desc: 'System.out.println 快插',
    body: 'System.out.println(${1:value});$0',
  },
  {
    prefix: 'fori', name: '经典 for',
    desc: '带下标 i 的计数循环',
    body: [
      'for (int ${1:i} = 0; ${1:i} < ${2:n}; ${1:i}++) {',
      '    ${3:System.out.println(${1:i});}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'foreach', name: '增强 for',
    desc: '遍历数组或集合',
    body: [
      'for (${1:String} ${2:item} : ${3:list}) {',
      '    ${4:System.out.println(${2:item});}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'ifelse', name: 'if / else',
    desc: '二选一分支',
    body: [
      'if (${1:condition}) {',
      '    ${2:}',
      '} else {',
      '    ${3:}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'switch', name: 'switch 分支',
    desc: '带 default 与 break',
    body: [
      'switch (${1:expr}) {',
      '    case ${2:value} -> ${3:}',
      '    default -> ${4:}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'try', name: 'try / catch',
    desc: '捕获异常并打印',
    body: [
      'try {',
      '    ${1:}',
      '} catch (${2:Exception} ${3:e}) {',
      '    ${3:e}.printStackTrace();',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'scanner', name: '读标准输入',
    desc: 'Scanner 用法，注意用完 close',
    body: [
      'import java.util.Scanner;',
      '',
      'Scanner sc = new Scanner(System.in);',
      '${1:int n} = sc.nextInt();',
      'System.out.println(${1:n});',
      'sc.close();',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'list', name: 'ArrayList',
    desc: '动态数组：增删遍历',
    body: [
      'import java.util.ArrayList;',
      'import java.util.List;',
      '',
      'List<${1:String}> ${2:list} = new ArrayList<>();',
      '${2:list}.add(${3:"item"});',
      'for (${1:String} it : ${2:list}) {',
      '    System.out.println(it);',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'map', name: 'HashMap',
    desc: '键值存取与遍历',
    body: [
      'import java.util.HashMap;',
      'import java.util.Map;',
      '',
      'Map<${1:String}, ${2:Integer}> ${3:map} = new HashMap<>();',
      '${3:map}.put(${4:"k"}, ${5:1});',
      'for (Map.Entry<${1:String}, ${2:Integer}> e : ${3:map}.entrySet()) {',
      '    System.out.println(e.getKey() + "=" + e.getValue());',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'method', name: '方法定义',
    desc: '静态方法：返回值 + 参数 + 抛出',
    body: [
      'public static ${1:int} ${2:name}(${3:String arg}) throws ${4:Exception} {',
      '    ${5:return ${1:0};}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'array', name: '数组求和',
    desc: '声明数组并累加',
    body: [
      'int[] ${1:nums} = {${2:1, 2, 3, 4, 5}};',
      'int ${3:sum} = 0;',
      'for (int v : ${1:nums}) ${3:sum} += v;',
      'System.out.println(${3:sum});',
      '$0',
    ].join('\n'),
  },
]

const C_SNIPPETS = [
  {
    prefix: 'main', name: 'main 函数骨架',
    desc: 'C 单元需含 include 与 main，是一个完整程序',
    body: [
      '#include <stdio.h>',
      '#include <stdlib.h>',
      '',
      'int main(void) {',
      '    ${1:printf("hello\\n");}',
      '    return 0;',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'printf', name: '格式化输出',
    desc: '常用占位符：%d 整数 %f 浮点 %s 字符串 %c 字符',
    body: 'printf("${1:%d = %d}\\n", ${2:value});$0',
  },
  {
    prefix: 'scanf', name: '读入一行',
    desc: 'scanf 要传地址；用返回值判断是否读到了',
    body: [
      '${1:int} ${2:n};',
      'if (scanf("${3:%d}", &${2:n}) != 1) return 1;',
      'printf("${4:读到} %d\\n", ${2:n});',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'fori', name: '计数循环',
    desc: '经典三段式 for',
    body: [
      'for (int ${1:i} = 0; ${1:i} < ${2:n}; ${1:i}++) {',
      '    ${3:printf("%d\\n", ${1:i});}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'ifelse', name: 'if / else',
    desc: '二选一分支',
    body: [
      'if (${1:condition}) {',
      '    ${2:}',
      '} else {',
      '    ${3:}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'switch', name: 'switch 分支',
    desc: '每个 case 记得 break',
    body: [
      'switch (${1:expr}) {',
      '    case ${2:value}: ${3:break;}',
      '    default: ${4:break;}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'while', name: 'while 循环',
    desc: '条件循环',
    body: [
      'while (${1:condition}) {',
      '    ${2:}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'func', name: '函数定义',
    desc: '返回值 + 参数 + 声明放文件头',
    body: [
      '${1:int} ${2:name}(${3:int arg}) {',
      '    ${4:return ${3:arg};}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'array', name: '数组求和',
    desc: '定长数组遍历累加',
    body: [
      'int ${1:nums}[] = {${2:1, 2, 3, 4}};',
      'int ${3:n} = sizeof(${1:nums}) / sizeof(${1:nums}[0]);',
      'int ${4:sum} = 0;',
      'for (int ${5:i} = 0; ${5:i} < ${3:n}; ${5:i}++) ${4:sum} += ${1:nums}[${5:i}];',
      'printf("%d\\n", ${4:sum});',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'malloc', name: '动态内存',
    desc: 'malloc / free 配对，别忘了判空',
    body: [
      'int ${1:n} = ${2:10};',
      'int *${3:arr} = (${4:int} *)malloc(${1:n} * sizeof(${4:int}));',
      'if (${3:arr} == NULL) return 1;',
      '${5:/* 使用 ${3:arr} */}',
      'free(${3:arr});',
      '${3:arr} = NULL;',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'struct', name: '结构体',
    desc: '定义与使用',
    body: [
      'typedef struct {',
      '    ${1:int} ${2:id};',
      '    ${3:char} name[${4:32}];',
      '} ${5:Item};',
      '',
      '${5:Item} ${6:x} = {${2:1}, "${7:foo}"};',
      'printf("%d %s\\n", ${6:x}.${2:id}, ${6:x}.name);',
      '$0',
    ].join('\n'),
  },
]

const CPP_SNIPPETS = [
  {
    prefix: 'main', name: 'main 函数骨架',
    desc: 'C++ 单元需含 include 与 main，是一个完整程序',
    body: [
      '#include <iostream>',
      '#include <vector>',
      '#include <string>',
      'using namespace std;',
      '',
      'int main() {',
      '    ${1:cout << "hello" << endl;}',
      '    return 0;',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'cout', name: '输出一行',
    desc: 'cout << ... << endl',
    body: 'cout << ${1:value} << endl;$0',
  },
  {
    prefix: 'cin', name: '读入',
    desc: 'cin >> 变量',
    body: [
      '${1:int} ${2:n};',
      'cin >> ${2:n};',
      'cout << ${2:n} << endl;',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'fori', name: '经典 for',
    desc: '带下标 i 的计数循环',
    body: [
      'for (int ${1:i} = 0; ${1:i} < ${2:n}; ${1:i}++) {',
      '    ${3:cout << ${1:i} << endl;}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'foreach', name: '范围 for',
    desc: 'for (auto& x : container)',
    body: [
      'for (auto& ${1:x} : ${2:vec}) {',
      '    ${3:cout << ${1:x} << endl;}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'vector', name: 'vector 用法',
    desc: '增删、取大小、遍历',
    body: [
      'vector<${1:int}> ${2:v};',
      'for (int ${3:i} = 0; ${3:i} < ${4:5}; ${3:i}++) ${2:v}.push_back(${3:i});',
      'cout << ${2:v}.size() << endl;',
      'for (auto x : ${2:v}) cout << x << " ";',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'map', name: 'map 键值',
    desc: '插入与遍历（按 key 有序）',
    body: [
      '#include <map>',
      'map<${1:string}, ${2:int}> ${3:m};',
      '${3:m}[${4:"k"}] = ${5:1};',
      'for (auto& kv : ${3:m}) cout << kv.first << "=" << kv.second << endl;',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'sort', name: '排序',
    desc: 'std::sort，可传比较函数',
    body: [
      '#include <algorithm>',
      'sort(${1:v}.begin(), ${1:v}.end()${2:, [](int a, int b) { return a > b; }});',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'try', name: 'try / catch',
    desc: '异常捕获',
    body: [
      'try {',
      '    ${1:}',
      '} catch (const ${2:exception}& ${3:e}) {',
      '    cerr << ${3:e}.what() << endl;',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'class', name: '类定义',
    desc: '构造 + 公有方法',
    body: [
      'class ${1:Name} {',
      'public:',
      '    ${1:Name}(${2:int} value) : ${2:value}_(${2:value}) {}',
      '    ${2:int} get() const { return ${2:value}_; }',
      'private:',
      '    ${2:int} ${2:value}_;',
      '};',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'struct', name: '结构体',
    desc: 'POD 结构 + 使用',
    body: [
      'struct ${1:Item} {',
      '    ${2:int} ${3:id};',
      '    ${4:string} ${5:name};',
      '};',
      '',
      '${1:Item} ${6:x}{${3:1}, ${5:"foo"}};',
      'cout << ${6:x}.${3:id} << " " << ${6:x}.${5:name} << endl;',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'ifelse', name: 'if / else',
    desc: '二选一分支',
    body: [
      'if (${1:condition}) {',
      '    ${2:}',
      '} else {',
      '    ${3:}',
      '}',
      '$0',
    ].join('\n'),
  },
]

const JS_SNIPPETS = [
  {
    prefix: 'log', name: 'console.log',
    desc: '打印一行',
    body: 'console.log(${1:value});$0',
  },
  {
    prefix: 'fn', name: '普通函数',
    desc: '函数声明 + 返回',
    body: [
      'function ${1:name}(${2:arg}) {',
      '    ${3:return ${2:arg};}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'afn', name: 'async 函数',
    desc: 'await 调用 + try/catch',
    body: [
      'async function ${1:name}(${2:arg}) {',
      '    try {',
      '        const ${3:res} = await fetch(${4:url});',
      '        return await ${3:res}.json();',
      '    } catch (${5:e}) {',
      '        console.error(${5:e});',
      '    }',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'fori', name: '经典 for',
    desc: '带下标 i 的计数循环',
    body: [
      'for (let ${1:i} = 0; ${1:i} < ${2:arr}.length; ${1:i}++) {',
      '    console.log(${2:arr}[${1:i}]);',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'foreach', name: 'for...of / for...in',
    desc: '遍历元素（of）与遍历键（in）',
    body: [
      'for (const ${1:item} of ${2:list}) {',
      '    console.log(${1:item});',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'map', name: '数组 map',
    desc: '映射成新数组',
    body: '${1:out} = ${2:arr}.map(x => ${3:x * 2});$0',
  },
  {
    prefix: 'filter', name: '数组 filter',
    desc: '按条件筛选',
    body: '${1:out} = ${2:arr}.filter(x => ${3:x > 0});$0',
  },
  {
    prefix: 'reduce', name: '数组 reduce',
    desc: '累计成单值（求和/拼字符串）',
    body: 'const ${1:sum} = ${2:arr}.reduce((acc, x) => acc + x, ${3:0});$0',
  },
  {
    prefix: 'destructure', name: '解构赋值',
    desc: '对象与数组解构',
    body: [
      'const { ${1:name}, ${2:age} } = ${3:obj};',
      'const [${4:first}, ${5:second}] = ${6:arr};',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'json', name: 'JSON 存取',
    desc: '序列化与反序列化',
    body: [
      'const ${1:text} = JSON.stringify(${2:data}, null, 2);',
      'const ${3:back} = JSON.parse(${1:text});',
      'console.log(${3:back});',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'try', name: 'try / catch',
    desc: '异常捕获',
    body: [
      'try {',
      '    ${1:}',
      '} catch (${2:e}) {',
      '    console.error(${2:e});',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'ifelse', name: 'if / else',
    desc: '二选一分支',
    body: [
      'if (${1:condition}) {',
      '    ${2:}',
      '} else {',
      '    ${3:}',
      '}',
      '$0',
    ].join('\n'),
  },
  {
    prefix: 'class', name: '类定义',
    desc: 'constructor + 方法',
    body: [
      'class ${1:Name} {',
      '    constructor(${2:value}) {',
      '        this.${2:value} = ${2:value};',
      '    }',
      '',
      '    ${3:show}() {',
      '        return this.${2:value};',
      '    }',
      '}',
      '$0',
    ].join('\n'),
  },
]

// 内置片段总表：按 Monaco 的语言 id 索引（c/cpp 与后端工具链 id 一致）
export const BUILTIN_SNIPPETS = {
  python: PYTHON_SNIPPETS,
  java: JAVA_SNIPPETS,
  c: C_SNIPPETS,
  cpp: CPP_SNIPPETS,
  javascript: JS_SNIPPETS,
}

// 常用 API 词：不是代码块，而是「输两个字母就弹出中文说明」的术语条目。
// Python 自带关键字补全来自 Monaco basic-languages，这里只补它没有的库函数口径。
const TERMS = {
  python: [
    { label: 'range', detail: 'range(stop) / range(start, stop[, step])，整数序列', insert: 'range(${1:n})' },
    { label: 'len', detail: 'len(obj) 取长度', insert: 'len(${1:obj})' },
    { label: 'enumerate', detail: '同时取下标与元素', insert: 'enumerate(${1:seq})' },
    { label: 'zip', detail: '并排配对多个序列', insert: 'zip(${1:a}, ${2:b})' },
    { label: 'sorted', detail: '返回新列表；list.sort() 原地排', insert: 'sorted(${1:items}, key=lambda x: ${2:x})' },
    { label: 'isinstance', detail: '类型判断，比 type() == 更接受继承', insert: 'isinstance(${1:x}, ${2:int})' },
    { label: 'f-string', detail: 'f"文本{变量:格式}"，格式如 .2f 表两位小数', insert: 'f"${1:值}={${2:x}:${3:.2f}}"' },
    { label: 'numpy', detail: '数值数组：shape / mean / sum / reshape', insert: 'import numpy as np' },
    { label: 'pandas', detail: '表格数据：read_csv / head / describe / groupby', insert: 'import pandas as pd' },
    { label: 'matplotlib', detail: '绘图：plot / scatter / hist / show', insert: 'import matplotlib.pyplot as plt' },
  ],
  java: [
    { label: 'println', detail: 'System.out.println(x) 换行输出', insert: 'System.out.println(${1:x});' },
    { label: 'String', detail: '字符串不可变；拼接用 +，性能敏感用 StringBuilder', insert: 'String ${1:s} = "${2:}";' },
    { label: 'StringBuilder', detail: '可变字符串，循环拼接时用它', insert: 'StringBuilder ${1:sb} = new StringBuilder();' },
    { label: 'List', detail: '接口用 List，实现用 ArrayList', insert: 'List<${1:String}> ${2:list} = new ArrayList<>();' },
    { label: 'Map', detail: '键值映射，常用 HashMap', insert: 'Map<${1:String}, ${2:Integer}> ${3:map} = new HashMap<>();' },
    { label: 'Arrays', detail: '工具类：sort / toString / fill', insert: 'Arrays.sort(${1:arr});' },
  ],
  c: [
    { label: 'stdio.h', detail: 'printf / scanf / fopen', insert: '#include <stdio.h>' },
    { label: 'stdlib.h', detail: 'malloc / free / exit / atoi', insert: '#include <stdlib.h>' },
    { label: 'string.h', detail: 'strlen / strcpy / strcmp / snprintf', insert: '#include <string.h>' },
    { label: 'sizeof', detail: '字节数；数组长度 = sizeof(a)/sizeof(a[0])', insert: 'sizeof(${1:x})' },
    { label: 'fprintf', detail: '带 FILE*，报错写 stderr', insert: 'fprintf(stderr, "${1:%s}\\n", ${2:msg});' },
  ],
  cpp: [
    { label: 'iostream', detail: 'cin / cout / cerr', insert: '#include <iostream>' },
    { label: 'vector', detail: '动态数组，push_back / size / operator[]', insert: 'vector<${1:int}> ${2:v};' },
    { label: 'string', detail: 'std::string，length / substr / +=', insert: 'string ${1:s} = "${2:}";' },
    { label: 'algorithm', detail: 'sort / find / max_element / reverse', insert: '#include <algorithm>' },
    { label: 'auto', detail: '类型推导，范围 for 里最常用', insert: 'auto ${1:x} = ${2:value};' },
  ],
  javascript: [
    { label: 'const', detail: '不再重新赋值的绑定（对象内容仍可改）', insert: 'const ${1:name} = ${2:value};' },
    { label: 'let', detail: '块级作用域可变绑定', insert: 'let ${1:name} = ${2:value};' },
    { label: 'arrow', detail: '箭头函数，词法 this', insert: '(${1:x}) => ${2:x * 2}' },
    { label: 'Promise', detail: '异步结果；then/catch 或 await', insert: 'await ${1:task}' },
    { label: 'JSON', detail: 'stringify / parse', insert: 'JSON.${1|stringify,parse|}(${2:data})' },
    { label: 'Array', detail: 'from / isArray / includes', insert: 'Array.${1:from}(${2:iterable})' },
  ],
}

/**
 * 剥掉 snippet 占位符语法，返回 { text, stops }（stops 为各停靠点在结果里的位置与长度）。
 * 用于「缩写直接 Tab 展开」这条捷径：插入干净文本并把第一个停靠点选中，效果接近 IDEA；
 * 走补全列表那条路则由 Monaco 原生 snippet 接管多停靠点。
 * 放 utils 而不是 .vue 里：纯文本函数，得能脱离浏览器被逐项校到。
 */
export function stripPlaceholders(body) {
  let text = ''
  const stops = []
  const re = /\$\{(\d+)(?::([^}]*))?\}|\$(\d+)|\$(\w+)/g
  let last = 0
  let m
  while ((m = re.exec(body))) {
    text += body.slice(last, m.index)
    if (m[1] !== undefined) {
      const content = m[2] === undefined ? '' : m[2]
      stops.push({ order: Number(m[1]), start: text.length, len: content.length })
      text += content
    } else if (m[3] !== undefined) {
      if (m[3] !== '0') stops.push({ order: Number(m[3]), start: text.length, len: 0 })
    } else {
      // $name 形式的变量（如 $TM_LINE_NUMBER）Monaco 会自己解析，这里原样留着
      text += m[0]
    }
    last = re.lastIndex
  }
  text += body.slice(last)
  stops.sort((a, b) => (a.order - b.order) || (a.start - b.start))
  return { text, stops }
}

export { TERMS }

// ─────────────────────── 自定义片段（localStorage）───────────────────────

/** 语言 id 归一：后端/单元可能传 c++ / C / 空值，一律落到已知 id，未知退 python。 */
export function normalizeLang(lang) {
  const key = String(lang || '').toLowerCase().trim()
  if (key === 'c++') return 'cpp'
  if (key === 'js' || key === 'node') return 'javascript'
  if (key === 'py') return 'python'
  return BUILTIN_SNIPPETS[key] ? key : 'python'
}

/** 触发词：字母或下划线开头，可含数字/下划线/连字符，≤LIMITS.prefix。 */
export function isValidPrefix(prefix) {
  const p = String(prefix || '')
  if (!p || p.length > LIMITS.prefix) return false
  return /^[A-Za-z_][A-Za-z0-9_-]*$/.test(p)
}

/** 单条校验：返回 { ok, error, item }；item 已 trim，prefix 小写归一交给调用方决定。 */
export function validateSnippet(raw, lang) {
  const item = {
    prefix: String((raw && raw.prefix) || '').trim(),
    name: String((raw && raw.name) || '').trim(),
    body: String((raw && raw.body) || ''),
    desc: String((raw && raw.desc) || '').trim(),
    lang: normalizeLang(lang !== undefined ? lang : (raw && raw.lang)),
    custom: true,
  }
  if (!item.prefix) return { ok: false, error: '缩写不能为空' }
  if (!isValidPrefix(item.prefix)) {
    return { ok: false, error: `缩写只能字母/下划线开头，可含数字、下划线、连字符，不超过 ${LIMITS.prefix} 字` }
  }
  if (!item.body.trim()) return { ok: false, error: '展开后的代码不能为空' }
  if (item.body.length > LIMITS.body) {
    return { ok: false, error: `代码不超过 ${LIMITS.body} 字（当前 ${item.body.length}）` }
  }
  item.name = item.name || item.prefix
  return { ok: true, error: '', item }
}

function readStore() {
  try {
    const raw = window.localStorage.getItem(CUSTOM_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw)
    return (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) ? parsed : {}
  } catch (e) {
    // 无痕模式 / 超配额 / 脏数据：一律当「没有自定义片段」，不能把编辑器带崩
    return {}
  }
}

function writeStore(map) {
  try {
    window.localStorage.setItem(CUSTOM_KEY, JSON.stringify(map))
    _customCache = null          // 写成功就作废，下一次读重取；失败同样作废（读回真实现状）
    return { ok: true, error: '' }
  } catch (e) {
    _customCache = null
    return { ok: false, error: `保存失败（浏览器存储不可用或已满）：${e && e.message ? e.message : e}` }
  }
}

// 进程内缓存：Tab 展开与每次击键的补全都要读片段，不能次次 JSON.parse 整个 localStorage
let _customCache = null

/** 全部自定义片段，按语言分组：{ python: [item...], ... } */
export function loadCustomSnippets() {
  if (_customCache) return _customCache
  const out = {}
  const store = readStore()
  for (const lang of Object.keys(BUILTIN_SNIPPETS)) {
    const arr = Array.isArray(store[lang]) ? store[lang] : []
    out[lang] = arr.filter(x => x && isValidPrefix(x.prefix) && String(x.body || '').trim())
      .map(x => ({
        prefix: String(x.prefix).trim(),
        name: String(x.name || x.prefix).trim(),
        body: String(x.body),
        desc: String(x.desc || '').trim(),
        lang,
        custom: true,
      }))
  }
  _customCache = out
  return out
}

/** 新增或按 (lang, prefix) 覆盖一条自定义片段。 */
export function upsertCustomSnippet(raw, lang) {
  const checked = validateSnippet(raw, lang)
  if (!checked.ok) return checked
  const store = readStore()
  const list = Array.isArray(store[checked.item.lang]) ? store[checked.item.lang] : []
  const idx = list.findIndex(x => String(x.prefix).toLowerCase() === checked.item.prefix.toLowerCase())
  if (idx >= 0) {
    list[idx] = checked.item
  } else {
    if (list.length >= LIMITS.perLang) {
      return { ok: false, error: `${LANG_LABELS[checked.item.lang]} 的自定义片段已达 ${LIMITS.perLang} 条上限，先删几条` }
    }
    const total = Object.keys(store).reduce((n, k) => n + (Array.isArray(store[k]) ? store[k].length : 0), 0)
    if (total >= LIMITS.total) {
      return { ok: false, error: `自定义片段总数已达 ${LIMITS.total} 条上限` }
    }
    list.push(checked.item)
  }
  store[checked.item.lang] = list
  return writeStore(store)
}

export function removeCustomSnippet(lang, prefix) {
  const key = normalizeLang(lang)
  const store = readStore()
  const list = Array.isArray(store[key]) ? store[key] : []
  store[key] = list.filter(x => String(x.prefix).toLowerCase() !== String(prefix || '').toLowerCase())
  return writeStore(store)
}

/**
 * 某个语言当前可用的全部片段：自定义在前（同缩写覆盖内置）。
 * 覆盖而非并列：同一个 `for` 出现两条时，用户自己写的那条才是他要的。
 */
export function listSnippets(lang) {
  const key = normalizeLang(lang)
  const custom = loadCustomSnippets()[key] || []
  const taken = new Set(custom.map(x => x.prefix.toLowerCase()))
  const builtin = (BUILTIN_SNIPPETS[key] || []).filter(x => !taken.has(x.prefix.toLowerCase()))
  return custom.concat(builtin)
}

/**
 * 按当前输入的单词取片段：大小写不敏感、前缀匹配（输入 `fo` 命中 `for`）。
 * 空单词返回全量，供「点右键/按 Ctrl+空格」时浏览清单。
 */
export function matchSnippets(lang, word) {
  const w = String(word || '').toLowerCase()
  return listSnippets(lang).filter(s => !w || s.prefix.toLowerCase().startsWith(w))
}

/** Tab 展开模板用：唯一精确匹配才给正文，避免 `f` 这种歧义输入被强行展开。 */
export function exactSnippet(lang, word) {
  const w = String(word || '').toLowerCase()
  if (!w) return null
  const hit = listSnippets(lang).filter(s => s.prefix.toLowerCase() === w)
  return hit.length === 1 ? hit[0] : null
}

/**
 * 交给 Monaco 的建议数据（本文件不 import monaco，保持可单测）：
 * isSnippet 为 true 时调用方需带 InsertAsSnippet；自定义片段按纯文本插，
 * 因为用户正文里的 `$` 大多是想写钱/正则，当占位符解会插出残文。
 */
export function buildSuggestions(lang, word) {
  const key = normalizeLang(lang)
  const items = matchSnippets(key, word).map(s => ({
    label: s.prefix,
    detail: s.custom ? `自定义 · ${s.name}` : `代码块 · ${s.name}`,
    documentation: s.desc || s.name,
    insertText: s.body,
    isSnippet: !s.custom,
    sortText: (s.custom ? '0' : '1') + s.prefix,
  }))
  const terms = (TERMS[key] || [])
    .filter(t => !word || t.label.toLowerCase().startsWith(String(word).toLowerCase()))
    .map(t => ({
      label: t.label,
      detail: t.detail,
      documentation: t.detail,
      insertText: t.insert,
      // 术语条目里的 ${1:} 是刻意写的占位符，按 snippet 插
      isSnippet: true,
      sortText: '2' + t.label,
    }))
  return items.concat(terms)
}
