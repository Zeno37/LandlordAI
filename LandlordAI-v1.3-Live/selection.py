"""Candidate construction and scoring for run.update. No engine import or file access."""


def named_candidates(parent, population, ranking, mean, increment, refit):
    """Keep the parent once, the best different population vector, and unique proposals.

    run.population places the parent at index 0 and the search center at index 1.
    Proposal order breaks ties. Distinct floating point values stay distinct.
    """
    result = [("parent", parent)]
    seen = {tuple(parent)}

    def add(label, weights):
        key = tuple(weights)
        if key in seen:
            return False
        seen.add(key)
        result.append((label, weights))
        return True

    for i in ranking:
        if i != 0 and add("center" if i == 1 else "mutant", population[i]):
            break
    add("mean", mean)
    add("increment", increment)
    add("refit", refit)
    # Blend the original proposals even when refit or mean was deduplicated.
    add("blend", [(a+b)*.5 for a,b in zip(refit, mean, strict=True)])
    return result


def evaluate_candidates(named, threads, validation, select_seed, gate_seed, *,
                        batch, compare, promote):
    """Return (chosen weights, history fields, number of selection and gate episodes)."""
    parent = named[0][1]
    if len(named) == 1:
        # Nothing to compare. Avoid recording a simulated zero difference.
        return parent, dict(method="parent", accepted=False, screen_count=0,
                            gate_runs=0, baseline=None, candidate=None,
                            paired=None, stress_delta=None, stress_pair=None), 0

    # The parent cannot win the proposal screen and a single challenger
    # has no rival. Only the final paired trials need the parent's outcomes.
    challengers=named[1:]
    screen=[]
    index=0
    if len(challengers)>1:
        screen, _ = batch([w for _,w in challengers], threads, select_seed, validation, 2)
        index = max(range(len(screen)), key=lambda i: screen[i]["value"])
    method, contender = challengers[index]
    size = min(500_000, 4*validation)
    pair, _ = batch([parent, contender], threads, gate_seed, size, 0)
    hard, _ = batch([parent, contender], threads, gate_seed+500_000, size//2, 1)
    comp, robust = compare(*pair), compare(*hard)
    fields = dict(method=method, accepted=promote(comp, robust), screen_count=len(screen),
                  gate_runs=size, baseline=pair[0]["rate"], candidate=pair[1]["rate"],
                  paired=comp, stress_delta=robust["delta"], stress_pair=robust)
    episodes = len(screen)*validation + len(pair)*size + len(hard)*(size//2)
    return contender, fields, episodes
