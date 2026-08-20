# Meme Radar

Meme Radar is an evidence-first agent skill for investigating whether Chinese social trends or hot searches have corresponding meme-coin candidates. It presents results as due-diligence research priorities and does not execute transactions or operate wallets.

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

Set the repository root to the absolute path where you cloned this repository. Set a project root only when installing at project scope:

```bash
repo_root=/absolute/path/to/meme-radar-skill
project_root=/absolute/path/to/project
```

Before any manual copy or symlink, confirm the destination is absent. Manual copy relies on you enforcing that precondition: `cp -R` itself does not preflight the destination or provide no-clobber behavior, and may create a nested copy if the destination exists.

For a copied installation, use the pair matching your host and scope:

```bash
# Codex user
mkdir -p "$HOME/.agents/skills"
cp -R "$repo_root/skills/meme-radar" "$HOME/.agents/skills/meme-radar"
# Claude Code user
mkdir -p "$HOME/.claude/skills"
cp -R "$repo_root/skills/meme-radar" "$HOME/.claude/skills/meme-radar"
# DSH user
mkdir -p "$HOME/.dsh/skills"
cp -R "$repo_root/skills/meme-radar" "$HOME/.dsh/skills/meme-radar"
# Codex project
mkdir -p "$project_root/.agents/skills"
cp -R "$repo_root/skills/meme-radar" "$project_root/.agents/skills/meme-radar"
# Claude Code project
mkdir -p "$project_root/.claude/skills"
cp -R "$repo_root/skills/meme-radar" "$project_root/.claude/skills/meme-radar"
# DSH project
mkdir -p "$project_root/.dsh/skills"
cp -R "$repo_root/skills/meme-radar" "$project_root/.dsh/skills/meme-radar"
```

For local development, after confirming the destination is absent, use the corresponding symlink alternative:

```bash
# Codex user
mkdir -p "$HOME/.agents/skills"
ln -s "$repo_root/skills/meme-radar" "$HOME/.agents/skills/meme-radar"
# Claude Code user
mkdir -p "$HOME/.claude/skills"
ln -s "$repo_root/skills/meme-radar" "$HOME/.claude/skills/meme-radar"
# DSH user
mkdir -p "$HOME/.dsh/skills"
ln -s "$repo_root/skills/meme-radar" "$HOME/.dsh/skills/meme-radar"
# Codex project
mkdir -p "$project_root/.agents/skills"
ln -s "$repo_root/skills/meme-radar" "$project_root/.agents/skills/meme-radar"
# Claude Code project
mkdir -p "$project_root/.claude/skills"
ln -s "$repo_root/skills/meme-radar" "$project_root/.claude/skills/meme-radar"
# DSH project
mkdir -p "$project_root/.dsh/skills"
ln -s "$repo_root/skills/meme-radar" "$project_root/.dsh/skills/meme-radar"
```

The repository installer uses copy mode by default and can preview all destinations:

```bash
python3 "$repo_root/scripts/install_skill.py" --host codex --dry-run
python3 "$repo_root/scripts/install_skill.py" --host claude --mode symlink --dry-run
python3 "$repo_root/scripts/install_skill.py" --host all --project "$project_root" --dry-run
```

The installer resolves its bundled payload relative to its own file, so these commands work from an unrelated current directory. Remove `--dry-run` only after reviewing the printed destinations; existing destinations, including broken symlinks, are never replaced.

`--host all` preflights known conflicts before any write, but installation is deliberately non-transactional after the first final destination claim. If a runtime failure occurs, the installer preserves earlier successful destinations and the current partial or ownership-unknown destination. Its stderr classifies exact paths as `installed/preserved`, `partial-or-ownership-unknown/preserved`, `failed/not installed`, or `not attempted`. Always inspect every listed path before explicit removal.

Automatic cleanup is intentionally disabled because ownership cannot be established atomically across supported platforms. Copy mode assumes trusted destination parents and namespaces are not concurrently renamed or replaced during installation. Exclusive child creation prevents normal leaf overwrites, but it does not solve hostile concurrent ancestor replacement.

## Direct CLI use

Run the bundled scanner from the repository root:

```bash
python3 skills/meme-radar/scripts/meme_radar.py hot --top 15 --state none
python3 skills/meme-radar/scripts/meme_radar.py scan \
  --kw 牛来 niulai "niu lai" "bull comes" NIU
python3 skills/meme-radar/scripts/meme_radar.py scan --kw 牛来 niulai --json
```

The public commands are `hot` and `scan`. The script uses Python 3.9+ standard-library code and currently calls the documented trend endpoints plus DexScreener. It does not automatically fall back to GeckoTerminal or a host web-search capability.

For every result, preserve capture timestamps, source successes and failures, and direct market-data links. A same-name result is not proof of authenticity: separate exact candidates from namesake noise, distinguish a real no-match result from source data being unavailable, and use the score only as a research-priority ranking (`高优先级尽调` / `观察` / `回避`).

风险提示：结果仅用于市场信息侦察，不是个性化投资建议。决策前须独立核验合约地址、持有人分布、可卖出性与流动性；本工具不会执行交易。

## Troubleshooting and maintenance

- Use Python 3.9 or newer. `hot` and `scan` need outbound HTTPS access to the documented public trend and market-data endpoints; a firewall, proxy, or unavailable source can produce a partial or unavailable result.
- Hot-list state defaults to `$XDG_STATE_HOME/meme-radar/hot-state.json`, or `~/.local/state/meme-radar/hot-state.json` when `XDG_STATE_HOME` is unset. Set `MEME_RADAR_STATE` to override that location; pass `--state none` to disable state reads and writes.
- Exit code `0` means the request completed (including a partial-source result); exit code `2` means the request was invalid or required sources were unavailable.
- For upgrades, a copied installation must be copied to a new destination or removed first; a symlink follows the repository immediately. The installer refuses to overwrite existing destinations, including broken symlinks, so review its dry-run before changing an installation.
- Run the local suite with `python3 -m unittest discover -s tests -v`.
- Files under `examples/reports/` are historical snapshots, not live market evidence; their timestamps and raw observations are preserved for archival examples.

## Compatibility

Codex and Claude Code receive runtime discovery smoke tests. DSH receives byte-identical layout and contract validation because no DSH client executable is installed on this machine.

## Example reports

See `examples/reports/` for historical, non-current snapshots captured on 2026-08-17; their timestamps and raw observations are preserved as archival evidence only.

## License

MIT © 2026 sheshixuan
