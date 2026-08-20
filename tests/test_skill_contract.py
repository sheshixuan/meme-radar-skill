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
