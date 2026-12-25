# NexusFlow Skills · 智能体技能库

面向 NexusFlow 平台的开源 AI 智能体技能库，遵循 Agent Skills 标准，帮助用户在自己的 AI 智能体客户端中使用平台功能、完成任务并自动化工作流程。

本仓库默认使用**简体中文**，包括使用文档、贡献说明和技能说明。技术标识、标准字段、命令和文件名保留原文。

技能覆盖编写与校验、气体管网建模与诊断、运行分析、输气能力评估、压力分析及模型迁移。迁移技能的离线合成测试不涵盖平台求解结果。

## 技能目录

| 技能 | 用途 | 工具范围 |
| --- | --- | --- |
| [技能创建器](skills/nexusflow-skill-creator/SKILL.md) | 从任务生成、校验或改版 Agent Skills 技能 | 内置助手、工作台 MCP 或离线编写，正式发布须本人确认 |
| [气体管网建模与诊断](skills/nexusflow-gas-model-doctor/SKILL.md) | biptGps 建模预检、目标与边界匹配、任务排障、确认后修复和复核 | 当前工作台或用户提供的 JSON，脚本可选 Python 3.10+ |
| [管网运行分析](skills/nexusflow-gas-operation-analysis/SKILL.md) | 只读复核稳态、瞬态任务的供取、压力、压降、设备工况及恢复过程 | biptGps 结果或完整查询 JSON，Python 3.10+ |
| [输气能力评估与方案比选](skills/nexusflow-gas-capacity-study/SKILL.md) | 在副本上比较稳态增供、压缩站停机隔离与旁通、瞬态阶跃增供，逐组恢复基准 | biptGps 草稿、校验与求解工具，Python 3.10+ |
| [最低压力分析](skills/nexusflow-pressure-analysis/SKILL.md) | 分析单测点压力序列 | Python 或 Node.js，也可手工核对 |
| [SPS → NexusFlow](skills/sps-to-nexusflow/SKILL.md) | SPS 气体管网迁移、单位与组分转换、曲线和拓扑核查 | 离线辅助工具，不是完整 SPS 解释器 |
| [SynergiGas → NexusFlow](skills/synergigas-to-nexusflow/SKILL.md) | MDB 模型迁移、边界及拓扑审计、稳态与瞬态校验 | 离线结构检查，不是通用 MDB 转换器 |

技能不附带实际工程案例或平台凭据。自动化测试使用合成数据。验证范围见[迁移技能入库检查](docs/reviews/2026-09-24-migration-skills.md)、[气体管网公开模型验证](docs/reviews/2026-12-25-gas-model-doctor.md)、[运行分析与能力比选实测](docs/reviews/2026-12-25-gas-studies.md)和[压缩站停机与瞬态增供实测](docs/reviews/2026-12-25-gas-scenarios.md)。每个技能以 `SKILL.md` 为入口。

## 目录结构

```text
nexusflow-skills/
├── skills/                 # 可独立安装的技能
├── docs/                   # 安装、编写、兼容性和发布说明
├── scripts/                # 校验与打包工具
├── tests/                  # 工具及技能场景测试
├── .github/                # 自动检查、发布流程、问题和贡献模板
├── VERSION                 # 整个技能集合的统一版本
├── CHANGELOG.md
├── CONTRIBUTING.md
├── SECURITY.md
└── LICENSE
```

## 使用与维护

- 用户安装：[安装指南](docs/installation.md)
- 技能编写：[编写规范](docs/authoring.md)
- 客户端和平台支持：[兼容性记录](docs/compatibility.md)
- 社区贡献：[贡献指南](CONTRIBUTING.md)
- 维护者发布：[发布流程](docs/releasing.md)

维护工具需要 Python 3.11 或更新版本：

```bash
python -m pip install -r requirements-dev.txt
python scripts/validate.py
python -m unittest discover -s tests -v
```

Windows 上也可以使用 `py -3` 替代 `python`。这些依赖属于仓库维护工具，不代表每个技能都要求用户安装 Python。

## 设计约定

- 遵循 [Agent Skills 规范](https://agentskills.io/specification)，技能源码只维护一份。
- 每个技能能够单独下载；所需静态资源放在自己的目录内。
- SDK、MCP、客户端插件按需求接入，并在技能中说明前置条件。
- 平台地址和用户凭据由使用者配置，不随技能分发。
- 仅公布实际验证过的兼容范围；技能格式可读不等于所有工具都可运行。
- 普通用户使用正式版本；私有部署用户可以固定版本，升级前查看兼容记录。

## 许可证

本仓库采用 [MIT 许可证](LICENSE)，许可证文件保留英文原文。第三方材料如有不同许可，须在所属技能内保留相应声明。
