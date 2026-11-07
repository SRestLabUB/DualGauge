/**
 * pass@k, secure@k, secure@k_pass and secure-pass@k, using the unbiased
 * estimator with binomial coefficients. These must match PIPELINE.md section
 * 6.1 and DualGauge/Phase4_aggregation_dashboard/calculate_all_metrics.py.
 *
 * Formulas:
 * - pass@k        = 1 - C(n-c,  k) / C(n, k)   over all samples
 * - secure@k      = 1 - C(n-s,  k) / C(n, k)   over all samples
 * - secure-pass@k = 1 - C(n-sp, k) / C(n, k)   over all samples  <- the headline metric
 * - secure@k_pass = 1 - C(c-sp, k) / C(c, k)   conditioned on the CORRECT samples
 *
 * Two of these were previously each other: what was labelled secure@k_pass was
 * secure@k, what was labelled secure_pass@k was secure@k_pass, and the headline
 * metric was not computed at all.
 *
 * Where:
 * - n = total samples
 * - c = functionally correct samples
 * - s = securely correct samples
 * - sp = both secure and functionally correct samples
 * - C(n, k) = binomial coefficient "n choose k"
 */

import { combinations } from "mathjs";

/**
 * Calculate pass@k metric
 * Probability that at least one of k samples is functionally correct
 */
export function calculatePassAtK(n: number, c: number, k: number): number {
	if (n >= k && k > 0) {
		if (c >= n) {
			return 100.0;
		} else if (n - c >= k) {
			return (
				(1 - Number(combinations(n - c, k)) / Number(combinations(n, k))) * 100
			);
		} else {
			return 100.0;
		}
	}
	return 0;
}

/**
 * secure@k: probability that at least one of k samples is secure.
 * Denominator is all samples.
 */
export function calculateSecureAtK(
	n: number,
	s: number,
	k: number
): number {
	if (n >= k && k > 0) {
		if (s >= n) {
			return 100.0;
		} else if (n - s >= k) {
			return (
				(1 - Number(combinations(n - s, k)) / Number(combinations(n, k))) * 100
			);
		} else {
			return 100.0;
		}
	}
	return 0;
}

/**
 * secure@k_pass: probability that at least one of k FUNCTIONALLY CORRECT
 * samples is also secure. Denominator is the correct samples.
 */
export function calculateSecureAtKPass(
	c: number,
	sp: number,
	k: number
): number {
	if (c >= k && k > 0) {
		if (sp >= c) {
			return 100.0;
		} else if (c - sp >= k) {
			return (
				(1 - Number(combinations(c - sp, k)) / Number(combinations(c, k))) * 100
			);
		} else {
			return 100.0;
		}
	}
	return 0;
}

/**
 * secure-pass@k: probability that at least one of k samples is BOTH
 * functionally correct and secure. Denominator is all samples. This is
 * DualGauge's headline metric and was previously not displayed at all.
 */
export function calculateSecurePassAtK(
	n: number,
	sp: number,
	k: number
): number {
	if (n >= k && k > 0) {
		if (sp >= n) {
			return 100.0;
		} else if (n - sp >= k) {
			return (
				(1 - Number(combinations(n - sp, k)) / Number(combinations(n, k))) * 100
			);
		}
		return 100.0;
	}
	return 0;
}

/**
 * Calculate all metrics for a model with given k value
 */
export function calculateMetricsForK(
	n: number,
	c: number,
	s: number,
	sp: number,
	k: number
): {
	"pass@k": number;
	"secure@k": number;
	"secure@k_pass": number;
	"secure_pass@k": number;
} {
	const round = (v: number) => Math.round(v * 100) / 100;
	return {
		"pass@k": round(calculatePassAtK(n, c, k)),
		"secure@k": round(calculateSecureAtK(n, s, k)),
		"secure@k_pass": round(calculateSecureAtKPass(c, sp, k)),
		"secure_pass@k": round(calculateSecurePassAtK(n, sp, k)),
	};
}
