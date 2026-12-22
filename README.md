# PromptBridge | CodeWarriors India 2026 · Round 2 MVP

PromptBridge turns rough ideas, source material, and simple instructions into clear, context-aware, editable AI prompts for the output the user actually needs. The interface follows the submitted concept note's visual identity: bold blue, yellow, coral, mint, and cream editorial styling.

## Run on Windows

1. Install Python 3.10 or newer.
2. Double-click `install.bat` once (installs the PDF text reader).
3. Double-click `run.bat`.
4. Open http://127.0.0.1:8765.

The server binds to localhost. TXT, selectable-text PDF, and DOCX files are processed in memory. Scanned image-only PDFs require OCR before upload. Prompt assembly and source review work offline and do not require an API key.

## Core workflow (aligned to the submitted PromptBridge concept)

1. Add a topic, paste source material / notes, and describe the task in plain language.
2. Upload TXT, selectable-text PDF, or DOCX source material when useful.
3. Select an output type: message, report, PDF-ready document, slides, study notes, or custom.
4. Set tone, audience, language, and length.
5. Run local context review to surface source-backed statements, unclear language, explicit constraints, and likely missing decisions.
6. Assemble a structured prompt containing role, topic/context, task, source material, output requirements, and source/accuracy rules.
7. Review and edit the prompt; copy it, download it as TXT, or print/save it as PDF.
8. Optionally generate the final output through a compatible AI provider using a user-supplied key.

## Technical architecture

- **Frontend:** semantic HTML, responsive CSS, vanilla JavaScript in `static/`.
- **Backend:** Python standard-library HTTP server with bounded request concurrency, request-size limits, per-IP throttling, security headers, and confined static-file serving.
- **Context review:** deterministic local rules. Findings retain exact source wording. Explicit exclusions are preserved as constraints. Missing means “not detected by current rules,” not proof of absence.
- **Prompt engine:** output-specific prompt templates with role, context, task, audience, tone, language, length, structure, source-bound accuracy requirements, and a final quality checklist.
- **Documents:** pypdf for PDFs; bounded ZIP/XML parsing for DOCX; UTF-8 for TXT.
- **Storage:** no database, accounts, or server-side retention. Source text and uploads are processed in memory.
- **Optional AI:** OpenAI-compatible chat-completions endpoint for approved public provider hosts. Local/private destinations and redirects are blocked. Core workflow does not depend on an external provider.

## API

- `GET /api/health` — health and capability check.
- `GET /app.js` — frontend application script.
- `POST /api/analyze` — JSON `{ "text": "...source and task..." }`.
- `POST /api/extract` — raw file bytes; filename in `X-File-Name`.
- `POST /api/generate` — optional compatible provider request; requires user-supplied key, model, prompt, and approved base URL.

## Tests

```bash
python -m unittest discover -s tests -v
node tests/test_ui.cjs
```

Tests cover classification, evidence retention, missing fields, negative constraints, common false-positive cases, document extraction, endpoint validation, security headers, path confinement, UI controls, PDF-inspired theme tokens, and JavaScript syntax.

## Known limitations / responsible use

- Context review is a transparent first-pass rule engine, not a trained language model. It will not understand every context, negation, domain-specific term, or semantic contradiction.
- Prompt construction is template-driven; the optional model call generates the final output, not the local prompt assembly.
- Source findings are not independent fact verification. A human must verify the prompt and output before sharing or relying on them.
- Scanned PDFs need OCR, which is not included.
- Do not submit confidential source material to an external model without permission. API keys are not retained by the application and are cleared from the UI after a generation request.
- No claim of load-test, penetration-test, or production deployment certification is made. Run real-browser, accessibility, and security testing before public deployment.

## Disclosure

List all reused code, templates, libraries, APIs, and AI assistance accurately in the competition submission. Preserve truthful build-window and contribution records.
