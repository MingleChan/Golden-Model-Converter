# Golden Model Converter

把一个目录里的 C/C++ golden model 转成 SystemVerilog 可调用的 DPI-C 接口。输入 `models/foo` 后，会在同级创建 `models/foo_converted`。原目录保持不变。

脚本在每份源文件的副本末尾追加 DPI-C 函数定义，将转换后的函数声明集中写入 `golden_dpi.h`，并生成配套的 SV package。算法本体、原有头文件、宏、内部调用和 C++ 重载都沿用原来的类型。比如 `bool` 改成 `svBit` 后，直接修改函数体可能改变赋值和算术行为。通过入口函数转换，算法内部仍按 `bool` 运算。

## Windows 只生成文件

在 PowerShell 中执行以下命令。转换阶段不调用 Make、不构建动态库，也不运行模型。

```powershell
python -m pip install -r requirements.txt
python .\convert.py .\AVP_GC
```

输出在同级的 `AVP_GC_converted`。只保留源文件、实际引用的项目头文件和其他 include 依赖、生成的 DPI 接口、报告和 Makefile。不会复制未引用的文件或仿真日志。

脚本优先读取真实的 `svdpi.h`。缺失时会临时提供常见 DPI 类型及部分数组函数声明，仅用于解析，报告中会标明。若使用其他 DPI API，请运行 `python .\convert.py .\AVP_GC -I "D:\simulator\include"` 指定真实头文件目录。若缺少 C/C++ 标准头文件，请安装 Visual Studio Build Tools 的 C++ 工作负载和 Windows SDK，必要时从 Developer PowerShell 运行。

输出 Makefile 供后续 Linux 构建使用，`-fPIC` 仅出现在编译命令中。若将输出移至 Linux，请调整外部绝对路径，并核对平台相关类型及条件宏，尤其是 Windows 的 `long` 通常为 32 位，64 位 Linux 通常为 64 位。

## Linux 转换和可选构建

推荐 Linux、Python 3.9+、GNU Make、GCC/G++ 或 Clang/Clang++。解析需要 C/C++ 标准库开发头文件。唯一的 Python 依赖是 `libclang`，用来执行预处理、分析声明和追溯多层别名。建议在虚拟环境中安装，避免与单独的 `clang` Python 包冲突。

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt

# 简单项目只需输入一个目录
python3 convert.py /path/to/golden

# 仓库样例需要补充 inc 搜索路径
python3 convert.py examples/model -I examples/model/inc
export SVDPI_INC=/path/to/simulator/include
make -C examples/model_converted all
```

将 `SVDPI_INC` 设为**直接包含 svdpi.h 的目录**。例如 Verilator 安装树下的 `include/vltstd`。也可以编辑输出 Makefile 中的 `SVDPI_INC ?=`，或运行 `make SVDPI_INC=/path/to/include`。只做转换通常无需安装仿真器。如需用真实的仿真器头文件解析原始源码，转换时可传 `-I "$SVDPI_INC"`。

`-I` 和 `-D` 可重复使用，按运行脚本时的当前目录解析相对路径。输入根目录自动加入搜索路径。输入树内部的搜索路径会重定位至输出树，外部路径保持绝对路径。示例命令如下。

```bash
python3 convert.py ./golden -I ./golden/include -I ../shared -DENABLE_FILTER -DTAPS=16
make -C ./golden_converted -j4 SVDPI_INC="$SVDPI_INC" LDLIBS=-lm
make -C ./golden_converted clean
```

`clean` 只删除编译产物。再次转换前先移走已有的输出目录，脚本不会覆盖之前的结果。

## 输出文件

| 文件 | 用途 |
| --- | --- |
| 原相对路径下的源文件和头文件 | 保留目录结构。每个入口和对应算法在同一个编译单元，可调用文件内的 `static` 函数。 |
| `golden_dpi.h` | 所有入口的 C 原型，包含 `<svdpi.h>`，C++ 使用 `extern "C"`。 |
| `golden_dpi.sv` | 包名为 `golden_dpi`，包含所有 `import "DPI-C" function` 声明。 |
| `conversion_report.md` | 逐函数给出定义位置、入口所在文件、原始签名、DPI-C 签名和 SV 导入声明，以及跳过原因。宏生成整个定义时，原签名可能使用 Clang 还原的拼写。 |
| `Makefile` | `all` 以 `-fPIC` 编译所有源文件并链接为 `libgolden.so`，`clean` 清理。C 默认 GNU11，C++ 默认 GNU++17。 |

脚本递归处理 `.c`、`.cc`、`.cpp`、`.cxx`、`.C`。输入根目录的 Makefile、makefile 和 GNUmakefile 在输出中统一被生成的 Makefile 取代。复制时忽略 `.git`、`__pycache__`、`*.so`、`*.o`。输入目录请勿包含符号链接或占用上述生成文件名及 `.dpi_build`。源文件相对路径支持字母、数字、下划线、空格、点、加号、减号和 @。

若 Clang 报错，先根据诊断补齐头文件和宏。解析失败时不发布半成品。至少生成一个入口时退出码为 0，即使部分函数跳过也会在报告中列明。没有可转换的函数时保留报告并返回 2。输入错误或解析失败也返回 2。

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

- `long`、`size_t`、`stdint.h` 类型和 `using` 别名按本机 Clang 解析出的宽度和符号处理。解析、编译和仿真需使用一致的 ABI。部分 Verilator 版本将 `shortreal` 提升为 `real`，会改变 DPI 原型。遇到 SHORTREAL 警告时应改用支持该类型的模拟器，或把模型对外接口改成 `double` 后再转换。
- 普通指针（包括 `char *` 和 `const char *`）均按不透明句柄传递，不推断字符串或数组。SV 可以保存、传回句柄，无法直接解引用。只能传入类型匹配、生命周期有效的 C/C++ 地址，是否允许 `null` 由原函数决定。句柄的所有权和释放方式仍由模型管理。
- 参数在同一编译单元的声明或定义中明确为一维数组时，按数组处理。支持整数、布尔和浮点元素。只读元素用 `input`，其余用 `inout`。请传入从 0 开始升序索引、连续存储的同类型 unpacked 数组。入口通过 `svGetArrayPtr` 直接访问数据，函数不能在返回后继续持有该地址。
- 入口检查数组维数、已知的最小长度、存储字节数和直接访问能力。空数组、不满足长度或无连续 C 布局时向 stderr 输出诊断，跳过调用，非 void 返回零或空句柄。对于 `T a[]`、变长数组或独立长度参数，调用者仍需保证算法实际访问不越界。
- 仅分析输入源文件及其实际包含的项目头文件中生效的自由函数定义。头文件里重复出现的同一份定义只导出一次。仅声明的外部函数、未包含的头文件、类成员和未启用的条件编译分支不单独导出。所有源文件应能一起链接，测试程序和互斥实现应先移出输入树。
- 按值传递的结构体、类、函数指针、多级指针、多维数组、可变参数、函数模板等会记入跳过列表。建议先写一个参数明确的普通函数适配复杂接口。C++ 异常须在模型侧捕获。转换报告表示入口已生成，实际兼容性仍需通过编译与仿真验证。

## 验证

下面的基础测试会实际编译共享库并通过 Python `ctypes` 调用。另设两个环境变量后，同一命令还会编译 `examples/bench.sv` 并用 Verilator 验证数组读写、句柄、布尔值、引用和重载。Verilator 的构建目录不能包含空格。

```bash
python3 -m unittest discover -s tests -v

export VERILATOR=/path/to/bin/verilator
export SVDPI_INC=/path/to/verilator/include/vltstd
python3 -m unittest discover -s tests -v
```
