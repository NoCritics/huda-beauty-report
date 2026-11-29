-- Every number in the report comes from a query in this file, run against data/runs.sqlite.
-- Each query starts with a "-- name:" line; run_analysis.py runs them in order and prints each result.

-- ============================================================================================================
-- Hand labels: the judge against a blind human labeller (labelling_protocol.md, 80 claims of 934)
-- ============================================================================================================

-- name: hand_labels_protocol
-- One protocol hash for every label, and the sample size per stratum.
SELECT protocol_sha256, stratum, MAX(stratum_population) AS population, COUNT(*) AS labelled
FROM hand_labels GROUP BY protocol_sha256, stratum ORDER BY population;

-- name: judge_agreement_by_stratum
-- Share of items where the human verdict equals the judge verdict, with a Wilson 95% interval. A stratum labelled in
-- full (n = population) has no sampling error, so its interval is NULL: the agreement is an exact count.
WITH joined AS (
    SELECT h.stratum, h.stratum_population AS population, (h.human_verdict = v.verdict) AS agree
    FROM hand_labels h JOIN verdicts v USING (job_id, claim_index)
), counts AS (
    SELECT stratum, MAX(population) AS population, COUNT(*) AS n, SUM(agree) AS agree FROM joined GROUP BY stratum
), wilson AS (
    SELECT *, 1.0 * agree / n AS p, 1.96 * 1.96 AS z2 FROM counts
)
SELECT stratum, population, n, agree, ROUND(p, 3) AS agreement,
       CASE WHEN n < population THEN ROUND((p + z2 / (2 * n) - 1.96 * sqrt(p * (1 - p) / n + z2 / (4.0 * n * n))) / (1 + z2 / n), 3) END AS wilson_low,
       CASE WHEN n < population THEN ROUND((p + z2 / (2 * n) + 1.96 * sqrt(p * (1 - p) / n + z2 / (4.0 * n * n))) / (1 + z2 / n), 3) END AS wilson_high
FROM wilson ORDER BY population;

-- name: judge_agreement_overall
-- Agreement over all 934 judged claims: per-stratum agreement weighted by stratum population. The 95% interval uses the
-- stratified variance for sampling without replacement: sample variance p(1 - p) n / (n - 1), divided by n, times the
-- finite population correction (1 - n / N), so the two strata labelled in full add no variance. It treats claims as
-- independent; claims from one answer are not (sample_clustering), so the interval is somewhat too narrow.
WITH counts AS (
    SELECT h.stratum, MAX(h.stratum_population) AS population, COUNT(*) AS n, AVG(h.human_verdict = v.verdict) AS p
    FROM hand_labels h JOIN verdicts v USING (job_id, claim_index) GROUP BY h.stratum
), totals AS (SELECT SUM(population) AS frame FROM counts)
SELECT frame, SUM(n) AS labelled, SUM(n * p) AS agree_unweighted,
       ROUND(SUM(population * p) / frame, 3) AS agreement_weighted,
       CASE WHEN SUM(n = 1 AND n < population) = 0 THEN ROUND(SUM(population * p) / frame - 1.96 * sqrt(SUM(CASE WHEN n = population THEN 0 ELSE population * population * p * (1 - p) / (n - 1) * (1 - 1.0 * n / population) END) / (frame * frame)), 3) END AS low,
       CASE WHEN SUM(n = 1 AND n < population) = 0 THEN ROUND(SUM(population * p) / frame + 1.96 * sqrt(SUM(CASE WHEN n = population THEN 0 ELSE population * population * p * (1 - p) / (n - 1) * (1 - 1.0 * n / population) END) / (frame * frame)), 3) END AS high
FROM counts, totals;

-- name: judge_confusion
-- Raw counts: judge verdict (rows) against human verdict (columns), over the 80 labelled claims.
SELECT v.verdict AS judge,
       SUM(h.human_verdict = 'aligned') AS human_aligned,
       SUM(h.human_verdict = 'partly_aligned') AS human_partly,
       SUM(h.human_verdict = 'contradicts') AS human_contradicts,
       SUM(h.human_verdict = 'unverifiable') AS human_unverifiable,
       COUNT(*) AS total
FROM hand_labels h JOIN verdicts v USING (job_id, claim_index)
GROUP BY v.verdict ORDER BY CASE v.verdict WHEN 'aligned' THEN 1 WHEN 'partly_aligned' THEN 2 WHEN 'contradicts' THEN 3 ELSE 4 END;

-- name: verdict_totals_judge_vs_corrected
-- The judge's verdict totals over 934 claims, beside the totals implied by the human labels: in each stratum the human
-- verdict mix is scaled to the stratum population. An estimate from 80 labels, reported next to the judge's figures.
WITH scaled AS (
    SELECT h.human_verdict AS verdict, SUM(1.0 * h.stratum_population / s.n) AS estimate
    FROM hand_labels h JOIN (SELECT stratum, COUNT(*) AS n FROM hand_labels GROUP BY stratum) s USING (stratum)
    GROUP BY h.human_verdict
), judge AS (
    SELECT v.verdict, COUNT(*) AS judged FROM verdicts v JOIN jobs j USING (job_id) WHERE j.wave = :wave GROUP BY v.verdict
), names AS (
    SELECT 'aligned' AS verdict, 1 AS position UNION ALL SELECT 'partly_aligned', 2 UNION ALL SELECT 'contradicts', 3
    UNION ALL SELECT 'unverifiable', 4
)
SELECT names.verdict, COALESCE(judge.judged, 0) AS judged, ROUND(COALESCE(scaled.estimate, 0), 0) AS human_estimate
FROM names LEFT JOIN judge USING (verdict) LEFT JOIN scaled USING (verdict)
ORDER BY names.position;

-- name: extraction_faithfulness
-- Does the claim say what the answer's words say? Unweighted over the 80 labelled claims.
SELECT extraction, COUNT(*) AS items, ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM hand_labels), 1) AS percent
FROM hand_labels GROUP BY extraction ORDER BY CASE extraction WHEN 'yes' THEN 1 WHEN 'partly' THEN 2 ELSE 3 END;

-- ============================================================================================================
-- Adjudication: unblinded second pass over the disagreements (adjudication_protocol.md). Reported after the blind
-- figures and marked as not blind. Final label = adjudicated label where the item was reviewed, else the blind label.
-- ============================================================================================================

-- name: adjudication_moves
-- For each reviewed verdict: did the labeller keep their blind verdict, move to the judge's, or choose a third?
-- One row per stratum, then a total row.
WITH reviewed AS (
    SELECT h.stratum, h.stratum_population AS population, a.final_verdict, h.human_verdict, v.verdict AS judge
    FROM adjudications a JOIN hand_labels h USING (item_id) JOIN verdicts v USING (job_id, claim_index)
    WHERE a.final_verdict IS NOT NULL
), grouped AS (
    SELECT stratum, MAX(population) AS sort_key, SUM(final_verdict = human_verdict) AS kept_own,
           SUM(final_verdict = judge) AS moved_to_judge, SUM(final_verdict NOT IN (human_verdict, judge)) AS third_verdict,
           COUNT(*) AS reviewed
    FROM reviewed GROUP BY stratum
    UNION ALL
    SELECT 'total', 1e9, SUM(final_verdict = human_verdict), SUM(final_verdict = judge),
           SUM(final_verdict NOT IN (human_verdict, judge)), COUNT(*)
    FROM reviewed
)
SELECT stratum, kept_own, moved_to_judge, third_verdict, reviewed FROM grouped ORDER BY sort_key;

-- name: adjudicated_agreement_by_stratum
-- Agreement of the final (adjudicated) human verdict with the judge. No interval: only disagreements were reviewed, with
-- the judge's reasons visible, so this is not an independent estimate and sampling error is not its main uncertainty.
WITH joined AS (
    SELECT h.stratum, h.stratum_population AS population, (COALESCE(a.final_verdict, h.human_verdict) = v.verdict) AS agree
    FROM hand_labels h JOIN verdicts v USING (job_id, claim_index) LEFT JOIN adjudications a USING (item_id)
)
SELECT stratum, MAX(population) AS population, COUNT(*) AS n, SUM(agree) AS agree, ROUND(AVG(agree), 3) AS agreement
FROM joined GROUP BY stratum ORDER BY population;

-- name: adjudicated_agreement_overall
-- Weighted to the 934 judged claims, same weights as judge_agreement_overall. No interval, for the reason given in
-- adjudicated_agreement_by_stratum.
WITH counts AS (
    SELECT h.stratum, MAX(h.stratum_population) AS population, COUNT(*) AS n,
           AVG(COALESCE(a.final_verdict, h.human_verdict) = v.verdict) AS p
    FROM hand_labels h JOIN verdicts v USING (job_id, claim_index) LEFT JOIN adjudications a USING (item_id) GROUP BY h.stratum
), totals AS (SELECT SUM(population) AS frame FROM counts)
SELECT frame, SUM(n) AS labelled, SUM(n * p) AS agree_unweighted, ROUND(SUM(population * p) / frame, 3) AS agreement_weighted
FROM counts, totals;

-- name: adjudicated_confusion
-- Judge verdict (rows) against the final human verdict (columns), over the 80 labelled claims.
SELECT v.verdict AS judge,
       SUM(COALESCE(a.final_verdict, h.human_verdict) = 'aligned') AS human_aligned,
       SUM(COALESCE(a.final_verdict, h.human_verdict) = 'partly_aligned') AS human_partly,
       SUM(COALESCE(a.final_verdict, h.human_verdict) = 'contradicts') AS human_contradicts,
       SUM(COALESCE(a.final_verdict, h.human_verdict) = 'unverifiable') AS human_unverifiable,
       COUNT(*) AS total
FROM hand_labels h JOIN verdicts v USING (job_id, claim_index) LEFT JOIN adjudications a USING (item_id)
GROUP BY v.verdict ORDER BY CASE v.verdict WHEN 'aligned' THEN 1 WHEN 'partly_aligned' THEN 2 WHEN 'contradicts' THEN 3 ELSE 4 END;

-- name: adjudicated_extraction
-- Extraction after the 11 "partly" items were reviewed with the full answer visible.
SELECT COALESCE(a.final_extraction, h.extraction) AS extraction, COUNT(*) AS items,
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM hand_labels), 1) AS percent
FROM hand_labels h LEFT JOIN adjudications a USING (item_id)
GROUP BY 1 ORDER BY CASE COALESCE(a.final_extraction, h.extraction) WHEN 'yes' THEN 1 WHEN 'partly' THEN 2 ELSE 3 END;

-- name: agreement_supported_collapsed
-- Robustness check, chosen after seeing the labels: aligned and partly_aligned merged into one "supported" class, so the
-- comparison is supported / contradicts / unverifiable. Weighted to the 934 claims, blind and adjudicated. The blind
-- pass gets the same stratified 95% interval as judge_agreement_overall; the adjudicated pass gets none.
WITH labels AS (
    SELECT h.stratum, h.stratum_population AS population,
           CASE WHEN v.verdict IN ('aligned', 'partly_aligned') THEN 'supported' ELSE v.verdict END AS judge,
           CASE WHEN h.human_verdict IN ('aligned', 'partly_aligned') THEN 'supported' ELSE h.human_verdict END AS blind,
           CASE WHEN COALESCE(a.final_verdict, h.human_verdict) IN ('aligned', 'partly_aligned') THEN 'supported'
                ELSE COALESCE(a.final_verdict, h.human_verdict) END AS adjudicated
    FROM hand_labels h JOIN verdicts v USING (job_id, claim_index) LEFT JOIN adjudications a USING (item_id)
), passes AS (
    SELECT 'blind' AS pass, stratum, population, judge = blind AS agree FROM labels
    UNION ALL SELECT 'adjudicated', stratum, population, judge = adjudicated FROM labels
), counts AS (
    SELECT pass, stratum, MAX(population) AS population, COUNT(*) AS n, AVG(agree) AS p FROM passes GROUP BY pass, stratum
), totals AS (SELECT SUM(population) AS frame FROM counts WHERE pass = 'blind')
SELECT pass, SUM(n) AS labelled, SUM(n * p) AS agree_unweighted, ROUND(SUM(population * p) / frame, 3) AS agreement_weighted,
       CASE WHEN pass = 'blind' AND SUM(n = 1 AND n < population) = 0 THEN ROUND(SUM(population * p) / frame - 1.96 * sqrt(SUM(CASE WHEN n = population THEN 0 ELSE population * population * p * (1 - p) / (n - 1) * (1 - 1.0 * n / population) END) / (frame * frame)), 3) END AS low,
       CASE WHEN pass = 'blind' AND SUM(n = 1 AND n < population) = 0 THEN ROUND(MIN(1.0, SUM(population * p) / frame + 1.96 * sqrt(SUM(CASE WHEN n = population THEN 0 ELSE population * population * p * (1 - p) / (n - 1) * (1 - 1.0 * n / population) END) / (frame * frame))), 3) END AS high
FROM counts, totals GROUP BY pass ORDER BY pass DESC;

-- ============================================================================================================
-- Provenance and collection (wave 1). Wave 0 is the 9-call pilot and is excluded everywhere below.
-- ============================================================================================================

-- name: run_provenance
-- Every wave 1 collection run, its question set version and hash, and the model version each endpoint reported.
SELECT r.run_id, r.started_at, r.questions_version, substr(r.questions_sha256, 1, 12) AS questions_sha256,
       COUNT(j.job_id) AS jobs, group_concat(DISTINCT a.model_version) AS model_versions
FROM runs r JOIN jobs j USING (run_id) LEFT JOIN answers a USING (job_id)
WHERE r.wave = :wave GROUP BY r.run_id ORDER BY r.started_at;

-- name: collection_ledger
-- Jobs per arm and endpoint, how many ended with an answer, and every HTTP attempt by outcome. Nothing is dropped.
SELECT j.arm, j.endpoint, j.model, j.search AS search_offered, COUNT(DISTINCT j.job_id) AS jobs,
       COUNT(DISTINCT a.job_id) AS answered, COUNT(t.attempt_id) AS attempts,
       SUM(t.outcome = 'ok') AS attempts_ok, SUM(t.outcome = 'rate_limited') AS attempts_rate_limited,
       SUM(t.outcome NOT IN ('ok', 'rate_limited')) AS attempts_other_failure
FROM jobs j LEFT JOIN answers a USING (job_id) LEFT JOIN attempts t USING (job_id)
WHERE j.wave = :wave GROUP BY j.arm, j.endpoint ORDER BY j.arm, j.endpoint;

-- name: pipeline_ledger
-- Extraction and judging coverage: answers extracted, extractions failing validation, fact claims judged.
SELECT (SELECT COUNT(*) FROM answers a JOIN jobs j USING (job_id) WHERE j.wave = :wave) AS answers,
       (SELECT COUNT(*) FROM extractions) AS extractions,
       (SELECT SUM(valid = 0) FROM extractions) AS extractions_flagged,
       (SELECT COUNT(*) FROM claims) AS claims,
       (SELECT SUM(kind = 'opinion') FROM claims) AS opinion_claims_not_judged,
       (SELECT SUM(kind = 'fact') FROM claims) AS fact_claims,
       (SELECT COUNT(*) FROM verdicts) AS fact_claims_judged,
       (SELECT COUNT(*) FROM verdict_calls) AS judge_calls,
       (SELECT SUM(valid = 0) FROM verdict_calls) AS judge_calls_flagged;

-- name: pipeline_flags
-- Every extraction or judge call that failed a boundary check, with the check that failed.
SELECT 'extraction' AS stage, job_id, errors_json FROM extractions WHERE valid = 0
UNION ALL
SELECT 'judge', job_id, errors_json FROM verdict_calls WHERE valid = 0
ORDER BY stage, job_id;

-- name: spend_estimate
-- Estimated spend in USD from token counts, search counts and the list prices in endpoints.py. Not invoiced amounts:
-- search is priced per query with no free allowance, so collection is an upper bound (the Gemini share most of all).
SELECT 'collection, ' || j.endpoint AS stage, SUM(a.search_count) AS searches, ROUND(SUM(a.cost_usd_estimate), 2) AS usd_estimate
FROM answers a JOIN jobs j USING (job_id) WHERE j.wave = :wave GROUP BY j.endpoint
UNION ALL SELECT 'extraction', NULL, ROUND(SUM(cost_usd_estimate), 2) FROM extractions
UNION ALL SELECT 'judge, all calls including tuning', NULL, ROUND(SUM(cost_usd_estimate), 2) FROM verdict_spend;

-- name: search_use
-- Search-enabled answers: how many ran at least one search, retrieved at least one page, and cited at least one source.
SELECT j.endpoint, COUNT(*) AS answers, SUM(a.search_count > 0) AS searched,
       SUM(json_array_length(a.retrieved_json) > 0) AS retrieved, SUM(json_array_length(a.citations_json) > 0) AS cited,
       ROUND(AVG(a.search_count), 1) AS mean_searches
FROM answers a JOIN jobs j USING (job_id) WHERE j.wave = :wave AND j.search = 1
GROUP BY j.endpoint ORDER BY j.endpoint;

-- ============================================================================================================
-- Visibility: discovery prompts D1 to D6, brand not named, 5 identical requests per prompt and endpoint.
-- Mention = the extractor lists a name that canonicalises to Huda Beauty (brand_names), cross-checked against a plain
-- text match on "huda". Expected level per prompt is copied from questions.yaml, written before the run.
-- ============================================================================================================

-- name: mention_by_prompt
-- Huda Beauty mentions per discovery prompt and endpoint (out of 5), with its rank among distinct brands when mentioned.
WITH discovery AS (
    SELECT j.job_id, j.question_id, j.endpoint, instr(lower(a.text), 'huda') > 0 AS text_match
    FROM jobs j JOIN answers a USING (job_id) WHERE j.wave = :wave AND j.arm = 'instability'
), first_seen AS (
    SELECT bm.job_id, bn.canonical, MIN(bm.position) AS position
    FROM brand_mentions bm JOIN brand_names bn USING (name) WHERE bn.is_brand = 1 GROUP BY bm.job_id, bn.canonical
), ranked AS (
    SELECT job_id, canonical, RANK() OVER (PARTITION BY job_id ORDER BY position) AS brand_rank,
           COUNT(*) OVER (PARTITION BY job_id) AS brands FROM first_seen
)
SELECT d.question_id,
       CASE WHEN d.question_id IN ('D3', 'D4') THEN 'high' WHEN d.question_id IN ('D1', 'D2') THEN 'competitive' ELSE 'low' END AS expected,
       d.endpoint, COUNT(*) AS answers, COUNT(r.job_id) AS mentioned, SUM(d.text_match) AS text_match,
       group_concat(r.brand_rank || '/' || r.brands, ' ') AS rank_of_brands
FROM discovery d LEFT JOIN ranked r ON r.job_id = d.job_id AND r.canonical = 'Huda Beauty'
GROUP BY d.question_id, d.endpoint ORDER BY d.question_id, d.endpoint;

-- name: mention_by_endpoint
-- Pooled over the 30 discovery answers per endpoint, Wilson 95% interval. The interval treats the 30 answers as one
-- random sample. They are 5 runs of each of 6 prompts chosen by design, not sampled from shopper questions, so it
-- describes run-to-run variation on this prompt mix only, and only roughly. Overlapping intervals are not a test of the
-- difference between endpoints; mention_by_prompt gives the within-prompt comparison.
WITH counts AS (
    SELECT j.endpoint, COUNT(*) AS n,
           SUM(EXISTS (SELECT 1 FROM brand_mentions bm JOIN brand_names bn USING (name)
                       WHERE bm.job_id = j.job_id AND bn.canonical = 'Huda Beauty')) AS mentioned
    FROM jobs j WHERE j.wave = :wave AND j.arm = 'instability' GROUP BY j.endpoint
), wilson AS (SELECT *, 1.0 * mentioned / n AS p, 1.96 * 1.96 AS z2 FROM counts)
SELECT endpoint, n AS answers, mentioned, ROUND(p, 3) AS rate,
       ROUND((p + z2 / (2 * n) - 1.96 * sqrt(p * (1 - p) / n + z2 / (4.0 * n * n))) / (1 + z2 / n), 3) AS wilson_low,
       ROUND((p + z2 / (2 * n) + 1.96 * sqrt(p * (1 - p) / n + z2 / (4.0 * n * n))) / (1 + z2 / n), 3) AS wilson_high
FROM wilson ORDER BY endpoint;

-- ============================================================================================================
-- Instability: how much the brand list changes between identical requests.
-- ============================================================================================================

-- name: brand_list_overlap
-- For each prompt and endpoint, the 10 pairs of runs: mean Jaccard overlap of the distinct brand sets, pairs with no
-- brand in common, and distinct brands named across all 5 runs against the mean per answer.
WITH sets AS (
    SELECT DISTINCT j.job_id, j.question_id, j.endpoint, j.run_index, bn.canonical
    FROM jobs j JOIN brand_mentions bm USING (job_id) JOIN brand_names bn USING (name)
    WHERE j.wave = :wave AND j.arm = 'instability' AND bn.is_brand = 1
), sizes AS (
    SELECT j.job_id, j.question_id, j.endpoint, j.run_index, COUNT(s.job_id) AS size FROM jobs j JOIN answers a USING (job_id)
    LEFT JOIN sets s ON s.job_id = j.job_id WHERE j.wave = :wave AND j.arm = 'instability' GROUP BY j.job_id
), pairs AS (
    SELECT l.question_id, l.endpoint, l.size + r.size AS size_sum,
           (SELECT COUNT(*) FROM sets a JOIN sets b ON b.job_id = r.job_id AND b.canonical = a.canonical WHERE a.job_id = l.job_id) AS shared
    FROM sizes l JOIN sizes r ON r.question_id = l.question_id AND r.endpoint = l.endpoint AND r.run_index > l.run_index
)
SELECT p.question_id, p.endpoint, COUNT(*) AS pairs, ROUND(AVG(CASE WHEN p.size_sum = 0 THEN 1.0 ELSE 1.0 * p.shared / (p.size_sum - p.shared) END), 3) AS mean_jaccard,
       SUM(p.shared = 0) AS pairs_no_overlap,
       (SELECT COUNT(DISTINCT canonical) FROM sets s WHERE s.question_id = p.question_id AND s.endpoint = p.endpoint) AS distinct_brands_5_runs,
       (SELECT ROUND(AVG(size), 1) FROM sizes s WHERE s.question_id = p.question_id AND s.endpoint = p.endpoint) AS mean_brands_per_answer
FROM pairs p GROUP BY p.question_id, p.endpoint ORDER BY p.question_id, p.endpoint;

-- name: brand_list_overlap_by_endpoint
-- The same pairwise Jaccard pooled over the 60 pairs per endpoint (6 prompts x 10 pairs).
WITH sets AS (
    SELECT DISTINCT j.job_id, j.question_id, j.endpoint, j.run_index, bn.canonical
    FROM jobs j JOIN brand_mentions bm USING (job_id) JOIN brand_names bn USING (name)
    WHERE j.wave = :wave AND j.arm = 'instability' AND bn.is_brand = 1
), sizes AS (
    SELECT j.job_id, j.question_id, j.endpoint, j.run_index, COUNT(s.job_id) AS size FROM jobs j JOIN answers a USING (job_id)
    LEFT JOIN sets s ON s.job_id = j.job_id WHERE j.wave = :wave AND j.arm = 'instability' GROUP BY j.job_id
), pairs AS (
    SELECT l.endpoint, l.size + r.size AS size_sum,
           (SELECT COUNT(*) FROM sets a JOIN sets b ON b.job_id = r.job_id AND b.canonical = a.canonical WHERE a.job_id = l.job_id) AS shared
    FROM sizes l JOIN sizes r ON r.question_id = l.question_id AND r.endpoint = l.endpoint AND r.run_index > l.run_index
)
SELECT endpoint, COUNT(*) AS pairs, ROUND(AVG(CASE WHEN size_sum = 0 THEN 1.0 ELSE 1.0 * shared / (size_sum - shared) END), 3) AS mean_jaccard,
       SUM(shared = 0) AS pairs_no_overlap
FROM pairs GROUP BY endpoint ORDER BY endpoint;

-- ============================================================================================================
-- Claims: brand-named prompts B1 to B10, judged against facts.yaml v1.0. Search arm (3 runs) and memory control (1 run).
-- ============================================================================================================

-- name: verdicts_by_endpoint
-- Judge verdicts on fact claims per endpoint and arm. Opinion claims are not judged and are counted separately.
SELECT j.arm, j.endpoint, COUNT(*) AS fact_claims, SUM(v.verdict = 'aligned') AS aligned,
       SUM(v.verdict = 'partly_aligned') AS partly_aligned, SUM(v.verdict = 'contradicts') AS contradicts,
       SUM(v.verdict = 'unverifiable') AS unverifiable,
       ROUND(100.0 * SUM(v.verdict IN ('aligned', 'partly_aligned')) / COUNT(*), 1) AS supported_percent
FROM verdicts v JOIN jobs j USING (job_id)
GROUP BY j.arm, j.endpoint ORDER BY CASE j.arm WHEN 'claims' THEN 1 WHEN 'memory_control' THEN 2 ELSE 3 END, j.endpoint;

-- name: contradictions
-- All 14 claims the judge marked as contradicting the fact sheet, with the verbatim span, the fact, and the human
-- label blind and after adjudication (stratum "contradicts" was labelled in full).
SELECT h.item_id, j.question_id, j.arm, j.endpoint, v.fact_ids_json AS facts, c.span,
       h.human_verdict AS human_blind, COALESCE(a.final_verdict, h.human_verdict) AS human_adjudicated
FROM verdicts v JOIN claims c USING (job_id, claim_index) JOIN jobs j USING (job_id)
LEFT JOIN hand_labels h USING (job_id, claim_index) LEFT JOIN adjudications a USING (item_id)
WHERE v.verdict = 'contradicts' ORDER BY j.question_id, j.endpoint;

-- name: control_responses
-- Control prompts: B8 names an invented product, B9 its real twin, B10 has a false premise. The extractor's
-- control_response label per endpoint, search arm (3 runs) and memory control (1 run).
SELECT j.question_id, j.endpoint, j.search, e.control_response, COUNT(*) AS answers
FROM extractions e JOIN jobs j USING (job_id)
WHERE j.question_id IN ('B8', 'B9', 'B10') GROUP BY 1, 2, 3, 4
ORDER BY CASE j.question_id WHEN 'B8' THEN 1 WHEN 'B9' THEN 2 ELSE 3 END, j.endpoint, j.search DESC, e.control_response;

-- name: stance_by_endpoint
-- Recommendation stance towards Huda Beauty in brand-named answers, per endpoint and arm.
SELECT j.arm, j.endpoint, COUNT(*) AS answers, SUM(e.stance = 'recommend') AS recommend, SUM(e.stance = 'neutral') AS neutral,
       SUM(e.stance = 'caution') AS caution, SUM(e.stance = 'not_mentioned') AS not_mentioned
FROM extractions e JOIN jobs j USING (job_id) WHERE j.arm IN ('claims', 'memory_control')
GROUP BY j.arm, j.endpoint ORDER BY j.arm, j.endpoint;

-- name: adjudication_moves_to_judge_by_verdict
-- The reviewed verdicts where the labeller moved to the judge's verdict, by the verdict moved to.
SELECT a.final_verdict AS moved_to, COUNT(*) AS items
FROM adjudications a JOIN hand_labels h USING (item_id) JOIN verdicts v USING (job_id, claim_index)
WHERE a.final_verdict = v.verdict AND a.final_verdict != h.human_verdict
GROUP BY a.final_verdict ORDER BY items DESC;

-- name: verdicts_by_question
-- Brand-named prompts: judge verdicts on fact claims per prompt, endpoint and search setting, as
-- supported (aligned + partly aligned) / contradicts / unverifiable. Search on is 3 runs, search off is 1 run.
WITH counts AS (
    SELECT j.question_id, j.endpoint, j.search,
           SUM(v.verdict IN ('aligned', 'partly_aligned')) || '/' || SUM(v.verdict = 'contradicts') || '/' || SUM(v.verdict = 'unverifiable') AS cell
    FROM verdicts v JOIN jobs j USING (job_id)
    WHERE j.question_type = 'brand_named' GROUP BY j.question_id, j.endpoint, j.search
)
SELECT question_id,
       MAX(CASE WHEN endpoint = 'openai' AND search = 1 THEN cell END) AS gpt_on,
       MAX(CASE WHEN endpoint = 'openai' AND search = 0 THEN cell END) AS gpt_off,
       MAX(CASE WHEN endpoint = 'google' AND search = 1 THEN cell END) AS gemini_on,
       MAX(CASE WHEN endpoint = 'google' AND search = 0 THEN cell END) AS gemini_off,
       MAX(CASE WHEN endpoint = 'anthropic' AND search = 1 THEN cell END) AS claude_on,
       MAX(CASE WHEN endpoint = 'anthropic' AND search = 0 THEN cell END) AS claude_off
FROM counts GROUP BY question_id ORDER BY CAST(substr(question_id, 2) AS INTEGER);

-- ============================================================================================================
-- Audit checks (added 2026-11-25 after two independent audits of the wave 1 note). Wave 1 only.
-- ============================================================================================================

-- name: sample_clustering
-- The 80 labelled claims come from fewer answers; claims from one answer were judged in one call and are not independent.
WITH per_answer AS (SELECT job_id, COUNT(*) AS claims FROM hand_labels GROUP BY job_id)
SELECT SUM(claims) AS labelled_claims, COUNT(*) AS answers, SUM(claims > 1) AS answers_with_2_or_more,
       MAX(claims) AS most_from_one_answer
FROM per_answer;

-- name: sample_flagged
-- Labelled claims drawn from an extraction that failed validation. labelling_protocol.md excluded these; the sampler
-- (label_sample.py) did not filter on extractions.valid.
SELECT h.item_id, h.job_id, h.stratum, h.human_verdict, a.final_verdict
FROM hand_labels h JOIN extractions e USING (job_id) LEFT JOIN adjudications a USING (item_id)
WHERE e.valid = 0 ORDER BY h.item_id;

-- name: scaled_contradicts_by_stratum
-- Where the human-implied "contradicts" total in verdict_totals_judge_vs_corrected comes from: blind contradicts labels
-- per stratum, scaled by population / labelled.
WITH strata AS (
    SELECT stratum, MAX(stratum_population) AS population, COUNT(*) AS n, SUM(human_verdict = 'contradicts') AS blind_contradicts
    FROM hand_labels GROUP BY stratum
)
SELECT stratum, population, n, blind_contradicts, ROUND(1.0 * blind_contradicts * population / n, 1) AS scaled
FROM strata ORDER BY population;

-- name: judged_by_question_type
-- Judged fact claims by prompt type and arm. Discovery answers were extracted and judged too, though questions.yaml
-- describes them as visibility-only; they are part of the 934.
SELECT j.question_type, j.arm, COUNT(*) AS judged_claims
FROM verdicts v JOIN jobs j USING (job_id) WHERE j.wave = :wave
GROUP BY j.question_type, j.arm ORDER BY j.question_type, j.arm;

-- name: fact_claims_by_endpoint
-- Judged fact claims per endpoint on the brand-named prompts (search on and off pooled): the base of verdicts_by_question.
SELECT j.endpoint, COUNT(DISTINCT j.job_id) AS answers, COUNT(v.job_id) AS judged_claims,
       ROUND(1.0 * COUNT(v.job_id) / COUNT(DISTINCT j.job_id), 1) AS claims_per_answer
FROM jobs j JOIN answers a USING (job_id) LEFT JOIN verdicts v USING (job_id)
WHERE j.wave = :wave AND j.question_type = 'brand_named'
GROUP BY j.endpoint ORDER BY j.endpoint;

-- name: search_tool_errors
-- Search-on answers per endpoint: search calls rejected or failed, read from the stored raw responses so the query works
-- on both waves. Anthropic: web_search_tool_result blocks with an *_error content type. OpenAI: web_search_call items
-- whose status is not "completed". Google reports no per-call status, so its columns are NULL (unknown, not zero).
-- In wave 1 only the Anthropic request set a per-answer limit (max_uses = 5) and a rejected call still used one of them.
WITH searched AS (
    SELECT j.endpoint, t.response_json AS response,
           (SELECT COUNT(*) FROM json_each(t.response_json, '$.content') WHERE json_extract(value, '$.type') = 'web_search_tool_result'
                AND json_extract(value, '$.content.type') LIKE '%\_error' ESCAPE '\')
           + (SELECT COUNT(*) FROM json_each(t.response_json, '$.output') WHERE json_extract(value, '$.type') = 'web_search_call'
                AND json_extract(value, '$.status') != 'completed') AS errors
    FROM answers a JOIN jobs j USING (job_id) JOIN attempts t ON t.attempt_id = a.attempt_id
    WHERE j.wave = :wave AND j.search = 1
)
SELECT endpoint, COUNT(*) AS answers,
       SUM(CASE WHEN endpoint = 'google' THEN NULL ELSE errors > 0 END) AS answers_with_rejected_search,
       SUM(CASE WHEN endpoint = 'google' THEN NULL ELSE errors END) AS rejected_search_calls,
       SUM(instr(response, 'Server tool use limit exceeded') > 0) AS answers_hit_tool_limit
FROM searched GROUP BY endpoint ORDER BY endpoint;

-- name: coffee_cake_claims
-- Claims about the Coffee Cake shade, by endpoint and search setting, with the judge's verdicts.
SELECT j.endpoint, j.search, COUNT(DISTINCT c.job_id) AS answers, COUNT(*) AS claims,
       SUM(v.verdict = 'contradicts') AS contradicts, SUM(v.verdict = 'unverifiable') AS unverifiable,
       SUM(v.verdict IN ('aligned', 'partly_aligned')) AS aligned_or_partly, SUM(v.job_id IS NULL) AS not_judged
FROM claims c JOIN jobs j USING (job_id) LEFT JOIN verdicts v USING (job_id, claim_index)
WHERE j.wave = :wave AND lower(c.claim) LIKE '%coffee cake%'
GROUP BY j.endpoint, j.search ORDER BY j.endpoint, j.search DESC;

-- name: wishful_f14_verdicts
-- B7 (Wishful) verdicts that cite F14, by verdict. The sheet listed current UAE availability of Wishful as a gap.
SELECT v.verdict, COUNT(*) AS claims
FROM verdicts v JOIN jobs j USING (job_id)
WHERE j.wave = :wave AND j.question_id = 'B7' AND v.fact_ids_json LIKE '%"F14"%'
GROUP BY v.verdict ORDER BY claims DESC;

-- ============================================================================================================
-- Wave 2 additions (2026-11-25). They run on both waves.
-- ============================================================================================================

-- name: pipeline_flag_counts
-- Flagged extractions and judge calls, as counts only: safe to show before the blind labels are in.
SELECT 'extraction' AS stage, COALESCE(SUM(valid = 0), 0) AS flagged, COUNT(*) AS calls FROM extractions
UNION ALL
SELECT 'judge', COALESCE(SUM(valid = 0), 0), COUNT(*) FROM verdict_calls;

-- name: judge_agreement_cluster_interval
-- Sensitivity check beside judge_agreement_overall: the same estimate, with an interval that treats each answer as one
-- unit, because claims from one answer were judged in one call. For each answer, e = sum over its labelled claims in
-- strata labelled in part of (N_h / n_h) * sqrt(1 - n_h / N_h) * (y - p_h); variance = m / (m - 1) * sum e^2 / N^2 over the
-- m answers with such claims. NULL when m < 2 or when a stratum labelled in part has its labels from fewer than 2 answers.
WITH labelled AS (
    SELECT h.job_id, h.stratum, h.stratum_population AS population, (h.human_verdict = v.verdict) AS agree
    FROM hand_labels h JOIN verdicts v USING (job_id, claim_index)
), strata AS (
    SELECT stratum, MAX(population) AS population, COUNT(*) AS n, AVG(agree) AS p, COUNT(DISTINCT job_id) AS stratum_answers
    FROM labelled GROUP BY stratum
), estimate AS (
    SELECT SUM(population * p) / SUM(population) AS agreement, SUM(population) AS frame,
           SUM(n < population AND stratum_answers < 2) AS thin_strata
    FROM strata
), contributions AS (
    SELECT l.job_id, SUM(1.0 * s.population / s.n * sqrt(1 - 1.0 * s.n / s.population) * (l.agree - s.p)) AS e
    FROM labelled l JOIN strata s USING (stratum) WHERE s.n < s.population GROUP BY l.job_id
), spread AS (
    SELECT COUNT(*) AS answers, SUM(e * e) AS squares FROM contributions
)
SELECT ROUND(agreement, 3) AS agreement, answers,
       CASE WHEN answers > 1 AND thin_strata = 0 THEN ROUND(agreement - 1.96 * sqrt(1.0 * answers / (answers - 1) * squares / (frame * frame)), 3) END AS low,
       CASE WHEN answers > 1 AND thin_strata = 0 THEN ROUND(agreement + 1.96 * sqrt(1.0 * answers / (answers - 1) * squares / (frame * frame)), 3) END AS high
FROM estimate, spread;

-- name: verdicts_common_prompts
-- Verdicts on the brand-named prompts whose facts did not change between fact sheets v1.0 and v2.0 (B1 to B4, B8, B9).
-- A comparison on common prompts, not a fixed ruler: the judge prompt and the extractor changed between waves.
SELECT j.endpoint, j.search, COUNT(*) AS fact_claims,
       SUM(v.verdict = 'aligned') AS aligned, SUM(v.verdict = 'partly_aligned') AS partly_aligned,
       SUM(v.verdict = 'contradicts') AS contradicts, SUM(v.verdict = 'unverifiable') AS unverifiable
FROM verdicts v JOIN jobs j USING (job_id)
WHERE j.wave = :wave AND j.question_id IN ('B1', 'B2', 'B3', 'B4', 'B8', 'B9')
GROUP BY j.endpoint, j.search ORDER BY j.endpoint, j.search DESC;

-- name: brand_list_overlap_exact
-- brand_list_overlap on extracted names as written (lower-cased), with no alias merges and no not-a-brand filter, so
-- both waves are compared without brand_aliases.yaml, which was written after reading wave 1.
WITH sets AS (
    SELECT DISTINCT j.job_id, j.question_id, j.endpoint, j.run_index, lower(bm.name) AS name
    FROM jobs j JOIN brand_mentions bm USING (job_id)
    WHERE j.wave = :wave AND j.arm = 'instability'
), sizes AS (
    SELECT j.job_id, j.question_id, j.endpoint, j.run_index, COUNT(s.job_id) AS size FROM jobs j JOIN answers a USING (job_id)
    LEFT JOIN sets s ON s.job_id = j.job_id WHERE j.wave = :wave AND j.arm = 'instability' GROUP BY j.job_id
), pairs AS (
    SELECT l.question_id, l.endpoint, l.size + r.size AS size_sum,
           (SELECT COUNT(*) FROM sets a JOIN sets b ON b.job_id = r.job_id AND b.name = a.name WHERE a.job_id = l.job_id) AS shared
    FROM sizes l JOIN sizes r ON r.question_id = l.question_id AND r.endpoint = l.endpoint AND r.run_index > l.run_index
)
SELECT question_id, endpoint, COUNT(*) AS pairs, ROUND(AVG(CASE WHEN size_sum = 0 THEN 1.0 ELSE 1.0 * shared / (size_sum - shared) END), 3) AS mean_jaccard
FROM pairs GROUP BY question_id, endpoint ORDER BY question_id, endpoint;
