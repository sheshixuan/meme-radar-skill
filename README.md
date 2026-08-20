# Meme Radar

Meme Radar is an evidence-first agent skill for investigating whether Chinese social trends or hot searches have corresponding meme-coin candidates. It is market reconnaissance, not investment advice: it does not execute transactions, operate wallets, or give personalized position, entry, or stop-loss instructions.

## Canonical package

`skills/meme-radar/` is the only installable payload. It contains the portable `SKILL.md`, the bundled Python scanner, and Codex presentation metadata. Historical report snapshots are examples, not current market evidence.

```text
skills/meme-radar/
├── SKILL.md
├── agents/openai.yaml
└── scripts/meme_radar.py
examples/reports/
```

## Host locations and invocation

- Codex user: `~/.agents/skills/meme-radar`
- Codex project: `.agents/skills/meme-radar`
- Codex invocation: `$meme-radar`
- Claude Code user: `~/.claude/skills/meme-radar`
- Claude Code project: `.claude/skills/meme-radar`
- Claude Code invocation: `/meme-radar`
- DSH user: `~/.dsh/skills/meme-radar`
- DSH project: `.dsh/skills/meme-radar`
- DSH invocation: `meme-radar`

Choose one manual installation alternative for the destination appropriate to your host and scope:

- Copy: `cp -R skills/meme-radar ~/.agents/skills/meme-radar`
- Symlink for local development: `ln -s "$(pwd)/skills/meme-radar" ~/.agents/skills/meme-radar`
- Repository installer (copy is the default):

  ```bash
  python3 scripts/install_skill.py --host codex --dry-run
  python3 scripts/install_skill.py --host claude --mode symlink --dry-run
  python3 scripts/install_skill.py --host all --project "$PWD" --dry-run
  ```

  The installer resolves its bundled payload relative to its own file, so an absolute invocation such as `python3 /path/to/meme-radar-skill/scripts/install_skill.py --host all --dry-run` works from an unrelated current directory. Remove `--dry-run` only after reviewing the printed destinations; existing destinations, including broken symlinks, are never replaced.

The copy and symlink examples use the Codex user destination. Substitute one of the documented Claude Code or DSH destinations when installing for those hosts.

## Direct CLI use

Run the bundled scanner from the repository root:

```bash
python3 skills/meme-radar/scripts/meme_radar.py hot --top 15 --state none
python3 skills/meme-radar/scripts/meme_radar.py scan \
  --kw 牛来 niulai "niu lai" "bull comes" NIU
python3 skills/meme-radar/scripts/meme_radar.py scan --kw 牛来 niulai --json
```

The public commands are `hot` and `scan`. The script uses Python 3.9+ standard-library code and currently calls the documented trend endpoints plus DexScreener. It does not automatically fall back to GeckoTerminal or a host web-search capability.

For every result, preserve capture timestamps, source successes and failures, and direct market-data links. A same-name result is not proof of authenticity: separate exact candidates from namesake noise, and distinguish a real no-match result from source data being unavailable. Independently verify the exact contract, liquidity, sellability, holder distribution, and topic-to-token connection before any decision.

## Compatibility

Codex and Claude Code receive runtime discovery smoke tests. DSH receives byte-identical layout and contract validation because no DSH client executable is installed on this machine.

## Example reports

See `examples/reports/` for historical snapshots captured on 2026-08-17.

## License

MIT © 2026 sheshixuan
