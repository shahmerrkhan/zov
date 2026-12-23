"""The no-bypass scan (plan-privacy §15 R6): a static walk over every name and attribute reference in
clicky/, not only calls. The approved sites live in `bypass_sites.toml` (written once, there); this
module only finds sites. `scan(root)` scans a package folder; `scan_source(rel, text)` scans one fake
module (the planted-bypass test). Each result is a dict: check name → set of site tuples.

Checks (each site is (file, function, what)):
- names:     every reference to a sensitive name (the gate's makers and private names, the provider
             classes and methods): an attribute, an import alias, a bare name for the classes.
- templates: every gate.fixed / fill / plain_system_prompt call whose first argument is not a literal
             or an ALL_CAPS constant, however the gate is imported; and any other use of those names.
- dynamic:   getattr / setattr / delattr / hasattr with a sensitive or non-literal name; __dict__, __new__, a __class__ change (R9),
             vars(), globals(), __setattr__, __import__, importlib, star imports. Outside the gate.
- spawn:     every process start, with its program ((file, function, api, program)); `forbidden` holds
             curl / wget / nc / python -c anywhere in a spawn's literal arguments.
- network:   every network module import ((file, module)) and socket-opening call outside the providers.
- pixels:    every pixel read outside clicky/privacy/ (and screen/capture.py raw_grab).
- requests:  every GeminiRequest built ((file, function)).
"""
from __future__ import annotations

import ast
import pathlib
import tomllib

HERE = pathlib.Path(__file__).resolve().parent
CONFIG = tomllib.loads((HERE / "bypass_sites.toml").read_text())
RULES = CONFIG["rules"]


def _set(key):
    return set(RULES[key])


def _module_of(rel: str) -> list[str]:
    parts = rel[:-3].split("/")
    return parts[:-1] if parts[-1] == "__init__" else parts


def _absolute(rel: str, module: str | None, level: int) -> str:
    if level == 0:
        return module or ""
    pkg = _module_of(rel)
    if not rel.endswith("__init__.py"):
        pkg = pkg[:-1]
    base = pkg[: len(pkg) - (level - 1)] if level > 1 else pkg
    return ".".join(base + ([module] if module else []))


class _Module:
    def __init__(self, rel: str, tree: ast.AST):
        self.rel, self.tree = rel, tree
        self.parent: dict[ast.AST, ast.AST] = {}
        for n in ast.walk(tree):
            for c in ast.iter_child_nodes(n):
                self.parent[c] = n
        self.binds: dict[str, str] = {}  # local name → qualified name (imports and plain aliases)
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.asname:
                        self.binds[a.asname] = a.name
                    else:
                        top = a.name.split(".")[0]
                        self.binds[top] = top
            elif isinstance(n, ast.ImportFrom):
                mod = _absolute(rel, n.module, n.level)
                for a in n.names:
                    if a.name != "*":
                        self.binds[a.asname or a.name] = f"{mod}.{a.name}" if mod else a.name
        for n in ast.walk(tree):  # x = <a qualified thing>: x is that thing too
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                q = self.resolve(n.value)
                if q:
                    self.binds.setdefault(n.targets[0].id, q)
        self.patterns = {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) for t in n.targets
                         if isinstance(t, ast.Name) and isinstance(n.value, ast.Call)
                         and self.resolve(n.value.func) == "re.compile"}

    def resolve(self, node) -> str | None:
        if isinstance(node, ast.Name):
            return self.binds.get(node.id)
        if isinstance(node, ast.Attribute):
            base = self.resolve(node.value)
            return f"{base}.{node.attr}" if base else None
        return None

    def func_of(self, n) -> str:
        while n in self.parent:
            n = self.parent[n]
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return n.name
        return "<module>"

    def is_call_func(self, n) -> ast.Call | None:
        up = self.parent.get(n)
        return up if isinstance(up, ast.Call) and up.func is n else None


def _literal(a) -> bool:
    return (isinstance(a, ast.Constant) and isinstance(a.value, str) or isinstance(a, ast.Name) and a.id.isupper()
            or isinstance(a, ast.Attribute) and a.attr.isupper())


def _program(call: ast.Call) -> str:
    if not call.args:
        return ""
    a0 = call.args[0]
    if isinstance(a0, (ast.List, ast.Tuple)) and a0.elts:
        a0 = a0.elts[0]
    return ast.unparse(a0)


def _literal_args(call: ast.Call) -> list[str]:
    out = []
    for a in call.args:
        for e in (a.elts if isinstance(a, (ast.List, ast.Tuple)) else [a]):
            if isinstance(e, ast.Constant) and isinstance(e.value, str):
                out.append(e.value)
    return out


def _forbidden(call: ast.Call, program: str) -> str | None:
    args = _literal_args(call)
    for s in args:
        word = s.split()[0].rsplit("/", 1)[-1] if s.split() else ""
        if word in _set("forbidden_programs"):
            return word
    looks_python = "python" in program.lower() or "executable" in program.lower() \
        or any(s.rsplit("/", 1)[-1].startswith("python") for s in args[:1])
    if looks_python and "-c" in args:
        return "python -c"
    return None


def scan_module(rel: str, tree: ast.AST) -> dict[str, set]:
    m = _Module(rel, tree)
    out = {k: set() for k in ("names", "templates", "dynamic", "spawn", "forbidden", "network", "pixels", "requests")}
    gate_mod = RULES["gate_module"]
    in_gate = rel == RULES["gate_file"]
    in_provider = rel in _set("provider_files")
    in_privacy = rel.startswith(RULES["privacy_dir"])
    attr_names, bare_names = _set("sensitive_attributes"), _set("sensitive_bare_names")
    sensitive = attr_names | bare_names | _set("templates")
    spawn_api, spawn_attrs, spawn_modules = _set("spawn_api"), _set("spawn_attributes"), _set("spawn_modules")
    spawn_ok_members = _set("spawn_module_constants")
    wrappers = _set("spawn_wrappers")
    net_mods, net_ok = _set("network_modules"), _set("network_ok_modules")
    pixel_attrs, pixel_names, pixel_mods = _set("pixel_attributes"), _set("pixel_bare_names"), _set("pixel_modules")
    pixel_ok = {tuple(x) for x in RULES["pixel_ok_sites"]}

    def net_import(qual: str) -> bool:
        if qual in net_ok or any(qual.startswith(ok + ".") for ok in net_ok):
            return False
        return any(qual == n or qual.startswith(n + ".") for n in net_mods)

    def pixel(n, what):
        f = m.func_of(n)
        if not in_privacy and (rel, f) not in pixel_ok:
            out["pixels"].add((rel, f, what))

    def spawn(n, call, api):
        prog = _program(call) if call is not None else "<not called>"
        out["spawn"].add((rel, m.func_of(n), api, prog))
        bad = _forbidden(call, prog) if call is not None else None
        if bad:
            out["forbidden"].add((rel, m.func_of(n), bad))

    for n in ast.walk(tree):
        # ---- imports: network, pixels, dynamic, aliases of sensitive names
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            if isinstance(n, ast.Import):
                quals = [a.name for a in n.names]
            else:
                mod = _absolute(rel, n.module, n.level)
                quals = [mod] + [f"{mod}.{a.name}" for a in n.names if a.name != "*"]
                if any(a.name == "*" for a in n.names):
                    out["dynamic"].add((rel, m.func_of(n), f"from {mod} import *"))
                for a in n.names:
                    if a.name in sensitive and not in_gate:
                        out["names"].add((rel, m.func_of(n), f"from {mod} import {a.name}"))
                    elif mod == gate_mod and a.name.startswith("_") and not in_gate:  # R9: any private gate name
                        out["names"].add((rel, m.func_of(n), f"from {mod} import {a.name}"))
                    if a.name in pixel_names:
                        pixel(n, f"from {mod} import {a.name}")
            for q in quals:
                if net_import(q) and not in_provider:
                    out["network"].add((rel, q))
                if any(q == p or q.startswith(p + ".") for p in pixel_mods):
                    pixel(n, f"import {q}")
                if q.split(".")[0] == "importlib" and not in_gate:
                    out["dynamic"].add((rel, m.func_of(n), f"import {q}"))
            continue
        if isinstance(n, ast.Attribute):
            what, f = ast.unparse(n), m.func_of(n)
            call = m.is_call_func(n)
            recv_q = m.resolve(n.value)
            qual = m.resolve(n)
            # 1. sensitive names (regex .search on a compiled pattern or on `re` is told apart by type)
            if n.attr in attr_names | bare_names and not in_gate:
                regex = n.attr in _set("regex_methods") and (
                    recv_q == "re" or isinstance(n.value, ast.Name) and n.value.id in m.patterns
                    or (recv_q or "") in _COMPILED)
                if not regex:
                    out["names"].add((rel, f, what))
            # R9: the gate's own tables and attributes, and any other private name of the gate module
            if not in_gate and (n.attr in _set("gate_private_attributes")
                                or recv_q == gate_mod and n.attr.startswith("_") and not n.attr.startswith("__")):
                out["names"].add((rel, f, what))
            # R9: an object's type changed (x.__class__ = ...)
            if n.attr in _set("store_attributes") and isinstance(n.ctx, (ast.Store, ast.Del)) and not in_gate:
                out["dynamic"].add((rel, f, f"{what} assigned"))
            # templates
            if n.attr in _set("templates") and recv_q == gate_mod and not in_gate:
                if call is None:
                    out["templates"].add((rel, f, f"{what} used as a value"))
                elif not (call.args and _literal(call.args[0])):
                    out["templates"].add((rel, f, ast.unparse(call.args[0]) if call.args else ""))
            # 2. dynamic attribute access
            if n.attr in _set("dynamic_attributes") and not in_gate:
                out["dynamic"].add((rel, f, what))
            # 3. spawns
            if qual in spawn_api or n.attr in spawn_attrs:
                spawn(n, call, qual or n.attr)
            elif recv_q in spawn_modules and n.attr not in spawn_ok_members:
                spawn(n, call, qual)
            # 4. socket-opening calls
            if n.attr in _set("network_attributes") and not in_provider:
                out["network"].add((rel, what))
            # 5. pixel reads
            if n.attr in pixel_attrs or n.attr in pixel_names:
                pixel(n, what)
            if n.attr == "GeminiRequest" and call is not None:
                out["requests"].add((rel, f))
            continue
        if isinstance(n, ast.Name):
            f = m.func_of(n)
            q = m.binds.get(n.id)
            call = m.is_call_func(n)
            if n.id in bare_names and not in_gate:
                out["names"].add((rel, f, n.id))
            if n.id in pixel_names:
                pixel(n, n.id)
            if q == gate_mod and not in_gate and not isinstance(m.parent.get(n), ast.Attribute):
                out["templates"].add((rel, f, f"{n.id} (the gate module) used as a value"))
            if q and q.startswith(gate_mod + ".") and q.rsplit(".", 1)[1] in _set("templates") and not in_gate:
                if call is None:
                    out["templates"].add((rel, f, f"{n.id} used as a value"))
                elif not (call.args and _literal(call.args[0])):
                    out["templates"].add((rel, f, ast.unparse(call.args[0]) if call.args else ""))
            if n.id in _set("dynamic_builtins") and isinstance(n.ctx, ast.Load) and not in_gate:
                a1 = call.args[1] if call is not None and len(call.args) > 1 else None
                if n.id in _set("dynamic_always") or call is None or not isinstance(a1, ast.Constant) \
                        or a1.value in sensitive | _set("store_attributes") | _set("gate_private_attributes"):
                    out["dynamic"].add((rel, f, ast.unparse(call) if call is not None else n.id))
            if q in spawn_api:
                spawn(n, call, q)
            if q in wrappers:
                spawn(n, call, q.rsplit(".", 1)[1])
            if n.id == "GeminiRequest" and call is not None:
                out["requests"].add((rel, f))
    # a wrapper's own module calls it by its bare name
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            q = ".".join(_module_of(rel)) + "." + n.func.id
            if q in wrappers and n.func.id not in m.binds:
                out["spawn"].add((rel, m.func_of(n), n.func.id, _program(n)))
                bad = _forbidden(n, _program(n))
                if bad:
                    out["forbidden"].add((rel, m.func_of(n), bad))
    return out


_COMPILED: set[str] = set()  # qualified names of compiled-pattern constants across the scanned package


def _merge(into, part):
    for k, v in part.items():
        into.setdefault(k, set()).update(v)


def scan(root: pathlib.Path) -> dict[str, set]:
    """Scan every .py file under root (root is the `clicky` folder); paths are reported from its parent."""
    files = [(str(p.relative_to(root.parent)), ast.parse(p.read_text())) for p in sorted(root.rglob("*.py"))]
    _COMPILED.clear()
    for rel, tree in files:
        mod = ".".join(_module_of(rel))
        _COMPILED.update(f"{mod}.{name}" for name in _Module(rel, tree).patterns)
    out: dict[str, set] = {}
    for rel, tree in files:
        _merge(out, scan_module(rel, tree))
    return out


def scan_source(rel: str, text: str) -> dict[str, set]:
    return scan_module(rel, ast.parse(text))


def approved(key: str) -> set:
    return {tuple(x) for x in CONFIG["approved"][key]}
