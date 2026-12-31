import unittest

from analyze import RESULT, diagnostic_p_values


class AnalysisTests(unittest.TestCase):
    def test_balanced_frequency_and_runs(self):
        frequency, runs = diagnostic_p_values(1024, 512, 512)
        self.assertEqual(frequency, 1.0)
        self.assertEqual(runs, 1.0)

    def test_biased_sample_disables_runs_test(self):
        frequency, runs = diagnostic_p_values(1024, 1024, 1)
        self.assertLess(frequency, 0.01)
        self.assertIsNone(runs)

    def test_alternating_bits_fail_runs_test(self):
        frequency, runs = diagnostic_p_values(1024, 512, 1024)
        self.assertEqual(frequency, 1.0)
        self.assertIsNotNone(runs)
        self.assertLess(runs, 0.01)

    def test_impossible_counts_are_rejected(self):
        for counts in ((0, 0, 0), (10, 11, 1), (10, 0, 2), (10, 5, 1)):
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                diagnostic_p_values(*counts)

    def test_device_result_requires_complete_peripheral_status(self):
        prefix = (
            "ENTROPY TEST RESULT bytes=1048576 ones=4194304 runs=4194304 "
            "windows=32 max_window_us=200000 adc_raw=123 wifi="
        )
        match = RESULT.fullmatch(prefix + "started_stopped")
        self.assertIsNotNone(match)
        self.assertEqual(match.groups(), ("1048576", "4194304", "4194304", "32", "200000", "123"))
        self.assertIsNone(RESULT.fullmatch(prefix + "started"))


if __name__ == "__main__":
    unittest.main()
