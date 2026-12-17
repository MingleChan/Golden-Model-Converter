"""Run with python3 -m unittest discover -s tests -v."""

import ctypes
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ConversionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.model = self.work / "golden model"
        self.model.mkdir()
        self.out = self.work / "golden model_converted"

    def convert(self, *flags, status=0):
        result = subprocess.run([sys.executable, ROOT / "convert.py", self.model, *flags],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, status, result.stderr + result.stdout)
        return result

    def make(self, *args):
        subprocess.run(["make", "-j2", *args], cwd=self.out, check=True)

    def example(self):
        shutil.copytree(ROOT / "examples/model", self.model, dirs_exist_ok=True)
        self.convert("-I", self.model / "inc")

    def test_mixed(self):
        self.example()
        imports = (self.out / "golden_dpi.sv").read_text(encoding="utf-8")
        self.assertIn("dpi_sum(input shortint unsigned arg0[], input chandle arg1)", imports)
        self.assertIn("dpi_scale(inout int arg0[], input int arg1)", imports)
        self.assertIn("dpi_math_bump(inout int arg0, inout bit arg1)", imports)
        self.assertIn("function chandle dpi_math_get_handle()", imports)
        self.assertIn("function int dpi_math_add_2", imports)
        report = (self.out / "conversion_report.md").read_text(encoding="utf-8")
        self.assertIn("sample sum(const sample *a, sample *other)", report)
        self.assertIn("unsigned short dpi_sum(const svOpenArrayHandle", report)
        self.assertIn("bool positive(int i)", report)
        self.assertEqual(report.count("原始签名"), 9)
        self.assertEqual((self.model / "inc/defs.h").read_bytes(),
                         (self.out / "inc/defs.h").read_bytes())
        self.assertNotIn("dpi_sum", (self.model / "impl/alg.c").read_text(encoding="utf-8"))
        self.assertIn("已存在", self.convert(status=2).stderr)

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("make"), "Linux build")
    def test_library(self):
        (self.model / "types.h").write_text("""
#pragma once
#include <stdint.h>
typedef uint64_t Wide;
static inline int helper(int a) { return a + OFFSET; }
""")
        (self.model / "one file.c").write_text("""
#include "types.h"
#include <stdbool.h>
Wide shift(Wide a) { return a << 1; }
bool check(int a) { return helper(a) == 42; }
double plus(float x, double y) { return x + y; }
""")
        (self.model / "one file.cpp").write_text("""
#include "types.h"
namespace alg {
enum class Mode : uint16_t { First, Second };
Mode mode(Mode m) { return m; }
void adjust(int &a) { a = helper(a); }
}
""")
        self.convert("-DOFFSET=2")
        header = (self.out / "golden_dpi.h").read_text(encoding="utf-8")
        self.assertEqual(header.count("dpi_helper("), 1)
        self.assertIn("unsigned short dpi_alg_mode", header)
        self.assertIn("double dpi_plus(float arg0, double arg1)", header)
        # Only the scalar svBit typedef is required in this simulator-free test.
        (self.work / "svdpi.h").write_text("typedef unsigned char svBit;\n")
        self.make("all", f"SVDPI_INC={self.work}")
        so = self.out / "libgolden.so"
        lib = ctypes.CDLL(str(so))
        lib.dpi_shift.argtypes = [ctypes.c_uint64]
        lib.dpi_shift.restype = ctypes.c_uint64
        self.assertEqual(lib.dpi_shift(1 << 62), 1 << 63)
        lib.dpi_check.restype = ctypes.c_ubyte
        self.assertTrue(lib.dpi_check(40))
        lib.dpi_alg_mode.restype = ctypes.c_ushort
        self.assertEqual(lib.dpi_alg_mode(1), 1)
        x = ctypes.c_int(20)
        lib.dpi_alg_adjust(ctypes.byref(x))
        self.assertEqual(x.value, 22)
        self.make("clean")
        self.assertFalse(so.exists())
        self.assertFalse((self.out / ".dpi_build").exists())

    def test_unsupported(self):
        (self.model / "bad.cpp").write_text("""
struct X { int a; int read(); };
int X::read() { return a; }
int by_value(X x) { return x.a; }
void var(int x, ...) {}
void callback(int (*cb)(int)) {}
void matrix(int a[][2]) {}
template<typename T> T twice(T a) { return a + a; }
""")
        self.convert(status=2)
        report = (self.out / "conversion_report.md").read_text(encoding="utf-8")
        for name in ("by_value", "var", "callback", "matrix", "twice", "X::read"):
            self.assertIn(name, report)
        self.assertNotIn('import "DPI-C"', (self.out / "golden_dpi.sv").read_text(encoding="utf-8"))

    def test_name_collisions(self):
        (self.model / "a.c").write_text("int work(int a) { return a; }\n")
        (self.model / "z.c").write_text("int dpi_work(void) { return 7; }\n")
        self.convert()
        header = (self.out / "golden_dpi.h").read_text(encoding="utf-8")
        self.assertIn("dpi_work_2(int arg0)", header)
        self.assertIn("dpi_dpi_work(void)", header)

    def test_python_only(self):
        # No site packages, compiler binaries, MSVC paths or simulator headers.
        (self.model / "src").mkdir()
        (self.model / "src/AVP.cpp").write_text(r"""
#include "svdpi.h"
#include <iostream>
#include <vector>
#include "types.hpp"
#define HELPER(x) \
    int hidden(int v) { return (x); }
using namespace std;
#ifdef _WIN32
int windows_only() { return 0; }
#else
Word avp(Word a, svBit b) {
    vector<int> xs = {1, 2};
    cout << "}" << xs.size() << endl;
    return a + b;
}
#endif
long wide(size_t n) { return n; }
void use(Word *data) {}
void inc(Buf data) { ++data[0]; }
""")
        (self.model / "src/types.hpp").write_text("""
#ifndef TYPES_HPP
#define TYPES_HPP
#include <stdint.h>
/*
#define BASE int
#include "unused.h"
*/
#define BASE uint16_t
typedef BASE Element;
using Word = Element;
#define COUNT 4
typedef Word Buf[COUNT];
#endif
""")
        (self.model / "debug.log").touch()
        env = dict(os.environ, PATH="", INCLUDE="", SVDPI_INC="")
        subprocess.run([sys.executable, "-I", "-S", ROOT / "convert.py", self.model],
                       check=True, env=env)
        self.assertEqual({p.relative_to(self.out).as_posix()
                          for p in self.out.rglob("*") if p.is_file()},
                         {"src/AVP.cpp", "src/types.hpp", "Makefile", "golden_dpi.h",
                          "golden_dpi.sv", "conversion_report.md"})
        imports = (self.out / "golden_dpi.sv").read_text(encoding="utf-8")
        self.assertIn("shortint unsigned dpi_avp(input shortint unsigned arg0, input bit arg1)", imports)
        self.assertIn("longint dpi_wide(input longint unsigned arg0)", imports)
        self.assertIn("dpi_inc(inout shortint unsigned arg0[])", imports)
        self.assertIn("dpi_use(input chandle arg0)", imports)
        self.assertNotIn("windows_only", imports)
        self.assertNotIn("hidden", imports)
        self.assertIn("svSize(arg0, 1) < 4", (self.out / "src/AVP.cpp").read_text(encoding="utf-8"))
        self.assertNotIn(str(self.model), (self.out / "Makefile").read_text(encoding="utf-8"))
        self.assertNotIn(b"\r", (self.out / "Makefile").read_bytes())
        if os.environ.get("SVDPI_INC") and sys.platform.startswith("linux"):
            self.make("all")

    @unittest.skipUnless(importlib.util.find_spec("clang"), "optional libclang")
    def test_optional_clang(self):
        import convert
        source = Path("AVP.cpp")
        (self.model / source).write_text(
            '#include "svdpi.h"\nint avp(svBit b) { return b; }\n')
        fallback = self.work / "svdpi.h"
        fallback.write_text(convert.DPI_PARSE_HEADER)
        exports, skipped, files, used, notices = convert.analyze(
            self.model, [source], ["--target=x86_64-pc-windows-msvc", "-nostdinc"], fallback)
        self.assertTrue(used)
        self.assertEqual(len(exports[source]), 1)
        self.assertEqual(files, {source})
        self.convert("--clang")
        self.assertIn("dpi_avp", (self.out / "golden_dpi.h").read_text(encoding="utf-8"))

    def test_invalid_input(self):
        self.convert(status=2)
        (self.model / "incomplete.c").write_text('#include "missing.h"\n')
        self.assertIn("missing.h", self.convert(status=2).stderr)
        self.assertFalse(self.out.exists())

    @unittest.skipUnless(os.environ.get("VERILATOR") and os.environ.get("SVDPI_INC"),
                         "Set VERILATOR and SVDPI_INC for end-to-end simulation")
    def test_simulation(self):
        self.example()
        self.make("all")
        # Verilator rejects spaces in its build directory. Stage the two inputs.
        for name in ("libgolden.so", "golden_dpi.sv"):
            shutil.copyfile(self.out / name, self.work / name)
        subprocess.run([os.environ["VERILATOR"], "--binary", "--top-module", "bench",
                        "-j", "2", "golden_dpi.sv", ROOT / "examples/bench.sv",
                        "-LDFLAGS", "../libgolden.so -Wl,--export-dynamic"],
                       cwd=self.work, check=True)
        subprocess.run(["./Vbench"], cwd=self.work / "obj_dir", check=True)


if __name__ == "__main__":
    unittest.main()
