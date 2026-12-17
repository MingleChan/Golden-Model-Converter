# Golden Model Converter

把一个目录里的 C/C++ golden model 转成 SystemVerilog 可调用的 DPI-C 接口。输入 `models/foo` 后，会在同级创建 `models/foo_converted`。原目录保持不变。

脚本在每份源文件的副本末尾追加 DPI-C 函数定义，将转换后的函数声明集中写入 `golden_dpi.h`，并生成配套的 SV package。算法本体、原有头文件、宏、内部调用和 C++ 重载都沿用原来的类型。比如 `bool` 改成 `svBit` 后，直接修改函数体可能改变赋值和算术行为。通过入口函数转换，算法内部仍按 `bool` 运算。

## 第一步，在 Windows 上转换

**Windows 只需要 Python 3.9 或更高版本和 `convert.py`。** 默认使用 Python 标准库，无需 pip 安装、Visual Studio Build Tools、Clang、仿真器或 C/C++ 系统头文件。打开 PowerShell，在脚本目录运行以下命令。

```powershell
python .\convert.py .\AVP_GC
```

脚本将结果写入同级的 `AVP_GC_converted`，不会编译或执行模型。若项目依赖 `AVP_GC\include` 中的头文件，可改用下面的命令。输入根目录默认在搜索路径中。

```powershell
python .\convert.py .\AVP_GC -I .\AVP_GC\include -DENABLE_FILTER -DTAPS=16
```

先检查 `conversion_report.md` 中的提示、已生成接口和跳过原因，再把**整个输出目录**复制到 Linux。若目标目录已存在，请先移走旧目录，脚本会拒绝覆盖。

## 第二步，在 Linux 上编译

Linux 端需要 GNU Make、相应的 C/C++ 编译器、模型依赖和仿真器提供的真实 `svdpi.h`。无需重新运行 Python 脚本。

```bash
cd AVP_GC_converted
make -j4 SVDPI_INC=/path/to/simulator/include
```

将 `SVDPI_INC` 设为**直接包含 svdpi.h 的目录**，例如 Verilator 安装树下的 `include/vltstd`。也可以编辑 Makefile 中的 `SVDPI_INC ?=`。构建结果为 `libgolden.so`。需要外部库时可以传入 `LDLIBS=-lm` 等选项。`make clean` 只删除编译产物。

`-I` 和 `-D` 可重复使用。相对路径以运行脚本时的当前目录为准。输入树内的搜索路径会写成相对于输出目录的 Linux 路径。请尽量把项目头文件放在输入树内。外部目录不会随输出一起复制，跨机器时要把 Makefile 中的外部路径调整到 Linux 上的实际位置。

## 解析范围

默认模式只提取函数签名，不解析函数体中的表达式。它按 Linux LP64 约定生成接口，在 Windows 上也将 `long` 和 `size_t` 视为 64 位。默认假设普通 `char` 有符号。其他 ABI 请使用目标平台工具链核对。

- 支持常见的多层 `typedef`、`using`、简单对象宏、命名空间、重载、显式指定底层整数类型的枚举、一维数组和标量引用。系统头文件如 `iostream`、`vector`、`svdpi.h` 保留给 Linux 编译器处理。函数体中可以使用这些库。签名中按值传递的 `std::vector` 等容器仍需手写适配。
- 按字面量 `#include` 追踪输入树内的头文件。支持常见的 `#ifdef`、`#ifndef`、`#if 0`、`#if defined(...)`、简单数值开关和命令行宏。预设 Linux、LP64 及与源文件对应的 C++ 标识。复杂条件分支可能被跳过，报告会提示。宏拼接、由宏生成的函数和依赖系统头文件定义的类型可能无法识别。应核对报告是否包含所有预期入口。
- 源文件内容原样复制，再追加接口。请确保跨平台的头文件路径和大小写也能在 Linux 使用。建议源码采用 UTF-8。

### 可选的 Clang 模式

复杂项目可在有完整 C/C++ 开发环境的 Linux 上对**原始模型目录**重新转换。仅指定 `--clang` 时才加载第三方依赖和调用工具链查询。此模式使用本机 Clang 的预处理和类型信息，建议与最终编译平台保持一致。若缺少 `svdpi.h`，此模式会尝试使用临时的常用 DPI 声明。

```bash
python3 -m pip install libclang==18.1.1
python3 convert.py --clang ./AVP_GC -I /path/to/simulator/include
```

### 仓库样例

```bash
python3 convert.py examples/model -I examples/model/inc
make -C examples/model_converted SVDPI_INC=/path/to/simulator/include
```

## 输出文件

| 文件 | 用途 |
| --- | --- |
| 原相对路径下的源文件和头文件 | 保留目录结构。每个入口和对应算法在同一个编译单元，可调用文件内的 `static` 函数。 |
| `golden_dpi.h` | 所有入口的 C 原型，包含 `<svdpi.h>`，C++ 使用 `extern "C"`。 |
| `golden_dpi.sv` | 包名为 `golden_dpi`，包含所有 `import "DPI-C" function` 声明。 |
| `conversion_report.md` | 逐函数给出定义位置、入口所在文件、原始签名、DPI-C 签名和 SV 导入声明，以及跳过原因。 |
| `Makefile` | `all` 以 `-fPIC` 编译所有源文件并链接为 `libgolden.so`，`clean` 清理。C 默认 GNU11，C++ 默认 GNU++17。 |

脚本递归处理 `.c`、`.cc`、`.cpp`、`.cxx`、`.C`。输入根目录的 Makefile、makefile 和 GNUmakefile 在输出中统一被生成的 Makefile 取代。复制时忽略 `.git`、`__pycache__`、`*.so`、`*.o`。输入目录请勿包含符号链接或占用上述生成文件名及 `.dpi_build`。源文件相对路径支持字母、数字、下划线、空格、点、加号、减号和 @。

解析失败时不发布半成品。至少生成一个入口时退出码为 0，即使部分函数跳过也会在报告中列明。没有可转换的函数时保留报告并返回 2。输入错误或解析失败也返回 2。

## 从 SystemVerilog 调用

先编译 `golden_dpi.sv`，再编译使用它的模块，在仿真阶段加载生成的 `libgolden.so`。商业仿真器的动态库加载参数以各自的文档为准。以下代码调用仓库样例的 `scale` 和 `sum`。

```systemverilog
module demo;
  import golden_dpi::*;
  int values[0:2];
  shortint unsigned samples[0:2];
  initial begin
    values = '{1, 3, -1};
    samples = '{16'd10, 16'd12, 16'd5};
    dpi_scale(values, 3);
    if (values[1] != 6) $fatal;
    if (dpi_sum(samples, null) != 16'd27) $fatal;
    $finish;
  end
endmodule
```

样例中的 `sample` 经两层 `typedef` 和宏最终解析到 `uint16_t`。头文件把首个参数声明为 `const sample a[3]`，函数定义使用等价的指针写法。工具保留声明中的数组信息，第二个普通指针按 `chandle` 处理。

```c
// 原始定义的签名
sample sum(const sample *a, sample *other)
// 生成的 C 声明
unsigned short dpi_sum(const svOpenArrayHandle arg0, void * arg1);
```

```systemverilog
import "DPI-C" function shortint unsigned dpi_sum(
    input shortint unsigned arg0[], input chandle arg1);
```

入口名以 `dpi_` 开头，命名空间分隔符变为下划线。同名函数、重载和已有函数名冲突时依次追加 `_2`、`_3` 等。SV 端参数统一按位置命名为 `arg0`、`arg1` 等，避免与 SV 关键字冲突。改动模型后请以最新生成的 package 和报告为准。

## 类型对应关系

按 IEEE 1800 的 DPI-C 标量约定和附录 I 的 [svdpi.h](https://github.com/verilator/verilator/blob/master/include/vltstd/svdpi.h) 生成。DPI 中的整数和浮点数使用 C 原生类型。`svBitVecVal` 和 `svLogicVecVal` 描述 packed 向量，不能直接代替标量整数。

| 解析后的 C/C++ 类型 | DPI-C 接口 | SV 类型 |
| --- | --- | --- |
| `void` 返回值 | `void` | `void` |
| `bool`、`_Bool` | `svBit` | `bit` |
| 有符号 8 / 16 / 32 / 64 位整数 | `char` / `short` / `int` / `long long` | `byte` / `shortint` / `int` / `longint` |
| 无符号 8 / 16 / 32 / 64 位整数 | 对应 C 类型前加 `unsigned` | 对应 SV 类型后加 `unsigned` |
| `enum`、`enum class` | 底层整数类型对应的 DPI-C 类型 | 同宽、同符号整数 |
| `float` / `double` | `float` / `double` | `shortreal` / `real` |
| 单层对象指针、`void *`，含返回值 | `void *` | `chandle` |
| 一维显式数组参数 | `const svOpenArrayHandle` | `input T argN[]` 或 `inout T argN[]` |
| C++ 标量 `const T&` / `T&` | 对应标量 / 指向该标量的指针 | `input T` / `inout T` |

- 解析、编译和仿真需使用一致的 ABI。部分 Verilator 版本将 `shortreal` 提升为 `real`，会改变 DPI 原型。遇到 SHORTREAL 警告时应改用支持该类型的模拟器，或把模型对外接口改成 `double` 后再转换。
- 普通指针（包括 `char *` 和 `const char *`）均按不透明句柄传递，不推断字符串或数组。SV 可以保存、传回句柄，无法直接解引用。只能传入类型匹配、生命周期有效的 C/C++ 地址，是否允许 `null` 由原函数决定。句柄的所有权和释放方式仍由模型管理。
- 参数在同一编译单元的声明或定义中明确为一维数组时，按数组处理。支持整数、布尔和浮点元素。只读元素用 `input`，其余用 `inout`。请传入从 0 开始升序索引、连续存储的同类型 unpacked 数组。入口通过 `svGetArrayPtr` 直接访问数据，函数不能在返回后继续持有该地址。
- 入口检查数组维数、已知的最小长度、存储字节数和直接访问能力。空数组、不满足长度或无连续 C 布局时向 stderr 输出诊断，跳过调用，非 void 返回零或空句柄。对于 `T a[]`、变长数组或独立长度参数，调用者仍需保证算法实际访问不越界。
- 脚本以自由函数定义为转换对象。头文件里重复出现的同一份定义只导出一次。仅声明的外部函数、未包含的头文件和类内定义的成员函数不单独导出。所有源文件应能一起链接，测试程序和互斥实现应先移出输入树。
- 按值传递的结构体、类、函数指针、多级指针、多维数组、可变参数、函数模板等会记入跳过列表。建议先写一个参数明确的普通函数适配复杂接口。C++ 异常须在模型侧捕获。转换报告表示入口已生成，实际兼容性仍需通过编译与仿真验证。

## 验证

在 Windows 上可运行 `python -m unittest discover -s tests -v`。纯 Python 转换测试在隔离环境中运行，禁用第三方包并清空工具搜索路径。Linux 环境中有 Make 时，基础测试还会编译共享库并通过 Python `ctypes` 调用。另设两个环境变量后，同一命令还会编译 `examples/bench.sv` 并用 Verilator 验证数组读写、句柄、布尔值、引用和重载。Verilator 的构建目录不能包含空格。

```bash
python3 -m unittest discover -s tests -v

export VERILATOR=/path/to/bin/verilator
export SVDPI_INC=/path/to/verilator/include/vltstd
python3 -m unittest discover -s tests -v
```
