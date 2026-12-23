# 建筑热环境工作台

在 Windows 本机用 EnergyPlus 比较建筑方案，查看材料、作息和气象怎样影响室温与冷热需求。

**[下载 v0.73.20 预览版](https://github.com/YiXueYingCheng/building-thermal-workbench/releases/download/v0.73.20/building-workbench-v0.73.20.zip)** · [安装](docs/INSTALL.md) · [升级](docs/UPGRADE_TO_0_73_20.md) · [更新说明](docs/RELEASE_NOTES.md)

**本版新增**　[从已有逐步记录看逐日需求](docs/DAILY_BUILDING_LOADS.md) · [核对四格来源与导出范围](docs/RESULT_SOURCES.md) · [逐步原算例追加全量](docs/VARIABLE_MONTH.md)

<p>
<picture>
  <source media="(max-width: 640px)" srcset="docs/images/drawing26-mobile.png">
  <img alt="长沙 1 月 1 至 2 日，两组方案只改变橙色标出的 7 段外墙。整栋供暖显热需求从 34.481 增至 44.976 kWh。" src="docs/images/drawing26.png" width="100%">
</picture>
</p>

**只改 7 段外墙，会差多少？** 长沙两日示例里，14 段外墙都铺了 ECA。把其中 7 段从蓬松改为压缩，其余条件相同，整栋楼的供暖显热需求增加 **10.495 kWh（30.44%）**。这两天的差值不能直接换算成耗电量或全年节能率。

[看图复现](docs/SCREENSHOTS.md) · [两日数据表](验收结果/Drawing26-ECA-长沙两日/period-loads.csv) · [验收报告](验收结果/Drawing26-ECA-长沙两日/验收报告.md)

## 计算前，选好要存的数据

想画整栋楼的逐日制冷需求图，主结果选「逐天」。还想看屋面内表面温度怎样变化，就加一个屋面测点，单独设置它的保存频率。**每 5 分钟求解，不代表每个量都保存了 5 分钟读数。**

![计算安排中可选精简、自定义、整栋详细或全量记录。图中两日算例按天保存主结果，测点另设。](docs/images/recording.png)

[从自己的建筑开始](docs/USER_GUIDE.md) · [何时能用全量记录](docs/VARIABLE_MONTH.md) · [比较屋面与室温的峰值](docs/RESEARCH_QUESTIONS.md)

## 计算后，点一下曲线核对原值

同一房间，7 月的空气温度和操作温度相差多少？下图来自另一份**全年原构造参考算例**。点中 7 月，两条曲线同时固定。操作温度月均值比空气温度月均值高约 **0.86 °C**。

![数据探索中固定房间 R1-1279 的 7 月读数，空气温度月均 27.7339 °C，操作温度月均 28.59 °C。](docs/images/room-readings.png)

在「数据探索」里可以用中文查指标、联动最多四条同频曲线，或导出 CSV。点「带着读数问 AI」会复制问题和读数来源，由你决定是否分享。

[查读数和导出](docs/RESULT_EXPLORER.md) · [用中文查已有结果](docs/ASK_RESULTS.md) · [本机 Agent 接口](docs/AGENT_GUIDE.md)

## 在自己的电脑上试

- **第一次使用**　下载并解压公开预览版 ZIP。准备 Windows 和 64 位 Python 3.12。模拟还需完整安装 EnergyPlus `26.2.0-4bd7a1f26f`。[首次试用](docs/FIRST_TRIAL.md)从热阻反馈算例开始，专用模板无需 Access 驱动。导入自己的 ACCDB/MDB 建筑需 [64 位 Access ODBC 驱动](docs/DEPENDENCIES.md)。
- **已有工作区**　将新包解压到独立目录，接好结果盘，再从新包运行 `Upgrade Workbench.cmd`。先看[支持的版本、备份与恢复](docs/UPGRADE_TO_0_73_20.md)，不要覆盖旧目录。
- **日常启动**　双击 `Start Workbench.cmd` 打开工作台。用 `Workbench Control Panel.cmd` 查看服务和计算队列，可右键发送快捷方式到桌面。[启动与恢复](docs/START_AND_RECOVER.md)

<details>
<summary>查看 PowerShell 安装命令和下载校验文件</summary>

[下载同版本 SHA-256 校验文件](https://github.com/YiXueYingCheng/building-thermal-workbench/releases/download/v0.73.20/building-workbench-v0.73.20.zip.sha256) · [校验步骤](docs/VERIFY_DOWNLOAD.md)

在解压后的包根目录运行以下命令。要试跑示例，可在最后一行前按[试用指南](docs/FIRST_TRIAL.md)登记引擎、气象和示例方案。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
if (-not (Test-Path .\building-workbench-next\config.json)) { Copy-Item .\building-workbench-next\config.example.json .\building-workbench-next\config.json }
.\.venv\Scripts\python.exe -B -X utf8 .\building-workbench-next\launch.py --check
.\.venv\Scripts\python.exe -B -X utf8 .\building-workbench-next\launch.py
```

默认地址为 `http://127.0.0.1:8776/`。本版已在同一台机器的独立目录验证，尚未在第二台机器完成安装验收。

</details>

[使用文档](docs/README.md) · [源码地图](building-workbench-next/MAP.md) · [全部版本](https://github.com/YiXueYingCheng/building-thermal-workbench/releases) · [变更记录](CHANGELOG.md)

## 许可与引用

自有代码采用 [MIT](LICENSE)。许可范围内的自有文档、示例和结果采用 [CC BY 4.0](LICENSES/CC-BY-4.0.txt)。参考库与天气数据请按条目核对来源和第三方条件。引用时请注明实际使用的版本。

[许可范围](docs/LICENSE_SCOPE.md) · [参考库清单](docs/REFERENCE_DISTRIBUTION_REVIEW.md) · [第三方声明](THIRD_PARTY_NOTICES.md) · [引用信息](CITATION.cff) · [作者](AUTHORS.md)
