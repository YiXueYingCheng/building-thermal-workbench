# 工作台 Agent 调用指南

[从外部模型继续研究](EXTERNAL_MODELS.md)　手上有 IDF、epJSON 或已有结果时，从「外部研究库」开始。旧 DeST 方案请先核对围护层序。

核对工作区后，可用 GET `/api/external/features` 了解该实例的外部研究入口。没有预置样例时，由用户选择本机文件夹。仅能看历史的资料不可视作已满足当前输入，缺少记录、不适用与零值分开回答。不要将本机路径、验证令牌或项目数据发到外部。

适用于本地工作台。先向用户确认正在使用的工作区地址，沿该地址调用。实例端口、建筑编号、墙号、层号和批次均从当前工作区取得。下文用花括号标出须替换的值。

只想查数据时，可从[用中文查已有结果](ASK_RESULTS.md)或[屋面与室温的只读问题](ONEFLOW.md)开始。先确认工作区、批次和实际保存频率。来源不唯一时让使用者选择，缺少目标量时报告缺项，不自动替换、提交或签收。

单独查已有读数时可直接从当前工作台首页的查询链接或 `GET /api/workspace-guide` 的 `result_queries` 进入。只读屋面峰值可用 `/api/research-flow`，明确间隔时传 `minutes`，查看摘要可传 `brief=1`。使用地址中的原批次与指纹，按实际来源的原始区间回查，不默认替换对象或频率。

## 建立会话与判断能力

1. `GET /api/health` 核对工作区根路径、工作台版本 version、接口契约版本 api_version 和派发开关 execution_enabled。当前契约为 1。旧服务可能没有 api_version，沿用 HTTP 状态和 error；遇到新字段或未知错误码，保留原响应并先核对当前状态。`GET /api/workspace-guide` 查看当前任务入口、四因素和材料计算方式；其 `documents[].id` 可用于 `GET /api/workspace-docs/{id}`，返回 UTF-8 纯文本。
2. `GET /api/bootstrap` 返回会话 token、records、comparisons 等。不要打印整个响应或把 token 写入日志。POST 使用 JSON 和 `X-Workbench-Token`，浏览器使用同源地址。服务重启后重新读取会话。
3. `GET /api/material-library` 的 `registration.modes` 描述当前材料库支持的计算方式，`registration.models` 把模型映射到计算方式。登记与采用参数见[材料接口](MATERIAL_AGENT_API.md)。
4. `POST /api/capabilities` 使用从 bootstrap 或方案详情选定的记录构造请求。Python 示例为 `{"id": record["id"], "revision": record["revision"], "changes": {}}`。JSON 中请原样保留 revision 的值和类型。来源方案可能使用字符串（如 `source_…`），工作区保存版本通常使用整数。历史版本从该方案的历史清单选取。`check_stage=settings` 表示正在检查设置。即使 `status=ready`，这个入口也只完成初检；`model_input_verified=false` 表示本次调用未核验生成模型。读取 `reasons`，若 `model_check_deferred=true`，实际构件与控制还需在生成输入时核验。这个返回值也不判断历史上是否已有通过的计算。

## 任务一：读取已经算过的一面墙

| 步骤 | 接口 | 取哪一项 |
| --- | --- | --- |
| 选方案版本 | `GET /api/bootstrap`，再 `GET /api/records/{id}?revision={revision}` | 从 records 中按用户指定建筑和方案定位，取保存版本；同名时核对身份。 |
| 找该版本的批次 | `GET /api/plan-activity/{id}?revision={revision}` | 看 batches 中各批次的 counts，再看 issues，记录用户指定批次的 id。 |
| 找地点 | `GET /api/execution/{batch}/summary` | 在 results 中匹配地点和运行模式，取该行的 index。 |
| 查实际输出 | `GET /api/result-timeline/inventory?batch={batch}&index={index}` | dictionary 含变量、单位、保存频率；stack_selections 含有分层测点的墙和层。 |
| 读曲线 | `POST /api/material-response` | 传 batch、index、wall、layer（整数）、date（MM-DD），返回 points 与结果摘要。这是读取已有结果。普通墙通过时序接口按 dictionary 中的变量编号读。 |

分层 points 每行依次为当日起始分钟、该层外侧温度和内侧温度（°C）、朝外光学组、热学状态。分钟按原模拟当地日期、区间起点解释。首日从 0 开始，后续日期开头的负分钟衔接前一天最后一步，统计当日时跳过。缺少所选测点或时间轴不完整时，接口返回错误；请保留缺项，避免把它记为 0 °C。每步求解和每步保存是两件事。某个变量只有逐月汇总时，报告其实际保存频率；如需补测，说明缺哪侧、哪一面墙、哪一项。

普通墙的时序入口为 `GET /api/result-timeline/series?batch={batch}&index={index}&variable={ReportDataDictionaryIndex}&start={MM-DD}&end={MM-DD}`。逐时和逐步序列采用原模拟当地时间的区间结束时刻。Type 为 Sum 时是该区间的累积量，为 Avg 时是区间均值，单位随变量返回。结果引用应附方案版本、批次、地点、时段、步长及 summary_sha256。

**可运行示例**（Python 3 标准库）。在包根目录运行，替换端口、批次与地点序号。第一次列出可选墙和层；再从清单选一条，读取一天。成功时输出 JSON，可重定向保存。

```text
python examples/read_wall_layer.py --port 8777 --batch {批次编号} --index 0
python examples/read_wall_layer.py --port 8777 --batch {批次编号} --index 0 --wall {墙号} --layer 2 --date 05-05
```

## 任务二：比较两个已保存的方案

从 bootstrap.comparisons 选择已有对照，核对基准和研究版本。`GET /api/comparisons/{id}/sources` 返回 left、right 各自的来源。选定相同运行模式、匹配两侧版本的来源 id。调用 `POST /api/comparison-results`，正文如下：

```json
{"id":"{对照编号}","left_source":"{左来源编号}","right_source":"{右来源编号}","mode":"controlled"}
```

controlled 是温控需求，其他模式从来源的 modes 读取。先看 blocked、paired_sites、适用的步长和时段，再解释数值。若返回 common_months，从 months 中选双方完整的自然月，核对地点的 reason 与双方起算时段；两侧分别预热可能影响月初负荷。无法配对时保留原因。读取已有对照无需创建新对照或启动计算。

## 任务三：准备到预算，停在提交前

1. 用 plan-activity 查已有输入、批次及异常；按固定方案版本核对已有清单。若已知 review_id 与 plan_sha256，可直接 `POST /api/calculation-budget`，传这两个字段。
2. 需要新输入时，`POST /api/input-preparations` 传 id、revision 和 kind（generate）。逐日参考（daily）另需该保存版本的 record_sha256。记录返回的 id，用 `GET /api/input-preparations/{id}` 轮询同一任务。重新打开可用 `GET /api/input-preparations/latest?id={id}&revision={revision}` 查找。此步会生成本地输入，等 state 为 ready，从 result.id 取输入包编号。遇到 failed 或 interrupted 时读取 error。
3. 用 `GET /api/input-inspection/{bundle_id}` 核对生成的输入。`POST /api/execution/prepare` 传 bundle_id、record（含 id、revision）、所选 output_contract。返回的 id 是 review_id，和 plan_sha256 一起送入预算接口。准备清单可能复用已有登记，或新增一条准备记录。
4. 交代 case_count、reusable、needs_compute、估算依据与未知项。**用户只要预算时，至此结束。** 提交队列、重新派发、采用复核结论、删除资料是另外的操作。旧执行指纹失配时，从原保存版本重新准备，不覆盖原清单。

## 输入准备任务怎样续接

同一个工作区服务同时受理一项异步输入准备。请求已经发出后，可以离开页面或断开客户端。保存任务 id，通过 GET 读取进度。若 POST 超时且没有收到 id，先查 `GET /api/input-preparations/latest?id={方案编号}&revision={版本}&kind={类型}&prefer_active=1`。prefer_active 可能返回这个版本的另一种活动任务。核对 record_id、revision、kind、bundle_id 和 output_contract，再决定是否采用其结果。返回 null 表示这次查询未找到任务。

| state | 客户端下一步 |
| --- | --- |
| queued、running | 轮询同一任务 id，读取 stage、completed 和 total。可从 2 秒开始，无变化时逐步延长到 10 秒。客户端等待超时可稍后续查。 |
| ready | 读取 result。generate 的 result.id 是输入包，prepare 返回预算清单。先复用该产物。 |
| failed | 读取 error，核对原因和已完成项，再决定是否重新准备。 |
| interrupted | 服务重启中断了原任务。核对原版本、现有输入和已完成项，仍有需要时发起新准备。 |

相同请求仅在原任务排队或运行期间复用同一任务 id。服务核对任务类型、完整方案内容、输入包、生成程序标识和输出设置。只要其中一项不同，已有活动任务时就会返回 `400 preparation_busy`，附带 active_job_id。用这个 id 查看占用进度。若它属于另一方案或另一种输出设置，等其结束，再准备自己的输入。终态任务之后重新 POST 可以创建新任务。

## 异常处理速查（api_version 1）

接口错误保留 HTTP 状态和中文字符串 error，另给出 error_code 和布尔值 retryable。true 表示满足下表条件后可重试相应步骤。变更方案、提交或清理遇到断线、超时或 500 时，先读取实际版本、批次或回执，再决定下一步。已取得的用户确认只覆盖其确认过的目标和操作。

| HTTP | error_code | 建议动作 |
| --- | --- | --- |
| 403 | `panel_unauthorized` | 从对应工作区的控制面板读取状态或操作服务。 |
| 403 | `token_invalid` | 从同一工作区重新读取 bootstrap，更新 token 后再试一次。 |
| 400 | `preparation_busy` | 用返回的 `active_job_id` 查看占用任务的进度，按上一节续接。 |
| 400 或 409 | `result_changed` | 重新读取指定批次或配对结果，需要导出时使用新核对的结果摘要。 |
| 409 | `version_conflict` | 重读方案，核对用户选定的版本及已保存的改动。 |
| 409 | `request_conflict` | 另一项工作区操作正在进行。等它结束；清理或删除前重新预览影响范围，按新的预览确认。 |
| 409 | `input_bundle_invalid` | 输入包已存在，但清单或方案快照缺失、损坏或校验不一致。保留现场，核查原件或从备份恢复。 |
| 409 | `checksum_mismatch` | 下载的工程包与导出回执的校验值不一致。停止使用这份包，核查现有导出，必要时从已核对的结果重新导出。 |
| 400 | `confirmation_required` | 说明操作风险，取得用户对本次操作的明确确认。 |
| 409 或启动回执 | `execution_disabled` | 读取 `health.execution_enabled`，确认所选实例和后台。已有批次时保留其编号。 |
| 503 | `shared_dispatch_unavailable` | 读取当前共享上限，确认共享计算目录可访问后再重试本次修改。 |
| 503 或启动回执 | `startup_unavailable` | 先查看原批次和后台状态，稍后可重试已获授权的启动或控制操作。 |
| 400 | `missing_parameter` | 按接口补齐缺少的字段。方案版本沿用原值和类型。 |
| 400 | `invalid_request` | 根据中文提示修正类型、取值或字段组合。 |
| 400 | `body_unreadable` | 检查请求体是否完整发送；若自行设置 `Content-Length`，核对它与实际发送的字节数。 |
| 413 | `invalid_payload_size` | 请求体为空时，无参数的接口也要发送 `{}`。请求体超过 32 MiB 时，按接口支持的范围缩小内容再发。 |
| 403 | `recovery_readonly` | 当前为隔离恢复副本。需要修改时，先确认目标工作区。 |
| 403 | `host_not_allowed` | 核对工作区给出的本机地址与端口。 |
| 403 | `origin_not_allowed` | 从对应工作区的同源页面发起浏览器请求。 |
| 404 | `resource_not_found` | 在当前工作区核对方案、历史版本或输入包编号。 |
| 404 | `doc_not_found` | 从 `GET /api/workspace-guide` 重新选取文档编号。若当前安装包缺少该历史说明，改读随包指南。 |
| 404 | `export_not_found` | 核对该次导出回执的文件清单，从中选择已有文件。 |
| 404 | `export_style_mismatch` | Origin 下载地址与已导出的图样式不符。使用该次回执的 `url` 下载工程，或用 `package_url` 下载整包。 |
| 404 | `route_not_found` | 核对读取路径、请求方法和当前实例支持的接口。 |
| 404 | `stage_action_unsupported` | 核对当前阶段支持的操作和提交路径，再选择下一步。 |
| 500 | `server_error` | 保留 HTTP 状态、错误码和中文说明。写入操作先查实际登记；持续失败时查服务日志。 |

遇到新版本返回的未知错误码时，保留原响应，先核对实际状态。

**提交回执与启动状态分开读取。** 唤醒后台的 200 响应可在顶层返回启动状态；提交批次的 201 响应将它放在 startup 中。 已获授权调用 `POST /api/execution/submit` 后，201 的 id 是已登记的批次。即使 startup.ready 为 false，也请保留这个 id。预览服务会给出 startup.error_code=execution_disabled；计算后台暂未就绪会给出 startup_unavailable。用 `GET /api/execution` 查阅队列。后者可在核对后通过已授权的 `POST /api/execution/wake` 重试后台启动。两种情况都沿用已登记的批次。reused_submission=true 表示找到此前的提交；此时可能没有 startup 字段，可从队列查询实际状态。

### 确认前核对结果来源与启动余量

重新读取同一份预算时，先按算例序号查看 `cases[].reuse_source`。只查原件可直接按来源批次、算例序号和 `result_sha256` 打开原结果。复用附说明采用的结果时，保留原签收用途。已保留的全量试跑只用于原批次已核实的观测，不能代替独立重跑。

用户确认登记后，向 `POST /api/execution/submit` 提交同一份 `review_id`、`plan_sha256` 与预算的 `storage.destination`。要绑定核验过的结果，另传 `reuse_sources`，按冻结算例顺序逐项原样复制 `reuse_source`，需算项填 `null`。原件或签收依据不一致时重新读取，给用户看变化，不可清空来源改投实算。未传该字段的旧客户端沿用普通入队路径，派发前会另行核对。

- `storage.reference_only` 为真时，确认仅登记引用。新建回执中的 `referenced` 是已复用数，`pending` 是待算数。全部复用时无需唤醒后台。同一预算重复提交仍按原批次查询。
- `storage.startup.checks` 逐盘给出下一项的余量和缺口，含本端在算任务的增长留量。同盘合并，用户预留只扣一次。普通批次可以排队等待。全量记录还要满足 `storage.variables.preflight` 的单项要求。
- 余量是读取时的快照。实际启动会复查磁盘、内存和并发等条件。不要仅凭预算推断已经开算。


## 查温控、实存清单与两批差值

先读[温控设置与平面图查数](THERMAL_RESULTS.md)。使用上述会话请求头。这组本机查询采用 POST，只读结果。不要提交计算或修改方案。

1. 向 `/api/thermal/available` 发送 `{}`，从 `rows` 读取地点、时段、模式和 `ref`。记录来源使用完整的 `batch`、整数 `index` 和 `sha`。多条记录有歧义时先列选项，不能自动代选。
2. 将所选 `ref` 原样发给 `/api/thermal/actual` 核对实存，或发给 `/api/thermal/drawing` 查看几何与指标。按需求读取，避免把整个数据表贴进对话。不存在算前清单时只报告实存。
3. 两批对照使用 `/api/thermal/contrast`，参数为 `left`、`right` 两个完整引用，以及 `grain` 与 `zone`。例如逐日整栋用 `day` 和 `building`。按共同范围核对，变化量为右侧对照减左侧参考。旧版月图已有的“参考减研究”方向另看原图说明，不能直接套用。
4. 区分未配空调、未保存、读数缺失、暂时不可读和有效的零值。核对实际时间区间、单位与来源后再比较。不同控制、地点或气象条件下，仅报告可观察的差异。
