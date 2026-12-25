# 压缩站停机和瞬态增供

这两类任务只用 `scripts/scenario.py`。所有 argv 元素都是字符串。只用授权页面上的仿真草稿，不发实时运行或停机指令，不保存。未授权编辑前只做预览。用户明确给定的批次按下述步骤执行，不重复询问。

## 生成对照方案

1. 先用 workbench_get_context、参数定义或组件查询确认模式、元件 ID、试验副本和权限。工具参数不清时用 `workbench_call(name="tools/list",arguments={"tool_name":"工具名"})`。同站多机需确认所有成员，不能由名称臆测归属。
2. 用 `workbench_call(name="workbench_model_inspect",arguments={"mode":"snapshot"},as_skill_input=true)` 取得完整快照。紧接着执行 skill_execute，指定此技能 ID、script="scripts/scenario.py"、workbench_input_id=本次 skill_input.workbench_input_id、outputs=[]，按场景选择一条 argv。把 PATH 换成实际 skill_input.path。
3. 脚本只返回 baseline 指纹、revision、restoreValues、cases。记录每组的 ticket 原始字符串和 preview。基准 preview=null，不做修改。ticket 用于核对任务实际工况，不替代原始快照。核实对象、改动、试验线、计算次数及恢复方式再提交。

### 稳态站场停机

`["outage","PATH","--unit","GeneralCompressor_0","--routes","isolate","bypass","--enable-bypass"]`

- 只选获准流路。默认不给 --enable-bypass，旁通关闭时须另有明确的模拟启用授权。已有旁通按模型水力参数、止回条件运行。启用假设的旁通必须明确标注，不能当成现场具备。确认原有 Kv 和模型选项。只做隔离时仅传 --routes isolate。
- 适用于稳态、无运行计划、采用本地控制的通用压缩机。多机重复 --unit，每组用一个批次。on 为运行基准，isolate 为停机隔离，bypass 为停机旁通。不改 NRN 或保护参数。脚本核实实际投入台数、主动停机原因、流路、支路流量及整组轴功率，止回阻断导致流路不符时需回查，不能声称旁通已经通流。
- 定压汇点比较标况实取和保留比例，不以设定压力判断达标。定流量汇点比较压力裕量，compare 需传 --floor。功率仅汇总所选机组。站场停机后的稳态差异无法说明跳机瞬间的传播、持续供气时间或安全操作顺序。

### 瞬态增供

`["boost","PATH","--load","Load_0","--at","900","--target","240000","--floor","5.86"]`

- 使用用户的负荷 ID、仿真开始后秒数、目标标况流量 Nm³/h（绝对值）和表压下限 MPa(g)。若输入增幅，按同一时窗原计划计算，展示换算供确认。默认 dxpipe 为 UTC+8，其他仿真时区须传 --utc-offset。base 对应原计划，boost 对应增供计划。
- 仅处理零斜坡、全程定流量的单个目标负荷。默认增至下一原有事件或仿真结束。短期增供可传 --until 结束秒数，在结束点恢复原计划。不跨越原有后续事件。使用完整 Events 表，保留无关行、边界类型和原始仿真起止时间。不能只改 BoundFlowrate。其他负荷、定压源、设备控制均须固定。初始状态加载、时区、窗口和事件必须一致。
- 按各任务自己的非均匀采样时刻逐帧校核边界及流量，不按行号拼接。报告最低压力、裕量、首次低压前一达标样本、首次低压、段数和末段恢复。计划增量依据阶跃时间积分，不用采样点数计算时长，不将定流量约束等同于实际供气保证。

## 每组执行

- 基准先验证并启动一次，已确认一致的成功任务可复用。其他各组从同一基准出发，核对 revision 后将 case.preview 原样作为 workbench_model_apply_operations 参数，核对实际值。使用 workbench_model_validate，valid 后用 workbench_simulation_start 传当前 expected_revision 和唯一 label。用 workbench_simulation_get 查收 success 与完整接收。超时先按唯一名称列任务，禁止重复提交。
- 只要组内写入成功，即使求解失败也需恢复。在版本仍等于本组 revisionAfter、最新批次属于本次修改且已获准时，workbench_model_history 传 action="undo" 与 expected_revision 只撤销该批。再次取完整快照，立即按上面的句柄方式执行 `["verify","PATH","原baseline完整指纹"]`。只有 restored=true 才能继续。版本冲突、断连或复核失败立即停下并报告差异，禁止覆盖。基准组不用撤销。结果始终按任务 ID 读取。
- 用 workbench_results_catalog 核实键。调用 `workbench_call(name="workbench_results_query",arguments={"job_id":"任务ID","selector":{"type":"inspect","key":"inspect"},"downsample":"none","limit":500})`，不传 as_skill_input。该查询自动给 skill_input，立即传本轮最新 workbench_input_id 和路径执行 `["check","PATH","任务ID","该组ticket原始字符串"]`。需要单组瞬态曲线时追加 --trace 并令 outputs=["trace.docx"]。截断、缺页、错任务、缺少强约束或流路证据时不能计分。禁止跳过失败工况给出完整结论。
- 保留 check 返回的 row 原始字符串，基准第一，逐组追加。执行 `["compare","--row","基准row","--row","方案row","--report"]`，outputs=["scenario.docx"]，不传工作台句柄。ticket 与 row 都是单个 JSON 数组字符串，不能重排、截断、取整或修改。若校验不通过，从原任务重新读取，不用重复计算。报告带图，可从「文件与产物」下载。
- 对已有任务也可只读复核。核实各组输入及模型后重取原基准快照生成票据，再逐个 check 与 compare。无授权不启动新任务。按任务、工况、实测量、未验证范围和恢复证据总结。
