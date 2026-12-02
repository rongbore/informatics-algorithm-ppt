# cpp-lesson-pdf

中文 C++ 信息学课堂讲义 PDF 模板包（基于上传的《拓扑排序课堂讲义.pdf》样式分析）。

**默认代码标准：ISO C++14。** 新生成代码按 C++14 编写，编译命令使用 `g++ -std=c++14`。

## 文件说明
- `SKILL.md`：AI Skill 使用说明
- `references/PROMPT.md`：内容与视觉生成提示词
- `templates/main.tex`：可编辑 XeLaTeX 示例讲义
- `templates/lesson-style.sty`：排版与代码样式
- `templates/diagram-styles.tex`：算法图解样式
- `scripts/build.sh`：Linux/macOS 编译
- `scripts/build.ps1`：Windows PowerShell 编译
- `examples/sample.pdf`：已编译的示例 PDF

## 编译
安装支持 XeLaTeX、ctex、xeCJK、TikZ、listings、tcolorbox 的 TeX Live 或 MiKTeX。

Linux/macOS：`bash scripts/build.sh`

Windows PowerShell：`powershell -ExecutionPolicy Bypass -File scripts/build.ps1`

生成 PDF：`output/main.pdf`。

## 字体兼容
原文件内嵌 FandolSong 字体。本模板通过 TeX Live 的 Fandol 字体路径加载，当前 Linux 环境可用。Windows 如果 TeX Live 安装目录不同，修改 `templates/lesson-style.sty` 中的 `Path=`；或者将其改为系统可用的中文宋体。请勿把原 PDF 内嵌字体直接抽取并传播。

## 复刻范围
该模板复刻主要字体、字号层级、颜色、章节逻辑、代码框和图形语言。示例 PDF 是新内容的排版演示，并非原 15 页逐页重制，也未完成像素级一致性认证。


## v1.3 深度推导与可视化更新

重点增强解题步骤分析、循环变量解释、状态演变可视化、数据推演表、常见错误反例及完整题解代码映射。

- `references/DEEP-REASONING-STEPS.md`：八步解题分析规范
- `references/VISUAL-DERIVATION-STANDARD.md`：各类算法的图、表、状态更新规范
- `examples/derivations/tree_knapsack_merge.json`：树形背包示例数据（非正式测试样例）
- `examples/derivations/tree_knapsack_visual.tex`：LaTeX/TikZ 状态图与转移表
- `scripts/trace_dp_merge.py`：程序复算候选转移与错误枚举方向反例

执行 `python scripts/trace_dp_merge.py --markdown output/merge-trace.md` 生成经过程序复算的逐步推导记录。

网页版 Codex 项目级 Skill 的规范源在 `.agents/skills/cpp-lesson-pdf/`，两种目录均保留相同的本次新增参考文档与脚本。本地 D 盘不会自动随着 GitHub 合并更新。


## v1.3.1 拓扑排序推导

提供 `scripts/trace_toposort.py`，同一份 JSON 输入可生成 Markdown 状态轨迹和 LaTeX 跨页长表；数据包括有向边、队列、入度更新、输出序列及有环检测，避免生成不真实的推导演示。

```bash
python3 scripts/trace_toposort.py --markdown output/toposort-trace.md --latex output/toposort-tables.tex
```

示意数据及图解见 `examples/derivations/toposort_cases.json`、`toposort_visual.tex`，规则详见 `references/TOPOSORT-TRACE-WORKFLOW.md`。项目级完整版维护在 `.agents/skills/cpp-lesson-pdf/`。


## v1.3.2：去除代码行号与排版说明

- C++ 代码块统一不显示行号，listings 使用 `numbers=none`，取消编号 gutter。
- 最终学生讲义不出现“排版说明”板块或其他制作过程元说明；代码标题后直接显示完整代码。
- 保留编辑器语法高亮、中文核心注释、白底浅边框与完整 C++ 源码。
- 网页版 Codex 项目级完整版同步维护于 `.agents/skills/cpp-lesson-pdf/`。
