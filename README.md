# FleetScope 2.1.1 · EVE 多角色战斗监控与复盘

FleetScope 读取本机 EVE Online 战斗日志，可以同时监控多个角色，和队友共享战斗数据，战后沿同一条时间轴复盘整支队伍。

**[下载 FleetScope 2.1.1 · Windows x64（36.4 MiB）](https://github.com/jimzxn/fleetscope/releases/download/v2.1.1/FleetScope-2.1.1-Windows-x64.zip)** · [更新说明](https://github.com/jimzxn/fleetscope/releases/tag/v2.1.1) · [SHA-256 校验值](https://github.com/jimzxn/fleetscope/releases/download/v2.1.1/SHA256SUMS-2.1.1.txt) · [四人演示录像](https://github.com/jimzxn/fleetscope/releases/download/v2.1.1/FleetScope-2.1.1-Demo.fsroom)

**2.1.1 支持简体中文客户端。** 游戏里显示中文或英文物品名都可以，不用切换语言。实时监控、历史筛选、单机复盘和房间录像都能同时读取中英文日志。

关闭旧版，完整解压到新目录，保留 `_internal` 文件夹。无需安装 Python。两个程序默认共用设置，请按用途打开其中一个。

| 想做什么 | 操作 |
|---|---|
| 实时看输出、承伤、遥修和电容 | 运行 `FleetScope.exe`，在角色的「日志」页确认战斗行数随游戏更新。 |
| 复盘自己的战斗 | 运行 `FleetScopeReplay.exe`，把一份或多份 Gamelogs 的 `.txt` 文件拖进窗口。 |
| 先试全队复盘 | 下载[四人演示录像](https://github.com/jimzxn/fleetscope/releases/download/v2.1.1/FleetScope-2.1.1-Demo.fsroom)，把 `.fsroom` 文件拖进复盘窗口。无需启动游戏。 |

## 用四人演示试试中英文混合复盘

这段 3 分钟的合成录像里，南风使用全中文，青柠汽水使用中文界面和英文物品名，北辰和纸鸢使用英文客户端。进入 **全队复盘 → 角色对比**，保持 10 秒平滑，在曲线上单击 **12:01:06 UTC**。

这时南风的承伤是 **780.8 DPS**，收修是 **167.0 HP/s**，外部净电容是 **−37.9 GJ/s**。左侧勾选角色，顶部可以自由组合输出、承伤、收修、给修、净电容、毁电和被毁电。每个角色固定一种颜色，所有曲线按游戏 UTC 对齐。

![四人演示在 12:01:06 的承伤、收修和净电容](docs/验证数据/2.1.1-角色对比.png)

双击同一秒查看四人的战斗原文。最后两行可以对照同一笔 **268 GJ** 的传电。青柠汽水的中文日志记录了发出，纸鸢的英文日志记录了收到。选中任意一行，点「定位曲线」就能回到对应时刻。

![四名角色同一秒的 10 条中英文记录](docs/验证数据/2.1.1-中英文原文.png)

拖选时间段后可以查看区间总量和逐笔明细。[自选指标示例](docs/验证数据/2.0.0b8-自选指标.png) · [战斗复盘指南](docs/战斗复盘.md)

## 和队友一起录制

**有队友使用中文客户端时，建议全队升级到 2.1.1。** 旧版能接收统计，但无法从中文原文生成复盘曲线。向旧版发送时会跳过中文缺电提示。已经保存中文战斗原文的录像可以用新版重新打开。

1. 在实时监控中按 **Ctrl+J** 创建房间。给每名队友私发一份一次性邀请，批准加入后可先用模拟数据验证连接。公网穿透使用 iroh 公共测试中继，直连时对端可能看到你的 IP。也可以选 **仅局域网**。
2. 征得队友同意后，至少一人开启 **录制房间**。每个人勾选自己要共享统计的角色，愿意提供逐笔明细的角色再勾 **战斗原文**。两项默认关闭，只有开启后新增的战斗行和缺电提示会作为原文发送。其他成员可以保存，撤回不会删除已有记录。
3. 战后等「待发」和「转发」消失再停录，点 **回放上次录制**。只有统计快照的角色可在房间表格中回看。已有 2.0 Beta 6 至 Beta 8 的原文录像也能直接复盘。

[联机说明与隐私](docs/联机测试.md) · [监控上手](docs/上手指南.md) · [Rufa 同步](docs/Rufa同步.md) · [历史版本](https://github.com/jimzxn/fleetscope/releases)

<details>
<summary>2.0 测试版更新和验证记录</summary>

**Beta 8** 在 **房间回放 → 全队复盘 → 角色对比** 中支持自由勾选输出、承伤、收修、给修、净电容、毁电和被毁电。默认显示全部七项。Ctrl + 点击指标可单看，点 **组合** 可切换到承伤加收修、输出加毁电或电容战。侧栏的当前速率和区间总量跟随勾选。已有 Beta 6、Beta 7 原文录制可以直接使用。

![四名合成角色的七项同轴对比](docs/验证数据/2.0.0b8-七项对比.png)

[只选收修和三项电容指标](docs/验证数据/2.0.0b8-自选指标.png) · [Beta 8 操作与验证记录](docs/releases/v2.0.0b8.md)

**Beta 7** 在 **房间回放 → 全队复盘 → 角色对比** 中，将所有有战斗片段的角色按游戏 UTC 对齐。各角色固定一种颜色，勾选要对比的人，移动鼠标同时查看该秒的输出、承伤和给修。可单独放大一个指标、查看区间总量，双击曲线查当秒原文。可直接使用 Beta 6 已录到原文的 .fsroom 文件。

![四名合成角色的输出、承伤和给修对比](docs/验证数据/2.0.0b7-角色对比.png)

[只对比部分角色的输出](docs/验证数据/2.0.0b7-输出对比.png) · [Beta 7 操作与验证记录](docs/releases/v2.0.0b7.md)

**Beta 6** 支持[按角色共享战斗原文和全队复盘](docs/联机测试.md#战斗原文和全队复盘)。开战前至少一人点 **录制房间**，队友各自勾选角色，再自选 **战斗原文**。默认关闭，只共享开启后新增的战斗行和缺电提示。打完在 **房间回放 → 全队复盘** 看各角色曲线和同时段合计，双击曲线看该秒原文。原文含目标和装备等信息，其他成员可以保存，撤回不会清除已有录制。

![脱敏三角色的全队复盘](docs/验证数据/2.0.0b6-全队复盘.png)

[筛选和定位逐笔原文](docs/验证数据/2.0.0b6-逐笔原文.png) · [Beta 6 验证记录](docs/releases/v2.0.0b6.md)

**Beta 5** 支持[录制和回放整个房间](docs/联机测试.md#录制和回放整个房间)。征得队友同意后，在大厅勾选本次录制或入房后点 **录制房间**。默认关闭，离房自动保存。在任一程序按 **Ctrl+O → 房间回放** 打开 .fsroom。保存内容为昵称和实际收到的共享统计，各成员可独立录制，撤回不会删除已有记录。本版也修复了同名角色旧采样遮挡有效数据、房主退出后仍重连和初始化期间退出慢的问题。

![三开脱敏样本的多人房间回放](docs/验证数据/2.0.0b5-房间回放.png)

[Beta 5 验证记录和异地实测步骤](docs/releases/v2.0.0b5.md)

**Beta 4** 本机和联机窗口可分别点 **收起**。横条默认并排显示各角色的承伤 DPS，点指标名可换成输出、收修、净电等指标。点 **竖表** 可看多列。点 **监视列** 或右键表头选择要看的列，按住列名左右拖动可调整顺序。两个窗口分别保存显示偏好。收起和隐藏列不会停止共享。

![四个模拟角色的联机承伤横条](docs/验证数据/2.0.0b4-联机承伤横条.png)

[同一组角色的承伤竖表](docs/验证数据/2.0.0b4-联机承伤竖表.png) · [选择监视列和收起窗口](docs/上手指南.md#选择监视列和收起窗口)

**Beta 3** 修复了重复启动时提示框一直占用程序目录的问题。监控和离线复盘默认共用配置。再次打开任一入口会唤起已有窗口，最小化的窗口会恢复，第二个进程随即退出。当前模式和日志保持不变。升级前请先关闭旧版窗口和提示框。

**Beta 2** 修复了成员直连正常、角色却因系统钟差显示延迟或离线的问题。改用本机单调时钟判断更新间隔，异步合计各成员的最新结果。3 秒未更新标黄，满 10 秒暂停计入合计。与 Beta 1 使用相同的房间协议。

</details>

## 1.6.1 承伤类型与伤害比例

监听表和复盘承伤卡显示 **电磁、热能、动能、爆炸、混合、未分类** 六类承伤占比。双击监听表小图或单击复盘承伤卡底部的直方图，可以查看大图。**点一根柱**查看该属性来自哪些攻击者，**双击表格行**核对拆分前的整笔伤害。

**斜纹表示估算部分**。已知弹种时按对应物品的伤害比例分配。只有炮名时，参考[常见武器属性比例](https://wiki.eveuniversity.org/Damage_types)，激光炮按电磁 60%、热能 40%，混合炮按动能 60%、热能 40%，熵能分解炮按热能 60%、爆炸 40%。换弹和[目标抗性](https://wiki.eveuniversity.org/Tanking)都会影响实际分布。总 HP 和总 DPS 仍取自日志。详见[监听表](docs/上手指南.md#承伤类型直方图)和[复盘选区](docs/战斗复盘.md#承伤类型直方图)。

## 1.5.0 遥修与毁电轮均

收修、给修、毁电和被毁电按每轮实际量除以到下一轮开始的间隔计算。复盘图显示阶梯线，悬停可核对计算过程。实时和逐秒面板在下一轮到来时显示刚完成的一轮。总量、次数、效率和外部净电沿用原规则。[分轮规则与选区说明](docs/战斗复盘.md#遥修和毁电怎么分轮)

用[三开脱敏样本](docs/验证数据/三开回放-1.4.0)核对时，17:14:07 同秒三笔 416 HP，6 秒后开始下一轮，轮均 208 HP/s。17:13:37 两笔 327 GJ，24 秒后开始下一轮，轮均 27.25 GJ/s。最后一轮 620 GJ 保留在 3,803 GJ 总量里，前五轮共 3,183 GJ、130 秒，均值 24.48 GJ/s。

## 第一次运行

1. 在 [2.1.1 更新说明](docs/releases/v2.1.1.md#校验压缩包)中核对 SHA-256 后，完整解压 Windows x64 压缩包，保留 `_internal` 文件夹。GitHub 自动生成的源码压缩包不含 EXE。
2. 打开 `FleetScopeReplay.exe` 进入离线演示。选择 **Vesper / 白隼** 的 04:52:00 交火，点 **被毁电 → 来袭模块**，双击中和器查看两艘来袭舰船。也可以按 Ctrl+O 导入自己的日志。
3. 要实时监控时，先关闭复盘窗口再打开 `FleetScope.exe`。两个入口共用设置。按 Ctrl+, 检查日志目录，按 Ctrl+M 切换紧凑模式，按 Ctrl+T 置顶。

若要同时开两个窗口，用 `--config-dir` 给第二个窗口指定单独的配置目录。重复启动同一配置时，新进程不会转交日志文件。要导入日志，请直接拖进已有窗口，或按 Ctrl+O。

## 1.4.0 复盘功能

**双击模块**　在 **毁电明细** 双击中和器，查看每个目标的角色、舰型、次数、实际 GJ、均值 GJ/s、基准 GJ 和估算效率。在 **被毁电** 卡点 **来袭模块**，双击看谁毁了自己的电。切换到按目标或按来源后，双击对象可反查模块。

**电容战**　对照毁电、被毁电和外部净电容。对外与来袭分别计量，净电容只在接收端扣一次。效率按实际量除以估算基准量计算。同一角色、会话、效果和模块取截至选区末的单次实测峰值，乘以含零量的次数。来袭还按来源和舰型分别取峰值。

**其他模块**　收修、给修、双向传电和吸电也能查看各对象的实际量与效率。区间明细中的 **电子战模块** 可双击查看对象、舰型、次数和占比。

**双击伤害分类**　在输出卡或承伤卡点 **伤害分类**，再双击表格中的炮台、无人机等类别。输出显示打到了谁，承伤显示谁打了自己。新窗口按角色和舰型列出实伤、均值 DPS、命中、未命中和分类占比。合看多个角色时可在窗口内切换角色。双击分类曲线可回到主图定位。

**同步配装**　选中角色，点 Rufa 或按 Ctrl+Shift+R。从 EFT、Rufa 原生 JSON 或导出的 Stats 预览差异，勾选要同步的字段。关联文件可重复读取。试算复用单独安装的 Rufa 中文版，直接读取已导出的统计无需安装 Rufa。

**播放选区**　离线入口全程不启动监听。将一份或多份 Gamelogs 拖入窗口，点击“承伤 + 收修”，在曲线上框选再按 P 播放选区。双击任意秒进入逐秒回放，Ctrl+B 返回。Ctrl+, 可分别设置展开与紧凑两种模式的不透明度。

**三角色回放**　从源码目录将[三份脱敏样本](docs/验证数据/三开回放-1.4.0)一起拖入离线窗口，按[验证记录](docs/模块明细与被毁电-1.4.0.md)核对收发两端的数值。样本与本机快捷方式均不随 Windows 程序包分发。

![双击中和器查看两艘目标船的毁电量和效率](docs/验证数据/1.4.0-毁电目标.png)

![被毁电的两个来源、舰型和各自效率](docs/验证数据/1.4.0-被毁电来源.png)

![电容战三条曲线](docs/验证数据/1.4.0-电容战.png)

**历史验证**　[1.3.0 承伤分类与毁电效率](docs/承伤分类与毁电效率-1.3.0.md) · [1.2.0 输出与毁电](docs/输出与毁电-1.2.0.md) · [1.1.0 三开回归](docs/三开回归-1.1.0.md) · [三开实测](docs/三开实测-20261219.md) · [初版验证](docs/验证记录.md)

![三开实测回放](docs/验证数据/20261219-三开回归-1.1.0-承伤收修.png)

![Rufa 配装同步](docs/验证数据/1.1.0-Rufa同步.png)

## 项目结构

- fleetscope/events.py 负责从中英文日志的文字、颜色和富文本角色结构提取事件。zh_weapons.py 将中文装备名映射到共用的武器和伤害属性分类规则。
- fleetscope/room.py 与 room_wire.py 负责临时房间、邀请、穿透、消息校验与转发。room_metrics.py 只提取允许共享的指标，room_dialog.py 负责房间窗口。
- fleetscope/room_lines.py 限定原文授权范围。room_recording.py 读写 .fsroom，room_viewer.py 回放房间统计，room_review.py 复用单机曲线分析已共享的战斗原文。
- fleetscope/room_comparison.py 按游戏 UTC 对齐各角色的单人片段，room_plot.py 绘制同轴曲线，room_compare_view.py 负责选择角色和读取同一秒的数值。
- fleetscope/reader.py 与 tasks.py 负责只读轮询、会话轮换、文件偏移和后台任务。
- fleetscope/engine.py 与 details.py 负责单角色滚动窗口、角色详情和互修验算。rounds.py 负责遥修和毁电分轮及速率。
- fleetscope/alignment.py 负责本机角色的事件对齐。efficiency.py、repairs.py 与 neutralizers.py 负责双向模块的基准和效率。
- fleetscope/modules.py 负责区间与逐秒面板中按模块、角色和舰型的双向查询。
- fleetscope/replay.py 负责历史目录、跨角色时间轴和脱敏示例。
- fleetscope/battles.py 与 trends.py 负责跳门分场、伤害空档、区间统计和 CSV。
- fleetscope/damage.py 负责输出和承伤分类、角色与舰型明细，以及匿名导出的类别字段。
- fleetscope/damage_types.py 和 type_chart.py 负责承伤属性识别、合计与直方图。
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
& .\.venv\Scripts\python.exe -m tools.field_regression --directory docs\验证数据\三开回放-1.4.0 --output .build\qa\rounds --screenshots
& .\.venv\Scripts\python.exe -m tools.room_regression --output .build\qa\room-replay
& .\.venv\Scripts\python.exe -m tools.audit_replay --through 20261219
& .\.venv\Scripts\python.exe -m tools.room_comparison_regression --mixed-language --output .build\qa\room-comparison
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
