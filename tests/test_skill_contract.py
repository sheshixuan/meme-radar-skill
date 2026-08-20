import re
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skills" / "meme-radar"
SKILL = SKILL_DIR / "SKILL.md"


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
        short = re.search(r'^  short_description: "([^"]+)"$', text, re.MULTILINE)
        self.assertIsNotNone(short)
        self.assertGreaterEqual(len(short.group(1)), 25)
        self.assertLessEqual(len(short.group(1)), 64)
        self.assertIn("$meme-radar", text)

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
