"""Analyze measured biptGps outputs only. No platform writes or solver calls."""

import argparse
import itertools
import math
import re
import sys

from evidence import document, finite, frames, full, need, output, read


def stats(t, y, floor=None):
    need(t and len(t) == len(y) and all(map(finite, y)), "样本非数值或缺失")
    lo, hi = min(y), max(y)
    result = {
        "first": y[0],
        "last": y[-1],
        "minimum": lo,
        "minAt_s": t[y.index(lo)],
        "maximum": hi,
        "maxAt_s": t[y.index(hi)],
        "delta": y[-1] - y[0],
    }
    changes = [
        i
        for i in range(1, len(y))
        if not math.isclose(y[i - 1], y[i], rel_tol=1e-9, abs_tol=1e-9)
    ]
    turns = [
        t[a]
        for a, b in itertools.pairwise(changes)
        if (y[a] > y[a - 1]) != (y[b] > y[b - 1])
    ]
    result.update(
        firstChangeBracket_s=t[changes[0] - 1 : changes[0] + 1] if changes else [],
        turnCount=len(turns),
        firstTurns_s=turns[:6],
    )
    if floor is not None:
        need(finite(floor), "压力下限无效")
        spans = []
        for i, v in enumerate(y):
            if v < floor:
                if i == 0 or y[i - 1] >= floor:
                    spans.append(
                        {
                            "firstBelow_s": t[i],
                            "lastBelow_s": t[i],
                            "prior_s": t[i - 1] if i else None,
                            "recoveredAt_s": None,
                        }
                    )
                spans[-1]["lastBelow_s"] = t[i]
            elif i and y[i - 1] < floor:
                spans[-1]["recoveredAt_s"] = t[i]
        result.update(
            floor_MPag=floor,
            margin_kPa=(lo - floor) * 1000,
            belowSamples=sum(v < floor for v in y),
            episodeCount=len(spans),
            firstEpisodes=spans[:5],
        )
    return result


def scalar(body, job, key):
    points, meta, unit = [], {}, None
    for m in full(body, job, key):
        need(m["type"] == "plot", "需要时间曲线")
        d = m["data"]
        meta.update({k: d[k] for k in ("series", "xAxis", "yAxis") if k in d})
        need(
            len(d["dataset"]) == len(meta.get("series", [])) == 1
            and meta["xAxis"]["type"] == "time"
            and meta["series"][0]["encode"] == {"x": 0, "y": 1},
            "缺少首批时间轴定义或有多条序列，不能混合统计",
        )
        u = meta["yAxis"]["name"]
        need(u and unit in (None, u), "单位缺失或发生变化")
        unit = u
        for x, y in d["dataset"][0]["source"]:
            need(
                finite(x) and finite(y) and (not points or x > points[-1][0]),
                "样本缺失、重复或倒序",
            )
            points.append((x, y))
    need(points, "无有效点")
    return points, unit


def role(cid, kind):
    return re.fullmatch(kind + r"_\d+", cid) is not None


def analyze(
    body,
    job,
    floor=None,
    key="inspect",
    loads=None,
    sources=None,
    limits=(),
    report=False,
):
    limits = dict(limits)
    result = {
        "jobId": job,
        "key": key,
        "snapshotMessageId": body.get("snapshotMessageId"),
    }
    notes = [
        "统计限于接收的样本，时刻为相对首样本的秒数。未对样本间的越限时长或极值插值。"
    ]
    sections, plots = [], []
    if key != "inspect":
        need(not limits and not loads and not sources, "单曲线只接受统一下限")
        data, unit = scalar(body, job, key)
        need(floor is None or unit in ("MPag", "MPa(g)"), "下限仅用于 MPag 表压曲线")
        t = [(x - data[0][0]) / 1000 for x, _ in data]
        s = stats(t, [v for _, v in data], floor)
        if report and len(t) > 1:
            plots.append((t, [v for _, v in data], "Time (s)", unit, floor))
        result.update(unit=unit, series=s)
        sections.append(
            (
                "测点与范围",
                [
                    f"{key}   {unit}   首值 {s['first']:.7g}   末值 {s['last']:.7g}",
                    f"最低 {s['minimum']:.7g}（{s['minAt_s']:g} s）   最高 {s['maximum']:.7g}（{s['maxAt_s']:g} s）",
                ],
            )
        )
        if floor is not None:
            sections[-1][1].append(
                f"下限 {floor:g} MPa(g)    最小裕量 {s['margin_kPa']:.4f} kPa    低于下限 {s['belowSamples']} 点"
            )
    else:
        data = frames(body, job)
        t = [(x - data[0][0]) / 1000 for x, _ in data]
        ids = sorted(data[0][1])
        loads = loads or [c for c in ids if role(c, "Load")]
        sources = sources or [c for c in ids if role(c, "Source")]
        need(
            set(loads + sources) <= set(ids)
            and len(set(loads + sources)) == len(loads + sources),
            "供需测点重复、冲突或缺失",
        )
        need(set(limits) <= set(loads) and (floor is None or loads), "未找到目标汇点")

        def has(cid, k):
            return all(finite(d[cid].get(k)) for _, d in data)

        def values(cid, k):
            need(has(cid, k), f"{cid} 缺少 {k} 的有效样本")
            return [d[cid][k] for _, d in data]

        def total(cids, k):
            return [math.fsum(row) for row in zip(*(values(c, k) for c in cids))]

        def integral(y):
            return sum(
                (a + b) * (v - u) / 7200 for u, v, a, b in zip(t, t[1:], y, y[1:])
            )

        if sources and loads:
            qin, qout = (total(cids, "标况体积流量") for cids in (sources, loads))
            net = [a - b for a, b in zip(qin, qout)]
            result["balance"] = {
                "sourceIds": sources,
                "loadIds": loads,
                "supply_Nm3h": stats(t, qin),
                "demand_Nm3h": stats(t, qout),
                "netEnd_Nm3h": net[-1],
                "trapezoidNet_Nm3": integral(net) if len(t) > 1 else None,
            }
            sections.append(
                (
                    "末帧标况流量",
                    [
                        f"供气 {qin[-1]:,.4f}    取气 {qout[-1]:,.4f}    供减取 {net[-1]:,.4f} Nm³/h"
                    ],
                )
            )
            notes.append(
                "供减取只覆盖列出的边界。定流量边界满足不能证明实际交付。仅凭供取差不能认定或排除实际缺供，也不能量化管存变化。"
            )
        detail, lines, equipment, inventory, powers, drops = [], [], [], [], [], []
        for c in loads:
            p = stats(t, values(c, "压力"), limits.get(c, floor))
            q = stats(t, values(c, "标况体积流量"))
            detail.append({"id": c, "pressure_MPag": p, "flow_Nm3h": q})
            suffix = (
                f"   下限 {p['floor_MPag']:g}   最小裕量 {p['margin_kPa']:.4f} kPa   低于下限 {p['belowSamples']} 点"
                if "margin_kPa" in p
                else ""
            )
            lines.append(
                f"{c}   最低 {p['minimum']:.7f} MPa(g) @ {p['minAt_s']:g} s   期末 {p['last']:.7f} MPa(g){suffix}"
            )
            if q["firstChangeBracket_s"]:
                lines.append(
                    f"标况流量由 {q['first']:,.6g} 变至期末 {q['last']:,.6g} Nm³/h，首次变化样本 {q['firstChangeBracket_s'][1]:g} s"
                )
            for span in p.get("firstEpisodes", []):
                end = span["recoveredAt_s"]
                recovery = (
                    "截至末样本未见恢复" if end is None else f"首次恢复样本 {end:g} s"
                )
                prior = span["prior_s"]
                prefix = (
                    "首样本已低压" if prior is None else f"前一达标样本 {prior:g} s"
                )
                lines.append(
                    f"{prefix}，低压样本 {span['firstBelow_s']:g} 至 {span['lastBelow_s']:g} s，{recovery}"
                )
            if p.get("episodeCount", 0) > 5:
                lines.append(f"低压共 {p['episodeCount']} 段，仅列前 5 段。")

        def rank(d):
            return d["pressure_MPag"].get("margin_kPa", float("inf"))

        detail.sort(key=lambda d: (rank(d), d["pressure_MPag"]["minimum"]))
        result.update(
            loadCount=len(detail),
            loads=detail[:12],
            omittedLoads=max(0, len(detail) - 12),
            violatingLoads=sum(rank(d) < 0 for d in detail),
        )
        if report and detail and len(t) > 1:
            cid = detail[0]["id"]
            plots = [
                (
                    t,
                    values(cid, "压力"),
                    "Time (s)",
                    "Pressure (MPag)",
                    limits.get(cid, floor),
                ),
                (t, values(cid, "标况体积流量"), "Time (s)", "Flow (Nm³/h)", None),
            ]

        if lines:
            sections.append(("末端压力与约束", lines))
        for c in ids:
            d = {"id": c}
            if has(c, "压降"):
                drop = values(c, "压降")
                i = max(range(len(t)), key=lambda i: abs(drop[i]))
                drops.append(
                    {
                        "id": c,
                        "peakSigned_kPa": drop[i],
                        "at_s": t[i],
                        "end_kPa": drop[-1],
                    }
                )
            if has(c, "轴功率"):
                powers.append(c)
                d["shaft_kW"] = stats(t, values(c, "轴功率"))
                if has(c, "压比"):
                    d["ratio"] = stats(t, values(c, "压比"))
            if has(c, "设定压力") and has(c, "出口压力"):
                d["outletMinusSet_kPa"] = stats(
                    t,
                    [
                        (a - b) * 1000
                        for a, b in zip(values(c, "出口压力"), values(c, "设定压力"))
                    ],
                )
            if has(c, "标况管存"):
                inventory.append(c)
            if has(c, "储罐容量"):
                d["tank_Nm3"] = stats(t, values(c, "储罐容量"))
            if len(d) > 1:
                equipment.append(d)
        drops.sort(key=lambda d: -abs(d["peakSigned_kPa"]))
        result.update(
            pressureDrops=drops[:10],
            devices=equipment[:10],
            omittedDevices=max(0, len(equipment) - 10),
            omittedDrops=max(0, len(drops) - 10),
        )
        if powers:
            result["observedShaft_kW"] = stats(t, total(powers, "轴功率"))
            result["powerIds"] = powers
        if inventory:
            result["observedInventory_Nm3"] = stats(t, total(inventory, "标况管存"))
            result["inventoryIds"] = inventory
        else:
            notes.append("缺少直接标况管存监测值，管存变化未验证。")
        extra = [
            f"{d['id']}   最大绝对压降处的有符号值 {d['peakSigned_kPa']:.4f} kPa @ {d['at_s']:g} s"
            for d in drops
        ]
        for d in equipment:
            for field, s in d.items():
                if field != "id":
                    extra.append(
                        f"{d['id']}   {field}   最低 {s['minimum']:.6g}   最高 {s['maximum']:.6g}   期末 {s['last']:.6g}"
                    )
        if inventory:
            extra.append(
                f"有监测值的管段合计标况管存变化 {result['observedInventory_Nm3']['delta']:.5f} Nm³"
            )
        if extra:
            sections.append(("管段与设备", extra))
        notes.append(
            "压降排名不能证明瓶颈。定压测点不能用于独立验证压力。阀门须核实控制模式与限幅。"
        )
    result.update(
        samples=len(t), startMs=data[0][0], endMs=data[-1][0], span_s=t[-1], scope=notes
    )
    if report:
        if plots and key == "inspect":
            sections.insert(
                0, ("图示对象", [f"{detail[0]['id']}   上图为表压，下图为标况流量。"])
            )
        document(
            "operations.docx",
            "气体管网运行分析",
            [
                (
                    "任务与采样",
                    [
                        f"任务 {job}",
                        f"{key}   快照 {result['snapshotMessageId']}   {len(t)} 个样本   跨度 {t[-1]:g} s",
                    ],
                )
            ]
            + sections
            + [("证据范围", notes)],
            plots,
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("job")
    parser.add_argument("--key", default="inspect")
    parser.add_argument("--floor", type=float)
    parser.add_argument("--limit", nargs=2, action="append", default=[])
    parser.add_argument("--load", action="append")
    parser.add_argument("--source", action="append")
    parser.add_argument("--report", action="store_true")
    a = parser.parse_args()
    limits = {k: float(v) for k, v in a.limit}
    need(len(limits) == len(a.limit), "下限重复")
    return analyze(
        read(a.input), a.job, a.floor, a.key, a.load, a.source, limits, a.report
    )


if __name__ == "__main__":
    sys.exit(output(main))
