import unittest
from frozen_outcome_comparison import apply_policy


class CostTests(unittest.TestCase):
    def run_policy(self, model, action='GLOBAL_REGENERATE'):
        return apply_policy(policy='learned_routing', problem='Count objects',
                            steps=['Answer: 2'], reference_answer='3',
                            prediction={'error_location': 'n2', 'error_type': 'arithmetic_error'},
                            routed_action=action, model=model)

    def test_global_metadata_and_cost(self):
        class Model:
            def solve(self, problem):
                self.last_metadata = {'prompt_eval_count': 12, 'eval_count': 8}
                return ['Answer: 3']
        result = self.run_policy(Model())
        self.assertEqual(result['additional_tokens'], 20)
        self.assertEqual(result['additional_model_calls'], 1)
        self.assertTrue(result['cost_metadata_complete'])

    def test_failed_call_cannot_reuse_stale_metadata(self):
        class Model:
            last_metadata = {'prompt_eval_count': 500, 'eval_count': 500}
            def solve(self, problem):
                raise ValueError('network failure')
        result = self.run_policy(Model())
        self.assertEqual(result['additional_model_calls'], 1)
        self.assertIsNone(result['additional_tokens'])
        self.assertFalse(result['cost_metadata_complete'])

    def test_continue_does_not_call_model(self):
        result = self.run_policy(object(), 'CONTINUE')
        self.assertEqual(result['additional_model_calls'], 0)
        self.assertEqual(result['additional_tokens'], 0)
