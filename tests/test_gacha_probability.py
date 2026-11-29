import unittest

from apurl.gacha_probability import ROLE, WEAPON, first_gold_probabilities, mean_pity, gold_distribution, REFERENCE_PROBABILITIES


class TestGachaProbability(unittest.TestCase):
    def test_mass_and_means_follow_stepwise_rules(self):
        for rule in [ROLE, WEAPON]:
            probabilities = first_gold_probabilities(rule)
            self.assertEqual(len(probabilities), rule.hard)
            self.assertAlmostEqual(sum(probabilities), 1)
            self.assertTrue(all(p >= 0 for p in probabilities))
        self.assertAlmostEqual(mean_pity(ROLE), 58.2559176493)
        self.assertAlmostEqual(mean_pity(WEAPON), 46.6982034854)
        self.assertEqual(round(100 / mean_pity(ROLE), 3), 1.717)
        self.assertEqual(round(100 / mean_pity(WEAPON), 3), 2.141)

    def test_soft_pity_boundaries_and_hard_guarantee(self):
        for rule in [ROLE, WEAPON]:
            probabilities = first_gold_probabilities(rule)
            survival = 1.0
            for pull, mass in enumerate(probabilities, 1):
                if pull == rule.soft_start - 1:
                    self.assertAlmostEqual(mass / survival, rule.base)
                elif pull == rule.soft_start:
                    self.assertAlmostEqual(mass / survival, rule.base + .02)
                elif pull == rule.soft_start + 9:
                    self.assertAlmostEqual(mass / survival, rule.base + .20)
                elif pull == rule.soft_start + 10:
                    self.assertAlmostEqual(mass / survival, rule.base + .28)
                elif pull == rule.hard:
                    self.assertAlmostEqual(mass / survival, 1)
                survival -= mass

    def sample(self):
        role = [78, 79, 68, 39, 29, 13, 40, 51, 6]
        weapon = [12, 68, 1, 10, 26]
        return ([dict(pool='弦定观测', pity=n) for n in role] +
                [dict(pool='羁点观测', pity=n) for n in weapon] +
                [dict(pool='新手观测', pity=7)])

    def test_reference_fourteen_sample_actual_and_expected(self):
        d = gold_distribution(self.sample())
        self.assertEqual((d['samples'], d['role'], d['weapon'], d['excluded']), (14, 9, 5, 1))
        self.assertEqual(d['bins'], [3, 2, 2, 2, 0, 1, 2, 2, 0])
        expected = [1.3, 1.2, 1.1, 1, .9, .8, 2.2, 4, 1.5]
        for actual, wanted in zip(d['expected'], expected):
            self.assertAlmostEqual(actual, wanted, places=4)
        self.assertAlmostEqual(sum(d['expected']), 14)
        self.assertAlmostEqual(sum(d['probabilities']), 1)

    def test_reference_scales_with_personal_gold_count_and_not_pool_composition(self):
        role = gold_distribution([dict(pool='弦定观测', pity=75)] * 2)
        weapon = gold_distribution([dict(pool='羁点观测', pity=60)] * 2)
        self.assertEqual(role['expected'], weapon['expected'])
        self.assertAlmostEqual(sum(REFERENCE_PROBABILITIES), 1)
        for count, probability in zip(role['expected'], REFERENCE_PROBABILITIES):
            self.assertAlmostEqual(count, 2 * probability)

    def test_empty_beginner_only_and_unknown_have_zero_reference(self):
        for fives in [[], [dict(pool='新手观测', pity=7)], [dict(pool='未知', pity=99)]]:
            d = gold_distribution(fives)
            self.assertEqual(d['samples'], 0)
            self.assertEqual(sum(d['expected']), 0)
            self.assertEqual(sum(d['bins']), 0)

    def test_pool_rule_depends_on_category_and_outlier_rebins_both_series(self):
        fives = [dict(pool='角色常驻', pity=125), dict(pool='灵子常驻', pity=2)]
        d = gold_distribution(fives)
        self.assertEqual((d['role'], d['weapon']), (1, 1))
        self.assertEqual(d['step'], 20)
        self.assertEqual(sum(d['bins']), 2)
        self.assertAlmostEqual(sum(d['expected']), 2)


if __name__ == '__main__':
    unittest.main()
