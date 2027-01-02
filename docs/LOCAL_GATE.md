# Local gate: LM Studio vs llama-swap behind opencode-local-gate

Since 0.33.0 the site can run its local models through [opencode-local-gate](https://github.com/Somnius/opencode-local-gate) (oc-gate in front of [llama-swap](https://github.com/mostlygeek/llama-swap)) instead of LM Studio. This page explains how the two setups differ, how it was measured, and what changed in speed. The short setup is in [AI_SYSTEMS.md](AI_SYSTEMS.md#local-gate-llama-swap-behind-opencode-local-gate-033); starting and stopping the site is in [RUNNING.md](../RUNNING.md).

All numbers are from one machine: RTX 4080 SUPER 16 GB, Ryzen 9 5950X, 62 GB RAM, measured 2026-12-20.

## Why

The same machine runs the site and opencode coding sessions on local models. With both LM Studio and the gate installed, each one loaded models on the GPU without knowing about the other:

- While the gate had Strata Qwen4 loaded (13.9 GB of the 16 GB), LM Studio failed every load with `unable to allocate CUDA0 buffer`: Krikri, the English model and bge-m3. Players then got the small Ollama fallback model, and RAG ran without embeddings.
- With `LM_STUDIO_MODEL=auto`, the backend took the first model LM Studio listed. That was Muse Glimmer 1.5 30B, a thinking model that spent the whole token budget thinking even with `reasoning_effort: none`. Every English reply came back empty after ~28 s, so the fallback (llama3.2:3b) answered instead, and English chronicle chapters failed (invalid JSON).

With one gate in front of everything, one program decides what is on the GPU, models load only when asked for, and a model nobody uses stops after a few idle minutes.

## How the two setups differ

| | LM Studio | Local gate |
|---|---|---|
| Who loads models | LM Studio, on request (JIT) or `lms load` | llama-swap, on the first request for a model id |
| When they stop | When unloaded by hand or by another JIT load | After `ttl` idle seconds (300 s chat, 900 s embeddings), or when another model needs the GPU |
| GPU sharing with other programs | None: a load fails when the GPU is full | One model on the GPU at a time for everything behind the gate (site and coding sessions) |
| Queueing | None | oc-gate: one session at a time; the site goes ahead of coding sessions between their model turns |
| English model | "auto" = first listed (Muse 30B, empty replies) | Strata Qwen4-35B-A3B, pinned |
| Greek model | Krikri-8B | Krikri-8B (same file) |
| Embeddings | bge-m3 on the GPU | bge-m3 on the CPU, always loaded, no VRAM |
| Model files | `~/.lmstudio/models` | The same files, read in place (no copies) |
| Runtime | LM Studio's llama.cpp | llama.cpp 2.89 (`llama-server`) and Strata for Qwen4 |

```mermaid
flowchart LR
    P[Players] --> N[nginx] --> B[backend]
    O[opencode sessions] --> G
    B -- "chat: x-opencode-session: shadowrealms\nx-oc-priority: 1, x-oc-oneshot: 1" --> G["oc-gate :6262\none session at a time"]
    G --> S["llama-swap :6263\nloads on demand, stops when idle"]
    B -- "embeddings (EMBEDDING_URL)" --> S
    S --> Q["strata-qwen4\nEnglish (GPU)"]
    S --> K["sr-krikri\nGreek (GPU)"]
    S --> E["sr-bge-m3\nembeddings (CPU, persistent)"]
    B -. "last fallback" .-> L["Ollama llama3.2:3b"]
```

Only one of Qwen4 and Krikri is on the GPU at a time; bge-m3 is in a persistent llama-swap group on the CPU, so it stays loaded next to either one and never pushes a chat model out.

## How it was measured

- **Storyteller:** 20 real prompts (10 English, 10 Greek), built by the backend's own prompt code for a demo character in a real room (balanced mode, ~6.6k characters each), with the model call replaced by a capture, so the prompts are exactly what the site sends. Each was sent once per model, streaming, `max_tokens` 512, temperature 0.7. The first reply of each run includes the model load ("cold"); the other nine are "warm" and the numbers below are their medians.
- **Roll tags:** every reply was run through the backend's `apply_roll_tags` against the character's sheet; foreign-script letters were counted with the same check the backend uses for Greek.
- **Chronicle:** the backend's own chapter prompts for the biggest night of three chronicles (two English, one Greek), with its JSON schema, twice each.
- **Embeddings:** the 20 player lines, one request each.
- llama-swap was called directly (port 6263) for the timings, so the gate's queue isn't in them; the gate was tested separately (below).

## Generation speed

```mermaid
xychart-beta
    title "Storyteller generation speed (tokens/s, warm median, higher is better)"
    x-axis ["EN: Muse (LM Studio)", "EN: Qwen4 (gate)", "EL: Krikri (LM Studio)", "EL: Krikri (gate)"]
    y-axis "tokens/s" 0 --> 180
    bar [0, 154.4, 108.8, 107.3]
```

Muse produced no visible text at all (all 512 tokens went to thinking, ~18 tok/s), so its useful speed is 0. Krikri runs at the same speed on both: the gain in Greek is that it now loads reliably, not that it is faster.

## Time per reply

```mermaid
xychart-beta
    title "Time for one Storyteller reply (seconds, warm median, lower is better)"
    x-axis ["EN: Muse (LM Studio)", "EN: Qwen4 (gate)", "EL: Krikri (LM Studio)", "EL: Krikri (gate)"]
    y-axis "seconds" 0 --> 30
    bar [28.0, 2.7, 1.7, 2.0]
```

The 28 s for Muse ended in an empty reply; the player then waited for the Ollama fallback on top of that.

## Chronicle chapters

```mermaid
xychart-beta
    title "One chronicle chapter (seconds, average of the runs, lower is better)"
    x-axis ["EN: Muse (LM Studio)", "EN: Qwen4 (gate)", "EL: Krikri (LM Studio)", "EL: Krikri (gate)"]
    y-axis "seconds" 0 --> 90
    bar [82.9, 4.6, 7.6, 10.9]
```

| | Valid JSON | Time per chapter | Tokens |
|---|---|---|---|
| Muse 30B, English (LM Studio) | 0 of 4 (stopped at the 1,500-token cap) | 80.8-88.1 s | 1,500 |
| Qwen4, English (gate) | 4 of 4 | 4.0-5.4 s | ~1,100 (about 245 tok/s) |
| Krikri, Greek (LM Studio) | 4 of 4 | 6.6-8.5 s | ~650 |
| Krikri, Greek (gate) | 4 of 4 | 6.9-14.9 s (the 14.9 s run includes the load) | ~700 |

## Model loads and switching languages

```mermaid
xychart-beta
    title "First reply after a load (seconds, lower is better)"
    x-axis ["Muse (LM Studio)", "Qwen4 (gate)", "Krikri (LM Studio)", "Krikri (gate)", "bge-m3 GPU (LM Studio)", "bge-m3 CPU (gate)"]
    y-axis "seconds" 0 --> 35
    bar [33.6, 29.8, 5.0, 3.9, 1.2, 1.3]
```

Qwen4 and Krikri don't fit on the GPU together, so a table that switches between English and Greek pays a swap each time. Measured through the backend: English → Greek 7-8 s, Greek → English ~18-21 s (Qwen4 loads again). A table that stays in one language pays the load once, then nothing until the model has been idle for 5 minutes.

## Embeddings

```mermaid
xychart-beta
    title "One embedding request (milliseconds, warm median, lower is better)"
    x-axis ["bge-m3 GPU (LM Studio)", "bge-m3 CPU (gate)", "bge-m3 CPU while Qwen4 runs"]
    y-axis "ms" 0 --> 60
    bar [7.3, 26.5, 47.8]
```

The CPU is slower per request, but a RAG lookup is one request per player message, so 26-48 ms is not noticeable next to a 2-3 s reply. In return bge-m3 needs no VRAM, is always loaded, and never fails because the GPU is full. Its vectors match LM Studio's (cosine similarity ≥ 0.9998 on all 20 lines), and llama-swap answers to the old id `text-embedding-bge-m3`, so the existing ChromaDB collections were kept as they were (the startup check found all 8 up to date).

## Quality checks

| | Replies | Empty | Roll tags | Resolved on the sheet | Replies with foreign letters |
|---|---|---|---|---|---|
| Muse 30B, English (LM Studio) | 10 | 10 | 0 | 0 | 0 |
| Qwen4, English (gate) | 10 | 0 | 9 | 9 | 0 |
| gemma-4-E4B, English (gate, tested, not used) | 10 | 0 | 6 | 5 | 0 |
| Krikri, Greek (LM Studio) | 10 | 0 | 10 | 10 | 0 |
| Krikri, Greek (gate) | 10 | 0 | 10 | 10 | 0 |
| Qwen4, Greek (gate) | 50 | 0 | 45 | 45 | **31** |

Qwen4 writes good English but mixes foreign letters into Greek in most replies (the backend would have to retry or strip them), so Greek stays on Krikri.

## Sharing the GPU with coding sessions

oc-gate lets one session at a time use the models. Without extra rules, a coding session keeps the gate between its model turns (45 s idle release, up to 30 minutes), so a player could wait that long, and every player message would keep a coding session waiting 45 s afterwards.

The site therefore sends two extra headers (opencode-local-gate's priority change):

- `x-oc-priority: 1`: the player's message goes ahead of the queue and runs as soon as the coding session has nothing in flight, between its model turns, never in the middle of one.
- `x-oc-oneshot: 1`: when the reply is done, the gate goes straight back to the session it interrupted.

```mermaid
sequenceDiagram
    participant C as coding session
    participant G as oc-gate
    participant P as player (site)
    C->>G: model turn 1
    P->>G: Storyteller message (priority)
    Note over G: waits only for turn 1 to finish
    G-->>C: turn 1 done
    G->>P: reply
    G-->>C: gate back to the coding session
    C->>G: model turn 2
```

Measured with a coding session sending turns back to back: the player's message waited 1.9 s (the rest of the coding turn) and was answered in 4.5 s, and the coding session got the gate back 1 s after the reply. With several players sending messages back to back, a coding session waits until there is a gap (at most the 30-minute hold limit).

## Memory

| | VRAM | RAM |
|---|---|---|
| Krikri loaded | ~7.7 GB (with bge-m3 on the CPU) | ~18 GB used in total |
| Qwen4 loaded (Strata) | ~15.5 GB | ~52 GB used in total, ~9 GB left with the site running |
| Nothing loaded | ~1.3 GB (desktop) | |

Qwen4 under Strata keeps most of its weights in RAM, which is how a 35B model runs at ~155 tok/s on a 16 GB card. Close big memory users while playing in English.

## How long a model stays loaded

llama-swap unloads a model after its `ttl` (300 s for the chat models here). **Admin → AI system → Local model memory** overrides that for the models the site uses, from 1 minute to 4 hours, without a change in llama-swap's config (`backend/services/local_model_idle.py`):

- **Longer than the `ttl`:** every 20 seconds the site sends the loaded model a small request (`/upstream/<model>/sr-keepalive.txt`), which resets llama-swap's idle clock. llama-swap refuses that path when the model isn't loaded (its default `upstream.ignorePaths` covers `.txt`), so it never loads or swaps a model. If you set your own `ignorePaths`, keep `.txt` in it.
- **When the time is up:** the site unloads the model (`POST /api/models/unload/<model>`), but only if the gate has been idle that long too, so a coding session that shares the model isn't cut off.
- The time counts from the end of the site's last request to that model. Opening a page doesn't count.
- Another model still takes the GPU when it's asked for: a Greek message swaps an English model out as before.
- If the site stops, llama-swap's `ttl` applies again. The setting has no effect without `LOCAL_GATE_SESSION` or while Redis is down.

## Failure handling

- A model that won't start (llama-swap's `upstream command exited prematurely` or `health check timed out`) is skipped for 5 minutes, like LM Studio's `Failed to load model`, and the next model in the role's chain answers.
- The Storyteller gets 75 s per model attempt and 85 s for the whole chain (nginx allows 90 s), which covers a cold Qwen4 load.
- Ollama llama3.2:3b stays as the last fallback, because it doesn't depend on the gate.
- Not tested live: the fallback with the gate itself down (stopping it would have cut off running coding sessions).

## Setup

`.env`:

```
LM_STUDIO_URL=http://localhost:6262
LM_STUDIO_MODEL=strata-qwen4
CHRONICLER_EN_MODEL=strata-qwen4
LM_STUDIO_REASONING_EFFORT=none
LOCAL_GATE_SESSION=shadowrealms
EMBEDDING_URL=http://localhost:6263
STORYTELLER_ATTEMPT_TIMEOUT=75
STORYTELLER_TIME_BUDGET=85
```

llama-swap: the gate's own models plus the ShadowRealms entries from `examples/llama-swap-app.yaml` in opencode-local-gate ([PR #1](https://github.com/Somnius/opencode-local-gate/pull/1), which also adds the priority header) (Krikri and bge-m3 with their aliases, bge-m3 in a persistent group). Then `docker compose up -d --no-deps backend`.

To go back to LM Studio: `LM_STUDIO_URL=http://localhost:1234`, `LM_STUDIO_MODEL=auto` (or a model id), empty `LOCAL_GATE_SESSION` and `EMBEDDING_URL`, recreate the backend, and start LM Studio with its models (`./site.sh start` does that when `LOCAL_GATE_SESSION` is empty).
