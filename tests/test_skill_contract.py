import json
import re
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skills" / "meme-radar"
SKILL = SKILL_DIR / "SKILL.md"
DISTRIBUTION_FILES = {
    "README": ROOT / "README.md",
    "canonical skill": SKILL,
    "scanner source": SKILL_DIR / "scripts" / "meme_radar.py",
    "Markdown example": ROOT / "examples" / "reports" / "demo-report-20260817.md",
    "JSON snapshot 153518": ROOT / "examples" / "reports" / "meme-radar-scan-20260817T153518Z.json",
    "JSON snapshot 153526": ROOT / "examples" / "reports" / "meme-radar-scan-20260817T153526Z.json",
    "JSON snapshot 153534": ROOT / "examples" / "reports" / "meme-radar-scan-20260817T153534Z.json",
}
DUE_DILIGENCE_NOTICE = (
    "风险提示：结果仅用于市场信息侦察，不是个性化投资建议。"
    "决策前须独立核验合约地址、持有人分布、可卖出性与流动性；本工具不会执行交易。"
)


def top_level_frontmatter(path):
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise AssertionError("SKILL.md must start with YAML frontmatter")
    block = text.split("---\n", 2)[1]
    fields = {}
    for line in block.splitlines():
        if line and not line[0].isspace() and ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip().strip("\"'")
    return fields, text


class SkillContractTests(unittest.TestCase):
    def test_user_facing_distribution_uses_risk_tiers_and_shared_notice(self):
        # Catches trade prescriptions or a missing notice in any published human or JSON artifact.
        texts = {name: path.read_text(encoding="utf-8") for name, path in DISTRIBUTION_FILES.items()}
        combined_text = "\n".join(texts.values())
        for forbidden in (
            "关注·轻仓",
            "≤2%",
            "止损",
            "立即离场",
            "分档购买建议",
        ):
            self.assertNotIn(forbidden, combined_text)
        for name, text in texts.items():
            with self.subTest(distribution_file=name):
                self.assertIn(DUE_DILIGENCE_NOTICE, text)
        for required in ("合约地址", "持有人分布", "可卖出性", "流动性"):
            self.assertIn(required, DUE_DILIGENCE_NOTICE)

    def test_canonical_payload_and_portable_frontmatter(self):
        self.assertTrue(SKILL.is_file(), "canonical SKILL.md is missing")
        fields, text = top_level_frontmatter(SKILL)
        self.assertEqual("meme-radar", fields["name"])
        self.assertEqual(fields["name"], SKILL_DIR.name)
        self.assertRegex(fields["name"], r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
        self.assertLessEqual(len(fields["name"]), 64)
        self.assertTrue(fields["description"].startswith("Use when "))
        self.assertLessEqual(len(fields["description"]), 1024)
        self.assertEqual(
            {"name", "description", "license", "compatibility", "metadata"},
            set(fields),
        )
        self.assertEqual("MIT", fields["license"])
        self.assertIn("Python 3.9+", fields["compatibility"])
        self.assertIn("outbound HTTPS", fields["compatibility"])
        frontmatter = text.split("---\n", 2)[1]
        metadata_lines = re.findall(
            r'^  [a-z0-9_-]+: "[^"]+"$',
            frontmatter,
            flags=re.MULTILINE,
        )
        self.assertEqual(2, len(metadata_lines))
        metadata = dict(re.findall(
            r'^  ([a-z0-9_-]+): "([^"]+)"$',
            frontmatter,
            flags=re.MULTILINE,
        ))
        self.assertEqual(
            {"author": "sheshixuan", "version": "2.0.0"},
            metadata,
        )
        for forbidden in ("whenToUse:", "when_to_use:", "allowed-tools:"):
            self.assertNotIn(forbidden, text)
        for forbidden in ("<BASE>", "<SKILL_DIR>"):
            self.assertNotIn(forbidden, text)

    def test_repository_has_one_skill_manifest(self):
        manifests = subprocess.check_output(
            ["git", "ls-files", "*SKILL.md"],
            cwd=str(ROOT),
            text=True,
        ).splitlines()
        self.assertEqual(["skills/meme-radar/SKILL.md"], manifests)

    def test_required_payload_files_exist(self):
        for relative in (
            "SKILL.md",
            "scripts/meme_radar.py",
            "agents/openai.yaml",
        ):
            self.assertTrue((SKILL_DIR / relative).is_file(), relative)
        _, text = top_level_frontmatter(SKILL)
        references = set(re.findall(
            r'(?<![A-Za-z0-9_/])((?:scripts|references|assets)/[A-Za-z0-9_./-]+)',
            text,
        ))
        for relative in references:
            self.assertTrue((SKILL_DIR / relative).exists(), relative)

    def test_openai_metadata_matches_local_schema(self):
        text = (SKILL_DIR / "agents/openai.yaml").read_text(encoding="utf-8")
        interface_keys = set(re.findall(r'^  ([a-z_]+):', text, re.MULTILINE))
        self.assertEqual(
            {"display_name", "short_description", "default_prompt"},
            interface_keys,
        )
        interface = dict(re.findall(
            r'^  ([a-z_]+): "([^"]+)"$', text, re.MULTILINE,
        ))
        self.assertEqual(
            {
                "display_name": "Meme Radar",
                "short_description": "追踪中文热点并核验相关 meme 币的证据、来源与尽调风险分档",
                "default_prompt": (
                    "Use $meme-radar to investigate a social trend and report "
                    "evidence-backed token matches and risks."
                ),
            },
            interface,
        )
        self.assertGreaterEqual(len(interface["short_description"]), 25)
        self.assertLessEqual(len(interface["short_description"]), 64)

    def test_skill_resolves_bundled_script_and_preserves_safety_boundary(self):
        _, text = top_level_frontmatter(SKILL)
        self.assertRegex(
            text,
            r"concrete absolute location of the `SKILL\.md` that the host loaded",
        )
        self.assertRegex(
            text,
            r"Resolve `scripts/meme_radar\.py` from that file's parent directory",
        )
        self.assertIn("resulting absolute script path", text)

        commands = re.findall(r'^python3\s+(.+)$', text, flags=re.MULTILINE)
        self.assertTrue(commands, "skill must show a scanner invocation")
        for command in commands:
            self.assertTrue(
                command.startswith('"$resolved_script" '),
                "scanner commands must use the resolved absolute script path",
            )
            self.assertNotRegex(
                command,
                r"(?:^|\s)(?:\.?/)?scripts/meme_radar\.py(?:\s|$)",
            )

        self.assertEqual(1, text.count("${CLAUDE_SKILL_DIR}"))
        self.assertRegex(
            text,
            r"\$\{CLAUDE_SKILL_DIR\}` may be a convenient way.*?"
            r"loaded `SKILL\.md` path remains the portable source of truth",
        )
        self.assertNotRegex(text, r"\bweb_search\b")
        self.assertRegex(
            text,
            r"GeckoTerminal and host web search are agent-guided fallbacks.*?"
            r"not automatic script features",
        )

        for required in (
            "research-priority risk tiers",
            "personalized investment advice",
            DUE_DILIGENCE_NOTICE,
        ):
            self.assertIn(required, text)

    def test_readme_documents_all_hosts(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for expected in (
            "Codex user: `~/.agents/skills/meme-radar`",
            "Codex project: `.agents/skills/meme-radar`",
            "Claude Code user: `~/.claude/skills/meme-radar`",
            "Claude Code project: `.claude/skills/meme-radar`",
            "DSH user: `~/.dsh/skills/meme-radar`",
            "DSH project: `.dsh/skills/meme-radar`",
            "Codex invocation: `$meme-radar`",
            "Claude Code invocation: `/meme-radar`",
            "DSH invocation: `meme-radar`",
        ):
            self.assertIn(expected, readme)

    def test_demo_rows_use_snapshot_market_evidence_without_authenticity_claims(self):
        # Catches historical same-name observations being shipped without their exact evidence links.
        snapshots = sorted(
            (ROOT / "examples" / "reports").glob(
                "meme-radar-scan-20260817T*.json"
            )
        )
        self.assertEqual(3, len(snapshots))

        observations = {}
        for path in snapshots:
            payload = json.loads(path.read_text(encoding="utf-8"))
            for candidate in payload["main"]:
                address = candidate["token"]["address"]
                short_address = (
                    "%s…%s" % (address[:6], address[-4:])
                    if len(address) > 12
                    else address
                )
                key = (
                    candidate["role_kw"],
                    candidate["token"]["symbol"],
                    short_address,
                )
                self.assertNotIn(key, observations, "ambiguous snapshot candidate")
                observations[key] = candidate

        report = (ROOT / "examples" / "reports" / "demo-report-20260817.md").read_text(
            encoding="utf-8"
        )
        table = report.split("## 二、主表", 1)[1].split("## 三、尽调说明", 1)[0]
        report_rows = []
        for line in table.splitlines():
            if not line.startswith("|"):
                continue
            cells = [cell.strip() for cell in line[1:-1].split("|")]
            if not cells or cells[0] == "关键词" or all(
                set(cell) <= {"-", ":"} for cell in cells
            ):
                continue
            self.assertEqual(15, len(cells), line)
            report_rows.append(cells)

        self.assertEqual(9, len(report_rows))
        for cells in report_rows:
            token_match = re.fullmatch(r"(.+?)\s+\(([^()]*)\)", cells[1])
            self.assertIsNotNone(token_match, cells[1])
            token_label, short_address = token_match.groups()
            key = (cells[0], token_label, short_address)
            self.assertIn(key, observations, "report row has no preserved observation")
            candidate = observations[key]
            expected_evidence = candidate.get("url") or "证据不完整(%s/%s)" % (
                candidate["token"]["symbol"],
                candidate["chainId"],
            )
            self.assertEqual(expected_evidence, cells[-1])

        self.assertNotIn("疑似正主", report)
        self.assertNotIn("爆点→发币", report)
        self.assertRegex(report, r"未核验到.*官方话题.*合约地址.*关联")
        self.assertIn(
            "examples/reports/meme-radar-scan-20260817T*.json",
            report,
        )
        self.assertNotIn("JSON 存档: reports/meme-radar", report)

    def test_readme_manual_install_uses_absolute_source_and_creates_every_parent(self):
        # Catches copy/symlink examples depending on CWD or assuming destination parents exist.
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        manual = readme.split("Choose one manual installation", 1)[1].split(
            "## Direct CLI", 1
        )[0]
        self.assertIn("repo_root=/absolute/path/to/meme-radar-skill", manual)
        self.assertIn("project_root=/absolute/path/to/project", manual)
        self.assertNotIn("$(pwd)", manual)
        self.assertNotIn("$PWD", manual)
        self.assertIn("after confirming the destination is absent", manual)
        self.assertIn(
            "Before any manual copy or symlink, confirm the destination is absent.",
            manual,
        )
        self.assertIn(
            "Manual copy relies on you enforcing that precondition",
            manual,
        )
        self.assertIn(
            "`cp -R` itself does not preflight the destination or provide "
            "no-clobber behavior",
            manual,
        )
        self.assertIn("may create a nested copy if the destination exists", manual)
        self.assertNotIn(
            "commands below intentionally do not merge with or replace",
            manual,
        )

        copy_block = manual.split("For a copied installation", 1)[1].split(
            "For local development", 1
        )[0]
        symlink_block = manual.split("For local development", 1)[1].split(
            "The repository installer", 1
        )[0]

        parents = (
            "$HOME/.agents/skills",
            "$HOME/.claude/skills",
            "$HOME/.dsh/skills",
            "$project_root/.agents/skills",
            "$project_root/.claude/skills",
            "$project_root/.dsh/skills",
        )
        for parent in parents:
            with self.subTest(parent=parent):
                mkdir = 'mkdir -p "%s"' % parent
                copy = (
                    'cp -R "$repo_root/skills/meme-radar" '
                    '"%s/meme-radar"' % parent
                )
                symlink = (
                    'ln -s "$repo_root/skills/meme-radar" '
                    '"%s/meme-radar"' % parent
                )
                self.assertIn(mkdir, copy_block)
                self.assertIn(copy, copy_block)
                self.assertLess(copy_block.index(mkdir), copy_block.index(copy))
                self.assertIn(mkdir, symlink_block)
                self.assertIn(symlink, symlink_block)
                self.assertLess(
                    symlink_block.index(mkdir), symlink_block.index(symlink)
                )

        manual_commands = re.findall(r"^(?:cp -R|ln -s) .+$", manual, re.MULTILINE)
        self.assertEqual(12, len(manual_commands))
        for command in manual_commands:
            self.assertRegex(
                command,
                r'^(?:cp -R|ln -s) "\$repo_root/skills/meme-radar" ',
            )
        installer_commands = re.findall(
            r'^python3 .+scripts/install_skill\.py.+$', manual, re.MULTILINE
        )
        self.assertTrue(installer_commands)
        for command in installer_commands:
            self.assertTrue(command.startswith('python3 "$repo_root/scripts/install_skill.py"'))

    def test_readme_explains_nontransactional_installer_recovery_boundary(self):
        # Catches docs implying rollback safety that portable pathname ownership cannot provide.
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for required in (
            "preflights known conflicts before any write",
            "non-transactional after the first final destination claim",
            "installed/preserved",
            "partial-or-ownership-unknown/preserved",
            "failed/not installed",
            "not attempted",
            "inspect every listed path before explicit removal",
            "Automatic cleanup is intentionally disabled",
            "ownership cannot be established atomically across supported platforms",
            "trusted destination parents",
            "concurrently renamed or replaced",
            "hostile concurrent ancestor replacement",
        ):
            self.assertIn(required, readme)

    def test_repository_has_deterministic_ci_and_ignores_runtime_state(self):
        ignore_path = ROOT / ".gitignore"
        workflow_path = ROOT / ".github/workflows/test.yml"
        self.assertTrue(ignore_path.is_file(), ".gitignore is missing")
        self.assertTrue(workflow_path.is_file(), "test workflow is missing")
        ignore = ignore_path.read_text(encoding="utf-8")
        for expected in (
            "__pycache__/",
            "*.py[cod]",
            ".meme-radar-hot-state.json",
            "/meme-radar-hot-*.json",
            "/meme-radar-scan-*.json",
        ):
            self.assertIn(expected, ignore)
        self.assertEqual(0, subprocess.run(
            ["git", "check-ignore", "--no-index", "-q", "meme-radar-scan-generated.json"],
            cwd=str(ROOT),
        ).returncode)
        self.assertNotEqual(0, subprocess.run(
            ["git", "check-ignore", "--no-index", "-q", "examples/reports/meme-radar-scan-20260817T153518Z.json"],
            cwd=str(ROOT),
        ).returncode)
        workflow = workflow_path.read_text(encoding="utf-8")
        self.assertIn("python -m unittest discover -s tests -v", workflow)
        self.assertIn("ubuntu-latest", workflow)
        self.assertIn("macos-latest", workflow)
        self.assertIn("contents: read", workflow)
        self.assertIn("actions/checkout@v7", workflow)
        self.assertIn("actions/setup-python@v7", workflow)
