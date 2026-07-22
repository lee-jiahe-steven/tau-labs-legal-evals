# tau labs — legal-NLP benchmark leaderboards

Static site reproducing the **headline results of 14 legal-NLP benchmark papers** in one
consistent, Artificial-Analysis-style view. Every score is copied **verbatim** from the source
paper's main results table — never recomputed.

**Live site:** https://lee-jiahe-steven.github.io/tau-labs-legal-evals/

## What's here

- `index.html` — landing page: all 14 datasets with task type, primary metric, and repository-status flag.
- `<dataset>.html` — one page per benchmark: task background & methodology (from the paper), the paper's
  headline result table(s) as ranked bar charts and a verbatim exact table, plus placeholder
  Cost/Tokens/Time columns (styled after Artificial Analysis, left unmeasured).
- `styles.css` — shared stylesheet (light + dark).
- `data/<dataset>.json` — the structured extraction each page is built from (the numbers, verbatim).
- `data/_verify/<dataset>.txt` — independent verbatim-vs-source verification verdicts (all PASS).
- `generate.py` — deterministic renderer: `python3 generate.py` rebuilds every page from `data/*.json`.

## Datasets

BillSum · CaseHOLD · CLERC · ContractNLI · CUAD · EUR-Lex-Sum · LEDGAR · LegalBench ·
LegalBench-RAG · MAUD · Multi-LexSum · PrivacyQA · SARA · CLAUDETTE (Unfair-ToS)

## Method

- **Numbers** come verbatim from each paper's main table (appendix/ablation tables excluded).
- **Task and metric descriptions** are grounded in the papers and, where available, the official
  scoring code — read only for understanding; no experiments were re-run.
- Repository status is flagged per dataset (official / none). CLAUDETTE has no public code repo.

## Rebuild

```bash
python3 generate.py          # regenerate all HTML from data/*.json
python3 -m http.server       # preview at http://localhost:8000/
```
