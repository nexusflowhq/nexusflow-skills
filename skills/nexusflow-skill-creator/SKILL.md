---
name: nexusflow-skill-creator
description: 将可重复的任务整理为 Agent Skills 技能，或修改、校验和迁移已有技能。适用于在 NexusFlow 内置助手或工作台 MCP 客户端中编写 SKILL.md、组织配套文件、起草版本或申请发布。
license: MIT
---

# 技能创建器

先判断用户要的是设计、检查、保存草稿还是申请发布。只执行用户要求的步骤。用用户的语言编写技能。不要把当前会话的文件、数据或凭据默认打入技能包。

## 选择工具

内置助手调用 `skillhub`，传入下表的操作名和 `payload`。外部客户端直接调用对应 MCP 工具，参数无需再包一层。先查规范，使用返回的限制和示例。

| 目标 | 内置操作 | 工作台 MCP |
| --- | --- | --- |
| 查询规范 | `spec`，传空对象 | `workbench_skill_spec` |
| 核对目标 | `bound`、`read` | `workbench_skill_search`、`workbench_skill_read` |
| 只读检查 | `validate` | `workbench_skill_validate` |
| 保存草稿 | `draft` | `workbench_skill_draft` |
| 申请预览 | `request_publish` | `workbench_skill_request_publish` |
| 查询状态 | `publish_status` | `workbench_skill_publish_status` |

在线校验、草稿和发布预览需要登录授权。没有这些工具时，可离线编写，交付可复制的文件和待验证项。不要声称已通过平台检查、已保存或已发布。

## 设计文件

1. 从一个实际任务提炼触发条件、输入、处理规则、异常和输出。只追问会改变结果的缺失信息。
2. 用小写英文、数字和单连字符命名。写 UTF-8 的 `SKILL.md`，以 YAML 的 `name` 和 `description` 开始，正文说明如何完成任务。描述要让助手知道何时选用。列出依赖，不假设客户端具有专属工具或网络权限。
3. 确定性计算可放在 `scripts/`，较长规则放在 `references/`，模板和合成样例放在 `assets/`。按实际需要创建文件，正文用包内相对路径引用。内置脚本需启用沙箱，支持 Python 和 Node.js。外部客户端自行核对权限与依赖。
4. 若修改已有技能，核实作者、技能标识和当前版本。先读原文和清单，保持未改文件和已有引用。目标未授权或同名有歧义时，先让用户选择，不能用猜测的 ID。

## 校验与交付

新技能传 `files`，键为相对路径，值为文本或含 `base64` 的对象。更新技能加 `skill_id` 和 `base_version_id`；修改草稿改用 `draft_id` 和 `expected_revision`。更新时只传变更，删除用 null，删除前确认具体路径。不要同时指定两类目标。

先校验并检查 `valid`、`errors` 和 `report.findings`。修正后再次校验。不要通过删除检查规则来绕过风险提示。校验不会运行脚本。另用一个正常样例和一个边界样例核对结果，区分已运行的测试和仅推演的结果。

需要保存时，将同一组文件和目标交给草稿工具，记录返回的 `draft_id` 和 `revision`。遇到修订冲突先重新核对，避免覆盖他人的修改。只要求检查时到此之前停止，不创建草稿。

仅在用户要求发布时，用草稿 ID、最新修订号、原版本 ID、目标版本号、可见范围和唯一的 `idempotency_key` 申请发布。未明确共享意图时保持私有。向用户列出变更文件、扫描提示和平台预览入口。待确认时停止，由本人在 AI技能库核对并确认。对已有申请按 `request_id` 查询状态，不重复提交。
