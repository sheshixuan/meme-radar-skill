#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""monitor_notify.py — 定时监测热搜反常热点并通过 macOS 通知中心弹窗推送。

复用技能自带 meme_radar.py(hot/scan), 依赖其 NEWS_BLACKLIST 与输出 JSON。
用法:
  python3 monitor_notify.py [--skill-dir <scripts绝对路径>] [--top N] [--min-liq USD] [--notify 1|0]
退出码: 0=成功; 1=监测流程出错。
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def run_json(prog_args, timeout=150):
    p = subprocess.run(prog_args, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    if p.returncode != 0:
        return None, p.stderr.strip() or "exit=%d" % p.returncode
    try:
        return json.loads(p.stdout), None
    except Exception as e:
        return None, "json parse: %s | %s" % (e, p.stderr[:200])


def candidate(t):
    """从热搜标题提取一个可检索的短候选词(尽力而为)。"""
    try:
        from meme_radar import NEWS_BLACKLIST
    except Exception:
        NEWS_BLACKLIST = []
    for w in NEWS_BLACKLIST:
        t = t.replace(w, "")
    t = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", t)
    segs = re.findall(r"[\u4e00-\u9fff]{2,6}", t)
    if segs:
        return max(segs, key=len)[:6]
    m = re.match(r"[A-Za-z0-9]{2,8}", t)
    return m.group(0) if m else (t[:4] if t else "")


def notify(title, msg):
    msg = msg.replace(chr(34), chr(39))
    title = title.replace(chr(34), chr(39))
    script = "display notification \"%s\" with title \"%s\" sound name \"Glass\"" % (msg, title)
    subprocess.run(["osascript", "-e", script], capture_output=True, timeout=30)


def write_report(reports_dir, ts, payload, text):
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / ("monitor-%s.md" % ts)).write_text(text, encoding="utf-8")
    (reports_dir / ("monitor-%s.json" % ts)).write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="meme-radar 定时监测 + macOS 通知推送")
    ap.add_argument("--skill-dir", default=str(ROOT), help="含 meme_radar.py 的 scripts 目录(默认本文件所在目录)")
    ap.add_argument("--state", default=str(Path.home() / ".dsh/meme-radar/state.json"), help="榜单快照状态文件")
    ap.add_argument("--reports", default=str(Path.home() / ".dsh/meme-radar/reports"), help="报告输出目录")
    ap.add_argument("--top", type=int, default=3, help="自动检扫的反常热点个数(默认 3)")
    ap.add_argument("--min-liq", type=float, default=5000.0, help="scan 最小流动性(默认 5000)")
    ap.add_argument("--notify", type=int, default=1, help="是否弹 macOS 通知(默认 1)")
    args = ap.parse_args()

    scanner = Path(args.skill_dir) / "meme_radar.py"
    if not scanner.is_file():
        print("error: scanner not found: %s" % scanner)
        return 2
    sys.path.insert(0, str(Path(args.skill_dir)))
    reports_dir = Path(args.reports)
    state_path = args.state
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    hot, err = run_json([sys.executable, str(scanner), "hot", "--state", state_path, "--json"])
    if hot is None:
        text = "## 监测失败\n\n热搜抓取错误: %s" % err
        write_report(reports_dir, ts, {"status": "error", "error": err}, text)
        if args.notify:
            notify("Meme Radar 监测失败", "热搜接口出错: %s" % err[:60])
        print(text)
        return 1

    anomalies = hot.get("anomaly_top") or []
    if not anomalies:
        text = "## 监测快照 %s\n\n当前热搜以常规新闻为主, 本批无反常热点。" % ts
        write_report(reports_dir, ts, hot, text)
        if args.notify:
            notify("Meme Radar 监测", "当前无反常热点(以常规新闻为主)")
        print(text)
        return 0

    rows = []
    for a in anomalies[: args.top]:
        kw = a.get("keyword") or ""
        cg = candidate(kw)
        if not cg:
            rows.append({"keyword": kw, "candidate": "", "hit": None})
            continue
        scan, serr = run_json([sys.executable, str(scanner), "scan", "--kw", cg,
                               "--min-liq", str(args.min_liq), "--json"])
        hit = None
        if scan is not None and scan.get("main"):
            top = scan["main"][0]
            hit = {"symbol": top["token"]["symbol"], "chain": top["chainId"],
                   "tier": top["tier"], "liquidityUsd": top["liquidityUsd"]}
        rows.append({"keyword": kw, "candidate": cg, "hit": hit, "scan_error": serr})

    brief = ["反常热点%d个:" % len(rows)]
    for i, r in enumerate(rows, 1):
        kw = r["keyword"][:8]
        if r["hit"]:
            brief.append("%d.%s→%s@%s·%s" % (i, kw, r["hit"]["symbol"][:8], r["hit"]["chain"], r["hit"]["tier"][:4]))
        else:
            brief.append("%d.%s→无同名币" % (i, kw))
    msg = " ".join(brief)[:160]

    payload = {"ts": ts, "anomalies": rows, "hot": hot}
    md_lines = ["## Meme Radar 监测 %s" % ts, ""]
    for i, r in enumerate(rows, 1):
        if r["hit"]:
            h = r["hit"]
            md_lines.append("%d. **%s** → 命中 %s @ %s, 档位: %s, 流动性 $%.0f" % (
                i, r["keyword"], h["symbol"], h["chain"], h["tier"], h["liquidityUsd"]))
        else:
            md_lines.append("%d. %s → 未检出同名币%s" % (i, r["keyword"], ("(scan: " + r["scan_error"] + ")") if r["scan_error"] else ""))
    text = "\n".join(md_lines)
    write_report(reports_dir, ts, payload, text)
    if args.notify:
        notify("Meme Radar 监测", msg)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
