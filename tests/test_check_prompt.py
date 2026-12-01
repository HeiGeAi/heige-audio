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


class ExclusivityTests(unittest.TestCase):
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

    def test_missing_file_exits_two(self):
        result = run_cli(["/definitely/not/a/prompt.txt"])
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
