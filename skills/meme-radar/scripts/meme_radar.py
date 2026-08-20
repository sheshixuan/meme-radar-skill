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
import math
import os
import re
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
TIMEOUT = 12
DELAY = 1.0
DEXSCREENER = "https://api.dexscreener.com/latest/dex/search?q={q}"
TOUTIAO = "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc"
BILIBILI = "https://api.bilibili.com/x/web-interface/search/square?limit=10"
BAIDU = "https://top.baidu.com/board?tab=realtime"
RISK_NOTICE = "风险提示：结果仅用于市场信息侦察，不是个性化投资建议。决策前须独立核验合约地址、持有人分布、可卖出性与流动性；本工具不会执行交易。"


class JsonSerializationError(ValueError):
    """Raised when a result cannot be represented as strict JSON."""


class TextEncodingError(ValueError):
    """Raised when user text cannot be encoded for an external boundary."""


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


def default_state_path(environ=None, home=None):
    env = os.environ if environ is None else environ
    explicit = env.get("MEME_RADAR_STATE")
    if explicit:
        return str(Path(explicit).expanduser())
    base = env.get("XDG_STATE_HOME")
    if not base:
        user_home = Path.home() if home is None else Path(home)
        base = user_home / ".local" / "state"
    return str(Path(base).expanduser() / "meme-radar" / "hot-state.json")


def json_text(payload):
    try:
        serialized = json.dumps(
            payload,
            ensure_ascii=False,
            indent=1,
            allow_nan=False,
        )
        serialized.encode("utf-8")
        return serialized
    except (TypeError, ValueError, UnicodeError) as error:
        raise JsonSerializationError("JSON serialization failed: %s" % error) from error


def print_json(payload):
    print(json_text(payload))


def atomic_write_json(path, payload):
    serialized = json_text(payload)
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=".%s." % target.name,
        suffix=".tmp",
        dir=str(target.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized + "\n")
        os.replace(temporary, target)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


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
    if isinstance(d, dict) and d.get("_error"):
        return [], d["_error"]
    if not isinstance(d, dict) or not isinstance(d.get("data"), list):
        return [], "invalid schema: expected data list"
    for it in d["data"]:
        if not isinstance(it, dict) or not isinstance(it.get("Title"), str):
            return [], "invalid schema: expected data entries with string Title"
    out = []
    for it in d["data"]:
        t = (it.get("Title") or "").strip()
        if not t:
            continue
        heat = it.get("HotValue") or it.get("WordHeat") or 0
        out.append({"keyword": t, "heat": heat, "url": it.get("Url") or ""})
    return out, None


def fetch_bilibili():
    d = http_json(BILIBILI, referer="https://www.bilibili.com")
    if isinstance(d, dict) and d.get("_error"):
        return [], d["_error"]
    data = d.get("data") if isinstance(d, dict) else None
    trending = data.get("trending") if isinstance(data, dict) else None
    lst = trending.get("list") if isinstance(trending, dict) else None
    if not isinstance(lst, list):
        return [], "invalid schema: expected data.trending.list list"
    for x in lst:
        if not isinstance(x, dict):
            return [], "invalid schema: expected trending entries as objects"
        keyword = x.get("keyword")
        show_name = x.get("show_name")
        if (
            (keyword is not None and not isinstance(keyword, str))
            or (show_name is not None and not isinstance(show_name, str))
            or not any(isinstance(value, str) for value in (keyword, show_name))
        ):
            return [], "invalid schema: expected trending entry title string"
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
    if "c-single-text-ellipsis" not in html:
        return [], "invalid schema: expected board title markers"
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
            return float(v)
        s = str(v).replace(",", "").strip()
        number = float(s) if s else 0.0
        return number if math.isfinite(number) else 0.0
    except Exception:
        return 0.0


def norm_keyword(s):
    s = (s or "").strip().lower()
    s = re.sub(r"[#＃\s]+", "", s)
    return "".join(ch for ch in s if not unicodedata.category(ch).startswith("P"))



# ---------- 反常度评分(hot) ----------
# 常规新闻黑词:命中即降权(同时命中梗化信号时罚分减半)
NEWS_BLACKLIST = [
    "回应", "外交部", "中方", "使馆", "联合国", "会谈", "访问", "召见", "交涉", "抗议", "制裁", "关税", "军演", "冲突", "战争", "局势",
    "地震", "台风", "暴雨", "洪水", "山火", "事故", "伤亡", "遇难", "失联", "爆炸", "火灾", "坍塌", "车祸", "坠毁", "灾难", "救援", "灾情",
    "A股", "股价", "涨停", "跌停", "股指", "基金", "央行", "利率", "通胀", "房价", "楼市", "金价", "油价", "税收", "经济", "投资", "铁路", "固定资产", "GDP",
    "大学", "高校", "清华", "北大", "招生", "录取", "高考", "考研", "宿舍", "导师", "论文", "毕业", "军训", "校园", "学生",
    "比赛", "大赛", "决赛", "夺冠", "冠军", "出局", "惜败", "联赛", "奥运", "亚运", "世界杯", "男篮", "女排", "国足", "热身",
    "警方", "逮捕", "拘留", "判刑", "判决", "法院", "起诉", "立案", "诈骗", "犯罪", "猥亵", "被捕", "嫌犯", "查获",
    "医院", "医生", "患者", "疫苗", "疫情", "病例", "卫健委", "卫生",
    "核聚变", "航天", "卫星", "发射", "火箭", "载人", "探月", "首飞",
]
# 传播/梗化词(语言信号来源, 上限 4)
MEME_WORDS = [
    "爆火", "爆红", "火爆", "疯", "离谱", "抽象", "绷不住", "笑死", "笑麻", "整活", "破防", "上头", "刷屏", "全网",
    "突然", "竟然", "居然", "凭空", "莫名", "魔幻", "荒诞", "逆天", "炸裂", "翻车", "塌房", "顶流", "出圈",
    "神操作", "骚操作", "迷之", "惊现", "天价", "贵到", "太抽象", "典中典", "生草", "梗", "段子", "搞笑", "魔性", "乐子",
]
SLANG_WORDS = ["哈哈哈", "笑死", "绝了", "无语", "难绷", "绷", "乐了", "yyds", "啊啊啊", "笑不活了", "神金", "大脑宕机"]
LOWBARRIER_WORDS = [
    "驴", "狗", "猫", "猪", "鸡", "鸭", "鹅", "鱼", "龟", "鼠", "牛", "羊", "猴", "蛙", "虫", "虾", "蟹", "蜗牛", "蛇", "蜥蜴",
    "大爷", "大妈", "小孩", "娃", "崽", "宝妈", "老人", "小伙", "姑娘", "网友", "老公", "老婆", "叔叔", "阿姨",
    "泡面", "螺蛳粉", "奶茶", "烧烤", "汉堡", "包子", "饺子", "煎饼", "榴莲", "香菜",
]
QUESTION_MARKERS = ["?", "？", "为什么", "怎么回事", "到底", "还能", "咋", "凭什么", "真的吗", "还能这样"]


def hot_signal(text):
    """语言信号: 返回 (meme 0-4, penalty 0|2|4, reason 列表)。"""
    reasons = []
    meme = 0
    for w in MEME_WORDS:
        if w in text:
            meme += 1
            if meme <= 3:
                reasons.append("梗化词:" + w)
    if meme > 3:
        meme = 3
    for w in SLANG_WORDS:
        if w in text:
            meme += 1
            reasons.append("口语梗:" + w)
            break
    low_seen = []
    for w in LOWBARRIER_WORDS:
        if w in text and w not in low_seen:
            low_seen.append(w)
            meme += 1
            reasons.append("低门槛:" + w)
            if len(low_seen) >= 2:
                break
    for m in QUESTION_MARKERS:
        if m in text:
            meme += 1
            reasons.append("悬念:" + m)
            break
    meme = min(meme, 4)
    black_hits = [w for w in NEWS_BLACKLIST if w in text]
    penalty = 0
    if black_hits:
        penalty = 2 if meme > 0 else 4
        reasons.append("常规新闻罚%d(%s)" % (penalty, black_hits[0]))
    return meme, penalty, reasons


def state_number_is_finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def validate_state(payload):
    if not isinstance(payload, dict):
        return False
    items = payload.get("items")
    if not isinstance(items, dict):
        return False
    for key, entry in items.items():
        if (
            not isinstance(key, str)
            or not key
            or norm_keyword(key) != key
            or not isinstance(entry, dict)
        ):
            return False
        rank = entry.get("rank")
        heat = entry.get("heat")
        if not state_number_is_finite(rank) or rank <= 0:
            return False
        if not state_number_is_finite(heat) or heat < 0:
            return False
    return True


def load_state(path):
    expanded = Path(path).expanduser()
    try:
        with expanded.open(encoding="utf-8") as f:
            payload = json.load(f)
    except Exception:
        return None
    if not validate_state(payload):
        print("Warning: invalid state ignored: %s" % expanded, file=sys.stderr)
        return None
    return payload


def save_state(path, ts_iso, items):
    payload = {"ts": ts_iso, "items": {}}
    for i, r in enumerate(items):
        payload["items"][norm_keyword(r["keyword"])] = {"rank": i + 1, "heat": r.get("heat_total") or 0}
    atomic_write_json(path, payload)


def rank_signal(key, rank, heat, state):
    """榜单动力学: 与上次快照对比, 返回 (分值 0-3, 理由列表)。无历史返回 (0, 首次提示)。"""
    if state is None:
        return 0, ["首次运行: 榜单信号未生效"]
    old = (state.get("items") or {}).get(key)
    if old is None:
        return 3, ["新进榜"]
    sig = []
    pts = 0
    old_rank = old.get("rank")
    old_heat = old.get("heat") or 0
    if old_rank and rank and old_rank > rank:
        up = old_rank - rank
        pts += 2 if up >= 3 else 1
        sig.append("排名↑%d" % up)
    if old_heat > 0:
        growth = heat / old_heat
        if growth >= 1.8:
            pts += 2
        elif growth >= 1.3:
            pts += 1
        if growth >= 1.3:
            percentage = (growth - 1) * 100
            if math.isfinite(percentage):
                sig.append("热度+%d%%" % int(percentage))
            else:
                sig.append("热度大幅增长")
    return min(pts, 3), sig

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
    recognized = []
    for key in wanted:
        if key in fetchers and key not in recognized:
            recognized.append(key)
    sources = []
    completed = []
    failed = []
    for key in recognized:
        fn, label = fetchers[key]
        items, err = fn()
        if err:
            failed.append("%s: %s" % (label, err))
        else:
            completed.append(label)
            if items:
                sources.append({"name": label, "items": items})
    merged = merge_hot(sources)
    state_value = str(args.state) if args.state is not None else ""
    state_enabled = bool(state_value) and state_value.lower() != "none"
    state_path = str(Path(state_value).expanduser()) if state_enabled else None
    state = load_state(state_path) if state_enabled else None
    has_state = state is not None
    rank_of = {norm_keyword(r["keyword"]): i + 1 for i, r in enumerate(merged)}
    for r in merged:
        k = norm_keyword(r["keyword"])
        meme, penalty, sig_lang = hot_signal(r["keyword"])
        sig_pts, sig_rank = rank_signal(k, rank_of[k], r.get("heat_total") or 0, state)
        anomaly = max(0, min(10, sig_pts + meme - penalty))
        r["rank"] = rank_of[k]
        r["rank_signal"] = sig_pts
        r["meme_signal"] = meme
        r["penalty"] = penalty
        r["anomaly"] = anomaly
        r["anomaly_reasons"] = sig_rank + sig_lang
    threshold = 2 if not has_state else args.min_anomaly
    top_anomaly = [r for r in merged if r["anomaly"] >= threshold]
    top_anomaly.sort(key=lambda r: (-r["anomaly"], -r["heat_total"]))
    merged.sort(key=lambda r: (-len(r["sources"]), -(r["heat_total"] or 0)))
    requested = len(recognized)
    if requested == 0:
        status, exit_code = "invalid_request", 2
    elif not completed:
        status, exit_code = "source_unavailable", 2
    elif failed:
        status, exit_code = "partial", 0
    else:
        status, exit_code = "ok", 0
    result = {
        "mode": "hot",
        "status": status,
        "notice": RISK_NOTICE,
        "scanned_at_utc": stamp(start),
        "scanned_at_cn": stamp(start + timedelta(hours=8)),
        "sources_ok": completed,
        "sources_failed": failed,
        "state_new": state is None,
        "anomaly_threshold": threshold,
        "anomaly_min": args.min_anomaly,
        "total": len(merged),
        "anomaly_top": top_anomaly,
        "items": merged,
    }
    if args.out:
        save_json(args.out, "meme-radar-hot", result)
    state_saved = False
    if state_enabled and completed:
        save_state(state_path, stamp(start), merged)
        state_saved = True
    if args.json:
        print_json(result)
        return exit_code
    print("## 热搜快照 (抓取时间 UTC %s / 北京 %s)" % (result["scanned_at_utc"], result["scanned_at_cn"]))
    print(RISK_NOTICE)
    if status == "invalid_request":
        print("请求无效: 未选择可识别的热搜源。")
        return exit_code
    if status == "source_unavailable":
        print(
            "数据源暂不可用: "
            + "; ".join(markdown_cell(value) for value in failed)
        )
        return exit_code
    if failed:
        print(
            "部分源不可用: "
            + "; ".join(markdown_cell(value) for value in failed)
        )
    if not has_state:
        print("首跑: 榜单动力学(新进榜/飙升)未生效, 已按语言信号初筛; 下次运行自动对比。")
    print("反常度阈值: %d (公式: 榜单0-3 + 语言0-4 - 常规新闻罚0/2/4)" % threshold)
    if not merged:
        print("未取得任何热搜词。")
        if state_saved:
            print("\n榜单状态已保存: %s" % markdown_cell(state_path))
        return exit_code
    if top_anomaly:
        print("\n== 反常热点 top %d ==" % len(top_anomaly))
        for i, r in enumerate(top_anomaly[: args.top], 1):
            print("%d. %s [反常度 %d] 来源:%s (原因: %s)" % (
                i,
                markdown_cell(r["keyword"]),
                r["anomaly"],
                "+".join(markdown_cell(value) for value in r["sources"]),
                "; ".join(
                    markdown_cell(value) for value in r["anomaly_reasons"]
                ) or "-",
            ))
    else:
        print("\n本批无反常度 ≥ %d 的话题(以常规新闻为主)。可用 --min-anomaly 0 查看全量, 或直接口述话题。" % threshold)
    print("\n== 全量快照(括号内为反常度) ==")
    for i, r in enumerate(merged[: args.top], 1):
        print("%d. %s [%d] (%s)" % (
            i,
            markdown_cell(r["keyword"]),
            r["anomaly"],
            "+".join(markdown_cell(value) for value in r["sources"]),
        ))
    if state_saved:
        print("\n榜单状态已保存: %s" % markdown_cell(state_path))
    return exit_code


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
        number = float(s) if s else None
        return number if number is not None and math.isfinite(number) else None
    except Exception:
        return None


def to_int(value, default=0):
    number = to_float(value)
    if number is None:
        return default
    try:
        return int(number)
    except (OverflowError, TypeError, ValueError):
        return default


def pair_schema_error(pair):
    if not isinstance(pair, dict):
        return "expected pair entries as objects"

    base_token = pair.get("baseToken")
    if not isinstance(base_token, dict):
        return "expected baseToken object"

    containers = {}
    for field in ("liquidity", "volume", "txns"):
        value = pair.get(field)
        if value is not None and not isinstance(value, dict):
            return "expected %s object or null" % field
        containers[field] = {} if value is None else value

    txns_h24 = containers["txns"].get("h24")
    if txns_h24 is not None and not isinstance(txns_h24, dict):
        return "expected txns.h24 object or null"
    txns_h24 = {} if txns_h24 is None else txns_h24

    for field in ("chainId", "dexId", "pairAddress", "url"):
        value = pair.get(field)
        if value is not None and not isinstance(value, str):
            return "expected %s string or null" % field
    for field in ("address", "name", "symbol"):
        value = base_token.get(field)
        if value is not None and not isinstance(value, str):
            return "expected baseToken.%s string or null" % field

    scalar_values = (
        ("priceUsd", pair.get("priceUsd")),
        ("marketCap", pair.get("marketCap")),
        ("fdv", pair.get("fdv")),
        ("pairCreatedAt", pair.get("pairCreatedAt")),
        ("liquidity.usd", containers["liquidity"].get("usd")),
        ("volume.h24", containers["volume"].get("h24")),
        ("txns.h24.buys", txns_h24.get("buys")),
        ("txns.h24.sells", txns_h24.get("sells")),
    )
    for name, value in scalar_values:
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, (str, int, float))
        ):
            return "expected %s scalar or null" % name
    return None


def enrich(pair):
    bt = pair.get("baseToken") or {}
    liq = to_float((pair.get("liquidity") or {}).get("usd")) or 0.0
    vol = pair.get("volume") or {}
    v24 = to_float(vol.get("h24")) or 0.0
    mcap = to_float(pair.get("marketCap")) or 0.0
    fdv = to_float(pair.get("fdv")) or 0.0
    price = to_float(pair.get("priceUsd"))
    created = to_float(pair.get("pairCreatedAt"))
    age_h = ((time.time() * 1000.0) - created) / 3.6e6 if created is not None else None
    t24 = (pair.get("txns") or {}).get("h24") or {}
    buys = to_int(t24.get("buys"))
    sells = to_int(t24.get("sells"))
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
        tier = "高优先级尽调"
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


BIDI_FORMAT_CONTROLS = {
    "\u061c",
    "\u200e",
    "\u200f",
    "\u202a",
    "\u202b",
    "\u202c",
    "\u202d",
    "\u202e",
    "\u2066",
    "\u2067",
    "\u2068",
    "\u2069",
}
MARKDOWN_ENTITIES = {
    "&": "&#38;",
    "\\": "&#92;",
    "|": "&#124;",
    "<": "&#60;",
    ">": "&#62;",
    "[": "&#91;",
    "]": "&#93;",
    "`": "&#96;",
}


def markdown_cell(value):
    text = "" if value is None else str(value)
    normalized = []
    for character in text:
        codepoint = ord(character)
        if character.isspace():
            normalized.append(" ")
        elif (
            codepoint <= 0x1F
            or 0x7F <= codepoint <= 0x9F
            or 0xD800 <= codepoint <= 0xDFFF
            or character in BIDI_FORMAT_CONTROLS
        ):
            continue
        else:
            normalized.append(MARKDOWN_ENTITIES.get(character, character))
    rendered = " ".join("".join(normalized).split())
    return rendered or "-"


def markdown_row(values):
    return "| " + " | ".join(markdown_cell(value) for value in values) + " |"


def market_link(record):
    explicit = str(record.get("url") or "").strip()
    unsafe = any(
        ch.isspace()
        or unicodedata.category(ch).startswith("C")
        or ch in "|<>\"{}\\^`"
        for ch in explicit
    )
    parsed = None
    host = None
    if explicit and not unsafe:
        try:
            parsed = urllib.parse.urlparse(explicit)
            host = parsed.hostname
            parsed.port
        except ValueError:
            parsed = None
    if (
        parsed is not None
        and parsed.scheme in ("http", "https")
        and parsed.netloc
        and host
    ):
        return explicit
    chain = str(record.get("chainId") or "").strip()
    pair = str(record.get("pairAddress") or "").strip()
    if not chain or not pair or any(
        0xD800 <= ord(character) <= 0xDFFF for character in chain + pair
    ):
        return ""
    return "https://dexscreener.com/%s/%s" % (
        urllib.parse.quote(chain, safe=""),
        urllib.parse.quote(pair, safe=""),
    )


def quote_query(value):
    try:
        return urllib.parse.quote_plus(value)
    except UnicodeEncodeError as error:
        raise TextEncodingError(
            "Text encoding failed: query keyword is not valid UTF-8 text"
        ) from error


def tier_rank(t):
    return 0 if t == "高优先级尽调" else 1 if t == "观察" else 2


def cmd_scan(args):
    start = utc_now()
    variants = [str(keyword).strip() for keyword in (args.kw or []) if str(keyword).strip()]
    variants_norm = [norm(v) for v in variants]
    best = {}          # (chain, token_addr) -> best record by liquidity
    pair_addrs = {}    # (chain, token_addr) -> set(pairAddress)
    query_hits = {}    # keyword -> raw pair count
    raw_total = 0
    errs = []
    completed = []
    for kw in variants:
        d = http_json(DEXSCREENER.format(q=quote_query(kw)), timeout=args.timeout)
        if isinstance(d, dict) and d.get("_error"):
            errs.append("%s: %s" % (kw, d["_error"]))
            query_hits[kw] = 0
            time.sleep(args.delay)
            continue
        if not isinstance(d, dict) or "pairs" not in d or (
            d["pairs"] is not None and not isinstance(d["pairs"], list)
        ):
            errs.append("%s: invalid schema: expected pairs list or null" % kw)
            query_hits[kw] = 0
            time.sleep(args.delay)
            continue
        pairs = d["pairs"] or []
        invalid_pair = None
        for index, pair in enumerate(pairs):
            error = pair_schema_error(pair)
            if error:
                invalid_pair = "pair %d: %s" % (index, error)
                break
        if invalid_pair:
            errs.append("%s: invalid schema: %s" % (kw, invalid_pair))
            query_hits[kw] = 0
            time.sleep(args.delay)
            continue
        completed.append(kw)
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
        link = market_link(rec)
        rec["marketLink"] = link
        rec["evidenceStatus"] = "complete" if link else "incomplete"
        sc, flags, tier = evaluate(rec)
        rec["score"] = sc
        rec["flags"] = flags
        if not link and tier == "高优先级尽调":
            tier = "观察"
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
    requested = len(variants)
    if requested == 0:
        status, exit_code = "invalid_request", 2
    elif not completed:
        status, exit_code = "source_unavailable", 2
    elif errs:
        status, exit_code = "partial", 0
    else:
        status, exit_code = "ok", 0
    sources_ok = ["DexScreener"] if completed else []
    sources_failed = ["DexScreener — %s" % error for error in errs]
    result = {
        "mode": "scan",
        "status": status,
        "notice": RISK_NOTICE,
        "scanned_at_utc": stamp(start),
        "scanned_at_cn": stamp(start + timedelta(hours=8)),
        "sources_ok": sources_ok,
        "sources_failed": sources_failed,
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
    if args.out:
        save_json(args.out, "meme-radar-scan", result)
    if args.json:
        print_json(result)
        return exit_code
    print("## meme 币侦察 (抓取时间 UTC %s / 北京 %s)" % (result["scanned_at_utc"], result["scanned_at_cn"]))
    print(RISK_NOTICE)
    if status == "invalid_request":
        print("请求无效: 未提供检索关键词。")
        return exit_code
    print("关键词: " + " / ".join(markdown_cell(value) for value in variants))
    if sources_ok:
        print("数据源成功: " + "; ".join(markdown_cell(value) for value in sources_ok))
    if sources_failed:
        print("数据源失败: " + "; ".join(markdown_cell(value) for value in sources_failed))
    if status == "source_unavailable":
        print("数据源暂不可用: " + "; ".join(markdown_cell(value) for value in sources_failed))
        return exit_code
    print("原始 pair %d → 去重 token %d (匹配 %d, 无关同名/噪声 %d, 过滤掉 %d)。%s" % (
        raw_total, len(rows), len(matched), len(noise), excluded_low,
        ("检索错误: " + "; ".join(markdown_cell(value) for value in errs) + "。") if errs else "无检索错误。"))
    if not main:
        print()
        print("未发现符合过滤条件的对应 meme 币。")
        if noise:
            print("最接近的同名/同音 token 供参考: " + ", ".join(
                "%s/%s" % (
                    markdown_cell(n["token"]["symbol"] or "?"),
                    markdown_cell(n["chainId"]),
                ) for n in noise[:5]))
        if args.out:
            print("已存档至: " + markdown_cell(Path(args.out).expanduser()))
        return exit_code
    print()
    print("评分用于尽调研究优先级排序，不构成交易指引。")
    print("| 关键词 | 代币(地址) | 链 | DEX | 价格$ | 市值 | 流动性 | 币龄 | 24h量 | 24h买/卖 | 匹配 | 分 | 红旗 | 风险分档 | 市场证据 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in main:
        sym = r["token"]["symbol"] or "-"
        addr = short_addr(r["token"]["address"])
        token_cell = "%s / %s (%s)" % (r["token"]["name"] or "-", sym, addr)
        m = "精确" if r["match"] >= 3 else "部分"
        flag = "+".join(r["flags"]) if r["flags"] else "-"
        evidence = r["marketLink"] if r["marketLink"] else "证据不完整(%s/%s)" % (
            sym,
            r["chainId"] or "-",
        )
        print(markdown_row((
            r["role_kw"],
            token_cell,
            r["chainId"],
            r["dexId"] or "-",
            fmt_usd(r["priceUsd"]),
            fmt_usd(r["marketCap"]),
            fmt_usd(r["liquidityUsd"]),
            fmt_age(r["ageHours"]),
            fmt_usd(r["volume24h"]),
            "%d/%d" % (r["buys24h"], r["sells24h"]),
            m,
            r["score"],
            flag,
            r["tier"],
            evidence,
        )))
    if args.out:
        print()
        print("已存档至: " + markdown_cell(Path(args.out).expanduser()))
    return exit_code


def save_json(out_dir, prefix, result):
    directory = Path(out_dir).expanduser()
    name = "%s-%s.json" % (prefix, utc_now().strftime("%Y%m%dT%H%M%S%fZ"))
    path = directory / name
    atomic_write_json(path, result)
    return str(path)


def finite_nonnegative(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("must be finite and >= 0")
    return number


def finite_positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be finite and > 0")
    return number



# ---------- gainers: 反向(币暴涨) ----------
GECKOTERMINAL_TRENDING = "https://api.geckoterminal.com/api/v2/networks/{net}/trending_pools?duration=24h&page=1"
MEME_NETWORKS = ["solana", "bsc", "eth", "base", "tron"]


def cmd_gainers(args):
    """反向方向: 抓各链 GeckoTerminal 24h 热门池, 过滤 24h 涨幅 > 阈值的池, 拆出币名。"""
    start = utc_now()
    networks = [n.strip().lower() for n in args.networks.split(",") if n.strip()]
    rows = []
    errors = []
    for net in networks:
        data = http_json(GECKOTERMINAL_TRENDING.format(net=net), timeout=args.timeout)
        if data.get("_error"):
            errors.append("%s: %s" % (net, data["_error"]))
            continue
        for pool in data.get("data") or []:
            attr = pool.get("attributes") or {}
            pct_map = attr.get("price_change_percentage") or {}
            h24 = to_float(pct_map.get("h24"))
            if h24 is None or h24 < args.pct:
                continue
            name = attr.get("name") or ""
            base, _, quote = name.partition(" / ")
            rel = (pool.get("relationships") or {}).get("base_token") or {}
            rel_data = (rel.get("data") or {}).get("address") or ""
            rows.append({
                "network": net,
                "pool": name,
                "base": (base.strip().lstrip("$")),
                "quote": quote.strip(),
                "h24": round(h24, 1),
                "h6": to_float(pct_map.get("h6")),
                "pool_address": attr.get("address") or "",
                "base_token": rel_data,
                "price_usd": to_float(attr.get("base_token_price_usd")),
                "fdv_usd": to_float(attr.get("fdv_usd")),
                "reserve_usd": to_float(attr.get("reserve_in_usd")),
            })
        time.sleep(args.delay)
    rows.sort(key=lambda r: -(r["h24"] or 0))
    seen = set()
    uniq = []
    for r in rows:
        k = (r["network"], norm(r["base"] or ""))
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    rows = uniq
    limited = rows if not args.limit else rows[: args.limit]
    result = {
        "mode": "gainers",
        "scanned_at_utc": stamp(start),
        "scanned_at_cn": stamp(start + timedelta(hours=8)),
        "threshold_pct": args.pct,
        "network_errors": errors,
        "total_matched": len(rows),
        "gainers": limited,
    }
    if args.out:
        save_json(args.out, "meme-radar-gainers", result)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0
    print("## 24h 涨幅 > %g%% 的链上池 (抓取时间 UTC %s / 北京 %s)" % (
        args.pct, result["scanned_at_utc"], result["scanned_at_cn"]))
    if errors:
        print("部分网络失败: " + "; ".join(errors))
    if not rows:
        print("未捕获到涨幅超过 %g%% 的池。" % args.pct)
        return 0
    for i, r in enumerate(limited, 1):
        print("%d. %s | 链:%s | 24h %+.1f%% | 6h %+.1f%% | 计价:%s%s" % (
            i, r["base"] or r["pool"], r["network"],
            r["h24"], r["h6"] or 0.0, r["quote"], " | " + r["url"] if r.get("url") else ""))
    return 0




# ---------- runlog: 记录 + 回溯 ----------
RUNLOG_DEFAULT = "~/.dsh/meme-radar/runlog.jsonl"
GECKOTERMINAL_POOL = "https://api.geckoterminal.com/api/v2/networks/{net}/pools/{addr}"


def _log_path(p):
    return os.path.expanduser(p or RUNLOG_DEFAULT)


def _load_records(path):
    records = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        records.append(json.loads(line))
                    except Exception:
                        pass
    except Exception:
        pass
    return records


def _fnum(v):
    return "-" if v is None else ("%.6g" % v)


def _fpct(v):
    if v is None:
        return "-"
    return "%+.1f%%" % (v * 100) if abs(v) < 10 else "%+.0f%%" % (v * 100)


def runlog_append(args):
    path = _log_path(args.log)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(args.input, encoding="utf-8") as f:
        data = json.load(f)
    ts = data.get("ts") or data.get("scanned_at_utc") or ""
    if not ts:
        print("error: input has no ts")
        return 2
    existing = {r.get("ts") for r in _load_records(path)}
    if ts in existing:
        print("skip (ts already logged): %s" % ts)
        return 0
    gainers = []
    for x in data.get("gainers") or []:
        gainers.append({
            "network": x.get("network"),
            "base": x.get("base"),
            "quote": x.get("quote"),
            "h24": x.get("h24"),
            "pool_address": x.get("pool_address"),
            "base_token": x.get("base_token"),
            "price_usd": x.get("price_usd"),
            "fdv_usd": x.get("fdv_usd"),
            "double": bool(x.get("double")),
        })
    record = {
        "ts": ts,
        "pct": data.get("pct"),
        "anomalies": data.get("anomalies") or [],
        "gainers": gainers,
        "double": [g["base"] for g in gainers if g["double"]],
    }
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + chr(10))
    print("logged: ts=%s gainers=%d double=%d -> %s" % (ts, len(gainers), len(record["double"]), path))
    return 0


def runlog_review(args):
    path = _log_path(args.log)
    records = _load_records(path)
    if not records:
        print("no records in %s" % path)
        return 0
    seen = {}
    for rec in records:
        for g in rec.get("gainers") or []:
            key = (g.get("network"), g.get("pool_address") or g.get("base"))
            if not key[0] or not key[1]:
                continue
            if key not in seen:
                seen[key] = {"rec": g}
    items = list(seen.items())
    limit = args.limit if args.limit else len(items)
    results = []
    for (net, addr), info in items[:limit]:
        url = GECKOTERMINAL_POOL.format(net=net, addr=addr)
        d = http_json(url, timeout=args.timeout)
        at = (d.get("data") or {}).get("attributes") or {}
        now_price = to_float(at.get("base_token_price_usd"))
        now_h24 = to_float((at.get("price_change_percentage") or {}).get("h24"))
        rec_price = to_float(info["rec"].get("price_usd"))
        ret = None
        if rec_price and now_price is not None:
            ret = (now_price - rec_price) / rec_price
        results.append({
            "network": net,
            "base": info["rec"].get("base"),
            "double": bool(info["rec"].get("double")),
            "recorded_h24": info["rec"].get("h24"),
            "recorded_price_usd": rec_price,
            "now_price_usd": now_price,
            "now_h24": now_h24,
            "return_since_record": ret,
            "error": d.get("_error"),
        })
        time.sleep(args.delay)
    ok_rows = [r for r in results if r.get("return_since_record") is not None]
    db = [r for r in ok_rows if r.get("double")]
    sg = [r for r in ok_rows if not r.get("double")]

    def stat(rows):
        if not rows:
            return {"n": len(rows), "avg": None, "win": None}
        avg = sum(r["return_since_record"] for r in rows) / len(rows)
        win = sum(1 for r in rows if r["return_since_record"] > 0) / len(rows)
        return {"n": len(rows), "avg": avg, "win": win}

    sd, ss = stat(db), stat(sg)
    lines = ["## runlog 回溯 (%d 条记录, %d/%d 池可取价)" % (len(records), len(ok_rows), len(results)), ""]
    lines.append("| 池 | 链 | 类 | 记录时24h% | 记录价$ | 现价$ | 记录后涨跌 | 现24h% |")
    lines.append("|---|---|---|---|---|---|---|---|")
    shown = results[: args.limit if args.limit else 50]
    for r in shown:
        if r.get("error"):
            lines.append("| %s | %s | %s | %+.1f%% | %s | - | err:%s | - |" % (
                r.get("base") or "-", r.get("network"), "双" if r.get("double") else "单",
                r.get("recorded_h24") or 0, _fnum(r.get("recorded_price_usd")), r.get("error")))
            continue
        lines.append("| %s | %s | %s | %+.1f%% | %s | %s | %s | %s |" % (
            r.get("base") or "-", r.get("network"), "双" if r.get("double") else "单",
            r.get("recorded_h24") or 0, _fnum(r.get("recorded_price_usd")), _fnum(r.get("now_price_usd")),
            _fpct(r.get("return_since_record")), _fnum(r.get("now_h24"))))
    lines.append("")
    lines.append("### 汇总")
    lines.append("- 双信号池: n=%s 平均记录后涨跌=%s 正收益占比=%s" % (sd["n"], _fpct(sd["avg"]), _fpct(sd["win"])))
    lines.append("- 单一方向池: n=%s 平均记录后涨跌=%s 正收益占比=%s" % (ss["n"], _fpct(ss["avg"]), _fpct(ss["win"])))
    hint = "双信号平均/胜率优于单一方向时, 说明反向(涨幅)与热搜双向互证有效;"
    if sd["n"] >= 3 and ss["n"] >= 3 and sd["avg"] is not None and ss["avg"] is not None:
        if sd["avg"] > ss["avg"]:
            hint += " 建议维持/提高 --pct 阈值聚焦双信号。"
        else:
            hint += " 建议放宽阈值或调整热点匹配(当前双信号未优于单一)。"
    lines.append(hint)
    text = chr(10).join(lines)
    if args.json:
        print(json.dumps({"records": len(records), "ok": len(ok_rows), "stats": {"double": sd, "single": ss}, "rows": results}, ensure_ascii=False, indent=1))
    else:
        print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + chr(10))
        print("已写: %s" % args.out)
    return 0


def cmd_runlog(args):
    action = (args.action or "review").lower()
    if action == "append":
        return runlog_append(args)
    if action == "review":
        return runlog_review(args)
    print("unknown runlog action: %s" % action)
    return 2


def build_parser():
    p = argparse.ArgumentParser(prog="meme_radar.py", description="meme 币侦察: 热搜 + DexScreener")
    sub = p.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("hot", help="聚合头条/哔哩/百度热搜, 输出反常度评分")
    h.add_argument("--top", type=int, default=15, help="输出条数(默认 15)")
    h.add_argument("--sources", default="toutiao,bilibili,baidu", help="逗号分隔源: toutiao,bilibili,baidu")
    h.add_argument("--state", default=default_state_path(), help="榜单快照状态文件(默认用户状态目录; 传 none 关闭对比)")
    h.add_argument("--min-anomaly", type=int, default=4, help="反常度阈值(默认 4; 首次运行自动降为 2)")
    h.add_argument("--out", default=None, help="JSON 存档目录")
    h.add_argument("--json", action="store_true", help="stdout 输出 JSON")
    h.set_defaults(func=cmd_hot)
    s = sub.add_parser("scan", help="关键词族检索 DexScreener")
    s.add_argument("--kw", nargs="*", default=[], help="关键词变体(中文/拼音/英文/缩写)")
    s.add_argument("--min-liq", type=finite_nonnegative, default=10000.0, help="最小流动性 USD(默认 10000)")
    s.add_argument("--min-mcap", type=finite_nonnegative, default=0.0, help="最小市值 USD")
    s.add_argument("--max-age-hours", type=finite_nonnegative, default=None, help="最长币龄(小时), 不传不限")
    s.add_argument("--delay", type=finite_nonnegative, default=DELAY, help="请求间隔秒(默认 1.0)")
    s.add_argument("--timeout", type=finite_positive, default=TIMEOUT, help="请求超时秒")
    s.add_argument("--out", default=None, help="JSON 存档目录")
    s.add_argument("--json", action="store_true", help="stdout 输出 JSON")
    s.set_defaults(func=cmd_scan)
    g = sub.add_parser("gainers", help="反向方向: 各链 24h 涨幅榜(GeckoTerminal 热门池)")
    g.add_argument("--pct", type=finite_nonnegative, default=50.0, help="涨幅阈值 %% (默认 50, 即只报 24h >50%%)")
    g.add_argument("--networks", default=",".join(MEME_NETWORKS), help="逗号分隔网络")
    g.add_argument("--limit", type=int, default=20, help="最多输出条数(默认 20; 0=全部)")
    g.add_argument("--delay", type=finite_nonnegative, default=DELAY, help="请求间隔秒(默认 1.0)")
    g.add_argument("--timeout", type=finite_positive, default=TIMEOUT, help="请求超时秒")
    g.add_argument("--out", default=None, help="JSON 存档目录")
    g.add_argument("--json", action="store_true", help="stdout 输出 JSON")
    g.set_defaults(func=cmd_gainers)
    rl = sub.add_parser("runlog", help="双向监测记录与回溯 (append 入库 / review 命中率)")
    rl.add_argument("--action", default="review", choices=("append", "review"))
    rl.add_argument("--input", default=None, help="append: 要入库的 monitor JSON 文件")
    rl.add_argument("--log", default=None, help="runlog 文件路径(默认 ~/.dsh/meme-radar/runlog.jsonl)")
    rl.add_argument("--limit", type=int, default=0, help="review: 最多回溯池数(0=全部)")
    rl.add_argument("--delay", type=finite_nonnegative, default=DELAY, help="review 请求间隔秒(默认 1.0)")
    rl.add_argument("--timeout", type=finite_positive, default=TIMEOUT, help="请求超时秒")
    rl.add_argument("--out", default=None, help="review: 报告保存路径")
    rl.add_argument("--json", action="store_true", help="review: stdout 输出 JSON")
    rl.set_defaults(func=cmd_runlog)
    return p


def main(argv=None):
    reconfigure_out()
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except (JsonSerializationError, TextEncodingError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
