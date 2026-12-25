"""Extract observations from one complete, unfiltered biptGps plot. No causal inference."""
import argparse
import json
import math
import sys
from pathlib import Path


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def summarize(obj, job, key):
    check(isinstance(obj, dict) and not obj.get("isError"), "需要成功的查询")
    body = obj.get("structuredContent", obj)
    selector = body.get("selector", {})
    check(job and body.get("jobId") == job and key and selector.get("key") == key,
          "任务或曲线不匹配")
    check(body.get("availability", {}).get("complete") is True and not selector.get("timeRange")
          and body.get("sampled") is False and body.get("truncated") is False
          and body.get("nextCursor") is None and body.get("items")
          and len(body["items"]) == body.get("totalMessages")
          and body.get("pagePoints") == body.get("totalPoints") and body.get("totalPoints"),
          "接收未完成、分页、截取或采样，不能给出全程统计")
    points, unit = [], None
    metadata = {}
    for msg in body["items"]:
        check(msg["type"] == "plot" and msg["key"] == key and msg["verb"] == "append",
              "仅支持同一曲线的追加消息")
        data = msg["data"]
        # The first append defines the axes. Following chunks often contain only dataset.
        for field in ("series", "xAxis", "yAxis"):
            if field in data:
                metadata[field] = data[field]
        check(len(data["dataset"]) == len(metadata.get("series", [])) == 1
              and metadata["series"][0].get("encode") == {"x": 0, "y": 1}
              and metadata.get("xAxis", {}).get("type") == "time", "需首包提供单测点时间轴和列定义")
        name = metadata.get("yAxis", {}).get("name")
        check(isinstance(name, str) and name.strip() and unit in (None, name), "量纲缺失或变化")
        unit = name
        for t, y in data["dataset"][0]["source"]:
            check(type(t) in (int, float) and type(y) in (int, float) and math.isfinite(t) and math.isfinite(y)
                  and (not points or t > points[-1][0]), "时间重复、倒序或数据缺失")
            points.append((t, y))
    check(points, "未收到曲线点")
    start = points[0][0]

    def sample(pair):
        t, y = pair
        return {"unixMs": t, "elapsedSeconds": (t - start) / 1000, "value": y}

    # Count direction changes across adjacent samples, ignoring flat runs and round-off.
    changes = [(a, b) for a, b in zip(points, points[1:])
               if not math.isclose(a[1], b[1], rel_tol=1e-9, abs_tol=1e-9)]
    turns = []
    for (a, b), (c, d) in zip(changes, changes[1:]):
        if (a[1] < b[1]) != (c[1] < d[1]):
            turns.append({"kind": "high" if a[1] < b[1] else "low",
                          "fromSeconds": sample(b)["elapsedSeconds"],
                          "toSeconds": sample(c)["elapsedSeconds"], "value": b[1]})
    trend = ("nonmonotonic" if turns else "flat" if not changes else
             "nondecreasing" if changes[0][1][1] > changes[0][0][1] else "nonincreasing")
    return {"jobId": job, "key": key, "unit": unit, "snapshotMessageId": body["snapshotMessageId"],
            "samples": len(points), "first": sample(points[0]), "last": sample(points[-1]),
            "min": sample(min(points, key=lambda pair: pair[1])),
            "max": sample(max(points, key=lambda pair: pair[1])),
            "firstChangeBracket": [sample(p) for p in changes[0]] if changes else [],
            "sampleTrend": trend, "turnCount": len(turns), "firstTurns": turns[:6],
            "trendTolerance": {"relative": 1e-9, "absolute": 1e-9},
            "scope": "仅限已输出样本，秒数相对首样本。趋势仅限全窗，局部转折最多展示前六个。"
                     "禁止外推分段单调性、精确切换时刻、未采样极值、流速或瓶颈。"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("job_id")
    parser.add_argument("key")
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read() if args.input == "-" else Path(args.input).read_bytes()
        print(json.dumps(summarize(json.loads(raw.decode("utf-8-sig")), args.job_id, args.key),
                         ensure_ascii=False, allow_nan=False))
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OSError, OverflowError) as exc:
        print(json.dumps({"unverified": str(exc)[:200]}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
