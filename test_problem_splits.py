import unittest
from problem_splits import grouped_split, problem_key, record_problem_provenance, require_unseen_problems


class ProblemSplitTests(unittest.TestCase):
    def test_duplicate_generations_stay_together(self):
        rows = [{'example_id': f'{cls}-{i}-{j}', 'problem': f'{cls} {i}', 'error_type': cls}
                for cls in ('valid', 'invalid') for i in range(4) for j in range(2)]
        split = grouped_split(rows, 42)
        keys = {name: {problem_key(row['problem']) for row in items} for name, items in split.items()}
        self.assertFalse(keys['train'] & keys['test'])
        self.assertFalse(keys['train'] & keys['dev'])
        self.assertFalse(keys['dev'] & keys['test'])
        self.assertEqual(sum(map(len, split.values())), len(rows))
        self.assertEqual(split, grouped_split(rows, 42))

    def test_seen_test_problem_cannot_be_called_held_out(self):
        rows = [{'example_id': f'{cls}-{i}', 'problem': f'{cls} {i}', 'error_type': cls}
                for cls in ('valid', 'invalid') for i in range(4)]
        split = grouped_split(rows, 42)
        model = record_problem_provenance(type('Model', (), {})(), split)
        test_problem = split['test'][0]['problem']

        self.assertIn(problem_key(test_problem), model.seen_problem_keys)
        self.assertNotIn(problem_key(test_problem), model.fit_problem_keys)
        with self.assertRaisesRegex(ValueError, 'train, development, or test'):
            require_unseen_problems(model, [{'problem': test_problem}])

    def test_insufficient_distinct_problems_fail(self):
        rows = [{'example_id': str(i), 'problem': 'same', 'error_type': 'valid'} for i in range(3)]
        with self.assertRaises(ValueError):
            grouped_split(rows, 42)
