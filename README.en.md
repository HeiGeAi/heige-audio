<div align="center">

![Version](https://img.shields.io/badge/version-0.1.0-7c3aed.svg)
[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.11%2B-3776ab.svg)
![Dependencies](https://img.shields.io/badge/dependencies-0-success.svg)
![Tests](https://img.shields.io/badge/tests-71%20passing-success.svg)
[![CI](https://github.com/HeiGeAi/heige-audio/actions/workflows/ci.yml/badge.svg)](https://github.com/HeiGeAi/heige-audio/actions/workflows/ci.yml)

# heige-audio

**A testable dubbing workflow for Seed Audio 1.5 | 把 Seed Audio 1.5 的配音方法做成可测试的标准流程**

Turn a video or a piece of text into a complete sound timeline. Prompts are checked, rules accumulate, and the process is repeatable.

[中文](README.md) | [English](README.en.md)

[What it is](#what-it-is) • [What it checks](#what-it-checks) • [Quick start](#quick-start) • [Prompt anatomy](#prompt-anatomy) • [Where the rules come from](#where-the-rules-come-from) • [Contributing](#contributing) • [License](#license)

</div>

---

## What it is

`heige-audio` is a standard production method for dubbing video with ByteDance Seed Audio 1.5. It covers four jobs: cross-lingual dubbing, re-dubbing a muted video, text-to-audio, and multi-track separation.

This repository is more than documentation. Its core is an offline prompt checker that turns the most common mistakes into executable checks: timestamp format, dialogue capacity, exclusion statements, visual-word blacklist, and character voice definitions. Run the checker before generating in Dreamina or Jianying.

The method comes from a real video production pipeline and is used on every video. Rules keep growing, so the project is built to be tested, checked, and extended.

## What it checks

`scripts/check_prompt.py` uses only the Python 3 standard library and checks ten categories:

| Check | Level | Example |
|---|---|---|
| Timestamp format | error | `[1.20s:3.50s]`, `[1.2S:3.5S]`, `[1.2s：3.5s]`, full-width brackets, negative timestamps |
| Timeline order | error | end before start, start going backwards, two dialogue intervals overlapping |
| Multiple timestamps on one line | warning | two or more timestamps in one line (W101) |
| Duplicate intervals | warning | two intervals with identical start and end (W102) |
| Dialogue capacity | error | 25 Chinese characters in a 4 second interval, over 5 characters per second; Latin letters and digits count as half |
| Character voice | error | a character speaks before a `(固定属性: ...)` definition; narration prefixes such as 旁白 and 字幕 are not characters |
| Exclusion statements | warning | no "no music", dialogue without "only quote lines", screen text without "do not read" |
| Visual words | warning | 8K, focal length, depth of field, close-up, composition, color tone, 16:9; sample rates such as 48kHz are exempt |
| Quote pairing | error | an unclosed quote, or an odd number of quote marks in the file |
| Total duration | error and warning | an interval longer than 6 minutes; a declared total that disagrees with the last interval end |

The exit code is 1 when there are errors and 0 when there are only warnings, so it works as a CI gate. Use `--format json` for machine-readable output.

## Why it is different

| Dimension | Common practice | This project |
|---|---|---|
| Prompt | write as you go, judge by ear | fixed five-part skeleton, generate only when complete |
| Timeline | guess the seconds | enforce `[1.2s:3.5s]`, check start order and dialogue overlap |
| Dialogue | finish writing, then check duration | compute capacity at 3 to 5 Chinese characters per second and fail on overflow |
| Negative constraints | hope the model understands | check each exclusion statement separately |
| Experience | scattered across chats | rules live in the repo with tests and CI |

## Quick start

```bash
git clone https://github.com/HeiGeAi/heige-audio.git
cd heige-audio

# Check a prompt file
python3 scripts/check_prompt.py references/prompt-recipes.md

# Run the tests
python3 -m unittest discover -s tests -p "test_*.py" -v
```

Install as a Claude Code skill:

```bash
git clone https://github.com/HeiGeAi/heige-audio.git ~/.claude/skills/heige-audio
```

Then type `/heige-audio` in a conversation, or just say you need to dub a video.

## Prompt anatomy

A prompt that passes the checker looks like this:

```
Duration 48 seconds. Stereo, close sound field. No background music at all.
On-screen subtitles and end credits are not read aloud.

Character: Adou (fixed attributes: male, around thirty, mid-low register, slightly hoarse).
Adou only speaks the lines inside quotation marks.

[0.0s:48.0s] Bed: a small room with wooden floors, quiet, very light traffic far away.
[0.0s:4.0s] A chair drags across the floor, friction, approaching from a distance, slow decay.
[2.0s:6.5s] Adou: "I worked on this for three days and then found the whole direction was wrong."
[6.5s:8.0s] A short exhale, half laugh and half sigh.
```

Four rules: write timestamps in a strict format; count dialogue characters before assigning time; state exactly what you do not want; delete words that make no sound. Full documentation is in [SKILL.md](SKILL.md), and complete samples for all four jobs are in [references/prompt-recipes.md](references/prompt-recipes.md).

## Where the rules come from

Model facts follow the official ByteDance Seed blog and the PingWest report, verified on 2026-12-01:

| Item | Value |
|---|---|
| Maximum length | 6 minutes per generation |
| Languages | 30+ languages for cross-lingual dubbing |
| Reference audio | up to 6 clips per generation |
| Track separation | voices, effects, and ambience can be separated; plan for up to 6 tracks |
| Timestamp control | dialogue, music, sound effects, and ambience |
| Platforms | Dreamina and Jianying; the API was announced for Volcano Engine |

Source links, verification dates, and caveats are in [references/model-facts.md](references/model-facts.md).

## Repository layout

```
heige-audio/
├── SKILL.md                      main skill document (Chinese)
├── references/
│   ├── model-facts.md            model facts and sources
│   └── prompt-recipes.md         complete samples for four jobs
├── scripts/
│   └── check_prompt.py           offline prompt checker
├── tests/
│   └── test_check_prompt.py      71 unit tests
├── .github/workflows/ci.yml      tests and sample self-check
├── CHANGELOG.md
├── LICENSE
├── README.md
└── README.en.md
```

## Contributing

New rules, new samples, and new tests are welcome. Before submitting, run:

```bash
python3 -m unittest discover -s tests -p "test_*.py"
python3 scripts/check_prompt.py references/prompt-recipes.md
```

When you add a validation rule, add both a positive and a negative test. Prompt samples must pass the checker. Record changes in `CHANGELOG.md`.

## License

Original work is available under [MIT + NO CLAUDE (MITNC-1.0)](LICENSE). Section 2 excludes Anthropic and the other parties defined there. Earlier MIT versions and third-party materials retain their original licenses.
