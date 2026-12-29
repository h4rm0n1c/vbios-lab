"""Reads nvdriver's source tree (Rust and C) into plain facts: functions, calls, register accesses, tables, controls, commands,
interrupts, log lines, doc comments. Not an importer (the name starts with _); model/nvrs.py turns the facts into items and links.

What is not followed: macros' bodies (only calls written in the tokens of a macro are lost), trait dispatch (a method call on an unknown
receiver is a candidate list, not a call), addresses that depend on a value (counted as "not fixed"). Test code is left out."""
import collections
import re
from pathlib import Path

import tree_sitter
import tree_sitter_c
import tree_sitter_rust

RUST = tree_sitter.Language(tree_sitter_rust.language())
CLANG = tree_sitter.Language(tree_sitter_c.language())
TESTFILE = re.compile(r"(_tests?|_vectors|_oracle|_stock_tests|fixtures)\.(rs|c)$|/(tests|examples|benches)/")
CHIP = re.compile(r"(?<![a-z0-9])(gm10[0-9x]|gm20[0-9x]|gp10[0-9x]|gv100|gv11b|tu10[0-9x]|ga10[0-9x]|gk\d\d[\dx]|ad10[0-9x]|gh100)(?![0-9])", re.I)
# Accessors whose first argument is the register; the value says how sure the name alone is ("any": only with a constant address).
READ = {"read32": True, "rd32": True, "read_reg": True, "read32_checked": True, "read_pri_register": True, "fuse_read": True, "bus_read": True,
        "try_read32": True, "read_pascal_register": True, "read": False, "rd": False}
WRITE = {"write32": True, "wr32": True, "write_reg": True, "write32_checked": True, "write_pascal_register": True, "graphics_write32": True,
         "fuse_write": True, "bus_write": True, "try_write": True, "write32_ordered": True, "write": False, "wr": False}
# C wrappers: the register is the second argument.
SECOND = {"nv_rs_pci_read32": "r", "nv_rs_pci_write32": "w", "nv_rs_pci_read32_irq": "r", "nv_rs_pci_write32_irq": "w"}
NOT_REGISTERS = re.compile(r"rom|image|bytes|buf|data|vbios|table|msg|params|surface|window|sysmem|shared|queue|dmem|imem|guest|bar1|bar2|pramin|config|cfg", re.I)
STOCK_NAME = re.compile(r"_nv\d{6}rm")
XID = re.compile(r"\bXid\b[^0-9%]{0,40}?(\d{1,3})\b")
NOISE = {"new", "default", "from", "into", "get", "set", "len", "is_empty", "iter", "map", "push", "pop", "read", "write", "clone", "eq", "fmt",
         "drop", "next", "insert", "remove", "contains", "as_ref", "as_mut", "ok", "err", "take", "replace", "min", "max", "lock", "free",
         "alloc", "init", "reset", "start", "stop", "send", "receive", "update", "check", "find", "count", "add", "sub", "index", "load", "store"}


def walk(node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.children))


def text(node):
    return node.text.decode(errors="replace") if node is not None else ""


def chips_in(string):
    return {m.upper() for m in CHIP.findall(string)}


def module_of(path):
    """('gpu::irq', crate) of a file under src/."""
    parts = list(Path(path).with_suffix("").parts)
    for head in (("src", "nvidia", "src"), ("src", "nvidia", "kernel"), ("src", "nvidia"), ("src",)):
        if tuple(parts[:len(head)]) == head:
            rest = parts[len(head):]
            if head[-1] == "kernel":
                rest = ["kernel", *rest]
            break
    else:
        rest = parts
    if rest and rest[-1] in ("lib", "mod"):
        rest = rest[:-1]
    return "::".join(rest)


class Function:
    def __init__(self, name, file, line, module, type_, node):
        self.name, self.file, self.line, self.module, self.type, self.node = name, file, line, module, type_, node
        self.id = "::".join(p for p in (module, type_, name) if p)
        self.params, self.doc, self.chips = [], "", chips_in(f"{type_ or ''} {name}")
        self.calls, self.access, self.ctrl, self.cls, self.ioctl, self.cmds, self.irqs = [], [], [], [], [], [], []
        self.logs, self.xids, self.stock, self.near = [], set(), set(), set()


class Tree:
    def __init__(self, root):
        self.root = Path(root)
        self.functions = []
        self.consts = collections.defaultdict(list)          # name -> [(module, value node)]
        self.uses = collections.defaultdict(dict)            # module -> {local name: full path}
        self.controls = set()                                # ids of our control table
        files = sorted(p for p in (self.root / "src").rglob("*") if p.suffix in (".rs", ".c") and p.is_file())
        files += sorted((self.root / "kernel-open").rglob("nv-rs*.c")) if (self.root / "kernel-open").is_dir() else []
        self.files = [p.relative_to(self.root).as_posix() for p in files]
        self.files = [f for f in self.files if not TESTFILE.search(f)]
        for rel in self.files:
            source = (self.root / rel).read_bytes()
            if rel.endswith(".c"):
                self.c_file(rel, tree_sitter.Parser(CLANG).parse(source).root_node)
            else:
                self.items(tree_sitter.Parser(RUST).parse(source).root_node, rel, module_of(rel), None)
        self.cache = {}
        self.index()
        for f in self.functions:
            if not f.file.endswith(".c"):
                self.body(f)
        self.propagate()

    # ---- items

    def items(self, node, file, module, type_):
        doc, test = [], False
        for child in node.named_children:
            kind = child.type
            if kind in ("line_comment", "block_comment"):
                if text(child).startswith(("///", "/**")):
                    doc.append(text(child).lstrip("/* ").rstrip())
                continue
            if kind == "attribute_item":
                if re.search(r"#\[(test|cfg\((all\()?\s*test)\b", text(child)):
                    test = True
                continue
            if not test:
                if kind == "function_item":
                    f = Function(text(child.child_by_field_name("name")), file, child.start_point[0] + 1, module, type_, child)
                    f.doc = " ".join(doc)
                    for p in child.child_by_field_name("parameters").named_children:
                        if p.type == "parameter":
                            f.params.append(text(p.child_by_field_name("pattern")).removeprefix("mut "))
                    self.functions.append(f)
                elif kind == "mod_item" and (body := child.child_by_field_name("body")):
                    name = text(child.child_by_field_name("name"))
                    if name not in ("tests", "test"):
                        self.items(body, file, f"{module}::{name}", None)
                elif kind in ("impl_item", "trait_item") and (body := child.child_by_field_name("body")):
                    target = child.child_by_field_name("type") or child.child_by_field_name("name")
                    self.items(body, file, module, re.sub(r"<.*", "", text(target)).split("::")[-1])
                elif kind in ("const_item", "static_item") and (value := child.child_by_field_name("value")):
                    name = text(child.child_by_field_name("name"))
                    self.consts[name].append((module, value))
                    if name == "METHODS" and file.endswith("control_table.rs"):
                        self.controls |= {int(v, 0) for v in re.findall(r"\bm\(\s*[^,]+,\s*(0x[0-9a-fA-F_]+)", text(value))}
                elif kind == "use_declaration":
                    self.use(module, child.child_by_field_name("argument"), "")
                elif kind == "foreign_mod_item":
                    pass
            doc, test = [], False

    def use(self, module, node, prefix):
        if node is None:
            return
        join = lambda a, b: f"{a}::{b}" if a else b
        if node.type == "scoped_use_list":
            prefix = join(prefix, text(node.child_by_field_name("path")))
            for c in node.child_by_field_name("list").named_children:
                self.use(module, c, prefix)
        elif node.type == "use_list":
            for c in node.named_children:
                self.use(module, c, prefix)
        elif node.type == "use_as_clause":
            self.uses[module][text(node.child_by_field_name("alias"))] = self.absolute(module, join(prefix, text(node.child_by_field_name("path"))))
        elif node.type in ("identifier", "scoped_identifier"):
            full = self.absolute(module, join(prefix, text(node)))
            self.uses[module][full.split("::")[-1]] = full

    @staticmethod
    def absolute(module, path):
        parts, here = path.split("::"), module.split("::") if module else []
        if parts[0] in ("crate", "nv_rs_core", "nv_rs_kernel"):
            head = ["kernel"] if parts[0] == "nv_rs_kernel" or parts[0] == "crate" and here[:1] == ["kernel"] else []
            return "::".join(head + parts[1:])
        if parts[0] == "self":
            return "::".join(here + parts[1:])
        while parts and parts[0] == "super":
            parts, here = parts[1:], here[:-1]
            if not parts or parts[0] != "super":
                return "::".join(here + parts)
        return path

    def c_file(self, file, root):
        for n in walk(root):
            if n.type != "function_definition":
                continue
            d = n.child_by_field_name("declarator")
            while d is not None and d.type != "function_declarator":
                d = d.child_by_field_name("declarator")
            if d is None:
                continue
            f = Function(text(d.child_by_field_name("declarator")), file, n.start_point[0] + 1, "c::" + Path(file).stem, None, n)
            self.functions.append(f)
            for c in walk(n):
                if c.type == "call_expression" and (to := c.child_by_field_name("function")) is not None and to.type == "identifier":
                    f.calls.append(("path", text(to), c.start_point[0] + 1, set(), []))
                elif c.type == "string_literal":
                    self.log(f, c)

    # ---- constants

    def index(self):
        self.by_id, self.by_name, self.by_type = {}, collections.defaultdict(list), collections.defaultdict(list)
        for f in self.functions:
            self.by_id.setdefault(f.id, f)
            self.by_name[f.name].append(f)
            if f.type:
                self.by_type[f.type, f.name].append(f)

    def const_node(self, path, module):
        """The one value node that a name means here, or None."""
        parts = path.split("::")
        name, qualifier = parts[-1], self.absolute(module, "::".join(parts[:-1])) if parts[:-1] else ""
        found = self.consts.get(name)
        if not found:
            return None
        if qualifier:
            hits = [(m, v) for m, v in found if m == qualifier or m.endswith("::" + qualifier)]
        else:
            here = module
            while True:
                hits = [(m, v) for m, v in found if m == here]
                if hits or not here:
                    break
                here = here.rpartition("::")[0]
            if not hits and (full := self.uses[module].get(name)):
                m_ = full.rpartition("::")[0]
                hits = [(m, v) for m, v in found if m == m_ or m.endswith("::" + m_)]
        hits = hits or found
        return hits[0] if len({text(v) for _m, v in hits}) == 1 else None

    def value(self, node, module, depth=0):
        """The integer of an expression that the code fixes, else None."""
        if node is None or depth > 12:
            return None
        t = node.type
        if t == "integer_literal":
            s = re.sub(r"(u|i)(8|16|32|64|size|128)$", "", text(node).replace("_", ""))
            try:
                return int(s, 0) if not (len(s) > 1 and s[0] == "0" and s[1].isdigit()) else int(s)
            except ValueError:
                return None
        if t in ("identifier", "scoped_identifier"):
            hit = self.const_node(text(node), module)
            return self.value(hit[1], hit[0], depth + 1) if hit else None
        if t == "parenthesized_expression":
            return self.value(node.named_children[0], module, depth + 1)
        if t == "type_cast_expression":
            return self.value(node.child_by_field_name("value"), module, depth + 1)
        if t == "unary_expression" and text(node).startswith("!"):
            v = self.value(node.named_children[0], module, depth + 1)
            return None if v is None else ~v & 0xffffffff
        if t == "binary_expression":
            a = self.value(node.child_by_field_name("left"), module, depth + 1)
            b = self.value(node.child_by_field_name("right"), module, depth + 1)
            op = text(node.child_by_field_name("operator"))
            if a is None or b is None:
                return None
            ops = {"+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b, "|": lambda: a | b, "&": lambda: a & b,
                   "<<": lambda: a << b if b < 64 else None, ">>": lambda: a >> b if b < 64 else None}
            return ops[op]() if op in ops else None
        if t == "call_expression":                           # u64::from(X), X.into()
            to = node.child_by_field_name("function")
            args = node.child_by_field_name("arguments").named_children
            if to.type == "scoped_identifier" and text(to).endswith("::from") and len(args) == 1:
                return self.value(args[0], module, depth + 1)
            if to.type == "field_expression" and text(to.child_by_field_name("field")) == "into" and not args:
                return self.value(to.child_by_field_name("value"), module, depth + 1)
        return None

    def elements(self, node, module, depth=0):
        """(name of the table or "literal", its element nodes, the module they are read in) of an expression, or None."""
        if node is None or depth > 6:
            return None
        if node.type == "array_expression":
            return "literal", node.named_children, module
        if node.type == "reference_expression":
            return self.elements(node.child_by_field_name("value"), module, depth + 1)
        if node.type in ("identifier", "scoped_identifier"):
            hit = self.const_node(text(node), module)
            if hit and (inner := self.elements(hit[1], hit[0], depth + 1)):
                return text(node).split("::")[-1], inner[1], inner[2]
        if node.type == "call_expression":
            to = node.child_by_field_name("function")
            if to.type == "field_expression" and text(to.child_by_field_name("field")) in ("iter", "into_iter", "enumerate", "copied", "rev", "zip"):
                return self.elements(to.child_by_field_name("value"), module, depth + 1)
        return None

    # ---- function bodies

    def context(self, node, top):
        """Chips that a match arm, an `if` or a guard around the node names, and the loops that bind names around it."""
        chips, loops, child = set(), [], node
        parent = node.parent
        while parent is not None and child != top:
            if parent.type == "match_arm" and child == parent.child_by_field_name("value"):
                pattern = text(parent.child_by_field_name("pattern"))
                if "!" not in pattern:
                    chips |= chips_in(pattern)
            elif parent.type == "if_expression" and child == parent.child_by_field_name("consequence"):
                condition = text(parent.child_by_field_name("condition"))
                if "!" not in condition and "||" not in condition:
                    chips |= chips_in(condition)
            elif parent.type == "for_expression" and child == parent.child_by_field_name("body"):
                loops.append(parent)
            child, parent = parent, parent.parent
        return chips, loops

    def address(self, node, f, loops):
        """("fixed", [address]), ("table", name, addresses), ("param", index, offset) or ("free",)."""
        v = self.value(node, f.module)
        if v is not None:
            return ("fixed", [v])
        offset, base = 0, node
        if node.type == "call_expression" and (to := node.child_by_field_name("function")).type == "field_expression" \
                and text(to.child_by_field_name("field")) in ("wrapping_add", "checked_add"):
            args = node.child_by_field_name("arguments").named_children
            if args and (add := self.value(args[0], f.module)) is not None:
                return ("free", add)                         # a computed base and a fixed offset
        while base.type in ("type_cast_expression", "parenthesized_expression", "call_expression", "binary_expression"):
            if base.type == "type_cast_expression":
                base = base.child_by_field_name("value")
            elif base.type == "parenthesized_expression":
                base = base.named_children[0]
            elif base.type == "call_expression":
                args = base.child_by_field_name("arguments").named_children
                to = base.child_by_field_name("function")
                if text(to).endswith("::from") and len(args) == 1:
                    base = args[0]
                elif to.type == "field_expression" and text(to.child_by_field_name("field")) == "into":
                    base = to.child_by_field_name("value")
                else:
                    return ("free",)
            else:
                add = self.value(base.child_by_field_name("right"), f.module)
                op = text(base.child_by_field_name("operator"))
                if add is None or op != "+":
                    add = self.value(base.child_by_field_name("left"), f.module)
                    return ("free", add) if add is not None and op == "+" else ("free",)
                offset, base = offset + add, base.child_by_field_name("left")
        name = text(base).lstrip("*")
        for loop in loops:
            pattern = text(loop.child_by_field_name("pattern")).replace("&", "").replace("mut ", "").strip()
            names = [p.strip() for p in pattern.strip("()").split(",")]
            if name not in names:
                continue
            table = self.elements(loop.child_by_field_name("value"), f.module)
            if not table:
                return ("free",)
            out = []
            for element in table[1]:
                if element.type == "reference_expression":
                    element = element.child_by_field_name("value")
                if element.type == "tuple_expression":
                    if len(names) != len(element.named_children):
                        return ("free",)
                    element = element.named_children[names.index(name)]
                if (v := self.value(element, table[2])) is None:
                    return ("free",)
                out.append(v + offset)
            return ("table", table[0], out)
        if name in f.params:
            return ("param", f.params.index(name), offset)
        return ("free", offset) if offset else ("free",)

    def body(self, f):
        body = f.node.child_by_field_name("body")
        if body is None:
            return
        f.stock = set(STOCK_NAME.findall(f.doc))
        stores = {}                                          # buffer -> {index: (value, its name, line)}
        for n in walk(body):
            line = n.start_point[0] + 1
            if n.type == "call_expression":
                self.call(f, n, body, line)
            elif n.type == "string_literal":
                self.log(f, n)
            elif n.type in ("identifier", "scoped_identifier") and re.match(r"XID_\w+$", text(n).split("::")[-1]):
                if (v := self.value(n, f.module)) is not None and v < 256:
                    f.xids.add(v)
            elif n.type == "match_expression":
                self.match(f, n, body)
            elif n.type == "binary_expression" and text(n.child_by_field_name("operator")) == "==":
                subject = text(n.child_by_field_name("left"))
                v = self.value(n.child_by_field_name("right"), f.module)
                if re.search(r"(^|\.)(cmd|command)$", subject) and v in self.controls and not self.table_like(f):
                    f.ctrl.append((v, line, self.context(n, body)[0], False, []))
            elif n.type == "assignment_expression":
                left = n.child_by_field_name("left")
                if left.type == "index_expression" and len(left.named_children) == 2:
                    buffer, at = left.named_children
                    index = self.value(at, f.module)
                    if index in (1, 2):
                        right = n.child_by_field_name("right")
                        stores.setdefault(text(buffer), {})[index] = (right, line, self.context(n, body)[0])
        if f.name.endswith("request_byte"):                  # a command that is built byte by byte: arm 1 is the unit, arm 2 the function
            arms = {}
            for n in walk(body):
                if n.type == "match_arm" and (v := self.value(n.child_by_field_name("value"), f.module)) is not None:
                    pattern = n.child_by_field_name("pattern").named_children
                    if pattern and pattern[0].type == "integer_literal":
                        arms.setdefault(text(pattern[0]), []).append((v, n.start_point[0] + 1))
            for unit, line in arms.get("1", []):
                for function, _line in arms.get("2", [(0, line)]):
                    f.cmds.append(("pmu", unit, function, line, set()))
        for buffer, at in stores.items():
            if 1 in at and re.fullmatch(r"(\w+\.)?(rpc|request|cmd|command)", buffer):
                # The buffer starts as zeros: no store at byte 2 means function 0.
                self.command(f, at[1][0], at[2][0] if 2 in at else None, at[1][1], at[1][2])
        if any(rw == "w" and got[0] == "free" for rw, got, *_ in f.access):
            # An address built at run time: every constant that the function adds to something may be its offset or its base.
            for n in walk(body):
                if n.type == "binary_expression" and text(n.child_by_field_name("operator")) == "+":
                    for side in ("left", "right"):
                        if (v := self.value(n.child_by_field_name(side), f.module)) is not None and 4 <= v < 0x1000000:
                            f.near.add(v)
        if re.search(r"irq|intr|interrupt|service", f"{f.name} {f.module}", re.I):
            self.interrupts(f)

    def call(self, f, n, body, line):
        to = n.child_by_field_name("function")
        args = n.child_by_field_name("arguments").named_children
        if to.type == "generic_function":
            to = to.child_by_field_name("function")
        chips, loops = self.context(n, body)
        receiver, method = None, False
        if to.type == "field_expression":
            receiver, name, method = text(to.child_by_field_name("value")), text(to.child_by_field_name("field")), True
        elif to.type in ("identifier", "scoped_identifier"):
            name = text(to).split("::")[-1]
        else:
            return
        f.calls.append(("self" if receiver == "self" else "method" if method else "path", name if method else text(to), line, chips,
                        [self.address(a, f, loops) for a in args]))
        if name in ("start", "start_rpc") and len(args) == 2:
            self.command(f, args[0], args[1], line, chips)
        where, rw = 0, None
        if name in SECOND:
            where, rw = 1, SECOND[name]
        elif name in READ or name in WRITE:
            rw = "r" if name in READ else "w"
            strong = (READ if rw == "r" else WRITE)[name]
            # A free function read32(bytes, 0x10) reads a buffer; only a closure rd(REG) names a register first.
            if not method and name not in ("rd", "wr"):
                return
            if receiver and NOT_REGISTERS.search(receiver.split(".")[-1]):
                return
            if args and not strong:
                if args[0].type == "integer_literal" and (self.value(args[0], f.module) or 0) < 0x200:
                    return
        if not rw or len(args) <= where:
            return
        got = self.address(args[where], f, loops)
        if name in ("read", "write", "rd", "wr") and got[0] not in ("fixed", "table"):
            return
        value = self.value(args[where + 1], f.module) if rw == "w" and len(args) > where + 1 else None
        f.access.append((rw, got, line, chips, value))

    def match(self, f, n, body):
        subject = text(n.child_by_field_name("value"))
        block = n.child_by_field_name("body")
        for arm in block.named_children if block is not None else []:
            if arm.type != "match_arm":
                continue
            pattern, result = arm.child_by_field_name("pattern"), arm.child_by_field_name("value")
            guard = pattern.child_by_field_name("condition")
            alternatives = [c for c in pattern.named_children if c != guard]
            stack, names = list(alternatives), []
            while stack:
                p = stack.pop()
                if p.type == "or_pattern":
                    stack.extend(p.named_children)
                else:
                    names.append(p)
            table = self.table_like(f) or result.type.endswith("_literal") or re.fullmatch(r"(Some|Ok)\(\s*[\d_xa-fA-F]+\s*\)|\(.*\)|None", text(result), re.S)
            chips = chips_in(text(pattern)) | self.context(arm, body)[0]
            called = [text(c.child_by_field_name("function")).split("::")[-1].split(".")[-1] for c in walk(result) if c.type == "call_expression"]
            refused = bool(re.fullmatch(r"\{?\s*(Err\()?\s*(\w+::)*(NV_ERR_)?NOT_SUPPORTED\s*\)?\s*,?\s*\}?", text(result)))
            for p in names:
                if p.type == "integer_literal":
                    v, const = self.value(p, f.module), ""
                elif p.type in ("identifier", "scoped_identifier"):
                    v, const = self.value(p, f.module), text(p).split("::")[-1]
                else:
                    continue
                if v is None or table:
                    continue
                line = arm.start_point[0] + 1
                if const.startswith(("CLASS_", "NV50_CLASS")) or re.search(r"(^|\.)(h_?class|class_id|class|hclass)$", subject):
                    f.cls.append((v, line, chips, called))
                elif const.startswith(("NV_ESC_", "ESC_", "IOCTL_")) or re.search(r"(^|\.)(escape|nr|ioctl)$", subject):
                    f.ioctl.append((v, line, chips, called))
                elif v in self.controls and not re.search(r"r620_translate|rm_ctrl_cache", f.file) and (re.search(r"cmd|command|method|\bid\b", subject) or const.startswith(("CMD_", "CTRL_"))):
                    f.ctrl.append((v, line, chips, refused, called))

    @staticmethod
    def table_like(f):
        """A function that only says something about a control (its size, who may call it) does not answer it."""
        return bool(re.search(r"size|resiz|refus|privileg|access|allowed|admission|info_in|flags|name", f.name))

    def command(self, f, unit, func, line, chips):
        """A PMU RPC: a constant with UNIT in its name in the unit byte, and a constant function."""
        u, fn_ = self.value(unit, f.module), 0 if func is None else self.value(func, f.module)
        if ("UNIT" in text(unit) or unit.type == "integer_literal") and u is not None and 0 < u < 0x40 and fn_ is not None and fn_ < 0x100:
            f.cmds.append(("pmu", u, fn_, line, chips))
        elif text(unit) in f.params and fn_ is not None:
            f.params_cmd = (f.params.index(text(unit)), fn_, line)

    def interrupts(self, f):
        reads = {a: line for rw, got, line, _c, _v in f.access if rw == "r" and got[0] == "fixed" for a in got[1]}
        status = {a: line for a, line in reads.items() if 0 <= a < 0x1000000}
        if not status:
            return
        names = {}                                           # address -> constant name, to keep interrupt status registers only
        for c in walk(f.node):
            if c.type in ("identifier", "scoped_identifier"):
                word = text(c).split("::")[-1]
                if word.isupper() and re.search(r"INTR|INTERRUPT", word) and (v := self.value(c, f.module)) is not None:
                    names[word] = v
        registers = {v for v in names.values() if v in status}
        masks = {v.bit_length() - 1 for v in names.values() if v and v & (v - 1) == 0 and v not in status and v < 1 << 32}
        for register in registers:
            f.irqs.append((register, sorted(masks) if len(registers) == 1 else [], status[register]))

    def log(self, f, node):
        s = text(node)[1:-1]
        if "Xid" in s:
            f.xids |= {int(x) for x in XID.findall(s) if int(x) < 256}
        if re.search(r"Xid|NVRM:|nvdriver:|nv-rs:", s):
            f.logs.append((s[:120], node.start_point[0] + 1))

    # ---- helpers that take the register or the unit from their caller

    def resolve(self, f, kind, target):
        """(functions, grade) that a call can mean."""
        name = target.split("::")[-1].split(".")[-1]
        if kind == "self" and f.type:
            if hits := self.by_type.get((f.type, name)):
                return hits[:1], "D"
        if kind == "path":
            if "::" in target:
                head = target.split("::")[0]
                if head == "Self" and f.type:
                    return self.by_type.get((f.type, name), [])[:1], "D"
                full = self.absolute(f.module, target)
                if head in self.uses[f.module]:
                    full = self.uses[f.module][head] + "::" + target.split("::", 1)[1]
                if hit := self.by_id.get(full) or self.by_id.get(f"{f.module}::{full}"):
                    return [hit], "D"
                tail = "::".join(full.split("::")[-2:])
                hits = [g for g in self.by_name.get(name, []) if g.id == tail or g.id.endswith("::" + tail)]
                return (hits, "D") if len(hits) == 1 else ([], "I")
            if hit := self.by_id.get(f"{f.module}::{name}"):
                return [hit], "D"
            if (full := self.uses[f.module].get(name)) and (hit := self.by_id.get(full)):
                return [hit], "D"
            hits = [g for g in self.by_name.get(name, []) if not g.type]
            return (hits, "D") if len(hits) == 1 else ([], "I")
        if name in NOISE:
            return [], "I"
        hits = [g for g in self.by_name.get(name, []) if g.type]
        return (hits, "I") if 0 < len(hits) <= 4 else ([], "I")

    def propagate(self):
        """An access at a parameter of a helper is an access of each caller that gives a fixed value there."""
        calls = []
        for f in self.functions:
            for kind, target, line, chips, args in f.calls:
                key = (f.id, kind, target)
                if key not in self.cache:
                    self.cache[key] = self.resolve(f, kind, target)
                hits, grade = self.cache[key]
                if hits:
                    calls.append((f, hits, grade, line, chips, args, kind))
        summary = collections.defaultdict(set)               # function id -> {(rw, parameter, offset)}
        for f in self.functions:
            for rw, got, *_ in f.access:
                if got[0] == "param":
                    summary[f.id].add((rw, got[1], got[2]))
        seen, self.via = set(), 0
        for _round in range(4):
            more = False
            for f, hits, grade, line, chips, args, kind in calls:
                if len(hits) != 1:
                    continue
                g = hits[0]
                for rw, index, offset in list(summary.get(g.id, ())):
                    if index >= len(args) or (f.id, g.id, line, rw, index, offset) in seen:
                        continue
                    got = args[index]
                    seen.add((f.id, g.id, line, rw, index, offset))
                    more = True
                    if got[0] in ("fixed", "table"):
                        values = got[-1]
                        f.access.append((rw, ("via", g.id, [v + offset for v in values], grade), line, chips, None))
                    elif got[0] == "param":
                        summary[f.id].add((rw, got[1], got[2] + offset))
            if not more:
                break
        done = set()                                         # the unit of a command can come down through more than one helper
        for _round in range(4):
            for f, hits, grade, line, chips, args, kind in calls:
                if len(hits) != 1 or not hasattr(hits[0], "params_cmd") or (f.id, hits[0].id, line) in done:
                    continue
                index, function, _ = hits[0].params_cmd
                if index >= len(args):
                    continue
                got = args[index]
                if got[0] == "fixed" and 0 < got[1][0] < 0x40:
                    f.cmds.append(("pmu", got[1][0], function, line, chips))
                elif got[0] == "param":
                    f.params_cmd = (got[1], function, line)
                else:
                    continue
                done.add((f.id, hits[0].id, line))


def divergences(path):
    """[(SD id, the stock names of "Stock", the files and symbols of "Code", the whole text)] of STOCK_DIVERGENCES.md."""
    out = []
    body = Path(path).read_text(errors="replace")
    for block in re.split(r"^### ", body, flags=re.M)[1:]:
        m = re.match(r"(SD-\w+)", block)
        if not m:
            continue
        field = lambda name: (re.search(rf"^- \*\*{name}:?\*\*:?(.*?)(?=^- \*\*|\Z)", block, re.M | re.S) or [None, ""])[1]
        code = re.findall(r"`([^`]+)`", field("Code"))
        files = [c for c in code if re.search(r"\.(rs|c|h)$", c)]
        symbols = [c.split("::")[-1].rstrip("()") for c in code if re.fullmatch(r"[A-Za-z_][\w:]*(\(\))?", c)]
        out.append((m[1], sorted(set(STOCK_NAME.findall(field("Stock")))), files, symbols, block))
    return out
