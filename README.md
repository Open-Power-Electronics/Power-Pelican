# Power-Pelican

Compare AI-generated PCB layouts using one [editable prompt](prompt.txt).

> Generate an SVG of the top view of a two-layer PCB for a dual-output Fly-Buck converter using the LMR71915.

Each model gets three attempts. OpenRouter drawing requests include only the prompt, with no web search, tools or reference images.

## Run on Windows

Install [Python 3.10+](https://www.python.org/downloads/windows/) and add it to PATH. The Python scripts use only the standard library. Scoring also requires Edge, Chrome or Chromium.

Double-click [run.bat](run.bat) and choose a mode.

| Mode | What happens |
| --- | --- |
| **1 · Offline** (default) | Saves the [example SVG](examples/flybuck.svg) to `.arena/offline/`. No API key or charges. |
| **2 · Live** | Starts a new round with three paid requests per model. Each attempt gets its own folder under `results/`. |

For live runs, copy [.env.example](.env.example) to `.env` if needed. Add your key and replace the example IDs with one or more comma-separated [OpenRouter models](https://openrouter.ai/models).

```dotenv
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
OPENROUTER_API_KEY=
OPENROUTER_MODEL=provider/model-a,provider/model-b
OPENROUTER_JUDGE_MODEL=
```

Keep `.env` private. Leave `OPENROUTER_JUDGE_MODEL` blank to generate drawings only. For rankings, set it to one vision model with JSON Schema support. Each valid SVG then adds **one paid review**.

## Explore results

Run `python arena.py` from the project folder and open [Power-Pelican](http://127.0.0.1:8765/). Browsing saved results makes no API calls. The offline example stays out of the leaderboard.

- **Leaderboard** ranks each model by its best total. Open a row to download its SVG.
- **Gallery** shows each model’s best drawing. Open it and press **1**, **2** or **3** to compare attempts and scores.
- **Scoring** shows the [code checks](score.py) (70 points) and [visual review](judge_prompt.txt) (30 points).

**Scores are just for fun.** They do not verify electrical operation or manufacturability.

[Scoring details](REFERENCE.md#scoring) · [Offline tests](REFERENCE.md#offline-tests) · [OpenPE export](REFERENCE.md#openpe-export) · [Asset credits](REFERENCE.md#asset-credits)
