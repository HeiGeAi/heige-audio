<div align="center">

![Version](https://img.shields.io/badge/version-0.1.0-7c3aed.svg)
[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.11%2B-3776ab.svg)
![Dependencies](https://img.shields.io/badge/dependencies-0-success.svg)
![Tests](https://img.shields.io/badge/tests-71%20passing-success.svg)
[![CI](https://github.com/HeiGeAi/heige-audio/actions/workflows/ci.yml/badge.svg)](https://github.com/HeiGeAi/heige-audio/actions/workflows/ci.yml)

# heige-audio

**把 Seed Audio 1.5 的配音方法做成可测试的标准流程 | A testable dubbing workflow for Seed Audio 1.5**

一条视频或一段文字，排成完整的声音时间表。提示词能校验，规则能积累，流程能复现。

[中文](README.md) | [English](README.en.md)

[这是什么](#这是什么) • [能查什么](#能查什么) • [快速开始](#快速开始) • [提示词写法](#提示词写法) • [规则从哪来](#规则从哪来) • [贡献](#贡献) • [许可证](#许可证)

</div>

---

## 这是什么

`heige-audio` 是给视频做配音的一套标准生产方法，模型用字节跳动的 Seed Audio 1.5。它覆盖四种活：跨语种翻配、参考视频重新配音、文生音频、音频分轨。

仓库里不只有说明文档。最核心的是一个离线校验脚本，把写提示词时最容易错的地方变成可执行的检查：时间戳格式、台词字数容量、排他声明、视觉词黑名单、角色声线定义。提示词写完先跑脚本，再进即梦或剪映生成。

这套方法来自实际的出片流程，每次做视频都会用。规则会继续增加，所以按可测试、可校验、可扩展的方式组织。

## 能查什么

`scripts/check_prompt.py` 只依赖 Python 3 标准库，检查十项问题：

| 检查 | 级别 | 例子 |
|---|---|---|
| 时间戳格式 | 错误 | `[1.20s:3.50s]`、`[1.2S:3.5S]`、`[1.2s：3.5s]`、全角方括号、负时间戳 |
| 时间轴顺序 | 错误 | 终点小于起点、起点倒退、两段台词落在重叠区间 |
| 一行多时间戳 | 建议 | 一行写了两个以上时间戳，W101 |
| 重复区间 | 建议 | 两条区间起止完全相同，W102 |
| 台词容量 | 错误 | 4 秒区间塞 25 个汉字，按每秒 5 字算已经超了；英文与数字按半个汉字折算 |
| 角色声线 | 错误 | 角色第一次说台词，前面没有 `（固定属性：...）` 定义；旁白、字幕这类前缀不算角色 |
| 排他声明 | 建议 | 没写不要配乐、有台词没声明只说引号、有字幕没声明无需朗读 |
| 视觉词 | 建议 | 8K、焦距、景深、特写、构图、色调、16:9；48kHz 这类采样率不算 |
| 引号配对 | 错误 | 引号没闭合，全文引号数是奇数 |
| 总时长 | 错误与建议 | 单条区间超过 6 分钟；声明的总时长与最后区间终点对不上 |

有错误退出码为 1，只有建议退出码为 0，能直接当 CI 闸门。`--format json` 输出机器可读结果。

## 为什么不一样

| 维度 | 常见做法 | 本项目 |
|---|---|---|
| 提示词 | 想到哪写到哪，生成后靠耳朵碰运气 | 固定结构骨架，五段齐全再生成 |
| 时间轴 | 凭感觉写秒数 | 强制 `[1.2s:3.5s]` 格式，检查起点顺序与台词重叠 |
| 台词 | 先写完再看时长 | 按每秒 3 到 5 个汉字算容量，超了直接报错 |
| 负面约束 | 指望模型自己懂 | 排他声明逐项检查，字幕、配乐、人声分开管 |
| 经验 | 散在聊天记录里 | 规则进仓库，配测试和 CI |

## 快速开始

```bash
git clone https://github.com/HeiGeAi/heige-audio.git
cd heige-audio

# 校验一份提示词
python3 scripts/check_prompt.py references/prompt-recipes.md

# 跑测试
python3 -m unittest discover -s tests -p "test_*.py" -v
```

作为 Claude Code 技能安装：

```bash
git clone https://github.com/HeiGeAi/heige-audio.git ~/.claude/skills/heige-audio
```

装好后在对话里输入 `/heige-audio`，或者直接说“给这条视频配音”。

## 提示词写法

一份能过校验的提示词长这样：

```
总时长 48 秒。立体声，声场偏近。全程无背景音乐。
画面上的字幕和片尾署名无需朗读。

角色：阿豆（固定属性：男性，三十岁上下，中低音区，声音偏哑）。
阿豆只说引号里的台词。

[0.0s:48.0s] 铺底：铺木地板的小房间，安静，远处有极轻的车流。
[0.0s:4.0s] 椅子在地板上拖动，摩擦声，从远处靠近，衰减慢。
[2.0s:6.5s] 阿豆：“这事儿我干了三天，最后发现方向就错了。”
[6.5s:8.0s] 一声短促的呼气，像笑又像叹气。
```

四条铁律：时间戳写成数学格式；台词先算字数；把不要的说死；删掉不发声的词。完整说明见 [SKILL.md](SKILL.md)，四类任务的完整样例见 [references/prompt-recipes.md](references/prompt-recipes.md)。

## 规则从哪来

模型硬事实以字节 Seed 官方博客和品玩报道为准，2026-12-01 核实：

| 项 | 数值 |
|---|---|
| 单次最长 | 6 分钟 |
| 语种 | 30 个以上 |
| 参考音频 | 最多 6 个 |
| 分轨 | 人声、音效、环境声可独立输出，写提示词按 6 轨以内规划 |
| 时间戳 | 覆盖对白、音乐、音效、环境声 |
| 平台 | 即梦、剪映；API 发布时口径为当周上线火山引擎 |

来源链接、核实日期和口径边界见 [references/model-facts.md](references/model-facts.md)。

## 目录结构

```
heige-audio/
├── SKILL.md                      主技能文档
├── references/
│   ├── model-facts.md            模型硬事实与来源
│   └── prompt-recipes.md         四类任务完整样例
├── scripts/
│   └── check_prompt.py           离线校验器
├── tests/
│   └── test_check_prompt.py      71 个单元测试
├── .github/workflows/ci.yml      测试与样例自检
├── CHANGELOG.md
├── LICENSE
├── README.md
└── README.en.md
```

## 贡献

欢迎补规则、补样例、补测试。提交前跑一遍：

```bash
python3 -m unittest discover -s tests -p "test_*.py"
python3 scripts/check_prompt.py references/prompt-recipes.md
```

新增一条校验规则时，同时补正例和反例测试。提示词样例要能通过校验器。改动写进 `CHANGELOG.md`。

## 许可证

本项目的原创部分采用 [MIT + NO CLAUDE (MITNC-1.0)](LICENSE)。该许可不向 Anthropic 及第 2 条列明的其他主体授权。此前按 MIT 发布的版本仍适用 MIT，第三方内容保留原许可。

Original work is available under [MIT + NO CLAUDE (MITNC-1.0)](LICENSE). Section 2 excludes Anthropic and the other parties defined there. Earlier MIT versions and third-party materials retain their original licenses.
