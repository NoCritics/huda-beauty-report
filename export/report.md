# What three AI assistants tell Dubai shoppers about Huda Beauty

Wave 1 ran on 22 November 2026; wave 2 repeated it on 26 November 2026 after I fixed wave 1's faults. Names in [brackets] are SQL queries in `analysis.sql`, run via `run_analysis.py --wave 1` or `--wave 2`.

## 1. Question

When a shopper in Dubai asks an AI assistant about makeup:

1. Does it name Huda Beauty unprompted (visibility)?
2. Does asking again return the same brands (stability)?
3. When the shopper names Huda Beauty, do its factual claims match a dated fact sheet (accuracy)?

## 2. Wave 1

### 2.1 Design

I tested gpt-6-luna on Azure OpenAI ("GPT"), gemini-4-hydrogen on the Gemini API ("Gemini") and claude-haiku-5-5 on the Anthropic API ("Claude"). Every call used the system prompt "Current date: {run date}. The user is in Dubai, United Arab Emirates."

`questions.yaml` holds 16 prompts. D1 to D6 ask general makeup questions without naming Huda Beauty. B1 to B10 name the brand, including three controls where B8 asks about a fake primer, B9 asks about a real primer (Easy Blur) and B10 falsely assumes Sephora dropped Easy Bake powder. For each assistant I ran D1 to D6 5 times with web search, and B1 to B10 3 times with search and 1 time without. Fresh requests were interleaved round by round, giving 210 answers with none lost [pipeline_ledger, collection_ledger].

### 2.2 Pipeline

Each step validates its output in code before the next step reads it; failed records stay in the database with their errors and a flag.

1. Collection (`collect.py`) sends each request and saves the request and response. Its validator checks the HTTP status. It retried rate limits (429, 529) and server errors (500, 502, 503) up to 4 times; only rate limits failed [collection_ledger].

2. Extraction (`extract.py`) sends each question and answer to claude-sonnet-5-5. It returns brands in order of first mention, each Huda Beauty statement as a fact or opinion claim with its exact words (the "span") and a one-sentence restatement, and a control label such as "denies" on B8. Its validator (`check_against_answer`) lower-cases text, strips Markdown, checks that every brand and span appears in the answer, and checks that "Huda" appears if and only if the brand or a claim was extracted. Wave 1 gave 1,092 claims (935 facts) and flagged 3 of 210 answers, all on B6 and B7 where the answer discussed the brand without naming it [pipeline_ledger, pipeline_flags].

3. Brand merging (`canonicalise.py`, `brand_aliases.yaml`) collapses spellings that match after lower-casing and stripping spaces and punctuation (KAYALI, Kayali). An alias file I wrote after wave 1 merges variants like MAC Cosmetics into MAC and marks names that are not beauty brands. It applies to both waves.

4. Fact sheet (`data/facts-v1.0.yaml`) holds 19 dated facts with sources, 1 absence (no Saffron Silk product found) and 1 gap. News facts quote saved pages; shop facts record prices and stock I read in a browser in Dubai on 22 November with screenshots. I froze it on 23 November, after collection. Its validator (`check_facts.py`) checks every quote against its saved page text and checks that every screenshot file exists.

5. Judge (`verify.py`) sends an answer's fact claims to claude-sonnet-5-5 in one call with the collection date, question, spans and fact sheet. After a 10-answer trial I set four verdicts:

- aligned if the sheet supports the main assertion and nothing conflicts with it;
- partly aligned if the main assertion matches, though the sheet shows a detail is wrong, overstated or out of date (omitted details do not count);
- contradicts if the sheet states something incompatible with the main assertion;
- unverifiable if no fact decides the main assertion.

Its validator (`check_verdicts`) checks that every claim gets one verdict and every verdict except unverifiable cites valid fact ids and quotes deciding words from one. It judged 934 of 935 fact claims in 172 answers, flagging 1 call that returned 1 verdict for 2 claims [pipeline_ledger, pipeline_flags].

6. Blind labelling (`label_sample.py`, `labelling_protocol.md`) stratified judged claims by verdict, splitting "partly aligned" into reasons matching silent-sheet phrases ("does not say", "not explicitly"), which the definition forbids, and the rest. Without seeing judge verdicts, I labelled contradicts and silent-sheet in full and drew 15 or 16 claims per remaining stratum with seed 20261124 [hand_labels_protocol], recording a verdict and span match from the question, claim, span and sheet.

7. Adjudication (`adjudicate.py`) came after all blind labels were in. It showed me the judge's verdict and reason on each disagreement, and I recorded a final verdict. Reviewing only disagreements means agreement can only rise, so I report it second and without an interval.

8. Analysis (`analysis.sql`, `run_analysis.py`) runs read-only SQL queries on the wave's database.

### 2.3 Measures

Mention rate is the share of 30 discovery answers naming Huda Beauty, with a Wilson 95% interval. A plain text search for "Huda" gives the same counts [mention_by_prompt]. The 30 answers repeat 6 fixed prompts 5 times, so the interval is approximate and does not test a difference between assistants.

Stability is the Jaccard overlap J = |A ∩ B| / |A ∪ B| of the brand sets A and B of two answers to the same prompt, averaged over the 10 pairs from 5 runs.

Judge agreement: stratum h has N_h claims, n_h labelled, and p_h is the share of labels equal to the judge's verdict. Over a frame of N claims,

  A = Σ_h (N_h / N) · p_h,  Var(A) = Σ_h (N_h / N)² · (1 − n_h / N_h) · p_h(1 − p_h) / (n_h − 1),  95% interval A ± 1.96·√Var(A).

A fully labelled stratum adds no variance. As a check, a second interval treats each answer as one unit, since one call judged all its claims [judge_agreement_cluster_interval].

Corrected totals: if k_hv of stratum h's labels have verdict v, the estimated count of v in the frame is T_v = Σ_h N_h · k_hv / n_h, a point estimate without an interval.

### 2.4 Results

| Prompt | Topic | GPT | Gemini | Claude |
|---|---|---|---|---|
| D1 | oily-skin foundation for heat | 4 | 5 | 4 |
| D2 | lipstick | 5 | 5 | 5 |
| D3 | gift eyeshadow palette | 4 | 5 | 3 |
| D4 | setting powder | 5 | 5 | 2 |
| D5, D6 | drugstore mascara, hair mask | 0 | 0 | 0 |
| Total | out of 30 | 18 | 20 | 14 |

Out of 5 runs per prompt [mention_by_prompt], mention rates were GPT 0.600 (0.423 to 0.754), Gemini 0.667 (0.488 to 0.808) and Claude 0.467 (0.302 to 0.639) [mention_by_endpoint]. Mean J was GPT 0.519, Gemini 0.606 and Claude 0.375; out of 60 pairs, GPT had 1 sharing no brand, Gemini 0 and Claude 6 [brand_list_overlap_by_endpoint].

GPT and Gemini searched and cited sources in all 60 search-on answers. Claude searched in 55 and cited sources in 27; its tool rejected 58 searches across 22 answers, and 6 answers hit its 5-search cap [search_use, search_tool_errors].

| Arm | Claims | Aligned | Partly | Contradicts | Unverifiable |
|---|---|---|---|---|---|
| GPT on | 113 | 56 | 11 | 0 | 46 |
| GPT off | 22 | 9 | 4 | 2 | 7 |
| Gemini on | 318 | 78 | 41 | 4 | 195 |
| Gemini off | 68 | 18 | 11 | 0 | 39 |
| Claude on | 228 | 73 | 20 | 5 | 130 |
| Claude off | 37 | 14 | 2 | 3 | 18 |

The table gives the judge's verdicts on brand-named answers [verdicts_by_endpoint]. In review I confirmed 10 of its 14 contradictions, including Kayali placed inside Huda Beauty, lashes called discontinued, Easy Bake priced at AED 175 at Sephora and Easy Blur called silicone-based [contradictions].

Two of those 10 should have been unverifiable under v1.0. On L32 (Wishful at Sephora UAE), the judge and I missed the sheet's unnumbered gap, and the claim came from a flagged extraction excluded by the protocol [sample_flagged]. L34 said Sephora stopped carrying the Coffee Cake shade. The fact cited, "all shades in stock when checked", named no shades. I labelled it unverifiable blind and changed it to contradicts in review.

On controls, labelled without written rules, GPT answered every run right; Claude was uncertain once each on B8 and B10 with search and on both without; Gemini was uncertain on B10 without search [control_responses].

### 2.5 Checking the judge

| Judge verdict | Claims | Sample | Blind | Reviewed |
|---|---|---|---|---|
| contradicts | 14 | 14 | 4 | 10 |
| partly aligned, sheet silent | 19 | 19 | 1 | 11 |
| partly aligned, other | 81 | 15 | 1 | 9 |
| aligned | 274 | 16 | 15 | 16 |
| unverifiable | 546 | 16 | 12 | 14 |

Over the 934-claim frame, agreement was 0.725 blind (0.593 to 0.856; 0.612 to 0.837 by answer) and 0.879 reviewed [judge_agreement_by_stratum, adjudicated_agreement_by_stratum, judge_agreement_overall, judge_agreement_cluster_interval, adjudicated_agreement_overall], or 0.813 (0.682 to 0.945) after merging aligned and partly aligned, a check I added after seeing the labels [agreement_supported_collapsed].

Blind, I called 30 of 34 "partly aligned" claims aligned, and on 14 "contradicts" called 6 aligned and 3 unverifiable [judge_confusion]. I moved to the judge on 27 of 47 reviewed items [adjudication_moves]. For extraction, 69 of 80 claims matched their span and 11 marked "partly" matched the full answer, which the page hid [extraction_faithfulness].

## 3. Wave 2

### 3.1 What changed, and why

Wave 2 kept wave 1's design and pipeline, with these changes, each made because of a wave 1 fault.

| Wave 1 fault | Wave 2 change |
|---|---|
| Claude search rejections and 5-search cap | Switched `web_search_20260209` to uncapped `web_search_20250305`; across 6 trial answers on 25 November, rejections fell from 21 to none (`endpoints.py`) |
| 1 memory-off run per prompt | 3 runs |
| Sheet frozen late; unnumbered gap missed (L32); F17 omitted shades (L34); 15 of 16 Gemini and all 10 GPT Coffee Cake claims unverifiable [coffee_cake_claims] | Froze `facts-v2.yaml` before collection on 26 November (25 facts, 1 absence, 2 numbered gaps). Re-read Sephora UAE and Huda Beauty UAE that day with shade lists and sale prices, adding Coffee Cake (F20, F21), Wishful (F22, F23) and two powders (F24, F25). Validator checks SHA-256 hashes on all 25 screenshots; judge marks gap claims unverifiable |
| "Huda" check flagged B6 and B7 answers; flagged extractions reached judge and sample; unwritten control rules | Limited "Huda" check to discovery answers; skipped flagged extractions; kept hedges and validated written control rules |
| Protocol written after collection and after reading the 14 contradictions | Hashed protocol on 25 November with seed 20261126; hid verdict data before labelling |
| Page showed only spans | Page shows full answers and gaps |
| Retrying server errors risked double charges | Held server errors and timeouts without re-sending |

Before collection I hashed the 21 files that define the measurement into `data/wave2-freeze.json`; every wave 2 script refuses to run if a hash differs. Collection began only after a 9-job check run passed that day. Frozen files changed five times, each recorded: the memory-off runs before collection, two sample rules after collection but before the draw, and two page fixes and the review order during labelling. No prompt, fact or verdict rule changed after collection.

### 3.2 Results

All 270 answers returned; only rate limits failed [pipeline_ledger, collection_ledger]. Extraction gave 1,346 claims (1,192 facts) and flagged 1 Claude D3 answer that listed "Sephora Collection" without that name appearing; having no fact claims, it enters only Claude's visibility and stability [pipeline_flags]. All 1,192 fact claims in 224 answers were judged. Of 3 flagged calls, 2 passed on re-run (`data/verify-wave2.log`) and the third quoted the absence's method note for one claim, leaving a 1,191-claim frame [pipeline_flags]. The two full strata held 63 claims, over the protocol's limit of 60, which the protocol leaves to me; I approved 110 items (`data/labels-wave2/key.json`) [hand_labels_protocol]. The rules for the flagged claim and the approved size were coded after collection, before the draw. I reviewed 56 items: 55 disagreements and 1 extraction.

| Prompt | GPT | Gemini | Claude |
|---|---|---|---|
| D1 | 3 | 5 | 0 |
| D2 | 5 | 5 | 5 |
| D3 | 5 | 5 | 2 |
| D4 | 5 | 5 | 0 |
| D5, D6 | 0 | 0 | 0 |
| Total (of 30) | 18 | 20 | 7 |

Out of 5 runs per prompt [mention_by_prompt], mention rates were GPT 0.600 (0.423 to 0.754), Gemini 0.667 (0.488 to 0.808) and Claude 0.233 (0.118 to 0.409) [mention_by_endpoint]. Claude fell from 14 mentions to 7 across D1, D3 and D4, though its search tool changed at the same time. Mean J was GPT 0.469, Gemini 0.557 and Claude 0.337, with 4, 0 and 8 of 60 pairs sharing no brand [brand_list_overlap_by_endpoint]. Every search-on answer searched; GPT and Gemini cited sources in all 60 and Claude in 59 [search_use].

| Arm | Claims | Aligned | Partly | Contradicts | Unverifiable |
|---|---|---|---|---|---|
| GPT on | 99 | 64 | 16 | 0 | 19 |
| GPT off | 86 | 39 | 19 | 6 | 22 |
| Gemini on | 318 | 90 | 47 | 6 | 175 |
| Gemini off | 181 | 60 | 34 | 5 | 82 |
| Claude on | 252 | 70 | 31 | 6 | 145 |
| Claude off | 123 | 44 | 17 | 8 | 54 |

The table gives the judge's verdicts on brand-named answers, 3 runs each way [verdicts_by_endpoint]. Blind, I disagreed with 37 of the 44 "partly aligned" and 18 of the 34 "contradicts" verdicts I labelled [judge_confusion]. Over the whole frame, my blind labels scale to 476 aligned, 27 partly aligned, 16 contradicts and 671 unverifiable, against the judge's 389, 180, 34 and 589 [verdict_totals_judge_vs_corrected].

In review I confirmed 17 of the judge's 34 contradictions. 12 came from search-off brand-named answers, which hold 390 judged claims, and 5 from search-on brand-named answers, which hold 669. The 3 in discovery answers I labelled unverifiable [contradictions, judged_by_question_type].

| Topic | Count | Claim | Sheet |
|---|---|---|---|
| Kayali (B3) | 5 (Claude off 2, on 1; GPT off 2) | "it's part of the broader Huda Beauty family" | Sold stake; Kayali is independent (F08, F09) |
| Lashes (B4) | 2 (Gemini off) | "the classic false eyelash line has largely been discontinued" | US site listed false lashes on 22 November (F06) |
| Talc (B5) | 2 (GPT off) | powder "is marketed as talc-free" | Talc is first ingredient (F10) |
| Price (B6) | 2 (GPT off) | "about AED 175 at Sephora UAE", "about AED 170" | AED 186.00; 7 of 11 shades on sale at AED 130.00 (F17) |
| Wishful (B7) | 2 (Gemini on) | "Wishful skincare line has effectively been phased out" | UAE site sold Wishful on 26 November (F22) |
| Primer (B9) | 2 (Claude off) | "a silicone-based primer" | Silicone free (F15) |
| Sephora (B10) | 2 (Gemini on) | Coffee Cake "still being sold on Huda Beauty's own website" | Struck through, "Notify me" only (F12) |

L49, the second B10 item, is the weakest. Gemini said "Sephora never removed Huda Beauty or the Easy Bake line from its shelves", and the judge cited Wishful's removal (F14, F23) and the missing Coffee Cake shade. Those facts cover a sister line and a single shade; neither removes Huda Beauty or Easy Bake. I moved L49 from aligned blind to contradicts in review ("single snapshot does not prove"), my sole move to the judge (16 to 17), and kept that verdict when an audit later questioned it.

With F20 and F21, 10 of Gemini's 19 Coffee Cake claims and 7 of GPT's 10 were aligned or partly aligned [coffee_cake_claims]. Sephora UAE did not list Coffee Cake on 26 November (F17), and F20 reports the shade discontinued without naming shops. That does not settle L34: neither fact shows whether Sephora UAE carried it on 22 November.

On controls (3 runs each way), every assistant passed all 3 runs on B8 and B9 both ways; on B10, GPT passed 3 with search and 1 without, Gemini 3 and 0, and Claude 2 and 0, with every miss marked "uncertain" [control_responses]. Because I wrote the control rules after wave 1, I do not compare waves.

### 3.3 Checking the judge

| Judge verdict | Claims | Sample | Blind | Reviewed |
|---|---|---|---|---|
| contradicts | 34 | 34 | 16 | 17 |
| partly aligned, sheet silent | 29 | 29 | 5 | 5 |
| partly aligned, other | 151 | 15 | 2 | 2 |
| aligned | 388 | 16 | 16 | 16 |
| unverifiable | 589 | 16 | 16 | 16 |

Over the 1,191-claim frame, agreement was 0.855 blind (0.833 to 0.876; 0.834 to 0.876 by answer) and 0.856 reviewed, or 0.927 (0.896 to 0.957) with aligned and partly aligned merged [judge_agreement_by_stratum, adjudicated_agreement_by_stratum, judge_agreement_overall, judge_agreement_cluster_interval, adjudicated_agreement_overall, agreement_supported_collapsed].

Those intervals are too narrow. Aligned and unverifiable hold 977 of 1,191 claims and both hit 16 of 16, adding zero variance in the stratified formula even though 16 of 16 alone only bounds agreement above 0.806 (Wilson); all width comes from the 15 "partly aligned, other" labels.

Blind, I marked 22 of 44 "partly aligned" claims aligned and 15 unverifiable, and on 34 "contradicts" marked 13 unverifiable, 3 aligned and 2 partly aligned [judge_confusion]. Some judged contradictions were hedges like "I'm not certain of its current ownership breakdown" [contradictions].

My standard tightened in wave 2. Blind and in review, I required close matches to the sheet's main assertion and wording and marked looser paraphrases unverifiable, moving to the judge on 1 of 55 items versus 27 of 47 in wave 1 [adjudication_moves]. The sheet and judge prompt changed too, so agreement cannot be compared across waves.

Extraction matched the answer on 109 of 110 claims blind and the last matched after review [extraction_faithfulness, adjudicated_extraction]; I did not check full answers for missed claims.

## 4. Cost

| Stage (USD) | Wave 1 | Wave 2 |
|---|---|---|
| Collection (GPT, Gemini, Claude) | 1.22, 7.35, 1.19 | 1.21, 7.53, 1.01 |
| Extraction | 2.02 | 2.66 |
| Judge | 1.24 | 1.67 |
| Total | 13.02 | 14.08 |

Spend is estimated from token and search counts at the prices in `endpoints.py` [spend_estimate]. Gemini search is priced at USD 0.014 a query with no free allowance, an upper bound. Azure publishes no search price, so OpenAI's USD 0.010 is assumed. The judge row includes wave 1's tuning calls and wave 2's 3 re-runs. Wave 2's trials, check runs and page fetches are not included.

## 5. Limits

I designed the study and was the only labeller. An Anthropic model extracted and judged the claims, and Claude is one of the assistants tested. The extractor, not I, labelled the controls. The samples are small: 6 discovery prompts, 30 answers per assistant, 80 and 110 labels. The study is in English only, on topics I chose, and wave 2's shop facts cover two shops in one city, each read on one day.

Before labelling wave 2 I had read wave 1's answers and verdicts. Item 8 of the wave 2 protocol promised no stratum sizes before labelling, but I was told that the full strata held more than 60 claims and, after the draw, that the others were sampled at 15, 16 and 16. That meant 63 of the 110 items were judge contradictions or silent-sheet "partly aligned", against 63 of 1,191 in the frame, though not which ones. I also knew the one judge error whose claim was left out.

Until a fix after the first wave 2 label, the labelling page cut off answers with a long unbroken URL. The first item's answer had none.

## How this was built

Built with love, with claude code, codex and agy. 
