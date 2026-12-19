# 从屋面温度追到相邻房间

打开本机的 `/research-questions.html`。可以直接填入这句提问。

> 帮我研究长沙夏季三天，屋面温度变化对顶层房间热环境的影响。

页面把它拆成两项可检查的读数。同一模拟日里，室外屋面的外表面温度何时最高？相邻热区的空气温度何时最高？二者相隔多久？

1. 点击「识别问题」。默认按外表面温度理解屋面温度。问句在本页识别，日期、地点和方案以你随后核对的选择为准。
2. 从已完成批次中选定算例。核对地点、运行方式、时段。若有几面屋面，必须点选一面。相邻关系来自原 SQL 的 Surfaces 和 Zones，房间名中的楼层数字不能证明相邻关系。
3. 点「核对结果」。有完整记录时看每天的早晚和实际峰值，点峰值时段可定位曲线。左右方向键逐点查看，开启「跟随鼠标」后点图固定，再点恢复。可导出区间记录和每日峰值的 CSV。刷新带固定位置的链接会重新核对原始证据，折叠页面中的结果区保留读取进度与位置。
4. 缺测时查看缺少的对象、指标及原有保存频率。可以复制补测需求，或从适用的短算例返回原算例核对补测。请在预算页再核对范围。此页不启动模拟。
5. 追问可以换成「屋面内表面温度峰值更接近室温峰值吗」或「屋面内表面导热流密度和室温如何变化」。每次仍在同一份结果中找两项记录。其他表面或两方案比较可使用 [已有结果助手](ASK_RESULTS.md)。

## 读数该怎样解释

| 字段 | 必须匹配的原输出 | 单位及使用范围 |
|---|---|---|
| outside | Surface Outside Face Temperature | °C，室外侧 |
| inside | Surface Inside Face Temperature | °C，朝向热区的一侧 |
| inward | Surface Inside Face Conduction Heat Transfer Rate per Area | W/m²，正值向相邻热区，取有符号的最大值 |
| air | Zone Mean Air Temperature | °C，仅该相邻热区的空气均温 |

使用同一算例同频率的完整区间均值。区间 13:55–14:00 在 SQL 中以 14:00 标记。每天独立取最大区间均值。时差为热区空气峰值区间结束时刻减去屋面指标峰值区间结束时刻。正值为晚，负值为早，零表示同一区间。并列时给出首次区间和次数，时差留空。00:00 开始或 24:00 结束的峰值标注边界，可能只截到连续过程的一部分。

同日的先后关系不能单独证明传热滞后或因果。日照、气象、空调控制和内热源都可能改变曲线。一个相邻热区的空气温度不能代表整层、操作温度或人体舒适度。需要研究因果时，另行设计只改变目标因素的对照，逐项核对两侧工况与控制。

## Agent 只读接口

在工作台本机查询。仅使用 GET，问句不放进 URL。先用 `/api/result-index` 找到批次，再从 `/api/execution/{batch}/summary` 的 results 选择地点和运行模式。多解时请列出候选请研究者选择。只取已自动核验且 evidence.batch_id 和 evidence.index 与当前行相符的原执行结果。把 evidence.result_sha256 作为 sha。复核、补算或历史记录需先定位实际执行来源。

下例从已选执行证据开始。先列屋面，明确选择后再提交结构化的只读查询。接口不需要提交令牌。

```python
import json
from urllib.parse import urlencode
from urllib.request import ProxyHandler, HTTPRedirectHandler, build_opener

class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

def ask(port, **params):
    url = f"http://127.0.0.1:{int(port)}/api/research-questions?" + urlencode(params)
    with build_opener(ProxyHandler({}), LocalOnly()).open(url, timeout=75) as reply:
        return json.load(reply)

def inspect_roof(port, evidence, surface=None):
    source = dict(batch=evidence["batch_id"], index=evidence["index"],
                  sha=evidence["result_sha256"], start="07-19", end="07-21")
    if surface is not None:
        source["surface"] = surface
    return ask(port, **source, focus="outside", frequency="auto")

# ask(8776, catalog=1) 返回机器可读目录
# inspect_roof(8776, evidence) 列出当前结果中的屋面和相邻热区
# inspect_roof(8776, evidence, "S_3105") 仅适用于清单确有此面的算例
```

| 项目 | 约定 |
|---|---|
| 来源 | batch、index、sha 必传。index 从 0 起。sha 是原汇总的 64 位小写 SHA-256。catalog=1 单独使用。 |
| 范围 | start、end 同时传 MM-DD，含首尾日，省略时取原期。每次 1 至 31 个完整模拟日，每条最多 12,000 个区间，沿用工作台单一非闰年日历。 |
| 对象 | surface 必须为原 SQL 中的室外屋面。focus 可选 outside、inside 或 inward，另一项始终是 air。 |
| 频率 | auto 优先逐步的完整共同登记，其次逐时。没有共同登记时选缺项最少的频率，同数优先逐步。Timestep 或 Hourly 要求对应原记录。即使求解步长为 5 分钟，仅存逐时也只能按逐时查。 |
| choose | 从 surfaces 或 required[].choices 明确选取，重问时传 surface，必要时传 surface_id、air_id 对应原字典编号。不得代选。 |
| missing | 先检查 required[].state、records 和 reason。可只读已核对的单侧曲线。无完整配对时 days 为空。suggestion 只提出所需测点，不代表已有预算。 |
| ready | series 含每个区间的起止、SQL time_index 和零基 point，days 含两项峰值及 delta_minutes。links.explorer 拼接 &point=N 可定位同一范围中的原始点。带齐结果与 SQL 指纹、口径、覆盖和边界说明再转述。 |
| 需核对 | 非成功响应时读 error。来源或指纹变化、复核、单位错误、记录重缺或区间不连续时，不补零、不插值、不外推。服务中断可按同一范围和来源重读。 |

## 补测和回读

suggestion.fields 给出了应在一次计算中齐备的两个字段。missing 列出本次缺少的项。不要把单独采集的新变量与另一批次的旧变量拼成一组峰值。只有适用的短期逐步建议才含 links.probe。补测需要另行核对冻结模型、原批次和用户的预算确认。

在派生方案完成后，按新批次实际执行的 batch、index 和 sha 打开同一问题，保留 surface、focus、frequency、start、end，清除旧的字典编号和 point。应从派生计划的 probe_derivation.source 核对原批次、序号和 sha256，同时核对 points 或全围护范围、case.probe_requirements 以及时段和气象。仅凭同一城市、屋面编号或相同读数无法认定同源。研究页只报告本次所读的单一来源，不自动采用、合并或回写。
