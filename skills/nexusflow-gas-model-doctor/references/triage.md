# 从任务证据定位问题

## 曲线核实

只统计指定任务的同一条曲线。使用 [series.py](../scripts/series.py) 读取完整单页的单测点时间曲线，参数为文件、job_id、目录中的 key。该脚本只读 `items[].data.dataset[0].source`，忽略混有时间轴和元数据的 `values`。分多页时要固定快照逐页取完并核对时间顺序、重复点和覆盖区间。脚本不合并多页，覆盖不足只报告已见区间。不能把查询末页当全量。

报告标明任务 ID、结果键、单位、样本起止、时间基准和统计口径。用首个改变的样本及其前一个样本界定观察区间，不把事件计划或首个变化样本当成精确响应时间。不从单一测点低压反推出瓶颈，不把标况流量直接代入工况流速公式。没有对照或限值证据时，仅列缺少的证据。

## 日志排障

1. 用 workbench_simulation_list 与 workbench_simulation_get 确认任务。等待资源、初始化、计算中、失败或被终止要分开处理。未开始求解的任务不要诊断为不收敛。没有日志时核对页面任务加载状态、权限与本地接收进度。
2. 用 workbench_results_catalog 枚举可读结果，查日志、收敛残差、其他结果和相关设备量的真实 key。按工具规范调用 workbench_results_query，传 job_id、selector={"type":"log"}、downsample="none"。以首次返回的 snapshotMessageId 作为后续 snapshot_message_id，原样传 nextCursor，直到为空或已定位足够证据。记录 availability.complete、truncated、时窗与剩余页。日志用 timeStamp，曲线用 simulationTime，不把系统时间当作仿真时刻。
3. 从头按消息顺序找首个明确错误及其之前的警告。可选用[日志提取脚本](../scripts/first_log.py)，每页返回首个错误、警告、位置、关键词线索与翻页信息。内置助手紧接本次 workbench_results_query，使用 skill_execute，指定本技能 skill_id、script="scripts/first_log.py"、argv=[返回的 skill_input.path]、对应 workbench_input_id、outputs=[]。只用本轮最近一次获准的结果副本，翻页前处理。无副本时直接读 items[].data。外部客户端可用 `python scripts/first_log.py page.json`，单机日志加 --text。文本按行匹配，需核对原文；结构化 InputError 优先读 jsonPath、entityId 和 message。
4. 结合[专业检查规则](checks.md)逐一排除。输入校验错误按 issue 及字段路径定位。稳态初始化失败先查分区、压力锚、流量方向、单位和隔离。瞬态中途失败先找最后正常帧与首个异常帧之间的边界计划、控制动作或设备限制。读取相邻时段的残差、步长和压力、流量，确认轨迹是否完整。最后一条退出信息通常不足以解释原因。
5. 每个推断应提供一项反证或验证步骤。例如“负荷增加后罐压未恢复”须比较储罐进出量、库存、控制限幅和执行器实际输出；若压缩机已到上限，单改 PID 未必有效。无法复现时给出最小对照方案，维持其余条件不变。禁止把降精度、放松约束或任意增大设备容量当作通用修复。
