# v0.73.19 建筑热环境工作台公开预览版

想知道屋面最热的时刻，房间是否也最热？本版可以先查已有记录，再决定需要补存什么。已有逐步数据时，可从逐日峰值直接定位到对应的温度曲线和原始区间。

## 计算前，选好要保存的数据

- 「计算安排」提供精简、自定义、整栋详细和全量四种记录方式。主结果和测点的保存频率分别显示，便于核对预计读数及可以生成的图。
- 全量记录面向符合条件的短例，或每 5 分钟求解的单个完整自然月。限 8 个热区、60 个建筑面、60 个窗面，记录可核实的非表计变量。请先查同条件结果，并为未压缩的原件留足空间。
- 本机校准会先核实变量字典，再运行追加变量的算例。若第二次结果通过核验，可直接保留并登记，省去一次相同计算。核验时可收起窗口，再打开看进度。

## 计算后，从图上查回原记录

- 「数据探索」可按对象或指标查找，支持中文、原名和字典编号。最多联动四条同频曲线，可固定时刻、放大到一天、核对原值并导出 CSV。
- 屋面和相邻热区的逐日对照会注明缺项、并列峰值及日界影响。峰值先后只描述所选时段的现象。
- 复制读数时可附上问题和来源，让能访问本机的 Agent 核对。复制动作不会上传结果，也不会提交计算。
- 预热记录新增连续性检查。历史日历复核可按保存的原规则文件核对，缺少依据时保留复核提示。

## 下载与升级

请下载下方的 `building-workbench-v0.73.19.zip` 和同名 `.zip.sha256` 校验文件。使用 Windows 和 64 位 Python 3.12。运行模拟另需 EnergyPlus 26.2.0-4bd7a1f26f。

已有工作区请先将新包解压到独立目录，接通已登记的结果盘，从新包运行 `Upgrade Workbench.cmd`。不要直接覆盖原目录。

[首次试用](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.19/docs/FIRST_TRIAL.md) · [升级与恢复](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.19/docs/UPGRADE_TO_0_73_19.md) · [全量记录的条件和限制](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.19/docs/VARIABLE_MONTH.md) · [数据探索](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.19/docs/RESULT_EXPLORER.md) · [只读提问](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.19/docs/ASK_RESULTS.md)
