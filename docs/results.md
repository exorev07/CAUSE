# Results

What the experiments showed, including what didn't work. Everything is simulated: runs of 4000 ticks,
mostly on 20 seeds, with every strategy facing the same worlds.

## Summary

| Question | Answer |
|---|---|
| Does coordination help? | Yes. Bids that carry no information take 57% longer per task in the normal world. In an overloaded one they finish 70% of tasks instead of 98% |
| Does a better bid formula help? | Only a little. When tasks are equally valuable, no formula beats "nearest drone wins". When some are urgent, a one-line urgency rule gets nearly all there is |
| Does it matter when a drone may drop a task? | Yes, more than the bid. Dropping routine work for urgent alerts cuts anomaly response by a further 26 to 33% across most conditions tried |
| Which rule is best? | Preempt for urgent work and re-auction the rest after every completed task. It beat never letting go in all 37 benchmark worlds. With spare drones it only ties re-auctioning alone |
| When does that stop working? | When dropping a task costs a drone about a quarter of a task's usual latency. A rule that counts the cost first avoids the collapse, and ends up level with never letting go |
| Can you tell in advance which half matters? | Yes. If tasks wait longer for a drone than they take to serve, preemption wins; otherwise re-auctioning does. It predicts which one wins, not by how much |
| Does a learned policy do better? | No. PPO matched the best hand-written rule and didn't beat it |
| Does an optimal assignment do better? | No. The simple greedy auction is already as good |
| Can the fleet spot its own faulty drones? | Partly. Cross-checking 10% of inspections found every faulty drone and cut false all-clears by 80%, but cost 13% in routine latency and met 3 of the 5 targets set beforehand |
| Can drones avoid each other? | Yes. Reserving a cell and its neighbours cuts close passes by 98% at no measurable cost. Separate flight layers cut 72% but add a fifth or more to latency |
| Does it survive limited radio range? | Yes, mostly. At the shortest range tested, the combined rule only ties preemption alone |

## How to read these

- Hypotheses for the main campaigns were written down before the runs, and failures are reported as
  failures. They are in the campaign configs and the decision records.
- Three simulator defects had inflated early results: stranded drones, charging churn, and drones
  stuck out of radio range. They were found and fixed, and the affected campaigns were run again.
- About 13% of assets are never inspected unless a manager flags them, because their criticality is
  below the threshold that creates a task (Finding 27).
- Raw runs aren't in the repository. [Running experiments](experiments.md) lists the config behind
  each result.

## Index of findings

Code comments, configs and decision records cite findings by number. A finding marked † was replaced
or corrected by a later one.

| # | Finding |
|---|---|
| 1 | Coordination is worth about 55% of latency |
| 2 | The hand-tuned `fixed` bid doesn't beat `nearest`; its battery term does nothing |
| 3 | The `low_battery` scenario never stresses the battery, so it isn't valid |
| 4 | The no-coordination baseline has the most even workload |
| 5 | The safety floor had a recall loop that appeared only when energy was scarce |
| 6 | `energy_scarce` replaces `low_battery` as a valid scenario |
| 7 | No hand-crafted value term beats `nearest` when tasks are equally valuable |
| 8 | With anomalies, `fixed` answers them faster than `nearest`, but not for free |
| 9 | Value-aware bidding speeds up anomaly response at a cost to routine work |
| 10† | Moving idle drones early helps or hurts depending on energy |
| 11† | Simple rules for when to move them fail |
| 12 | Stranded drones, not energy, were limiting `energy_scarce` (a defect, fixed) |
| 13 | In no world tried does idle behaviour change risk by more than about 4% |
| 14 | A one-line urgency bid removes the routine cost of `fixed` |
| 15 | The remaining headroom is in commitment, not scoring |
| 16 | Preemption is a good rule nearly everywhere; a reserve helps only when energy is scarce |
| 17 | The reserve's gain survives every charging threshold tried |
| 18 | Commitment beats scoring on a full campaign |
| 19 | The reserve's gain came mostly from charging churn (a defect, fixed) |
| 20 | With churn fixed, only a small reserve effect remains |
| 21 | Preemption's gain holds across every factor tried |
| 22 | Trust can reduce false all-clears, but not overall exposure to defects |
| 23 | Yes/no defect reports are too sparse to identify faulty drones |
| 24 | Measured sensor readings make trust work, but it misses the cost target |
| 25 | Trust helps by sending faulty drones for service, not by changing bids |
| 26 | Coordination roughly halves recovery time after a shock; a better bid doesn't help |
| 27 | About 13% of assets are never inspected without a manager flag |
| 28 | Radio range matters across the whole plausible span, and so does relaying |
| 29 | Idle drones out of contact got stranded; a lost-link return fixes it |
| 30 | Coordination and preemption survive limited range, and preemption's gain grows when it is severe |
| 31 | Close passes happen often enough to study, and they happen at assets |
| 32 | Reservations remove every same-cell conflict but only a fifth of close passes |
| 33 | PPO matches the hand-written `energy_switch` rule |
| 34 | Optimal assignment adds nothing over the greedy auction |
| 35 | Preemption's gain grows with the share of anomalies it applies to, at a flat cost |
| 36 | Targeting cross-checks at suspect drones doesn't close the gap in Finding 25 |
| 37 | Flight layers could remove about 85% of the remaining close passes, for about a third more energy |
| 38 | Layers cost a fifth more latency; reserving neighbouring cells does better for free |
| 39 | Queueing several tasks per drone can help only when drones are spare |
| 40 | It cuts latency by 16 to 24% there, and does nothing when the fleet is overloaded |
| 41 | Out-of-date no-fly zones almost never matter, as drones are soon back in contact |
| 42 | Checks before Finding 43: re-auction and opportunism run, and churn |
| 43 | Commitment beats scoring, but the best rule depends on load |
| 44 | Preemption plus re-auctioning is best or tied in every regime, confirmed on fresh seeds |
| 45 | That holds at every robustness point and under noisy bids |
| 46 | It also holds under limited range, down to the shortest range, where it ties preemption |
| 47 | Once a drop costs about a quarter of a task's latency, never letting go wins |
| 48 | Protecting urgent work from re-auction ends the churn but doesn't move that point |
| 49 | Waiting time over service time predicts which rule wins |
| 50 | The combined rule beats never letting go in all 37 benchmark worlds |
| 51 | Counting the cost of each drop removes the collapse in Finding 47 |
