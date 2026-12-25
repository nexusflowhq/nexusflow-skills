"""Plan, check and compare biptGps station outages and transient load steps offline."""

import argparse
import json
import math
import sys
from datetime import datetime, timedelta, timezone

from evidence import document, finite, frames, need, output, read
from study import batch, fingerprint, snapshot

ROUTES = {"on": "Compression", "isolate": "Isolated", "bypass": "Bypass"}
NAMES = {
    "on": "基准运行",
    "isolate": "停机隔离",
    "bypass": "停机旁通",
    "base": "原计划",
    "boost": "增供方案",
}
FLOW = "标况体积流量"
TIME = "%Y-%m-%d %H:%M:%S"


def compact(obj):
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    need(len(text) <= 2048, "输入超过平台单参数限制，拆分研究范围")
    return text


def item(rev, name, ticket, edits):
    return {
        "case": name,
        "ticket": compact(ticket),
        "preview": batch(rev, edits) if edits else None,
    }


def source_targets(nodes):
    fixed = {}
    for cid, n in nodes.items():
        if n["nodeClassID"] != "Source":
            continue
        d = n["data"]
        need(
            not any(
                d.get(k) for k in ("Events", "SimpleEvents", "CompositionalEvents")
            ),
            "气源事件需要另外核查，不能视作恒定边界",
        )
        if str(d["BoundType"]) == "0":
            fixed[cid] = d["BoundPressure"]
    return fixed


def outage(body, units, routes, enable=False):
    g, rev, nodes = snapshot(body)
    need(
        units
        and len(set(units)) == len(units)
        and routes
        and len(set(routes)) == len(routes),
        "缺少或重复选择机组或流路",
    )
    loads = {}
    for cid, n in nodes.items():
        if n["nodeClassID"] != "Load":
            continue
        d = n["data"]
        mode = str(d["BoundType"])
        need(
            mode in ("0", "1") and not d.get("Events"), "仅支持无事件的定压或定流量汇点"
        )
        val = d["BoundPressure"] if mode == "0" else d["BoundFlowrate"]
        need(finite(val) and (mode == "0" or val >= 0), "汇点边界无效")
        loads[cid] = [int(mode), val]
    need(loads, "没有汇点")
    digest = fingerprint(g)

    def case(route, edits):
        bypass = (
            {
                cid: [
                    nodes[cid]["data"]["BypassFullOpenKV"],
                    int(
                        nodes[cid]["data"].get("EnableBypassCheck", "开")
                        in ("开", True)
                    ),
                ]
                for cid in units
            }
            if route == "bypass"
            else {}
        )
        return item(
            rev,
            route,
            [
                "station",
                digest[:12],
                route,
                source_targets(nodes),
                units,
                loads,
                bypass,
            ],
            edits,
        )

    plans = [case("on", {})]
    restore = {}
    for route in routes:
        need(route in ("isolate", "bypass"), "未指定停机后的流路")
        edits = {}
        for cid in units:
            node = nodes[cid]
            d = node["data"]
            need(
                node["nodeClassID"] == "GeneralCompressor"
                and d.get("Status") == "On"
                and str(d.get("ControlMode")) == "0"
                and not d.get("OperatingPlan"),
                "只支持运行中的本地控制通用压缩机，不能覆盖运行计划或信号",
            )
            route_key = "Bypass" if route == "bypass" else "Isolate"
            need(
                d.get("StoppedFlowDisposition") in ("Isolate", "Bypass"), "缺少停机流路"
            )
            params = {"Status": "Off"}
            if route == "bypass":
                kv = d.get("BypassFullOpenKV")
                need(finite(kv) and kv > 0, "无有效旁通 Kv，不自动补设")
                if d.get("EnableBypass") not in ("开", True):
                    need(
                        enable and d.get("EnableBypass") in ("关", False),
                        "原旁通关闭，需确认模拟启用并传 --enable-bypass",
                    )
                    params["EnableBypass"] = (
                        "开" if isinstance(d["EnableBypass"], str) else True
                    )
            if d["StoppedFlowDisposition"] != route_key:
                params["StoppedFlowDisposition"] = route_key
            edits[cid] = params
            restore.setdefault(cid, {}).update({k: d[k] for k in params})
        plans.append(case(route, edits))
    return {
        "revision": rev,
        "baseline": digest,
        "restoreValues": restore,
        "cases": plans,
        "scope": "稳态停机对照。确认机组集合和物理流路，模拟启用旁通只代表假设方案。定压汇点只比较实取，定流量汇点只比较压力。",
    }


def demand(schedule, t):
    return next(q for at, q in reversed(schedule) if t >= at)


def boost(body, load, at, target, floor, until=None, offset=8):
    g, rev, nodes = snapshot(body, "transient")
    require_step = nodes[load]
    d = require_step["data"]
    need(
        require_step["nodeClassID"] == "Load"
        and str(d["BoundType"]) == "1"
        and d.get("RampTime") == 0,
        "仅支持零斜坡的定标况流量负荷",
    )
    start, end = [
        datetime.strptime(g["global"][k], TIME) for k in ("startTime", "endTime")
    ]
    span = int((end - start).total_seconds())
    need(
        0 < at < span and finite(floor) and finite(target) and finite(offset),
        "阶跃时刻或目标无效",
    )
    epoch = int(
        start.replace(tzinfo=timezone(timedelta(hours=offset))).timestamp() * 1000
    )
    events = d["Events"]
    q0 = d["BoundFlowrate"]
    need(isinstance(events, list) and finite(q0) and q0 >= 0, "初始负荷或事件表无效")
    old = [[0, q0]]
    for i, (stamp, mode, q) in enumerate(events):
        t = int((datetime.strptime(stamp, TIME) - start).total_seconds())
        need(
            str(mode) == "1" and finite(q) and q >= 0 and 0 <= t < span,
            "不支持变边界、无效或窗外事件",
        )
        if i == 0 and t == 0:
            need(q == q0, "首事件与初始值冲突")
            continue
        need(t > old[-1][0], "事件重复或乱序")
        old.append([t, q])
    next_time = next((t for t, _ in old if t > at), span)
    stop = until if until is not None else next_time
    origin = demand(old, at)
    need(
        at < stop <= next_time and target > origin,
        "目标须高于同期原值，增供窗口不得覆盖后续事件",
    )
    new = dict(old)
    new[at] = target
    if stop < next_time:
        new[stop] = origin
    newrows = [[t, q] for t, q in sorted(new.items())]
    # Preserve all original cells outside the edited window, including the presence of an initial row.
    edits = {datetime.strptime(row[0], TIME): list(row) for row in events}
    at_time = start + timedelta(seconds=at)
    edits[at_time] = [
        at_time.strftime(TIME),
        edits.get(at_time, [None, "1"])[1],
        target,
    ]
    if stop < next_time:
        t = start + timedelta(seconds=stop)
        edits[t] = [t.strftime(TIME), "1", origin]
    table = [edits[t] for t in sorted(edits)]
    digest = fingerprint(g)

    def case(name, series, patch):
        return item(
            rev,
            name,
            [
                "step",
                digest[:12],
                name,
                source_targets(nodes),
                load,
                epoch,
                span,
                at,
                stop,
                floor,
                series,
            ],
            patch,
        )

    return {
        "baseline": digest,
        "revision": rev,
        "restoreValues": {load: {"Events": events}},
        "cases": [
            case("base", old, {}),
            case("boost", newrows, {load: {"Events": table}}),
        ],
        "window_s": [at, stop],
        "baselineAt_Nm3h": origin,
        "scheduledExtra_Nm3": (target - origin) * (stop - at) / 3600,
        "scope": "仅评估目标负荷，按原计划同窗计算增量。定流量边界不证明实际交付。",
    }


def measured(rec, mode, target):
    facts = rec["context"]["strongConstraints"]["facts"]
    active = [
        x
        for x in facts
        if x.get("active") and x.get("mode") in ("pressure", "standardFlow")
    ]
    need(
        len(active) == 1
        and active[0]["mode"] == ("standardFlow" if mode else "pressure")
        and active[0].get("physicalQualified") is True,
        "实际边界模式或强约束不合格",
    )
    v = rec["monitor"]["data"]
    q, p = v[FLOW], v["压力"]
    need(
        finite(p)
        and finite(q)
        and finite(target)
        and math.isclose(
            q if mode else p, target, rel_tol=1e-7, abs_tol=1e-5 if mode else 1e-7
        ),
        "实际压力或流量与计划不符",
    )
    return q, p


def station_check(records, route, units, loads, bypass):
    need(route in ROUTES and units and loads, "缺少站场或汇点")
    machines = {}
    for cid in units:
        rec = records[cid]
        d, ctx = rec["monitor"]["data"], rec["context"]
        need(
            ctx["hydraulicOperatingMode"] == ROUTES[route],
            "实际流路与方案不一致，须查止回、限幅或保护",
        )
        running = route == "on"
        n = d["实际投入台数"]
        kw = d["机组总轴功率"]
        cq, bq, pq, total = [
            d[k]
            for k in (
                "压缩支路标况流量",
                "旁通支路标况流量",
                "零压头主流道标况流量",
                "机组总标准体积流量",
            )
        ]
        need(
            all(finite(x) for x in [n, kw, cq, bq, pq, total])
            and math.isclose(total, cq + bq + pq, abs_tol=1e-5, rel_tol=1e-7)
            and abs(pq) < 1e-5,
            "支路流量或功率证据不完整",
        )
        if running:
            need(
                ctx["status"] == 1 and n > 0 and cq > 0 and abs(bq) < 1e-5 and kw > 0,
                "未证实基准机组正在压缩",
            )
        else:
            need(
                ctx["status"] == 0
                and ctx["operatingStatus"] == "Off"
                and ctx["stopCause"] == "CommandStopped"
                and n == 0
                and abs(kw) < 1e-6
                and abs(cq) < 1e-5,
                "缺少主动停机证据",
            )
            need(route == "bypass" or abs(bq) < 1e-5, "隔离仍有旁通流量")
            if route == "bypass":
                kv, check_required = bypass[cid]
                need(
                    ctx.get("bypassFullOpenCapacity") == kv and kv > 0,
                    "旁通 Kv 与试验条件不一致",
                )
                need(
                    ctx.get("bypassCheckStatus")
                    == ("Open" if check_required else "Disabled")
                    and bq > 1e-5,
                    "旁通未证实正向通流或止回状态不符",
                )
        machines[cid] = [n, kw, cq, bq]
    endpoints = {
        cid: [mode, *measured(records[cid], mode, val)]
        for cid, (mode, val) in loads.items()
    }
    return [machines, endpoints]


def step_check(rows, load, epoch, span, at, stop, floor, series, trace, job):
    need(
        0 < at < stop <= span and finite(floor) and series and series[0][0] == 0,
        "窗口不合法",
    )
    times = [(r["timeStamp"] - epoch) / 1000 for r in rows]
    need(
        len(times) > 1 and times[0] == 0 and times[-1] == span,
        "请核对起止时刻、时区与完整仿真时长",
    )
    need(
        all(
            any(t <= x < right for x in times)
            for (t, _), (right, _) in zip(series, series[1:] + [[span, 0]])
        ),
        "某段事件没有监测样本",
    )
    actual = [
        measured(r["data"][load], 1, demand(series, t)) for r, t in zip(rows, times)
    ]
    flow, p = zip(*actual)
    first = next((i for i, t in enumerate(times) if at <= t < stop), None)
    need(first is not None, "增供窗口无样本")
    bad = [i for i, v in enumerate(p) if v < floor]
    starts = [i for i in bad if i == 0 or p[i - 1] >= floor]
    last = bad[-1] if bad else None
    recovery = times[last + 1] if bad and last + 1 < len(times) else None
    low = min(p)
    if trace:
        document(
            "trace.docx",
            "瞬态增供时序复核",
            [
                (
                    "测点与采样",
                    [
                        f"任务 {job}",
                        f"{load}   {len(times)} 帧   0 至 {span} s   试验下限 {floor} MPa(g)",
                    ],
                ),
                (
                    "样本统计",
                    [
                        f"最低 {low:.7f} MPa(g)，出现于 {times[p.index(low)]:g} s。低压 {len(bad)} 帧，分为 {len(starts)} 段。",
                        "按实测时刻绘制。未对越限时长插值。",
                    ],
                ),
            ],
            [
                (times, p, "Time (s)", "Pressure (MPag)", floor),
                (times, flow, "Time (s)", "Load (Nm³/h)", None),
            ],
        )
    return [
        load,
        epoch,
        span,
        at,
        stop,
        floor,
        series,
        len(times),
        times[first],
        flow[first],
        low,
        times[p.index(low)],
        p[-1],
        len(bad),
        len(starts),
        times[bad[0] - 1] if bad and bad[0] else None,
        times[bad[0]] if bad else None,
        recovery,
    ]


def check(body, job, ticket, trace=False):
    frames(body, job)
    rows = [r for m in body["items"] for r in m["data"]]
    kind, ref, name, sources, *args = ticket
    for r in rows:
        for cid, target in sources.items():
            measured(r["data"][cid], 0, target)
    if kind == "station":
        need(len(rows) == 1 and not trace, "停机对照需要稳态单帧")
        details = station_check(rows[0]["data"], name, *args)
        summary = "机组各列为实际投入台数、整组轴功率 kW、压缩及旁通流量 Nm³/h。汇点各列为模式 0 定压或 1 定流量、实取 Nm³/h、表压 MPa(g)。"
    else:
        need(kind == "step" and name in ("base", "boost"), "方案标识无效")
        details = step_check(rows, *args, trace, job)
        summary = step_summary(details)
    record = [kind, ref, name, job, details]
    return {
        "row": compact([*record, fingerprint(record)[:12]]),
        "case": NAMES[name],
        "snapshotMessageId": body["snapshotMessageId"],
        "observed": summary,
    }


def step_summary(values):
    (
        load,
        _epoch,
        _span,
        at,
        stop,
        floor,
        _series,
        count,
        first,
        q,
        low,
        tmin,
        end,
        bad,
        runs,
        prev,
        below,
        recovery,
    ) = values
    need(
        finite(low)
        and finite(q)
        and count > 1
        and 0 <= bad <= count
        and (bad > 0) == (low < floor),
        "样本统计错误",
    )
    return {
        "load": load,
        "samples": count,
        "window_s": [at, stop],
        "observedAt_s": first,
        "flow_Nm3h": q,
        "minimum_MPag": low,
        "at_s": tmin,
        "end_MPag": end,
        "margin_kPa": (low - floor) * 1000,
        "lowSamples": bad,
        "episodes": runs,
        "prior_s": prev,
        "firstLow_s": below,
        "recoveredAfterLastLow_s": recovery,
        "pass": bad == 0,
    }


def station_compare(records, floor):
    need(records[0][2] == "on" and (floor is None or finite(floor)), "基准运行必须在前")
    base, loads = records[0][4]
    need(
        any(not v[0] for v in loads.values()) or floor is not None,
        "纯定流量网络需指定压力下限",
    )
    fixed = any(v[0] for v in loads.values())
    need(not fixed or floor is not None, "含定流量汇点，须传 --floor")
    data = []
    lines = []
    for _, _, name, job, (units, points) in records:
        need(
            name in ROUTES
            and units.keys() == base.keys()
            and points.keys() == loads.keys(),
            "站场或汇点不同",
        )
        kw = sum(u[1] for u in units.values())
        changes = {}
        lines.append(f"{NAMES[name]}    任务 {job}")
        for cid, (n, power, compression, bypass) in units.items():
            lines.append(
                f"{cid}    {n:g} 台投入    轴功率 {power:,.3f} kW    压缩 {compression:,.2f}    旁通 {bypass:,.2f} Nm³/h"
            )
        for cid, (mode, q, p) in points.items():
            m, bq, bp = loads[cid]
            need(
                mode == m
                and math.isclose(
                    q if mode else p, bq if mode else bp, rel_tol=1e-6, abs_tol=1e-5
                ),
                "边界条件已改变",
            )
            if mode == 0:
                changes[cid] = {
                    "fixed_MPag": p,
                    "flow_Nm3h": q,
                    "delta_Nm3h": q - bq,
                    "retainedPct": 100 * q / bq if bq > 0 and q >= 0 else None,
                }
                lines.append(
                    f"{cid}    定压 {p:g} MPa(g)    实取 {q:,.3f} Nm³/h    较基准 {q - bq:+,.3f} Nm³/h"
                )
            else:
                changes[cid] = {
                    "fixed_Nm3h": q,
                    "pressure_MPag": p,
                    "delta_kPa": 1000 * (p - bp),
                    "margin_kPa": 1000 * (p - floor),
                    "pass": p >= floor,
                }
                lines.append(
                    f"{cid}    定流量 {q:g} Nm³/h    表压 {p:.6f} MPa(g)    裕量 {1000 * (p - floor):+.3f} kPa"
                )
        data.append(
            {
                "case": name,
                "route": ROUTES[name],
                "job": job,
                "selectedShaft_kW": kw,
                "endpoints": changes,
            }
        )
    note = "仅为所选机组稳态对照。定压端比较输量，压力来自设定。定流量端比较压力。停机不等于管网断供，未核验气源能力。旁通只代表模型配置或假设。"
    header = [
        "   ".join(f"{i + 1}  {NAMES[c['case']]}" for i, c in enumerate(data)),
        "仅比较所选机组总轴功率。",
    ]
    if fixed:
        header.append(f"定流量汇点表压下限 {floor} MPa(g)")
    return data, header, lines, note


def step_compare(records):
    need([r[2] for r in records] == ["base", "boost"], "按原计划、增供顺序输入两组")
    old, new = [r[4] for r in records]
    need(old[:6] == new[:6], "时窗、测点或压力下限不一致")
    load, _epoch, span, at, stop, floor = old[:6]
    for t in sorted({0, at, stop, *[x[0] for x in old[6] + new[6]]}):
        if t >= span:
            continue
        delta = demand(new[6], t) - demand(old[6], t)
        need(
            delta > 0 if at <= t < stop else delta == 0, "非目标窗口发生改变或没有增供"
        )
    extra = demand(new[6], at) - demand(old[6], at)
    data = []
    lines = []
    for _, _, name, job, v in records:
        s = step_summary(v)
        data.append({"case": name, "job": job, **s})
        state = "全部样本达标" if s["pass"] else "出现低压"
        lines.extend(
            [
                f"{NAMES[name]}    {state}    任务 {job}",
                f"{s['samples']} 帧    窗内首样本 {s['observedAt_s']:g} s    实取 {s['flow_Nm3h']:,.2f} Nm³/h",
                f"最低表压 {s['minimum_MPag']:.7f} MPa(g) @ {s['at_s']:g} s    裕量 {s['margin_kPa']:+.3f} kPa    期末 {s['end_MPag']:.7f} MPa(g)",
            ]
        )
        if not s["pass"]:
            prev = s["prior_s"]
            recovery = s["recoveredAfterLastLow_s"]
            lines.append(
                (f"前一达标样本 {prev:g} s，" if prev is not None else "首样本已低压，")
                + f"首次低压 {s['firstLow_s']:g} s，共 {s['lowSamples']} 帧、{s['episodes']} 段。"
                + (
                    f"最后一段后首次达标 {recovery:g} s。"
                    if recovery is not None
                    else "截至末样本未恢复。"
                )
            )
    overview = [
        f"{load}    全程 {span} s    增供窗口 {at} 至 {stop} s    下限 {floor:g} MPa(g)",
        f"较同期原计划增加 {extra:,.2f} Nm³/h，计划增加 {extra * (stop - at) / 3600:,.2f} Nm³。",
    ]
    note = "仅评价所选负荷的监测样本。计划增量按阶跃时窗计算。定流量边界不能证明实际交付，未插值估算越限时长，不推断全网极限。"
    return data, overview, lines, note


def compare(rows, floor=None, report=False):
    need(len(rows) >= 2, "缺少方案")
    records = []
    for row in rows:
        need(
            isinstance(row, list)
            and len(row) == 6
            and fingerprint(row[:-1])[:12] == row[-1],
            "计分行不完整或被改写，请原样复制 row",
        )
        records.append(row[:-1])
    need(
        len({r[3] for r in records}) == len(rows) == len({r[2] for r in records}),
        "重复任务或工况",
    )
    need(len({(r[0], r[1]) for r in records}) == 1, "不同基准或场景")
    kind = records[0][0]
    if kind == "station":
        data, header, lines, note = station_compare(records, floor)
        title = "压缩站停机与输量对照"
        chart = [
            (
                list(range(1, len(data) + 1)),
                [c["selectedShaft_kW"] for c in data],
                "Case index",
                "Shaft power (kW)",
                None,
            )
        ]
    else:
        need(
            kind == "step" and (floor is None or floor == records[0][4][5]),
            "不支持的场景或压力线不一致",
        )
        data, header, lines, note = step_compare(records)
        title = "瞬态增供与压力复核"
        chart = [
            (
                [c["flow_Nm3h"] for c in data],
                [c["minimum_MPag"] for c in data],
                "Step demand (Nm³/h)",
                "Minimum pressure (MPag)",
                records[0][4][5],
            )
        ]
    if report:
        document(
            "scenario.docx",
            title,
            [("对照条件", header), ("逐组结果", lines), ("适用范围", [note])],
            chart,
        )
    return {"cases": data, "summary": header, "scope": note}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    st = sub.add_parser("outage")
    st.add_argument("--unit", action="append", required=True)
    st.add_argument("--routes", nargs="+", choices=["isolate", "bypass"], required=True)
    st.add_argument("--enable-bypass", action="store_true")
    ramp = sub.add_parser("boost")
    ramp.add_argument("--load", required=True)
    ramp.add_argument("--at", type=int, required=True)
    ramp.add_argument("--target", type=float, required=True)
    ramp.add_argument("--floor", type=float, required=True)
    ramp.add_argument("--until", type=int)
    ramp.add_argument("--utc-offset", type=float, default=8)
    verify = sub.add_parser("verify")
    verify.add_argument("input")
    verify.add_argument("digest")
    score = sub.add_parser("check")
    for cmd in (st, ramp, score):
        cmd.add_argument("input")
    score.add_argument("job")
    score.add_argument("ticket")
    score.add_argument("--trace", action="store_true")
    diff = sub.add_parser("compare")
    diff.add_argument("--row", action="append", required=True)
    diff.add_argument("--floor", type=float)
    diff.add_argument("--report", action="store_true")
    a = parser.parse_args()
    if a.mode == "compare":
        return compare([json.loads(x) for x in a.row], a.floor, a.report)
    body = read(a.input)
    if a.mode == "verify":
        graph, rev, _ = snapshot(body, body["snapshot"]["global"]["simuType"])
        actual = fingerprint(graph)
        return {"restored": actual == a.digest, "revision": rev, "actual": actual}
    if a.mode == "outage":
        return outage(body, a.unit, a.routes, a.enable_bypass)
    if a.mode == "boost":
        return boost(body, a.load, a.at, a.target, a.floor, a.until, a.utc_offset)
    return check(body, a.job, json.loads(a.ticket), a.trace)


if __name__ == "__main__":
    sys.exit(output(main))
