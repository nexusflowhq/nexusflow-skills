---
name: nexusflow-pressure-analysis
description: 从单测点按时间采样的 kPa 压力序列中找出最低压力和首次达到该值的时刻。适合核验仿真结果或分析用户指定的 CSV。
license: MIT
compatibility: Python 3.10+ 或 Node.js 20+，不需要额外依赖或网络。也可手工比较短序列。
---

# 最低压力及出现时刻

先核对测点、时间窗口和单位。若有多个测点，请用户选择后再统计。只使用用户指定的文件或已获授权的工作台查询结果，样例仅用于演示。

输入为 UTF-8 的两列简单 CSV。首行为 time,kPa，数据行依次为 HH:MM 和十进制数值，不支持引号或科学计数法。假定同一天并按时间递增，不插值。最小值并列时报告第一次出现的时刻。遇到空文件、缺测或单位不一致，说明问题并等待补充数据。

在技能目录中选用 [Python 脚本](scripts/minimum.py) 或 [Node.js 脚本](scripts/minimum.mjs)。唯一参数为输入文件路径。内置助手使用 skill_execute，输入路径取本轮授权清单，outputs 为空。外部助手由本地运行时执行。脚本返回 JSON，报告时注明测点、时刻、单位、样本数和数据来源。

用 [演示文件](assets/sample.csv) 验证时，传入 assets/sample.csv。三条记录分别为 420、380、405 kPa，最低压力为 380 kPa，发生在 09:01。
