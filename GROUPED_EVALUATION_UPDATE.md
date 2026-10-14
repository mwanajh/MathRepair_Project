# Problem-disjoint evaluation correction

Natural verifier and recovery router now split by whitespace-normalized problem,
keeping multiple generations together. Threshold selection uses development
problems only. New model artifacts record the training and development problems used to fit
them, and every problem that appeared in train, development, or test. A later
benchmark is refused when it reuses any of those problems. Older artifacts that
record only the fit problems are still refused on that smaller set.

Old reports are preserved as historical artifacts, not held-out evidence.
The original frozen40 comparison is a development comparison: some problems
were used to fit the verifier. It must not be called unseen-problem evaluation.

Five grouped-split TF-IDF verifier means:

| Metric | Value |
|---|---:|
| Repair-trigger precision | 0.903 |
| Repair-trigger recall | 0.675 |
| False-positive repair rate | 0.600 |
| First-error location accuracy | 0.200 |
| First-error location F1 | 0.198 |
| Error-type macro-F1 | 0.037 |

These estimates are unstable: the dataset still has only four valid traces,
and repeated splits reuse observations. Splitting changes the evaluated cases,
so metric changes are not an isolated estimate of leakage's effect.

The grouped router's action agreement is 0.280 and macro-F1 is 0.152.
Action agreement is not mathematical recovery success.

Remaining work requires additional independently reviewed natural traces,
especially valid traces, new problems for held-out system evaluation, a useful
acceptance signal for open-ended reasoning, actual tool execution, and complete
cost accounting. No new LLM benchmark or annotation was invented for this update.

New artifacts: natural_verifier_grouped_report.json,
natural_verifier_tfidf_grouped.joblib,
natural_verifier_tfidf_svd_grouped.joblib,
recovery_routing_grouped_report.json, recovery_router_tfidf_grouped.joblib.

Validation: 19 relevant unittest tests passed. Nothing was pushed to GitHub.
