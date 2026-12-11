# picture-book-video

Cloud render bundle for the Marathi picture-book longform films
(poem book + story series), built locally by the Bol Marathi engine
with HyperFrames. Each book folder carries its finished project;
GitHub Actions renders it in parallel segments and concatenates.

- `kavita/` — `KAV-FULL-01` (10 poems, ~10.7 min)
- `goshti/` — `GOS-FULL-01` (5 stories, ~8.4 min)
- `tools/segment.py` — splits a built project into segment renders at
  plan block boundaries (see its docstring)
- `tools/gh_render.py` — local driver for daily use: sync a built
  project (`plan.json` + `hf/` + `audio/mix.wav`) into this repo,
  dispatch the workflow, wait, download + verify the final MP4 locally,
  then delete all GitHub artifacts of the run. Also `finish` (existing
  run), `cleanup` (purge artifacts), and `status` subcommands; see
  `gh_render.py --help`. Works for any book following the bundle
  contract — poems, stories, varnamala, dhyana episodes, etc.
- `.github/workflows/render.yml` — manual dispatch per book:
  prep → segment matrix renders → lossless concat → mux `audio/mix.wav`
  → final MP4 artifact

Local build pipeline lives in the engine repo
(`scripts/poem_story_video.py`, `longform/PICTURE_BOOK_PATTERN.md`).
This repo is render-only: no TTS, no project generation, no secrets.
