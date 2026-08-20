import copy
import importlib.util
import io
import json
import os
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SCANNER_PATH = ROOT / "skills" / "meme-radar" / "scripts" / "meme_radar.py"

SPEC = importlib.util.spec_from_file_location("meme_radar", SCANNER_PATH)
MEME_RADAR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MEME_RADAR)


TOUTIAO_ONE = {
    "data": [
        {
            "Title": "猫突然爆火",
            "HotValue": "12,345",
            "Url": "https://example.test/cat",
        }
    ]
}
TOUTIAO_EMPTY = {"data": []}
BASIC_SCAN_PAIR = {
    "chainId": "bsc",
    "dexId": "pancakeswap",
    "pairAddress": "0xpair",
    "url": "https://dexscreener.com/bsc/0xpair",
    "baseToken": {"address": "0xtoken", "name": "Cat Coin", "symbol": "CAT"},
    "liquidity": {"usd": 100000},
    "volume": {"h24": 50000},
    "marketCap": 100000,
    "pairCreatedAt": 999_956_800_000,
    "txns": {"h24": {"buys": 10, "sells": 5}},
}
BILIBILI_ONE = {
    "data": {
        "trending": {
            "list": [
                {
                    "keyword": "猫突然爆火",
                    "heat_score": 500,
                }
            ]
        }
    }
}


def record(**overrides):
    value = {
        "match": 3,
        "liquidityUsd": 100000.0,
        "ageHours": 12.0,
        "marketCap": 100000.0,
        "volume24h": 50000.0,
        "buys24h": 10,
        "sells24h": 5,
        "totalPairs": 2,
    }
    value.update(overrides)
    return value


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class MemeRadarTests(unittest.TestCase):
    def run_main(self, argv):
        output = io.StringIO()
        with redirect_stdout(output):
            code = MEME_RADAR.main(argv)
        return code, output.getvalue()

    def run_main_with_stderr(self, argv):
        output = io.StringIO()
        errors = io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = MEME_RADAR.main(argv)
        return code, output.getvalue(), errors.getvalue()

    @staticmethod
    def strict_json_loads(text):
        def reject_constant(value):
            raise ValueError("non-standard JSON constant: %s" % value)

        return json.loads(text, parse_constant=reject_constant)

    def assert_paired_capture_timestamps(self, result, clock):
        # Catches a later clock read being labelled as the same capture instant.
        self.assertEqual(1, clock.now.call_count)
        captured_utc = datetime.fromisoformat(result["scanned_at_utc"])
        captured_cn = datetime.fromisoformat(result["scanned_at_cn"])
        self.assertEqual(timedelta(hours=8), captured_cn - captured_utc)

    def test_hot_json_uses_one_capture_instant_for_utc_and_beijing_timestamps(self):
        start = datetime(2026, 8, 20, 1, 2, 3, tzinfo=timezone.utc)
        later = start + timedelta(seconds=9)
        with mock.patch.object(MEME_RADAR, "http_json", return_value=TOUTIAO_ONE), mock.patch.object(
            MEME_RADAR, "datetime"
        ) as clock:
            clock.now.side_effect = [start, later]
            code, output = self.run_main(
                ["hot", "--sources", "toutiao", "--state", "none", "--json"]
            )
        self.assertEqual(0, code)
        self.assert_paired_capture_timestamps(json.loads(output), clock)

    def test_scan_json_uses_one_capture_instant_for_utc_and_beijing_timestamps(self):
        start = datetime(2026, 8, 20, 1, 2, 3, tzinfo=timezone.utc)
        later = start + timedelta(seconds=10)
        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [BASIC_SCAN_PAIR]}
        ), mock.patch.object(MEME_RADAR.time, "sleep"), mock.patch.object(
            MEME_RADAR, "datetime"
        ) as clock:
            clock.now.side_effect = [start, later]
            code, output = self.run_main(["scan", "--kw", "cat", "--delay", "0", "--json"])
        self.assertEqual(0, code)
        self.assert_paired_capture_timestamps(json.loads(output), clock)

    def test_norm_keyword_normalizes_unicode_punctuation(self):
        # Catches punctuation-specific normalization leaving Unicode quotes/colons behind.
        self.assertEqual("猫离谱爆火", MEME_RADAR.norm_keyword(" ＃《猫：离谱》—“爆火”！ "))

    def test_hot_signal_penalizes_conventional_news(self):
        # Catches conventional-news blacklist hits being promoted as meme signals.
        meme, penalty, reasons = MEME_RADAR.hot_signal("外交部回应关税问题")
        self.assertEqual(0, meme)
        self.assertEqual(4, penalty)
        self.assertTrue(any(reason.startswith("常规新闻罚4") for reason in reasons))

    def test_merge_hot_deduplicates_cross_source_topics(self):
        # Catches punctuation variants producing duplicate cross-source topics.
        merged = MEME_RADAR.merge_hot(
            [
                {"name": "头条", "items": [{"keyword": "《猫：爆火》", "heat": "1,000"}]},
                {"name": "哔哩", "items": [{"keyword": "猫爆火", "heat": 500}]},
            ]
        )
        self.assertEqual(1, len(merged))
        self.assertEqual(["头条", "哔哩"], merged[0]["sources"])
        self.assertEqual(1500.0, merged[0]["heat_total"])

    def test_rank_signal_scores_new_and_rising_topics(self):
        # Catches missing state comparisons for new entries and fast-rising topics.
        state = {"items": {"rising": {"rank": 8, "heat": 100}}}
        self.assertEqual((3, ["新进榜"]), MEME_RADAR.rank_signal("new", 2, 50, state))
        score, reasons = MEME_RADAR.rank_signal("rising", 2, 190, state)
        self.assertEqual(3, score)
        self.assertIn("排名↑6", reasons)
        self.assertTrue(any(reason.startswith("热度+") for reason in reasons))

    def test_extreme_finite_heat_growth_never_overflows_ranking(self):
        # Catches finite heat ratios overflowing either thresholding or reason formatting.
        score, reasons = MEME_RADAR.rank_signal(
            "cat",
            1,
            1.79e308,
            {"items": {"cat": {"rank": 1, "heat": 1e308}}},
        )
        self.assertEqual(1, score)
        self.assertTrue(any(reason.startswith("热度") for reason in reasons))

        extreme_source = copy.deepcopy(TOUTIAO_ONE)
        extreme_source["data"][0]["HotValue"] = "1e308"
        with tempfile.TemporaryDirectory() as temporary_directory:
            state = Path(temporary_directory) / "hot-state.json"
            state.write_text(
                json.dumps(
                    {
                        "items": {
                            "猫突然爆火": {"rank": 1, "heat": 5e-324},
                        }
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            with mock.patch.object(
                MEME_RADAR, "http_json", return_value=extreme_source
            ):
                code, output, errors = self.run_main_with_stderr(
                    [
                        "hot",
                        "--sources",
                        "toutiao",
                        "--state",
                        str(state),
                        "--json",
                    ]
                )
            self.assertEqual(0, code)
            self.assertEqual("", errors)
            result = self.strict_json_loads(output)
            self.assertEqual("ok", result["status"])
            self.assertEqual(2, result["items"][0]["rank_signal"])
            self.assertTrue(
                any(
                    reason.startswith("热度")
                    for reason in result["items"][0]["anomaly_reasons"]
                )
            )
            replacement = self.strict_json_loads(state.read_text(encoding="utf-8"))
            self.assertTrue(MEME_RADAR.validate_state(replacement))
            self.assertEqual(1e308, replacement["items"]["猫突然爆火"]["heat"])

    def test_match_score_prefers_exact_token_names(self):
        # Catches partial token-name matches receiving the exact-match score.
        exact = {"token": {"symbol": "CAT", "name": "Cat Coin"}}
        partial = {"token": {"symbol": "CATS", "name": "Catapult"}}
        self.assertEqual(3, MEME_RADAR.match_score(exact, ["catcoin"]))
        self.assertEqual(1, MEME_RADAR.match_score(partial, ["cat"]))

    def test_evaluate_uses_due_diligence_labels(self):
        # Catches a high score being presented as a trade prescription instead of research priority.
        self.assertEqual("高优先级尽调", MEME_RADAR.evaluate(record())[2])
        self.assertEqual(
            "观察",
            MEME_RADAR.evaluate(
                record(match=1, liquidityUsd=30000, ageHours=48,
                       volume24h=0, buys24h=0, sells24h=0)
            )[2],
        )
        self.assertEqual(
            "回避(红旗)",
            MEME_RADAR.evaluate(record(liquidityUsd=4000))[2],
        )

    def test_evaluate_preserves_due_diligence_tier_boundaries_and_red_flag_override(self):
        # Catches either threshold moving by one point or a red flag losing precedence over a high score.
        cases = (
            (8, "高优先级尽调", record(liquidityUsd=100000, ageHours=48, volume24h=0, buys24h=0, sells24h=0)),
            (7, "观察", record(liquidityUsd=30000, ageHours=48, volume24h=0, buys24h=0, sells24h=0)),
            (5, "观察", record(match=1, liquidityUsd=10000, ageHours=12, volume24h=0, buys24h=0, sells24h=0)),
            (4, "回避", record(match=0, liquidityUsd=10000, ageHours=12, volume24h=0, buys24h=0, sells24h=0)),
        )
        for expected_total, expected_tier, value in cases:
            with self.subTest(total=expected_total):
                total, flags, tier = MEME_RADAR.evaluate(value)
                self.assertEqual(expected_total, total)
                self.assertEqual([], flags)
                self.assertEqual(expected_tier, tier)

        total, flags, tier = MEME_RADAR.evaluate(record(liquidityUsd=4000))
        self.assertEqual(8, total)
        self.assertIn("流动性<$5k", flags)
        self.assertEqual("回避(红旗)", tier)

    def test_tier_rank_prioritizes_research_before_observation_and_avoidance(self):
        # Catches a due-diligence result being sorted below observation or either avoidance subtype.
        self.assertEqual(
            ["高优先级尽调", "观察", "回避(红旗)", "回避"],
            sorted(
                ["回避(红旗)", "观察", "回避", "高优先级尽调"],
                key=MEME_RADAR.tier_rank,
            ),
        )

    def test_hot_reports_shared_due_diligence_notice_in_text_and_json(self):
        # Catches either hot-list presentation mode omitting the required market-reconnaissance notice.
        with mock.patch.object(MEME_RADAR, "http_json", return_value=TOUTIAO_ONE):
            code, output = self.run_main(["hot", "--sources", "toutiao", "--state", "none", "--json"])
        self.assertEqual(0, code)
        self.assertEqual(MEME_RADAR.RISK_NOTICE, json.loads(output)["notice"])

        with mock.patch.object(MEME_RADAR, "http_json", return_value=TOUTIAO_ONE):
            code, output = self.run_main(["hot", "--sources", "toutiao", "--state", "none"])
        self.assertEqual(0, code)
        self.assertIn(MEME_RADAR.RISK_NOTICE, output)

    def test_scan_reports_notice_and_risk_tier_framing_in_text_and_json(self):
        # Catches scanner output losing its notice, risk-tier column, or research-priority framing.
        with mock.patch.object(MEME_RADAR, "http_json", return_value={"pairs": [BASIC_SCAN_PAIR]}), mock.patch.object(
            MEME_RADAR.time, "sleep"
        ), mock.patch.object(MEME_RADAR.time, "time", return_value=1_000_000_000):
            code, output = self.run_main(["scan", "--kw", "cat", "--json"])
        self.assertEqual(0, code)
        self.assertEqual(MEME_RADAR.RISK_NOTICE, json.loads(output)["notice"])

        with mock.patch.object(MEME_RADAR, "http_json", return_value={"pairs": [BASIC_SCAN_PAIR]}), mock.patch.object(
            MEME_RADAR.time, "sleep"
        ), mock.patch.object(MEME_RADAR.time, "time", return_value=1_000_000_000):
            code, output = self.run_main(["scan", "--kw", "cat"])
        self.assertEqual(0, code)
        self.assertIn(MEME_RADAR.RISK_NOTICE, output)
        self.assertIn("风险分档", output)
        self.assertIn("尽调研究优先级", output)

    def test_scan_human_output_prints_direct_market_link_for_each_displayed_candidate(self):
        # Catches human rows omitting or mis-associating direct market evidence.
        explicit = {
            **BASIC_SCAN_PAIR,
            "pairAddress": "explicit-pair",
            "url": "https://dexscreener.com/bsc/explicit-pair",
            "baseToken": {"address": "0xcat1", "name": "Cat One", "symbol": "CAT1"},
        }
        fallback = {
            **BASIC_SCAN_PAIR,
            "chainId": "solana",
            "pairAddress": "fallback-pair",
            "url": "",
            "baseToken": {"address": "cat2", "name": "Cat Two", "symbol": "CAT2"},
        }
        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [explicit, fallback]}
        ):
            code, output = self.run_main(["scan", "--kw", "cat", "--delay", "0"])

        self.assertEqual(0, code)
        expected = {
            "CAT1": "https://dexscreener.com/bsc/explicit-pair",
            "CAT2": "https://dexscreener.com/solana/fallback-pair",
        }
        for symbol, link in expected.items():
            row = next(line for line in output.splitlines() if symbol in line)
            self.assertIn(link, row)
            self.assertEqual(1, row.count("https://"))

    def test_market_link_uses_valid_explicit_url_then_dexscreener_fallback(self):
        # Catches invalid explicit URLs suppressing a resolvable, safely encoded fallback.
        self.assertEqual(
            "https://market.example/pair/123",
            MEME_RADAR.market_link(
                {
                    "url": "https://market.example/pair/123",
                    "chainId": "bsc",
                    "pairAddress": "fallback",
                }
            ),
        )
        self.assertEqual(
            "https://dexscreener.com/solana/pair%2Fwith%20space",
            MEME_RADAR.market_link(
                {
                    "url": "not-a-valid-url",
                    "chainId": "solana",
                    "pairAddress": "pair/with space",
                }
            ),
        )
        self.assertEqual(
            "",
            MEME_RADAR.market_link({"url": "", "chainId": "", "pairAddress": ""}),
        )

    def test_market_link_falls_back_when_explicit_url_has_malformed_authority(self):
        # Catches a malformed explicit authority raising instead of using pair evidence.
        self.assertEqual(
            "https://dexscreener.com/bsc/fallback",
            MEME_RADAR.market_link(
                {
                    "url": "http://[invalid",
                    "chainId": "bsc",
                    "pairAddress": "fallback",
                }
            ),
        )

    def test_scan_human_output_rejects_unsafe_urls_without_breaking_table(self):
        # Catches unsafe provider URLs crashing rendering or injecting Markdown rows/cells.
        cases = (
            ("BADBRACKET", "http://[invalid", "malformed-pair"),
            (
                "BADTABLE",
                "https://market.example/pair\n| forged | evidence |",
                "injected-pair",
            ),
        )
        for symbol, explicit_url, pair_address in cases:
            with self.subTest(symbol=symbol):
                unsafe = {
                    **BASIC_SCAN_PAIR,
                    "pairAddress": pair_address,
                    "url": explicit_url,
                    "baseToken": {
                        "address": "0x" + symbol.lower(),
                        "name": "Cat " + symbol,
                        "symbol": symbol,
                    },
                }
                with mock.patch.object(
                    MEME_RADAR, "http_json", return_value={"pairs": [unsafe]}
                ):
                    code, output = self.run_main(
                        ["scan", "--kw", "cat", "--delay", "0"]
                    )

                self.assertEqual(0, code)
                candidate_rows = [
                    line for line in output.splitlines() if symbol in line
                ]
                self.assertEqual(1, len(candidate_rows))
                row = candidate_rows[0]
                self.assertIn(
                    "https://dexscreener.com/bsc/" + pair_address,
                    row,
                )
                self.assertEqual(16, row.count("|"))
                self.assertEqual(15, len(row[1:-1].split("|")))
                self.assertNotIn("forged", output)

    def test_markdown_cell_and_scan_render_all_dynamic_fields_as_one_inert_row(self):
        # Catches provider/user text forging Markdown cells, rows, headings, or directionality.
        cases = (
            (None, "-"),
            (" \t\n\u3000 ", "-"),
            ("alpha\n\tbeta\u00a0gamma", "alpha beta gamma"),
            ("a\x00b\x01c\x7fd\x81e", "abcde"),
            (
                "\u061cA\u200eB\u200fC\u202aD\u202eE\u2066F\u2069G",
                "ABCDEFG",
            ),
            ("\\|<>[]`", "&#92;&#124;&#60;&#62;&#91;&#93;&#96;"),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(expected, MEME_RADAR.markdown_cell(value))

        danger = "\n\t\u00a0\x00\x7f\x81\u061c\u200e\u202e\u2066|\\<>[]`"
        keyword = "MATCH" + danger + "FORGED"
        pair = copy.deepcopy(BASIC_SCAN_PAIR)
        pair.update(
            {
                "chainId": "chain" + danger + "FORGED",
                "dexId": "dex" + danger + "FORGED",
                "pairAddress": "pair" + danger + "FORGED",
                "url": "",
            }
        )
        pair["baseToken"] = {
            "address": "addr" + danger + "FORGED",
            "name": keyword,
            "symbol": "symbol" + danger + "FORGED",
        }
        injected_flags = ["flag" + danger + "FORGED"]
        injected_tier = "tier" + danger + "FORGED"
        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [pair]}
        ), mock.patch.object(
            MEME_RADAR, "evaluate", return_value=(9, injected_flags, injected_tier)
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output = self.run_main(
                ["scan", "--kw", keyword, "--delay", "0"]
            )
        self.assertEqual(0, code)
        candidate_rows = [
            line
            for line in output.splitlines()
            if line.startswith("| ") and "https://dexscreener.com/" in line
        ]
        self.assertEqual(1, len(candidate_rows))
        row = candidate_rows[0]
        cells = [cell.strip() for cell in row[1:-1].split("|")]
        self.assertEqual(15, len(cells))
        self.assertEqual(1, row.count("https://"))
        self.assertTrue(cells[-1].startswith("https://dexscreener.com/"))
        for cell in cells:
            for forbidden in (
                "\\",
                "<",
                ">",
                "[",
                "]",
                "`",
                "\t",
                "\x00",
                "\x7f",
                "\x81",
                "\u061c",
                "\u200e",
                "\u202e",
                "\u2066",
            ):
                self.assertNotIn(forbidden, cell)
        self.assertFalse(any(line.startswith("FORGED") for line in output.splitlines()))
        self.assertEqual(1, output.count("| 关键词 |"))

        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [pair]}
        ), mock.patch.object(
            MEME_RADAR, "evaluate", return_value=(9, injected_flags, injected_tier)
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output = self.run_main(
                ["scan", "--kw", keyword, "--delay", "0", "--json"]
            )
        result = self.strict_json_loads(output)
        self.assertEqual(0, code)
        candidate = result["main"][0]
        self.assertEqual(keyword, result["keywords"][0])
        self.assertEqual(pair["chainId"], candidate["chainId"])
        self.assertEqual(pair["dexId"], candidate["dexId"])
        self.assertEqual(pair["baseToken"], candidate["token"])
        self.assertEqual("", candidate["url"])
        self.assertEqual("complete", candidate["evidenceStatus"])
        self.assertTrue(candidate["marketLink"].startswith("https://dexscreener.com/"))

    def test_markdown_cell_neutralizes_entity_encoded_controls(self):
        # Catches Markdown/HTML entity decoding reactivating controls after sanitization.
        entity_cases = (
            ("left&#x202e;right", "left&#38;#x202e;right"),
            ("left&#8238;right", "left&#38;#8238;right"),
            ("left&Tab;right", "left&#38;Tab;right"),
        )
        for value, expected in entity_cases:
            with self.subTest(value=value):
                self.assertEqual(expected, MEME_RADAR.markdown_cell(value))

        entity = "LEFT&#x202e;RIGHT"
        keyword = "CAT" + entity
        pair = copy.deepcopy(BASIC_SCAN_PAIR)
        pair["baseToken"] = {
            "address": "entity-token",
            "name": keyword,
            "symbol": "ENTITY",
        }
        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [pair]}
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output = self.run_main(
                ["scan", "--kw", keyword, "--delay", "0"]
            )
        self.assertEqual(0, code)
        candidate_rows = [
            line
            for line in output.splitlines()
            if line.startswith("| ") and "entity-token" in line
        ]
        self.assertEqual(1, len(candidate_rows))
        self.assertNotIn(entity, output)
        self.assertIn("&#38;#x202e;", candidate_rows[0])
        self.assertEqual(15, len(candidate_rows[0][1:-1].split("|")))

    def test_missing_market_link_caps_high_tier_and_preserves_raw_score(self):
        # Catches incomplete evidence retaining a research-priority tier or upgrading avoidance.
        high_missing = copy.deepcopy(BASIC_SCAN_PAIR)
        high_missing.update({"pairAddress": "", "url": ""})
        high_missing["baseToken"] = {
            "address": "high-missing",
            "name": "Cat Missing",
            "symbol": "HIGHMISS",
        }

        linked_high = copy.deepcopy(BASIC_SCAN_PAIR)
        linked_high["pairAddress"] = "linked-pair"
        linked_high["url"] = "https://dexscreener.com/bsc/linked-pair"
        linked_high["baseToken"] = {
            "address": "linked-high",
            "name": "Cat Linked",
            "symbol": "LINKED",
        }

        avoid_missing = copy.deepcopy(BASIC_SCAN_PAIR)
        avoid_missing.update(
            {
                "pairAddress": "",
                "url": "",
                "liquidity": {"usd": 10000},
                "volume": {"h24": 0},
                "marketCap": 100000,
                "pairCreatedAt": 1,
                "txns": {"h24": {"buys": 0, "sells": 0}},
            }
        )
        avoid_missing["baseToken"] = {
            "address": "avoid-missing",
            "name": "Catapult",
            "symbol": "CATS",
        }

        red_missing = copy.deepcopy(BASIC_SCAN_PAIR)
        red_missing.update({"pairAddress": "", "url": "", "liquidity": {"usd": 4000}})
        red_missing["baseToken"] = {
            "address": "red-missing",
            "name": "Cat Red",
            "symbol": "REDMISS",
        }

        with mock.patch.object(
            MEME_RADAR,
            "http_json",
            return_value={
                "pairs": [high_missing, linked_high, avoid_missing, red_missing]
            },
        ), mock.patch.object(MEME_RADAR.time, "sleep"), mock.patch.object(
            MEME_RADAR.time, "time", return_value=1_000_000_000
        ):
            code, output = self.run_main(
                [
                    "scan",
                    "--kw",
                    "cat",
                    "--min-liq",
                    "0",
                    "--delay",
                    "0",
                    "--json",
                ]
            )
        result = self.strict_json_loads(output)
        self.assertEqual(0, code)
        by_symbol = {item["token"]["symbol"]: item for item in result["main"]}

        incomplete_high = by_symbol["HIGHMISS"]
        self.assertGreaterEqual(incomplete_high["score"], 8)
        self.assertEqual("", incomplete_high["marketLink"])
        self.assertEqual("incomplete", incomplete_high["evidenceStatus"])
        self.assertEqual("观察", incomplete_high["tier"])
        self.assertEqual("", incomplete_high["url"])

        complete_high = by_symbol["LINKED"]
        self.assertGreaterEqual(complete_high["score"], 8)
        self.assertEqual(linked_high["url"], complete_high["marketLink"])
        self.assertEqual("complete", complete_high["evidenceStatus"])
        self.assertEqual("高优先级尽调", complete_high["tier"])

        self.assertEqual("incomplete", by_symbol["CATS"]["evidenceStatus"])
        self.assertEqual("回避", by_symbol["CATS"]["tier"])
        self.assertEqual("incomplete", by_symbol["REDMISS"]["evidenceStatus"])
        self.assertEqual("回避(红旗)", by_symbol["REDMISS"]["tier"])

    def test_scan_marks_unresolved_market_evidence_without_changing_json_result(self):
        # Catches missing pair evidence being presented as complete or hidden from JSON.
        unresolved = {
            **BASIC_SCAN_PAIR,
            "pairAddress": "",
            "url": "",
            "baseToken": {
                "address": "0xmissing",
                "name": "Cat Missing",
                "symbol": "NOLINK",
            },
        }
        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [unresolved]}
        ):
            code, output = self.run_main(["scan", "--kw", "cat", "--delay", "0"])
        self.assertEqual(0, code)
        warning = next(line for line in output.splitlines() if "证据不完整" in line)
        self.assertIn("NOLINK", warning)
        self.assertIn("bsc", warning)

        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [unresolved]}
        ):
            code, output = self.run_main(
                ["scan", "--kw", "cat", "--delay", "0", "--json"]
            )
        result = json.loads(output)
        self.assertEqual(0, code)
        self.assertEqual("ok", result["status"])
        self.assertEqual(1, len(result["main"]))
        self.assertEqual("观察", result["main"][0]["tier"])
        self.assertEqual("", result["main"][0]["url"])
        self.assertEqual("", result["main"][0]["marketLink"])
        self.assertEqual("incomplete", result["main"][0]["evidenceStatus"])
        self.assertEqual("0xmissing", result["main"][0]["token"]["address"])

    def test_http_json_retries_429_then_succeeds(self):
        # Catches retryable HTTP errors being returned without the documented retry.
        retry = urllib.error.HTTPError("https://example.test", 429, "rate limited", {}, None)
        with mock.patch.object(
            MEME_RADAR.urllib.request,
            "urlopen",
            side_effect=[retry, FakeResponse({"data": []})],
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            self.assertEqual({"data": []}, MEME_RADAR.http_json("https://example.test"))

    def test_default_state_prefers_explicit_environment_path(self):
        # Catches MEME_RADAR_STATE losing precedence to XDG or the fallback home.
        env = {"MEME_RADAR_STATE": "/tmp/explicit-state.json", "XDG_STATE_HOME": "/tmp/xdg"}
        self.assertEqual("/tmp/explicit-state.json", MEME_RADAR.default_state_path(env, "/home/test"))

    def test_default_state_expands_tilde_consistently(self):
        # Catches a tilde path being expanded for writes but not reads, or vice versa.
        with tempfile.TemporaryDirectory() as temporary_home:
            with mock.patch.dict(os.environ, {"HOME": temporary_home}, clear=False):
                path = MEME_RADAR.default_state_path({"MEME_RADAR_STATE": "~/state.json"})
                self.assertEqual(str(Path(temporary_home) / "state.json"), path)
                MEME_RADAR.save_state("~/state.json", "2026-08-20T00:00:00", [])
                self.assertEqual("2026-08-20T00:00:00", MEME_RADAR.load_state("~/state.json")["ts"])

    def test_default_state_uses_xdg_state_home(self):
        # Catches configured XDG state being ignored.
        env = {"XDG_STATE_HOME": "/tmp/xdg-state"}
        self.assertEqual(
            "/tmp/xdg-state/meme-radar/hot-state.json",
            MEME_RADAR.default_state_path(env, "/home/test"),
        )

    def test_default_state_falls_back_under_user_home(self):
        # Catches fallback state returning to the caller's current directory.
        self.assertEqual(
            "/home/test/.local/state/meme-radar/hot-state.json",
            MEME_RADAR.default_state_path({}, "/home/test"),
        )

    def test_build_parser_uses_portable_default_state(self):
        # Catches argparse restoring the legacy CWD-relative state filename.
        with mock.patch.dict(
            os.environ,
            {"MEME_RADAR_STATE": "/tmp/parser-state.json"},
            clear=False,
        ):
            args = MEME_RADAR.build_parser().parse_args(["hot"])
        self.assertEqual("/tmp/parser-state.json", args.state)

    def test_state_round_trip(self):
        # Catches save/load schema drift or state parent creation failures.
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "nested" / "state.json"
            items = [{"keyword": "猫爆火", "heat_total": 321}]
            MEME_RADAR.save_state(str(path), "2026-08-20T00:00:00", items)
            self.assertEqual(
                {
                    "ts": "2026-08-20T00:00:00",
                    "items": {"猫爆火": {"rank": 1, "heat": 321}},
                },
                MEME_RADAR.load_state(str(path)),
            )

    def test_invalid_parseable_state_warns_and_is_replaced_only_after_source_success(self):
        # Catches malformed-but-parseable history reaching ranking or being silently trusted.
        valid_entry = {"rank": 1, "heat": 0.0}
        invalid_payloads = (
            [],
            {},
            {"items": []},
            {"items": {1: valid_entry}},
            {"items": {"": valid_entry}},
            {"items": {" Cat ": valid_entry}},
            {"items": {"cat": []}},
            {"items": {"cat": {"rank": True, "heat": 0}}},
            {"items": {"cat": {"rank": 0, "heat": 0}}},
            {"items": {"cat": {"rank": -1, "heat": 0}}},
            {"items": {"cat": {"rank": float("nan"), "heat": 0}}},
            {"items": {"cat": {"rank": float("inf"), "heat": 0}}},
            {"items": {"cat": {"rank": 10**400, "heat": 0}}},
            {"items": {"cat": {"rank": "1", "heat": 0}}},
            {"items": {"cat": {"rank": 1, "heat": True}}},
            {"items": {"cat": {"rank": 1, "heat": -1}}},
            {"items": {"cat": {"rank": 1, "heat": float("nan")}}},
            {"items": {"cat": {"rank": 1, "heat": float("inf")}}},
            {"items": {"cat": {"rank": 1, "heat": 10**400}}},
            {"items": {"cat": {"rank": 1, "heat": "0"}}},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                self.assertFalse(MEME_RADAR.validate_state(payload))
        self.assertTrue(
            MEME_RADAR.validate_state({"items": {"cat": {"rank": 1, "heat": 0.0}}})
        )

        invalid_disk_payloads = (
            {"items": {"猫突然爆火": {"rank": 10**400, "heat": 10}}},
            {"items": {"猫突然爆火": {"rank": 1, "heat": 10**400}}},
        )
        for invalid_disk_payload in invalid_disk_payloads:
            with self.subTest(invalid_disk_payload=invalid_disk_payload):
                with tempfile.TemporaryDirectory() as temporary_directory:
                    state = Path(temporary_directory) / "invalid-state.json"
                    invalid_bytes = json.dumps(
                        invalid_disk_payload,
                        ensure_ascii=False,
                    ).encode("utf-8") + b"\n"
                    state.write_bytes(invalid_bytes)

                    with mock.patch.object(
                        MEME_RADAR, "http_json", return_value={"_error": "offline"}
                    ):
                        code, output, errors = self.run_main_with_stderr(
                            [
                                "hot",
                                "--sources",
                                "toutiao",
                                "--state",
                                str(state),
                                "--json",
                            ]
                        )
                    self.assertEqual(2, code)
                    self.assertEqual(
                        "source_unavailable",
                        self.strict_json_loads(output)["status"],
                    )
                    self.assertEqual(invalid_bytes, state.read_bytes())
                    self.assertIn("invalid state", errors.lower())
                    self.assertIn(str(state), errors)
                    self.assertNotIn("Traceback", errors)

                    with mock.patch.object(
                        MEME_RADAR, "http_json", return_value=TOUTIAO_ONE
                    ):
                        code, output, errors = self.run_main_with_stderr(
                            [
                                "hot",
                                "--sources",
                                "toutiao",
                                "--state",
                                str(state),
                                "--json",
                            ]
                        )
                    self.assertEqual(0, code)
                    self.assertEqual(
                        "ok", self.strict_json_loads(output)["status"]
                    )
                    self.assertNotEqual(invalid_bytes, state.read_bytes())
                    replacement = self.strict_json_loads(
                        state.read_text(encoding="utf-8")
                    )
                    self.assertTrue(MEME_RADAR.validate_state(replacement))
                    self.assertIn("invalid state", errors.lower())
                    self.assertIn(str(state), errors)
                    self.assertNotIn("Traceback", errors)

    def test_atomic_write_creates_parent_and_replaces_state(self):
        # Catches non-atomic overwrite or missing explicit-path parent creation.
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "nested" / "state.json"
            path.parent.mkdir()
            path.write_bytes(b'{"sentinel": true}\n')
            MEME_RADAR.atomic_write_json(str(path), {"replacement": True})
            self.assertEqual({"replacement": True}, json.loads(path.read_text(encoding="utf-8")))
            self.assertEqual([], list(path.parent.glob(".*.tmp")))

    def test_hot_json_still_persists_state_and_explicit_report(self):
        # Catches --json returning before state and report persistence.
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            state = root / "state" / "hot.json"
            reports = root / "reports" / "nested"
            with mock.patch.object(MEME_RADAR, "http_json", return_value=TOUTIAO_ONE):
                code, output = self.run_main(
                    ["hot", "--sources", "toutiao", "--state", str(state), "--out", str(reports), "--json"]
                )
            self.assertEqual(0, code)
            self.assertEqual("ok", json.loads(output)["status"])
            self.assertTrue(state.is_file())
            report_paths = list(reports.glob("meme-radar-hot-*.json"))
            self.assertEqual(1, len(report_paths))
            self.assertEqual("ok", json.loads(report_paths[0].read_text(encoding="utf-8"))["status"])

    def test_hot_total_source_outage_returns_two_and_preserves_old_state(self):
        # Catches total outage being reported as success and overwriting good history.
        with tempfile.TemporaryDirectory() as temporary_directory:
            state = Path(temporary_directory) / "state.json"
            sentinel = b'{"items":{"cat":{"rank":1,"heat":1}}}\n'
            state.write_bytes(sentinel)
            with mock.patch.object(MEME_RADAR, "http_json", return_value={"_error": "offline"}):
                code, output = self.run_main(
                    ["hot", "--sources", "toutiao", "--state", str(state), "--json"]
                )
            self.assertEqual(2, code)
            self.assertEqual("source_unavailable", json.loads(output)["status"])
            self.assertEqual(sentinel, state.read_bytes())

    def test_hot_total_outage_text_never_claims_no_results(self):
        # Catches a source outage being phrased as a legitimate empty trend board.
        with mock.patch.object(MEME_RADAR, "http_json", return_value={"_error": "offline"}):
            code, output = self.run_main(["hot", "--sources", "toutiao", "--state", "none"])
        self.assertEqual(2, code)
        self.assertIn("数据源暂不可用", output)
        self.assertIn("头条: offline", output)
        self.assertNotIn("未取得", output)
        self.assertNotIn("未发现", output)

    def test_hot_partial_source_failure_returns_zero_with_partial_status(self):
        # Catches one working provider plus one failed provider being treated as total failure.
        def response(url, **kwargs):
            if url == MEME_RADAR.TOUTIAO:
                return TOUTIAO_ONE
            return {"_error": "offline"}

        with mock.patch.object(MEME_RADAR, "http_json", side_effect=response):
            code, output = self.run_main(
                ["hot", "--sources", "toutiao,bilibili", "--state", "none", "--json"]
            )
        result = json.loads(output)
        self.assertEqual(0, code)
        self.assertEqual("partial", result["status"])
        self.assertEqual(["头条"], result["sources_ok"])
        self.assertEqual(1, len(result["sources_failed"]))

    def test_hot_successful_empty_sources_returns_zero(self):
        # Catches a schema-valid empty provider response being counted as an outage.
        with mock.patch.object(MEME_RADAR, "http_json", return_value=TOUTIAO_EMPTY):
            code, output = self.run_main(
                ["hot", "--sources", "toutiao", "--state", "none", "--json"]
            )
        result = json.loads(output)
        self.assertEqual(0, code)
        self.assertEqual("ok", result["status"])
        self.assertEqual(["头条"], result["sources_ok"])
        self.assertEqual(0, result["total"])

    def test_hot_empty_or_unknown_source_selection_returns_two(self):
        # Catches empty or entirely unknown source selections silently succeeding.
        for selection in ("", "unknown", "unknown,also-unknown"):
            with self.subTest(selection=selection):
                code, output = self.run_main(
                    ["hot", "--sources", selection, "--state", "none", "--json"]
                )
                self.assertEqual(2, code)
                self.assertEqual("invalid_request", json.loads(output)["status"])

    def test_hot_malformed_success_payload_returns_two(self):
        # Catches HTTP-200 provider schema failures being counted as valid empty boards.
        cases = (
            ("toutiao", "json", {}),
            ("bilibili", "json", {"data": {"trending": {}}}),
            ("baidu", "text", "<html><body>login page</body></html>"),
        )
        for source, kind, payload in cases:
            with self.subTest(source=source):
                json_patch = mock.patch.object(MEME_RADAR, "http_json", return_value=payload)
                text_patch = mock.patch.object(MEME_RADAR, "http_text", return_value=payload)
                with json_patch if kind == "json" else text_patch:
                    code, output = self.run_main(
                        ["hot", "--sources", source, "--state", "none", "--json"]
                    )
                self.assertEqual(2, code)
                self.assertEqual("source_unavailable", json.loads(output)["status"])

    def test_hot_malformed_inner_elements_return_two(self):
        # Catches malformed provider entries being skipped or normalized as valid topics.
        cases = (
            ("toutiao", {"data": [None]}),
            ("toutiao", {"data": [{"Title": 123, "HotValue": 1}]}),
            ("bilibili", {"data": {"trending": {"list": [None]}}}),
            ("bilibili", {"data": {"trending": {"list": [{"keyword": 123}]}}}),
        )
        for source, payload in cases:
            with self.subTest(source=source, payload=payload), mock.patch.object(
                MEME_RADAR, "http_json", return_value=payload
            ):
                code, output = self.run_main(
                    ["hot", "--sources", source, "--state", "none", "--json"]
                )
                result = json.loads(output)
                self.assertEqual(2, code)
                self.assertEqual("source_unavailable", result["status"])
                self.assertEqual([], result["sources_ok"])
                self.assertEqual(1, len(result["sources_failed"]))

    def test_hot_from_unrelated_cwd_does_not_write_legacy_state(self):
        # Catches the default hot state leaking into an unrelated caller project.
        with tempfile.TemporaryDirectory() as temporary_home, tempfile.TemporaryDirectory() as temporary_cwd:
            original_cwd = Path.cwd()
            try:
                with mock.patch.dict(
                    os.environ,
                    {"HOME": temporary_home, "MEME_RADAR_STATE": "", "XDG_STATE_HOME": ""},
                    clear=False,
                ), mock.patch.object(MEME_RADAR, "http_json", return_value=TOUTIAO_EMPTY):
                    os.chdir(temporary_cwd)
                    code, _ = self.run_main(["hot", "--sources", "toutiao", "--json"])
            finally:
                os.chdir(str(original_cwd))
            self.assertEqual(0, code)
            self.assertFalse((Path(temporary_cwd) / ".meme-radar-hot-state.json").exists())
            self.assertTrue(
                (Path(temporary_home) / ".local" / "state" / "meme-radar" / "hot-state.json").is_file()
            )

    def test_scan_json_still_writes_explicit_report(self):
        # Catches --json returning before an explicitly requested scan report is written.
        with tempfile.TemporaryDirectory() as temporary_directory:
            reports = Path(temporary_directory) / "reports" / "nested"
            with mock.patch.object(MEME_RADAR, "http_json", return_value={"pairs": []}), mock.patch.object(
                MEME_RADAR.time, "sleep"
            ):
                code, output = self.run_main(
                    ["scan", "--kw", "cat", "--out", str(reports), "--json"]
                )
            self.assertEqual(0, code)
            self.assertEqual("ok", json.loads(output)["status"])
            report_paths = list(reports.glob("meme-radar-scan-*.json"))
            self.assertEqual(1, len(report_paths))
            self.assertEqual("ok", json.loads(report_paths[0].read_text(encoding="utf-8"))["status"])

    def test_scan_json_serialization_is_strict_and_controlled(self):
        # Catches NaN/Infinity leaking through stdout or atomically replacing a good report.
        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [BASIC_SCAN_PAIR]}
        ), mock.patch.object(MEME_RADAR.time, "sleep"), mock.patch.object(
            MEME_RADAR.time, "time", return_value=1_000_000_000
        ):
            code, output, errors = self.run_main_with_stderr(
                ["scan", "--kw", "cat", "--delay", "0", "--json"]
            )
        self.assertEqual(0, code)
        self.assertEqual("ok", self.strict_json_loads(output)["status"])
        self.assertEqual("", errors)

        bad_enriched = {
            "chainId": "bsc",
            "dexId": "pancakeswap",
            "pairAddress": "bad-pair",
            "url": "https://dexscreener.com/bsc/bad-pair",
            "token": {"address": "bad-token", "name": "Cat", "symbol": "CAT"},
            "priceUsd": float("nan"),
            "marketCap": 100000.0,
            "fdv": 100000.0,
            "liquidityUsd": 100000.0,
            "volume24h": 50000.0,
            "ageHours": 12.0,
            "pairCreatedAt": 999_956_800_000.0,
            "buys24h": 10,
            "sells24h": 5,
        }
        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [BASIC_SCAN_PAIR]}
        ), mock.patch.object(
            MEME_RADAR, "enrich", return_value=bad_enriched
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output, errors = self.run_main_with_stderr(
                ["scan", "--kw", "cat", "--delay", "0", "--json"]
            )
        self.assertEqual(2, code)
        self.assertEqual("", output)
        self.assertIn("JSON", errors)
        self.assertNotIn("Traceback", errors)

        fixed_now = datetime(2026, 8, 20, tzinfo=timezone.utc)
        report_name = "meme-radar-scan-20260820T000000000000Z.json"
        with tempfile.TemporaryDirectory() as temporary_directory:
            reports = Path(temporary_directory)
            report = reports / report_name
            sentinel = b'{"sentinel": "keep-byte-for-byte"}\n'
            report.write_bytes(sentinel)
            with mock.patch.object(
                MEME_RADAR, "http_json", return_value={"pairs": [BASIC_SCAN_PAIR]}
            ), mock.patch.object(
                MEME_RADAR, "enrich", return_value=bad_enriched
            ), mock.patch.object(
                MEME_RADAR, "utc_now", return_value=fixed_now
            ), mock.patch.object(MEME_RADAR.time, "sleep"):
                code, output, errors = self.run_main_with_stderr(
                    [
                        "scan",
                        "--kw",
                        "cat",
                        "--delay",
                        "0",
                        "--out",
                        str(reports),
                        "--json",
                    ]
                )
            self.assertEqual(2, code)
            self.assertEqual("", output)
            self.assertIn("JSON", errors)
            self.assertNotIn("Traceback", errors)
            self.assertEqual(sentinel, report.read_bytes())
            self.assertEqual([], list(reports.glob(".*.tmp")))

            atomic_target = reports / "atomic.json"
            atomic_sentinel = b'{"atomic": "sentinel"}\n'
            atomic_target.write_bytes(atomic_sentinel)
            with self.assertRaises(ValueError):
                MEME_RADAR.atomic_write_json(
                    str(atomic_target), {"bad": float("inf")}
                )
            self.assertEqual(atomic_sentinel, atomic_target.read_bytes())
            self.assertEqual([], list(reports.glob(".*.tmp")))

    def test_lone_surrogates_fail_through_controlled_json_boundaries(self):
        # Catches accepted string values crashing URL quoting or UTF-8 output/persistence.
        surrogate = "\ud800"
        with self.subTest(boundary="json text"):
            with self.assertRaises(MEME_RADAR.JsonSerializationError):
                MEME_RADAR.json_text({"bad": surrogate})

        fallback_pair = copy.deepcopy(BASIC_SCAN_PAIR)
        fallback_pair.update({"pairAddress": surrogate, "url": ""})
        with self.subTest(boundary="fallback market link"), mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [fallback_pair]}
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output, errors = self.run_main_with_stderr(
                ["scan", "--kw", "cat", "--delay", "0", "--json"]
            )
            self.assertEqual(2, code)
            self.assertEqual("", output)
            self.assertIn("JSON serialization failed", errors)
            self.assertNotIn("Traceback", errors)

        fixed_now = datetime(2026, 8, 20, tzinfo=timezone.utc)
        report_name = "meme-radar-scan-20260820T000000000000Z.json"
        persisted_pair = copy.deepcopy(BASIC_SCAN_PAIR)
        persisted_pair["baseToken"]["name"] = "Cat " + surrogate
        with tempfile.TemporaryDirectory() as temporary_directory:
            reports = Path(temporary_directory)
            report = reports / report_name
            sentinel = b'{"sentinel": "surrogate-must-not-replace"}\n'
            report.write_bytes(sentinel)
            with self.subTest(boundary="atomic report"), mock.patch.object(
                MEME_RADAR, "http_json", return_value={"pairs": [persisted_pair]}
            ), mock.patch.object(
                MEME_RADAR, "utc_now", return_value=fixed_now
            ), mock.patch.object(MEME_RADAR.time, "sleep"):
                code, output, errors = self.run_main_with_stderr(
                    [
                        "scan",
                        "--kw",
                        "cat",
                        "--delay",
                        "0",
                        "--out",
                        str(reports),
                        "--json",
                    ]
                )
                self.assertEqual(2, code)
                self.assertEqual("", output)
                self.assertIn("JSON serialization failed", errors)
                self.assertNotIn("Traceback", errors)
            self.assertEqual(sentinel, report.read_bytes())
            self.assertEqual([], list(reports.glob(".*.tmp")))

    def test_lone_surrogate_query_and_human_provider_text_are_controlled(self):
        # Catches query URL encoding and human UTF-8 output escaping controlled boundaries.
        surrogate = "\ud800"
        with self.subTest(boundary="query keyword"), mock.patch.object(
            MEME_RADAR, "http_json"
        ) as http_call:
            code, output, errors = self.run_main_with_stderr(
                ["scan", "--kw", surrogate, "--delay", "0"]
            )
            self.assertEqual(2, code)
            self.assertEqual("", output)
            self.assertIn("text encoding failed", errors.lower())
            self.assertNotIn("Traceback", errors)
            http_call.assert_not_called()

        hot_source = copy.deepcopy(TOUTIAO_ONE)
        hot_source["data"][0]["Title"] = "猫" + surrogate + "突然爆火"
        with self.subTest(boundary="hot human output"), mock.patch.object(
            MEME_RADAR, "http_json", return_value=hot_source
        ):
            code, output, errors = self.run_main_with_stderr(
                ["hot", "--sources", "toutiao", "--state", "none"]
            )
            self.assertEqual(0, code)
            self.assertEqual("", errors)
            output.encode("utf-8")
            self.assertNotIn(surrogate, output)
            self.assertIn("猫突然爆火", output)

        scan_pair = copy.deepcopy(BASIC_SCAN_PAIR)
        scan_pair["baseToken"]["name"] = "Cat" + surrogate + "Coin"
        with self.subTest(boundary="scan human output"), mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [scan_pair]}
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output, errors = self.run_main_with_stderr(
                ["scan", "--kw", "cat", "--delay", "0"]
            )
            self.assertEqual(0, code)
            self.assertEqual("", errors)
            output.encode("utf-8")
            self.assertNotIn(surrogate, output)
            self.assertIn("CatCoin", output)

    def test_scan_total_query_outage_returns_two(self):
        # Catches all failed DexScreener queries exiting successfully.
        with mock.patch.object(MEME_RADAR, "http_json", return_value={"_error": "offline"}), mock.patch.object(
            MEME_RADAR.time, "sleep"
        ):
            code, output = self.run_main(["scan", "--kw", "cat", "dog", "--json"])
        self.assertEqual(2, code)
        self.assertEqual("source_unavailable", json.loads(output)["status"])

    def test_scan_total_outage_text_never_claims_no_match(self):
        # Catches a query outage being phrased as a valid zero-token search.
        with mock.patch.object(MEME_RADAR, "http_json", return_value={"_error": "offline"}), mock.patch.object(
            MEME_RADAR.time, "sleep"
        ):
            code, output = self.run_main(["scan", "--kw", "cat"])
        self.assertEqual(2, code)
        self.assertIn("数据源暂不可用", output)
        self.assertIn("cat: offline", output)
        self.assertNotIn("未发现", output)
        self.assertNotIn("未取得", output)

    def test_scan_provenance_names_dexscreener_for_full_partial_and_total_outcomes(self):
        # Catches scan status omitting provider-level success/failure provenance.
        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": []}
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output = self.run_main(
                ["scan", "--kw", "cat", "--delay", "0", "--json"]
            )
        full = self.strict_json_loads(output)
        self.assertEqual(0, code)
        self.assertEqual("ok", full["status"])
        self.assertEqual(["DexScreener"], full["sources_ok"])
        self.assertEqual([], full["sources_failed"])
        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": []}
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output = self.run_main(
                ["scan", "--kw", "cat", "--delay", "0"]
            )
        self.assertEqual(0, code)
        self.assertIn("数据源成功: DexScreener", output)

        def partial_response(url, **_kwargs):
            if "q=cat" in url:
                return {"pairs": [copy.deepcopy(BASIC_SCAN_PAIR)]}
            return {"_error": "offline"}

        with mock.patch.object(
            MEME_RADAR, "http_json", side_effect=partial_response
        ), mock.patch.object(MEME_RADAR.time, "sleep"), mock.patch.object(
            MEME_RADAR.time, "time", return_value=1_000_000_000
        ):
            code, output = self.run_main(
                ["scan", "--kw", "cat", "dog", "--delay", "0", "--json"]
            )
        partial = self.strict_json_loads(output)
        self.assertEqual(0, code)
        self.assertEqual("partial", partial["status"])
        self.assertEqual(["DexScreener"], partial["sources_ok"])
        self.assertEqual(1, len(partial["sources_failed"]))
        self.assertIn("DexScreener", partial["sources_failed"][0])
        self.assertIn("dog: offline", partial["sources_failed"][0])
        self.assertEqual(["dog: offline"], partial["errors"])
        with mock.patch.object(
            MEME_RADAR, "http_json", side_effect=partial_response
        ), mock.patch.object(MEME_RADAR.time, "sleep"), mock.patch.object(
            MEME_RADAR.time, "time", return_value=1_000_000_000
        ):
            code, output = self.run_main(
                ["scan", "--kw", "cat", "dog", "--delay", "0"]
            )
        self.assertEqual(0, code)
        self.assertIn("数据源成功: DexScreener", output)
        self.assertIn("数据源失败: DexScreener", output)
        self.assertIn("dog: offline", output)

        def total_response(url, **_kwargs):
            if "q=cat" in url:
                return {"_error": "offline"}
            invalid = copy.deepcopy(BASIC_SCAN_PAIR)
            invalid["baseToken"] = "not-an-object"
            return {"pairs": [invalid]}

        with mock.patch.object(
            MEME_RADAR, "http_json", side_effect=total_response
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output = self.run_main(
                ["scan", "--kw", "cat", "dog", "--delay", "0", "--json"]
            )
        total = self.strict_json_loads(output)
        self.assertEqual(2, code)
        self.assertEqual("source_unavailable", total["status"])
        self.assertEqual([], total["sources_ok"])
        self.assertEqual(2, len(total["sources_failed"]))
        self.assertEqual(2, len(total["errors"]))
        for failure in total["sources_failed"]:
            self.assertIn("DexScreener", failure)
        self.assertIn("cat: offline", total["errors"])
        self.assertTrue(any("dog: invalid schema" in error for error in total["errors"]))
        with mock.patch.object(
            MEME_RADAR, "http_json", side_effect=total_response
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output = self.run_main(
                ["scan", "--kw", "cat", "dog", "--delay", "0"]
            )
        self.assertEqual(2, code)
        self.assertIn("数据源失败: DexScreener", output)
        self.assertIn("数据源暂不可用: DexScreener", output)

    def test_scan_malformed_success_payload_returns_two(self):
        # Catches missing or wrong-typed pairs fields being treated as valid zero results.
        for payload in ({}, {"pairs": {}}, {"pairs": "not-a-list"}):
            with self.subTest(payload=payload), mock.patch.object(
                MEME_RADAR, "http_json", return_value=payload
            ), mock.patch.object(MEME_RADAR.time, "sleep"):
                code, output = self.run_main(["scan", "--kw", "cat", "--json"])
                self.assertEqual(2, code)
                self.assertEqual("source_unavailable", json.loads(output)["status"])

    def test_scan_malformed_pair_element_returns_two_without_crashing(self):
        # Catches a non-object pair being counted completed before enrich crashes.
        with mock.patch.object(
            MEME_RADAR, "http_json", return_value={"pairs": [None]}
        ), mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output = self.run_main(["scan", "--kw", "cat", "--json"])
        result = json.loads(output)
        self.assertEqual(2, code)
        self.assertEqual("source_unavailable", result["status"])
        self.assertEqual(1, len(result["errors"]))
        self.assertEqual(0, result["raw_pairs"])

    def test_scan_rejects_nested_schema_before_completed_or_raw_counts(self):
        # Catches malformed nested fields being counted, hashed, or enriched before validation.
        def with_value(path, value):
            pair = copy.deepcopy(BASIC_SCAN_PAIR)
            cursor = pair
            for part in path[:-1]:
                cursor = cursor[part]
            cursor[path[-1]] = value
            return pair

        malformed = (
            ("baseToken truthy", ("baseToken",), "not-an-object"),
            ("baseToken falsy", ("baseToken",), []),
            ("liquidity truthy", ("liquidity",), "not-an-object"),
            ("liquidity falsy", ("liquidity",), []),
            ("volume truthy", ("volume",), "not-an-object"),
            ("volume falsy", ("volume",), []),
            ("txns truthy", ("txns",), "not-an-object"),
            ("txns falsy", ("txns",), []),
            ("txns h24 truthy", ("txns", "h24"), "not-an-object"),
            ("txns h24 falsy", ("txns", "h24"), []),
            ("chain unhashable", ("chainId",), []),
            ("chain bool", ("chainId",), False),
            ("token address unhashable", ("baseToken", "address"), []),
            ("token name mapping", ("baseToken", "name"), {}),
            ("token symbol bool", ("baseToken", "symbol"), True),
            ("dex list", ("dexId",), []),
            ("pair address mapping", ("pairAddress",), {}),
            ("url bool", ("url",), False),
            ("price list", ("priceUsd",), []),
            ("market cap mapping", ("marketCap",), {}),
            ("fdv bool", ("fdv",), False),
            ("created list", ("pairCreatedAt",), []),
            ("liquidity scalar mapping", ("liquidity", "usd"), {}),
            ("volume scalar bool", ("volume", "h24"), False),
            ("buys list", ("txns", "h24", "buys"), []),
            ("sells mapping", ("txns", "h24", "sells"), {}),
        )
        for label, path, value in malformed:
            with self.subTest(label=label), mock.patch.object(
                MEME_RADAR,
                "http_json",
                return_value={"pairs": [with_value(path, value)]},
            ), mock.patch.object(
                MEME_RADAR, "enrich", wraps=MEME_RADAR.enrich
            ) as enrich_call, mock.patch.object(
                MEME_RADAR.time, "sleep"
            ):
                code, output = self.run_main(["scan", "--kw", "bad", "--json"])
                result = self.strict_json_loads(output)
                self.assertEqual(2, code)
                self.assertEqual("source_unavailable", result["status"])
                self.assertEqual(0, result["raw_pairs"])
                self.assertEqual([], result["sources_ok"])
                self.assertTrue(result["sources_failed"])
                self.assertIn("invalid schema", result["errors"][0])
                enrich_call.assert_not_called()

        valid_other = copy.deepcopy(BASIC_SCAN_PAIR)
        valid_other["chainId"] = "solana"
        valid_other["pairAddress"] = "other-pair"
        valid_other["baseToken"] = {
            "address": "other-token",
            "name": "Other Bad",
            "symbol": "OTHER",
        }
        invalid_second = with_value(("volume",), "not-an-object")

        def mixed_response(url, **_kwargs):
            if "q=good" in url:
                return {"pairs": [copy.deepcopy(BASIC_SCAN_PAIR)]}
            return {"pairs": [valid_other, invalid_second]}

        with mock.patch.object(
            MEME_RADAR, "http_json", side_effect=mixed_response
        ), mock.patch.object(
            MEME_RADAR, "enrich", wraps=MEME_RADAR.enrich
        ) as enrich_call, mock.patch.object(MEME_RADAR.time, "sleep"):
            code, output = self.run_main(
                ["scan", "--kw", "good", "bad", "--delay", "0", "--json"]
            )
        result = self.strict_json_loads(output)
        self.assertEqual(0, code)
        self.assertEqual("partial", result["status"])
        self.assertEqual(1, result["raw_pairs"])
        self.assertEqual(1, result["unique_tokens"])
        self.assertEqual(0, result["query_hits"]["bad"])
        self.assertEqual(["DexScreener"], result["sources_ok"])
        self.assertEqual(1, len(result["sources_failed"]))
        self.assertIn("bad: invalid schema", result["errors"][0])
        self.assertEqual(1, enrich_call.call_count)

    def test_scan_numeric_arguments_reject_nonfinite_and_invalid_ranges(self):
        # Catches argparse accepting values that can poison comparisons or JSON serialization.
        numeric_flags = (
            "--min-liq",
            "--min-mcap",
            "--max-age-hours",
            "--delay",
            "--timeout",
        )
        for flag in numeric_flags:
            for value in ("nan", "inf", "-inf"):
                errors = io.StringIO()
                with self.subTest(flag=flag, value=value):
                    with redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
                        MEME_RADAR.build_parser().parse_args(
                            ["scan", "--kw", "cat", flag, value]
                        )
                    self.assertEqual(2, raised.exception.code)
                    self.assertNotIn("Traceback", errors.getvalue())

        for flag in ("--min-liq", "--min-mcap", "--max-age-hours", "--delay"):
            errors = io.StringIO()
            with self.subTest(flag=flag, value="-1"):
                with redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
                    MEME_RADAR.build_parser().parse_args(
                        ["scan", "--kw", "cat", flag, "-1"]
                    )
                self.assertEqual(2, raised.exception.code)
                self.assertNotIn("Traceback", errors.getvalue())

        for value in ("0", "-1"):
            errors = io.StringIO()
            with self.subTest(flag="--timeout", value=value):
                with redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
                    MEME_RADAR.build_parser().parse_args(
                        ["scan", "--kw", "cat", "--timeout", value]
                    )
                self.assertEqual(2, raised.exception.code)
                self.assertNotIn("Traceback", errors.getvalue())

        args = MEME_RADAR.build_parser().parse_args(
            [
                "scan",
                "--kw",
                "cat",
                "--min-liq",
                "0",
                "--min-mcap",
                "0",
                "--max-age-hours",
                "0",
                "--delay",
                "0",
                "--timeout",
                "0.1",
            ]
        )
        self.assertEqual(0.0, args.min_liq)
        self.assertEqual(0.0, args.min_mcap)
        self.assertEqual(0.0, args.max_age_hours)
        self.assertEqual(0.0, args.delay)
        self.assertEqual(0.1, args.timeout)

    def test_scan_successful_zero_match_returns_zero(self):
        # Catches schema-valid empty/null pair results being treated as unavailable.
        for payload in ({"pairs": []}, {"pairs": None}):
            with self.subTest(payload=payload), mock.patch.object(
                MEME_RADAR, "http_json", return_value=payload
            ), mock.patch.object(MEME_RADAR.time, "sleep"):
                code, output = self.run_main(["scan", "--kw", "cat", "--json"])
                result = json.loads(output)
                self.assertEqual(0, code)
                self.assertEqual("ok", result["status"])
                self.assertEqual(0, result["matched"])

    def test_scan_no_keyword_returns_two(self):
        # Catches a scan with no keyword being classified as a completed empty query.
        code, output = self.run_main(["scan", "--kw", "--json"])
        self.assertEqual(2, code)
        self.assertEqual("invalid_request", json.loads(output)["status"])

    def test_enrich_tolerates_malformed_numeric_fields(self):
        # Catches NaN/Infinity/text/comma values raising or leaking non-finite metrics.
        pair = {
            "baseToken": {"address": "token", "name": "Cat", "symbol": "CAT"},
            "liquidity": {"usd": "NaN"},
            "volume": {"h24": "Infinity"},
            "marketCap": "1e309",
            "fdv": "not-a-number",
            "priceUsd": "NaN",
            "pairCreatedAt": "not-a-timestamp",
            "txns": {"h24": {"buys": "1,234", "sells": "arbitrary text"}},
        }
        with mock.patch.object(MEME_RADAR.time, "time", return_value=2_000_000_000):
            record = MEME_RADAR.enrich(pair)
        self.assertEqual(0.0, record["liquidityUsd"])
        self.assertEqual(0.0, record["volume24h"])
        self.assertEqual(0.0, record["marketCap"])
        self.assertEqual(0.0, record["fdv"])
        self.assertIsNone(record["priceUsd"])
        self.assertIsNone(record["ageHours"])
        self.assertEqual(1234, record["buys24h"])
        self.assertEqual(0, record["sells24h"])


if __name__ == "__main__":
    unittest.main()
