# 兼容性记录

迁移技能完成本地结构校验和离线合成测试，尚未完成客户端任务执行、真实工程转换或平台求解兼容性验证。气体管网技能的静态诊断、工作台校验和单机求解分开记录。下表的「私有」指实测时的发布状态。官方版本沿用相同内容，详见[安装指南](installation.md)。

新增技能时登记以下信息；“未验证”不应被描述为支持。

| 技能 | 技能集合版本 | NexusFlow 版本 | SDK / MCP 版本 | 客户端与版本 | 系统 | 验证日期 | 结果 / 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| nexusflow-gas-capacity-study | 单技能 0.2.0（私有） | dxpipe biptGps 稳态与瞬态副本 | MCP 快照、求解、结果与撤销 | Chrome、内置助手、Python 沙箱 | Windows、Linux 容器 | 2026-12-25 | [压缩站运行、隔离与旁通，瞬态增供对照](reviews/2026-12-25-gas-scenarios.md) |
| nexusflow-gas-operation-analysis | 单技能 0.1.1（私有） | dxpipe biptGps 瞬态任务 | MCP 完整 inspect 结果 | Chrome、内置助手、Python 沙箱 | Windows、Linux 容器 | 2026-12-25 | [只读运行分析和图文报告](reviews/2026-12-25-gas-studies.md) |
| nexusflow-gas-capacity-study | 单技能 0.1.0 / 0.1.1（私有） | dxpipe biptGps 稳态副本 | MCP 快照、求解、结果与撤销 | Chrome、内置助手、Python 沙箱 | Windows、Linux 容器 | 2026-12-25 | [首版完成四次试算，修订版只读复核](reviews/2026-12-25-gas-studies.md) |
| nexusflow-gas-model-doctor | 单技能 0.1.4（私有） | dxpipe biptGps 瞬态快照 v2 | 实连 MCP，结果按消息追加 | Chrome、内置助手、隔离脚本 | Windows、Linux 容器 | 2026-12-25 | [负荷阶跃复核与跨版本重算](reviews/2026-12-25-gas-model-doctor.md) |
| nexusflow-gas-model-doctor | 单技能 0.1.1（私有） | dxpipe biptGps 快照 v2 | 实连 MCP，内置助手支持 as_skill_input | Chrome、内置助手、隔离脚本 | Windows、Linux 容器 | 2026-12-25 | [私有副本诊断、修复、重算和结果回读](reviews/2026-12-25-gas-model-doctor.md) |
| nexusflow-gas-model-doctor | 0.1.0（候选包） | biptGps 快照 v2 | MCP 响应结构测试，未实连 | 技能执行镜像 1.2.0 | Windows，Python 3.12.16，Linux 容器 | 2026-12-25 | [17 个公开模型、24 个场景与 6 个单机算例](reviews/2026-12-25-gas-model-doctor.md) |
| sps-to-nexusflow | 0.1.0（未发布） | 未验证 | 离线脚本无需 SDK/MCP；平台操作未验证 | 未验证 | Windows，Python 3.12.14 | 2026-09-24 | 15 项离线测试通过；[检查记录](reviews/2026-09-24-migration-skills.md) |
| synergigas-to-nexusflow | 0.1.0（未发布） | 未验证 | 离线脚本无需 SDK/MCP；MDB 驱动及平台操作未验证 | 未验证 | Windows，Python 3.12.14 | 2026-09-24 | 8 项离线测试通过；[检查记录](reviews/2026-09-24-migration-skills.md) |

平台版本与技能集合版本分别记录，不要求版本号相同。
若平台接口、认证方式或依赖变化，重新验证受影响的技能。记录正常流程和典型失败场景。
