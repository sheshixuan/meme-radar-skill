---
name: meme-radar
description: Use when investigating whether a Chinese social trend, hot search, meme, or catchphrase has a corresponding meme coin, or when scanning current trend sources for anomalous topics and ranking token matches for due diligence. Do not use for trade execution, wallet operations, or personalized buy or sell instructions.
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

## Report requirements and safety boundary

Report the UTC and Beijing capture times, successful source names, failed source names with errors, keyword variants, and direct market-data links for every material candidate. Clearly distinguish a successful search with no match from data unavailable because sources failed.

Never execute a transaction, connect or operate a wallet, or provide position sizing, entry, stop-loss, or personalized buy/sell instructions. Present findings as evidence-backed reconnaissance, not investment advice. Before any user decision, require independent verification of the exact contract, liquidity, sellability, holder distribution, and the link between the social trend and the token.
