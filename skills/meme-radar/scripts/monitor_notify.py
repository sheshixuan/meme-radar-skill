#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""monitor_notify.py — 双向监测: 正向(热搜反常热点)+ 反向(链上 24h 涨幅 >阈值), 交叉双信号, macOS 通知推送. 复用技能自带 meme_radar.py (hot/scan/gainers)."""
import argparse, json, re, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def norm(s):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (s or "").lower())


def run_json(prog_args, timeout=180):
    p = subprocess.run(prog_args, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    if p.returncode != 0:
        return None, p.stderr.strip() or "exit=%d" % p.returncode
    try:
        return json.loads(p.stdout), None
    except Exception as e:
        return None, "json parse: %s | %s" % (e, p.stderr[:200])


def candidate(text):
    try:
        from meme_radar import NEWS_BLACKLIST
    except Exception:
        NEWS_BLACKLIST = []
    for w in NEWS_BLACKLIST:
        text = text.replace(w, "")
    text = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text)
    segs = re.findall(r"[\u4e00-\u9fff]{2,6}", text)
    if segs:
        return max(segs, key=len)[:6]
    m = re.match(r"[A-Za-z0-9]{2,8}", text)
    return m.group(0) if m else (text[:4] if text else "")


def notify(title, msg):
    msg = msg.replace(chr(34), chr(39)).replace(chr(10), " ")
    title = title.replace(chr(34), chr(39))
    script = "display notification \"%s\" with title \"%s\" sound name \"Glass\"" % (msg, title)
    subprocess.run(["osascript", "-e", script], capture_output=True, timeout=30)


def write_report(reports_dir, ts, payload, text):
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / ("monitor-%s.md" % ts)).write_text(text, encoding="utf-8")
    (reports_dir / ("monitor-%s.json" % ts)).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="meme-radar 双向监测 + macOS 通知推送")
    ap.add_argument("--skill-dir", default=str(ROOT), help="含 meme_radar.py 的 scripts 目录")
    ap.add_argument("--state", default=str(Path.home() / ".dsh/meme-radar/state.json"), help="榜单快照状态文件")
    ap.add_argument("--reports", default=str(Path.home() / ".dsh/meme-radar/reports"), help="报告输出目录")
    ap.add_argument("--top", type=int, default=3, help="方向A 自动扫描反常热点个数(默认 3)")
    ap.add_argument("--pct", type=float, default=50.0, help="方向B 涨幅阈值 %%(默认 50)")
    ap.add_argument("--gainers-top", type=int, default=8, help="方向B 计入通知的涨幅池条数(默认 8)")
    ap.add_argument("--min-liq", type=float, default=5000.0, help="方向A scan 最小流动性")
    ap.add_argument("--notify", type=int, default=1, help="是否弹 macOS 通知(默认 1)")
    ap.add_argument("--runlog", default=str(Path.home() / ".dsh/meme-radar/runlog.jsonl"), help="runlog 入库文件(默认 ~/.dsh/meme-radar/runlog.jsonl)")
    args = ap.parse_args()

    scanner = Path(args.skill_dir) / "meme_radar.py"
    if not scanner.is_file():
        print("error: scanner not found: %s" % scanner)
        return 2
    reports_dir = Path(args.reports)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    hot, err = run_json([sys.executable, str(scanner), "hot", "--state", args.state, "--json"])
    if hot is None:
        text = "## 监测失败\n\n热搜抓取错误: %s" % err
        write_report(reports_dir, ts, {"status": "error", "error": err}, text)
        if args.notify:
            notify("Meme Radar 监测失败", "热搜接口出错")
        print(text)
        return 1
    anomalies = hot.get("anomaly_top") or []

    a_hits = []
    for a in anomalies[: args.top]:
        kw = a.get("keyword") or ""
        cg = candidate(kw)
        row = {"keyword": kw, "candidate": cg, "hit": None}
        if cg:
            scan, serr = run_json([sys.executable, str(scanner), "scan", "--kw", cg, "--min-liq", str(args.min_liq), "--json"])
            if scan is not None and scan.get("main"):
                top = scan["main"][0]
                row["hit"] = {"symbol": top["token"]["symbol"], "chain": top["chainId"], "tier": top["tier"], "liquidityUsd": top["liquidityUsd"]}
            row["scan_error"] = serr
        a_hits.append(row)

    gainers, gerr = run_json([sys.executable, str(scanner), "gainers", "--pct", str(args.pct), "--json"])
    g = (gainers.get("gainers") or []) if gainers else []

    hot_words = set()
    for it in hot.get("items") or []:
        k = norm(it.get("keyword") or "")
        if k:
            hot_words.add(k)

    def hits_hot(b):
        b = norm(b or "")
        if not b:
            return False
        return any(b == w or (len(b) >= 2 and b in w) or (len(w) >= 2 and w in b) for w in hot_words)

    for x in g:
        x["double"] = hits_hot(x.get("base"))
    doubled = [x for x in g if x.get("double")]

    parts = []
    if anomalies:
        parts.append("反常%d:%s" % (len(anomalies), "、".join(a["keyword"][:6] for a in anomalies[:3])))
    if g:
        parts.append("暴涨%d:%s" % (len(g), "、".join("%s(%.0f%%)" % (x["base"][:8], x["h24"]) for x in g[: args.gainers_top])))
    if doubled:
        parts.append("双信号:%s" % "、".join(d["base"][:8] for d in doubled[:4]))
    msg = "; ".join(parts)[:170] or "暂无异常/暴涨"

    md = ["## Meme Radar 双向监测 %s" % ts, ""]
    md.append("### 方向A 反常热点(%d)" % len(anomalies))
    if not anomalies:
        md.append("- 当前热搜以常规新闻为主")
    for i, a in enumerate(anomalies[: args.top], 1):
        hit = a_hits[i - 1].get("hit") if i - 1 < len(a_hits) else None
        if hit:
            md.append("  %d. %s -> 命中 %s @ %s · %s · 流动性 $%.0f" % (i, a["keyword"], hit["symbol"], hit["chain"], hit["tier"], hit["liquidityUsd"]))
        else:
            md.append("  %d. %s -> 未检出同名币" % (i, a["keyword"]))
    md.append("")
    md.append("### 方向B 24h 涨幅 > %g%% 的链上池(%d)" % (args.pct, len(g)))
    if gerr:
        md.append("- gainers 部分错误: %s" % gerr)
    for x in g[: args.gainers_top]:
        md.append("  %s (%s) · 链:%s · 24h %+.1f%% %s" % (x["base"], x["quote"], x["network"], x["h24"], "[双信号]" if x.get("double") else ""))
    md.append("")
    md.append("注: 双信号 = 该市值池 24h 暴涨 >%g%% 且其币名出现在当前热搜中, 双向互证高置信信号。" % args.pct)
    text = "\n".join(md)
    write_report(reports_dir, ts, {"ts": ts, "hot": hot, "anomalies": a_hits, "gainers": g, "double": doubled, "pct": args.pct}, text)
    a_out, a_err = run_json([sys.executable, str(scanner), "runlog", "--action", "append", "--input", str(reports_dir / ("monitor-%s.json" % ts)), "--log", args.runlog])
    if a_err:
        print("note: runlog append failed: %s" % a_err)
    if args.notify:
        notify("Meme Radar 双向监测", msg)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
