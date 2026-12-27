# 建筑热环境工作台 v0.73.21

## 计算前选好温控和要保存的量

- 普通建筑可按模型条件选用启停温控、双设定点或自然室温。双设定点可以单独设置相对湿度上限目标。
- 温控与固定测点随方案版本保存。室内温湿度、出力、送风显热与潜热等附加记录按本次计算选择。保存除湿数据不会自动启用控湿。
- 从平面图选择房间、外墙或屋面，在生成输入前核对原有、新增和共用的记录。

## 计算后从平面图读结果

- 在结果索引核对计划与实存频率、数量和缺项。按楼层选对象，查看曲线、数值分布与时段变化。
- 结果首页可切换地点。两批对照可以查看共同范围和房间差值，点房间能分清实际零值、不适用、未保存和待核对。
- 分别核对房间冷热、送风显热、潜热和总量。保留气象、温控与来源差异，帮助判断两个结果能否比较。

## 查已有数据

中文查询可以带上已选对象和来源，先用已保存的记录。核对不同保存档位的可用记录，区分原始值和汇总值。月图对照可追溯实际版本、失败来源和已采用的补算。

[温控与平面图指南](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.21/docs/THERMAL_RESULTS.md) · [中文查询](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.21/docs/ASK_RESULTS.md) · [升级与回退](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.21/docs/UPGRADE_TO_0_73_21.md)

## 安装与升级

修正了 Windows 工作区使用短路径时，Drawing26 可能把本地控制规则误判为迁入资料的问题。仍会核对文件位置和内容，防止误用其他来源。

请将新包解压到独立目录。使用已有工作区时，先保存编辑、等计算结束并接好结果盘，再从新包启动升级助手。升级前的资料与恢复时保留的新版现场需分开使用。[安装说明](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.21/docs/INSTALL.md) · [校验方法](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.21/docs/VERIFY_DOWNLOAD.md)
