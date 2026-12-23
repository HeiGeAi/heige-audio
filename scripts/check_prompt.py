#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""heige-audio 提示词离线校验器。

只依赖 Python 3 标准库。用法：

    python3 scripts/check_prompt.py <文件> [--format text|json] [--max-cps 5]

检查七类问题：

1. 时间戳格式与递增：必须是 [1.2s:3.5s]，小数点后一位、小写 s、英文冒号；
   单条区间终点大于起点；同一份提示词内起点不得倒退；不能出现负时间戳。
2. 台词字数容量：中文每秒 3 到 5 个汉字，英文与数字按半个汉字折算，只拦截
   超出上限的情况。引号按全文配对，跨行的台词按所在区间算。
3. 排他声明：整份提示词是否写了不要什么；有台词是否声明只说引号内；
   有字幕、署名等屏幕文字是否声明无需朗读。
4. 视觉词黑名单：8K、焦距、景深、特写、构图、色调、16:9 等不发声的词。
5. 角色声线：角色第一次说台词时，是否已经用（固定属性：...）定义过。
   旁白、画外音、字幕等叙述性前缀不算角色。
6. 引号配对：全文引号必须成对闭合。
7. 总时长：单次生成不超过 6 分钟；声明的总时长要和最后一条区间的终点对得上。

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
from bisect import bisect_right
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

# 单次生成上限，单位秒
MAX_DURATION = 360.0

# 英文与数字折算成汉字字数的权重
LATIN_WEIGHT = 0.5

# 声明总时长与时间轴终点的允许误差，单位秒
DURATION_TOLERANCE = 0.05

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

# 负时间戳：起点或终点带减号
NEGATIVE_TIMESTAMP = re.compile(r"(?:^|[:：])\s*-\s*\d")

# 中文双引号与英文双引号都接受
QUOTE = re.compile(r"[“\"]([^“”\"]+)[”\"]")

# 汉字与英文数字分开统计
CJK_CHAR = re.compile(r"[㐀-䶿一-鿿]")
LATIN_CHAR = re.compile(r"[A-Za-z0-9]")

# 角色声线定义：角色名（固定属性：...），允许带 @音频1 这样的样音引用
VOICE_DEFINITION = re.compile(
    r"([一-鿿A-Za-z0-9_]{1,12})(?:[@＠]\s*音频\s*\d)?\s*[（(]\s*固定属性"
)

# 角色说台词：角色名（可选 @样音、可选现场注解）：“引号台词”
SPEAKER = re.compile(
    r"([一-鿿A-Za-z0-9_]{1,12})(?:[@＠]\s*音频\s*\d)?"
    r"(?:（[^）]*）)?\s*[：:]\s*[“\"]"
)

# 铺底轨写在行首，带“铺底”标记
BED_PREFIX = "铺底"

# 叙述性前缀里不会出现在人名里的词
NON_CHARACTER_WORDS = (
    "旁白",
    "画外音",
    "画外",
    "字幕",
    "歌词",
    "独白",
    "内心",
    "心声",
    "声音",
    "众人",
    "大家",
    "全场",
    "广播",
    "喇叭",
    "通知",
    "提示",
    "画面",
)

# 叙述性前缀里不会出现在人名里的字（代词、动词、助词）
NON_CHARACTER_CHARS = set(
    "他她它我你您咱俺这那哪谁"
    "的就都也还又很太在是有把被让叫"
    "说想问道念唱读讲写"
    "了着过地得吗呢啊呀吧"
)

# 排他声明：动词表覆盖“禁止”“避免”这类写法
NEGATION_VERBS = (
    r"(?:无|没有|不要|不加|不添加|不带|不含|不包含|不用|无需|不需要|不必|"
    r"去掉|去除|清除|删除|禁止|避免|免掉)"
)
MUSIC_OFF = re.compile(
    NEGATION_VERBS + r"[^，。；\n]{0,6}(?:背景)?(?:音乐|配乐|BGM)", re.IGNORECASE
)
VOICE_OFF = re.compile(
    NEGATION_VERBS + r"[^，。；\n]{0,6}(?:对白|旁白|人声|配音)"
)
NO_READ = re.compile(
    r"无需朗读|不需要朗读|不用朗读|不要朗读|不朗读|不必朗读|"
    r"无需念|不用念|不要念|不必念|不念|"
    r"无需读|不用读|不要读|不必读|不读|"
    r"无需配音|不用配音|不必配音"
)
ONLY_QUOTES = re.compile(r"只说引号|只念引号|只读引号|仅说引号|仅念引号|台词只用引号")
CLEAN_AUDIO = re.compile(
    r"(?:去除|去掉|清除|消除)[^，。；\n]{0,8}(?:底噪|杂声|杂音|噪声)"
)

# 屏幕文字被否定的写法：全程无字幕、不打字幕、不出现署名
SCREEN_TEXT_NEGATION = re.compile(
    r"(?:无|没有|不打|不加|不出现|不放|不用|不要|无需|不必|去掉|删除|避免)"
    r"[^，。；\n]{0,4}$"
)

# 声明的总时长
TOTAL_DURATION = re.compile(
    r"总时长\s*[:：]?\s*(?:(\d+(?:\.\d+)?)\s*分(?:钟)?\s*"
    r"(?:(\d+(?:\.\d+)?)\s*秒)?|(\d+(?:\.\d+)?)\s*秒)"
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


def _build_visual_patterns() -> Dict[str, "re.Pattern[str]"]:
    """给英文和数字词加词边界，避免 48kHz 命中 8k。"""
    patterns: Dict[str, "re.Pattern[str]"] = {}
    for key in VISUAL_WORDS:
        escaped = re.escape(key)
        if re.fullmatch(r"[0-9]+[a-z]+", key):
            patterns[key] = re.compile(r"(?<![a-z0-9])%s(?![a-z])" % escaped)
        elif ":" in key:
            patterns[key] = re.compile(r"(?<![0-9])%s(?![0-9])" % escaped)
        else:
            patterns[key] = re.compile(escaped)
    return patterns


VISUAL_PATTERNS = _build_visual_patterns()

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
class Quote:
    """一对配对成功的引号。start 与 end 是引号内容在原文本里的偏移。"""

    start: int
    end: int
    text: str


@dataclass
class Stamp:
    """一条合法时间戳，连同它后面那一段文字。"""

    line: int
    start: float
    end: float
    raw: str
    segment: str  # 该时间戳到下一个时间戳（或行尾）之间的文字
    seg_start: int  # segment 在原文本里的起始偏移
    seg_end: int  # segment 在原文本里的结束偏移
    quote_chars: float = 0.0  # 落在本区间里的台词字数，英文数字按权重折算
    has_quote: bool = False


def _add(
    findings: List[Finding], level: str, code: str, line: int, message: str
) -> None:
    """去重后追加一条结果。"""
    item = Finding(level=level, code=code, line=line, message=message)
    if item not in findings:
        findings.append(item)


def count_speech_chars(text: str) -> float:
    """统计台词字数。汉字按字算，英文与数字按半个汉字算，标点不算。"""
    return len(CJK_CHAR.findall(text)) + LATIN_WEIGHT * len(LATIN_CHAR.findall(text))


def _format_count(value: float) -> str:
    """把折算后的字数排成整数或一位小数。"""
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return ("%.1f" % value).rstrip("0").rstrip(".")


def _pair_quotes(text: str) -> Tuple[List[Quote], int, Optional[int]]:
    """按全文配对引号，返回（引号对，引号总数，最后未闭合的引号位置）。

    引号可能跨行，所以不逐行处理。中文双引号优先用开闭形状判断，
    半角双引号按出现顺序一开一合。
    """
    quotes: List[Quote] = []
    total = 0
    open_pos: Optional[int] = None
    last_pos: Optional[int] = None

    for index, char in enumerate(text):
        if char == "“":
            total += 1
            last_pos = index
            open_pos = index
        elif char == "”":
            total += 1
            last_pos = index
            if open_pos is not None:
                quotes.append(
                    Quote(open_pos + 1, index, text[open_pos + 1 : index])
                )
                open_pos = None
        elif char == '"':
            total += 1
            last_pos = index
            if open_pos is None:
                open_pos = index
            else:
                quotes.append(
                    Quote(open_pos + 1, index, text[open_pos + 1 : index])
                )
                open_pos = None

    return quotes, total, (open_pos if open_pos is not None else last_pos)


def _is_bed(stamp: Stamp, block_start: float, block_end: float, has_inner: bool) -> bool:
    """判断一条时间戳是不是铺底轨。

    只看行角色，不扫台词正文：行首写“铺底”，或者一条不带台词的区间盖住全片。
    """
    body = stamp.segment.strip()
    if body.startswith(BED_PREFIX):
        return True
    if stamp.has_quote or not has_inner:
        return False
    return (
        abs(stamp.start - block_start) < 1e-9 and abs(stamp.end - block_end) < 1e-9
    )


def _collect_stamps(
    lines: Sequence[str],
    line_starts: Sequence[int],
    quotes: Sequence[Quote],
    findings: List[Finding],
) -> List[Stamp]:
    """校验时间戳格式，收集合法时间戳，并把引号台词归到所在区间。"""
    stamps: List[Stamp] = []

    for line_no, line in enumerate(lines, 1):
        base = line_starts[line_no - 1]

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
            if NEGATIVE_TIMESTAMP.search(content):
                _add(
                    findings,
                    "error",
                    "E101",
                    line_no,
                    "时间戳不能为负：%s，时间轴从 0.0s 起算" % raw,
                )
            elif TIMESTAMP_LIKE.match(content) and not VALID_TIMESTAMP.fullmatch(raw):
                _add(
                    findings,
                    "error",
                    "E101",
                    line_no,
                    "时间戳格式不合规：%s，应写成 [1.2s:3.5s]"
                    "（小数点后一位、小写 s、英文冒号）" % raw,
                )

        line_stamps = list(VALID_TIMESTAMP.finditer(line))
        for index, match in enumerate(line_stamps):
            segment_end = (
                line_stamps[index + 1].start() if index + 1 < len(line_stamps) else len(line)
            )
            stamps.append(
                Stamp(
                    line=line_no,
                    start=float(match.group(1)),
                    end=float(match.group(2)),
                    raw=match.group(0),
                    segment=line[match.end() : segment_end],
                    seg_start=base + match.end(),
                    seg_end=base + segment_end,
                )
            )

        if len(line_stamps) > 1:
            _add(
                findings,
                "warning",
                "W101",
                line_no,
                "一行写了 %d 个时间戳，时间轴约定一行一件，拆成多行更清楚"
                % len(line_stamps),
            )

    for stamp in stamps:
        owned = [item for item in quotes if stamp.seg_start <= item.start < stamp.seg_end]
        if owned:
            stamp.has_quote = True
            stamp.quote_chars = sum(count_speech_chars(item.text) for item in owned)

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

        block_start = min(item.start for item in block)
        block_end = max(item.end for item in block)
        has_inner = any(
            item.start > block_start + 1e-9 or item.end < block_end - 1e-9
            for item in block
        )
        bed = [_is_bed(item, block_start, block_end, has_inner) for item in block]

        for index, first in enumerate(block):
            for offset, second in enumerate(block[index + 1 :], index + 1):
                if bed[index] or bed[offset]:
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
                if first.has_quote and second.has_quote:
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
    """检查每个区间里的引号台词是否塞超每秒 max_cps 字。"""
    for stamp in stamps:
        if not stamp.has_quote:
            continue

        chars = stamp.quote_chars
        duration = stamp.end - stamp.start
        if duration <= 0:
            continue

        capacity = duration * max_cps
        if chars <= capacity + 1e-9:
            continue

        tenths = chars / max_cps * 10
        if not math.isfinite(tenths):
            raise ValueError("--max-cps 过小，无法计算台词时长")
        need = math.ceil(tenths) / 10
        _add(
            findings,
            "error",
            "E104",
            stamp.line,
            "台词 %s 字，区间 %.1fs 最多容纳 %s 字（每秒 %g 字），"
            "至少需要 %.1fs，或者删减 %s 字"
            % (
                _format_count(chars),
                duration,
                _format_count(math.floor(capacity)),
                max_cps,
                need,
                _format_count(chars - math.floor(capacity)),
            ),
        )


def _is_character_name(name: str, definitions: Dict[str, int]) -> bool:
    """判断冒号前的这段文字是不是角色名。

    已定义的名字一律算角色；没定义的，要求它像个人名：不超过六个字，
    不含代词、动词、助词，也不是旁白、字幕这类叙述性标记。
    """
    if name in definitions:
        return True
    if len(name) > 6:
        return False
    if any(word in name for word in NON_CHARACTER_WORDS):
        return False
    if any(char in NON_CHARACTER_CHARS for char in name):
        return False
    return True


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
        body = VALID_TIMESTAMP.sub(" ", line)
        for match in SPEAKER.finditer(body):
            name = match.group(1)
            if not _is_character_name(name, definitions):
                continue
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


def _screen_text_needs_read(joined: str) -> bool:
    """有屏幕文字，且没有被“无字幕”“不打署名”这类说法否定。"""
    for match in SCREEN_TEXT.finditer(joined):
        prefix = joined[max(0, match.start() - 5) : match.start()]
        if not SCREEN_TEXT_NEGATION.search(prefix):
            return True
    return False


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

    if _screen_text_needs_read(joined) and not NO_READ.search(joined):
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
            if VISUAL_PATTERNS[key].search(lowered):
                _add(
                    findings,
                    "warning",
                    "W301",
                    line_no,
                    "出现视觉词“%s”，音频提示词里删掉它，只留发声和混响信息"
                    % label,
                )


def _declared_seconds(match: "re.Match[str]") -> float:
    """把“48 秒”“1 分 30 秒”换算成秒。"""
    if match.group(1) is not None:
        seconds = float(match.group(1)) * 60
        if match.group(2) is not None:
            seconds += float(match.group(2))
        return seconds
    return float(match.group(3))


def _check_duration(
    lines: Sequence[str], stamps: Sequence[Stamp], findings: List[Finding]
) -> None:
    """检查六分钟上限，以及声明的总时长与时间轴终点是否一致。"""
    declarations: List[Tuple[int, float]] = []
    for line_no, line in enumerate(lines, 1):
        for match in TOTAL_DURATION.finditer(line):
            seconds = _declared_seconds(match)
            declarations.append((line_no, seconds))
            if seconds > MAX_DURATION + 1e-9:
                _add(
                    findings,
                    "error",
                    "E108",
                    line_no,
                    "声明的总时长 %s 秒超过单次 6 分钟上限，拆成多段分别生成"
                    % _format_count(seconds),
                )

    for block in _split_blocks(stamps):
        block_end = max(item.end for item in block)
        if block_end > MAX_DURATION + 1e-9:
            _add(
                findings,
                "error",
                "E108",
                block[-1].line,
                "区间终点 %.1fs 超过单次 6 分钟上限，拆成多段分别生成" % block_end,
            )

        earlier = [item for item in declarations if item[0] < block[0].line]
        if not earlier:
            continue
        line_no, declared = earlier[-1]
        if abs(declared - block_end) > DURATION_TOLERANCE:
            _add(
                findings,
                "warning",
                "W104",
                line_no,
                "声明的总时长 %s 秒与时间轴最后一条区间的终点 %.1fs 对不上，"
                "确认总时长或区间终点" % (_format_count(declared), block_end),
            )


def _validate_max_cps(value: float) -> None:
    try:
        if type(value) in (int, float) and math.isfinite(value) and value > 0:
            return
    except OverflowError:
        pass
    raise ValueError("--max-cps 必须是大于 0 的有限数")


def check_text(text: str, max_cps: float = 5.0) -> List[Finding]:
    """校验一段提示词文本，返回全部结果。"""
    _validate_max_cps(max_cps)
    raw_lines = text.splitlines(keepends=True)
    lines = [item.rstrip("\r\n") for item in raw_lines]

    line_starts: List[int] = []
    offset = 0
    for item in raw_lines:
        line_starts.append(offset)
        offset += len(item)

    def line_of(position: int, total: int = len(lines)) -> int:
        if not line_starts:
            return 1
        return max(1, min(bisect_right(line_starts, position), total))

    findings: List[Finding] = []

    quotes, quote_total, open_pos = _pair_quotes(text)
    if quote_total % 2 == 1:
        position = open_pos if open_pos is not None else 0
        _add(
            findings,
            "error",
            "E107",
            line_of(position),
            "引号没有闭合：全文 %d 个引号，奇数个配不成对。台词要用一对“”括完整，"
            "跨行也算同一句" % quote_total,
        )

    stamps = _collect_stamps(lines, line_starts, quotes, findings)
    _check_timeline(stamps, findings)
    _check_capacity(stamps, findings, max_cps)
    _check_characters(lines, findings)
    _check_exclusivity(lines, findings)
    _check_visual_words(lines, findings)
    _check_duration(lines, stamps, findings)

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

    try:
        _validate_max_cps(args.max_cps)
    except ValueError as exc:
        parser.error(str(exc))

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

    try:
        findings = check_text(text, max_cps=args.max_cps)
    except ValueError as exc:
        parser.error(str(exc))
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
