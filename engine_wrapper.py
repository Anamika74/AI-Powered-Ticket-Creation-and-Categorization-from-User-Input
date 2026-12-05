"""Ticket classifier engine, v2.

Loads the model bundle produced by
notebooks/ticket_classifier_evaluation_and_retraining.ipynb:

    <bundle_dir>/distilbert_ticket/       fine-tuned DistilBERT and its tokenizer
    <bundle_dir>/svm_calibrated.joblib    calibrated TF-IDF linear SVM
    <bundle_dir>/tfidf.joblib             fitted TF-IDF vectorizer
    <bundle_dir>/label_names.json         class names in TRAINING order (never retype this list)
    <bundle_dir>/ensemble_config.json     blend weight, temperature, routing thresholds, max length

The maths lives in small pure functions (clean_text, combine_probabilities, route) so it can be
unit-tested without a GPU or the model files. torch and transformers are imported only when an
engine is actually created.
"""
import json
import re
from pathlib import Path

import numpy as np

# Keyword-based urgency (this is a simple rule, not a trained model).
URGENT_KEYWORDS = ["urgent", "broken", "emergency", "critical", "down", "outage", "crash", "severe", "flickering"]
MIN_CLEAN_CHARS = 10


def clean_text(text):
    """The exact cleaning used in training: lowercase, drop html tags, e-mails, urls and odd characters."""
    if not isinstance(text, str):
        return ""
    text = text.lower()
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\S+@\S+", "", text)
    text = re.sub(r"http\S+", "", text)
    text = re.sub(r"[^a-z0-9!?. ]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def softmax(z):
    z = np.asarray(z, dtype=float)
    z = z - z.max(axis=-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=-1, keepdims=True)


def combine_probabilities(bert_logits, svm_probs, temperature, bert_weight):
    """Calibrated DistilBERT probabilities blended with the SVM probabilities."""
    bert_probs = softmax(np.asarray(bert_logits, dtype=float) / temperature)
    return bert_weight * bert_probs + (1.0 - bert_weight) * np.asarray(svm_probs, dtype=float)


def route(confidence, t_high, t_low):
    """Decide what happens to a ticket. `confidence` is 0 to 1. Returns (status, needs_review)."""
    if confidence >= t_high:
        return "Auto-Categorized", False
    if confidence >= t_low:
        return "Pending Verification", True
    return "Requires Manual Review", True


def detect_urgency(text):
    lowered = text.lower()
    return "High" if any(word in lowered for word in URGENT_KEYWORDS) else "Standard"


class TicketEngine:
    def __init__(self, bundle_dir="models/ticket_classifier"):
        import joblib
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        bundle = Path(bundle_dir)
        self.config = json.loads((bundle / "ensemble_config.json").read_text())
        self.labels = json.loads((bundle / "label_names.json").read_text())
        self.tokenizer = AutoTokenizer.from_pretrained(str(bundle / "distilbert_ticket"))
        self.bert = AutoModelForSequenceClassification.from_pretrained(str(bundle / "distilbert_ticket")).eval()
        self.svm = joblib.load(bundle / "svm_calibrated.joblib")
        self.tfidf = joblib.load(bundle / "tfidf.joblib")
        self._torch = torch

    def predict_probabilities(self, cleaned_text):
        svm_probs = self.svm.predict_proba(self.tfidf.transform([cleaned_text]))[0]
        enc = self.tokenizer(cleaned_text, return_tensors="pt", truncation=True,
                             max_length=self.config["max_len"])
        with self._torch.no_grad():
            logits = self.bert(**enc).logits[0].float().numpy()
        return combine_probabilities(logits, svm_probs, self.config["temperature"],
                                     self.config["blend_weight_bert"])

    def process_ticket(self, text):
        cleaned = clean_text(text)
        if len(cleaned) < MIN_CLEAN_CHARS:
            return {"category": None, "confidence": 0.0, "urgency": "Standard", "status": "Requires Manual Review",
                    "needs_review": True,
                    "error": "Input too short. Please describe the issue in a few more words."}

        probs = self.predict_probabilities(cleaned)
        best = int(np.argmax(probs))
        confidence = float(probs[best])
        status, needs_review = route(confidence, self.config["t_high"], self.config["t_low"])
        top3 = [(self.labels[i], round(100 * float(probs[i]), 1)) for i in np.argsort(probs)[::-1][:3]]
        return {"category": self.labels[best], "confidence": round(100 * confidence, 2),
                "urgency": detect_urgency(text), "status": status, "needs_review": needs_review, "top3": top3}


# The old app imported this name, so keep it working.
ProfessionalTicketEngine = TicketEngine