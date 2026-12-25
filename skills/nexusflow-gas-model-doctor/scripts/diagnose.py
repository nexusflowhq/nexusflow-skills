"""Read-only biptGps snapshot checks. No network, solver or state changes."""
import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

TANKS = {"SupplyTank", "StorageTank", "BufferTank", "GasMultiPortTank"}
SINGLE = {"Source", "Load", "SafeValve", "SupplyTank", "StorageTank"}
COMPRESSORS = {"GeneralCompressor", "CentrifugalCompressor", "PistonCompressor"}
DOUBLE = COMPRESSORS | {"Pipe", "LongPipe", "HeatExchanger", "BufferTank", "BlockValve",
                        "CheckValve", "RegulatorValve", "LocalResistance", "ReliefValve"}
ADAPTERS = {"SignalMeasurementAdapter", "SignalActuationAdapter"}
MODES = {"general", "pressure", "capacity", "transient"}
GAS = {"BWRS": ("compositionalGasLib", "Compositional"),
       "AGA8Gross": ("simpleGasLib", "Simple")}


def number(x):
    if isinstance(x, bool):
        return None
    try:
        value = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def instant(s):
    try:
        when = datetime.fromisoformat(str(s))
        return when if when.tzinfo is None else None
    except ValueError:
        return None


def require(condition, why):
    if not condition:
        raise ValueError(why)


def rows(value, field):
    require(isinstance(value, list), field + " 应为数组，检查输入是否完整")
    return value


def unpack(obj):
    require(isinstance(obj, dict) and not obj.get("isError"), "请输入完整快照或成功的 MCP 响应")
    payload = obj.get("structuredContent", obj)
    require(isinstance(payload, dict), "缺少结构化结果")
    require(payload.get("revisionBefore") == payload.get("revisionAfter"),
            "快照版本在读取中改变，重新读取同一草稿")
    snap = payload.get("snapshot", payload)
    require(isinstance(snap, dict) and isinstance(snap.get("global"), dict)
            and isinstance(snap.get("sheets"), list),
            "需要 global 和 sheets。元件分页、任务结果、内核 ele 均不能替代完整快照")
    require(snap.get("schemaVersion", 2) in (2, "2"), "未支持的快照版本，按页面定义人工复核")
    require(snap["global"].get("EOSType") in GAS, "请确认 biptGps 工作台及支持的状态方程 BWRS / AGA8Gross")
    return snap, payload.get("revisionAfter")


class Groups:
    """Connectivity, with path compression. Ports on one device need not be equipressure."""
    def __init__(self):
        self.parent = {}

    def root(self, x):
        p = self.parent
        p.setdefault(x, x)
        while x != p[x]:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def join(self, a, b):
        self.parent[self.root(a)] = self.root(b)


def fluid_ports(node):
    k, d = node["nodeClassID"], node["data"]
    if k in SINGLE:
        return ["0"]
    if k in DOUBLE:
        return ["0", "1"]
    if k == "GasMultiPortTank":
        ports = []
        for key, prefix in (("InletCount", "in"), ("OutletCount", "out")):
            count = number(d.get(key))
            if count is None or not count.is_integer() or not 1 <= count <= 5:
                return []
            ports.extend(prefix + str(i + 1) for i in range(int(count)))
        return ports
    return []


class Doctor:
    def __init__(self, obj, goal, targets):
        snap, self.revision = unpack(obj)
        self.g = snap["global"]
        self.sheets = snap["sheets"]
        require(goal in MODES, "未知分析目标")
        self.goal, self.targets = goal, set(targets)
        self.nodes, self.sheet, self.wires, self.linear = {}, {}, {}, {}
        self.ramping = set()
        self.issues, self.ports, self.active, self.connected = [], {}, {}, set()
        self.pins = Groups()
        self.steady = self.g.get("simuType") == "steady"
        self.library, self.medium = GAS[self.g["EOSType"]]
        self.media = {}
        self.counts = Counter()
        self.networks = []

    def flag(self, level, code, cid, field, evidence, action):
        n = self.nodes.get(cid, {})
        self.issues.append(dict(level=level, code=code, sheet=self.sheet.get(cid), id=cid,
                                label=n.get("label", ""), field=field,
                                evidence=str(evidence)[:360], action=action))

    def collect(self):
        seen = set()
        for sheet in self.sheets:
            require(isinstance(sheet, dict), "图纸无效")
            sid = sheet.get("id")
            require(isinstance(sid, str) and sid, "图纸 ID 缺失")
            require(sid not in seen, f"重复图纸 ID {sid}")
            seen.add(sid)
            for section in ("nodes", "edges"):
                for item in rows(sheet.get(section), section):
                    require(isinstance(item, dict), "缺少图元对象")
                    cid = item.get("id")
                    require(isinstance(cid, str) and cid, "图元 ID 缺失")
                    require(cid not in self.sheet, f"重复图元 ID {cid}，请先通过平台定位并消歧")
                    self.sheet[cid] = sid
                    if section == "edges":
                        if item.get("edgeKind") == "annotation" or item.get("type") == "block-edge":
                            continue
                        if item.get("edgeKind") != "component":
                            self.wires[cid] = item
                            continue
                        self.linear[cid] = item
                    k = item.get("nodeClassID")
                    require(isinstance(k, str) and k, f"{cid} 缺少 nodeClassID")
                    if k.startswith("nexusflow-tool-"):
                        continue
                    require(isinstance(item.get("data"), dict), f"{cid} 缺少参数 data")
                    self.nodes[cid] = item
                    self.ports[cid] = fluid_ports(item)
                    if k == "GasMultiPortTank" and not self.ports[cid]:
                        self.flag("error", "TANK_PORTS", cid, "InletCount/OutletCount",
                                  "进出口数量缺失或超出 1–5", "按设备核对端口数量和既有接线")
        require(not self.targets or self.goal in ("pressure", "capacity"), "仅压力或输量目标可以指定汇点")
        for cid in self.targets:
            require(self.nodes.get(cid, {}).get("nodeClassID") == "Load", f"目标汇点不存在或类型不符：{cid}")
        if not any(self.ports.values()):
            self.flag("review", "NO_FLUID", None, "sheets", "未找到可检查的气路",
                      "空白草稿先明确源、输送路径、用户和边界条件")

    def terminal(self, eid, side, link):
        end = self.wires.get(eid, self.linear.get(eid))[side]
        if not isinstance(end, dict):
            end = {}
        cid, key = end.get("cell"), str(end.get("port", ""))
        if not isinstance(cid, str) or cid == eid or self.sheet.get(cid) != self.sheet[eid]:
            cid = None
        if cid in self.wires and not key and eid in self.wires:
            self.pins.join(link, ("wire", cid))
            return
        if cid not in self.nodes or not key:
            self.flag("error", "TERMINAL", eid, side, end, "检查端点、所属图纸、分支主线及端口")
            return
        self.pins.join(link, ("pin", cid, key))

    def topology(self):
        labels = {}
        for cid, n in self.nodes.items():
            pins = n.get("pinsLabel", {})
            require(isinstance(pins, dict), f"{cid} pinsLabel 应为对象")
            for key, label in pins.items():
                label = str(label or "").strip()
                if label and key != "controlAnchor":
                    pin = ("pin", cid, key)
                    self.pins.join(pin, labels.setdefault(label, pin))
        for eid, wire in self.wires.items():
            for side in ("source", "target"):
                if side not in wire:
                    self.flag("error", "TERMINAL", eid, side, "缺少端点", "检查分支主线和两端端口")
                else:
                    self.terminal(eid, side, ("wire", eid))
        for cid, edge in self.linear.items():
            if len(self.ports[cid]) != 2:
                self.flag("review", "LINEAR", cid, "edgeKind", "未识别的线型元件", "用平台定义核对端点")
                continue
            for key, side in zip(self.ports[cid], ("source", "target")):
                if side in edge:
                    self.terminal(cid, side, ("pin", cid, key))
        junctions = defaultdict(list)
        for token in list(self.pins.parent):
            if token[0] == "pin":
                junctions[self.pins.root(token)].append(token[1:])
        for eid in self.wires:
            if self.pins.root(("wire", eid)) not in junctions:
                self.flag("error", "EMPTY_WIRE", eid, "source/target", "连线未接入元件", "重新连接到有效端口")
        networks = Groups()
        for cid, ports in self.ports.items():
            if ports:
                networks.root(cid)
        for pins in junctions.values():
            fluid = []
            for cid, key in pins:
                k = self.nodes[cid]["nodeClassID"]
                if key in self.ports[cid]:
                    fluid.append(cid)
                elif k in SINGLE | DOUBLE | TANKS:
                    self.flag("review", "PORT_KEY", cid, key, "端口不在已识别的流体端口中",
                              "查当前元件定义，排除失效端口或旧版接线")
                if len(pins) > 1:
                    self.connected.add((cid, key))
            if fluid and len(fluid) != len(pins):
                self.flag("review", "MIXED_PORT", fluid[0], "ports", pins[:6],
                          "检查流体与控制端口是否混接，核实未知端口定义")
            for cid in fluid[1:]:
                networks.join(fluid[0], cid)
            fixed = {cid: self.active[cid][1] for cid in fluid if cid not in self.ramping
                     and cid in self.active and self.active[cid][0] == "0" and self.active[cid][1] is not None}
            if fixed and max(fixed.values()) - min(fixed.values()) > 1e-9:
                self.flag("error", "PRESSURE_CONFLICT", next(iter(fixed)), "BoundPressure",
                          f"同一连接节点初始定压不一致 MPa(g) {fixed}", "核对同节点各定压值及连接关系")
        groups = defaultdict(list)
        for cid, ports in self.ports.items():
            if not ports:
                continue
            groups[networks.root(cid)].append(cid)
            unused = [p for p in ports if (cid, p) not in self.connected]
            if unused and self.nodes[cid]["nodeClassID"] != "GasMultiPortTank":
                self.flag("review", "OPEN_PORT", cid, "ports", f"未接入其他端口 {unused}",
                          "核对连线、分支、端口标签及有意保留的断口")
        for ids in groups.values():
            boundary = [i for i in ids if i in self.active]
            anchors = [i for i in boundary if self.active[i][0] == "0"]
            tanks = [i for i in ids if self.nodes[i]["nodeClassID"] in TANKS]
            self.networks.append(dict(first=ids[0], components=len(ids), boundaries=len(boundary),
                                      pressure=anchors, tanks=tanks))
            if not anchors and not tanks:
                self.flag("review", "NO_ANCHOR", ids[0], "BoundType",
                          f"该连通区 {len(ids)} 个设备，初始未发现定压源汇或储罐。边界 {boundary[:8]}",
                          "核实独立压力依据及阀门隔离。查日志是否启用临时数值锚，复核绝对压力和实际取气量")
        if len(groups) > 1:
            self.flag("review", "SEPARATE", None, "sheets", f"识别到 {len(groups)} 个独立流体连通区",
                      "逐区核对边界及分区意图，多图纸注意同名端口关联")

    def globals(self):
        require(self.g.get("simuType") in ("steady", "transient"), "未识别仿真类型，请核对 simuType")
        self.start, self.end = instant(self.g.get("startTime")), instant(self.g.get("endTime"))
        if not self.steady:
            if not self.start or not self.end or self.end <= self.start:
                self.flag("error", "INTERVAL", None, "startTime/endTime", "瞬态起止时间缺失或倒置",
                          "使用工作台日期时间格式，结束晚于开始")
            lo, hi = (number(self.g.get(k)) for k in ("minTimeStep", "maxTimeStep"))
            if lo is not None and hi is not None and not 0 < lo <= hi:
                self.flag("error", "STEP", None, "minTimeStep/maxTimeStep", f"{lo} / {hi} s", "核对步长区间")
        elif self.goal == "transient":
            self.flag("goal", "STEADY_GOAL", None, "simuType", "当前为稳态，无法观察事件的时间响应",
                      "先核对初场，再选择瞬态、起止时间和边界事件")
        for key in ("standardPressure", "gaugeReferencePressure"):
            if (number(self.g.get(key)) or 0) <= 0:
                self.flag("review", "REFERENCE", None, key, f"{self.g.get(key)} kPa(a)",
                          "读取实际参考压力，检查单位及正值")
        for entry in rows(self.g.get(self.library, []), self.library):
            require(isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[0], str), "气体库行格式无效")
            name = entry[0]
            if not name.strip() or name in self.media:
                self.flag("error", "MEDIA_NAME", None, self.library, f"介质空名或重名 {name}",
                          "核对名称及所有使用位置")
            self.media[name] = entry
            if self.medium == "Compositional":
                components = rows(entry[1], self.library)
                require(all(isinstance(p, list) and len(p) >= 2 for p in components), "组分行格式无效")
                values = [number(p[1]) for p in components]
                total = sum(x for x in values if x is not None)
                if (any(x is None or x < 0 or x > 100 for x in values)
                        or len({str(p[0]) for p in components}) != len(values) or abs(total - 100) > 1e-6):
                    self.flag("review", "MIXTURE", None, self.library, f"{name} 组分重复、无效或总和异常，合计 {total:g}%",
                              "对照气质单核对摩尔百分数和重复项，不自动归一化")
            elif len(entry) < 4 or any(number(v) is None for v in entry[1:4]) or (
                    number(entry[1]) <= 0 or not 0 <= number(entry[2]) <= 100 or number(entry[3]) <= 0):
                self.flag("review", "SIMPLE_GAS", None, self.library, name, "核对相对密度、CO₂ 摩尔百分数及高位热值")

    def gas(self, cid, key, value):
        if not isinstance(value, str) or not value or value not in self.media:
            self.flag("review", "MEDIA_REF", cid, key, f"{value!r} 在 {self.library} 无有效匹配",
                      "核对当前状态方程、供气介质名和事件引用，核实面板是否补了默认值")

    def schedule(self, cid, field, events, boundary=False):
        if not events:
            return
        if self.steady:
            self.flag("note", "INACTIVE_PLAN", cid, field, "稳态只用初始条件", "分析计划响应时改用瞬态")
            return
        previous = None
        for index, event in enumerate(rows(events, field)):
            key = f"{field}[{index}]"
            if not isinstance(event, list) or len(event) < (3 if boundary else 2):
                self.flag("error", "EVENT_ROW", cid, key, event, "按当前面板列定义核对事件")
                continue
            at = instant(event[0])
            if not at or (previous and at <= previous):
                self.flag("error", "EVENT_ORDER", cid, key, event[0], "核对时间格式，同一计划的生效时刻须严格递增")
            if at:
                previous = at
                if self.end and at > self.end:
                    self.flag("review", "AFTER_END", cid, key, event[0], "该事件晚于仿真结束，核对试验时窗")
            if boundary:
                self.bound_value(cid, key, str(event[1]), event[2])
                if field != "Events":
                    self.gas(cid, key, event[4] if len(event) > 4 else None)
                if self.start and self.end and at and at <= self.end:
                    if at <= self.start:
                        ramp = number(self.nodes[cid]["data"].get("RampTime")) or 0
                        if str(event[1]) == self.active[cid][0] and (self.start - at).total_seconds() < ramp:
                            self.ramping.add(cid)
                            self.flag("review", "RAMP", cid, key, event[:3],
                                      "起点可能在过渡中，核对轨迹。下列初始目标值并非已测值")
                        else:
                            self.ramping.discard(cid)
                        self.active[cid] = (str(event[1]), number(event[2]))
                    elif str(event[1]) != self.active[cid][0]:
                        self.flag("review", "BOUND_SWITCH", cid, key, event[:3],
                                  "运行中切换边界类型，分段核对定压依据与试验目标")

    def bound_value(self, cid, key, mode, value):
        pressure_ref = number(self.g.get("gaugeReferencePressure"))
        if mode not in ("0", "1") or number(value) is None:
            self.flag("error", "BOUND_VALUE", cid, key, f"类型 {mode}，值 {value}", "选择压力或流量并核对对应数值")
        elif mode == "0" and pressure_ref is not None and number(value) * 1000 + pressure_ref <= 0:
            self.flag("error", "ABS_PRESSURE", cid, key, f"{value} MPa(g) 加参考压 {pressure_ref} kPa 后绝压非正",
                      "核对表压、绝压、参考压力和量纲")

    def boundary(self, cid, k, d):
        mode = str(d.get("BoundType"))
        field = {"0": "BoundPressure", "1": "BoundFlowrate"}.get(mode, "BoundType")
        self.bound_value(cid, field, mode, d.get(field))
        self.active[cid] = mode, number(d.get(field))
        plan = "Events" if k == "Load" else self.medium + "Events"
        self.schedule(cid, plan, d.get(plan), True)
        mode, value = self.active[cid]
        self.counts[k + {"0": "Pressure", "1": "Flow"}.get(mode, "Unknown")] += 1
        if k != "Load" or (self.targets and cid not in self.targets):
            return
        if self.goal == "pressure" and mode == "0":
            self.flag("goal", "FIXED_PRESSURE", cid, "BoundType",
                      f"起始压力目标已给定 {value} MPa(g)，此段不能独立预测该处压力",
                      "确认该点预测标况用气量、参考状态和压力下限，改用流量边界后核对实际取气量与压力")
        if self.goal == "capacity" and mode == "1":
            self.flag("goal", "FIXED_FLOW", cid, "BoundType",
                      f"已指定需求 {value} Nm³/h，单一工况不能给出指定接收压力下可输流量",
                      "确认接收压力后设置压力边界，或另做受约束的逐级增载试算")

    def device(self, cid, n):
        k, d = n["nodeClassID"], n["data"]
        if k in ("Source", "Load"):
            self.boundary(cid, k, d)
        if k == "Source" or k in TANKS:
            key = ("initial" if k == "Source" else "Initial") + self.medium + "Fluid"
            self.gas(cid, key, d.get(key))
        if k in ("LongPipe", "Pipe"):
            long = k == "LongPipe"
            ranges = {"Diameter": (3000, "mm"), "Length": (1000, "km") if long else (100000, "m"),
                      "WallThickness": (200, "mm"), "Roughness": (100, "mm"), "PipeEfficiency": (2, "")}
            for field, (maximum, unit) in ranges.items():
                if field not in ("Diameter", "Length") and field not in d:
                    continue
                v = number(d.get(field))
                zero = field == "Roughness" or (not long and field == "WallThickness")
                if v is None or v > maximum or (v < 0 if zero else v <= 0):
                    self.flag("error", "PIPE_RANGE", cid, field, f"{d.get(field)} {unit}",
                              f"核实实际值及面板范围 {'[' if zero else '('}0, {maximum}] {unit}。短管长度 m，长管 km，内径 mm")
            if not long:
                length, a, b = (number(d.get(key)) for key in ("Length", "InletElevation", "OutletElevation"))
                if None not in (length, a, b) and length > 0 and abs(a - b) > length:
                    self.flag("error", "ELEVATION", cid, "Length", f"高差 {abs(a-b):g} m 大于长度 {length:g} m",
                              "检查端点标高、管长和单位")
            elif d.get("AxialGridMode") == "Manual":
                count = number(d.get("LongPipeCellCount"))
                if count is None or not count.is_integer() or not 1 <= count <= 1000000:
                    self.flag("error", "GRID", cid, "LongPipeCellCount", count, "手动网格须填写 1–1000000 的整数")
        if k in TANKS:
            if (number(d.get("TankVolume")) or 0) <= 0:
                self.flag("review", "VOLUME", cid, "TankVolume", d.get("TankVolume"), "核对有效容积和面板定义")
            lo, p, hi = (number(d.get(x)) for x in ("MinPressure", "InitialPressure", "MaxPressure"))
            if None not in (lo, p, hi) and not lo <= p <= hi:
                self.flag("review", "TANK_LIMIT", cid, "InitialPressure", f"{p} 不在 [{lo}, {hi}] MPa(g)",
                          "核对初始压力和限制，确认是否有意构造保护工况")
        if k == "RegulatorValve":
            model = d.get("CapacityModel")
            if not model or "FullOpenKV" not in d:
                self.flag("review", "CAPACITY_UNCONFIRMED", cid, "CapacityModel/FullOpenKV",
                          "快照未显式给出完整容量参数", "回读当前面板生效值及厂家资料，不据此判定失败或补默认值")
            if "FullOpenKV" in d and (number(d["FullOpenKV"]) or 0) <= 0:
                self.flag("error", "KV", cid, "FullOpenKV", d["FullOpenKV"], "核对全开 Kv，须为正")
            if model == "gas_valve_expansion_choking_v1" and not 0 < (number(d.get("FullOpenXT")) or 0) <= 1:
                self.flag("review", "XT", cid, "FullOpenXT", d.get("FullOpenXT"), "核对临界流模型的全开 xT，范围 (0, 1]")
            if d.get("Status") == "Off":
                self.flag("note", "VALVE_OFF", cid, "Status", "初始关闭", "核对隔离意图和两侧边界")
        if k == "BlockValve":
            if number(d.get("InitialOpening")) == 0:
                self.flag("note", "VALVE_CLOSED", cid, "InitialOpening", "初始开度 0%", "核对关断意图、泄漏及隔离两侧")
            if str(d.get("ControlMode")) == "0":
                self.schedule(cid, "Events", d.get("Events"))
        if k in COMPRESSORS:
            self.compressor(cid, k, d)
        if k in ADAPTERS:
            target = d.get("TargetComponentId")
            actual = self.nodes.get(str(target), {}).get("nodeClassID")
            if not actual or actual != d.get("TargetComponentClass") or d.get("SignalKey") in (None, "", "__UNSELECTED__"):
                self.flag("review", "SIGNAL_TARGET", cid, "TargetComponentId/SignalKey",
                          f"引用 {target}，期望 {d.get('TargetComponentClass')}，实际 {actual}",
                          "按目标 ID、类型和信号键重新核对绑定，不能只看连线或标签")
            elif k == "SignalActuationAdapter" and actual in COMPRESSORS:
                target_data = self.nodes[target]["data"]
                if not self.steady and str(target_data.get("ControlMode")) == "0":
                    self.flag("review", "CONTROL_SOURCE", cid, "TargetComponentId",
                              f"{target} 仍为计划控制", "核对信号控制来源及对应目标")
                signal = str(d.get("SignalKey", ""))
                if ":controlSetpoint:" in signal and signal.rsplit(":", 1)[-1] != target_data.get("ControlTarget"):
                    self.flag("review", "CONTROL_TARGET", cid, "SignalKey",
                              f"{signal} 与 {target} 的 {target_data.get('ControlTarget')} 不匹配",
                              "核对信号目标与机组控制目标")
        if k == "ProcessController":
            if self.steady:
                self.flag("note", "PID_INACTIVE", cid, "simuType", "稳态不执行 PID", "检查控制响应请使用瞬态")
            lo, hi = number(d.get("CVLowerLimit")), number(d.get("CVUpperLimit"))
            if not self.steady and lo is not None and hi is not None and lo > hi:
                self.flag("error", "CV_RANGE", cid, "CVLowerLimit/CVUpperLimit", f"{lo} > {hi}", "核对输出上下限及量纲")
            if not self.steady and d.get("SamplingMode") == "fixedPeriod" and (number(d.get("SamplePeriod")) or 0) <= 0:
                self.flag("review", "PID_PERIOD", cid, "SamplePeriod", d.get("SamplePeriod"), "核对固定采样周期")

    def compressor(self, cid, k, d):
        if d.get("Status") == "Off":
            self.flag("note", "COMPRESSOR_OFF", cid, "Status", "初始停机", "核对停机流路和旁通状态")
        if d.get("ControlTarget") == "Speed":
            speed, limit = number(d.get("SpeedSetpoint")), number(d.get("MaximumSpeedRPM"))
            if speed is not None and limit is not None and speed > limit:
                self.flag("review", "SPEED", cid, "SpeedSetpoint", f"{speed} > {limit} rpm", "核对目标转速、上限和实际限幅")
        if k != "CentrifugalCompressor":
            return
        kind = d.get("HeadMapType", "Polytropic")
        sources = {"PressureRatio": "PressureRatio", "Adiabatic": "AdiabaticHead", "Polytropic": "Head"}
        if kind not in sources:
            self.flag("review", "MAP_TYPE", cid, "HeadMapType", kind, "查当前性能图定义")
            return
        name = sources[kind]
        if d.get(kind + "PerformanceMapDataSource", "CurveLibrary") == "Local":
            key = "Local" + kind + "PerformanceMapPoints"
            found = d.get(key)
        else:
            key = "CurveLibrary" + name + "MapName"
            maps = self.g.get("curveLibrary", {}).get("compressor" + name + "Maps", [])
            found = any(isinstance(row, list) and len(row) > 1 and row[0] == d.get(key) and row[1] for row in maps)
        if not found:
            self.flag("review", "COMPRESSOR_MAP", cid, key, f"{kind} 性能图缺失或引用未命中",
                      "核对本地/数据库来源、图名和工作区，禁止推造性能图")

    def controls(self):
        if self.steady:
            return
        actuators = {str(n["data"].get("TargetComponentId")) for n in self.nodes.values()
                     if n["nodeClassID"] == "SignalActuationAdapter"}
        for cid, n in self.nodes.items():
            k, d = n["nodeClassID"], n["data"]
            required = []
            if k in ADAPTERS:
                required.append("signal")
            if k == "ProcessController":
                required.extend(["pv", "cv"])
                if d.get("SetPointSource") == "External":
                    required.append("sp")
            for key in required:
                if (cid, key) not in self.connected:
                    self.flag("review", "CONTROL_GAP", cid, key, "未找到外部接线",
                              "检查测量仪输出、PV、外部 SP、CV 和执行器信号端口")
            if k in COMPRESSORS | {"BlockValve", "RegulatorValve"} and str(d.get("ControlMode")) == "1" and cid not in actuators:
                self.flag("review", "ACTUATOR", cid, "ControlMode", "信号控制未找到执行器",
                          "核对执行器指向、信号通道和控制来源")

    def flow_step(self, step, changes):
        """Compare an explicit target with one unambiguous, existing load step."""
        cid, timestamp, target = step
        at, flow = instant(timestamp), number(target)
        require(self.goal == "transient" and not self.steady, "核对阶跃需要瞬态模型与 transient 目标")
        require(self.nodes.get(cid, {}).get("nodeClassID") == "Load", "请使用快照中的 Load 元件 ID")
        require(at and self.start and self.end and self.start < at < self.end
                and at.strftime("%Y-%m-%d %H:%M:%S") == timestamp, "阶跃时间须在仿真区间内且精确到秒")
        require(flow is not None and flow >= 0, "请提供非负标况用量")
        data = self.nodes[cid]["data"]
        events = data.get("Events") or []
        matches = [i for i, row in enumerate(events) if isinstance(row, list) and len(row) >= 3
                   and str(row[1]) == "1" and number(row[2]) == flow]
        if len(matches) != 1 or number(data.get("RampTime")) != 0:
            self.flag("review", "STEP_UNRESOLVED", cid, "Events", f"匹配 {len(matches)} 行，过渡时间 {data.get('RampTime')}",
                      "先核对唯一的流量阶跃、时刻和过渡方式，不自动改表")
            return
        i = matches[0]
        row = events[i]
        # Only move a real step between adjacent flow events. Never reorder or overwrite another row.
        prev = events[i-1] if i else None
        following = events[i+1] if i+1 < len(events) else None
        if (any(issue["level"] == "error" for issue in self.issues)
                or prev is None or str(prev[1]) != "1" or number(prev[2]) == flow
                or not self.start < instant(row[0]) < self.end
                or instant(prev[0]) >= at or (following and instant(following[0]) <= at)):
            self.flag("review", "STEP_UNRESOLVED", cid, "Events", row, "核对事件顺序、前一段流量、时窗与错误项")
            return
        if instant(row[0]) != at:
            self.flag("goal", "STEP_TIME", cid, f"Events[{i}][0]", f"{row[0]} → {timestamp}，{flow} Nm³/h",
                      "确认后只改该行时间，保留全部其他行和列。重算回读实际流量与压力曲线")
            changes[cid] = {"Events": [*events[:i], [timestamp, *row[1:]], *events[i+1:]]}

    def run(self, step=None, demands=()):
        self.collect()
        self.globals()
        for cid, node in self.nodes.items():
            self.device(cid, node)
        self.topology()
        self.controls()
        changes = {}
        if step:
            self.flow_step(step, changes)
        for cid, raw in demands:
            flow = number(raw)
            require(self.steady and self.goal == "pressure" and cid not in changes
                    and (not self.targets or cid in self.targets)
                    and self.nodes.get(cid, {}).get("nodeClassID") == "Load"
                    and flow is not None and flow >= 0, "请逐一核对稳态压力目标、汇点 ID 和非负标况用量")
            require(self.active[cid][0] == "0", "仅为当前定压汇点生成改为定流量的预览")
            changes[cid] = {"BoundType": "1", "BoundFlowrate": flow}
        if self.goal in ("pressure", "capacity") and not any(n["nodeClassID"] == "Load" for n in self.nodes.values()):
            self.flag("review", "NO_LOAD", None, "sheets", "未找到目标汇点", "确定评估位置和实际边界")
        levels = ("error", "goal", "review", "note")
        priorities = {"SIGNAL_TARGET": -2, "ACTUATOR": -1, "CAPACITY_UNCONFIRMED": 1}
        self.issues.sort(key=lambda x: (levels.index(x["level"]), priorities.get(x["code"], 0)))
        result = {"revision": self.revision, "goal": self.goal, "loadIds": sorted(self.targets),
                "mode": self.g["simuType"], "eos": self.g["EOSType"], "sheets": len(self.sheets),
                "components": len(self.nodes), "wires": len(self.wires), "boundaries": dict(self.counts),
                "networks": self.networks, "counts": {k: sum(i["level"] == k for i in self.issues) for k in levels},
                "byCode": dict(Counter(i["code"] for i in self.issues)), "issues": self.issues,
                "scope": "快照静态预检，连通区按接线划分。未求解、未模拟阀门切换、未执行控制脚本、未代替平台校验。"}
        if (changes and type(self.revision) is int and self.revision >= 0
                and not any(i["level"] in ("error", "review") for i in self.issues)):
            result["proposal"] = {"expected_revision": self.revision, "operations": [
                {"op": "component.set_parameters", "componentId": cid, "parameters": params}
                for cid, params in changes.items()]}
        return result


def diagnose(obj, goal="general", targets=(), *, step=None, demands=()):
    return Doctor(obj, goal, targets).run(step, demands)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="UTF-8 JSON 文件或 - 表示标准输入")
    parser.add_argument("--goal", choices=sorted(MODES), default="general")
    parser.add_argument("--load", action="append", default=[], help="目标汇点 ID，可重复")
    parser.add_argument("--step", nargs=3, metavar=("LOAD", "TIME", "FLOW"), help="核对瞬态流量阶跃时刻，时间为单个参数")
    parser.add_argument("--demand", nargs=2, action="append", default=[], metavar=("LOAD", "FLOW"),
                        help="预览稳态定压汇点改为已知标况需求的操作，可重复")
    parser.add_argument("--compact", action="store_true", help="同类仅展示前 3 项，计数仍为全量")
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read() if args.input == "-" else Path(args.input).read_bytes()
        report = diagnose(json.loads(raw.decode("utf-8-sig")), args.goal, args.load,
                          step=args.step, demands=args.demand)
        if args.compact:
            samples = defaultdict(list)
            for issue in report["issues"]:
                samples[issue["code"]].append(issue)
            report["issues"] = [item for group in samples.values() for item in group[:3]]
            report["omitted"] = sum(report["counts"].values()) - len(report["issues"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        print(json.dumps({"inputError": str(exc)[:300]}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
