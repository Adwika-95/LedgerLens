from backend.reconciliation.eval import evaluate


def test_engine_catches_every_injected_anomaly_with_the_right_label(reconciled_db):
    result = evaluate()
    assert result["injected"] == 11
    assert result["true_positives"] == 11
    assert result["false_negatives"] == 0
    assert result["false_positives"] == 0
    assert result["wrong_reason"] == 0
    assert result["recall_pct"] == 100.0
    assert result["precision_pct"] == 100.0
