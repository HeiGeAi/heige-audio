#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""heige-audio 提示词离线校验器。

只依赖 Python 3 标准库。用法：

    python3 scripts/check_prompt.py <文件> [--format text|json] [--max-cps 5]

检查五类问题：

1. 时间戳格式与递增：必须是 [1.2s:3.5s]，小数点后一位、小写 s、英文冒号；
   单条区间终点大于起点；同一份提示词内起点不得倒退。
2. 台词字数容量：中文每秒 3 到 5 个汉字，只拦截超出上限的情况。
3. 排他声明：整份提示词是否写了不要什么；有台词是否声明只说引号内；
   有字幕、署名等屏幕文字是否声明无需朗读。
4. 视觉词黑名单：8K、焦距、景深、特写、构图、色调、16:9 等不发声的词。
5. 角色声线：角色第一次说台词时，是否已经用（固定属性：...）定义过。

退出码：

    0  只有建议或完全没有问题
    1  至少一个错误
    2  用法错误或文件读取失败
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

# 合法时间戳：[1.2s:3.5s]
VALID_TIMESTAMP = re.compile(r"\[(\d+\.\d)s:(\d+\.\d)s\]")

# 所有半角方括号内容，用于识别写坏的时间戳
BRACKET = re.compile(r"\[([^\[\]]*)\]")

# 全角方括号，直接报格式错误
FULLWIDTH_BRACKET = re.compile(r"［([^［］]*)］")

# 看起来在写时间戳，但格式未必对
TIMESTAMP_LIKE = re.compile(
    r"^\s*\d+(?:\.\d+)?\s*[sS]?\s*[:：,，\-–—~～至到]\s*\d+(?:\.\d+)?\s*[sS]?\s*$"
)

# 中文双引号与英文双引号都接受
QUOTE = re.compile(r"[“\"]([^“”\"]+)[”\"]")

# 汉字与英文数字分开统计
CJK_CHAR = re.compile(r"[㐀-䶿一-鿿]")
LATIN_CHAR = re.compile(r"[A-Za-z0-9]")

# 角色声线定义：角色名（固定属性：...）
VOICE_DEFINITION = re.compile(r"([一-鿿A-Za-z0-9_]{1,12})\s*[（(]\s*固定属性")

# 角色说台词：角色名（可选现场注解）：“引号台词”
SPEAKER = re.compile(r"([一-鿿A-Za-z0-9_]{1,12})(?:（[^）]*）)?\s*[：:]\s*[“\"]")

# 铺底轨覆盖全片，不参与重叠判断
BED_KEYWORDS = ("铺底", "全程", "贯穿", "铺满")

# 排他声明
MUSIC_OFF = re.compile(
    r"(?:无|不要|不加|去掉|去除|不需要)[^，。；\n]{0,6}(?:背景)?(?:音乐|配乐)"
)
VOICE_OFF = re.compile(
    r"(?:无|不要|不加|去掉|去除|不需要)[^，。；\n]{0,6}(?:对白|旁白|人声)"
)
NO_READ = re.compile(r"无需朗读|不需要朗读|不用朗读|不要朗读|不朗读|不必朗读")
ONLY_QUOTES = re.compile(r"只说引号|只念引号|只读引号|仅说引号|仅念引号|台词只用引号")
CLEAN_AUDIO = re.compile(
    r"(?:去除|去掉|清除|消除)[^，。；\n]{0,8}(?:底噪|杂声|杂音|噪声)"
)

# 视觉词黑名单：键为匹配串，值为展示名
VISUAL_WORDS = {
    "8k": "8K",
    "4k": "4K",
    "1080p": "1080P",
    "16:9": "16:9",
    "9:16": "9:16",
    "焦距": "焦距",
    "景深": "景深",
    "特写": "特写",
    "构图": "构图",
    "色调": "色调",
    "光圈": "光圈",
    "景别": "景别",
    "运镜": "运镜",
    "像素": "像素",
    "分辨率": "分辨率",
    "帧率": "帧率",
    "机位": "机位",
}

# 屏幕文字提示词，出现时提醒补“无需朗读”
SCREEN_TEXT = re.compile(r"字幕|署名|招牌|片头字|片尾字|屏幕文字|画面上的字")


@dataclass
class Finding:
    """一条校验结果。"""

    level: str  # error 或 warning
    code: str
    line: int  # 0 表示整份提示词层面的问题
    message: str

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


@dataclass
class Stamp:
    """一条合法时间戳。"""

    line: int
    start: float
    end: float
    raw: str
    text: str


def _add(
    findings: List[Finding], level: str, code: str, line: int, message: str
) -> None:
    """去重后追加一条结果。"""
    item = Finding(level=level, code=code, line=line, message=message)
    if item not in findings:
        findings.append(item)


def count_speech_chars(text: str) -> int:
    """统计台词字数。汉字按字算，英文与数字按字符算，标点不算。"""
    return len(CJK_CHAR.findall(text)) + len(LATIN_CHAR.findall(text))


def _quotes_in(line: str) -> List[str]:
    return [m.group(1) for m in QUOTE.finditer(line)]


def _is_bed(line: str) -> bool:
    return any(word in line for word in BED_KEYWORDS)


def _collect_stamps(lines: Sequence[str], findings: List[Finding]) -> List[Stamp]:
    """校验时间戳格式，并收集合法时间戳。"""
    stamps: List[Stamp] = []

    for line_no, line in enumerate(lines, 1):
        for match in FULLWIDTH_BRACKET.finditer(line):
            if TIMESTAMP_LIKE.match(match.group(1)):
                _add(
                    findings,
                    "error",
                    "E101",
                    line_no,
                    "时间戳用了全角方括号 %s，改成半角方括号 [1.2s:3.5s]"
                    % match.group(0),
                )

        for match in BRACKET.finditer(line):
            raw = match.group(0)
            content = match.group(1)
            if TIMESTAMP_LIKE.match(content) and not VALID_TIMESTAMP.fullmatch(raw):
                _add(
                    findings,
                    "error",
                    "E101",
                    line_no,
                    "时间戳格式不合规：%s，应写成 [1.2s:3.5s]"
                    "（小数点后一位、小写 s、英文冒号）" % raw,
                )

        line_stamps = []
        for match in VALID_TIMESTAMP.finditer(line):
            stamp = Stamp(
                line=line_no,
                start=float(match.group(1)),
                end=float(match.group(2)),
                raw=match.group(0),
                text=line,
            )
            stamps.append(stamp)
            line_stamps.append(stamp)

        if len(line_stamps) > 1:
            _add(
                findings,
                "warning",
                "W101",
                line_no,
                "一行写了 %d 个时间戳，时间轴约定一行一件，拆成多行更清楚"
                % len(line_stamps),
            )

    return stamps


def _split_blocks(stamps: Sequence[Stamp]) -> List[List[Stamp]]:
    """把多份拼在一起的提示词切成独立的段。

    约定：一段提示词内部起点只增不减；出现回到 0.0s 且此前已有正起点时，
    视作下一份提示词开始。这样多个样例可以放在同一个文件里校验。
    """
    blocks: List[List[Stamp]] = []
    current: List[Stamp] = []
    positive_seen = False

    for stamp in stamps:
        if stamp.start == 0.0 and positive_seen:
            blocks.append(current)
            current = []
            positive_seen = False
        current.append(stamp)
        if stamp.start > 0.0:
            positive_seen = True

    if current:
        blocks.append(current)
    return blocks


def _check_timeline(stamps: Sequence[Stamp], findings: List[Finding]) -> None:
    """检查区间终点、起点顺序、重复区间与台词重叠。"""
    for stamp in stamps:
        if stamp.end <= stamp.start:
            _add(
                findings,
                "error",
                "E102",
                stamp.line,
                "区间 %s 的终点不大于起点，改成有长度的区间" % stamp.raw,
            )

    for block in _split_blocks(stamps):
        previous_start: Optional[float] = None
        for stamp in block:
            if previous_start is not None and stamp.start < previous_start - 1e-9:
                _add(
                    findings,
                    "error",
                    "E103",
                    stamp.line,
                    "时间戳起点倒退：%s 排在上一条起点 %.1fs 之后，起点却更早"
                    "。时间轴按事件先后往上写" % (stamp.raw, previous_start),
                )
            previous_start = stamp.start

        for index, first in enumerate(block):
            for second in block[index + 1 :]:
                if _is_bed(first.text) or _is_bed(second.text):
                    continue
                if (
                    first.start == second.start
                    and first.end == second.end
                    and first.line != second.line
                ):
                    _add(
                        findings,
                        "warning",
                        "W102",
                        second.line,
                        "区间 %s 与第 %d 行完全重复，确认是否复制时漏改"
                        % (second.raw, first.line),
                    )
                    continue
                overlaps = first.start < second.end and second.start < first.end
                if not overlaps:
                    continue
                first_has_line = bool(_quotes_in(first.text))
                second_has_line = bool(_quotes_in(second.text))
                if first_has_line and second_has_line:
                    _add(
                        findings,
                        "error",
                        "E106",
                        second.line,
                        "两段台词落在重叠区间：%s 与第 %d 行，同一角色或不同角色"
                        "都会抢拍，错开或合并" % (second.raw, first.line),
                    )


def _check_capacity(
    stamps: Sequence[Stamp], findings: List[Finding], max_cps: float
) -> None:
    """按每秒 max_cps 个汉字检查每个区间里的引号台词是否塞超。"""
    seen_lines = set()
    for stamp in stamps:
        if stamp.line in seen_lines:
            continue
        seen_lines.add(stamp.line)

        quotes = _quotes_in(stamp.text)
        if not quotes:
            continue

        chars = sum(count_speech_chars(item) for item in quotes)
        duration = stamp.end - stamp.start
        if duration <= 0:
            continue

        capacity = duration * max_cps
        if chars <= capacity + 1e-9:
            continue

        need = math.ceil(chars / max_cps * 10) / 10
        _add(
            findings,
            "error",
            "E104",
            stamp.line,
            "台词 %d 字，区间 %.1fs 最多容纳 %d 字（每秒 %g 字），"
            "至少需要 %.1fs，或者删减 %d 字"
            % (chars, duration, int(capacity), max_cps, need, chars - int(capacity)),
        )


def _check_characters(lines: Sequence[str], findings: List[Finding]) -> None:
    """检查角色第一次说台词前是否定义过声线。"""
    definitions: Dict[str, int] = {}
    for line_no, line in enumerate(lines, 1):
        for match in VOICE_DEFINITION.finditer(line):
            name = match.group(1)
            if name not in definitions:
                definitions[name] = line_no

    first_use: Dict[str, int] = {}
    for line_no, line in enumerate(lines, 1):
        for match in SPEAKER.finditer(line):
            name = match.group(1)
            if name not in first_use:
                first_use[name] = line_no

    for name, line_no in first_use.items():
        defined_at = definitions.get(name)
        if defined_at is None:
            _add(
                findings,
                "error",
                "E105",
                line_no,
                "角色“%s”第一次说台词，全篇没有声线定义。"
                "先写 %s（固定属性：年龄感、性别、音区、音色）" % (name, name),
            )
        elif defined_at > line_no:
            _add(
                findings,
                "error",
                "E105",
                line_no,
                "角色“%s”的声线定义在第 %d 行，晚于第 %d 行的首次出场。"
                "把定义挪到第一次说台词之前" % (name, defined_at, line_no),
            )


def _check_exclusivity(lines: Sequence[str], findings: List[Finding]) -> None:
    """检查排他声明是否齐全。"""
    joined = "\n".join(lines)
    has_any = any(
        pattern.search(joined)
        for pattern in (MUSIC_OFF, VOICE_OFF, NO_READ, ONLY_QUOTES, CLEAN_AUDIO)
    )
    if not has_any:
        _add(
            findings,
            "warning",
            "W201",
            0,
            "整份提示词没有排他声明。至少写清不要配乐、不要对白或无需朗读，"
            "模型不写就自己发挥",
        )

    if QUOTE.search(joined) and not ONLY_QUOTES.search(joined):
        _add(
            findings,
            "warning",
            "W202",
            0,
            "有引号台词，但没有声明“人物只说引号内的台词”，模型可能自行加词",
        )

    if SCREEN_TEXT.search(joined) and not NO_READ.search(joined):
        _add(
            findings,
            "warning",
            "W203",
            0,
            "提到字幕、署名或招牌等屏幕文字，但没有声明“无需朗读”",
        )


def _check_visual_words(lines: Sequence[str], findings: List[Finding]) -> None:
    """检查视觉词黑名单。"""
    for line_no, line in enumerate(lines, 1):
        lowered = line.lower()
        for key, label in VISUAL_WORDS.items():
            if key in lowered:
                _add(
                    findings,
                    "warning",
                    "W301",
                    line_no,
                    "出现视觉词“%s”，音频提示词里删掉它，只留发声和混响信息"
                    % label,
                )


def check_text(text: str, max_cps: float = 5.0) -> List[Finding]:
    """校验一段提示词文本，返回全部结果。"""
    lines = text.splitlines()
    findings: List[Finding] = []

    stamps = _collect_stamps(lines, findings)
    _check_timeline(stamps, findings)
    _check_capacity(stamps, findings, max_cps)
    _check_characters(lines, findings)
    _check_exclusivity(lines, findings)
    _check_visual_words(lines, findings)

    findings.sort(key=lambda item: (item.line, 0 if item.level == "error" else 1, item.code))
    return findings


def _location(line: int) -> str:
    return "全文" if line == 0 else "第 %d 行" % line


def format_text(source: str, findings: Sequence[Finding]) -> str:
    """把结果排成适合终端阅读的文本。"""
    errors = [item for item in findings if item.level == "error"]
    warnings = [item for item in findings if item.level == "warning"]

    output = ["提示词校验 · %s" % source, ""]
    if errors:
        output.append("错误 %d 条" % len(errors))
        for item in errors:
            output.append(
                "  %s %s %s" % (item.code, _location(item.line), item.message)
            )
        output.append("")
    if warnings:
        output.append("建议 %d 条" % len(warnings))
        for item in warnings:
            output.append(
                "  %s %s %s" % (item.code, _location(item.line), item.message)
            )
        output.append("")
    if not findings:
        output.extend(["没有发现问题。", ""])

    output.append("结果：%d 个错误，%d 条建议。" % (len(errors), len(warnings)))
    return "\n".join(output)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_prompt.py",
        description="离线校验 Seed Audio 1.5 配音提示词，零第三方依赖。",
    )
    parser.add_argument("path", help="提示词文件路径，传 - 表示从标准输入读取")
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="输出格式，默认 text",
    )
    parser.add_argument(
        "--max-cps",
        type=float,
        default=5.0,
        help="台词每秒最多汉字数，默认 5",
    )
    args = parser.parse_args(argv)

    if args.max_cps <= 0:
        parser.error("--max-cps 必须大于 0")

    if args.path == "-":
        source = "<stdin>"
        text = sys.stdin.read()
    else:
        source = args.path
        path = Path(args.path)
        if not path.is_file():
            print("读取失败：找不到文件 %s" % path, file=sys.stderr)
            return 2
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print("读取失败：%s（%s）" % (path, exc), file=sys.stderr)
            return 2

    findings = check_text(text, max_cps=args.max_cps)
    errors = [item for item in findings if item.level == "error"]
    warnings = [item for item in findings if item.level == "warning"]

    if args.format == "json":
        payload = {
            "ok": not errors,
            "source": source,
            "summary": {"errors": len(errors), "warnings": len(warnings)},
            "findings": [item.to_dict() for item in findings],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_text(source, findings))

    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
