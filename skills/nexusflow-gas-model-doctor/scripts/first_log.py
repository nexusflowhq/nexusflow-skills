"""Extract bounded evidence from a WorkBench log page or standalone text log."""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

HINTS = (
    ("anchor", r"数值锚|没有压力锚|压力自由漂移|pressure anchor", "检查该子网定压依据和被替换的流量边界"),
    ("boundary", r"边界|定压|boundary", "核对同一连接节点的有效边界类型和表压值"),
    ("medium", r"介质|组分|气体库|composition", "检查当前状态方程及介质引用"),
    ("connectivity", r"连线|悬空|孤立|未连接|disconnected", "检查端口、分支主线和端口标签"),
    ("control", r"信号|控制器|执行器|PID", "核对信号键、目标实例、控制来源和事件时刻"),
    ("solver", r"收敛|残差|步长|迭代|converge|residual", "先看更早的输入异常、工况突变和残差，勿直接放宽容差"),
    ("input", r"必须|参数|inputerror|schema_validation", "按元件 ID 及参数路径回查值、单位和适用条件"),
)
LEVEL = re.compile(r"\b(ERROR|WARNING|CRITICAL|InputError)\b|计算错误|计算警告|计算失败", re.I)


def records(source):
    if isinstance(source, str):
        for i, line in enumerate(source.splitlines(), 1):
            match = LEVEL.search(line)
            if match:
                severity = "warning" if match[0].lower() in ("warning", "计算警告") else "error"
                yield severity, str(i), line
        return
    if source.get("schema") == "NexusFlow.inputError":
        yield "error", source.get("jsonPath"), str(source.get("message"))
        return
    for i, item in enumerate(source["items"]):
        if item.get("type") != "log":
            continue
        d = item["data"]
        if d.get("level") not in ("warning", "error", "info") or not isinstance(d.get("message"), str):
            raise ValueError(f"无法识别日志行 {i}")
        yield d["level"], d.get("timeStamp"), d["message"]


def triage(source):
    if isinstance(source, dict):
        if source.get("isError"):
            raise ValueError("工具调用报错，请先核实页面权限和任务 ID")
        source = source.get("structuredContent", source)
    meta = source if isinstance(source, dict) else {}
    counts = Counter()
    first = {}
    hints = {}
    for severity, position, message in records(source):
        counts[severity] += 1
        if severity == "info":
            continue
        sample = {"position": position, "message": message[:700], "shortened": len(message) > 700}
        first.setdefault(severity, sample)
        for code, pattern, action in HINTS:
            if code not in hints and re.search(pattern, message, re.I):
                hints[code] = {"position": position, "check": action}
                if code == "anchor":
                    break
    return {"jobId": meta.get("jobId"), "snapshotMessageId": meta.get("snapshotMessageId"),
            "nextCursor": meta.get("nextCursor"), "truncated": meta.get("truncated"),
            "available": meta.get("availability", {}).get("complete"), "counts": dict(counts),
            "firstInInputOrder": first, "leads": hints,
            "scope": "只覆盖当前输入。按消息顺序列线索，时间戳不是仿真时刻，未判定根因。"}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input")
    ap.add_argument("--text", action="store_true", help="按单机文本日志处理")
    args = ap.parse_args()
    try:
        text = Path(args.input).read_text(encoding="utf-8-sig")
        data = text if args.text else json.loads(text)
        if not isinstance(data, dict) and not args.text:
            raise ValueError("需要结果查询 JSON 或 --text")
        print(json.dumps(triage(data), ensure_ascii=False))
    except (KeyError, ValueError, TypeError, OSError, AttributeError) as exc:
        print(str(exc)[:250], file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
