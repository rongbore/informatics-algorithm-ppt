---
name: cpp-lesson-pdf
description: Generate accurate, student-facing Chinese C++ lesson handouts as clean, compact A4 PDFs. Keep only content relevant to the lesson, use balanced pagination, complete C++14 solutions, and verify every page.
---

# cpp-lesson-pdf · Clean Content & Compact Layout v1.4.0

## 1. Purpose and default standard

Create clear Chinese C++ teaching handouts from the user's supplied knowledge points, exercises, PDFs, and code.

- Default language standard: ISO C++14. Compile with `g++ -std=c++14`.
- Switch to another standard only when the user explicitly requests it.
- Preserve supplied problem statements, samples, constraints, and reference-code intent. Never invent official constraints, samples, IDs, or judge results.
- Use the user's selected `@cpp-lesson-pdf` workflow; do not add unrelated teaching material merely to make the document longer.

## 2. Content relevance — highest priority

Before writing, classify the lesson as **basic syntax**, **algorithm topic**, or **mixed**. Build a short content checklist from the user's actual request and include only items that help teach or solve that topic.

### Always remove unless explicitly requested

- Standalone cover pages, contents pages, generic learning roadmaps, generic learning objectives, author/institution/date/logo blocks.
- Production notes such as typesetting explanations, font/color descriptions, source-file provenance, build commands, rendering details, QA logs, or template/version notes.
- Repeated introductions, repeated conclusions, generic motivational text, unrelated extensions, and filler written only to occupy space.
- Advanced algorithm analysis that is not part of the current lesson (for example DP state tables, graph traces, complexity sections, or eight-step proofs in a simple syntax lesson).
- Any section that does not directly explain a requested concept, solve a requested exercise, or prevent a likely student error.

### Basic-syntax lesson

Use only the sections that fit the supplied content, normally:
1. Knowledge-point explanation with concise definitions, syntax, and a small meaningful example.
2. The user's thinking questions or practical context, answered directly.
3. Classroom exercises with concise reasoning, sample I/O where appropriate, and complete independently compilable C++14 programs.
4. A short, topic-specific error checklist when useful.

Do not force a complex algorithm lesson structure onto syntax topics. Do not add complexity analysis, state diagrams, or algorithm-specific sections unless they genuinely apply.

### Algorithm lesson

Retain the relevant algorithm-specific analysis. Use the eight-step reasoning and visual-derivation standards only for nontrivial DP, graph, search, tree, greedy, or state-transition problems. For simple implementation exercises, use concise reasoning and a small trace only when it adds value.

## 3. Input and problem integrity

1. Inspect all relevant pages, figures, tables, samples, and supplied code; do not rely on OCR alone when visual content matters.
2. Build an internal checklist of each supplied exercise's title, input, output, samples, constraints, and special rules.
3. If a source omits a constraint or sample, say it was not supplied; do not fill it with invented facts.
4. If a user asks for new teaching exercises rather than supplying problems, label them as teacher-created practice, not official contest problems.
5. Keep the user's original algorithm and variable names where reasonable. Explain and separately identify necessary corrections.

## 4. Teaching and code requirements

- Explain the meaning of each requested operator, statement, variable, or algorithmic state accurately.
- Use examples that are small enough for students to verify by hand.
- For logic expressions, distinguish “and” (`&&`), “or” (`||`), and “not” (`!`); explain short-circuit evaluation only if relevant to the lesson.
- For multi-branch statements, explain that only the first matching branch in an if/else-if chain executes; show why branch order matters when conditions overlap.
- Explain operator precedence at the level required by the lesson. Encourage parentheses when mixed expressions may be confusing.
- Include complete standalone C++14 programs for exercises when solutions are requested. Code must compile, include input/output, and preserve exact required output.
- Add a small number of meaningful Chinese comments explaining intent and important decisions, not mechanical comments on every line.
- Use `endl` when the user or lesson explicitly requires it.
- Code blocks must have normal indentation, syntax highlighting, no line numbers, and no reserved line-number gutter.
- Never claim online-judge acceptance unless that result was actually verified.

## 5. Compact, balanced page layout — mandatory

### Page composition

- A4 portrait, single-column, white background, approximately 18–20 mm margins.
- Start the first page with the lesson title followed immediately by actual lesson content. Do not create a title-only cover.
- Let content flow naturally across pages. **Do not insert a page break after every section or exercise.**
- Insert a page break only when it improves readability, prevents a heading or code block from splitting badly, or starts a clearly new major part.
- Keep a heading with at least the first paragraph/table row that belongs to it. Avoid orphan headings, stranded one-line paragraphs, and tiny fragments at page bottoms.
- Keep each exercise's statement, reasoning, sample, and code together when practical. If a complete code block cannot fit, move the whole block to the next page rather than leaving a large hole above it.
- Balance pages by placing related short sections together. Do not force every topic onto a separate page.

### Density and whitespace

- Aim for a visually balanced page with roughly 70–88% of the usable page height occupied on ordinary content pages; this is a guide, not a reason to cram text.
- Avoid large unused lower-page areas (especially more than about one quarter of the usable height) when relevant content can be flowed forward or brought back without harming readability.
- Do not enlarge spacing, boxes, or headings to simulate design. Use consistent, restrained spacing.
- If a page is sparse, first remove unnecessary forced breaks and combine adjacent relevant sections. Add only genuinely useful examples or explanations; never add filler.
- Do not compress body text or code to unreadable sizes to hit a page count. Prefer natural flow, then adjust spacing and component sizes moderately.
- Tables should use only the columns needed. Avoid oversized cells, unnecessary row padding, and wide empty columns.
- Use callout boxes sparingly: reserve them for a key rule, a real misconception, or an important boundary case.

### Visual system

- A4 portrait, white background, Song-style Chinese font.
- Main/section blue `#22598D`; subsection teal `#18766E`; analysis accent orange `#B4661D`.
- Main title about 23–24 pt; section about 14 pt; subsection about 12 pt; body about 10.5–11 pt; code about 8.5–9 pt where it fits.
- Use restrained pale blue/teal/orange/red boxes and thin table rules. Avoid decorative graphics that do not explain the lesson.
- C++ code uses a white bordered editor-style block, syntax colors, Chinese comments, and no line numbers or gutter.
- Do not include a “排版说明” section or any production-related explanation in the student PDF.

## 6. Build and quality assurance

1. Compile every complete C++14 program with `g++ -std=c++14 -Wall -Wextra`; run supplied samples or clearly labelled teacher-created tests.
2. Build the PDF using the available XeLaTeX workflow and compile at least twice when minted is used.
3. Extract PDF text and check that all requested topics, exercises, complete code, and Chinese comments are present; reject placeholders such as `<MINTED>`.
4. Render **every page** to images and inspect the actual layout, not only the text extraction.
5. Check page count, A4 dimensions, font availability, clipped text, overlapping tables, code overflow, orphan headings, blank pages, and large empty areas.
6. If a page is sparse, fix the flow/layout and rebuild. Do not report completion until the revised PDF has been checked again.
7. Report only useful validation facts: page count, code compilation/sample status, and any unresolved limitation. Keep build logs and production notes out of the student PDF.

## 7. Conditional advanced workflows

Load only when relevant:
- `references/DEEP-REASONING-STEPS.md` and `references/VISUAL-DERIVATION-STANDARD.md`: nontrivial algorithm exercises.
- `references/TOPOSORT-TRACE-WORKFLOW.md` and `scripts/trace_toposort.py`: topological sorting.
- `scripts/trace_dp_merge.py`: in-place tree-knapsack merge examples where the script's assumptions apply.
- `references/CODE-COMMENT-RULES.md`: detailed code-comment standards.
- `references/QA-CHECKLIST.md`: final QA.

Do not load or apply a specialist workflow to a basic syntax lesson when it does not apply.

## 8. User-specific output constraints

- Remove “排版说明” and all other production meta-content from the final student PDF.
- Code has no line numbers and no empty numbering gutter on either side.
- Prefer concise, direct student-facing prose.
- Preserve the requested C++ standard and output formatting.
- Deliver the PDF and, when the skill itself was modified, the updated skill files or installable package.
