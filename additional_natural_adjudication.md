# Additional natural trace adjudication

These cases require an independent second review before any training use.

## `test/number_theory/1055.json`

- Current provisional label: `invalid`
- First-error location: `n7`
- Error type: `semantic_interpretation_error`
- Recovery: `REPLAN`
- Review question: Does “more than 200” refer to the post-discovery total (as the wording suggests) or the pre-discovery total used in step 6?
- Current interpretation: The trace applies the inequality to the wrong total and never computes the minimum.
- Second reviewer: ____________________
- Second label: ____________________
- Consensus/disagreement: ____________________

## `test/geometry/183.json`

- Current provisional label: `invalid`
- First-error location: `n5`
- Error type: `incomplete_solution`
- Recovery: `REPLAN`
- Diagram inference: the `105°` mark at F is supplementary to the `75°` interior angle; the east-facing exterior angle at D is `α = 145°`.
- Review question: Does the diagram intend those exterior-angle conventions, and is the terminal omission the first actionable error?
- Second reviewer: ____________________
- Second label: ____________________
- Consensus/disagreement: ____________________

Do not promote these labels to gold or rerun training until both cases are adjudicated.
