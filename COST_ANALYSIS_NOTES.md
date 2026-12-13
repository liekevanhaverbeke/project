# Step 5: Cost and break-even analysis (Strategy A vs. Strategy B)

Script: `run_cost_analysis.py` (place it in the project root next to `run_sra.py`).
Run: `python3 run_cost_analysis.py`. It takes 5 to 35 seconds, depending on the computer. Part 2 needs `sra_summary.csv` from `run_sra.py`.
Packages: `python3 -m pip install pandas openpyxl matplotlib numpy networkx pillow ipython`. PyMuPDF (`fitz`) is optional for this script: if it is missing, the script uses a placeholder, because ProPy only needs it to show PDFs. To install it anyway on a Python version without a ready-made package (e.g. 3.14), use `python3 -m pip install --only-binary :all: pymupdf`.
Output: folder `cost_results/` with `cost_analysis_results.xlsx`, `cost_instances.csv` and three figures.
Robustness run: `python run_cost_analysis.py --fixed-cost deployed`, which writes to `cost_results_deployed/` (see 1.3).

**Setup unchanged:** MSLIB3, only 30-activity projects, `list_instances(step=100)` (119 projects), GRPW rule, parser seed 0, SRA seed 42. No existing file is modified; the script only imports the existing modules.
Check: rerunning `run_sra.py` gives exactly the numbers in `sra_analysis_results.xlsx`: 66 both-feasible projects, mean makespan 113.7 vs. 110.5, and P95 122.4 vs. 119.1.

---

## 1. Cost model

### 1.1 Cost Module of MSLIB (source: MSRCPSP_DataFormat.pdf)

* Line 1: *fixed minimum starting cost* F0 = 100 and *variable minimum starting cost* V0 = 1.
* Block 1: *fixed skill cost* f(s, l), if a resource masters skill s at level l (e.g. 8, 16, 24, 32, 40).
* Block 2: *variable skill cost* v(s, l) (e.g. 0.04 … 0.20).

A worker w who masters the skill set S_w therefore costs:

* fixed (starting cost): F_w = F0 + Σ_{s ∈ S_w} f(s, l_ws)
* variable, per day worked: V_w = V0 + Σ_{s ∈ S_w} v(s, l_ws)

So every extra skill makes a worker more expensive. This is a skill-based pay premium that comes straight from the data.

### 1.2 How the two strategies are costed

| Component | Strategy A (single-skilled) | Strategy B (multi-skilled) |
|---|---|---|
| Own workforce | S_w = {primary skill}. Every own worker pays F_w (on the payroll for the project) plus V_w × days worked. | S_w = {primary} plus the secondary skills that B actually uses. The higher F_w and V_w of these workers is the **skill-pay premium**. |
| External contractors | Only if A is infeasible with own staff. A hires the minimum number of contractors (exact missing skill and level). They are only used when no own worker is free, and cost **premium × (F + V × days)**, with premium 1.5x, 1.75x or 2.0x. | None: B is feasible on all 119 projects. |
| Indirect cost | θ × daily direct labour cost × makespan | same |
| One-off training | none | **T** per cross-trained (worker, secondary skill) pair, solved as the break-even value |

* **Break-even training cost** T* = (Cost A − Cost B without training) / number of cross-trained pairs. Cross-training is cheaper as long as training one worker in one extra skill costs less than T*.
* Units are MSLIB currency units. For scale, 100 = F0, the minimum starting cost of one worker. An own worker costs about 135 on average (median) over the whole project.
* **Overhead θ** (assumption, not in MSLIB): indirect cost per project day as a share of the daily direct labour cost of the project. θ = 0, 0.25, **0.5** (base: 50% overhead on direct labour) and 1.0.
* Contractors are paid per project in which they are used (starting cost plus days worked), not for the full project. This is the cheapest form of external hiring, so the advantage of B is a **conservative** estimate.
* Contractors also add capacity, so A with contractors can sometimes finish **earlier** than B (mainly in small teams).

### 1.3 Robustness: fixed cost only for deployed workers

The base case assumes the own workforce is on the payroll, so idle own workers still cost F_w. With `--fixed-cost deployed`, only workers who are assigned to at least one activity pay F_w, as in a cost-minimising MSRCPSP. Because our SGS spreads the work over more workers under B (about 4 more on average), B then loses part of its advantage:

* break-even for the A-infeasible group drops from 119 to 88;
* for the both-feasible group it becomes negative (−32).

The contractor argument holds under both assumptions. The pure time argument (both feasible) depends on how idle own staff are costed.

## 2. Part 1: feasibility and cost (all 119 projects, premium 1.5x, θ = 0.5)

| Group | n | Share | Contractors A (avg) | Makespan A / B | Cost A | Cost B excl. training | Saving B | Break-even T* median (P25–P75) |
|---|---|---|---|---|---|---|---|---|
| A infeasible with own staff | 53 | 44.5% | 3.4 (89 days) | 109.5 / 108.9 | 8,197 | 7,484 | 713 (8.7%) | **119** (79–157) |
| Both feasible, B uses secondary skills | 26 | 21.8% | 0 | 75.3 / 68.4 | 16,010 | 15,556 | 454 (2.8%) | **32** (−9–81) |
| Both feasible, B = A | 40 | 33.6% | 0 | 109.7 / 109.7 | 20,583 | 20,583 | 0 | n/a |
| **All** | 119 | 100% | 1.5 | 102.1 / 100.3 | 14,067 | 13,651 | 416 (3.0%) | **99** |

In the A-infeasible group, contractors cost A 732 on average. The skill-pay premium of B is only 128.

**Sensitivity of the median T*:**

| Group | θ | Premium 1.5x | Premium 1.75x | Premium 2.0x |
|---|---|---|---|---|
| A infeasible | 0 | 107 | 133 | 159 |
| A infeasible | 0.5 | 119 | 151 | 184 |
| A infeasible | 1.0 | 117 | 136 | 172 |
| Both feasible, B uses secondary skills | 0 / 0.25 / 0.5 / 1.0 | −15 / 9 / 32 / 77 | same | same |

**By workforce size (premium 1.5x, θ = 0.5):**

| Workers | n | A infeasible | Contractors | Makespan A − B | Median T* |
|---|---|---|---|---|---|
| ≤ 20 | 22 | 100% | 4.1 | −5.5 days | 126 |
| 21–50 | 38 | 55% | 1.8 | +4.3 days | 72 |
| 51–100 | 33 | 30% | 0.7 | +4.8 days | 101 |
| > 100 | 26 | 0% | 0 | +0.4 days | −6 |

**Share of projects (where A and B differ) in which B is cheaper** (premium 1.5x, θ = 0.5): 87% at T = 0, 71% at T = 50, 49% at T = 100, 8% at T = 200. See `fig_share_b_cheaper.png` and the sheet `Part1_ShareBCheaper`.

## 3. Part 2: cost value of the SRA results (both-feasible projects where B uses secondary skills, n = 26)

| θ | Overhead saving: plan | expected (mean of 1,000 runs) | at P95 | Median T*: plan / expected / P95 |
|---|---|---|---|---|
| 0.25 | 278 | 331 | 340 | 9 / 19 / 13 |
| 0.5 | 555 | 662 | 680 | 32 / 52 / 41 |
| 1.0 | 1,110 | 1,323 | 1,360 | 77 / 120 / 99 |

Under uncertainty, B's time advantage is worth about 19% more than in the deterministic plan, and about 23% more at P95. A deterministic cost analysis therefore **underestimates** the value of multi-skilling. At θ = 0.5, the median break-even rises from 32 to 52.

## 4. Key findings (draft for Results / Managerial insights)

1. **Feasibility is the main cost driver.**
   * In 44.5% of the projects, a single-skilled workforce cannot staff at least one activity. A then needs on average 3.4 contractors (89 contractor-days).
   * B solves all of these projects with its own people, using on average 6.5 cross-trained (worker, skill) pairs.
   * At a 1.5x premium, cross-training pays off if training one worker in one extra skill costs less than about 120 currency units. That is almost the full project cost of one worker (about 135). At a 2.0x premium the threshold rises to about 160–185.
2. **When both strategies are feasible, the benefit comes from time, not labour.**
   * Labour cost is slightly higher for B (−101 on average), because multi-skilled workers earn a skill premium.
   * The gain is the shorter makespan: 6.9 days less in the 26 projects where B uses secondary skills.
   * The break-even therefore depends on the indirect cost per project day. It is about zero without overhead and about 77 with 100% overhead.
3. **Workforce size defines where cross-training pays off.**
   * Small teams (≤ 20 workers) always need contractors under A, so avoiding them gives the highest break-even (126), even though contractors make A faster there.
   * Large teams (> 100 workers) hardly need flexibility: the break-even is about zero or negative.
4. **A small, targeted training investment is enough.** B needs only a few cross-trained pairs per project (median 5). Training these few people is cheap compared with the contractor premium.
5. **Uncertainty increases the value of multi-skilling.** Valuing B's time advantage with the SRA makespans instead of the baseline plan raises the overhead saving by about 19% (mean) to 23% (P95).

**Limitations:**
* Overhead θ and training cost T are assumptions (covered by sensitivity and break-even).
* How idle own staff are costed matters for the both-feasible case (see 1.3).
* Training is treated as a one-project investment. In reality it is spread over several projects, which makes B more attractive.
* Contractor availability, learning effects and lower productivity on secondary skills are not modelled.
