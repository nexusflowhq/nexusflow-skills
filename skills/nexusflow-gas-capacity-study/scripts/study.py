"""Read-only planning and scoring helpers. The authorized WorkBench performs every solve."""

import argparse
import hashlib
import itertools
import json
import math
import re
import sys

from evidence import document, finite, frames, need, output, read


def fingerprint(snap):
    return hashlib.sha256(
        json.dumps(
            snap,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def snapshot(body, mode="steady"):
    graph, revision = body["snapshot"], body["revisionAfter"]
    need(
        type(revision) is int and revision >= 0 and body["revisionBefore"] == revision,
        "读取期间版本变化",
    )
    need(
        graph["global"]["simuType"] == mode
        and graph["global"]["EOSType"] in ("BWRS", "AGA8Gross"),
        f"需要 biptGps {mode} 快照和支持的物性配置",
    )
    nodes = {}
    for sheet in graph["sheets"]:
        for n in sheet["nodes"] + sheet["edges"]:
            if "nodeClassID" not in n:
                continue
            cid = n["id"]
            need(cid and cid not in nodes, "元件 ID 为空或重复")
            nodes[cid] = n
    return graph, revision, nodes


def batch(revision, edits):
    return {
        "expected_revision": revision,
        "operations": [
            {"op": "component.set_parameters", "componentId": cid, "parameters": values}
            for cid, values in sorted(edits.items())
        ],
    }


def plan(body, percents, selected=None, options=()):
    graph, rev, nodes = snapshot(body)
    loads = {cid: n["data"] for cid, n in nodes.items() if n["nodeClassID"] == "Load"}
    need(
        loads and all(str(v.get("BoundType")) == "1" for v in loads.values()),
        "须先确认所有汇点的定流量基准，不能使用定压汇点隐藏流量",
    )
    need(
        any(
            n["nodeClassID"] == "Source" and str(n["data"].get("BoundType")) == "0"
            for n in nodes.values()
        ),
        "未找到定压气源，先核对边界",
    )
    base = {cid: v["BoundFlowrate"] for cid, v in sorted(loads.items())}
    need(
        all(finite(q) and q >= 0 for q in base.values()) and sum(base.values()) > 0,
        "基准需求不完整",
    )
    ids = set(selected or loads)
    need(
        ids <= loads.keys() and any(base[c] > 0 for c in ids),
        "目标汇点不存在或指定负荷全为零",
    )
    need(
        all(finite(p) and p > 0 for p in percents)
        and len(set(percents)) == len(percents),
        "增幅应为互异的正百分数",
    )
    scenarios, restore = [], {}

    def append(label, edits):
        need(label and all(s["label"] != label for s in scenarios), "方案名重复")
        demands = dict(base)
        for cid, values in edits.items():
            n = nodes.get(cid)
            need(n and isinstance(values, dict) and values, "缺少明确的元件和参数")
            for k, v in values.items():
                orig = n["data"].get(k)
                need(
                    k in n["data"] and finite(orig) and finite(v) and v != orig,
                    "只预览已存在且改变的数值参数",
                )
                if cid in loads:
                    need(k == "BoundFlowrate" and v >= 0, "负荷方案仅修改标况流量")
                    demands[cid] = v
                elif n["nodeClassID"] == "Source":
                    need(
                        k == "BoundPressure" and str(n["data"]["BoundType"]) == "0",
                        "气源仅允许已启用的定压参数",
                    )
                else:
                    need(
                        n["nodeClassID"] in ("Pipe", "LongPipe")
                        and k == "Diameter"
                        and v > 0,
                        "设备变更须另行核对元件定义",
                    )
                restore.setdefault(cid, {})[k] = orig
        scenarios.append(
            {
                "label": label,
                "demand_Nm3h": demands,
                "total_Nm3h": sum(demands.values()),
                "preview": batch(rev, edits),
            }
        )

    for p in sorted(percents):
        append(
            f"+{p:g}%",
            {
                cid: {"BoundFlowrate": round(base[cid] * (1 + p / 100), 9)}
                for cid in sorted(ids)
                if base[cid] > 0
            },
        )
    for label, edits in options:
        need(isinstance(edits, dict) and edits, "缺少方案参数")
        append(label, edits)
    return {
        "revision": rev,
        "baseline": fingerprint(graph),
        "baseline_Nm3h": base,
        "scenarios": scenarios,
        "restoreValues": restore,
        "scope": "每个预览独立从此基准出发。仅在版本和原值均匹配并获确认后执行。每组验证后撤销本组并复核基准。",
    }


def score(body, job, targets, floor, power_cap=None):
    data = frames(body, job)
    need(
        len(data) == 1 and targets and finite(floor),
        "需要稳态单帧、全部负荷目标和压力下限",
    )
    records = body["items"][0]["data"][0]["data"]
    values = data[0][1]
    ids = {c for c in records if re.fullmatch(r"Load_\d+", c)}
    need(ids <= targets.keys() <= values.keys(), "有遗漏或不存在的负荷 ID")
    rows = {}
    for cid, q in targets.items():
        need(finite(q) and q >= 0, "目标流量无效")
        facts = (
            records[cid]
            .get("context", {})
            .get("strongConstraints", {})
            .get("facts", [])
        )
        active = [
            x
            for x in facts
            if x.get("active") and x.get("mode") in ("pressure", "standardFlow")
        ]
        need(
            len(active) == 1
            and active[0]["mode"] == "standardFlow"
            and active[0].get("physicalQualified") is True,
            "无法确认汇点采用合格的标况定流量边界",
        )
        actual = values[cid]["标况体积流量"]
        p = values[cid]["压力"]
        need(
            finite(actual)
            and finite(p)
            and math.isclose(q, actual, rel_tol=1e-7, abs_tol=1e-5),
            "任务实取流量与方案不一致，不能用错任务比选",
        )
        rows[cid] = [actual, p]
    powers = {
        c: d.get("机组总轴功率", d.get("轴功率"))
        for c, d in values.items()
        if "机组总轴功率" in d or "轴功率" in d
    }
    machines = {c for c in records if "Compressor" in c}
    need(all(finite(v) for v in powers.values()), "功率缺测")
    kw = sum(powers.values()) if powers and machines <= powers.keys() else None
    row = [job, rows, kw]
    return dict(
        snapshotMessageId=body["snapshotMessageId"],
        row=row,
        **evaluate(row, floor, power_cap),
    )


def evaluate(row, floor, power_cap):
    job, loads, kw = row
    need(
        isinstance(job, str)
        and job
        and isinstance(loads, dict)
        and loads
        and finite(floor),
        "缺少任务、压力约束或负荷",
    )
    need(kw is None or finite(kw), "轴功率无效")
    for q, p in loads.values():
        need(finite(q) and q >= 0 and finite(p), "流量或压力无效")
    total = sum(q for q, p in loads.values())
    low = min(p for q, p in loads.values())
    need(power_cap is None or (finite(power_cap) and power_cap >= 0), "功率上限无效")
    flags = [cid for cid, (q, p) in loads.items() if p < floor]
    if power_cap is not None and kw is not None and kw > power_cap:
        flags.append("power_kW")
    status = (
        "unknown"
        if power_cap is not None and kw is None
        else "fail"
        if flags
        else "pass"
    )
    return {
        "job": job,
        "total_Nm3h": total,
        "minimum_MPag": low,
        "margin_kPa": 1000 * (low - floor),
        "lowest": [c for c, (_, p) in loads.items() if p == low],
        "violations": flags,
        "shaft_kW": kw,
        "status": status,
    }


def compare(rows, floor, power_cap=None, report=False, sweep=False):
    need(len(rows) >= 2, "至少需要基准和一个不同任务")
    cases = [evaluate(row, floor, power_cap) for row in rows]
    need(len({c["job"] for c in cases}) == len(cases), "禁止重复使用同一任务")
    need(
        all(row[1].keys() == rows[0][1].keys() for row in rows),
        "各方案的测点集合必须相同",
    )
    base = cases[0]["total_Nm3h"]
    need(base > 0, "基准流量须为正")
    feasible = [c for c in cases if c["status"] == "pass"]
    best = max((c["total_Nm3h"] for c in feasible), default=None)
    # A search interval requires a feasible baseline and an ordered, same-mix series.
    same_mix = all(
        all(
            math.isclose(
                q * base,
                rows[0][1][cid][0] * c["total_Nm3h"],
                rel_tol=1e-6,
                abs_tol=1e-6,
            )
            for cid, (q, p) in row[1].items()
        )
        for row, c in zip(rows, cases)
    )
    ordered = sorted(cases, key=lambda c: c["total_Nm3h"])
    by_job = {job: loads for job, loads, _ in rows}
    amounts = [c["total_Nm3h"] for c in ordered]
    can_bracket = (
        sweep
        and cases[0]["status"] == "pass"
        and amounts[0] == base
        and len(set(amounts)) == len(amounts)
        and same_mix
        and all(c["status"] != "unknown" for c in cases)
        and (
            power_cap is None
            or all(
                a["shaft_kW"] <= b["shaft_kW"] + 1e-8
                for a, b in itertools.pairwise(ordered)
            )
        )
        and all(
            by_job[a["job"]][cid][1] >= by_job[b["job"]][cid][1] - 1e-8
            for a, b in itertools.pairwise(ordered)
            for cid in rows[0][1]
        )
        and all(c["total_Nm3h"] > best for c in cases if c["status"] == "fail")
    )
    upper = next((c["total_Nm3h"] for c in ordered if c["status"] == "fail"), None)
    interval = [best, upper] if can_bracket and upper is not None else None
    midpoint = (best + upper) / 2 if interval else None
    if midpoint is not None and not best < midpoint < upper:
        midpoint = None
    finding = (
        "尚无满足所列约束的已测点。"
        if best is None
        else f"已测满足所列约束的最高流量为 {best} Nm³/h。"
    )
    if interval:
        finding += f"已测越限点为 {upper} Nm³/h。"
        if midpoint is not None:
            finding += f"{midpoint} Nm³/h 仅为未试算的建议点。"
    else:
        finding += "现有试验无法给出二分区间。"
    result = {
        "cases": cases,
        "floor_MPag": floor,
        "powerCap_kW": power_cap,
        "bestObserved_Nm3h": best,
        "increase_Nm3h": best - base
        if best is not None and cases[0]["status"] == "pass"
        else None,
        "nextTestInterval_Nm3h": interval,
        "suggested_Nm3h": midpoint,
        "finding": finding,
        "scope": "仅对已测点及所列约束有效。定压气源的隐藏流量参数不能证明供气上限。气源能力未核验。未试算前不可缩小区间或推断精确极限。",
    }
    if report:
        lines = []
        for i, c in enumerate(cases):
            state = {"fail": "不满足", "unknown": "待核实", "pass": "满足"}[c["status"]]
            lines.append(
                f"{'基准' if i == 0 else f'方案 {i}'}    {state}    {c['total_Nm3h']:,.5g} Nm³/h    "
                f"最低表压 {c['minimum_MPag']:.7f} MPa(g)    裕量 {c['margin_kPa']:.4f} kPa"
            )
            lines.append(f"最低点 {', '.join(c['lowest'])}    任务 {c['job']}")
            if c["shaft_kW"] is not None:
                lines.append(f"可核实轴功率合计 {c['shaft_kW']:,.3f} kW")
        plots = (
            [
                (
                    amounts,
                    [c["minimum_MPag"] for c in ordered],
                    "Demand (Nm³/h)",
                    "Min pressure (MPag)",
                    floor,
                )
            ]
            if can_bracket
            else []
        )
        scope = [
            f"统一下限 {floor:g} MPa(g)"
            + (f"    轴功率上限 {power_cap:g} kW" if power_cap is not None else ""),
            finding,
        ]
        if result["increase_Nm3h"] is not None:
            scope.append(f"与基准相比，已测可行增量为 {best - base:g} Nm³/h。")
        document(
            "capacity.docx",
            "输气能力与方案比选",
            [("试验范围", scope), ("各组实测", lines), ("限制", [result["scope"]])],
            plots,
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("plan")
    p.add_argument("input")
    p.add_argument("--pct", type=float, nargs="+", default=[])
    p.add_argument("--load", action="append")
    p.add_argument("--option", nargs=2, action="append", default=[])
    v = sub.add_parser("verify")
    v.add_argument("input")
    v.add_argument("digest")
    s = sub.add_parser("score")
    s.add_argument("input")
    s.add_argument("job")
    s.add_argument("--expect", nargs=2, action="append", required=True)
    c = sub.add_parser("compare")
    c.add_argument("--row", action="append", required=True)
    c.add_argument("--sweep", action="store_true")
    c.add_argument("--report", action="store_true")
    for cmd in (s, c):
        cmd.add_argument("--floor", type=float, required=True)
        cmd.add_argument("--power-cap", type=float)
    a = parser.parse_args()
    if a.mode == "plan":
        return plan(
            read(a.input), a.pct, a.load, [(k, json.loads(v)) for k, v in a.option]
        )
    if a.mode == "verify":
        graph, rev, _ = snapshot(read(a.input))
        return {
            "revision": rev,
            "restored": fingerprint(graph) == a.digest,
            "actual": fingerprint(graph),
        }
    if a.mode == "score":
        targets = {k: float(v) for k, v in a.expect}
        need(len(targets) == len(a.expect), "重复汇点")
        return score(read(a.input), a.job, targets, a.floor, a.power_cap)
    return compare(
        [json.loads(r) for r in a.row], a.floor, a.power_cap, a.report, a.sweep
    )


if __name__ == "__main__":
    sys.exit(output(main))
