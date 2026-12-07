# IT Ticket Triage: DistilBERT + SVM ensemble with calibrated routing

A support-desk app that reads a user's IT problem, predicts one of 8 ticket categories, and decides whether the prediction can be trusted. Confident predictions are filed automatically; uncertain ones go to a human review queue, and every correction is logged for retraining.

**Live demo:** https://ai-powered-ticket-creation-and-categorization-from-user-input.streamlit.app/

This began as my Infosys Springboard internship project (Nov 2025 to Jan 2026). Afterwards I extended and re-evaluated it on my own: a stricter evaluation, a calibrated confidence score, a review workflow, bug fixes, and tests.

## Results

Dataset: [IT Service Ticket Classification](https://www.kaggle.com/datasets/adisongoh/it-service-ticket-classification-dataset) (47,837 tickets, 8 categories). Stratified 70/15/15 split (33,485 train, 7,176 validation, 7,176 test). Every choice (best epoch, blend weight, calibration, thresholds) was made on validation data. The test set was scored once, at the end, with a single random seed.

| Model (test set, 7,176 tickets) | Accuracy | Macro-F1 | CPU time per ticket |
|---|---|---|---|
| Logistic Regression (TF-IDF) | 85.8% | 85.9% | n/a |
| Linear SVM (TF-IDF) | 86.3% | 86.4% | 3 ms |
| DistilBERT | 86.6% | 86.7% | 39 ms |
| Ensemble, original recipe (fixed 0.6 / 0.4 weights) | 87.3% | 87.4% | n/a |
| **Ensemble, tuned and calibrated (final)** | **88.4%** | **88.7%** | 42 ms |

With 7,176 test tickets the margin of error on accuracy is about 0.7 percentage points. The three single models are within noise of each other; the ensemble's gain of about 2 macro-F1 points is larger than that. The final blend gives DistilBERT a weight of 0.3, chosen on validation data. Speeds were measured on a Kaggle CPU with 2 threads, so treat them as rough.

An earlier version of this README quoted 89.2% for the ensemble. That figure was not reproducible from the notebooks, so it has been replaced by the numbers above.

### Near-duplicate check

Support tickets are often copies of the same email thread, which can inflate test accuracy. For every test ticket I measured its similarity to the closest training ticket.

| Similarity to closest training ticket | Share of test tickets | Accuracy |
|---|---|---|
| below 0.50 (new wording) | 33.9% (2,432 tickets) | 82.9% |
| 0.50 to 0.80 | 44.8% (3,218 tickets) | 89.7% |
| 0.80 to 0.95 | 14.8% (1,065 tickets) | 93.7% |
| 0.95 or higher (near-duplicate) | 6.4% (461 tickets) | 96.3% |

On the 5,650 test tickets (79%) with no close twin (similarity below 0.80), accuracy is **86.8%**. That is the more honest estimate for genuinely new tickets.

### Calibrated routing

Raw model confidence is not a trustworthy probability, so I applied temperature scaling (T = 1.20), which reduced DistilBERT's calibration error from 0.046 to 0.020. The routing threshold was then chosen on validation data so that auto-filed tickets reach 95% accuracy:

| Routing | Share of test tickets | Accuracy |
|---|---|---|
| Auto-categorise (confidence at least 0.606) | 78.1% | 95.9% |
| Human review (below 0.606) | 21.9% | 61.7% |

A third "manual review" band (below 0.24) ended up holding almost no tickets, so the app effectively has two bands.

![Confidence vs accuracy](docs/confidence_vs_accuracy.png)
![Confusion matrix](docs/confusion_matrix.png)

## Where the model is weak

- The weakest categories are Administrative rights (F1 0.83), Miscellaneous (0.85), and Hardware (0.87). Full per-class scores are in `docs/per_class.csv`.
- The most common mistakes are between Hardware and HR Support (175 tickets) and between Hardware and Miscellaneous (142). Reading the most confident errors suggests many of these labels are ambiguous or wrong in the dataset, so the realistic ceiling is probably below 100%. I have not yet audited a sample by hand to measure this.

## Limitations

- **Single seed.** Results come from one training run. Differences under about 1 point should not be over-read.
- **Out-of-scope text is not reliably rejected.** Average confidence is 0.77 for IT sentences and 0.51 for non-IT sentences, but some non-IT text (for example a movie request) still scores above the threshold and would be auto-filed. A dedicated out-of-scope detector would be needed.
- **Training tickets are long emails; users type short messages.** Short, correct tickets often score low and land in the review queue.
- **Urgency is a keyword rule**, not a trained model. A named-entity prototype exists in the original milestone notebooks but is not part of the app, and there is no sentiment analysis.
- **Demo-grade access control.** Roles are chosen from a dropdown with no passwords.
- **The deployed database is temporary.** SQLite on Streamlit Cloud is reset whenever the app restarts.
- Only English tickets from one public dataset were used.

## What the app does

- **Ticket form:** the user enters a title and description. The app shows the predicted category, confidence, and urgency, a suggested solution from a small built-in knowledge base, and whether a human will verify the ticket.
- **Support console:** ticket queue with SLA colours, status updates, internal comments, priority override, search and filters, bulk status update and delete, CSV export, and analytics charts.
- **Review queue:** tickets the AI was unsure about. An agent confirms or corrects the category; the decision is stored in the `model_feedback` table as labelled data for the next retraining.
- **SLA tracking:** hours open are shown as green (under 2 hours), amber (2 to 6 hours), or red (over 6). Resolved tickets close automatically 24 hours after they were resolved.
- **Ticket lifecycle:** Open, In Progress, Resolved, Closed.

## What changed in v2

| Problem found | Fix |
|---|---|
| Class names were typed in a different order than training, so Hardware and HR Support were swapped in the app | Names now load from `label_names.json` saved by the training notebook; a regression test guards the ordering |
| Ticket IDs (`TIC-HHMMSS`) repeated daily and could collide | IDs now include the date and a random suffix, with retries |
| Auto-close used the creation time, so a freshly resolved old ticket was closed at once | New `resolved_at` column drives auto-close |
| Confidence thresholds were never used in the workflow | Routing status and confidence are stored; support staff get a review queue; corrections are logged in `model_feedback` |
| Training text was cleaned but serving text was not | The same cleaning function is applied at prediction time |
| Epoch chosen on the test set, unstratified split | Stratified train/validation/test split; model selection on validation only |
| Pickled scikit-learn models loaded under a different library version | Library versions are pinned to the training environment |

## Project structure

```
app.py                  Streamlit interface (user view and support console with review queue)
database.py             SQLite storage, SLA fields, review queue, feedback logging
engine_wrapper.py       Loads the saved model bundle and returns category, confidence, routing
pages/help_support.py   Help and feedback page
models/ticket_classifier/
    distilbert_ticket/      fine-tuned DistilBERT (Git LFS)
    svm_calibrated.joblib   calibrated TF-IDF linear SVM
    tfidf.joblib            fitted TF-IDF vectorizer
    label_names.json        class names in training order
    ensemble_config.json    blend weight, temperature, thresholds
tests/                  13 tests for the database, routing logic, and label-order regression
notebooks/              training and evaluation notebook (runs on Kaggle with a GPU)
docs/                   result tables and charts used above
docs/internship/        sprint report and Agile, defect-tracker and unit-test templates from the internship
Kaggle Dataset/         original milestone notebooks (M1 to M3)
requirements.txt        pinned dependencies (CPU build)
```

The SQLite database (`service_desk.db`) is created automatically on first run and is not stored in the repository.

## Run it

```bash
git clone https://github.com/Anamika74/AI-Powered-Ticket-Creation-and-Categorization-from-User-Input.git
cd AI-Powered-Ticket-Creation-and-Categorization-from-User-Input
git lfs pull                 # downloads the DistilBERT weights
pip install -r requirements.txt
streamlit run app.py
```

Run the tests (they need no model files): `pip install pytest`, then `python -m pytest tests`.

To retrain, open `notebooks/ticket_classifier_evaluation_and_retraining.ipynb` on Kaggle with a GPU, attach the dataset, set `QUICK_TEST = False`, and run all cells (about 30 to 60 minutes). It writes the model bundle and all result tables.


## Author

Anamika Sharma. [GitHub](https://github.com/Anamika74)
