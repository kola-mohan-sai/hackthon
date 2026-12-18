"""Train a demo credit-risk model on synthetic data (no external libraries).

Model: multinomial-style one-vs-rest logistic regression trained with
gradient descent. Output: Low / Medium / High risk + explanation factors.
This is a hackathon demonstration only, not a real credit decision.
"""
import json, math, os, random

FEATURES = ["monthly_income", "loan_amount", "tenure_months",
            "employment_years", "past_repayments_missed", "existing_debt_ratio"]
# normalisation ranges (min, max) for scaling to 0..1
RANGES = [(10000, 200000), (10000, 1000000), (6, 60), (0, 20), (0, 10), (0, 1)]

def scale(x):
    return [min(1, max(0, (v - lo) / (hi - lo))) for v, (lo, hi) in zip(x, RANGES)]

def make_dataset(n=2000, seed=42):
    rng = random.Random(seed)
    data = []
    for _ in range(n):
        income = rng.uniform(12000, 180000)
        amount = rng.uniform(20000, 900000)
        tenure = rng.choice([6, 12, 18, 24, 36, 48, 60])
        emp = rng.uniform(0, 18)
        missed = rng.choices(range(0, 9), weights=[40,25,15,8,5,3,2,1,1])[0]
        debt = rng.uniform(0, 0.85)
        emi_ratio = (amount / tenure) / income
        # hidden true risk score used only to label synthetic data
        score = (2.2 * emi_ratio + 0.45 * missed + 2.0 * debt
                 - 0.12 * emp - 0.000004 * income + rng.gauss(0, 0.35))
        label = 0 if score < 0.9 else (1 if score < 1.9 else 2)  # Low/Med/High
        data.append((scale([income, amount, tenure, emp, missed, debt]), label))
    return data

def train(data, epochs=600, lr=0.6):
    W = [[0.0] * len(FEATURES) for _ in range(3)]
    b = [0.0] * 3
    for _ in range(epochs):
        gW = [[0.0] * len(FEATURES) for _ in range(3)]; gb = [0.0] * 3
        for x, y in data:
            logits = [sum(W[c][i] * x[i] for i in range(len(x))) + b[c] for c in range(3)]
            m = max(logits); exps = [math.exp(v - m) for v in logits]; s = sum(exps)
            p = [e / s for e in exps]
            for c in range(3):
                err = p[c] - (1 if c == y else 0)
                gb[c] += err
                for i in range(len(x)):
                    gW[c][i] += err * x[i]
        n = len(data)
        for c in range(3):
            b[c] -= lr * gb[c] / n
            for i in range(len(FEATURES)):
                W[c][i] -= lr * (gW[c][i] / n + 0.001 * W[c][i])
    return W, b

def predict(W, b, raw):
    x = scale(raw)
    logits = [sum(W[c][i] * x[i] for i in range(len(x))) + b[c] for c in range(3)]
    m = max(logits); exps = [math.exp(v - m) for v in logits]; s = sum(exps)
    return [e / s for e in exps], x

if __name__ == "__main__":
    data = make_dataset()
    split = int(len(data) * 0.8)
    W, b = train(data[:split])
    correct = sum(1 for x, y in data[split:]
                  if max(range(3), key=lambda c: sum(W[c][i]*x[i] for i in range(len(x)))+b[c]) == y)
    acc = correct / len(data[split:])
    out = {"features": FEATURES, "ranges": RANGES, "weights": W, "bias": b,
           "test_accuracy": round(acc, 4), "training_samples": split,
           "model": "Softmax logistic regression (gradient descent), synthetic data"}
    path = os.path.join(os.path.dirname(__file__), "model.json")
    json.dump(out, open(path, "w"), indent=2)
    print(f"Trained on {split} samples, test accuracy {acc:.2%}, saved {path}")
    demo = [45000, 300000, 24, 3, 1, 0.25]
    p, _ = predict(W, b, demo)
    print("Demo input", demo, "-> Low/Med/High", [round(v, 3) for v in p])
