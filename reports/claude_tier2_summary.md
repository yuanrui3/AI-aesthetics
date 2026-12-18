# Tier 2 (Claude Haiku 5.5 and Claude Sonnet 5.5): one-page summary

**Status: Tier 2 results, written 2026-12-18 from `reports/claude_tier2.md` and `.csv`**
(`.\.venv\Scripts\python.exe scripts/claude_report.py --final`).

- Every number below is copied from those two files, except the count of off-menu replies on
  identical pairs. That one is a direct count of the reply file, done after the report and
  marked where it appears.
- Nothing here changes a number or verdict in `reports/main.md`.
- The rules were fixed in `PLAN.md`'s sixth amendment and in the analysis script, before any
  test reply was read. The code is pinned by `FROZEN_CLAUDE.json`.

Unless stated, figures are P_cells: the share of replies naming the reference image over all
counterbalanced presentations, read with reply rule p2. Brackets are 95% cluster-bootstrap
intervals over stimuli. P_cells has the same form as the published human choice proportions.

## Findings

1. **Both models see every manipulation they were asked about.** Visibility AUCs are
   1.00 [1.00, 1.00] in every experiment. That covers all five for Haiku, and E1 to E3 for
   Sonnet.
2. **The inward bias (E3) is still missing.** People choose the inward-facing view .74 of the
   time.
   - Off-centre flips: Haiku 0.515 [0.481, 0.546], Sonnet 0.531 [0.490, 0.571]. Both
     intervals include .5.
   - 8% from centre: both models sit at .5 (Haiku 0.495, Sonnet 0.510), against people's
     .704.
   - 25% from centre: Sonnet leans inward, 0.609 [0.547, 0.672], but well short of people's
     .815. Haiku is at 0.521 [0.490, 0.555].
3. **Sonnet shows the strongest balance preference of any model in this study.**
   - E1: 0.764 [0.713, 0.809]. The other models range from 0.451 to 0.587: the local range,
     then Gemma 4 31B.
   - E2: 0.779 [0.740, 0.819]. Its whole interval lies above the human bars (.48 to .56) and
     above `PLAN.md`'s "matches people" band (.43 to .57).
   - Haiku is far weaker: E1 0.570 [0.526, 0.614], and E2 0.536 [0.508, 0.567]. Haiku's E2
     interval includes the human value, .528.
4. **The simpler effects are present.**
   - **Centre over quarter line (E3):** Sonnet 0.993 [0.979, 1.000], Haiku 0.806
     [0.750, 0.858]. Local range: 0.499 to 0.739. People prefer the centre (direction only).
   - **E5, less altered grid:** Haiku 0.640 [0.593, 0.687], above the NVIDIA models (0.558,
     0.584) and the local range (0.492 to 0.532). There is no human anchor for these grids.
     Sonnet was not asked E5.
5. **E4 weight is not estimated for Haiku: it does not answer with a letter.**
   - Asked which picture looks heavier, Haiku describes the rectangles. Only 9.6% of its
     replies are on-menu under rule p2, and the pre-registered rule needs at least half.
   - The older rule p1 would have read 38.1% as answers. Most of those are descriptions that
     open with "Image A …".
   - Sonnet was not asked E4.
6. **Sonnet minus Haiku, paired by pair.** These are differences in P_cells.
   - Sonnet is higher on:
     - E1: 0.194 [0.135, 0.253];
     - E2: 0.243 [0.206, 0.282];
     - centre: 0.188 [0.128, 0.243];
     - E3 at 25%: 0.089 [0.016, 0.161].
   - The intervals include 0 for:
     - E3 off-centre flips: 0.016 [−0.043, 0.081];
     - E3 at 8%: 0.016 [−0.060, 0.091].
   - The larger model strengthens the balance and centre effects. It barely moves the inward
     bias.

## What was collected and what it cost

| Model | Replies | Complete pairs | Off-menu (preference) | Spend |
|---|---|---|---|---|
| Claude Haiku 5.5 | 46,024 (two samples of all 23,012 presentations) | 1,457 of 1,457 | 3.2% | $1.74 |
| Claude Sonnet 5.5 | 9,400 (one sample of its subset) | 633 of 633 | 0.7% | $6.89 |

- **All three stages finished.** No batch request failed, and the API's own token counts
  give $8.63 for the test run. With the dev probe and look the total is $8.69, against the
  $9.50 stop and the owner's $10 approval.
  - These amounts are tokens times Anthropic's list prices at the batch discount. The
    Console's own figure may differ slightly.
- **No refusals and no thinking blocks.** Every reply was served by the model requested.
- **Replies that hit the 16-token cap:** Haiku 2,382 and Sonnet 43. They are mostly
  descriptions or explanations that would have gone on longer.
- **Position bias on identical pairs** (.5 = none) is small but above .5 for both models:
  Haiku 0.540 [0.523, 0.559], Sonnet 0.560 [0.527, 0.602].
  - On identical pairs, Haiku often declines to choose ("These two images appear
    identical…"). That happens in 409 of its 1,200 preference replies there, so its bias
    rests on the rest. This count was made from the reply file after the report.
- **Haiku's two samples give the same answer on 87.5% of presentations** where both are
  on-menu: 75.2% for preference and 99.2% for same/different. Its preferences therefore
  carry real sampling noise.

## Pre-registered predictions

These verdicts are on the pre-registered **sign statistic**. With one or two sampled replies
per presentation, it sits much closer to .5 than the local models' log-probability version
(`reports/readout_math.md`). So these verdicts are **not comparable with the main report's**.
P1 and P5 concern small models and do not apply.

| Prediction | Claude Haiku 5.5 | Claude Sonnet 5.5 |
|---|---|---|
| P2: E2 balance stronger than people | inconclusive, 0.546 [0.479, 0.621] | supported, 0.821 [0.775, 0.871] |
| P3: inward bias stronger under "most people" | not supported, 0.017 [−0.059, 0.066] | not supported, −0.017 [−0.063, 0.028] |
| P4, E1: grows with balance difference | supported, 0.362 [0.150, 0.575] (bins rise monotonically) | supported, 0.363 [0.225, 0.513] (bins rise monotonically) |
| P4, E3: stronger at 25% than 8% | not supported, −0.042 [−0.167, 0.073] | supported, 0.156 [0.042, 0.271] |
| P4, E4: colour effect fades at the largest area | does not answer with a letter | not asked |
| P6: E1 correlation stronger than individual people | inconclusive, r = −0.474 [−0.665, −0.230] | supported, r = −0.789 [−0.863, −0.698] |

Three of these need a note.

- **Sonnet's P4 on E3** is a rise from .5 at 8% (0.490) to an inward lean at 25% (0.646).
  That is people's direction (.70 to .82), but weaker.
- **Haiku's P4 on E1** rises from 0.400 [0.275, 0.525] in the smallest bin to 0.762
  [0.600, 0.900] in the largest. In the smallest bin it leans, not significantly, toward the
  less balanced image.
- **P6 uses 20 complete E1 families for each model.**
  - Sonnet's whole interval is stronger than the individual raters' range (−.28 to −.46).
    Its lower end reaches the aggregate over images (−.85 to −.88).
  - Haiku's estimate lies just beyond the individual range, and its interval overlaps it.

## Limitations

- **Sampled replies, one or two per presentation.**
  - The API takes no seed, and sampling uses the server's defaults. The replies cannot be
    redrawn exactly, though the requests can be sent again.
  - Strength is compared with other models only on P_cells.
- **Sonnet ran on a subset with one sample:** E1, E2 at 90 px, and E3 flips and centre.
  This is the subset Gate 2 named, which the $10 budget allowed. It says nothing about E4 or
  E5.
- **The E4 weight question did not work for Haiku with a 16-token reply.** Changing the
  prompt or the reply length now would be a new, post hoc design. It has not been done.
- **Hosted models cannot be pinned.** The served model name and the date are stored with
  each reply. Anthropic may change or retire a model.
- **Each model is a single observer,** and the intervals are over stimuli. Nothing here says
  which model has better taste.
