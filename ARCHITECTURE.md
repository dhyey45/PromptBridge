# PromptBridge architecture

```text
User
  |
  v
Responsive PDF-inspired UI
  |-- Topic + source + plain-language task
  |-- Output type / tone / audience / language / length
  |-- Editable prompt preview
  |
  +---- POST /api/extract ----> TXT / PDF / DOCX text extraction (memory only)
  |
  +---- POST /api/analyze ----> Local context review
  |                              |-- source-backed statements
  |                              |-- unclear / vague wording
  |                              |-- explicit constraints
  |                              |-- likely missing fields
  |                              +-- clarification questions
  |
  +---- Local prompt assembly
  |       |-- role + context + task
  |       |-- output-specific structure
  |       |-- audience / tone / language / length
  |       +-- source-grounding and quality rules
  |
  +---- Optional AI prompt refinement / final generation ----> POST /api/generate ----> Approved compatible AI provider
  |
  +---- Copy / TXT download / print-to-PDF
```

## Trust boundaries

- Uploaded content is treated as data and is not allowed to override prompt instructions.
- Local review and prompt assembly do not require network access or an API key.
- The optional model endpoint requires a public HTTPS host on the allowlist, rejects redirects, and does not persist the API key.
- Findings preserve the source sentence so the user can verify the interpretation.
- The analysis engine is heuristic; a human reviews the prompt and output.

## Current limitations

- No OCR for scanned PDFs.
- No persistent project accounts or database.
- No semantic contradiction model or external fact-checking.
- No public deployment, load-test, or penetration-test certification.
