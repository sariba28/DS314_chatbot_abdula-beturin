# AccessAble – Accessibility Information Chatbot

**SDG 11: Sustainable Cities and Communities** (targets 11.2 and 11.7: accessible transport and public spaces for persons with disabilities and older persons).

AccessAble is a student-built chatbot for the DS314 final project. It helps persons with disabilities, older adults, caregivers and small-business owners in the Philippines understand accessibility features *before* they visit a place, using the 2024 Revised Implementing Rules and Regulations (IRR) of Batas Pambansa Blg. 344 (the Accessibility Law).

## What it does
| Requirement | Implementation |
|---|---|
| **RAG** | BM25 retrieval over 27 knowledge-base chunks (`data/knowledge_base.json`); replies cite their source; says "not enough information" instead of guessing |
| **Tools (4 + 1)** | `check_ramp`, `check_door_width`, `find_places`, `build_visit_checklist` (+ `search_knowledge` for the LLM) in `chatbot/tools.py` |
| **Memory** | Per-session memory of stated needs, place preference and last topics (`chatbot/memory.py`); 2-hour expiry; never saved to disk |
| **Workflow / agent** | `chatbot/agent.py`: guardrails → memory → decide (retrieve, tool, clarify, refuse) → answer; LLM tool-calling loop (max 4 steps) with an offline rule-based fallback |
| **System prompt and guardrails** | `chatbot/prompts.py` and `chatbot/guardrails.py` (prompt-injection, secrets, medical, legal, emergency, "certify this place", out-of-scope, output scrubbing) |
| **UI** | Directory, chat with tool/source badges and a "How I answered" trace, memory panel, community report form, admin page |

It also keeps the earlier features: searchable sample directory, community report form (SQLite), and a password-protected admin page (CSRF protection, login lockout).

## Knowledge base and data notice
- `real-paraphrased` entries are our own plain-language summaries of the **2024 Revised IRR of BP 344** published by the National Council on Disability Affairs (NCDA): https://ncda.gov.ph/revised-2024-rules-and-regulations-implementing-batas-pambansa-344/ (retrieved 19 Dec 2026).
- `synthetic` entries (visit preparation, reporting a barrier, measuring tips, about AccessAble) were written by the team and are labelled as such in the chatbot's replies.
- **The directory lists four real places in Cagayan de Oro** (Northern Mindanao Medical Center, Xavier University Libraries, Cagayan de Oro City Hall, Limketkai Center). Names and addresses come from the venues' or city's websites or a public reference page (see `source` in `chatbot/directory.py`). **Their accessibility features have not been verified, so none are listed.** The chatbot never states a feature for a place unless it is recorded there. After you visit a place, add what you actually saw (see the comment in `chatbot/directory.py`) with the date.
- Many websites still quote older figures (ramp 1:12, door 800 mm). The 2024 revised IRR uses a 1:20 ramp standard and a 900 mm minimum door clear width; the chatbot follows the 2024 text. Always confirm with the official IRR and the local building official.

## Project structure
```
AccessAble/
├── app.py                    Flask routes, report form, admin, security headers
├── chatbot/
│   ├── agent.py              workflow: guardrails -> memory -> retrieve / tool / LLM -> answer
│   ├── knowledge.py          BM25 retrieval (RAG)
│   ├── tools.py              4 tools + knowledge search, with schemas for LLM tool calling
│   ├── memory.py             conversation memory
│   ├── guardrails.py         input and output guardrails
│   ├── prompts.py            system prompt
│   ├── llm.py                OpenAI-compatible client (standard library only)
│   └── directory.py          real Cagayan de Oro places (features unverified)
├── data/knowledge_base.json  knowledge base
├── templates/  static/       web interface
├── tests/                    73 automated tests (unittest)
├── docs/screenshots/         screenshots for the report
├── requirements.txt  .env.example  .gitignore
└── TESTING_CHECKLIST.md
```

## Setup and run locally (VS Code)
1. Python 3.10+ is required. Open the folder, then Terminal → New Terminal.
2. Create and activate a virtual environment:
   - Windows PowerShell: `py -m venv .venv` then `.venv\Scripts\Activate.ps1`
   - macOS/Linux: `python3 -m venv .venv` then `source .venv/bin/activate`
3. `pip install -r requirements.txt`
4. Set environment variables (see below), e.g. PowerShell: `$env:ADMIN_PASSWORD="your-strong-password"`; macOS/Linux: `export ADMIN_PASSWORD="your-strong-password"`
5. `python app.py` and open http://127.0.0.1:5000

The chatbot works **without any API key** in offline mode (rule-based router, same tools, knowledge base, memory and guardrails). To use an LLM, set the three `LLM_*` variables.

## Environment variables (never commit real values)
| Variable | Required | Purpose |
|---|---|---|
| `ADMIN_PASSWORD` | for `/admin` | Admin password. No default; `/admin` is disabled without it. |
| `SECRET_KEY` | recommended | Signs session cookies (chat memory is keyed to the session). Random per start if unset. |
| `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` | optional | Any OpenAI-compatible chat-completions provider with tool calling (e.g. a free-tier key from Groq or Google AI Studio). All three must be set to enable LLM mode. Optional: `LLM_MAX_TOKENS` (default 1500) and `LLM_REASONING_EFFORT` (`low`/`medium`/`high`) for "thinking" models. If the provider fails, AccessAble falls back to offline mode automatically. |
| `ACCESSABLE_DB` | optional | SQLite file path (default `accessable.db`). |
| `PORT`, `FLASK_DEBUG`, `COOKIE_SECURE`, `TRUST_PROXY` | optional | Port; debug (local only); `1` on HTTPS; `1` behind a reverse proxy. |

## Tests
```bash
python -m unittest -v
```
73 tests, standard library only, temporary database. The LLM path is tested with a scripted stand-in for the model (no network or key needed).

## Known limitations
- Retrieval is keyword-based (BM25); it can miss paraphrases and only understands English.
- Offline mode extracts answers from the knowledge base rather than writing them; LLM mode was tested only with a scripted stand-in model, not a live provider, in this repository's test run.
- The measurement parser understands common phrasings ("30 cm rise over 6 m length"); unusual wording may need the numbers restated.
- The ramp/door tools compare numbers with written minimums only. They do not certify anything.
- The directory has only four real places, no coordinates, and no verified accessibility features yet; features must be added by people who check them on site.
- Memory, rate limits and admin lockout live in process memory: they reset on restart and are not suited to high traffic. Run a single server process.
- The knowledge base summarises the 2024 IRR and may be out of date; it is not legal advice.
- Not yet tested with a real screen reader or on a physical phone.
