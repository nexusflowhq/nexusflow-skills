"""Portable WorkBench result reader. Identical in both independent single-skill ZIPs."""

import json
import math
import os
import sys
from pathlib import Path


def need(condition, why):
    if not condition:
        raise ValueError(why)


def finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def read(path):
    raw = sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()
    obj = json.loads(raw.decode("utf-8-sig"))
    need(isinstance(obj, dict) and not obj.get("isError"), "输入必须是成功的结构化对象")
    body = obj.get("structuredContent", obj)
    need(isinstance(body, dict), "缺少结构化内容")
    return body


def full(body, job, key):
    selector = body.get("selector", {})
    need(
        job and body.get("jobId") == job and key and selector.get("key") == key,
        "任务 ID 或结果键不匹配",
    )
    need(
        not selector.get("timeRange")
        and not selector.get("componentId")
        and body.get("availability", {}).get("complete") is True,
        "接收未完成或限定了时间或设备范围",
    )
    need(
        body.get("sampled") is False
        and body.get("truncated") is False
        and body.get("nextCursor") is None
        and body.get("items")
        and len(body["items"]) == body.get("totalMessages")
        and body.get("totalPoints")
        and body.get("pagePoints") == body.get("totalPoints"),
        "缺页、降采样或截断，不能统计全程。改用单个 plot 键或离线合并全部原始页",
    )
    stamp = body.get("snapshotMessageId")
    need(type(stamp) is int and stamp >= 0, "缺少结果快照编号")
    last = -1
    for msg in body["items"]:
        need(msg["verb"] == "append" and msg["key"] == key, "结果键或追加方式不一致")
        mid = msg.get("id")
        need(type(mid) is int and last < mid <= stamp, "消息编号重复、乱序或跨快照")
        last = mid
    return body["items"]


def frames(body, job):
    series = []
    for msg in full(body, job, "inspect"):
        need(msg["type"] == "inspect", "需要 inspect 监测量")
        for row in msg["data"]:
            t = row["timeStamp"]
            need(finite(t) and (not series or t > series[-1][0]), "监测时刻重复或倒序")
            values = {
                cid: rec["monitor"]["data"]
                for cid, rec in row["data"].items()
                if isinstance(rec, dict)
                and isinstance(rec.get("monitor", {}).get("data"), dict)
            }
            need(
                values and (not series or values.keys() == series[0][1].keys()),
                "首尾设备集合不一致或缺测",
            )
            series.append((t, values))
    need(series, "没有监测帧")
    return series


def document(filename, title, sections, plots=()):
    import io

    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = Cm(2)
    page.top_margin = page.bottom_margin = Cm(1.9)
    page.header.paragraphs[
        0
    ].text = (
        "NEXUSFLOW     /     biptGps                                   仿真结果复核"
    )
    page.footer.paragraphs[0].text = "结论适用于所列任务、观测范围和给定约束。"
    for style, size, color in [
        ("Normal", 10.5, "26404E"),
        ("Heading 1", 14, "006C69"),
        ("Title", 23, "15324C"),
    ]:
        fmt = doc.styles[style]
        fmt.font.name = "Calibri"
        fmt.font.size = Pt(size)
        fmt.font.color.rgb = RGBColor.from_string(color)
        fmt.element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        fmt.paragraph_format.space_after = Pt(5)
    doc.add_heading(title, 0)
    for index, (label, lines) in enumerate(sections):
        doc.add_heading(label, 1)
        for line in lines:
            doc.add_paragraph(
                "".join(
                    c for c in str(line) if ord(c) >= 32 and c not in "\uffff\ufffe"
                )
            )
        if index == 0 and plots:
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            from matplotlib.figure import Figure

            fig = Figure(figsize=(8, 2.15 * len(plots)), layout="constrained")
            FigureCanvasAgg(fig)
            for i, (x, y, xlabel, ylabel, limit) in enumerate(plots):
                ax = fig.add_subplot(len(plots), 1, i + 1)
                ax.plot(x, y, "o-", lw=1.5, markersize=3, color="#006c69")
                if limit is not None:
                    ax.axhline(
                        limit, color="#bd531f", ls="--", label=f"Limit {limit:g}"
                    )
                    ax.legend(fontsize=8)
                ax.set(xlabel=xlabel, ylabel=ylabel)
                ax.grid(alpha=0.22)
                ax.ticklabel_format(useOffset=False, style="plain", axis="y")
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=155)
            buf.seek(0)
            doc.add_picture(buf, width=Cm(16.6))
            doc.add_paragraph("标记为样本，连线仅供阅读。")
    doc.save(Path(os.environ.get("NEXUSFLOW_OUTPUTS", ".")) / filename)


def output(main):
    try:
        print(
            json.dumps(
                main(), ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
        )
    except (
        KeyError,
        IndexError,
        ValueError,
        TypeError,
        AttributeError,
        OSError,
        OverflowError,
    ) as exc:
        print(
            json.dumps({"unverified": str(exc)[:200]}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 2
    return 0
