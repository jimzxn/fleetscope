# FleetScope 1.4.0 · EVE 多角色战斗监控与复盘

FleetScope 在 Windows x64 上读取本机英文 EVE Online Gamelogs。你可以用中文界面同时看多个角色的输出、承伤、遥修和电容变化，也可以离线复盘一场交火。

[GitHub Releases](https://github.com/jimzxn/fleetscope/releases) · [1.4.0 更新说明](docs/releases/v1.4.0.md) · [监控上手](docs/上手指南.md) · [战斗复盘](docs/战斗复盘.md) · [Rufa 同步](docs/Rufa同步.md)

## 第一次运行

1. 从 Releases 的 **Assets** 下载 `FleetScope-1.4.0-Windows-x64.zip` 和 `SHA256SUMS-1.4.0.txt`。[核对校验值](docs/模块明细与被毁电-1.4.0.md#发布包核对)后完整解压，保留 `_internal` 文件夹。源码压缩包不含 EXE。
2. 打开 `FleetScopeReplay.exe` 进入离线演示。选择 **Vesper / 白隼** 的 04:52:00 交火，点 **被毁电 → 来袭模块**，双击中和器查看两艘来袭舰船。也可以按 Ctrl+O 导入自己的日志。
3. 要实时监控时，先关闭复盘窗口再打开 `FleetScope.exe`。两个入口共用设置。按 Ctrl+, 检查日志目录，按 Ctrl+M 切换紧凑模式，按 Ctrl+T 置顶。

## 1.4.0 复盘功能

**双击模块**　在 **毁电明细** 双击中和器，查看每个目标的角色、舰型、次数、实际 GJ、均值 GJ/s、基准 GJ 和估算效率。在 **被毁电** 卡点 **来袭模块**，双击看谁毁了自己的电。切换到按目标或按来源后，双击对象可反查模块。

**电容战**　对照毁电、被毁电和外部净电容。对外与来袭分别计量，净电容只在接收端扣一次。效率按实际量除以估算基准量计算。同一角色、会话、效果和模块取截至选区末的单次实测峰值，乘以含零量的次数。来袭还按来源和舰型分别取峰值。

**其他模块**　收修、给修、双向传电和吸电也能查看各对象的实际量与效率。区间明细中的 **电子战模块** 可双击查看对象、舰型、次数和占比。

**双击伤害分类**　在输出卡或承伤卡点 **伤害分类**，再双击表格中的炮台、无人机等类别。输出显示打到了谁，承伤显示谁打了自己。新窗口按角色和舰型列出实伤、均值 DPS、命中、未命中和分类占比。合看多个角色时可在窗口内切换角色。双击分类曲线可回到主图定位。

**同步配装**　选中角色，点 Rufa 或按 Ctrl+Shift+R。从 EFT、Rufa 原生 JSON 或导出的 Stats 预览差异，勾选要同步的字段。关联文件可重复读取。试算复用单独安装的 Rufa 中文版，直接读取已导出的统计无需安装 Rufa。

**播放选区**　离线入口全程不启动监听。将一份或多份英文 Gamelogs 拖入窗口，点击“承伤 + 收修”，在曲线上框选再按 P 播放选区。双击任意秒进入逐秒回放，Ctrl+B 返回。Ctrl+, 可分别设置展开与紧凑两种模式的不透明度。

**三角色回放**　从源码目录将[三份脱敏样本](docs/验证数据/三开回放-1.4.0)一起拖入离线窗口，按[验证记录](docs/模块明细与被毁电-1.4.0.md)核对收发两端的数值。样本与本机快捷方式均不随 Windows 程序包分发。

![双击中和器查看两艘目标船的毁电量和效率](docs/验证数据/1.4.0-毁电目标.png)

![被毁电的两个来源、舰型和各自效率](docs/验证数据/1.4.0-被毁电来源.png)

![电容战三条曲线](docs/验证数据/1.4.0-电容战.png)

**历史验证**　[1.3.0 承伤分类与毁电效率](docs/承伤分类与毁电效率-1.3.0.md) · [1.2.0 输出与毁电](docs/输出与毁电-1.2.0.md) · [1.1.0 三开回归](docs/三开回归-1.1.0.md) · [三开实测](docs/三开实测-20261219.md) · [初版验证](docs/验证记录.md)

![三开实测回放](docs/验证数据/20261219-三开回归-1.1.0-承伤收修.png)

![Rufa 配装同步](docs/验证数据/1.1.0-Rufa同步.png)

## 项目结构

- fleetscope/events.py 负责从英文日志的文字、颜色和富文本角色结构提取事件。
- fleetscope/reader.py 与 tasks.py 负责只读轮询、会话轮换、文件偏移和后台任务。
- fleetscope/engine.py 与 details.py 负责单角色滚动窗口、角色详情和互修验算。
- fleetscope/alignment.py 负责本机角色的事件对齐。efficiency.py、repairs.py 与 neutralizers.py 负责双向模块的基准和效率。
- fleetscope/modules.py 负责区间与逐秒面板中按模块、角色和舰型的双向查询。
- fleetscope/replay.py 负责历史目录、跨角色时间轴和脱敏示例。
- fleetscope/battles.py 与 trends.py 负责跳门分场、伤害空档、区间统计和 CSV。
- fleetscope/damage.py 负责输出和承伤分类、角色与舰型明细，以及匿名导出的类别字段。
- fleetscope/review.py、review_parts.py 与 trend_chart.py 负责趋势图、曲线叠加、选区和播放。
- fleetscope/profiles.py 与 fitting.py 负责本机设置、配装校验与导入导出。
- fleetscope/window.py、board.py、inspector.py、dialogs.py 与 chrome.py 实现 Qt 桌面界面。
- fleetscope/rufa_client.py、rufa.py、rufa_dialog.py 负责只读本机试算、字段预览与按角色同步。
- tools/ 包含历史验算、模拟写入压测、制作图标和发布工具。tests/ 使用合成记录，安装本机 Rufa 时还会验证随附示例。

## 本地开发

使用 Windows x64、Python 3.12 和 PowerShell。发布包已含运行依赖。若要自行编译，可用下列命令建立独立环境。

~~~powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
& .\.venv\Scripts\python.exe -m fleetscope --review-only
& .\.venv\Scripts\python.exe -m pytest -q tests
& .\.venv\Scripts\ruff.exe check fleetscope tests tools launch.py launch_replay.py
~~~

直接运行源码时，支持 --logs 指定目录、--config-dir 指定独立设置目录、--demo 进入逐秒演示、--replay 跟多个 txt 路径进入回放。--review-only 可和 --replay 组合进入离线复盘图。--review-self-test 仅使用合成数据，不启动监听，附加 --config-dir 可保存自检结果与示例截图。

~~~powershell
& .\.venv\Scripts\python.exe -m fleetscope --review-only --review-self-test --config-dir .build\qa\replay
& .\.venv\Scripts\python.exe -m fleetscope --rufa-self-test --config-dir .build\qa\rufa
& .\.venv\Scripts\python.exe -m tools.audit_replay --through 20261219
~~~

以下是本机特定数据集的验算和模拟监听压测入口。field_regression 使用 2026-12-19 17:13:23 至 17:16:23 UTC 的三个会话，按 100、200 和 1,200 毫秒的模拟差值写入临时目录。默认只输出匿名统计，加 --local-replay 会另外生成脱敏的本机回放文件。

~~~powershell
& .\.venv\Scripts\python.exe -m tools.audit --expect-baseline
& .\.venv\Scripts\python.exe -m tools.field_regression --screenshots --local-replay
& .\.venv\Scripts\python.exe -m tools.benchmark --native --ewar --count 425 --interval 0.147 --result .build\qa\field-full.json
& .\.venv\Scripts\python.exe -m tools.benchmark --native --compact --count 250 --interval 0.147 --result .build\qa\field-compact.json
~~~

audit 默认只读系统文档中的 EVE\logs\Gamelogs。--expect-baseline 用于本机截至 2026-12-17 的特定历史集合。其他机器可省略此参数，并用 --logs 指定自己的目录。压测只写临时目录，不接触游戏日志。

## 重新打包

在干净的输出目录构建。PyInstaller 会在同名目标已存在时要求确认，请先留好原有版本。

~~~powershell
& .\.venv\Scripts\python.exe -m tools.icon
& .\.venv\Scripts\python.exe -m PyInstaller --distpath dist --workpath .build\pyi FleetScope.spec
& .\.venv\Scripts\python.exe -m tools.release
~~~

发布包包含两个 EXE、随附运行库、说明、许可、三套普通配装和四份 Rufa 示例。游戏日志、个人设置、脱敏回放、Rufa 可执行文件、eve.db 和本机验证报告均留在包外。
