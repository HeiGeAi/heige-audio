#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_prompt.py 的单元测试，只依赖标准库。

运行：

    python3 -m unittest discover -s tests -p "test_*.py" -v
"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_prompt.py"

MODULE_NAME = "check_prompt_under_test"
_spec = importlib.util.spec_from_file_location(MODULE_NAME, SCRIPT)
check_prompt = importlib.util.module_from_spec(_spec)
sys.modules[MODULE_NAME] = check_prompt
_spec.loader.exec_module(check_prompt)

BASE_PROMPT = """\
总时长 20 秒。全程无背景音乐。画面字幕无需朗读。
角色：阿豆（固定属性：男性，三十岁，中低音区，声音偏哑）。
阿豆只说引号内的台词。

[0.0s:20.0s] 铺底：安静的室内，木地板，远处有极轻的车流。
[0.0s:4.0s] 椅子在地板上拖动，摩擦声，衰减慢。
[2.0s:6.0s] 阿豆：“你好，今天怎么样。”
[6.0s:10.0s] 脚步声靠近，停住。
"""


def codes(text):
    return [item.code for item in check_prompt.check_text(text)]


def error_codes(text):
    return [
        item.code
        for item in check_prompt.check_text(text)
        if item.level == "error"
    ]


def warning_codes(text):
    return [
        item.code
        for item in check_prompt.check_text(text)
        if item.level == "warning"
    ]


def run_cli(args, stdin_text=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT)] + args,
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


class TimestampFormatTests(unittest.TestCase):
    def test_clean_prompt_has_no_findings(self):
        self.assertEqual(check_prompt.check_text(BASE_PROMPT), [])

    def test_two_decimal_places_is_error(self):
        self.assertIn("E101", error_codes("[1.20s:3.50s] 环境声。"))

    def test_uppercase_s_is_error(self):
        self.assertIn("E101", error_codes("[1.2S:3.5S] 环境声。"))

    def test_fullwidth_colon_is_error(self):
        self.assertIn("E101", error_codes("[1.2s：3.5s] 环境声。"))

    def test_dash_separator_is_error(self):
        self.assertIn("E101", error_codes("[1.2-3.5s] 环境声。"))

    def test_fullwidth_brackets_are_error(self):
        self.assertIn("E101", error_codes("［1.2s:3.5s］ 环境声。"))

    def test_valid_timestamp_is_not_flagged(self):
        self.assertNotIn("E101", codes("[1.2s:3.5s] 环境声。"))


class TimelineTests(unittest.TestCase):
    def test_zero_length_interval_is_error(self):
        self.assertIn("E102", error_codes("[3.5s:3.5s] 环境声。"))

    def test_start_regression_is_error(self):
        text = (
            "[0.0s:5.0s] 环境声。\n"
            "[6.0s:8.0s] 脚步声。\n"
            "[2.0s:3.0s] 关门声。\n"
        )
        self.assertIn("E103", error_codes(text))

    def test_new_prompt_resets_at_zero(self):
        text = (
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:20.0s] 铺底：房间。\n"
            "[2.0s:5.0s] 阿豆：“好。”\n"
            "[0.0s:20.0s] 铺底：街道。\n"
            "[2.0s:5.0s] 阿豆：“走。”\n"
        )
        self.assertNotIn("E103", error_codes(text))

    def test_duplicate_interval_is_warning(self):
        text = "[1.0s:2.0s] 一声闷响。\n[1.0s:2.0s] 一声闷响。\n"
        self.assertIn("W102", warning_codes(text))

    def test_same_start_different_end_is_not_duplicate(self):
        text = "[1.0s:2.0s] 一声闷响。\n[1.0s:3.0s] 远处的回声。\n"
        self.assertNotIn("W102", warning_codes(text))

    def test_bed_track_does_not_trigger_overlap(self):
        text = (
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:20.0s] 铺底：安静的室内。\n"
            "[2.0s:6.0s] 阿豆：“你好。”\n"
        )
        self.assertNotIn("E106", error_codes(text))

    def test_overlapping_dialogue_is_error(self):
        text = (
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:5.0s] 阿豆：“一二三。”\n"
            "[4.0s:8.0s] 阿豆：“四五六。”\n"
        )
        self.assertIn("E106", error_codes(text))


class NarrativePrefixTests(unittest.TestCase):
    """冒号前是叙述句，不是角色首次出场。"""

    def test_narrative_sentence_is_not_a_speaker(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            '[0.0s:10.0s] 铺底：安静的室内。\n'
            '[2.0s:4.0s] 他想起一句话："嗯。"\n'
        )
        self.assertNotIn("E105", error_codes(text))

    def test_narration_lyrics_subtitles_are_not_speakers(self):
        text = (
            "总时长 20 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "[0.0s:20.0s] 铺底：安静的室内。\n"
            "[2.0s:5.0s] 旁白：“天亮了。”\n"
            "[5.0s:8.0s] 画外音：“有人在敲门。”\n"
            "[8.0s:11.0s] 字幕：“未完待续。”\n"
            "[11.0s:14.0s] 歌词：“月亮代表我的心。”\n"
            "[14.0s:17.0s] 独白：“他一直没有回头。”\n"
        )
        self.assertNotIn("E105", error_codes(text))

    def test_defined_narration_still_checked(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "旁白（固定属性：男性，五十岁，低音区）。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
            "[2.0s:8.0s] 旁白：“很多年后。”\n"
        )
        self.assertEqual(check_prompt.check_text(text), [])

    def test_audio_reference_does_not_truncate_name(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "阿豆@音频1（固定属性：男性，三十岁，中低音区）。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
            "[2.0s:6.0s] 阿豆：“你好。”\n"
        )
        self.assertNotIn("E105", error_codes(text))

    def test_speaker_with_audio_reference_is_registered(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
            "[2.0s:6.0s] 阿豆@音频1：“你好。”\n"
        )
        self.assertIn("E105", error_codes(text))

    def test_definition_on_same_line_as_first_appearance(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "阿豆（固定属性：男性，三十岁）：“你好。”\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
        )
        self.assertNotIn("E105", error_codes(text))


class QuotePairingTests(unittest.TestCase):
    """引号按全文配对，跨行台词也要算容量；没闭合要报错。"""

    def test_line_break_inside_quote_still_checked(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
            "[2.0s:4.0s] 阿豆：“这句话一共十八个字我数过确认没有错的\n"
            "接着还有半句”\n"
        )
        self.assertIn("E104", error_codes(text))

    def test_unclosed_quote_is_error(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
            "[2.0s:6.0s] 阿豆：“没闭合的台词\n"
        )
        self.assertIn("E107", error_codes(text))

    def test_paired_quotes_are_clean(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
            "[2.0s:6.0s] 阿豆：“你好。”\n"
        )
        self.assertNotIn("E107", error_codes(text))

    def test_corner_brackets_are_ignored(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "[0.0s:10.0s] 铺底：安静的『室内』。\n"
        )
        self.assertEqual(check_prompt.check_text(text), [])

    def test_line_break_under_capacity_is_clean(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
            "[2.0s:8.0s] 阿豆：“你好，\n"
            "今天怎么样。”\n"
        )
        self.assertNotIn("E104", error_codes(text))
        self.assertNotIn("E107", error_codes(text))


class BedTrackTests(unittest.TestCase):
    """铺底判定看行角色，不扫台词正文。"""

    def test_bed_word_inside_dialogue_keeps_overlap_error(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "角色：小满（固定属性：女性，二十岁）。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
            "[0.0s:5.0s] 阿豆：“这段旋律贯穿全片。”\n"
            "[4.0s:8.0s] 小满：“听出来了。”\n"
        )
        self.assertIn("E106", error_codes(text))

    def test_full_length_words_inside_dialogue_keep_overlap_error(self):
        for word in ("全程", "铺满", "贯穿", "铺底"):
            text = (
                "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
                "角色：阿豆（固定属性：男性，三十岁）。\n"
                "角色：小满（固定属性：女性，二十岁）。\n"
                "[0.0s:10.0s] 铺底：安静的室内。\n"
                "[0.0s:5.0s] 阿豆：“这句话里有%s两个字。”\n"
                "[4.0s:8.0s] 小满：“听出来了。”\n" % word
            )
            with self.subTest(word=word):
                self.assertIn("E106", error_codes(text))

    def test_bed_marker_line_does_not_trigger_overlap(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:10.0s] 铺底：安静的室内，配乐压低。\n"
            "[2.0s:6.0s] 阿豆：“你好。”\n"
        )
        self.assertNotIn("E106", error_codes(text))


class MultiStampTests(unittest.TestCase):
    """一行多个时间戳时，容量按台词实际所在的区间算。"""

    def test_multiple_stamps_warned(self):
        text = "[0.0s:1.0s] 关门声。 [4.0s:9.0s] 环境声。\n"
        self.assertIn("W101", warning_codes(text))

    def test_single_stamp_per_line_is_clean(self):
        text = "[0.0s:1.0s] 关门声。\n[4.0s:9.0s] 环境声。\n"
        self.assertNotIn("W101", warning_codes(text))

    def test_capacity_uses_the_segment_holding_the_quote(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
            "[0.0s:1.0s] 关门声。 [4.0s:9.0s] 阿豆：“这句话一共二十一个字数过确认没有错。”\n"
        )
        self.assertNotIn("E104", error_codes(text))

    def test_capacity_flags_short_segment_on_the_same_line(self):
        text = (
            "总时长 10 秒。全程无背景音乐。人物只说引号内的台词。\n"
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
            "[0.0s:1.0s] 阿豆：“这句话一共二十一个字数过确认没有错。” [4.0s:9.0s] 关门声。\n"
        )
        self.assertIn("E104", error_codes(text))
        self.assertIn("1.0s", " ".join(item.message for item in check_prompt.check_text(text)))


class CapacityTests(unittest.TestCase):
    def test_overflow_is_error(self):
        text = (
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:5.0s] 阿豆：“%s。”\n" % ("一" * 26)
        )
        self.assertIn("E104", error_codes(text))

    def test_at_limit_is_not_error(self):
        text = (
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:5.0s] 阿豆：“%s。”\n" % ("一" * 25)
        )
        self.assertNotIn("E104", error_codes(text))

    def test_punctuation_does_not_count_as_speech(self):
        text = (
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:5.0s] 阿豆：“%s。”\n" % ("一，" * 25)
        )
        self.assertNotIn("E104", error_codes(text))

    def test_english_counts_half_weight(self):
        text = (
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            '[0.0s:2.0s] 阿豆：“Good morning sir。”\n'
        )
        self.assertNotIn("E104", error_codes(text))

    def test_long_english_still_overflows(self):
        text = (
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            '[0.0s:2.0s] 阿豆：“Good morning sir how are you。”\n'
        )
        self.assertIn("E104", error_codes(text))


class DurationTests(unittest.TestCase):
    def test_over_six_minutes_is_error(self):
        text = (
            "总时长 400 秒。全程无背景音乐。\n"
            "[0.0s:400.0s] 铺底：安静的室内。\n"
        )
        self.assertIn("E108", error_codes(text))

    def test_declared_total_mismatch_is_warning(self):
        text = (
            "总时长 30 秒。全程无背景音乐。\n"
            "[0.0s:20.0s] 铺底：安静的室内。\n"
        )
        self.assertIn("W104", warning_codes(text))

    def test_declared_total_matches(self):
        text = (
            "总时长 20 秒。全程无背景音乐。\n"
            "[0.0s:20.0s] 铺底：安静的室内。\n"
        )
        self.assertNotIn("W104", warning_codes(text))

    def test_minutes_declaration(self):
        text = (
            "总时长 1 分 30 秒。全程无背景音乐。\n"
            "[0.0s:90.0s] 铺底：安静的室内。\n"
        )
        self.assertNotIn("W104", warning_codes(text))

    def test_negative_timestamp_is_error(self):
        text = "[-2.0s:4.0s] 环境声。\n"
        self.assertIn("E101", error_codes(text))

    def test_negative_end_timestamp_is_error(self):
        text = "[1.0s:-2.0s] 环境声。\n"
        self.assertIn("E101", error_codes(text))


class ExclusivityWordingTests(unittest.TestCase):
    def test_forbidden_music_counts_as_declaration(self):
        text = (
            "禁止配乐。避免任何人声。\n"
            "总时长 10 秒。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
        )
        self.assertNotIn("W201", warning_codes(text))

    def test_end_credits_not_read_counts(self):
        text = (
            "总时长 10 秒。全程无背景音乐，片尾字幕不用念。\n"
            "[0.0s:10.0s] 铺底：画面上的片尾署名。\n"
        )
        self.assertNotIn("W203", warning_codes(text))

    def test_no_subtitles_negation_is_exempt(self):
        text = (
            "总时长 10 秒。全程无背景音乐，全程无字幕。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
        )
        self.assertNotIn("W203", warning_codes(text))

    def test_music_word_without_negation_still_warns(self):
        text = (
            "总时长 10 秒。配乐是钢琴与大提琴。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
        )
        self.assertIn("W201", warning_codes(text))

    def test_clean_audio_declaration_counts(self):
        text = (
            "总时长 10 秒。去除原视频底噪与杂声。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
        )
        self.assertNotIn("W201", warning_codes(text))

    def test_bare_noise_word_is_not_a_declaration(self):
        text = (
            "总时长 10 秒。原片有一点底噪。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
        )
        self.assertIn("W201", warning_codes(text))

    def test_only_quotes_declaration_removes_w202(self):
        text = (
            "总时长 10 秒。全程无背景音乐，人物只说引号内的台词。\n"
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
            "[2.0s:6.0s] 阿豆：“你好。”\n"
        )
        self.assertNotIn("W202", warning_codes(text))

    def test_missing_all_exclusivity_is_warning(self):
        text = "总时长 10 秒。\n[0.0s:10.0s] 铺底：安静的室内。\n"
        self.assertIn("W201", warning_codes(text))
        self.assertEqual(error_codes(text), [])

    def test_quotes_without_only_quotes_is_warning(self):
        text = (
            "角色：阿豆（固定属性：男性，三十岁）。\n"
            "[0.0s:5.0s] 阿豆：“你好。”\n"
        )
        self.assertIn("W202", warning_codes(text))

    def test_screen_text_without_no_read_is_warning(self):
        text = "总时长 10 秒。\n[0.0s:10.0s] 铺底：画面上的招牌。\n"
        self.assertIn("W203", warning_codes(text))

    def test_declared_exclusivity_is_clean(self):
        text = (
            "全程无对白，字幕无需朗读。\n"
            "总时长 10 秒。\n"
            "[0.0s:10.0s] 铺底：安静的室内。\n"
        )
        self.assertNotIn("W201", warning_codes(text))
        self.assertNotIn("W203", warning_codes(text))


class VisualWordTests(unittest.TestCase):
    def test_visual_words_are_warnings(self):
        text = "[0.0s:5.0s] 8K 画质，特写，暖色调。\n"
        found = warning_codes(text)
        self.assertEqual(found.count("W301"), 3)

    def test_audio_physical_detail_is_not_flagged(self):
        text = "[0.0s:5.0s] 木地板上的脚步声，瓷砖大厅的回响。\n"
        self.assertNotIn("W301", warning_codes(text))

    def test_sample_rate_is_not_flagged(self):
        text = "[0.0s:5.0s] 48kHz 采样，18kHz 的空气感，8kbps 码率。\n"
        self.assertNotIn("W301", warning_codes(text))

    def test_lowercase_and_embedded_8k_still_flagged(self):
        text = "[0.0s:5.0s] 8k 画质。\n"
        self.assertIn("W301", warning_codes(text))

    def test_resolution_word_is_flagged(self):
        text = "[0.0s:5.0s] 1080p60 的素材。\n"
        self.assertIn("W301", warning_codes(text))


class CharacterTests(unittest.TestCase):
    def test_defined_character_is_clean(self):
        self.assertNotIn("E105", error_codes(BASE_PROMPT))

    def test_undefined_character_is_error(self):
        text = "[0.0s:5.0s] 小满：“你好。”\n"
        self.assertIn("E105", error_codes(text))

    def test_late_definition_is_error(self):
        text = (
            "[0.0s:5.0s] 小满：“你好。”\n"
            "角色：小满（固定属性：女性，二十岁）。\n"
        )
        self.assertIn("E105", error_codes(text))


class CommandLineTests(unittest.TestCase):
    def _write(self, directory, name, text):
        path = Path(directory) / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_warning_only_exits_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write(
                directory,
                "prompt.txt",
                "总时长 10 秒。\n[0.0s:10.0s] 铺底：安静的室内。\n",
            )
            result = run_cli([path])
        self.assertEqual(result.returncode, 0)
        self.assertIn("建议", result.stdout)

    def test_error_exits_one(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write(directory, "prompt.txt", "[1.20s:3.5s] 环境声。\n")
            result = run_cli([path])
        self.assertEqual(result.returncode, 1)
        self.assertIn("E101", result.stdout)

    def test_json_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write(directory, "prompt.txt", "[1.20s:3.5s] 环境声。\n")
            result = run_cli([path, "--format", "json"])
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["summary"]["errors"], 1)
        self.assertIn("E101", [item["code"] for item in payload["findings"]])

    def test_json_ok_true_when_only_warnings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write(
                directory,
                "prompt.txt",
                "总时长 10 秒。\n[0.0s:10.0s] 铺底：安静的室内。\n",
            )
            result = run_cli([path, "--format", "json"])
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["summary"]["errors"], 0)
        self.assertGreaterEqual(payload["summary"]["warnings"], 1)

    def test_stdin_dash(self):
        result = run_cli(["-"], stdin_text="[1.20s:3.5s] 环境声。\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("E101", result.stdout)
        self.assertIn("<stdin>", result.stdout)

    def test_nonfinite_or_unrepresentably_small_rates_report_usage_errors(self):
        for rate in ("nan", "+inf", "-inf", "1e500", "1e-320"):
            with self.subTest(rate=rate):
                result = run_cli(["-", "--max-cps=" + rate], stdin_text=BASE_PROMPT)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("--max-cps", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_library_rejects_invalid_rates_before_processing(self):
        for rate in (float("nan"), float("inf"), -1, 0, True):
            with self.subTest(rate=rate), self.assertRaisesRegex(ValueError, "max-cps"):
                check_prompt.check_text("", max_cps=rate)
        self.assertEqual(check_prompt.check_text(BASE_PROMPT, max_cps=5.5), [])

    def test_max_cps_zero_exits_two(self):
        result = run_cli(["-", "--max-cps", "0"], stdin_text="")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--max-cps", result.stderr)

    def test_max_cps_negative_exits_two(self):
        result = run_cli(["-", "--max-cps", "-1"], stdin_text="")
        self.assertEqual(result.returncode, 2)

    def test_max_cps_not_a_number_exits_two(self):
        result = run_cli(["-", "--max-cps", "abc"], stdin_text="")
        self.assertEqual(result.returncode, 2)

    def test_missing_file_exits_two(self):
        result = run_cli(["/definitely/not/a/prompt.txt"])
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
