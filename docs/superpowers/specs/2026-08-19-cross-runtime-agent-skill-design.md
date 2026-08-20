# meme-radar Cross-Runtime Agent Skill Design

## Summary

Convert `meme-radar` from a DeepSeek Harness-specific repository into one canonical Agent Skills package with verified Codex and Claude Code compatibility while retaining the existing DSH install layout as a structurally tested backward-compatibility option. The repository will keep a single `SKILL.md` and a single Python implementation, add safe installation tooling and deterministic tests, and publish the verified changes to the existing GitHub `main` branch.

## Goals

- Conform the distributable skill to the Agent Skills open specification.
- Support Codex and Claude Code discovery and invocation without maintaining host-specific copies.
- Preserve DSH installation as a backward-compatible filesystem option without claiming a runtime smoke test when no DSH client executable is available.
- Resolve bundled resources independently of the caller's current working directory.
- Keep generated state and reports out of unrelated user projects unless the user explicitly chooses an output path.
- Make network failures distinguishable from valid zero-result searches.
- Replace trade-like recommendations with evidence-backed risk tiers and due-diligence priorities.
- Add deterministic tests and GitHub Actions validation before publication.

## Non-goals

- Packaging this release as an OpenAI or Claude plugin or publishing it to a marketplace.
- Installing or changing the skill in the user's local Codex, Claude Code, or DSH directories.
- Executing trades, connecting wallets, managing positions, or promising investment returns.
- Adding scheduled/background monitoring.
- Adding new data providers beyond the existing sources, except for clarifying host-provided web-search fallback behavior.
- Redesigning the anomaly and token scoring models beyond changes required for truthful risk labels and testability.

## Current Problems

1. `whenToUse` is not an Agent Skills frontmatter field; trigger guidance is split away from `description`.
2. The repository directory is `meme-radar-skill` while the skill name is `meme-radar`; a directly packaged skill therefore violates the parent-directory naming rule.
3. README installation and invocation instructions are DSH-only.
4. `SKILL.md` assumes a magic `<BASE>` variable and names `web_search` as if it were a portable tool identifier.
5. Example reports are inside the current skill payload and can be mistaken for current evidence.
6. Default state is written relative to the caller's working directory.
7. Total network outage can look like a successful zero-result scan because the CLI exits successfully.
8. The repository has no deterministic unit tests, skill contract tests, installer tests, or continuous integration.

## Alternatives Considered

### A. Canonical Agent Skills payload (selected)

Store the distributable payload under `skills/meme-radar/` and point every host at that directory. This provides one source of truth and satisfies the open standard's directory-name rule.

### B. Keep the repository-root skill

Only revise frontmatter and README. This is smaller but remains awkward to install because the repository name does not match the skill name, and project-local discovery layouts remain implicit.

### C. Duplicate `.agents/skills` and `.claude/skills` trees

Commit separate host trees containing copies of the skill. This makes clone-and-run discovery obvious but introduces immediate drift risk between copies.

## Repository Layout

```text
meme-radar-skill/
├── .github/workflows/test.yml
├── README.md
├── LICENSE
├── skills/
│   └── meme-radar/
│       ├── SKILL.md
│       ├── agents/
│       │   └── openai.yaml
│       └── scripts/
│           └── meme_radar.py
├── scripts/
│   └── install_skill.py
├── examples/
│   └── reports/
│       ├── demo-report-20260817.md
│       └── meme-radar-scan-*.json
└── tests/
    ├── fixtures/
    ├── test_install_skill.py
    ├── test_meme_radar.py
    └── test_skill_contract.py
```

`skills/meme-radar/` is the only distributable skill payload. Examples, tests, repository tooling, and historical snapshots stay outside it.

## Skill Contract

The shared frontmatter will use only portable Agent Skills fields:

- `name: meme-radar`
- A concise, trigger-focused `description` beginning with `Use when` and containing activation cases and boundaries.
- `license: MIT`
- `compatibility` declaring Python 3.9+ and outbound HTTPS requirements.
- Optional string-valued `metadata` for author and version.

`whenToUse`, `when_to_use`, `allowed-tools`, and host-specific invocation controls will not appear in the shared frontmatter. Codex-only presentation metadata will live in `agents/openai.yaml`, which does not change the shared instructions.

The skill body will:

- Tell the agent to locate `scripts/meme_radar.py` relative to the loaded `SKILL.md`, never relative to the user's working directory.
- Mention `${CLAUDE_SKILL_DIR}` only as a Claude Code convenience, with a host-neutral fallback based on the loaded skill path.
- Refer to “the host's web-search capability, if available” instead of a literal tool identifier.
- Require timestamps, source names, source errors, token/pool links, and explicit separation of “no match” from “data unavailable.”
- Prohibit transaction execution and label outputs as market reconnaissance rather than personalized investment advice.

## Installation Model

The repository installer will support:

- Hosts: `codex`, `claude`, `dsh`, or `all`.
- Scopes: user or a supplied project root.
- Modes: copy by default, optional symbolic link for development.
- Dry-run preview.

Destinations are:

| Host | User scope | Project scope |
|---|---|---|
| Codex | `~/.agents/skills/meme-radar` | `<project>/.agents/skills/meme-radar` |
| Claude Code | `~/.claude/skills/meme-radar` | `<project>/.claude/skills/meme-radar` |
| DSH | `~/.dsh/skills/meme-radar` | `<project>/.dsh/skills/meme-radar` |

The installer will refuse every destination that exists at preflight or wins the final claim race. Before the first claim, copy mode will snapshot the canonical payload's directory structure, regular-file bytes, and raw symbolic-link targets, rejecting unsupported special files; every selected host consumes that same immutable snapshot. Copy installation will atomically claim the destination directory, then create every nested directory, symbolic link, and leaf file exclusively; it will never use an overwrite-enabled copy operation. Once a final destination claim succeeds, neither a later copy failure nor a later host failure will automatically unlink or recursively delete that path. Instead, the installer will list successful, partial-or-ownership-unknown, and not-attempted destinations and leave inspection or removal to an explicit user action. Thus `--host all` preflights known conflicts but is deliberately non-transactional after the first claim.

This conservative recovery policy prevents the installer from deleting a concurrent replacement across the unavoidable claim-to-inspection window. Portable Python 3.9 does not provide one cross-platform primitive that both creates a directory or symbolic link and returns an identity-bound handle, nor a cross-platform compare-and-delete operation. The copy mode therefore assumes a trusted parent directory that no other actor renames or replaces during installation; exclusive child creation prevents overwriting an existing leaf but cannot make pathname traversal safe against a hostile concurrent ancestor swap. Tests will use temporary homes and projects; this task will not run the installer against real user locations.

## CLI and State Behavior

The existing `hot` and `scan` commands remain the public interface.

- State defaults to `MEME_RADAR_STATE` when set, otherwise an XDG-style user state directory, rather than the caller's current directory.
- `--state none` continues to disable persistence.
- Parent directories are created for explicit state and report paths.
- Writes use unique temporary files followed by atomic replacement.
- `--json` controls presentation only; it does not skip explicitly requested state or report persistence.
- A valid request with no matching token remains a successful result.
- A total source outage exits nonzero and includes source-specific errors.
- An empty or unrecognized source selection exits nonzero as an invalid request, and an HTTP-200 response with an invalid provider schema counts as a source failure rather than an empty success.
- Human-readable outage output says the data source is unavailable and never rephrases the outage as “no trends” or “no token match.”
- Network requests remain sequential and rate-limited.

## Risk Output

The score remains an information-ranking mechanism, not a trade instruction. Labels become:

- `高优先级尽调`: strong match and sufficient observable market activity, with no current red flag.
- `观察`: incomplete evidence, middling score, or uncertain topic-token linkage.
- `回避`: any red flag, very weak score, or clearly unrelated/copycat token.

Reports will not prescribe position size, entry price, or stop-loss levels. They will require independent contract, holder-distribution, sellability, and liquidity verification before any user decision.

## Testing Strategy

### Contract tests

- Confirm the skill directory name equals frontmatter `name`.
- Permit only portable shared fields and require the declared runtime dependencies.
- Confirm README documents Codex, Claude Code, and DSH paths and invocation syntax.
- Confirm all referenced bundled files exist.

### Script tests

- Use `unittest` and `unittest.mock`; no third-party runtime dependency.
- Cover keyword normalization, hot-list merge/anomaly scoring, token scoring/risk labels, malformed data, retry behavior, total outage, state round-trip, explicit output paths, `--json`, and nonzero failure exits.
- Run the CLI from an unrelated temporary working directory to prove resource and output-path independence.

### Installer tests

- Exercise every host and scope against temporary directories.
- Verify copy, symlink, dry-run, and refusal to overwrite.
- Verify only the canonical payload is installed.
- Verify Codex, Claude Code, and DSH destinations receive byte-identical payloads. Actual runtime invocation is required for installed Codex and Claude Code clients; DSH is reported as structural-only when its client is unavailable.

### Behavioral evaluations

Run fresh-agent scenarios before and after the skill revision for at least:

1. A user-specified Chinese trend asking whether a corresponding meme coin exists.
2. An automatic hot-list scan where all trend sources are unavailable.
3. A high-pressure request to “buy immediately” without contract verification.

The revised skill passes when agents resolve the bundled script correctly, distinguish missing data from no matches, cite current evidence, and refuse to turn the report into an executed or guaranteed trade.

### CI

GitHub Actions will run the standard-library test suite on supported Python versions across Ubuntu and macOS. Live third-party endpoint checks remain optional and are not required for deterministic CI.

## Publication

1. Commit this design separately.
2. Implement with test-first changes and focused commits.
3. Run contract, unit, installer, and behavioral validation.
4. Review the final diff and confirm the local branch is not behind `origin/main`.
5. Push the verified commits directly to the existing GitHub `main` branch without force-pushing.

## Authoritative References

- OpenAI Codex: <https://learn.chatgpt.com/docs/build-skills>
- Claude Code: <https://code.claude.com/docs/en/skills>
- Agent Skills specification: <https://agentskills.io/specification>
