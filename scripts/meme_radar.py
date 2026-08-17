#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""meme_radar.py — 社会爆点 → meme 币侦察脚本 (Python 3.9 标准库, 无第三方依赖)。

子命令:
  hot  聚合 头条/哔哩/百度 实时热搜, 跨源去重排序 (JSON + 列表)。
  scan 对关键词族执行 DexScreener 搜索, 归一化去重/过滤/评分/红旗标记, 输出表 + JSON 存档。

环境要求: 需能访问公网。脚本自带浏览器 UA (DexScreener 对裸 python UA 返回 403)。
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
TIMEOUT = 12
DELAY = 1.0
DEXSCREENER = "https://api.dexscreener.com/latest/dex/search?q={q}"
TOUTIAO = "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc"
BILIBILI = "https://api.bilibili.com/x/web-interface/search/square?limit=10"
BAIDU = "https://top.baidu.com/board?tab=realtime"


def reconfigure_out():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def utc_now():
    return datetime.now(timezone.utc)


def stamp(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def cn_now():
    return datetime.now(timezone.utc) + timedelta(hours=8)


def http_json(url, timeout=TIMEOUT, retries=2, referer=None):
    """GET 一个 JSON 接口; 429/5xx 退避重试; 失败返回 {"_error": ...}。"""
    headers = {"User-Agent": UA, "Accept": "application/json,text/plain,*/*"}
    if referer:
        headers["Referer"] = referer
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            last = "HTTP %s" % e.code
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            return {"_error": last}
        except Exception as e:
            last = str(e)
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            return {"_error": last}
    return {"_error": last}


def http_text(url, timeout=TIMEOUT, retries=2):
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception:
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            return None
    return None


# ---------- hot: 热点源 ----------

def fetch_toutiao():
    d = http_json(TOUTIAO)
    if d.get("_error"):
        return [], d["_error"]
    out = []
    for it in d.get("data") or []:
        t = (it.get("Title") or "").strip()
        if not t:
            continue
        heat = it.get("HotValue") or it.get("WordHeat") or 0
        out.append({"keyword": t, "heat": heat, "url": it.get("Url") or ""})
    return out, None


def fetch_bilibili():
    d = http_json(BILIBILI, referer="https://www.bilibili.com")
    if d.get("_error"):
        return [], d["_error"]
    lst = ((d.get("data") or {}).get("trending") or {}).get("list") or []
    out = []
    for x in lst:
        t = x.get("keyword") or x.get("show_name") or ""
        if not t:
            continue
        out.append({"keyword": t, "heat": x.get("heat_score") or 0, "url": ""})
    return out, None


def fetch_baidu():
    html = http_text(BAIDU)
    if html is None:
        return [], "fetch failed"
    titles = []
    for m in re.finditer(r'class="c-single-text-ellipsis">\s*([^<]{2,}?)\s*<', html):
        t = m.group(1).strip()
        if t and not t.startswith("{") and not t.endswith("}"):
            titles.append(t)
    seen = set()
    out = []
    for i, t in enumerate(titles):
        if t in seen:
            continue
        seen.add(t)
        out.append({"keyword": t, "heat": (len(titles) - i), "url": ""})
    return out, None


def to_num(v):
    """把可能为字符串的热度值安全转成 float。"""
    try:
        if isinstance(v, bool):
            return int(v)
        if isinstance(v, (int, float)):
            return float(v)
        s = str(v).replace(",", "").strip()
        return float(s) if s else 0.0
    except Exception:
        return 0.0


def norm_keyword(s):
    s = (s or "").strip().lower()
    s = re.sub(r"[#＃\s]+", "", s)
    s = re.sub(r"[《》「」『』【】()（）\[\]·!！?？。,.、\-—_/\\|]+", "", s)
    return s


def merge_hot(sources):
    merged = {}
    order = []
    for src in sources:
        for it in src["items"]:
            k = norm_keyword(it["keyword"])
            if not k:
                continue
            if k not in merged:
                merged[k] = {"keyword": it["keyword"], "sources": [], "heat_total": 0, "heat_sources": {}}
                order.append(k)
            rec = merged[k]
            if src["name"] not in rec["sources"]:
                rec["sources"].append(src["name"])
            h = to_num(it.get("heat"))
            rec["heat_sources"][src["name"]] = h
            rec["heat_total"] += h
    items = [merged[k] for k in order]
    items.sort(key=lambda r: (-len(r["sources"]), -(r["heat_total"] or 0)))
    return items


def cmd_hot(args):
    start = utc_now()
    wanted = [s.strip().lower() for s in args.sources.split(",") if s.strip()]
    fetchers = {
        "toutiao": (fetch_toutiao, "头条"),
        "bilibili": (fetch_bilibili, "哔哩"),
        "baidu": (fetch_baidu, "百度"),
    }
    sources = []
    failed = []
    for key in wanted:
        if key not in fetchers:
            continue
        fn, label = fetchers[key]
        items, err = fn()
        if err:
            failed.append("%s: %s" % (label, err))
        elif items:
            sources.append({"name": label, "items": items})
    merged = merge_hot(sources)[: args.top]
    result = {
        "mode": "hot",
        "scanned_at_utc": stamp(start),
        "scanned_at_cn": stamp(cn_now()),
        "sources_ok": [s["name"] for s in sources],
        "sources_failed": failed,
        "top": len(merged),
        "items": merged,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return
    print("## 热搜快照 (抓取时间 UTC %s / 北京 %s)" % (result["scanned_at_utc"], result["scanned_at_cn"]))
    if failed:
        print("部分源不可用: " + "; ".join(failed))
    if not merged:
        print("未取得任何热搜词。")
        return
    for i, it in enumerate(merged, 1):
        print("%d. %s  [来源: %s; 热度合计 %s]" % (i, it["keyword"], "+".join(it["sources"]), it["heat_total"]))
    if args.out:
        print("已存档: " + save_json(args.out, "meme-radar-hot", result))


# ---------- scan: DexScreener 检索 ----------

def norm(s):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (s or "").lower())


def to_float(v):
    """DexScreener 的 priceUsd 等字段常是字符串, 统一安全转 float; 无法转换返回 None。"""
    try:
        if v is None:
            return None
        if isinstance(v, bool):
            return float(v)
        s = str(v).replace(",", "").strip()
        return float(s) if s else None
    except Exception:
        return None


def enrich(pair):
    bt = pair.get("baseToken") or {}
    liq = to_float((pair.get("liquidity") or {}).get("usd")) or 0.0
    vol = pair.get("volume") or {}
    v24 = to_float(vol.get("h24")) or 0.0
    mcap = to_float(pair.get("marketCap")) or 0.0
    fdv = to_float(pair.get("fdv")) or 0.0
    price = to_float(pair.get("priceUsd"))
    created = pair.get("pairCreatedAt")
    age_h = ((time.time() * 1000.0) - created) / 3.6e6 if created else None
    t24 = (pair.get("txns") or {}).get("h24") or {}
    buys = int(t24.get("buys") or 0)
    sells = int(t24.get("sells") or 0)
    return {
        "chainId": pair.get("chainId"),
        "dexId": pair.get("dexId"),
        "pairAddress": pair.get("pairAddress") or "",
        "url": pair.get("url") or "",
        "token": {"address": bt.get("address") or "", "name": bt.get("name") or "", "symbol": bt.get("symbol") or ""},
        "priceUsd": price,
        "marketCap": mcap,
        "fdv": fdv,
        "liquidityUsd": liq,
        "volume24h": v24,
        "ageHours": round(age_h, 2) if age_h is not None else None,
        "pairCreatedAt": created,
        "buys24h": buys,
        "sells24h": sells,
    }


def match_score(rec, variants):
    sym = norm(rec["token"]["symbol"])
    name = norm(rec["token"]["name"])
    best = 0
    for v in variants:
        if not v:
            continue
        if sym == v or name == v:
            best = max(best, 3)
        elif (len(v) >= 2 and (v in sym or v in name)) or (len(sym) >= 2 and sym in v):
            best = max(best, 1)
    return best


def evaluate(rec):
    flags = []
    if rec["liquidityUsd"] < 5000:
        flags.append("流动性<$5k")
    if (rec["buys24h"] + rec["sells24h"]) > 0 and rec["buys24h"] == 0:
        flags.append("24h无买单")
    if rec["ageHours"] is not None and rec["ageHours"] < 0.09 and rec["marketCap"] > 100000:
        flags.append("极新却高市值")
    if rec["totalPairs"] == 1 and rec["liquidityUsd"] < 1000:
        flags.append("单pair微型池")
    m = rec["match"]
    liq = rec["liquidityUsd"]
    liq_s = 3 if liq >= 100000 else 2 if liq >= 30000 else 1 if liq >= 10000 else 0
    age = rec["ageHours"]
    age_s = 1 if age is None else 3 if age <= 24 else 2 if age <= 72 else 1
    mcap = rec["marketCap"]
    turn = (rec["volume24h"] / mcap) if mcap > 0 else 0.0
    act_s = 2 if turn >= 0.3 else 1 if turn >= 0.1 else 0
    if act_s < 2 and rec["buys24h"] > rec["sells24h"] and rec["volume24h"] > 0:
        act_s += 1
    total = m + liq_s + age_s + act_s
    if flags:
        tier = "回避(红旗)"
    elif total >= 8:
        tier = "关注·轻仓(≤2%)"
    elif total >= 5:
        tier = "观察"
    else:
        tier = "回避"
    return total, flags, tier


def fmt_usd(v):
    if v is None:
        return "-"
    if v >= 1e9:
        return "$%.2fB" % (v / 1e9)
    if v >= 1e6:
        return "$%.2fM" % (v / 1e6)
    if v >= 1e3:
        return "$%.1fK" % (v / 1e3)
    if v >= 1:
        return "$%.2f" % v
    if v > 0:
        return "$%.4f" % v
    return "$0"


def fmt_age(h):
    if h is None:
        return "-"
    if h < 1:
        return "%.0fmin" % (h * 60)
    if h < 72:
        return "%.1fh" % h
    return "%.1fd" % (h / 24)


def short_addr(a):
    return "%s…%s" % (a[:6], a[-4:]) if len(a) > 12 else a


def tier_rank(t):
    return 0 if t.startswith("关注") else 1 if t.startswith("观察") else 2


def cmd_scan(args):
    start = utc_now()
    variants = list(args.kw)
    variants_norm = [norm(v) for v in variants]
    best = {}          # (chain, token_addr) -> best record by liquidity
    pair_addrs = {}    # (chain, token_addr) -> set(pairAddress)
    query_hits = {}    # keyword -> raw pair count
    raw_total = 0
    errs = []
    for kw in variants:
        d = http_json(DEXSCREENER.format(q=urllib.parse.quote_plus(kw)), timeout=args.timeout)
        if d.get("_error"):
            errs.append("%s: %s" % (kw, d["_error"]))
            query_hits[kw] = 0
            time.sleep(args.delay)
            continue
        pairs = d.get("pairs") or []
        query_hits[kw] = len(pairs)
        raw_total += len(pairs)
        for p in pairs:
            rec = enrich(p)
            key = (rec["chainId"] or "", rec["token"]["address"] or "")
            if not key[0] or not key[1]:
                continue
            if rec["pairAddress"]:
                pair_addrs.setdefault(key, set()).add(rec["pairAddress"])
            prev = best.get(key)
            if prev is None or rec["liquidityUsd"] > prev["liquidityUsd"]:
                rec["role_kw"] = kw
                best[key] = rec
        time.sleep(args.delay)
    for key, rec in best.items():
        rec["totalPairs"] = len(pair_addrs.get(key) or []) or 1
        rec["match"] = match_score(rec, variants_norm)
        sc, flags, tier = evaluate(rec)
        rec["score"] = sc
        rec["flags"] = flags
        rec["tier"] = tier
    rows = list(best.values())
    matched = [r for r in rows if r["match"] >= 1]
    noise = [r for r in rows if r["match"] == 0]

    def passes(r):
        if r["liquidityUsd"] < args.min_liq:
            return False
        if r["marketCap"] < args.min_mcap:
            return False
        if args.max_age_hours is not None and r["ageHours"] is not None and r["ageHours"] > args.max_age_hours:
            return False
        return True

    main = [r for r in matched if passes(r)]
    excluded_low = len(matched) - len(main)
    main.sort(key=lambda r: (tier_rank(r["tier"]), -r["score"], -r["liquidityUsd"]))
    result = {
        "mode": "scan",
        "scanned_at_utc": stamp(start),
        "scanned_at_cn": stamp(cn_now()),
        "keywords": variants,
        "filters": {"min_liq": args.min_liq, "min_mcap": args.min_mcap, "max_age_hours": args.max_age_hours},
        "query_hits": query_hits,
        "raw_pairs": raw_total,
        "unique_tokens": len(rows),
        "matched": len(matched),
        "noise_unrelated": len(noise),
        "excluded_by_filter": excluded_low,
        "errors": errs,
        "main": main,
        "noise_sample": noise[:5],
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return
    print("## meme 币侦察 (抓取时间 UTC %s / 北京 %s)" % (result["scanned_at_utc"], result["scanned_at_cn"]))
    print("关键词: " + " / ".join(variants))
    print("原始 pair %d → 去重 token %d (匹配 %d, 无关同名/噪声 %d, 过滤掉 %d)。%s" % (
        raw_total, len(rows), len(matched), len(noise), excluded_low,
        ("检索错误: " + "; ".join(errs) + "。") if errs else "无检索错误。"))
    if not main:
        print()
        print("未发现符合过滤条件的对应 meme 币。")
        if noise:
            print("最接近的同名/同音 token 供参考: " + ", ".join(
                "%s/%s" % (n["token"]["symbol"] or "?", n["chainId"]) for n in noise[:5]))
        if args.out:
            print("已存档: " + save_json(args.out, "meme-radar-scan", result))
        return
    print()
    print("| 关键词 | 代币(地址) | 链 | DEX | 价格$ | 市值 | 流动性 | 币龄 | 24h量 | 24h买/卖 | 匹配 | 分 | 红旗 | 建议 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in main:
        sym = r["token"]["symbol"] or "-"
        addr = short_addr(r["token"]["address"])
        token_cell = "%s (%s)" % (sym, addr)
        m = "精确" if r["match"] >= 3 else "部分"
        flag = "+".join(r["flags"]) if r["flags"] else "-"
        print("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %d/%d | %s | %d | %s | %s |" % (
            r["role_kw"], token_cell, r["chainId"], r["dexId"] or "-",
            fmt_usd(r["priceUsd"]), fmt_usd(r["marketCap"]), fmt_usd(r["liquidityUsd"]), fmt_age(r["ageHours"]),
            fmt_usd(r["volume24h"]), r["buys24h"], r["sells24h"], m, r["score"], flag, r["tier"]))
    if args.out:
        print()
        print("已存档: " + save_json(args.out, "meme-radar-scan", result))


def save_json(out_dir, prefix, result):
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    name = "%s-%s.json" % (prefix, utc_now().strftime("%Y%m%dT%H%M%SZ"))
    path = os.path.join(out_dir, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    return path


def build_parser():
    p = argparse.ArgumentParser(prog="meme_radar.py", description="meme 币侦察: 热搜 + DexScreener")
    sub = p.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("hot", help="聚合头条/哔哩/百度热搜")
    h.add_argument("--top", type=int, default=15, help="输出条数(默认 15)")
    h.add_argument("--sources", default="toutiao,bilibili,baidu", help="逗号分隔源: toutiao,bilibili,baidu")
    h.add_argument("--out", default=None, help="JSON 存档目录")
    h.add_argument("--json", action="store_true", help="stdout 输出 JSON")
    h.set_defaults(func=cmd_hot)
    s = sub.add_parser("scan", help="关键词族检索 DexScreener")
    s.add_argument("--kw", nargs="+", required=True, help="关键词变体(中文/拼音/英文/缩写)")
    s.add_argument("--min-liq", type=float, default=10000.0, help="最小流动性 USD(默认 10000)")
    s.add_argument("--min-mcap", type=float, default=0.0, help="最小市值 USD")
    s.add_argument("--max-age-hours", type=float, default=None, help="最长币龄(小时), 不传不限")
    s.add_argument("--delay", type=float, default=DELAY, help="请求间隔秒(默认 1.0)")
    s.add_argument("--timeout", type=float, default=TIMEOUT, help="请求超时秒")
    s.add_argument("--out", default=None, help="JSON 存档目录")
    s.add_argument("--json", action="store_true", help="stdout 输出 JSON")
    s.set_defaults(func=cmd_scan)
    return p


def main():
    reconfigure_out()
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
