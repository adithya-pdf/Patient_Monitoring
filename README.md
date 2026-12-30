# Patient Monitoring

**[Try it yourself! (deployed using hetzner vps and cloudflare pages JAMstack)](https://patient-monitoring-demo.pages.dev/)** · **[Watch demo](https://patient-monitoring-demo.pages.dev/patient-replay-demo.mp4)** — Explore the live patient replay and AI-assisted alert investigations.

> 🏆 **Recognized as one of the top 3 open-source RAG projects**  
> 2025 LLM and RAG Hackathon · Tinkerers’ Lab, IIT Hyderabad × Pathway  
> [View certificate — S Adithya Reddy](https://credsverse.com/credentials/509f491b-5f03-4656-8a02-f016fba39409?preview=1) · [Original team repository](https://github.com/IOutis/Patient_Monitoring)

I co-developed Patient Monitoring with my team at IIT Hyderabad’s LLM and RAG Hackathon. We built a live AI application that replays vital signs from recorded surgeries and answers questions about the readings as they arrive.

After the hackathon, I added a way to trace each alert to the reading that triggered it, check the AI’s summary against the chart, and review a shift handoff before approving it.

## What changed before the alert?

Eight minutes into the demo, the heart rate rises above 100 bpm. It peaks at **113.4 bpm**. By the time you open the dashboard at 10:00, it’s back down to **83.4 bpm**.

Select **Investigate alert** to see what the assistant knew at 08:10, when the heart rate first crossed the limit. The chart shows the later peak, but the assistant’s evidence stops at the first crossing. Open any cited reading to find it on the chart.

[Quick start](#quick-start) · [How it works](#how-it-works) · [Evaluation](#evaluation)

![Patient replay with four signal cards and a heart rate episode highlighted on the chart](docs/overview.png)

## Quick start

Use [uv](https://docs.astral.sh/uv/getting-started/installation/) with Python 3.11 or 3.12. The synthetic demo works locally without API keys or external services.

```sh
git clone https://github.com/adithya-pdf/Patient_Monitoring.git
cd Patient_Monitoring
uv sync --locked --python 3.12
uv run streamlit run src/patient_agent/gpt_stream_lit.py
```

Open [localhost:8501](http://localhost:8501). The demo starts paused ten minutes into a twenty-minute recording.

1. **Investigate alert** opens the heart rate episode. The first crossing was 102.7 bpm. The later peak of 113.4 bpm is visible in the episode overview, but the assistant only gets evidence through the first crossing.
2. **Evidence and references** shows the rule, sample times and passages retrieved from the [signal glossary](knowledge/signals.md). Click a timestamp to focus the chart.
3. **Shift handoff → Draft handoff** freezes the visible portion of the recording. Review the draft, edit it, and approve or reject it. An approved download includes the source snapshot.
4. **Change case → VitalDB** loads recorded data. Try case `1` with the default four tracks. Downloads require internet access. You can select up to eight supported numeric tracks.

<details>
<summary>View the handoff editor</summary>

![Handoff review with an editable draft, approval controls and a source snapshot](docs/review.png)

</details>

### Enable Gemini

Copy [`.env.example`](.env.example) to `.env`, set `GEMINI_API_KEY` and restart Streamlit. Override `GEMINI_MODEL` to use a model available to your account. Use synthetic data for a first run. Enabling Gemini sends the question and the selected evidence to the provider.

Try asking *“Which signals had recording gaps before the heart rate alert?”* The local mode always answers the preset question with a deterministic summary. With Gemini connected, the question is editable and the model returns statements with numbered citations. The dashboard labels the mode used for each answer.

## How it works

```mermaid
flowchart TD
    A[Demo or VitalDB] --> B{Ingestion}
    B -->|Local| C[Python threshold rules]
    B -->|Compose| D[Kafka → Pathway → PostgreSQL]
    C --> E[Streamlit replay and episode log]
    D --> E
    E --> F[Five-minute alert window]
    F --> G[LangChain rule lookup and BM25 retrieval]
    G --> H[Gemini or local summary]
    E --> I[Shift snapshot]
    I --> H
    H --> J[Validate citations and numbers]
    J -->|Investigation| K[Answer with chart links]
    J -->|Handoff| L[LangGraph review pause]
    L --> M[Edit and approve or reject]
```

- **Replay.** The app preserves irregular sample times. The [episode builder](src/patient_agent/monitor.py) groups adjacent readings on the same side of a [configured limit](src/patient_agent/thresholds.csv). A return to range, a change of direction or a gap over 30 seconds starts a new group. The event log only shows labs available by the replay cursor.
- **Retrieval.** The [evidence builder](src/patient_agent/evidence.py) reads numeric samples directly from the selected case, looks up the exact device rule and ranks local reference passages by keyword relevance. Only readings from the interval ending at alert onset enter an investigation.
- **Review.** The [workflow](src/patient_agent/assistant_flow.py) checks that citation IDs exist and that numeric tokens occur in the cited facts. It falls back to local summaries if those checks fail or the model is unavailable. These checks cannot establish that the interpretation is correct. A reviewer makes the final handoff decision.

### Run the streaming stack

```sh
docker compose up --build
```

Open [localhost:8501](http://localhost:8501). Compose starts the dashboard, a Kafka broker, a Linux Pathway worker and PostgreSQL. The [producer](src/patient_agent/case_tracking.py) sends batches to `case_tracking_v2` when a recording loads. Pathway applies the same threshold rules and writes the scored batches to PostgreSQL. Playback starts after all batches have arrived. The slider controls the replay clock independently of ingestion.

Local reviews last for the Streamlit session. With PostgreSQL, bookmark the URL containing `?review=` and reopen the **Shift handoff** tab to resume. Run `docker compose down` to stop the services and retain the database volume.

## Evaluation

A local run on VitalDB case 1 loaded **21,338 readings** across four tracks and identified **98 episodes**. The [evaluation script](src/patient_agent/evaluate.py) checked the first 20 episodes in time order.

| Check | Local summaries |
| --- | ---: |
| Evidence points matched source values and timestamps | 20 / 20 |
| Removing all later samples left the evidence unchanged | 20 / 20 |
| Numeric tokens appeared in cited facts | 20 / 20 |
| The summary cited the trigger and its rule | 20 / 20 |
| The requested generation mode was used | 20 / 20 |

```sh
uv run python src/patient_agent/evaluate.py --case 1 --count 20
```

These results cover the deterministic path. Add `--gemini` to run a separate evaluation with a configured API key. The script reports the actual mode per episode and exits with a failure if any model request falls back to local rules.

## Data sources

Recorded cases come from [VitalDB](https://vitaldb.net/dataset/) via its [open dataset API](https://vitaldb.net/dataset/?query=api). The example screens use synthetic data. The project is an educational simulation. Its thresholds and summaries are demonstration settings with no clinical validation.
