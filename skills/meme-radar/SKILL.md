---
name: meme-radar
description: Use when investigating whether a Chinese social trend, hot search, meme, or catchphrase has a corresponding meme coin, or when scanning current trend sources for anomalous topics and ranking token matches for due diligence. Do not use for transaction execution or wallet operations.
license: MIT
compatibility: Requires Python 3.9+ and outbound HTTPS access to public trend and market-data endpoints.
metadata:
  author: "sheshixuan"
  version: "2.0.0"
---

# Meme Radar

Use this skill for market reconnaissance: investigate whether a Chinese trend has corresponding DEX tokens, or scan current trend sources for anomalous topics. A same-name match is evidence to investigate, never proof of an official or authentic token.

## Resolve and run the bundled scanner

Take the concrete absolute location of the `SKILL.md` that the host loaded. Resolve `scripts/meme_radar.py` from that file's parent directory, then invoke the resulting absolute script path. Do not resolve the script from the user's current working directory.

For example, after resolving that path, run commands in this form:

```bash
python3 "$resolved_script" hot --top 15 --state none
python3 "$resolved_script" scan --kw 牛来 niulai "niu lai" "bull comes" NIU
```

In Claude Code, `${CLAUDE_SKILL_DIR}` may be a convenient way to locate the loaded skill, but the loaded `SKILL.md` path remains the portable source of truth. The scanner retains its public `hot` and `scan` subcommands.

## Investigation workflow

1. For a user-provided topic, derive a small keyword set: Chinese name, pinyin variants, a relevant translation, and a common abbreviation when justified. Use the host's web-search capability, if available, only to clarify the trend or find corroborating public evidence.
2. For a hot-list scan, inspect the anomalous candidates and select only a few relevant topics. If all requested trend sources fail, say the data is unavailable; do not convert the outage into “no trends” or “no tokens.”
3. Treat script results as candidate matches. Separate exact matches from partial or namesake noise, and state when no official topic-to-contract connection can be verified.

The script currently calls the documented trend endpoints and DexScreener. GeckoTerminal and host web search are agent-guided fallbacks when needed; they are not automatic script features.

## Bidirectional verification (reverse direction)

The forward direction maps a hot topic to candidate tokens. For market-led signals, run the reverse direction:

```bash
python3 "$resolved_script" gainers --pct 50 --limit 20
```

`gainers` lists chain pools whose 24h change exceeds the threshold (GeckoTerminal trending pools across Solana / BSC / Ethereum / Base / TRON). For the top gainers, use host web search to check whether a corresponding news item or social trend explains the move, and cross-reference the base token name/symbol against the current hot-search terms. When a pool is up >50% **and** its name/symbol also appears in hot search or a matching news item, report it as a high-confidence `[双信号]` (double-signal); a pump with no matching news is "市场发烧 / 题材待查" and lower priority. Use this bidirectional evidence to recalibrate which topics the market actually endorses.

The bundled `monitor_notify.py` runs both directions (`hot` + `gainers`) every hour and cross-marks double-signals with a macOS notification, then auto-appends the snapshot to the runlog (`~/.dsh/meme-radar/runlog.jsonl`) via `runlog --action append`. You may also run it manually: `python3 "$resolved_monitor" --pct 50`. Periodically run `runlog --action review --limit 20` to backtest whether double-signal pools outperformed single-direction ones and to tune `--pct` / the hot-topic matcher.

## Report requirements and safety boundary

Report the UTC and Beijing capture times, successful source names, failed source names with errors, keyword variants, and direct market-data links for every material candidate. Clearly distinguish a successful search with no match from data unavailable because sources failed.

Use `高优先级尽调`, `观察`, and `回避` (including `回避(红旗)`) only as research-priority risk tiers, never as transaction guidance. Present findings as evidence-backed reconnaissance rather than personalized investment advice.

风险提示：结果仅用于市场信息侦察，不是个性化投资建议。决策前须独立核验合约地址、持有人分布、可卖出性与流动性；本工具不会执行交易。
