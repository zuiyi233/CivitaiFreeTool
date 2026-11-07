#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""符号地图生成器：docs/symbol-map.md 与 AGENTS.md 摘要块的唯一产出者。

    python scripts/symbol-map.py --write    重新生成文档 + 全局提示词摘要块
    python scripts/symbol-map.py --check     严格比对（行号漂移、符号增删 → 退出码 1）
    python scripts/symbol-map.py --verify    语义比对（符号存在性 / 镜像同步 / 摘要块在位）
                                             行号漂移只警告不失败
    python scripts/symbol-map.py --audit     打印候选符号排名，供人工挑选进表

解析手段（不是正则猜导出位置）：
    Python → 标准库 ast；JS → .tools/node_modules/typescript 的 AST（npm i typescript@5 --prefix .tools）。
    TypeScript 缺失时 JS 侧退化为行扫描，并在文档「解析限制」一节标注。
    CSS/HTML/Markdown 没有解析器：取值集合用带锚定的正则，同样在该节标注。

每台机器要跑一次：git config core.hooksPath .githooks
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC_PATH = ROOT / "docs" / "symbol-map.md"
AGENT_PATH = ROOT / "AGENTS.md"
JS_HELPER = ROOT / ".tools" / "symbol-map-js.cjs"
BLOCK_BEGIN = "<!-- SYMBOL-MAP:BEGIN 由 scripts/symbol-map.py 生成，勿手改 -->"
BLOCK_END = "<!-- SYMBOL-MAP:END -->"

# 输出统一 UTF-8（与 cft_cli.py 同惯例）：Windows 控制台默认 GBK，中文状态行会被有损转码吃掉。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ---------------------------------------------------------------- 扫描范围
EXCLUDE_DIRS = {
    ".git", ".githooks", ".github", ".pytest_cache", ".ruff_cache", ".serena", ".tools",
    ".qoder", ".test_tmp", ".zcode", "__pycache__", "build", "dist", "downloads",
    "detail_thumb_cache", "gallery_cache", "history_assets", "native", "node_modules",
    "reference", "releases", "screens_ui", "screenshots", "video_probe",
    "NVIDIA Corporation", "fonts", "icons",
}
# 「引用方」范围：测试是真的会因契约变化而挂，所以算进口方，但不算定义处。
TEST_CONSUMER_DIRS = ("tests",)

def _walk(exts):
    """返回排序后的仓库相对路径（跳过 EXCLUDE_DIRS）。"""
    found = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        rel = Path(dirpath).relative_to(ROOT)
        if any(part in EXCLUDE_DIRS for part in rel.parts):
            dirnames[:] = []
            continue
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for fn in filenames:
            if fn.endswith(exts):
                found.append((rel / fn).as_posix())
    return sorted(found)


def read(rel):
    for enc in ("utf-8", "utf-8-sig", "gbk"):
        try:
            return (ROOT / rel).read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
        except OSError:
            return ""
    return ""


# ---------------------------------------------------------------- Python AST
class PyScanner(ast.NodeVisitor):
    """一次遍历取：定义、字符串字面量、属性访问、裸名引用、import。"""

    def __init__(self):
        self.stack = []
        self.defs = []          # (name, kind, line, end, scope)
        self.assign_nodes = {}  # 模块级赋值节点，供静态求值
        self.strings = []       # (value, line, scope)
        self.attrs = []         # ((base, attr), line, scope)
        self.names = []         # (name, line, scope)
        self.calls = []         # (函数名, 首个字符串实参, line, scope)
        self.imports = set()    # 顶层模块名
        self.bindings = {}      # 模块根名 -> {该文件里绑定到的本地名（含 as 别名）}
        self.froms = []         # (module, name, line)

    def _scope(self):
        return ".".join(self.stack)

    def _scoped(self, name, kind, node):
        self.defs.append((name, kind, node.lineno, node.end_lineno or node.lineno, self._scope()))
        self.stack.append(name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_FunctionDef(self, node):
        self._scoped(node.name, "func", node)

    def visit_AsyncFunctionDef(self, node):
        self._scoped(node.name, "func", node)

    def visit_ClassDef(self, node):
        self._scoped(node.name, "class", node)

    def visit_Assign(self, node):
        for target in node.targets:
            if isinstance(target, ast.Name):
                self._record_var(target.id, node)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if isinstance(node.target, ast.Name):
            self._record_var(node.target.id, node)
        self.generic_visit(node)

    def _record_var(self, name, node):
        scope = self._scope()
        self.defs.append((name, "var", node.lineno, node.end_lineno or node.lineno, scope))
        if not scope and node.value is not None and name not in self.assign_nodes:
            self.assign_nodes[name] = node.value

    def visit_Constant(self, node):
        if isinstance(node.value, str):
            self.strings.append((node.value, node.lineno, self._scope()))
        self.generic_visit(node)

    def visit_Attribute(self, node):
        if isinstance(node.value, ast.Name) and isinstance(node.attr, str):
            self.attrs.append(((node.value.id, node.attr), node.lineno, self._scope()))
        self.generic_visit(node)

    def visit_Name(self, node):
        self.names.append((node.id, node.lineno, self._scope()))
        self.generic_visit(node)

    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str):
            self.calls.append((node.func.id, node.args[0].value, node.lineno, self._scope()))
        self.generic_visit(node)

    def visit_Import(self, node):
        for alias in node.names:
            root = alias.name.split(".")[0]
            self.imports.add(root)
            self.bindings.setdefault(root, set()).add(alias.asname or root)
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        mod = (node.module or "").split(".")[0]
        for alias in node.names:
            self.froms.append((mod, alias.name, alias.asname or alias.name, node.lineno))
            if mod:
                self.imports.add(mod)
                self.bindings.setdefault(mod, set()).add(alias.asname or alias.name)
        self.generic_visit(node)


class PyIndex:
    def __init__(self, def_files, consumer_files):
        self.def_files = def_files
        self.consumer_files = consumer_files
        self.defs = defaultdict(dict)     # file -> name -> (kind, line, end, scope)
        self.nodes = {}                   # file -> {name: ast node}
        self.strings = defaultdict(lambda: defaultdict(list))   # file -> value -> [(line, scope)]
        self.attrs = defaultdict(lambda: defaultdict(list))     # file -> (base,attr) -> [(line,scope)]
        self.names = defaultdict(lambda: defaultdict(list))     # file -> name -> [(line,scope)]
        self.calls = defaultdict(lambda: defaultdict(list))     # file -> fn -> [(first_arg,line,scope)]
        self.imports = defaultdict(set)   # file -> {module}
        self.bindings = {}                # file -> {module: {本地名（含 as 别名）}}
        self.froms = defaultdict(set)     # file -> {(module, name)}
        self.parse_errors = []
        self._scan()

    def _scan(self):
        for rel in sorted(set(self.def_files) | set(self.consumer_files)):
            tree = None
            try:
                tree = ast.parse(read(rel), filename=rel)
            except Exception as exc:  # 语法错误 / 编码问题：如实记录，不静默跳过
                self.parse_errors.append((rel, str(exc)))
                continue
            sc = PyScanner()
            sc.visit(tree)
            for name, kind, line, end, scope in sc.defs:
                if not scope and name not in self.defs[rel]:
                    self.defs[rel][name] = (kind, line, end, scope)
            self.nodes[rel] = sc.assign_nodes
            for value, line, scope in sc.strings:
                self.strings[rel][value].append((line, scope))
            for key, line, scope in sc.attrs:
                self.attrs[rel][key].append((line, scope))
            for name, line, scope in sc.names:
                self.names[rel][name].append((line, scope))
            for fn, first, line, scope in sc.calls:
                self.calls[rel][fn].append((first, line, scope))
            self.imports[rel] = sc.imports
            self.bindings[rel] = {m: set(names) for m, names in sc.bindings.items()}
            self.froms[rel] = {(m, orig, local) for m, orig, local, _l in sc.froms}

    # ---- 查询
    def locate(self, rel, name):
        d = self.defs.get(rel, {}).get(name)
        if not d:
            return None
        _kind, line, end, _scope = d
        return "%s:%d-%d" % (rel, line, end)

    def exists(self, rel, name):
        return name in self.defs.get(rel, {})

    def const_of(self, rel, name):
        """把模块级字面量赋值静态求值成 set / dict / 标量（同文件的 dict(X) 派生也认）。"""
        env = self.nodes.get(rel, {})
        node = env.get(name)
        return _const_value(node, env) if node is not None else None

    def consumers(self, module, symbol):
        """真实引用：`<module 或其 as 别名>.SYMBOL`，或 `from module import SYMBOL [as X]` 后的使用。"""
        own = module + ".py"
        out = []
        for rel in sorted(self.names):
            if rel == own:
                continue
            hits = []
            for base in self.bindings.get(rel, {}).get(module, {module}):
                hits.extend(self.attrs[rel].get((base, symbol), []))
            if not hits:
                locals_ = {loc for m, orig, loc in self.froms[rel] if m == module and orig == symbol}
                for nm in locals_:
                    hits.extend(self.names[rel].get(nm, []))
            if hits:
                hits.sort()
                out.append((rel, hits[0][0], hits[0][1]))
        return out

    def symbol_importers(self, module):
        """按模块聚合：有多少个其他文件 import 了它（用于第八节的「进口方」计数）。"""
        return self.module_users(module)

    def literal_users(self, value):
        out = []
        for rel in sorted(self.strings):
            if value in self.strings[rel]:
                line, scope = self.strings[rel][value][0]
                out.append((rel, line, scope))
        return out

    def module_users(self, module):
        out = []
        for rel in sorted(self.imports):
            if rel == module + ".py":
                continue
            if module in self.imports[rel]:
                out.append((rel, 0, ""))
        return out

    def all_files(self):
        return sorted(self.defs)


def _const_value(node, env=None, _depth=0):
    """支持字面量容器、frozenset/tuple/list/set/dict 包裹，以及 dict(X) 这类同文件模块级派生。"""
    env = env or {}
    if _depth > 4:
        return None
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        target = env.get(node.id)
        return _const_value(target, env, _depth + 1) if target is not None else None
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        vals = []
        for elt in node.elts:
            v = _const_value(elt, env)
            if v is None and not isinstance(elt, ast.Constant):
                return None
            vals.append(v)
        return vals
    if isinstance(node, ast.Dict):
        out = {}
        for k, v in zip(node.keys, node.values):
            kv = _const_value(k, env)
            if kv is None and not isinstance(k, ast.Constant):
                return None
            out[kv] = _const_value(v, env)
        return out
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USUB):
        v = _const_value(node.operand, env)
        return -v if isinstance(v, (int, float)) else None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.func.id in ("frozenset", "tuple", "list", "set") and len(node.args) == 1:
            return _const_value(node.args[0], env)
        if node.func.id == "dict":
            if len(node.args) == 1:
                return _const_value(node.args[0], env)
            if not node.args:
                return {k.arg: _const_value(k.value, env) for k in node.keywords}
    return None


def const_set(value):
    """把 _const_value 的结果统一成「键集合」。行式清单（STATE_FILES 那种元组行）取第一列。"""
    if value is None:
        return None
    if isinstance(value, dict):
        return {str(k) for k in value}
    if isinstance(value, (list, tuple, set, frozenset)):
        out = set()
        for v in value:
            if isinstance(v, (list, tuple)) and v and isinstance(v[0], str):
                out.add(v[0])
            else:
                out.add(str(v))
        return out
    return None


# ---------------------------------------------------------------- JS (TypeScript AST)
JS_HELPER_SRC = r"""
// 由 scripts/symbol-map.py 在运行时写出；勿手改，勿提交（.tools/ 已 gitignore）。
const fs = require('fs');
const path = require('path');
const tsPath = process.argv[2];
const listPath = process.argv[3];
const ts = require(tsPath);
const files = JSON.parse(fs.readFileSync(listPath, 'utf8'));
const out = {};
for (const f of files) {
  let text;
  try { text = fs.readFileSync(f, 'utf8'); } catch (e) { continue; }
  const sf = ts.createSourceFile(f, text, ts.ScriptTarget.ES2022, true, ts.ScriptKind.JS);
  const rec = { decls: [], strings: [], strVars: [], objects: [], rows: [], fields: [] };
  const line = (n) => sf.getLineAndCharacterOfPosition(n.getStart(sf)).line + 1;
  const stack = [];
  const scope = () => stack.filter(Boolean).join('.');
  const isStr = (n) => n && ts.isStringLiteral(n);
  const seenTop = new Set();
  function walk(node) {
    if (ts.isFunctionDeclaration(node) && node.name) {
      rec.decls.push({ name: node.name.text, line: line(node), kind: 'func', scope: scope() });
      stack.push(node.name.text); node.forEachChild(walk); stack.pop(); return;
    }
    if (ts.isClassDeclaration(node) && node.name) {
      rec.decls.push({ name: node.name.text, line: line(node), kind: 'class', scope: scope() });
      stack.push(node.name.text); node.forEachChild(walk); stack.pop(); return;
    }
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name)) {
      const nm = node.name.text;
      if (!stack.length && !seenTop.has(nm)) { seenTop.add(nm); rec.decls.push({ name: nm, line: line(node), kind: 'var', scope: '' }); }
      const i = node.initializer;
      if (i && isStr(i)) rec.strVars.push({ name: nm, value: i.text, line: line(node), scope: scope() });
      if (i && ts.isObjectLiteralExpression(i)) {
        const props = [], strvals = {};
        for (const p of i.properties) {
          if (!p.name) continue;
          const pn = ts.isStringLiteral(p.name) ? p.name.text : p.name.getText(sf);
          props.push(pn);
          if (p.initializer && isStr(p.initializer)) strvals[pn] = p.initializer.text;
        }
        rec.objects.push({ name: nm, props, strvals, line: line(node), scope: scope() });
      }
      if (i && ts.isArrayLiteralExpression(i)) {
        const elKeys = [];
        for (const el of i.elements) {
          if (ts.isArrayLiteralExpression(el) && el.elements.length >= 4 && isStr(el.elements[1])) elKeys.push(el.elements[1].text);
        }
        if (elKeys.length >= 10) rec.fields.push({ name: nm, keys: elKeys, line: line(node), scope: scope() });
        // SETTING_FIELDS 形状：[组, key, 标签, 类型, [[opt, 标签], …] 或 [opt, …]]
        for (const el of i.elements) {
          if (!ts.isArrayLiteralExpression(el) || el.elements.length < 5) continue;
          if (!isStr(el.elements[1]) || !ts.isArrayLiteralExpression(el.elements[4])) continue;
          const vals = [];
          for (const o of el.elements[4].elements) {
            if (ts.isArrayLiteralExpression(o) && o.elements.length && isStr(o.elements[0])) vals.push(o.elements[0].text);
            else if (isStr(o)) vals.push(o.text);
          }
          rec.rows.push({ key: el.elements[1].text, values: vals, line: line(el), scope: scope() });
        }
      }
      if (i && (ts.isArrowFunction(i) || ts.isFunctionExpression(i))) {
        stack.push(nm); node.forEachChild(walk); stack.pop(); return;
      }
    }
    if (ts.isStringLiteral(node)) rec.strings.push({ value: node.text, line: line(node), scope: scope() });
    else if (ts.isNoSubstitutionTemplateLiteral(node)) rec.strings.push({ value: node.text, line: line(node), scope: scope() });
    node.forEachChild(walk);
  }
  sf.statements.forEach(walk);
  out[path.relative(process.cwd(), f).replace(/\\/g, '/')] = rec;
}
process.stdout.write(JSON.stringify(out));
"""


class JsIndex:
    def __init__(self, files):
        self.files = files
        self.decls = defaultdict(dict)
        self.strings = defaultdict(lambda: defaultdict(list))
        self.str_vars = defaultdict(dict)
        self.objects = defaultdict(dict)
        self.rows = defaultdict(dict)
        self.fields = defaultdict(dict)
        self.degraded = False
        self.note = ""
        self._run()

    def _run(self):
        ts_dir = ROOT / ".tools" / "node_modules" / "typescript"
        if not (ts_dir / "lib" / "typescript.js").exists():
            self.degraded = True
            self.note = "未安装 .tools/node_modules/typescript，JS 侧退化为行扫描"
            self._scan_lines()
            return
        JS_HELPER.parent.mkdir(parents=True, exist_ok=True)
        JS_HELPER.write_text(JS_HELPER_SRC, encoding="utf-8")
        lst = ROOT / ".tools" / "symbol-map-files.json"
        lst.write_text(json.dumps([str(ROOT / f) for f in self.files]), encoding="utf-8")
        try:
            proc = subprocess.run(
                [os.environ.get("NODE", "node"), str(JS_HELPER), str(ts_dir), str(lst)],
                cwd=str(ROOT), capture_output=True, text=True, timeout=180, encoding="utf-8",
            )
        except Exception as exc:
            self.degraded = True
            self.note = "node/typescript 调用失败（%s），JS 侧退化为行扫描" % type(exc).__name__
            self._scan_lines()
            return
        if proc.returncode != 0:
            self.degraded = True
            self.note = "TypeScript AST 解析报错（%s），JS 侧退化为行扫描" % (proc.stderr.strip()[:120] or "无输出")
            self._scan_lines()
            return
        data = json.loads(proc.stdout)
        for rel, rec in data.items():
            for d in rec["decls"]:
                self.decls[rel].setdefault(d["name"], (d["kind"], d["line"], d["scope"]))
            for s in rec["strings"]:
                self.strings[rel][s["value"]].append((s["line"], s["scope"]))
            for v in rec["strVars"]:
                self.str_vars[rel].setdefault(v["name"], v["value"])
            for o in rec["objects"]:
                self.objects[rel].setdefault(o["name"], (o["props"], o["strvals"], o["line"]))
            for r in rec["rows"]:
                self.rows[rel][r["key"]] = (r["values"], r["line"])
            for fl in rec.get("fields", []):
                self.fields[rel].setdefault(fl["name"], (fl["keys"], fl["line"]))

    def _scan_lines(self):
        """降级路径：只用于「值集合」比对，不用于导出定位。行号会标注为近似。"""
        decl_re = re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(.*)$")
        fn_re = re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)")
        str_re = re.compile(r"'([^'\n]{1,200})'|\"([^\"\n]{1,200})\"")
        for rel in self.files:
            for i, raw in enumerate(read(rel).splitlines(), 1):
                m = decl_re.match(raw)
                if m:
                    name, rest = m.group(1), m.group(2)
                    self.decls[rel].setdefault(name, ("var", i, ""))
                    sm = re.match(r"^\s*['\"]([^'\"]+)['\"]\s*;?\s*$", rest)
                    if sm:
                        self.str_vars[rel].setdefault(name, sm.group(1))
                    om = re.match(r"^\s*\{(.*)$", rest, re.S)
                    if om:
                        props = re.findall(r"(?:^|[,{]\s*)([A-Za-z_$][\w$]*)\s*:", raw)
                        if props:
                            self.objects[rel].setdefault(name, (props, {}, i))
                else:
                    fm = fn_re.match(raw)
                    if fm:
                        self.decls[rel].setdefault(fm.group(1), ("func", i, ""))
                for mm in str_re.finditer(raw):
                    val = mm.group(1) or mm.group(2)
                    self.strings[rel][val].append((i, ""))

    def locate(self, rel, name):
        d = self.decls.get(rel, {}).get(name)
        return None if not d else "%s:%d" % (rel, d[1])

    def str_values(self, rel, obj_name):
        o = self.objects.get(rel, {}).get(obj_name)
        return None if not o else set(o[0])

    def literal_users(self, value, only=None):
        out = []
        for rel in sorted(self.strings):
            if only and rel not in only:
                continue
            if value in self.strings[rel]:
                line, scope = self.strings[rel][value][0]
                out.append((rel, line, scope))
        return out


# ---------------------------------------------------------------- CSS / HTML / MD（无解析器）
def css_theme_values(files):
    out = set()
    for rel in files:
        out.update(re.findall(r'\[data-theme="([a-z_]+)"\]', read(rel)))
    return out


def html_select_options(rel, select_id):
    text = read(rel)
    m = re.search(r'<select[^>]*\bid="%s"[^>]*>(.*?)</select>' % re.escape(select_id), text, re.S)
    if not m:
        return set()
    return set(re.findall(r'<option\s+value="([^"]*)"', m.group(1)))


def html_data_pages(rel):
    return set(re.findall(r'data-page="([a-z_]+)"', read(rel)))


def md_cft_names(rel):
    return set(re.findall(r"\b(cft_[a-z0-9_]+)\b", read(rel)))


def _tool_names(py, rel):
    """注册表里的工具名 = _tool("cft_x", ...) 的首个字符串实参，不是全文出现过的 cft_ 字面量。"""
    return {first for first, _line, _scope in py.calls.get(rel, {}).get("_tool", [])}


# ---------------------------------------------------------------- 手工镜像判据
# expect: "sync"    —— 各侧集合必须相等，否则 --verify 失败
#         "pinned"  —— 各侧必须等于下面记录的 expected（允许两侧本来就不同；变了就必须显式改判据）
#         "subset"  —— a ⊆ b，否则失败
# kind 见 SIDES 里的解析器名。
MIRRORS = [
    dict(
        id="M1", title="界面主题名", expect="sync",
        sides=[
            dict(kind="py-const", file="config.py", symbol="THEMES", label="config.py#THEMES"),
            dict(kind="js-row", file="web/app.js", key="theme", label="web/app.js#SETTING_FIELDS[theme]"),
            dict(kind="css-theme", files=["web/style.css", "web/preferences.css"], label="style.css + preferences.css 的 [data-theme=…]"),
            dict(kind="js-row", file="web/appearance.js", key="theme", label="web/appearance.js#SETTING_FIELDS[theme]", optional=True),
        ],
        note="14 个主题名一处增删就要三处跟改；CSS 缺规则块=切过去白底无样式，JS 下拉缺项=用户点不到。",
    ),
    dict(
        id="M2", title="扩展九个开关", expect="sync",
        sides=[
            dict(kind="py-const", file="config.py", symbol="EXT_CONFIG_DEFAULTS", label="config.py#EXT_CONFIG_DEFAULTS"),
            dict(kind="js-props", file="chrome-extension/lib/config.js", symbol="CONFIG_DEFAULTS", label="chrome-extension/lib/config.js#CONFIG_DEFAULTS"),
        ],
        note="扩展 UI 自己声明一份默认值；未知键会被 _knownKeys 丢掉，所以加了 Python 侧忘了 JS 侧时，开关会静默失效。",
    ),
    dict(
        id="M3", title="资源库排序键", expect="sync",
        sides=[
            dict(kind="py-const", file="media_library.py", symbol="SORT_SQL", label="media_library.py#SORT_SQL 键"),
            dict(kind="py-const", file="smart_albums.py", symbol="SORT_KEYS", label="smart_albums.py#SORT_KEYS"),
            dict(kind="html-select", file="web/index.html", select="libSort", label="web/index.html #libSort"),
        ],
        note="排序键直接拼进 ORDER BY，白名单是唯一防注入的闸；SQL 侧有而 UI 没有只是少个选项，UI 有而 SQL 没有会 500。",
    ),
    dict(
        id="M4", title="资源库分组键", expect="sync",
        sides=[
            dict(kind="py-const", file="media_library.py", symbol="GROUP_KEYS", label="media_library.py#GROUP_KEYS"),
            dict(kind="py-const", file="smart_albums.py", symbol="GROUP_KEYS", label="smart_albums.py#GROUP_KEYS"),
            dict(kind="html-select", file="web/index.html", select="libGroup", label="web/index.html #libGroup"),
        ],
        note="同上，分组键两处 Python 各写一遍，不共享。",
    ),
    dict(
        id="M5", title="设置面板字段键 ⊆ 配置默认值键", expect="subset",
        sides=[
            dict(kind="js-field-keys", file="web/app.js", symbol="SETTING_FIELDS", label="web/app.js#SETTING_FIELDS 全部 key"),
            dict(kind="py-const", file="config.py", symbol="DEFAULTS", label="config.py#DEFAULTS 键"),
        ],
        note="面板字段是给 DEFAULTS 里的键做 UI；多出来的 key 没有默认值，只靠 _merge 原样保留用户写过的那一次才存在。"
             "历史上 archive_root 就是这么一个幽灵键（UI 有字段、AI 能写、DEFAULTS 没有），本轮已补进 DEFAULTS 并加裁剪。",
    ),
    dict(
        id="M6", title="AI 工具名（契约 ↔ 技能文档）", expect="sync",
        sides=[
            dict(kind="py-tools", file="ai_contract.py", label="ai_contract.py#TOOLS 工具名"),
            dict(kind="md-cft", file="skills/civitai-free-tool/references/tools.md", label="skills/…/references/tools.md"),
        ],
        note="技能文档是外部 agent 读的第二份清单；文档多写一个名字，agent 调用只会拿到未知工具错。",
    ),
    dict(
        id="M7", title="Chrome 与 Firefox 扩展同名文件", expect="sync",
        sides=[],
        note="6 个文件两边各存一份纯手工克隆，没有构建步骤生成。",
        clones=[
            ["chrome-extension/tabs-common.js", "firefox-extension/tabs-common.js"],
            ["chrome-extension/lib/enrich.js", "firefox-extension/lib/enrich.js"],
            ["chrome-extension/lib/model-status.js", "firefox-extension/lib/model-status.js"],
            ["chrome-extension/lib/page-deps.js", "firefox-extension/lib/page-deps.js"],
            ["chrome-extension/lib/tab-index.js", "firefox-extension/lib/tab-index.js"],
            ["chrome-extension/lib/tabrows.js", "firefox-extension/lib/tabrows.js"],
        ],
    ),
    dict(
        id="M8", title="数据文件清单（状态快照 ↔ 迁移白名单）", expect="sync",
        sides=[
            dict(kind="py-const", file="app_state.py", symbol="STATE_FILES", label="app_state.py#STATE_FILES"),
            dict(kind="py-const", file="data_storage.py", symbol="JSON_NAMES", label="data_storage.py#JSON_NAMES"),
        ],
        note="STATE_FILES 是备份/恢复清单，JSON_NAMES 是「换数据目录」时的迁移白名单。两边必须是同一批文件，"
             "否则备份得到的东西迁移不带、或迁移搬走了没人备份。历史上这里真丢过数据：JSON_NAMES 少 4 个"
             "（analyzed_workflows / model_archive / smart_albums / update_journal），换目录后这 4 份留在旧目录被当成空数据；"
             "另有一个已经没人写的 browser_queue.json（v2.1.1 删了队列模式）——本轮已对齐，本组从此按相等判。",
    ),
    dict(
        id="M9", title="两套最低版本门槛（刻意不同）", expect="pinned",
        sides=[
            dict(kind="py-const", file="ai_contract.py", symbol="MIN_APP_VERSION", label="ai_contract.py#MIN_APP_VERSION"),
            dict(kind="js-strvar", file="chrome-extension/tabs-common.js", symbol="MIN_CFT_BRIDGE_VERSION", label="chrome-extension/tabs-common.js#MIN_CFT_BRIDGE_VERSION", also=["firefox-extension/tabs-common.js"]),
        ],
        expected=[{"2.7.0"}, {"2.6.25"}],
        note="两份门槛，语义不同、名字现在也不同：Python 那份是 MCP/AI 自动化接口的门槛，"
             "JS 那份是扩展依赖的归档桥与 /api/library/check 的门槛。历史上两边都叫 MIN_APP_VERSION，"
             "改一个会让人以为只有一个（本轮已把 JS 侧改名）。这两个数字各自独立演进，"
             "动任何一个都要确认另一份是不是也该动——所以这里按「钉住取值」判，改动必须显式改判据。",
    ),
    dict(
        id="M10", title="页面 id（data-page ↔ 启动默认页下拉）", expect="sync",
        sides=[
            dict(kind="html-pages", file="web/index.html", label="web/index.html 的 data-page"),
            dict(kind="js-row", file="web/app.js", key="default_page", label="web/app.js#SETTING_FIELDS[default_page]"),
        ],
        note="启动默认页下拉必须能选到所有导航页；少一个就是那个页面没法设为启动页（app.js 只做 "
             "querySelector('.nav-tab[data-page=…]')，值合法就直接生效，没有第二份白名单）。"
             "历史上少了 updates 一项，本轮已补齐。",
    ),
    dict(
        id="M11", title="AI 可写配置键 ⊆ 配置默认值键", expect="subset",
        sides=[
            dict(kind="py-const", file="browser_bridge.py", symbol="AUTOMATION_CONFIG_KEYS", label="browser_bridge.py#AUTOMATION_CONFIG_KEYS"),
            dict(kind="py-const", file="config.py", symbol="DEFAULTS", label="config.py#DEFAULTS 键"),
        ],
        note="AUTOMATION_CONFIG_KEYS 是 AI 能写的白名单；白名单里的键必须先在 DEFAULTS 有默认值，"
             "否则就是个只在自动化路径下存在、连长度都不校验的幽灵配置（archive_root 的老例子，本轮已补）。",
    ),
    dict(
        id="M12", title="ComfyUI 类型→目录表", expect="sync",
        sides=[
            dict(kind="py-const", file="model_routing.py", symbol="MODEL_TYPE_TO_FOLDER", label="model_routing.py#MODEL_TYPE_TO_FOLDER 键"),
            dict(kind="py-const", file="model_routing.py", symbol="COMFYUI_TYPE_DIRS", label="model_routing.py#COMFYUI_TYPE_DIRS 键"),
        ],
        note="派生自同一处（COMFYUI_TYPE_DIRS = dict(MODEL_TYPE_TO_FOLDER)），不是手工镜像；列出是为了说明「分流表只有这一份」，改落点形状只动这里。",
    ),
]

SIDES = {}  # 运行期填充（见 build_sides）


# ================================================================ 扫描范围
def product_py():
    return [f for f in _walk((".py",)) if "/" not in f]


def consumer_py():
    out = product_py()
    for d in TEST_CONSUMER_DIRS + ("scripts", "skills"):
        out += [f for f in _walk((".py",)) if f.startswith(d + "/")]
    # 本生成器自己也是仓库里的 py：它的字面量会把端口/路径的扩散点数字污染掉。
    out = [f for f in out if f != "scripts/symbol-map.py"]
    return sorted(set(out))


def js_files():
    out = []
    for d in ("web", "chrome-extension", "firefox-extension"):
        out += [f for f in _walk((".js", ".mjs", ".cjs")) if f.startswith(d + "/")]
    return sorted(out)


def css_files():
    return [f for f in _walk((".css",)) if f.startswith(("web/", "chrome-extension/", "firefox-extension/"))]


def html_files():
    return [f for f in _walk((".html",)) if f.startswith(("web/", "chrome-extension/", "firefox-extension/"))]


class Ctx:
    def __init__(self):
        self.py = PyIndex(product_py(), consumer_py())
        self.js = JsIndex(js_files())
        self.css = css_files()
        self.html = html_files()
        self.all_text_files = sorted(set(self.py.all_files()) | set(self.js.files) | set(self.css) | set(self.html))


# ================================================================ 镜像侧取值
def resolve_side(side, ctx):
    """返回 (集合 或 None, 不可用原因)。"""
    kind = side["kind"]
    f = side.get("file")
    if kind == "py-const":
        val = ctx.py.const_of(f, side["symbol"])
        if val is None:
            return None, "%s#%s 取不到静态字面量值" % (f, side["symbol"])
        s = const_set(val)
        if s is None:
            return {str(val)}, None  # 标量（如版本号字符串）也当单元素集合比
        return s, None
    if kind == "py-tools":
        names = _tool_names(ctx.py, f)
        return (names or None), (None if names else "%s 里取不到 _tool() 名字" % f)
    if kind == "js-props":
        s = ctx.js.str_values(f, side["symbol"])
        return (s or None), (None if s else "JS 侧取不到 %s#%s" % (f, side["symbol"]))
    if kind == "js-strvar":
        names = [f] + side.get("also", [])
        vals = {ctx.js.str_vars.get(n, {}).get(side["symbol"]) for n in names}
        vals.discard(None)
        return (vals or None), (None if vals else "JS 侧取不到字符串变量 %s" % side["symbol"])
    if kind == "js-row":
        got = ctx.js.rows.get(f, {}).get(side["key"])
        if not got:
            return None, "JS 侧取不到下拉 %s（%s）" % (side["key"], f)
        return set(got[0]), None
    if kind == "js-field-keys":
        got = ctx.js.fields.get(f, {}).get(side["symbol"])
        if not got:
            return None, "JS 侧取不到 %s#%s" % (f, side["symbol"])
        return set(got[0]), None
    if kind == "css-theme":
        s = css_theme_values(side["files"])
        return (s or None), (None if s else "CSS 里没有 [data-theme=…] 取值")
    if kind == "html-select":
        s = html_select_options(f, side["select"])
        return (s or None), (None if s else "HTML 里没有 #%s" % side["select"])
    if kind == "html-pages":
        s = html_data_pages(f)
        return (s or None), (None if s else "HTML 里没有 data-page")
    if kind == "md-cft":
        s = md_cft_names(f)
        return (s or None), (None if s else "Markdown 里没有 cft_ 名字")
    return None, "未知取值器 %s" % kind


JS_DEGRADED_KINDS = {"js-props", "js-strvar", "js-row", "js-field-keys"}


def _label_file(label):
    m = re.match(r"\s*([A-Za-z0-9_./-]+\.(?:py|js|css|html|md))", label)
    return m.group(1) if m else label.split("#")[0].strip()


def eval_mirror(m, ctx):
    """算出一组手工镜像的一致性结论。verdict: ok / pinned / drift / unverified"""
    if m.get("clones"):
        rows = []
        drift = []
        for a, b in m["clones"]:
            ha = _sha(a)
            hb = _sha(b)
            if ha is None or hb is None:
                rows.append((a, b, "文件缺失"))
                continue
            (rows if ha == hb else drift).append((a, b, "一致" if ha == hb else "内容不同"))
        if drift:
            return dict(id=m["id"], title=m["title"], verdict="drift",
                        detail="；".join("%s ≠ %s" % (a, b) for a, b, _ in drift),
                        counts=" ".join("%s/%s" % (a.split("/")[-2], b.split("/")[-2]) for a, b, _ in rows),
                        note=m["note"])
        return dict(id=m["id"], title=m["title"], verdict="ok",
                    detail="%d 对文件逐字节相同（无构建步骤生成，纯手工克隆）" % len(rows),
                    counts="%d 对" % len(rows), note=m["note"])

    sides, broken, degraded = [], [], []
    for side in m["sides"]:
        if ctx.js.degraded and side["kind"] in JS_DEGRADED_KINDS:
            if not side.get("optional"):
                degraded.append(side["label"])
            continue
        vals, why = resolve_side(side, ctx)
        if vals is None:
            if not side.get("optional"):
                broken.append("%s（%s）" % (side["label"], why))
            continue
        sides.append((side, vals))
    if degraded:
        return dict(id=m["id"], title=m["title"], verdict="unverified",
                    detail="本轮环境降级，取不到 JS 结构：" + "、".join(degraded),
                    counts="—", note=m["note"])
    if broken:
        return dict(id=m["id"], title=m["title"], verdict="broken",
                    detail="表里声明的比对侧取不到值：" + "、".join(broken),
                    counts="—", note=m["note"])
    if not sides:
        return dict(id=m["id"], title=m["title"], verdict="broken",
                    detail="所有比对侧都取不到值", counts="—", note=m["note"])

    label_sides = [(s["label"], v) for s, v in sides]
    counts = " ｜ ".join("%s=%d" % (_label_file(lab), len(val)) for lab, val in label_sides)

    if m["expect"] == "subset":
        a, b = sides[0][1], sides[1][1]
        extra = sorted(a - b)
        if extra:
            return dict(id=m["id"], title=m["title"], verdict="drift",
                        detail="第一侧多出的键（存不进配置）：" + "、".join("`%s`" % k for k in extra),
                        counts=counts, note=m["note"])
        return dict(id=m["id"], title=m["title"], verdict="ok",
                    detail="%s ⊆ %s" % (m["sides"][0]["label"], m["sides"][1]["label"]),
                    counts=counts, note=m["note"])

    if m["expect"] == "pinned":
        if m.get("pin_diff") is not None:
            a, b = sides[0][1], sides[1][1]
            diff = a - b
            if diff != m["pin_diff"]:
                added = sorted(diff - m["pin_diff"])
                gone = sorted(m["pin_diff"] - diff)
                bits = []
                if added:
                    bits.append("新出现的缺口 " + "、".join("`%s`" % k for k in added))
                if gone:
                    bits.append("已补齐 " + "、".join("`%s`" % k for k in gone))
                return dict(id=m["id"], title=m["title"], verdict="drift",
                            detail="与记录不同：" + "；".join(bits), counts=counts, note=m["note"])
            return dict(id=m["id"], title=m["title"], verdict="pinned",
                        detail="已知缺口（已记录，改动需同步判据）：" + "、".join("`%s`" % k for k in sorted(diff)),
                        counts=counts, note=m["note"])
        bad = []
        for (side, vals), exp in zip(sides, m["expected"]):
            if exp is None:
                continue
            if vals != exp:
                miss = sorted(exp - vals)
                new = sorted(vals - exp)
                bits = []
                if miss:
                    bits.append("少了 " + "、".join("`%s`" % k for k in miss))
                if new:
                    bits.append("多了 " + "、".join("`%s`" % k for k in new))
                bad.append("%s：%s" % (side["label"], " / ".join(bits)))
        if bad:
            return dict(id=m["id"], title=m["title"], verdict="drift",
                        detail="与记录不同 —— " + "；".join(bad), counts=counts, note=m["note"])
        gap = ""
        if len(sides) == 2:
            only_b = sorted(sides[1][1] - sides[0][1])
            only_a = sorted(sides[0][1] - sides[1][1])
            bits = []
            if only_b:
                bits.append("第二侧独有 " + "、".join("`%s`" % k for k in only_b))
            if only_a:
                bits.append("第一侧独有 " + "、".join("`%s`" % k for k in only_a))
            gap = ("；" + "；".join(bits)) if bits else "；两侧相同"
        return dict(id=m["id"], title=m["title"], verdict="pinned",
                    detail="各侧仍等于记录的取值（本就不同，非同步关系）" + gap, counts=counts, note=m["note"])

    base = sides[0][1]
    bad = []
    for side, vals in sides[1:]:
        if vals != base:
            miss = sorted(base - vals)
            new = sorted(vals - base)
            bits = []
            if miss:
                bits.append("少了 " + "、".join("`%s`" % k for k in miss))
            if new:
                bits.append("多了 " + "、".join("`%s`" % k for k in new))
            bad.append("%s %s" % (side["label"], " / ".join(bits)))
    if bad:
        return dict(id=m["id"], title=m["title"], verdict="drift",
                    detail="；".join(bad), counts=counts, note=m["note"])
    return dict(id=m["id"], title=m["title"], verdict="ok",
                 detail="各侧取值完全相同（共 %d 个）" % len(base), counts=counts, note=m["note"])


def _sha(rel):
    p = ROOT / rel
    if not p.exists():
        return None
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ================================================================ 表条目（人工判据）
# loc: ("py", file, symbol) | ("js", file, symbol) | ("text", 位置描述)
# refs: ("py-attr", module, symbol) | ("py-module", module) | ("literal", value)
#       ("js-literal", value) | ("manual", [rel, …]) | ("none",)
ENTRIES = [
    # ---- 一、单一事实源
    dict(sec="one", name="DEFAULTS", loc=("py", "config.py", "DEFAULTS"),
         refs=("py-attr", "config", "DEFAULTS"),
         purpose="全部设置项的默认值唯一清单——没进这里的键在新配置里根本不存在（靠 _merge 原样保留用户写过的那一次才活着）。"
                 "加键要同时补三处：normalize 里的取值范围、web/app.js#SETTING_FIELDS 的面板字段、"
                 "browser_bridge#AUTOMATION_CONFIG_KEYS 的 AI 可写白名单，少一处就是半成品设置（archive_root 就是现例子）"),
    dict(sec="one", name="EXT_CONFIG_DEFAULTS / EXT_CONFIG_ENUMS / EXT_CONFIG_INTS / EXT_CONFIG_BOOLS",
         loc=("py", "config.py", "EXT_CONFIG_DEFAULTS"),
         refs=("py-attr", "config", "EXT_CONFIG_DEFAULTS"),
         purpose="浏览器扩展九个开关的权威默认值与校验域；sanitize_ext_config 与 normalize_ext_config 只认这里，"
                 "桌面端是唯一真值源，扩展的 chrome.storage 只是缓存"),
    dict(sec="one", name="TOOLS", loc=("py", "ai_contract.py", "TOOLS"),
         refs=("py-attr", "ai_contract", "TOOLS"),
         purpose="33 个 AI 工具的注册表（由 _build_tools 产出），MCP 服务、OpenAPI 投影、CLI 与技能文档都从这里取；"
                 "少注册一处，四种传输里就有一种看不见这个能力"),
    dict(sec="one", name="EVENTS / EVENT_TYPES / DOMAIN_EVENT_TYPES", loc=("py", "ai_contract.py", "EVENTS"),
         refs=("py-attr", "ai_contract", "EVENTS"),
         purpose="21 个 SSE 事件名的清单，automation_events 的发布闸和 webhook 事件筛选都按它判；"
                 "新增事件不写进这里就永远发不出去"),
    dict(sec="one", name="TOOLSETS / PROFILES", loc=("py", "ai_contract.py", "PROFILES"),
         refs=("py-attr", "ai_contract", "PROFILES"),
         purpose="工具分组与模型档位（text/vision/admin/all）的裁剪表；改它决定哪类 agent 能看到哪些工具——"
                 "MCP 侧按 TOOLSETS 投（mcp_server 用 tools_for_toolsets），OpenAPI 与能力清单按 PROFILES 投，两条路不一样"),
    dict(sec="one", name="LIMITS / AGENT_TRANSPORT_LIMITS / WEBHOOK_LIMITS", loc=("py", "ai_contract.py", "LIMITS"),
         refs=("py-attr", "ai_contract", "LIMITS"),
         purpose="请求体上限、批量条数、订阅连接数等护栏数值；browser_bridge 拿它们回 413/429，"
                 "调大要一起看磁盘与内存，调小会把现成批次打挂"),
    dict(sec="one", name="ERROR_CODES", loc=("py", "ai_contract.py", "ERROR_CODES"),
         refs=("py-attr", "ai_contract", "normalize_error"),
         purpose="统一错误码表（{ok:false,msg,hint} 的 code 取值）。外部几乎都经 normalize_error 间接读，"
                 "技能文档生成器用 getattr 取全表，所以改 code 名不会有静态引用报错，只会让 agent 的重试判断和文档错位"),
    dict(sec="one", name="MODEL_TYPE_TO_FOLDER / COMFYUI_TYPE_DIRS", loc=("py", "model_routing.py", "MODEL_TYPE_TO_FOLDER"),
         refs=("py-attr", "model_routing", "MODEL_TYPE_TO_FOLDER"),
         purpose="ComfyUI 类型 → 落点目录的唯一分流表（COMFYUI_TYPE_DIRS 由它 dict() 派生）；"
                 "改这里等于改用户的目录形状，存量已下载的文件不会跟着搬"),
    dict(sec="one", name="CIVITAI_MODEL_TYPES / NON_MODEL_TYPES / FILE_TYPE_TO_FOLDER",
         loc=("py", "model_routing.py", "CIVITAI_MODEL_TYPES"),
         refs=("py-attr", "model_routing", "CIVITAI_MODEL_TYPES"),
         purpose="C 站类型与文件类型的归类清单，决定「算不算模型本体」；改它会连带影响 model_manager 的 KNOWN_TYPES "
                 "与扩展的类型筛选"),
    dict(sec="one", name="AUTOMATION_CONFIG_KEYS", loc=("py", "browser_bridge.py", "AUTOMATION_CONFIG_KEYS"),
         refs=("py-attr", "browser_bridge", "AUTOMATION_CONFIG_KEYS"),
         purpose="AI/自动化能改的配置键白名单；不在名单里的键写入会被拒，加白名单等于放开一只写用户配置的手，"
                 "要和 config#DEFAULTS 对齐（见 §1.1 M11）"),

    # ---- 二、跨模块服务名与字符串契约
    dict(sec="two", name="MCP_SERVER_NAME", loc=("py", "ai_contract.py", "MCP_SERVER_NAME"),
         refs=("both", "ai_contract", "MCP_SERVER_NAME", "civitai-free-tool"),
         purpose="MCP 服务对外的名字：initialize 响应、打给桌面端的 User-Agent、CLI 版本行都用它。"
                 "同一字符串还在 scripts/mcp_setup.py 的 --name 默认值和技能包客户端 JSON 片段里各手写一遍——"
                 "改名不会报错，但新生成的客户端配置会指着不存在的服务名，老配置也全废"),
    dict(sec="two", name="API_VERSION", loc=("py", "ai_contract.py", "API_VERSION"),
         refs=("py-attr", "ai_contract", "API_VERSION"),
         purpose="自动化接口的版本声明，mcp_server 用它做 _version_lt 比较；升版本号是契约破坏性改动的正式信号"),
    dict(sec="two", name="OPENAPI_VERSION", loc=("py", "openapi_projection.py", "OPENAPI_VERSION"),
         refs=("py-attr", "openapi_projection", "OPENAPI_VERSION"),
         purpose="投影出的 openapi.json 里 openapi 字段取值，是 OpenAPI 规范版本而非本项目版本，别和 API_VERSION 混"),
    dict(sec="two", name="路由前缀 /api/automation",
         loc=("anchor", "automation_api.py", 'if not path.startswith("/api/automation")',
              "；同文件还有按 path 分支的子路由链"),
         refs=("literal", "/api/automation"),
         purpose="自动化 HTTP 面的唯一前缀；路径字符串只存在于 if 链里，没有路由表，改名要连 JS、CLI、脚本、文档一起搜"),
    dict(sec="two", name="路由 /api/rpc", loc=("anchor", "browser_bridge.py", 'if path == "/api/rpc"', "（POST 链）"),
         refs=("literal", "/api/rpc"),
         purpose="浏览器模式下 pywebview api 的反射通道，方法名靠 dir(api) 枚举而非清单；前端所有调用都走它，"
                 "重命名 WebApi 方法等于改路由"),
    dict(sec="two", name="路由 /api/health", loc=("anchor", "browser_bridge.py", 'if path == "/api/health"', "（GET 链）"),
         refs=("literal", "/api/health"),
         purpose="桌面端存活与身份判据（返回 app 名、版本、pid）；扩展、watchdog、CLI、验收脚本都靠它，"
                 "响应形状改了会影响别人的「在不在跑」判断"),
    dict(sec="two", name="APP_ID 字面量 CivitaiFreeTool", loc=("text", "无单源：browser_bridge.py / ai_tools.py / automation_api.py / data_storage.py 各写一遍"),
         refs=("literal", "CivitaiFreeTool"),
         purpose="桌面端身份标识，扩展和 watchdog 用它拒绝跟别的进程说话；没有常量只有字面量，"
                 "拼错的一侧会静默「不认识」而不是报错（见 §1.1 说明）"),
    dict(sec="two", name="扩展↔桌面 消息 type 字符串",
         loc=("anchor", "chrome-extension/background.js", "onMessage.addListener",
              "；firefox-extension/background.js 是另一份手写实现"),
         refs=("manual", ["chrome-extension/background.js", "firefox-extension/background.js", "chrome-extension/tabs-common.js"]),
         purpose="扩展内部消息名（archive / archiveBatch / syncExtState / modelStatusPush 等）没有注册表，"
                 "Python 侧不匹配 type 只按 HTTP 路径分派；加一种消息要在两个浏览器的 background.js 各写一遍，"
                 "漏一边只在那个浏览器上静默失效"),
    dict(sec="two", name="事件 group 取值（stream/task/file_choice/scan/ui/config/app/api）",
         loc=("py", "ai_contract.py", "WEBHOOK_DEFAULT_EVENT_GROUPS"),
         refs=("py-attr", "ai_contract", "WEBHOOK_DEFAULT_EVENT_GROUPS"),
         purpose="事件分组名，webhook 默认订阅按组筛；publish_event 传错组名不会报错，只会让订阅方一条都收不到"),

    dict(sec="two", name="模型状态取值（downloaded/update_available/downloading/other_version/not_downloaded/unknown）",
         loc=("anchor", "chrome-extension/lib/model-status.js", "const STATES = {",
              "；桌面侧在 webui 的 local_view 里直接写字符串"),
         refs=("literal", "other_version"),
         purpose="扩展与桌面端之间的一族状态字符串，没有单源：扩展在 STATES/INFO 两张表里各写一遍（两个浏览器还是克隆），"
                 "桌面端在 model_status 里就地写字面量。少对一面只会显示成「未知」，不会报错——"
                 "加状态要同时改桌面写入、两份 model-status.js 与 popup 的 includes 列表"),
    dict(sec="two", name="站点域名（civitai.com / civitai.red）",
         loc=("anchor", "civitai_api.py", '("civitai.com", "civitai.red")',
              "；默认展示域名是 config#DEFAULTS 的 site_domain"),
         refs=("literal", "civitai.red"),
         purpose="C 站域名在两处各有分工：site_domain 是给用户看的默认值，这里的元组是下载 URL 的放行白名单；"
                 "扩展的 content script 与 manifest.json 的 host 权限又各写一遍。加一个镜像域名要动这四类地方，"
                 "漏白名单的后果是下载被判成非法地址而不是报错"),

    # ---- 三、端口 / 外部服务
    dict(sec="three", name="DEFAULT_PORT", loc=("py", "browser_bridge.py", "DEFAULT_PORT"),
         refs=("py-attr", "browser_bridge", "DEFAULT_PORT"),
         purpose="桌面端 HTTP 桥端口 47531；扩展与脚本读不到 Python 常量所以各自硬写（见 §三 的 fan-out 列表），"
                 "换端口要按那张表逐处改"),
    dict(sec="three", name="DEFAULT_MCP_HTTP_PORT", loc=("py", "ai_contract.py", "DEFAULT_MCP_HTTP_PORT"),
         refs=("py-attr", "ai_contract", "DEFAULT_MCP_HTTP_PORT"),
         purpose="MCP HTTP 侧车端口 47532（Bearer 鉴权）；冻结版随桌面端自启，冒烟脚本起的侧车会占住这个端口"
                 "把正式版的自启弄坏，验收时要专门判活"),
    dict(sec="three", name="DEFAULT_BRIDGE", loc=("py", "ai_contract.py", "DEFAULT_BRIDGE"),
         refs=("py-attr", "ai_contract", "DEFAULT_BRIDGE"),
         purpose="CLI/MCP 找桌面端的默认地址，可被 CFT_BRIDGE 环境变量覆盖；跨机器用要看 LAN 访问契约"),
    dict(sec="three", name="comfyui_url（8188）", loc=("py", "config.py", "DEFAULTS"),
         refs=("literal", "http://127.0.0.1:8188"),
         purpose="ComfyUI 运行前体检地址；8188 在 config.py 出现两次、comfy_runtime.py 又写一次，"
                 "多实例并跑时要按这三处一起改"),

    # ---- 四、运行时单例
    dict(sec="four", name="_hub / get_hub / configure", loc=("py", "automation_events.py", "_hub"),
         refs=("py-attr", "automation_events", "get_hub"),
         purpose="SSE 事件枢纽的进程内单例，_hub_lock 保护、configure 会销毁重建；只有 browser_bridge 在启动时建，"
                 "别处再 new 一个就等于丢历史环和订阅者"),
    dict(sec="four", name="_api / set_api", loc=("py", "browser_bridge.py", "_api"),
         refs=("py-attr", "browser_bridge", "set_api"),
         purpose="WebApi 实例的桥侧单例引用；只有 webui 与 main_web 能调 set_api，"
                 "多处赋值会让 /api/rpc 反射到不同的对象上"),
    dict(sec="four", name="_ui_state / set_ui_state", loc=("py", "browser_bridge.py", "_ui_state"),
         refs=("py-attr", "browser_bridge", "set_ui_state"),
         purpose="界面启动形态与窗口可见性（mode/window/pid/started_at）的共享单例；只有 main_web 写，"
                 "/api/health（看门狗与诊断）和 automation_state 的 AI 状态投影读。复制一份会让看门狗误判页面死活，"
                 "也会让 AI 读到两套界面状态"),
    dict(sec="four", name="_EXT_STATE", loc=("py", "browser_bridge.py", "_EXT_STATE"),
         refs=("py-attr", "browser_bridge", "_EXT_STATE"),
         purpose="扩展下载/归档计数的进程内账本，只有 note_extension_download / note_extension_archive 写、"
                 "extension_status 读；新增写入点要走这两个函数，否则计数会漏"),
    dict(sec="four", name="data_storage.LOCK", loc=("py", "data_storage.py", "LOCK"),
         refs=("py-attr", "data_storage", "LOCK"),
         purpose="换数据目录时的迁移互斥锁（模块级 RLock）；迁移会动用户的全部状态文件，"
                 "绕开这把锁并发跑会留下半搬的目录"),
    dict(sec="four", name="_EVENT_SEQ / _EVENTS", loc=("py", "automation_api.py", "_EVENT_SEQ"),
         refs=("none",),
         purpose="自动化 API 自己的调用记录环（deque maxlen=200，记 method/path/status/耗时），"
                 "和 automation_events 的 SSE hub 是两套账；查「我的请求到没到、返回什么状态」读的是这个"),
    dict(sec="four", name="self._lib_scan_lock / self._lib_thumb_sem / self._hash_index_lock",
         loc=("anchor", "webui.py", "self._lib_scan_lock = threading.Lock()",
              "（WebApi 实例属性，不是模块级；_hash_index_lock 还是懒建的）"),
         refs=("none",),
         purpose="资源库扫描、缩略图并发、哈希索引三把闸；因为 WebApi 本身是进程内单例，它们事实上全局唯一。"
                 "新增长任务要选对应那把，自造锁会让扫描和哈希互相踩"),

    # ---- 五、配置段
    dict(sec="five", name="THEMES", loc=("py", "config.py", "THEMES"),
         refs=("py-attr", "config", "THEMES"),
         purpose="界面主题白名单，非法值在 config.py 的 normalize 里被拒；真正的一致性靠 §1.1 M1 三处比对"),
    dict(sec="five", name="normalize_ui_preferences 的内联取值范围",
         loc=("anchor", "config.py", "def normalize_ui_preferences", "（枚举元组 + (key,默认,下限,上限) 行表内联在函数里）"),
         refs=("none",),
         purpose="桌面配置没有逐字段的类型/范围声明，校验规则和默认值分家写在 normalize 里；"
                 "加一个数值设置要在行表里补一行，否则越界值直接进盘"),
    dict(sec="five", name="SETTING_FIELDS", loc=("js", "web/app.js", "SETTING_FIELDS"),
         refs=("js-literal", "theme"),
         purpose="设置面板字段清单（组/key/标签/类型/选项），只被 UI 渲染读取，校验完全不经它；"
                 "所以它和 config#DEFAULTS 是两套真相，字段名写错不会报错，只会多出一条没有默认值的配置（见 §1.1 M5）"),
    dict(sec="five", name="EXT_CONFIG_PREFIX_DEFAULT / EXT_CONFIG_PREFIX_MAX", loc=("py", "config.py", "EXT_CONFIG_PREFIX_DEFAULT"),
         refs=("py-attr", "config", "EXT_CONFIG_PREFIX_DEFAULT"),
         purpose="扩展归档目录前缀的默认值与长度上限；is_safe_dir_prefix 靠它判定，"
                 "改动会让存量目录名和新写入的前缀对不上"),

    # ---- 六、数据库表
    dict(sec="six", name="SCHEMA_VERSION", loc=("py", "media_library.py", "SCHEMA_VERSION"),
         refs=("py-attr", "media_library", "SCHEMA_VERSION"),
         purpose="资源库 SQLite 的 PRAGMA user_version 值（当前 3），同时镜像进 meta 表的 db_version；"
                 "加表/改列必须递增，否则老库不会跑迁移也不会报错"),
    dict(sec="six", name="_SCHEMA_SQL（建表段）",
         loc=("anchor", "media_library.py", "_SCHEMA_SQL = (",
              "（items/tags/item_tags/collections/collection_items/meta；FTS 虚表与触发器在同文件后段）"),
         refs=("literal", "items_fts"),
         purpose="全部 DDL 只在这一个模块里，library_db.py 只做维护不建表；"
                 "跨模块直接写表名的只有 app_state.py 的两条 COUNT 查询"),

    # ---- 七、数据文件
    dict(sec="seven", name="STATE_FILES", loc=("py", "app_state.py", "STATE_FILES"),
         refs=("py-attr", "app_state", "STATE_FILES"),
         purpose="应用状态自检与备份/恢复处理的文件清单（含形状 dict/list）；必须和 data_storage#JSON_NAMES 一致"
                 "（见 §1.1 M8）。新增状态 JSON 不登记就既不会备份也不会迁移"),
    dict(sec="seven", name="可选备份件（model_hash_index.json / media_posters）",
         loc=("anchor", "app_state.py", "if include_hash_index:", "（不在 STATE_FILES 里，按开关单独打包）"),
         refs=("literal", "model_hash_index.json"),
         purpose="哈希索引与海报缓存目录走 include_hash_index / include_posters 两个开关，各自带体积上限与符号链接检查；"
                 "audit() 不覆盖它们，所以别指望进 STATE_FILES 能顺带备份到"),
    dict(sec="seven", name="JSON_NAMES / DATA_NAMES", loc=("py", "data_storage.py", "JSON_NAMES"),
         refs=("py-attr", "data_storage", "JSON_NAMES"),
         purpose="换数据目录时的迁移白名单（DATA_NAMES 由它派生 .bak 与目录名）；"
                 "不在名单里的状态文件会留在旧目录，新目录里当成空数据（见 §1.1 M8）"),
    dict(sec="seven", name="CONFIG_PATH / TASKS_PATH / HISTORY_PATH", loc=("py", "config.py", "CONFIG_PATH"),
         refs=("py-attr", "config", "CONFIG_PATH"),
         purpose="三个主状态文件的路径拼接点（APP_DIR 下）；config.py 里同类字面量还另写了一遍，"
                 "改数据目录布局要认这一处而不是抄字符串"),
    dict(sec="seven", name="HISTORY_NAME", loc=("py", "ext_state.py", "HISTORY_NAME"),
         refs=("py-attr", "ext_state", "HISTORY_NAME"),
         purpose="扩展归档历史文件名，测试断言它必须同时出现在 data_storage#JSON_NAMES 里；"
                 "改名会让存量历史读不到"),
]

SECTIONS = [
    ("one", "一、单一事实源", "「出处」由 Python ast 定位；「关联文件」是真实 import/引用边，不是全文出现次数。"),
    ("two", "二、跨模块服务名与字符串契约", "路由前缀、服务名、事件分组、环境变量；这些是纯字符串，改一侧不会报错。"),
    ("three", "三、端口 / 外部服务", "常量位置由 AST 定位，硬编码扩散点由字符串字面量扫描得到（下方 fan-out）。"),
    ("four", "四、运行时单例", "同一进程内必须唯一、禁止复制的对象与锁。"),
    ("five", "五、配置段的顶层键", "默认值、校验范围、UI 字段三套真相的关系。"),
    ("six", "六、数据库表", "表名由建表 SQL 字面量解析，跨模块裸 SQL 访问单独列出。"),
    ("seven", "七、数据文件（JSON 等非代码单源）", "文件名与路径常量的出处和扩散点。"),
]


# ================================================================ 自动补充索引
ENV_RE = re.compile(
    r"""os\.environ\s*(?:\[\s*|(?:\.get|\.pop)?\s*\(\s*)['"]([A-Za-z_][A-Za-z0-9_]*)['"]"""
    r"""|os\.getenv\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]"""
    r"""|(?<![\w.])getenv\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]""")


def env_sites(ctx):
    """环境变量条目：只扫 os.environ / getenv 的调用点（锚定正则），不是全文出现次数。"""
    out = defaultdict(list)
    for rel in ctx.py.all_files():
        for i, raw in enumerate(read(rel).splitlines(), 1):
            m = ENV_RE.search(raw)
            if m:
                out[next(g for g in m.groups() if g)].append((rel, i))
    return out


def _pick_site(hits):
    """代表行优先取函数/类内部的命中，避开只写在模块 docstring 里的说明。"""
    inside = [h for h in hits if h[1]]
    return sorted(inside or hits)[0]


def literal_sites(ctx, needle, where="py+js"):
    """包含 needle 的字符串字面量出处（AST 取到的字面量，不是行文本匹配）。"""
    out = []
    if where in ("py+js", "py"):
        for rel in ctx.py.all_files():
            hits = [(line, scope) for val, line, scope in _iter_strings(ctx.py, rel) if needle in val]
            if hits:
                line, scope = _pick_site(hits)
                out.append((rel, line, scope, len(hits)))
    if where in ("py+js", "js"):
        for rel in sorted(ctx.js.strings):
            hits = [(line, scope) for val, line, scope in _iter_js_strings(ctx, rel) if needle in val]
            if hits:
                line, scope = _pick_site(hits)
                out.append((rel, line, scope, len(hits)))
    if where == "text":
        for rel in ctx.all_text_files:
            text = read(rel)
            if needle in text:
                line = text.index(needle)
                out.append((rel, text[:line].count("\n") + 1, "", text.count(needle)))
    out.sort()
    return out


def _iter_strings(py, rel):
    for val, hits in py.strings.get(rel, {}).items():
        for line, scope in hits:
            yield val, line, scope


def _iter_js_strings(ctx, rel):
    for val, hits in ctx.js.strings.get(rel, {}).items():
        for line, scope in hits:
            yield val, line, scope


CREATE_RE = re.compile(r"CREATE\s+(?:VIRTUAL\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?", re.I)
USE_TMPL = r"\b(?:FROM|JOIN|INTO|UPDATE)\s+%s\b"


def db_tables(ctx, owner="media_library.py"):
    """表名从建表 SQL 字面量里解析；跨模块访问找引用了该表名的裸 SQL 字面量。"""
    tables = {}
    for val, line, scope in _iter_strings(ctx.py, owner):
        for m in CREATE_RE.finditer(val):
            tables.setdefault(m.group(1), line)
    out = []
    for name in sorted(tables):
        pat = re.compile(USE_TMPL % re.escape(name), re.I)
        users = []
        for rel in ctx.py.all_files():
            if rel == owner:
                continue
            hits = [(line, scope) for val, line, scope in _iter_strings(ctx.py, rel) if pat.search(val)]
            if hits:
                users.append((rel, hits[0][0], hits[0][1], len(hits)))
        out.append((name, tables[name], sorted(users)))
    return out


def state_files(ctx):
    """STATE_FILES 清单里每个数据文件的扩散点（按字符串字面量找）。"""
    val = ctx.py.const_of("app_state.py", "STATE_FILES") or []
    rows = []
    for item in val:
        name = item[0] if isinstance(item, (list, tuple)) else str(item)
        label = item[1] if isinstance(item, (list, tuple)) and len(item) > 1 else ""
        shape = item[2] if isinstance(item, (list, tuple)) and len(item) > 2 else ""
        users = literal_sites(ctx, name)
        rows.append((name, label, shape, users))
    return rows


def high_reference(ctx, min_importers=2, cap=70):
    """自动索引：只收「≥2 个进口方」的模块级导出符号。"""
    rows = []
    scanned = 0
    for rel in ctx.py.def_files:
        module = rel[:-3]
        for name, (kind, line, end, scope) in ctx.py.defs[rel].items():
            scanned += 1
            if name.startswith("_") or scope:
                continue
            cons = ctx.py.consumers(module, name)
            files = {c[0] for c in cons}
            if len(files) >= min_importers:
                rows.append(dict(files=len(files), name=name, kind=kind, rel=rel, line=line, cons=cons))
    rows.sort(key=lambda r: (-r["files"], r["rel"], r["name"]))
    return rows[:cap], scanned, len(rows)


# ================================================================ 格式化
def _cell(text):
    return str(text).replace("|", "｜").replace("\n", " ").strip()


def _fmt_sites(sites, cap=10):
    if not sites:
        return "—"
    parts = []
    for rel, line, scope, *rest in sites[:cap]:
        extra = ""
        if scope:
            extra = "(%s)" % scope.split(".")[-1]
        bits = rel
        if line:
            bits += ":%s" % line
        parts.append("`%s`%s" % (bits, extra))
    n = len(sites)
    tail = "" if n <= cap else " …共 %d 个文件" % n
    return "、".join(parts) + tail


def _find_line(rel, needle):
    for i, raw in enumerate(read(rel).splitlines(), 1):
        if needle in raw:
            return i
    return None


def entry_loc(entry, ctx):
    """返回 (出处文件, 行号/位置)。同名符号多处定义时用 文件#符号 锚点。"""
    kind = entry["loc"][0]
    if kind == "anchor":
        rel, needle = entry["loc"][1], entry["loc"][2]
        extra = entry["loc"][3] if len(entry["loc"]) > 3 else ""
        line = _find_line(rel, needle)
        if line is None:
            return rel, "锚点消失：`%s` 已不在 %s 里" % (needle, rel)
        return rel, "%d（锚点 `%s`）%s" % (line, needle, extra)
    if kind == "text":
        desc = entry["loc"][1]
        m = re.match(r"([A-Za-z0-9_./-]+\.(?:py|js|css|html))", desc)
        return (m.group(1) if m else "多文件"), desc
    rel, symbol = entry["loc"][1], entry["loc"][2]
    if kind == "py":
        module = rel[:-3]
        found = ctx.py.locate(rel, symbol)
        if found:
            return rel, "%s（`%s#%s`）" % (found.split(":", 1)[1], module, symbol)
        return rel, "未定位：`%s#%s` 已改名或删除" % (module, symbol)
    found = ctx.js.locate(rel, symbol)
    if found:
        how = "JS 行扫描，近似" if ctx.js.degraded else "JS AST"
        return rel, "%s（%s）" % (found.split(":", 1)[1], how)
    return rel, "未定位：JS 侧没有 `%s`%s" % (symbol, "（且 JS 解析已降级）" if ctx.js.degraded else "")


def entry_refs(entry, ctx):
    kind = entry["refs"][0]
    if kind == "none":
        return "—"
    if kind == "manual":
        return "、".join("`%s`" % f for f in entry["refs"][1])
    if kind == "py-attr":
        return _fmt_sites(ctx.py.consumers(entry["refs"][1], entry["refs"][2]))
    if kind == "py-module":
        return _fmt_sites(ctx.py.module_users(entry["refs"][1]))
    if kind == "literal":
        return _fmt_sites(literal_sites(ctx, entry["refs"][1]))
    if kind == "js-literal":
        return _fmt_sites(literal_sites(ctx, entry["refs"][1], where="js"))
    if kind == "both":
        rows = list(ctx.py.consumers(entry["refs"][1], entry["refs"][2]))
        rows += [(rel, line, scope) for rel, line, scope, _n in literal_sites(ctx, entry["refs"][3])]
        first_by_file = {}
        for rel, line, scope in rows:
            first_by_file.setdefault(rel, (rel, line, scope))
        return _fmt_sites(sorted(first_by_file.values()))
    return "—"


VERDICT_MARK = {"ok": "✓", "pinned": "⚠", "drift": "⚠ 漂移", "broken": "⚠ 断裂", "unverified": "？未验"}

PORTS = [("47531", "桌面端 HTTP 桥"), ("47532", "MCP HTTP 侧车"), ("8188", "ComfyUI 默认端口")]

TABLE_HEAD = "| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |\n| --- | --- | --- | --- | --- |"

DOC_HEAD = """# 符号地图（Symbol Map）

> 由 `python scripts/symbol-map.py --write` 生成，**勿手改**：手改会在下次 `--write` 时被整片覆盖。
> 用途：查「这个常量 / 服务名 / 表 / 端口在哪、改了会牵动谁」先查本表，不要一上来就全仓 grep。
> **本文件是唯一带行号的地方**，行号会随源码漂移；正文与 `AGENTS.md` 的摘要块都不依赖行号。

三条命令：

```
python scripts/symbol-map.py --write    # 重新生成（提交前钩子会自动跑）
python scripts/symbol-map.py --verify   # 只判语义：符号在不在、镜像同不同步（行号漂移只警告）
python scripts/symbol-map.py --check    # 严格比对：行号漂移、符号增删都会退出码 1
python scripts/symbol-map.py --audit    # 候选符号排名，给人工挑选进表
```

钩子不是自动装的：每台机器跑一次 `git config core.hooksPath .githooks`。

## 判据与生成方式

- **人工判据**：哪些符号算「改它要同步别处」（下方一～七节的条目清单、每组镜像的比对侧与已知缺口记录），
  写在 `scripts/symbol-map.py` 的 `ENTRIES` / `MIRRORS` 里。
- **自动生成**：行号与位置、关联文件（真实 import / 引用边 / 字面量出处）、§1.1 每组的 ✓/⚠ 结论、
  §2.1 环境变量、§三 端口扩散点、§6.1 表清单、§7.1 数据文件扩散点、§八 高引用导出索引。
- 不进表：普通工具函数、单文件内部变量、`reference/` 与 `.tools/` 的第三方与构建产物。

## 怎么让这张表不过时

1. **改了源码**（增删常量、改取值、挪代码）→ 跑 `--write`：行号、关联文件、镜像结论全部重算；提交时钩子会自动跑。
2. **表在骗人**（符号改名、镜像某侧取不到值）→ `--verify` 退 1 并点名是哪一条，`--audit` 同样会列出来。
3. **让表长出新判据** → 跑 `--audit` 看「表外候选 A/B」：A 是还没进表的枚举型清单，B 是跨语言扩散的字符串契约。
    judged 值得管就写进 `scripts/symbol-map.py`：加一行 `ENTRIES`（判据）或一组 `MIRRORS`（比对，选 sync/subset/pinned），再 `--write`。
4. **刻意要让两边不一样** → 该组改成 `expect="pinned"` 并把两侧取值记进 `expected`：结论仍显示 ⚠，
   但只有再动它才会红——已知差异是被看住的，不是被忽略的。
"""


def render_doc(ctx, mirrors, rows8, stats, scanned_total, over_2):
    L = [DOC_HEAD, "## 扫描范围", ""]
    L.append("| 指标 | 数量 |\n| --- | --- |")
    for k, v in stats:
        L.append("| %s | %s |" % (k, v))
    L.append("")

    for sec_id, title, note in SECTIONS:
        L.append("## %s" % title)
        L.append("")
        L.append(note)
        L.append("")
        L.append(TABLE_HEAD)
        entries = [e for e in ENTRIES if e["sec"] == sec_id]
        for e in entries:
            f, loc = entry_loc(e, ctx)
            L.append("| %s | %s | %s | %s | %s |" % (_cell(e["name"]), _cell(f), _cell(loc),
                                                     _cell(entry_refs(e, ctx)), _cell(e["purpose"])))
        # 各节自动生成子表
        if sec_id == "two":
            L.append("")
            L.append("### 2.1 环境变量（自动：只扫 `os.environ` / `getenv` 调用点）")
            L.append("")
            L.append(TABLE_HEAD)
            envs = env_sites(ctx)
            for name in sorted(envs):
                sites = [(rel, line, "", 1) for rel, line in envs[name]]
                first = sites[0]
                L.append("| %s | 多文件 | 首处 %s:%s | %s | %s |" % (
                    _cell(name), first[0], first[1], _fmt_sites(sites),
                    _cell("读取点 %d 处；不设置就用代码里的默认值" % len(sites))))
        if sec_id == "three":
            L.append("")
            L.append("### 3.1 端口 / 地址的字面量扩散点（自动，含脚本与扩展）")
            L.append("")
            L.append(TABLE_HEAD)
            for port, what in PORTS:
                sites = literal_sites(ctx, port)
                L.append("| %s | 见上方常量 | 全仓字面量 | %s | %s |" % (
                    port, _fmt_sites(sites, cap=14),
                    _cell("%s：JS 与脚本读不到 Python 常量所以各自硬写，换端口按这列表逐处改（共 %d 个文件）" % (what, len(sites)))))
        if sec_id == "six":
            L.append("")
            L.append("### 6.1 表清单（自动：从建表 SQL 字面量解析）")
            L.append("")
            L.append(TABLE_HEAD)
            for name, line, users in db_tables(ctx):
                L.append("| `%s` | media_library.py | %s | %s | %s |" % (
                    name, line, _fmt_sites(users),
                    _cell("跨模块裸 SQL 访问见「关联文件」；建表与迁移都在这个模块里" if users
                          else "只有 owner 模块访问；改列只需同步 FTS 触发器与查询")))
        if sec_id == "seven":
            L.append("")
            L.append("### 7.1 状态数据文件的扩散点（自动：按文件名字面量找）")
            L.append("")
            L.append(TABLE_HEAD)
            for name, label, shape, users in state_files(ctx):
                L.append("| %s | app_state.py#STATE_FILES | 文件名 | %s | %s |" % (
                    name, _fmt_sites(users, cap=8),
                    _cell("%s（%s）；被 %d 个文件按字面量引用，不在 JSON_NAMES 里的不会被迁移" %
                          (label, shape, len(users)))))
        L.append("")

    # ---- 1.1 手工镜像（紧跟第一节）
    body = [
        "### 1.1 手工镜像清单（每组都给一致性结论）",
        "",
        "漂移不报错、只会静默少一个键的那类。结论由脚本比对得出，不是手写判词。",
        "`sync`＝各侧必须相等（不等就 --verify 失败）；`subset`＝第一侧必须是第二侧的子集；"
        "`pinned`＝本来就允许不等，但每侧取值被钉住，动了就必须显式改判据。",
        "",
        "| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for m, res in zip(MIRRORS, mirrors):
        sides = m["sides"]
        if m.get("clones"):
            primary, related = m["clones"][0][0], "、".join("`%s`" % b for a, b in m["clones"])
            loc = "逐字节比对"
            verdict = "%s %s：%s" % (VERDICT_MARK[res["verdict"]], m["title"], res["detail"])
        else:
            primary = sides[0]["label"]
            related = "、".join("`%s`" % s["label"] for s in sides[1:])
            loc = "见 §一 对应条目"
            verdict = "%s %s（%s）：%s" % (VERDICT_MARK[res["verdict"]], m["title"], m["expect"], res["detail"])
        body.append("| %s | %s | %s | %s | %s |" % (
            _cell(primary), _cell(_label_file(primary)), _cell(loc),
            _cell(related), _cell("%s ｜ 比对规模 %s ｜ %s" % (verdict, res["counts"], m["note"]))))
    body.append("")
    body.append("#### 逐组结论")
    body.append("")
    for m, res in zip(MIRRORS, mirrors):
        labels = [s["label"] for s in m["sides"]] or [p for pair in m.get("clones", []) for p in pair]
        body.append("- **%s %s** — %s ｜ 期望 `%s` ｜ 比对：%s" % (
            m["id"], m["title"], VERDICT_MARK[res["verdict"]], m["expect"], res["detail"]))
        body.append("  - 比对侧（取不到值的自动跳过，不参与结论）：%s" % " ↔ ".join("`%s`" % x for x in labels))
    body.append("")

    idx = L.index("## %s" % SECTIONS[1][1])
    L[idx:idx] = body

    # ---- 八、自动索引
    L.append("## 八、高引用导出符号索引（自动，只收 ≥2 个进口方）")
    L.append("")
    L.append("`进口方`＝有真实 import 边并且引用了该符号的文件数。「关联文件」带的是首处引用位置与所在函数/类。")
    L.append("本节的「用途说明」是自动生成的 kind 摘要，不是人工判词；需要人工判词的符号请用 `--audit` 挑进上方各节。")
    L.append("")
    L.append(TABLE_HEAD)
    for r in rows8:
        kind_zh = {"func": "函数", "class": "类", "var": "模块级数据"}.get(r["kind"], r["kind"])
        L.append("| %s | %s | %s | %s | %s |" % (
            _cell(r["name"]), _cell(r["rel"]), _cell("%d-%d" % (r["line"], r["line"])),
            _fmt_sites(r["cons"]), _cell("%s，%d 个进口方；改签名/形状要回看这些调用点" % (kind_zh, r["files"]))))
    L.append("")
    L.append("共扫描模块级符号 %d 个，其中 %d 个有 ≥2 个进口方，表里列出前 %d 个。"
             % (scanned_total, over_2, len(rows8)))
    L.append("")

    # ---- 解析限制
    L.append("## 解析限制")
    L.append("")
    L.append("- Python：标准库 `ast`，出处行号与引用边都是解析结果。")
    if ctx.js.degraded:
        L.append("- JS：**本轮降级为行扫描**（%s）。降级时 §1.1 里依赖 JS 结构的镜像组记为「？未验」，不会假绿。"
                 % ctx.js.note)
        L.append("  恢复真解析：`npm install typescript@5 --prefix .tools --no-save`。")
    else:
        L.append("- JS：`.tools/node_modules/typescript` 的 `createSourceFile` AST，"
                 "字符串字面量与结构化的选项表都按节点取，不用正则猜导出。")
    L.append("- CSS / HTML / Markdown：没有解析器，取值集合用带锚定的正则"
             "（`[data-theme=\"…\"]`、`<option value=\"…\">`、`data-page=\"…\"`、`cft_\\w+`），只用于集合比对不用于定位。")
    L.append("- 环境变量：锚定正则扫 `os.environ` / `getenv` 调用点，只算读取点不算提及。")
    L.append("- 同名符号：同一文件里有多处定义时取**模块级第一次赋值**（后文重新赋值不另立行）；"
             "跨文件同名一律用 `文件#符号` 区分，例如 `GROUP_KEYS` 在 media_library.py 与 smart_albums.py 各一份，"
             "§1.1 里它们是两条独立侧而不是一个条目。")
    if ctx.py.parse_errors:
        L.append("- 本轮解析失败的文件（如实列出，不静默跳过）：%s" % "、".join(
            "`%s`（%s）" % (f, e[:40]) for f, e in sorted(ctx.py.parse_errors)[:10]))
    L.append("")
    return "\n".join(L) + "\n"


def facts(ctx):
    """摘要块里要出现的数字：全部现算，不手写（手写的那个 120 就已经烂过一次）。"""
    defaults = const_set(ctx.py.const_of("config.py", "DEFAULTS")) or set()
    events = ctx.py.const_of("ai_contract.py", "EVENTS")
    return {
        "defaults": len(defaults),
        "tools": len(_tool_names(ctx.py, "ai_contract.py")),
        "events": len(events) if isinstance(events, list) else 0,
    }


def render_block(mirrors, stats, ctx):
    """AGENTS.md 摘要块：8~10 行，不带行号，由 --write 维护。"""
    f = facts(ctx)
    by_id = {m["id"]: (m, r) for m, r in zip(MIRRORS, mirrors)}
    hot = ["M1", "M2", "M3", "M6", "M8"]
    lines = [BLOCK_BEGIN]
    lines.append("**符号地图（`docs/symbol-map.md`）：查「某常量/服务名/表/端口在哪、改了影响谁」先看它，别先 grep。**")
    lines.append("- 单源：`config.py#DEFAULTS`（%d 个设置默认值）· `ai_contract.py#TOOLS`（%d 个工具）/`#EVENTS`（%d 个事件）· "
                 "`model_routing.py#MODEL_TYPE_TO_FOLDER`（分流落点）· `media_library.py` 建表段 + `#SCHEMA_VERSION`（库版本）· "
                 "`app_state.py#STATE_FILES`（状态文件清单）· `browser_bridge.py` 的 GET/POST 分发链（没有路由表，路径是 if 链）"
                 % (f["defaults"], f["tools"], f["events"]))
    for mid in hot:
        m, r = by_id[mid]
        sides = m["sides"]
        pair = " ↔ ".join("`%s`" % s["label"] for s in sides) if sides else "扩展两份 background.js 的消息 type / 同名文件对"
        lines.append("- 镜像 %s %s：%s ｜ %s" % (mid, m["title"], VERDICT_MARK[r["verdict"]], pair))
    rest = [m["id"] for m in MIRRORS if m["id"] not in hot]
    lines.append("- 其余手工镜像 %s：逐组结论见 `docs/symbol-map.md` §1.1；漂移不报错，只会静默少一个键" % "、".join(rest))
    lines.append("- 端口 47531 / 47532 / 8188 与 APP_ID、`/api/…` 路径都是字符串契约，改一侧不会报错，扩散点在 §三 与 §二")
    lines.append("- 命令：`python scripts/symbol-map.py --write`（改完源码跑）· `--verify`（契约测试跑这个）· "
                 "`--check`（判行号漂移）；钩子需每台机器装一次 `git config core.hooksPath .githooks`")
    lines.append(BLOCK_END)
    return "\n".join(lines)


def replace_block(text, block):
    """把摘要块换进必读文件；没有块就追加到末尾。"""
    if BLOCK_BEGIN in text and BLOCK_END in text:
        head, tail = text.split(BLOCK_BEGIN, 1)
        _, after = tail.split(BLOCK_END, 1)
        return head + block + after
    if not text.strip():
        return "# 项目提示词\n\n" + block + "\n"
    return text.rstrip("\n") + "\n\n" + block + "\n"


def block_present(text):
    return BLOCK_BEGIN in text and BLOCK_END in text


def extract_block(text):
    if not block_present(text):
        return None
    return text.split(BLOCK_BEGIN, 1)[1].split(BLOCK_END, 1)[0]


# ================================================================ 快照与四种模式
def snapshot():
    ctx = Ctx()
    mirrors = [eval_mirror(m, ctx) for m in MIRRORS]
    rows8, scanned_total, over_2 = high_reference(ctx)
    js_n = len(ctx.js.files)
    stats = [
        ("Python 产品文件（定义域）", len(ctx.py.def_files)),
        ("Python 引用方文件（含 tests/scripts/skills）", len(set(ctx.py.consumer_files))),
        ("JS 文件（TypeScript AST%s）" % ("，已降级" if ctx.js.degraded else ""), js_n),
        ("CSS / HTML 文件", "%d / %d" % (len(ctx.css), len(ctx.html))),
        ("模块级符号总数", scanned_total),
        ("表内条目（人工判据）", len(ENTRIES)),
        ("手工镜像组", "%d（其中 ⚠ %d 组，断裂/漂移 %d 组，未验 %d 组）" % (
            len(MIRRORS),
            sum(1 for r in mirrors if r["verdict"] in ("pinned", "drift", "broken")),
            sum(1 for r in mirrors if r["verdict"] in ("drift", "broken")),
            sum(1 for r in mirrors if r["verdict"] == "unverified"))),
        ("第八节自动索引行", len(rows8)),
    ]
    doc = render_doc(ctx, mirrors, rows8, stats, scanned_total, over_2)
    block = render_block(mirrors, stats, ctx)
    return ctx, doc, block, mirrors


def diff_report(a, b, limit=10):
    al, bl = a.splitlines(), b.splitlines()
    out = []
    for i in range(max(len(al), len(bl))):
        x = al[i] if i < len(al) else ""
        y = bl[i] if i < len(bl) else ""
        if x != y:
            out.append("  第 %d 行\n    - %s\n    + %s" % (i + 1, x[:160], y[:160]))
            if len(out) >= limit:
                out.append("  …还有更多差异")
                break
    return out


def cmd_write():
    ctx, doc, block, mirrors = snapshot()
    DOC_PATH.parent.mkdir(parents=True, exist_ok=True)
    DOC_PATH.write_text(doc, encoding="utf-8", newline="\n")
    old = AGENT_PATH.read_text(encoding="utf-8") if AGENT_PATH.exists() else ""
    AGENT_PATH.write_text(replace_block(old, block), encoding="utf-8", newline="\n")
    bad = [r for m, r in zip(MIRRORS, mirrors) if r["verdict"] in ("drift", "broken")]
    print("已生成 %s（%d 行）与 %s 摘要块" % (DOC_PATH.relative_to(ROOT), doc.count("\n") + 1,
                                             AGENT_PATH.relative_to(ROOT)))
    print("手工镜像：%d 组，漂移 %d 组" % (len(mirrors), len(bad)))
    for r in bad:
        print("硬失败 %s %s（%s）：%s" % (r["id"], r["title"], r["verdict"], r["detail"]))
    if ctx.js.degraded:
        print("提示：JS 解析已降级（%s）" % ctx.js.note)
    if bad:
        print("这些组判的是「必须相等 / 必须子集 / 比对侧必须存在」；刻意要不同就把 MIRRORS 里该组改成 expect=\"pinned\" 并记录取值。")
        return 1
    return 0


def cmd_check():
    _ctx, doc, block, _mirrors = snapshot()
    fails = []
    if not DOC_PATH.exists():
        fails.append("docs/symbol-map.md 不存在")
    elif DOC_PATH.read_text(encoding="utf-8") != doc:
        d = diff_report(DOC_PATH.read_text(encoding="utf-8"), doc)
        fails.append("docs/symbol-map.md 与生成结果不一致（行号漂移或符号增删）：\n" + "\n".join(d))
    ag = AGENT_PATH.read_text(encoding="utf-8") if AGENT_PATH.exists() else ""
    if not block_present(ag):
        fails.append("AGENTS.md 缺少 SYMBOL-MAP 摘要块")
    elif extract_block(ag) != extract_block(block):
        fails.append("AGENTS.md 摘要块内容与生成结果不一致：\n" + "\n".join(
            diff_report(extract_block(ag) or "", extract_block(block) or "", limit=6)))
    if fails:
        print("--check 失败：\n- " + "\n- ".join(fails))
        print("处理：python scripts/symbol-map.py --write")
        return 1
    print("--check 通过：文档与摘要块都是最新生成物")
    return 0


def cmd_verify():
    ctx, doc, block, mirrors = snapshot()
    fails, warns = [], []
    for e in ENTRIES:
        kind = e["loc"][0]
        if kind == "anchor" and _find_line(e["loc"][1], e["loc"][2]) is None:
            fails.append("锚点消失：%s 里找不到 `%s`（条目 %s）" % (e["loc"][1], e["loc"][2], e["name"]))
        if kind == "py" and not ctx.py.exists(e["loc"][1], e["loc"][2]):
            fails.append("出处符号消失：`%s#%s`" % (e["loc"][1][:-3], e["loc"][2]))
        if kind == "js" and not ctx.js.degraded and e["loc"][1] not in ctx.js.decls:
            fails.append("出处 JS 文件不在解析范围：%s" % e["loc"][1])
    for m, res in zip(MIRRORS, mirrors):
        if res["verdict"] == "drift":
            fails.append("%s %s 镜像漂移：%s" % (m["id"], m["title"], res["detail"]))
        elif res["verdict"] == "broken":
            fails.append("%s %s 比对侧断裂（符号被改名或删除）：%s" % (m["id"], m["title"], res["detail"]))
        elif res["verdict"] == "pinned":
            warns.append("%s %s 保持已记录的差异：%s" % (m["id"], m["title"], res["detail"]))
        elif res["verdict"] == "unverified":
            warns.append("%s %s 未验：%s" % (m["id"], m["title"], res["detail"]))
    ag = AGENT_PATH.read_text(encoding="utf-8") if AGENT_PATH.exists() else ""
    if not block_present(ag):
        fails.append("AGENTS.md 缺少 SYMBOL-MAP 摘要块（--write 会写入）")
    elif extract_block(ag) != extract_block(block):
        warns.append("AGENTS.md 摘要块内容已过期（语义没问题，跑 --write 刷新）")
    if not DOC_PATH.exists():
        fails.append("docs/symbol-map.md 不存在")
    elif DOC_PATH.read_text(encoding="utf-8") != doc:
        warns.append("docs/symbol-map.md 与生成结果有差异；行号漂移属正常，只有语义差异才要紧（看 --check）")
    for w in warns:
        print("警告：%s" % w)
    if fails:
        print("--verify 失败：\n- " + "\n- ".join(fails))
        return 1
    print("--verify 通过：符号都在位、镜像结论与判据一致、摘要块在位（警告 %d 条）" % len(warns))
    return 0


ENUM_NAME_RE = re.compile(r"(KEYS?|TYPES?|MODES?|FIELDS?|OPTIONS?|GROUPS?|KINDS?|STATES?|ALLOWED|VALID|KNOWN|DEFAULTS|_MAP|PREFIX)$")
CROSS_MIN_FILES = 3


def _looks_like_token(val):
    """像契约令牌：路径、蛇形键、点分事件名、带连字符的主机/枚举值；不像日常词表。"""
    return val.startswith("/") or "_" in val \
        or ("." in val and " " not in val and len(val) >= 3) \
        or ("-" in val and len(val) >= 6)


def _is_test_file(rel):
    base = rel.rsplit("/", 1)[-1]
    return base.startswith("test") or ".test." in base


def covered_tokens(ctx=None):
    """表里已经盯住的符号与字面量，用来把「已经在管」的候选排除掉。"""
    tokens = set()
    for e in ENTRIES:
        if e["loc"][0] in ("py", "js"):
            tokens.add(e["loc"][2])
        ref = e["refs"]
        if ref[0] in ("literal", "js-literal"):
            tokens.add(ref[1])
        elif ref[0] == "both":
            tokens.add(ref[3])
        elif ref[0] == "py-attr":
            tokens.add(ref[2])
        elif ref[0] == "py-module":
            tokens.add(ref[1])
    for m in MIRRORS:
        for s in m["sides"]:
            for k in ("symbol", "key", "select"):
                if s.get(k):
                    tokens.add(s[k])
    if ctx is not None:
        # 配置键与扩展开关已经被 M5/M11/M2 的 subset/sync 管住了，别再当新候选报一遍
        for rel, sym in (("config.py", "DEFAULTS"), ("config.py", "EXT_CONFIG_DEFAULTS"),
                         ("app_state.py", "STATE_FILES"), ("model_routing.py", "MODEL_TYPE_TO_FOLDER")):
            tokens |= const_set(ctx.py.const_of(rel, sym)) or set()
    return {t for t in tokens if isinstance(t, str) and t}


def _covered(value, tokens):
    return any(tok and (tok in value or value in tok) for tok in tokens)


def new_candidates(ctx, top=12):
    """两类「表外候选」：没进表的清单型常量、跨语言扩散的字面量。人工判据靠这里长出来。"""
    tokens = covered_tokens(ctx)
    lists = []
    for rel in ctx.py.def_files:
        for name in sorted(ctx.py.defs[rel]):
            kind, line, end, scope = ctx.py.defs[rel][name]
            if scope or kind != "var" or not ENUM_NAME_RE.search(name):
                continue
            val = const_set(ctx.py.const_of(rel, name))
            if not val or len(val) < 3:
                continue
            if _covered(name, tokens):
                continue
            mentions = len({f for f in ctx.py.names if name in ctx.py.names[f] and f != rel})
            if mentions < 1:
                continue          # 只在自己文件里用的私有集合是内部变量，不是跨模块契约
            lists.append((mentions, len(val), name, rel, line))
    lists.sort(key=lambda r: (-r[0], r[3]))

    vocab_cap = max(CROSS_MIN_FILES + 3, int(len(ctx.all_text_files) * 0.18))
    per_file = defaultdict(set)
    for rel in ctx.py.all_files():
        for val in ctx.py.strings.get(rel, {}):
            per_file[val].add(rel)
    for rel in ctx.js.strings:
        for val in ctx.js.strings[rel]:
            per_file[val].add(rel)
    spread = []
    for val, files in per_file.items():
        if len(files) < CROSS_MIN_FILES or len(files) > vocab_cap:
            continue                      # 超过 18% 的文件都在说它，那是词表不是契约
        if not _looks_like_token(val):
            continue
        langs = {rel.rsplit(".", 1)[-1] for rel in files}
        if len(langs) < 2:
            continue                      # 只在一语言里出现的不算跨模块字符串契约
        if all(_is_test_file(f) for f in files):
            continue                      # 只在测试里出现的（a.safetensors 之类）是夹具，不是契约
        if _covered(val, tokens):
            continue
        spread.append((len(files), val, sorted(files)[:4]))
    spread.sort(key=lambda r: (-r[0], r[1]))
    return lists[:top], spread[:top]


def cmd_audit(top=60):
    ctx = Ctx()
    rows = []
    for rel in ctx.py.def_files:
        module = rel[:-3]
        for name, (kind, line, end, scope) in ctx.py.defs[rel].items():
            if scope or name.startswith("_"):
                continue
            cons = {c[0] for c in ctx.py.consumers(module, name)}
            mention = {f for f in ctx.py.names if name in ctx.py.names[f] and f != rel}
            funcs = {s for f in ctx.py.names for (_l, s) in ctx.py.names[f].get(name, []) if s}
            rows.append((len(cons), len(mention), len(funcs), name, rel, line, kind))
    rows.sort(key=lambda r: (-r[0], -r[1], r[4], r[2]))
    print("候选符号排名（进口方 / 提及文件 / 使用它的函数数），前 %d：" % top)
    print("%-6s %-6s %-6s %-30s %s" % ("进口", "提及", "函数", "符号", "出处"))
    for r in rows[:top]:
        mark = "  ← 已够格进表" if r[0] >= 2 else ""
        print("%-6d %-6d %-6d %-30s %s:%d(%s)%s" % (r[0], r[1], r[2], r[3], r[4], r[5], r[6], mark))
    print("\n上方已收录 %d 个人工判据条目；--audit 只列模块级非下划线符号。" % len(ENTRIES))
    print("判据是「改它要同步别处」，不是「被引用得多」，所以高排名不等于该进表。")
    lists, spread = new_candidates(ctx)
    print("\n表外候选 A：名字像枚举、值是一串字符串、还没进表的清单（人工判断要不要写成 ENTRIES/MIRRORS 条目）")
    if lists:
        for mentions, size, name, rel, line in lists:
            print("  %-28s %-28s:%-6d %2d 个值 / %d 个文件提及" % (name, rel, line, size, mentions))
    else:
        print("  （无）")
    print("\n表外候选 B：跨语言扩散的字面量（≥%d 个文件且至少两种语言），改一侧不会报错的那类" % CROSS_MIN_FILES)
    if spread:
        for count, val, files in spread:
            print("  %-4d 个文件  `%s`  例：%s" % (count, val, "、".join(files)))
    else:
        print("  （无）")
    print("\n判据是「改它要同步别处」，不是「被引用得多」，所以高排名不等于该进表。")

    broken = []
    for e in ENTRIES:
        kind = e["loc"][0]
        if kind == "py" and not ctx.py.exists(e["loc"][1], e["loc"][2]):
            broken.append("符号消失：%s#%s（条目 %s）" % (e["loc"][1][:-3], e["loc"][2], e["name"]))
        elif kind == "anchor" and _find_line(e["loc"][1], e["loc"][2]) is None:
            broken.append("锚点消失：%s 里的 `%s`（条目 %s）" % (e["loc"][1], e["loc"][2], e["name"]))
    for m in MIRRORS:
        res = eval_mirror(m, ctx)
        if res["verdict"] == "broken":
            broken.append("镜像比对侧断裂：%s %s —— %s" % (m["id"], m["title"], res["detail"]))
    if broken:
        print("\n进表的判据里有 %d 处已经指不动了（这就是表在骗人，改 --audit 挑新符号补上）：" % len(broken))
        for b in broken:
            print("  - %s" % b)
        return 1
    print("\n进表的判据全部还能指向实处。")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    modes = [m for m in ("--write", "--check", "--verify", "--audit") if m in argv]
    if len(modes) != 1:
        print(__doc__)
        return 2
    mode = modes[0]
    if mode == "--write":
        return cmd_write()
    if mode == "--check":
        return cmd_check()
    if mode == "--verify":
        return cmd_verify()
    return cmd_audit()


if __name__ == "__main__":
    sys.exit(main())
