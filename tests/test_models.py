from safe_payments.models import PolicyDecision, RuleResult, Verdict


def test_policy_decision_verdict_is_most_severe():
    d = PolicyDecision.from_results(
        [RuleResult("a", Verdict.APPROVE, ""), RuleResult("b", Verdict.BLOCK, "")]
    )
    assert d.verdict == Verdict.BLOCK
    assert PolicyDecision.from_results([]).verdict == Verdict.APPROVE
