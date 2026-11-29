# Huda Beauty in AI assistant answers

What three AI assistants (GPT, Gemini, Claude) tell shoppers in Dubai about Huda Beauty:
- whether they name it unprompted;
- whether they name the same brands when asked again;
- whether their claims match a dated fact sheet.

Answers were collected in two waves, on 22 and 26 November 2026.

[Report](https://nocritics.github.io/huda-beauty-report/export/huda-beauty-ai-report.html) · [Annex](https://nocritics.github.io/huda-beauty-report/export/huda-beauty-ai-report-annex.html) · [Technical note](export/report.md)

## Layout

- `pipeline/`: scripts and SQL. Run order: collect, extract, canonicalise, verify, label_sample, adjudicate, run_analysis.
- `study/`: prompts, fact sheets, brand aliases, labelling protocols.
- `data/`: both waves' databases, query outputs, hand labels, logs, freeze manifests.
- `export/`: the reports and the data behind them.

## Reproduce

Python 3.11.

```
pip install -r requirements.txt
python pipeline/run_analysis.py --wave 2
```

This needs no keys. The output matches `data/analysis-wave2.txt`; on Windows, set `PYTHONIOENCODING=utf-8` first.

Collecting new answers needs three keys in `.env`: `FOUNDRY_API_KEY`, `GEMINI_API_KEY` and `ANTHROPIC_CONSOLE_API_KEY`. It also needs your own Azure URL in `pipeline/endpoints.py`.

The tag `as-run` is the code exactly as it ran. Later commits only tidy and move files, with identical output; superseded freeze manifests are kept in `data/`. API keys and screenshots are not included.

Built with coding agents (Claude Code, Codex, Antigravity) under my direction.
