# v0.73.20 建筑热环境工作台公开预览版

已有计算结果时，可以先查清它能回答什么问题，再决定是否补算。升级会保留原方案、预算和结果。

## 选结果时看清来源

- 四格对照中，同一个格子有成功结果和历史失败时，可以查看失败原因并选择符合用途的结果。重新打开时保留已选来源。如果原件变化，工作台会提示核对。
- 从其他批次复用结果时，可以追溯到实际计算的批次与算例。仅签收室温的记录仍能查看，不能据此计算冷热需求差值。
- 预算区分可复用和待计算的算例。工作区和结果目录共用磁盘时只扣一次预留空间，开始计算前会重新检查。

## 用已有记录画图

- 在「结果索引」打开温控算例的「查看冷热图」。原来只按步保存的整栋显热需求，通过完整性和能量核对后也能看逐日图。只有月度合计时，无法还原每天的变化。
- 图表、单变量和批次数据包会说明导出范围。需要一张图里的日值时从图上导出，需要各系统的原始明细时从批次导出。
- 查已有测点时优先使用相互匹配的细记录。明确指定保存频率或变量编号时，缺项会如实显示。

## 逐步原算例可核对追加全量

符合条件的逐步主输出现在可以进入全量核对。保留原结果，逐项检查原曲线和新增记录。经逐值核实相同的辐射温度曲线只显示一次，仍可用原来的两个编号查找。

全量记录适用于符合规模和资源条件的短例，或每 5 分钟求解的单个完整自然月。原主输出按天或按小时保存等尚未覆盖的情况，页面会说明原因。

## 下载与升级

下载下方的 `building-workbench-v0.73.20.zip` 和同名 `.zip.sha256` 文件。运行环境为 Windows 和 64 位 Python 3.12，建筑模拟还需 EnergyPlus 26.2.0-4bd7a1f26f。

已有工作区请先将新包解压到独立目录，接好已登记的结果盘，从新包运行 `Upgrade Workbench.cmd`。如需退回，先保留升级后的新增资料，再恢复原程序及同时备份的数据。旧版可能无法正确处理新选定的来源和用途限制。

[首次试用](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.20/docs/FIRST_TRIAL.md) · [升级与回退](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.20/docs/UPGRADE_TO_0_73_20.md) · [查来源和导出范围](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.20/docs/RESULT_SOURCES.md) · [逐日需求](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.20/docs/DAILY_BUILDING_LOADS.md) · [全量记录的条件](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.20/docs/VARIABLE_MONTH.md)
