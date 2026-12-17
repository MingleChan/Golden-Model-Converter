#!/usr/bin/env python3
"""Generate a DPI-C interface for C and C++ golden models."""

import argparse
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile

try:
    from clang import cindex as ci
    from clang.cindex import CursorKind as CK, TypeKind as TK
except ImportError:
    raise SystemExit("需要 libclang，请运行 python3 -m pip install libclang==18.1.1")


SOURCES = {".c", ".cc", ".cpp", ".cxx", ".C"}
ARRAYS = {TK.CONSTANTARRAY, TK.INCOMPLETEARRAY, TK.VARIABLEARRAY}
SCOPES = {CK.NAMESPACE, CK.LINKAGE_SPEC, CK.UNEXPOSED_DECL}
UNSIGNED = {TK.UCHAR, TK.CHAR_U, TK.USHORT, TK.UINT, TK.ULONG, TK.ULONGLONG}
SIGNED = {TK.SCHAR, TK.CHAR_S, TK.SHORT, TK.INT, TK.LONG, TK.LONGLONG}
INTEGERS = {1: ("char", "byte"), 2: ("short", "shortint"),
            4: ("int", "int"), 8: ("long long", "longint")}
HANDLE = ("void *", "chandle")


class Unsupported(ValueError):
    """A valid C/C++ interface for which we cannot infer a safe DPI contract."""


def scalar(t):
    """Use the native DPI scalar ABI, preserving width and signedness."""
    if t.kind == TK.BOOL:
        return "svBit", "bit"
    if t.kind == TK.FLOAT:
        return "float", "shortreal"
    if t.kind == TK.DOUBLE:
        return "double", "real"
    if t.kind == TK.ENUM:
        return scalar(t.get_declaration().enum_type.get_canonical())
    if t.kind in SIGNED | UNSIGNED and t.get_size() in INTEGERS:
        c, sv = INTEGERS[t.get_size()]
        if t.kind in UNSIGNED:
            return "unsigned " + c, sv + " unsigned"
        return c, sv
    raise Unsupported(f"不支持的标量类型 {t.spelling}")


def pointer(t):
    target = t.get_pointee()
    if target.kind in {TK.FUNCTIONPROTO, TK.FUNCTIONNOPROTO, TK.POINTER} | ARRAYS:
        raise Unsupported(f"不支持的复合指针 {t.spelling}")
    return HANDLE


def result_types(t):
    if t.kind == TK.VOID:
        return "void", "void"
    if t.kind == TK.POINTER:
        return pointer(t)
    return scalar(t)


@dataclass
class Argument:
    c: str
    sv: str
    expr: str
    before: str = ""
    after: str = ""


def argument(t, index, cpp, failure):
    name = f"arg{index}"
    local = f"tmp{index}"
    if t.kind in ARRAYS:
        elem = t.element_type
        if elem.kind not in SIGNED | UNSIGNED | {TK.FLOAT, TK.DOUBLE, TK.BOOL}:
            raise Unsupported(f"不支持的数组元素 {elem.spelling}")
        _, sv = scalar(elem)
        direction = "input" if t.is_const_qualified() or elem.is_const_qualified() else "inout"
        minimum = max(1, t.element_count) if t.kind == TK.CONSTANTARRAY else 1
        # Only expose contiguous, standard-layout open arrays to the algorithm.
        before = f"""    {elem.spelling} *{local} = {name} ? ({elem.spelling} *)svGetArrayPtr({name}) : NULL;
    if (!{local} || svDimensions({name}) != 1 || svSize({name}, 1) < {minimum} ||
        (size_t)svSizeOfArray({name}) != sizeof(*{local}) * (size_t)svSize({name}, 1)) {{
        fprintf(stderr, "%s: incompatible DPI array {name}\\n", __func__);
        {failure}
    }}
"""
        return Argument(f"const svOpenArrayHandle {name}",
                        f"{direction} {sv} {name}[]", local, before)
    if t.kind == TK.LVALUEREFERENCE:
        target = t.get_pointee()
        c, sv = scalar(target)
        base = target.spelling
        if target.is_const_qualified():
            return Argument(f"{c} {name}", f"input {sv} {name}",
                            f"({base}){name}")
        return Argument(f"{c} *{name}", f"inout {sv} {name}", local,
                        f"    {base} {local} = ({base})*{name};\n",
                        f"    *{name} = ({c}){local};\n")
    if t.kind == TK.POINTER:
        c, sv = pointer(t)
    else:
        c, sv = scalar(t)
    # In C, void* converts to object pointers implicitly, including unnamed types.
    expr = f"({t.spelling}){name}" if cpp or t.kind == TK.BOOL else name
    return Argument(f"{c} {name}", f"input {sv} {name}", expr)


def qualified_name(fn):
    parts = [fn.spelling]
    scope = fn.semantic_parent
    while scope.kind != CK.TRANSLATION_UNIT:
        if scope.kind == CK.NAMESPACE:
            if scope.spelling:
                parts.append(scope.spelling)
        elif scope.kind not in SCOPES:
            raise Unsupported("非自由函数")
        scope = scope.semantic_parent
    return "::".join(reversed(parts))


def signature(fn, name, contents):
    # Keep source spelling (including typedefs, macros and default arguments).
    # A macro generating the entire definition can have an empty source range.
    for node in fn.get_children():
        if node.kind == CK.COMPOUND_STMT:
            start = fn.extent.start.offset
            stop = node.extent.start.offset
            text = contents[start:stop].decode("utf-8", errors="replace").strip()
            if "(" in text and ")" in text:
                return text
            break
    params = []
    for p in fn.get_arguments():
        base, sep, dims = p.type.spelling.partition("[")
        params.append(f"{base} {p.spelling}{sep}{dims}".strip())
    return f"{fn.result_type.spelling} {name}({', '.join(params)})"


@dataclass
class Export:
    location: str
    original: str
    symbol: str
    c_ret: str
    c_args: str
    sv_ret: str
    sv_args: str
    linkage: str
    body: str

    @property
    def prototype(self):
        return f"{self.c_ret} {self.symbol}({self.c_args})"

    @property
    def definition(self):
        return f"{self.linkage}{self.prototype}\n{{\n{self.body}}}\n"

    @property
    def sv(self):
        return f'import "DPI-C" function {self.sv_ret} {self.symbol}({self.sv_args});'


def wrap(fn, cpp, params, location, contents):
    name = qualified_name(fn)
    symbol = "dpi_" + name.replace("::", "_")
    if fn.type.kind == TK.FUNCTIONPROTO and fn.type.is_function_variadic():
        raise Unsupported("可变参数")
    if not re.fullmatch(r"\w+", symbol, re.ASCII) or name == "main":
        raise Unsupported("程序入口、运算符或特殊标识符")
    ret = fn.result_type.get_canonical()
    c_ret, sv_ret = result_types(ret)
    void = ret.kind == TK.VOID
    failure = "return;" if void else "return 0;"
    args = [argument(t, i, cpp, failure) for i, t in enumerate(params)]
    c_args = ", ".join(a.c for a in args) or "void"
    sv_args = ", ".join(a.sv for a in args)
    body = "".join(a.before for a in args)
    callee = name
    if cpp:
        # Select the exact overload even when the DPI representation is shared.
        types = ", ".join(t.spelling for t in fn.type.get_canonical().argument_types())
        if re.search(r"\((anonymous|unnamed)", types + ret.spelling):
            raise Unsupported("无法在全局作用域引用匿名类型")
        body += f"    using Fn = {ret.spelling} (*)({types});\n"
        callee = f"static_cast<Fn>(&::{name})"
    call = f"{callee}({', '.join(a.expr for a in args)})"
    if void:
        body += f"    {call};\n"
    else:
        body += f"    {c_ret} result = ({c_ret}){call};\n"
    body += "".join(a.after for a in args)
    if not void:
        body += "    return result;\n"
    linkage = 'extern "C" ' if cpp else ""
    return Export(location, signature(fn, name, contents), symbol, c_ret, c_args,
                  sv_ret, sv_args, linkage, body)


def functions(cursor, root):
    """Walk declaration scopes only. Do not descend into system headers or bodies."""
    for child in cursor.get_children():
        if child.kind not in SCOPES | {CK.FUNCTION_DECL, CK.FUNCTION_TEMPLATE}:
            continue
        file = child.location.file
        if file and not Path(file.name).is_relative_to(root):
            continue
        if child.kind in SCOPES:
            yield from functions(child, root)
        elif file:
            yield child


# Parsed only when no project, simulator or system header is available.
DPI_PARSE_HEADER = """#pragma once
typedef unsigned char svScalar;
typedef svScalar svBit, svLogic;
typedef unsigned int svBitVecVal;
typedef struct { unsigned int aval, bval; } svLogicVecVal;
typedef void *svOpenArrayHandle;
typedef void *svScope;
#ifdef __cplusplus
extern "C" {
#endif
void *svGetArrayPtr(const svOpenArrayHandle);
void *svGetArrElemPtr1(const svOpenArrayHandle, int);
int svDimensions(const svOpenArrayHandle);
int svSize(const svOpenArrayHandle, int);
int svSizeOfArray(const svOpenArrayHandle);
#ifdef __cplusplus
}
#endif
"""


def analyze(root, sources, flags, fallback):
    files = set(sources)
    used_fallback = False
    index = ci.Index.create()
    exports = defaultdict(list)
    skipped = []
    seen, symbols = set(), set()
    contents = {}
    for source in sources:
        cpp = source.suffix != ".c"
        std = "-std=gnu++17" if cpp else "-std=gnu11"
        tu = index.parse(str(root / source), args=[std, *flags, "-idirafter", str(fallback.parent)])
        for inclusion in tu.get_includes():
            path = Path(inclusion.include.name).resolve()
            if path == fallback:
                used_fallback = True
            elif path.is_relative_to(root):
                files.add(path.relative_to(root))
        errors = [str(d) for d in tu.diagnostics if d.severity >= ci.Diagnostic.Error]
        if errors:
            if used_fallback:
                errors.append("当前使用简化的 svdpi.h，请用 -I 指定仿真器头文件目录。")
            raise ValueError(f"{source} 解析失败\n" + "\n".join(errors))
        declarations = list(functions(tu.cursor, root))
        # A prototype may express an array bound that the definition spells as T*.
        arrays = {}
        for fn in declarations:
            if fn.kind == CK.FUNCTION_DECL:
                symbols.add(fn.spelling)
                for i, p in enumerate(fn.get_arguments()):
                    t = p.type.get_canonical()
                    if t.kind in ARRAYS:
                        key = (fn.get_usr(), i)
                        if key not in arrays or t.kind == TK.CONSTANTARRAY:
                            arrays[key] = t
        for fn in declarations:
            if not fn.is_definition():
                continue
            path = Path(fn.location.file.name).resolve()
            if not path.is_relative_to(root):
                continue
            key = (path, fn.get_usr())
            if key in seen:
                continue
            seen.add(key)
            loc = f"{path.relative_to(root)}:{fn.location.line}"
            try:
                if fn.kind == CK.FUNCTION_TEMPLATE:
                    raise Unsupported("函数模板需要显式实例化")
                params = [arrays.get((fn.get_usr(), i), p.type.get_canonical())
                          for i, p in enumerate(fn.get_arguments())]
                if path not in contents:
                    contents[path] = path.read_bytes()
                export = wrap(fn, cpp, params, loc, contents[path])
                exports[source].append(export)
            except Unsupported as exc:
                skipped.append(f"- `{loc}` ⋅ `{fn.displayname}` — {exc}")
    # Reserve existing function names from every translation unit before
    # assigning C linkage names to overloads and file-local functions.
    for group in exports.values():
        for export in group:
            base = export.symbol
            n = 1
            while export.symbol in symbols:
                n += 1
                export.symbol = f"{base}_{n}"
            symbols.add(export.symbol)
    return exports, skipped, files, used_fallback


def makefile(sources, flags):
    linker = "$(CXX)" if any(p.suffix != ".c" for p in sources) else "$(CC)"
    objects = " ".join(f".dpi_build/{i}.o" for i in range(len(sources)))
    lines = [f"""# Set this directory here or on the make command line.
SVDPI_INC ?=
CFLAGS ?= -O2 -std=gnu11
CXXFLAGS ?= -O2 -std=gnu++17
MODEL_FLAGS := {flags}
OBJECTS := {objects}

.PHONY: all clean
all: libgolden.so

libgolden.so: $(OBJECTS)
	{linker} -shared $(LDFLAGS) -o $@ $^ $(LDLIBS)

.dpi_build:
	mkdir -p $@

clean:
	$(RM) $(OBJECTS) $(OBJECTS:.o=.d) libgolden.so
	@rmdir .dpi_build 2>/dev/null || true

-include $(OBJECTS:.o=.d)
"""]
    for i, source in enumerate(sources):
        compiler = "$(CC) $(CFLAGS)" if source.suffix == ".c" else "$(CXX) $(CXXFLAGS)"
        escaped = source.as_posix().replace(" ", "\\ ")
        lines.append(f""".dpi_build/{i}.o: {escaped} Makefile | .dpi_build
	{compiler} $(CPPFLAGS) $(MODEL_FLAGS) $(if $(SVDPI_INC),-I"$(SVDPI_INC)") -fPIC -MMD -MP -c "./$<" -o $@
""")
    return "\n".join(lines)


def generate(root, out, sources, flags, exports, skipped, files, used_fallback):
    for path in files:
        (out / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / path, out / path)
    count = sum(map(len, exports.values()))
    header = """#ifndef GOLDEN_DPI_H_INCLUDED
#define GOLDEN_DPI_H_INCLUDED
#include <svdpi.h>
#ifdef __cplusplus
extern "C" {
#endif
"""
    package = ["package golden_dpi;"]
    report = ["# DPI-C 转换报告", "",
              f"源文件 {len(sources)} 个，已生成接口 {count} 个，跳过 {len(skipped)} 个。",
              "", "## 已生成的接口", ""]
    if used_fallback:
        note = "解析使用了临时简化版 svdpi.h，编译时请提供真实仿真器头文件。"
        print(note)
        report[2:2] = [note, ""]
    for source, group in exports.items():
        with (out / source).open("a", encoding="utf-8") as f:
            f.write('\n\n/* Generated DPI-C entry points */\n#include "golden_dpi.h"\n')
            if any("svOpenArrayHandle" in e.prototype for e in group):
                f.write("#include <stdio.h>\n")
            for e in group:
                f.write("\n" + e.definition)
                header += e.prototype + ";\n"
                package.append("    " + e.sv)
                report.extend([f"### `{e.location}` → `{source}`", "",
                               "原始签名", "```cpp", e.original, "```", "",
                               "DPI-C 签名和 SV 导入", "```", e.prototype + ";",
                               e.sv, "```", ""])
    header += "#ifdef __cplusplus\n}\n#endif\n#endif\n"
    package.append("endpackage")
    report.extend(["## 已跳过", "", *(skipped or ["无"]), ""])
    for name, data in [("golden_dpi.h", header), ("golden_dpi.sv", "\n".join(package) + "\n"),
                       ("conversion_report.md", "\n".join(report)),
                       ("Makefile", makefile(sources, flags))]:
        (out / name).write_text(data, encoding="utf-8")


def compiler_flags(root, includes, defines):
    # The pip libclang wheel may lack builtin headers such as stddef.h.
    flags = []
    if shutil.which("clang"):
        resource = subprocess.check_output(["clang", "-print-resource-dir"], text=True)
        flags.append("-resource-dir=" + resource.strip())
    elif shutil.which("gcc"):
        builtin = subprocess.check_output(["gcc", "-print-file-name=include"], text=True)
        flags.extend(["-isystem", builtin.strip()])
    build = []
    for path in [root, *includes]:
        path = path.resolve(strict=True)
        flags.append("-I" + str(path))
        relative = path.relative_to(root) if path.is_relative_to(root) else path
        build.append("-I" + relative.as_posix())
    for define in defines:
        flags.append("-D" + define)
        build.append("-D" + define)
    if any(re.search(r"[$#\\\n\r]", flag) for flag in build):
        raise ValueError("搜索路径或宏包含 Makefile 不支持的特殊字符")
    return flags, shlex.join(build)


def convert(args):
    root = args.directory.resolve(strict=True)
    if not root.is_dir() or not root.name:
        raise ValueError("请指定有效的模型目录")
    output = root.with_name(root.name + "_converted")
    if output.exists() or output.is_symlink():
        raise ValueError(f"输出路径已存在，请先移走或重命名 {output}")
    reserved = ("golden_dpi.h", "golden_dpi.sv", "conversion_report.md", ".dpi_build")
    for name in reserved:
        if (root / name).exists():
            raise ValueError(f"输入中存在保留名称 {name}")
    sources = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if ".git" in rel.parts or "__pycache__" in rel.parts:
            continue
        if path.is_symlink():
            raise ValueError(f"输入目录包含符号链接 {rel}，请先换成实际文件")
        if path.is_file() and path.suffix in SOURCES:
            if not re.fullmatch(r"[\w./ +@-]+", rel.as_posix()):
                raise ValueError(f"Makefile 不支持此源文件名 {rel}")
            sources.append(rel)
    if not sources:
        raise ValueError("目录中未找到 C/C++ 源文件")
    parse_flags, build_flags = compiler_flags(root, args.includes, args.defines)
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        fallback = Path(tmp) / "svdpi.h"
        fallback.write_text(DPI_PARSE_HEADER, encoding="ascii")
        analysis = analyze(root, sources, parse_flags, fallback)
        staged = Path(tmp) / "converted"
        generate(root, staged, sources, build_flags, *analysis)
        exports, skipped = analysis[:2]
        staged.rename(output)
    count = sum(map(len, exports.values()))
    print(f"{output}  生成 {count} 个 DPI-C 接口，跳过 {len(skipped)} 个。详见 conversion_report.md")
    return 0 if count else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="输入模型目录，输出为同级 <目录名>_converted")
    parser.add_argument("-I", dest="includes", action="append", type=Path, default=[],
                        help="附加头文件目录，可重复")
    parser.add_argument("-D", dest="defines", action="append", default=[],
                        help="预处理宏 NAME 或 NAME=VALUE，可重复")
    try:
        return convert(parser.parse_args())
    except (OSError, ValueError, subprocess.CalledProcessError,
            ci.LibclangError, ci.TranslationUnitLoadError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
