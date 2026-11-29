# Huda Beauty in AI assistant answers

A small study of what three AI assistants tell shoppers in Dubai about Huda Beauty:
- Do they name the brand unprompted?
- Do they name the same brands when asked again?
- Do their claims about the brand match a dated fact sheet?

The assistants were GPT (gpt-6-luna on Azure), Gemini (gemini-4-hydrogen) and Claude (claude-haiku-5-5). Answers were collected in two waves, on 22 and 26 November 2026. claude-sonnet-5-5 extracted the claims and judged them, and I checked a sample of its verdicts by hand.

## Read

- [Report](https://nocritics.github.io/huda-beauty-report/export/huda-beauty-ai-report.html)
- [Annex](https://nocritics.github.io/huda-beauty-report/export/huda-beauty-ai-report-annex.html): pipeline, formulas, cost
- [Technical note](export/report.md): the full method and results, in Markdown

## What is here

| Path | Contents |
|---|---|
| `questions.yaml` | The 16 prompts |
| `facts.yaml`, `facts-v2.yaml` | Fact sheets v1.0 (wave 1) and v2.0 (wave 2) |
| `collect.py` … `adjudicate.py` | Pipeline, in order: `collect.py`, `extract.py`, `canonicalise.py`, `verify.py`, `label_sample.py`, `adjudicate.py` |
| `waves.py`, `freeze.py` | Where each wave's files live, and the hash check every stage runs first |
| `analysis.sql`, `run_analysis.py` | Every figure in the report, as named queries |
| `data/` | Both waves' databases, query outputs, hand labels, logs, freeze manifests |
| `export/` | Reports and `report-data.json`, the data embedded in them |

## Reproduce

Python 3.11. Install the dependencies with `pip install -r requirements.txt`.

`python run_analysis.py --wave 1` (or `--wave 2`) re-runs every query on the stored data and needs no keys. Printed as UTF-8, its output matches `data/analysis-wave1.txt` (or `-wave2`) byte for byte; on Windows, set `PYTHONIOENCODING=utf-8` first. `python export_report_data.py` rebuilds `report-data.json` from those files.

Collecting new answers needs your own API keys in `.env`, with the names given in `.env.example`, your own Azure deployment URL in `endpoints.py`, and a new wave in `waves.py`. Wave 1 is read-only and wave 2 is frozen.

## Code versions

The tag `as-run` is the code exactly as it produced both waves. After the study I removed dead code and duplicated helpers. Re-running every query with the cleaned code gives byte-identical output for both waves, and all tests pass. The cleanup changed the hashes of 7 frozen files, so I re-froze wave 2 on 30 November 2026. The earlier manifest is `data/wave2-freeze-superseded-0052.json`.

## Not included

- API keys.
- The screenshots I took to pin down the fact sheets. Without them, `check_facts.py` cannot complete its check.

## How it was built

Built with coding agents (Claude Code, Codex, Antigravity) under my direction. I set the design, checked the shops in Dubai, and did all the labelling and review.
