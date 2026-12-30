# 筑候 · 建筑热环境工作台 v0.73.22

筑候（Building Thermal Environment Workbench）在工作台、浏览器标签和控制面板使用统一标志。需要桌面图标时，在安装目录双击 `Create Desktop Shortcut.cmd`。已有快捷方式保留，原启动命令和工作区位置不变。

## 从自己的 EnergyPlus 模型开始

打开 IDF 或 epJSON，先看建筑、构造和已有结果。对能接入的模型，核对转换与保留明细后导入工作台，在同一套方案编辑和计算安排里继续。外部记录可按来源、频率和覆盖情况核对，缺少、不适用与实际零值分开显示。

## 查清旧构造，再决定是否重算

修正部分 DeST 围护构造导入时内外层次颠倒的问题。旧方案可逐面核对并另存修正版。历史结果沿用实际计算时的输入，提示旧层序与依据不足的情况。升级保留原始结果，不会自动重算。用旧版导入的建筑做研究时，请先复核构造。

## 只准备本次缺少的算例

计算安排中直接选择步长、温控与除湿。另算一份自然室温可以随本次安排选择。逐地点检查既有结果能否覆盖本次需求，在预算中区分可复用与仍需计算的算例。原有结果与复核记录保留。

已有工作区请先留足备份空间、接好外置结果盘，从单独解压的新包打开升级助手。恢复时保留升级后的现场，避免混用不同版本的数据。

[使用说明](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.22/docs/EXTERNAL_MODELS.md) · [升级与恢复](https://github.com/YiXueYingCheng/building-thermal-workbench/blob/v0.73.22/docs/UPGRADE_TO_0_73_22.md)
