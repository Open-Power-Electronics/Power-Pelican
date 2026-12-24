# Power-Pelican reference

[Quick start](README.md) · [Scoring](#scoring) · [Offline tests](#offline-tests) · [OpenPE export](#openpe-export)

## Runs and files

Edit [prompt.txt](prompt.txt) in UTF-8 before starting a round. A live run makes three passes through the distinct model IDs in `.env`. Starting again creates a new batch. Failed requests stay on record and never retry automatically.

Each attempt has its own folder under `results/`, such as `20261223-150000-123456-01-provider--model-a-try1/`. The folder name uses the requested model. Rankings use the model ID returned by OpenRouter.

| File | Contents |
| --- | --- |
| `prompt.txt`, `response.txt` | Saved prompt and original response when available |
| `answer.svg` | One validated SVG extracted from the response |
| `report.json` | Batch, attempt, model IDs, usage when available and any error |
| `measurements.json` | Cached browser measurements |
| `judge.json` | Visual scores, comment and judge metadata |

[SVG extraction](svg_preview.py) accepts one self-contained UTF-8 SVG up to 2,000,000 bytes and 80 levels deep. It rejects scripts, external references, embedded images and unsupported elements. To extract a local response offline, run `python evaluate.py --input response.txt --prompt prompt.txt`.

The gallery reads successful online results from direct subfolders. Each live batch is a separate round. The newest loads first. Switch rounds with the selector and refresh to pick up new files. Offline examples, local extractions and linked folders stay out of the gallery.

## Scoring

**Total = code points + 0.30 × raw visual score.** Totals use one decimal place. The earlier attempt wins a tie within a model. Models with equal totals share a rank. Missing or stale evidence leaves a drawing unranked.

### Code checks

The [rubric](score.py) targets the LMR71915 Fly-Buck task. Adapt it if you change the circuit. The [browser measurements](measure.js) use a 1,800 × 1,200 canvas. Fonts and browser versions can affect results.

| Check | Points | Evidence |
| --- | ---: | --- |
| Board features | 20 | Controller, input, return, two distinct outputs, magnetics, rectification and copper layer names |
| Layout and pins | 30 | Pad rows (10), pin functions (8), terminal placement (6) and trace endpoints (6) |
| Label readability | 20 | Letter shapes, contrast, size and spacing (5 each) |

- **Pins.** The reference is [TI LMR71915, Table 5-1](https://www.ti.com/lit/ds/symlink/lmr71915.pdf#page=3). Each correct assignment adds one point and each conflict subtracts one. Missing assignments earn zero. The subtotal cannot fall below zero.
- **Terminals.** Named outputs must be at least 60 px apart. Signed voltage pairs can also qualify near separate pads. Terminal placement requires a pad candidate within 72 px of the label box. Distinct pad centers must be at least 12 px apart.
- **Traces.** A stroke endpoint within 3 px of a pad counts as a hit. Up to six distinct landing sites earn 0.5 points each. Coverage adds three times the fraction of unique endpoints that hit, with a minimum denominator of six. Proximity cannot establish connectivity.
- **Labels.** The browser compares renders with and without text and samples letter boundaries. Labels must fit the frame and reach 8 px. Shape credit requires 75% of sampled boundaries to retain 1.5:1 contrast. Contrast credit requires 60% to reach 3:1. Size credit starts at 14 px. Overlap above 15% of the smaller box fails spacing. Rejected labels remain in the denominator, which has a minimum of eight.

Historical single-run rounds group drawings by saved prompt and use the newest valid SVG per model. Their code weights are 24, 26 and 20. Compare scores within a round.

### Visual review

The judge receives the prompt, [rubric](judge_prompt.txt) and one rendered PNG. The request omits the model ID and SVG source. The LMR71915 round used `google/gemini-4-carbon`.

Keep three rubric sections separated by blank lines. Each starts with a heading such as `Prompt match (40 points)` followed by a description. The weights must total 100. Defaults are 40 for prompt match, 35 for placement and routing, and 25 for labels and layers.

| Command | Effect |
| --- | --- |
| `python score.py` | Compute or reuse local measurements across saved rounds. No API calls. |
| `python judge.py` | Test rendering offline without saving scores. |
| `python judge.py --online` | **Paid.** Request missing or stale reviews across saved rounds. Matching reviews are reused. |

Changing the drawing, prompt or rubric invalidates the saved review. Changing the judge in `.env` takes effect on the next online review. Updating code weights alone requires no new review.

Use `--results <folder>` with these commands or `arena.py` to select another results folder.

## Offline tests

Run these commands from the project root. The second command needs a local browser. The third uses Node.js to simulate viewer gestures.

```powershell
python -B -m unittest discover -s tests
python -B -m unittest discover -s tests -p browser_readability.py
node --test tests/viewer.test.mjs
```

## OpenPE export

Review the prompt, artwork, model IDs and comments before sharing. A three-attempt round needs three scored SVGs per model. If several rounds exist, select one in the gallery and pass its URL’s `set` value as `--round <id>` to both commands.

```powershell
python export_site.py --site ..\open-power-electronics.github.io
python export_site.py --site ..\open-power-electronics.github.io --check
```

The [exporter](export_site.py) updates only `public/power-pelican/` in the local site checkout. It includes all three SVGs and totals per model plus the winning review. Raw responses, costs, measurement files and credentials stay local. The check is read-only. Deployment is separate.

The static site preloads rankings from `gallery.json`. Groups of up to four models share a `best-*.json` file for visible previews and a separate `runs-*.json` file for alternate attempts. Publish the entire directory together.

For a live service, use `arena:create_app` behind an HTTPS reverse proxy that preserves the Host header. Set `PELICAN_ORIGIN` to the external origin and `PELICAN_RESULTS` to a read-only directory containing only reviewed results. Keep credentials and raw responses outside that directory.

## Asset credits

Gallery references are direct crops of Figures 4-2 through 4-6 from the [TI LMR71915EVM-FLBK guide](https://www.ti.com/lit/ug/snvu936a/snvu936a.pdf#page=12), SNVU936A, pages 12–13 (© 2026 Texas Instruments Incorporated). They show the top silkscreen and four copper layers for comparison only. TI shows the bottom layer from below. These images never enter the prompt or scoring.

See [notices](notices/) for OpenPE, Inter and JetBrains Mono licenses.
