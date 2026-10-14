"""Keep all generations of the same whitespace-normalized problem together."""

import hashlib
import random
from collections import Counter


def problem_key(problem):
    return hashlib.sha256(''.join(str(problem).split()).encode('utf-8')).hexdigest()


def record_problem_provenance(model, split):
    """Mark every problem a saved model has already used."""
    keys = {
        name: {problem_key(row['problem']) for row in rows}
        for name, rows in split.items()
    }
    model.fit_problem_keys = sorted(keys.get('train', set()) | keys.get('dev', set()))
    model.seen_problem_keys = sorted(set().union(*keys.values()) if keys else set())
    return model


def require_unseen_problems(component, problems):
    """Reject a benchmark that reuses a problem this model has already used."""
    seen = getattr(component, 'seen_problem_keys', None)
    fitted = getattr(component, 'fit_problem_keys', None)
    if seen is None and fitted is None:
        raise ValueError(
            'Held-out evaluation requires model problem provenance; retrain with grouped splits.'
        )
    blocked = set(seen if seen is not None else fitted)
    overlap = {problem_key(item['problem']) for item in problems} & blocked
    if overlap:
        scope = (
            'train, development, or test'
            if seen is not None
            else 'training or development'
        )
        raise ValueError(
            f'Held-out evaluation overlaps {len(overlap)} problems already used in {scope}.'
        )


def grouped_split(examples, seed, label='error_type'):
    groups = {}
    for example in examples:
        groups.setdefault(problem_key(example['problem']), []).append(example)
    classes = {str(row[label]) for row in examples}
    if any(sum(any(str(row[label]) == cls for row in group) for group in groups.values()) < 3
           for cls in classes):
        raise ValueError('Each class needs at least three distinct problems.')
    rng = random.Random(seed)
    keys = sorted(groups)
    best = None
    for _ in range(20000):
        rng.shuffle(keys)
        split = {'train': [], 'dev': [], 'test': []}
        for key in keys:
            counts = {name: Counter(str(row[label]) for row in rows) for name, rows in split.items()}
            needs = {name: sum(counts[name][str(row[label])] == 0 for row in groups[key])
                     for name in split}
            if max(needs.values()):
                choices = [name for name in split if needs[name] == max(needs.values())]
                name = rng.choice(choices)
            else:
                name = 'train'
            split[name].extend(groups[key])
        if all({str(row[label]) for row in rows} == classes for rows in split.values()):
            score = len(split['dev']) + len(split['test'])
            if best is None or score < best[0]:
                best = score, split
            if score == 2 * len(classes):
                break
    if best is None:
        raise ValueError('No class-complete problem-disjoint split found; collect more problems.')
    return {name: sorted(rows, key=lambda row: row['example_id']) for name, rows in best[1].items()}
