"""逐抽理论模型与用户指定的统一图表参考比例分开定义。"""
from collections import Counter
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Rule:
    base: float
    soft_start: int
    hard: int


ROLE = Rule(.008, 71, 90)
WEAPON = Rule(.012, 61, 80)
RULES = {'弦定观测': ROLE, '角色常驻': ROLE, '羁点观测': WEAPON, '灵子常驻': WEAPON}

# 九个十抽档的统一参考比例：1.3/14、1.2/14……，与样本的卡池组成无关。
REFERENCE_WEIGHTS = (13, 12, 11, 10, 9, 8, 22, 40, 15)
REFERENCE_PROBABILITIES = tuple(value / sum(REFERENCE_WEIGHTS) for value in REFERENCE_WEIGHTS)


def first_gold_probabilities(rule):
    survival = 1.0
    probabilities = []
    for pull in range(1, rule.hard + 1):
        if pull == rule.hard:
            chance = 1.0
        elif pull < rule.soft_start:
            chance = rule.base
        elif pull < rule.soft_start + 10:
            chance = rule.base + .02 * (pull - rule.soft_start + 1)
        else:
            chance = rule.base + .20 + .08 * (pull - rule.soft_start - 9)
        probabilities.append(survival * chance)
        survival *= 1 - chance
    return probabilities


def mean_pity(rule):
    return sum(pull * probability for pull, probability in enumerate(first_gold_probabilities(rule), 1))


def gold_distribution(fives):
    eligible = [f for f in fives if f.get('pool') in RULES and f.get('pity') is not None]
    values = [f['pity'] for f in eligible]
    step = max(10, math.ceil(max(values, default=0) / 90) * 10)
    counts = Counter(RULES[f['pool']] for f in eligible)
    probabilities = [0.0] * 9
    for i, probability in enumerate(REFERENCE_PROBABILITIES):
        probabilities[i * 10 // step] += probability
    expected = [len(eligible) * probability for probability in probabilities]
    return dict(values=values, step=step,
                bins=[sum(i * step < v <= (i + 1) * step for v in values) for i in range(9)],
                expected=expected, probabilities=probabilities, samples=len(eligible), role=counts[ROLE], weapon=counts[WEAPON],
                excluded=len(fives) - len(eligible))
