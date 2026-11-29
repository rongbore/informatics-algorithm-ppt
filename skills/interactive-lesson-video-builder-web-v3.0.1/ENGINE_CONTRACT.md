# V2.4 / V2.6 engine contract

Verified against the repository's main branch Skill and README.

The V2.4 deterministic media engine is orchestrated by the V2.6 single-upload workflow. The internal pipeline:
1. PowerPoint COM exports all slide previews.
2. Native text and table geometry are extracted.
3. Narration events and storyboard are authored from the deck and notes.
4. Per-phrase TTS is generated and measured.
5. Hash-bound alignment context is prepared.
6. Alignment planner and independent verifier run separately.
7. Verified decisions are compiled.
8. An internal representative pilot is checked before full-deck rendering.
9. Full MP4, SRT, measured timeline and production ZIP are generated.
10. Media QA validates coverage, metadata, decode and duration.

Every focus overlay binds PPTX hash, slide image hash, slide and region IDs, narration event/phrase IDs, TTS audio hash, measured time interval, timing JSON hash and FFprobe duration. No guessed timestamps.

The source Skill requires manual_review_required=true and auto_approved=false.
