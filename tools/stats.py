"""Counts that are too many to be chance. From Ella's store gate (ella_mobile app/tool/store_rollout.py)."""
import math


def tail(k, n, p):
    """The chance of k or more out of n, when each has chance p. Summed in logarithms: the plain terms are
    too large for a float from about a thousand people."""
    if k <= 0:
        return 1.0
    if k > n or p <= 0:
        return 0.0
    if p >= 1:
        return 1.0
    log_p, log_q, top = math.log(p), math.log1p(-p), math.lgamma(n + 1)
    return min(1.0, sum(math.exp(top - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * log_p + (n - i) * log_q)
                        for i in range(k, n + 1)))


def baseline(count, total, prior):
    """The share to expect on a new build, from the build before: its own share, pulled a little toward the
    usual one (`prior`: [count, total], worth that many made-up people), so a build before with few people
    on it, or none, still gives a share to compare with. With nothing to go by the share is 1, which nothing
    is clearly more than."""
    known = total + prior[1]
    return min(1.0, (count + prior[0]) / known) if known > 0 else 1.0


def clearly_more(k, n, k0, n0, *, least, ratio, prior, chance):
    """Whether k of n is clearly more than the build before's k0 of n0: at least `least` of them, at least
    `ratio` times its share, and too many to be chance. The first two alone fire on luck (Ella's build 21's
    own 4% of phones crashing would have halted a healthy build about one time in seven at 30 phones)."""
    if n <= 0 or k < least:
        return False
    p0 = baseline(k0, n0, prior)
    return k / n >= ratio * p0 and tail(k, n, p0) <= chance
