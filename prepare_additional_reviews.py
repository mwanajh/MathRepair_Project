"""Prepare unseen-problem review candidates without inventing validity labels."""
import json
from pathlib import Path
from problem_splits import problem_key


def main():
    root = Path(__file__).resolve().parent
    queue = json.loads((root / 'natural_error_annotation_queue.json').read_text(encoding='utf-8'))
    known = {problem_key(row['problem']) for row in queue}
    traces = [json.loads(line) for line in (root / 'frozen40_closed_baseline_traces.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
    output = []
    for row in traces:
        if row.get('status') != 'completed' or problem_key(row['problem']) in known:
            continue
        output.append({
            'benchmark_id': row['benchmark_id'],
            'problem': row['problem'],
            'steps': row.get('initial_steps', []),
            'source': 'frozen40_closed_baseline_traces.jsonl',
            'label_status': 'unreviewed',
            'trace_validity': None,
            'error_location': None,
            'error_type': None,
            'recovery_action': None,
            'annotation_note': '',
            'reviewer': None,
        })
    target = root / 'additional_natural_review_queue.json'
    target.write_text(json.dumps(output, indent=2, ensure_ascii=True) + '\n', encoding='utf-8')
    print(f'{len(output)} unreviewed traces: {target.name}')


if __name__ == '__main__':
    main()
