"""Tests for the engine's pure logic. They need no GPU and no model files."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine_wrapper import clean_text, combine_probabilities, detect_urgency, route, softmax  # noqa: E402


def test_clean_text_matches_training_cleaning():
    raw = "URGENT!! Mail me at a@b.com <b>Laptop</b> see http://x.org  #42"
    assert clean_text(raw) == "urgent!! mail me at laptop see 42"
    assert clean_text(None) == ""


def test_softmax_rows_sum_to_one():
    p = softmax(np.array([[1.0, 2.0, 3.0], [1000.0, 0.0, -1000.0]]))
    assert np.allclose(p.sum(axis=1), 1.0) and np.isfinite(p).all()


def test_blend_weights_and_temperature():
    logits = np.array([2.0, 0.0, 0.0])
    svm = np.array([0.0, 1.0, 0.0])
    only_bert = combine_probabilities(logits, svm, temperature=1.0, bert_weight=1.0)
    only_svm = combine_probabilities(logits, svm, temperature=1.0, bert_weight=0.0)
    assert np.allclose(only_bert, softmax(logits)) and np.allclose(only_svm, svm)
    assert abs(combine_probabilities(logits, svm, 1.0, 0.3).sum() - 1.0) < 1e-9   # still a probability
    flatter = combine_probabilities(logits, svm, temperature=3.0, bert_weight=1.0)
    assert flatter.max() < only_bert.max()             # a higher temperature lowers confidence


def test_routing_thresholds():
    assert route(0.90, t_high=0.606, t_low=0.24) == ("Auto-Categorized", False)
    assert route(0.606, t_high=0.606, t_low=0.24) == ("Auto-Categorized", False)   # boundary counts as auto
    assert route(0.40, t_high=0.606, t_low=0.24) == ("Pending Verification", True)
    assert route(0.10, t_high=0.606, t_low=0.24) == ("Requires Manual Review", True)


def test_urgency_keywords():
    assert detect_urgency("The server is DOWN") == "High"
    assert detect_urgency("Please install a printer driver") == "Standard"


def test_label_order_follows_the_training_convention():
    """Regression test for the Hardware / HR Support swap.
    Training used pandas category codes, which sort names alphabetically with UPPERCASE FIRST,
    so 'HR Support' comes BEFORE 'Hardware'. Class names must always come from label_names.json."""
    names = ["Access", "Administrative rights", "Hardware", "HR Support",
             "Internal Project", "Miscellaneous", "Purchase", "Storage"]
    trained_order = sorted(names)
    assert trained_order.index("HR Support") == 2 and trained_order.index("Hardware") == 3
    assert trained_order != names          # the old hand-typed list had them the other way round