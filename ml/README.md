# ml/ – offline oil forecasting research package

Multi-task TFT-style model on raw daily OHLCV (BZ/CL/RB/HO/NG + covariates), compared against
Unconditional, Gaussian-EWMA, HAR and LightGBM baselines with purged walk-forward CV.

```bash
pip install -r ml/requirements.txt          # for CUDA, install the matching torch wheel first
python -m ml.data_sources --range max       # download/cache bars to ml/data/
python -m ml.train --fast                   # 3 folds, 1 seed, small model (CPU smoke test)
python -m ml.train --first-year 2016 --seeds 5   # full 11-fold run (GPU recommended)
python -m ml.train --final --seeds 5        # fit final weights -> ml/runs/final
python -m ml.export --run-dir ml/runs/final --leaderboard <leaderboard.json> [--to-db --db-dsn ...]
pytest ml/tests -q
```

- `--device auto` uses CUDA (bf16 autocast) when present, else CPU. No code change needed to add a GPU.
- `ML_DB_DSN` / `--db-dsn` enables EIA/CFTC/PortWatch channels (shifted to release dates).
- Horizons: 1/3/5/7/10 days. Labels: vol-normalised quantile returns, forward log-RV, triple-barrier.
- **Ship gate:** beat random-walk and HAR on CRPS in >=8/11 folds with Diebold-Mariano p<0.05 and calibrated bands.
  Not met yet (only a 3-fold smoke run so far). Live forecasts are unchanged.

## Colab
Open `ml/colab_train.ipynb` in Google Colab (https://colab.research.google.com/github/barakdabush/oil-tanker-tracker/blob/feat/deep-oil-forecaster/ml/colab_train.ipynb), pick a T4 GPU runtime and Run all. Results land in Drive `oil_tanker_ml/`.
