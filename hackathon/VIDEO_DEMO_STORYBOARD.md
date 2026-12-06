# ForgeBench Walkthrough Video Demo Blueprint

**Title:** Follow the Bots: From One Git Commit to Five Verified Harbor Containers
**Target Runtime:** 2 minutes 30 seconds (150 seconds) at 1920x1080, 60 fps
**Team:** PunjabiAgye oye (Leader: Diya Narula)
**Track:** Innodata AI Hackathon, Track 1 (Coding Task Factory on `pallets/click` + Harbor v0.25.0)

---

## Core Creative Concept: Camera-Follows-the-Bots

Most hackathon demos record a static 1080p full-screen window where judges squint at small code and scrolling logs. ForgeBench uses a **scripted virtual camera** captured at 2x Retina (`2880x1800`) and rendered to 1080p60 with smooth ease-in-out `zoom` and `pan` choreography:

1. **Wide establishes context (1.0x):** Judges immediately grasp the full screen and character story.
2. **Tight zoom delivers proof (1.8x to 2.5x):** Whenever an important event occurs (visor scan beam, live test typing, orange pen strike-through, Harbor Docker `reward = 0.0 -> 1.0`, winner ribbon flip), the camera glides directly onto that detail so every word is effortlessly readable even on a laptop screen.
3. **Pull-back reveals the takeaway (1.0x):** Every zoom-in ends with a deliberate zoom-out showing how the detail connects to the whole benchmark pipeline.
4. **Zero text slides or filler transitions:** Every frame shows the real ForgeBench UI or real Docker/Harbor terminal execution.

---

## Shot-by-Shot Camera Choreography (Exact Zoom & Pan Plan)

| Shot | Time | Screen / Source | Camera Action (Scale & Focus) | On-Screen Action | Voiceover (Concise, Conversational) | Sound Cue |
|---|---|---|---|---|---|---|
| **01 Hook** | `0:00 - 0:12` | Forge UI: Step 1 (`Hand the bot a repo.`) | Start `1.0x` wide on warm paper canvas; gentle push-in `1.0x -> 1.35x` centered on `(52%, 54%)` (Forge bot + orange `Forge it` pill) | Forge bot bobs with `feed me a repo!`. Cursor pastes `github.com/pallets/click` and clicks orange `Forge it`. | "Most coding benchmarks are hand-written once and leak in months. With ForgeBench, you hand the bot one pinned commit of pallets/click, and it builds the entire Harbor benchmark for you." | Crisp click on `Forge it` |
| **02 Visor Dive** | `0:12 - 0:28` | Forge UI: Step 2 (`Open`) -> Step 3 (`Read`) | Window opens at `1.0x`; at `0:16` smooth zoom-in `1.0x -> 2.05x` onto `(48%, 56%)` (orange visor beam + scan bar + file checkmarks); gentle downward pan `(48%, 52%) -> (48%, 64%)` following the scan bar | Browser window pops open at pinned commit `cf19179`. Orange visor beam sweeps across `pallets/click` files as navy checkmarks rise one by one. | "First, it pins the exact 40-character release commit and maps every module, public symbol, and test edge with our Python AST graph so tasks target distinct subsystems." | Soft low scan pulse |
| **03 Live Authoring** | `0:28 - 0:46` | Forge UI: Step 4 (`Write`) | Pull back `2.05x -> 1.0x` as dark ink code editor snaps open; at `0:33` zoom-in `1.0x -> 1.85x` onto `(44%, 52%)` following the blinking orange typing caret | Forge bot eyes scan left and right while typing requirement headers (`R01..R05`) and behavioral pytest functions live into the dark ink editor. | "Three isolated roles take over. The Architect writes a brand-new feature spec that does not exist upstream, an Engineer writes a minimal patch, and an independent QA author writes tests without ever seeing the patch." | Subtle mechanical key ticks |
| **04 Teacher Pen Track** | `0:46 - 1:06` | Forge UI: Step 5 (`Grade`) -> `Report card` (Model B) | At `0:46` pull out to `1.0x` as Teacher bot arrives and round `CORRECT` stamp lands. Cut to `Report card` (`Model B`) at `1.0x`; at `0:52` zoom-in `1.0x -> 2.25x` onto `(36%, 48%)`, then pan down to `(36%, 68%)` following each orange strike-through; at `1:00` whip-pan right to `(78%, 64%)` onto `3 cuts` and the slamming `WORKS, TRIM IT` stamp | Teacher strikes out `PromoValidatorFactory`, redundant comment, and duplicate check; wavy orange underline appears under `3 cuts`; stamp slams down. | "Passing tests is not enough. Our Teacher grades every line against 32 static, AST, and token-minimality rules. Bloated code that passes gets marked 'works, trim it', while hardcoded shortcuts fail hidden tests and are never graded for cleanliness." | Pen stroke swoosh + stamp thud |
| **05 Harbor Docker Proof** | `1:06 - 1:36` | Split Screen: Left 42% ForgeBench task tree (`hackathon/tasks/`), Right 58% Live macOS Terminal running Harbor v0.25.0 | Start `1.0x` split view showing all 5 `pallets/click` Harbor folders (`task.toml`, `instruction.md`, `environment/Dockerfile`, `solution/solve.sh`, `tests/test.sh`). At `1:14` zoom-in `1.0x -> 2.3x` onto terminal `harbor run -a nop` output showing `reward = 0.0` (0/N feature pass, 100% regressions pass). At `1:24` pan down to `harbor run -a oracle` showing `reward = 1.0` (all feature + regression tests pass in Docker). | Live Harbor v0.25.0 container runs inside Docker (`python:3.12-slim`), proving exact `nop = 0.0` and `oracle = 1.0` across all 5 distinct `pallets/click` tasks. | "Every task exports directly to Harbor 0.25 with a reproducible Dockerfile and SWE-bench fail-to-pass manifests. Inside isolated Docker containers, baseline nop scores exactly zero while the oracle reference scores one point zero across all five features." | Subtle terminal confirm chime |
| **06 Mutation Counterexample Proof** | `1:36 - 1:54` | Control plane (`Benchmark Library` Harbor inspector + `validation_summary.csv`) | Pull out `2.3x -> 1.0x`; zoom-in `1.0x -> 2.0x` onto `(56%, 54%)` showing Docker-isolated AST structural mutants (`is -> is not`, `== -> !=`, `or -> and`, `return None`) with `17/20` feature-only kills (`85%`; v1: `16/20`), `20/20` with packaged and full-Click regressions (`100%`; v1: `18/20` pkg, `19/20` full), and `5/5 PASS` clean-code quality (mean `100.0`; v1: `4 PASS / 1 REVIEW`, `97.5`) | Shows ForgeBench deliberately mutating each reference patch inside `docker_vm_isolated` containers and auditing clean-code quality across all 5 Harbor packages (from 18 total proposals, 13 rejected, 27 feature tests; v1: 26). | "To prove the tests are genuinely strong, our Docker-isolated mutation engine injects deliberate AST faults into every reference patch, killing 17 of 20 structural mutants with feature tests alone and all 20 of 20 with packaged regressions, while all five tasks score 100 on our 32-rule clean-code audit." | Crisp tick per killed mutant |
| **07 The Ribbon Flip (Climax)** | `1:54 - 2:16` | `The class` UI (`Does it work?` -> `Is it clean?`) | Start `1.0x` as all four 3D isometric navy pillars rise smoothly from the floor line. At `2:00` zoom-in `1.0x -> 1.75x` on `(22%, 44%)` (Model A with orange `1` winner ribbon at `92%`). Pull back to `1.0x` as cursor clicks `Is it clean?`. Smooth pan to `(56%, 44%)` at `1.85x` as pillars morph height and the orange `1` ribbon pops onto Model C (`90%`). | Pillars animate smoothly in place; Teacher bubble flips from `who passed my hidden tests?` to `and who wrote it neatly?`; winner ribbon jumps from Model A to Model C. | "When we compare models across the class, ranking by passing tests crowns one winner. Toggle to clean code, and the leaderboard flips. Real-world evaluation on four Gemini and Gemma models showed the exact same divergence." | Warm ribbon pop chime |
| **08 Close & Reproducibility** | `2:16 - 2:30` | Zoom-out from `The class` -> clean end card matching ForgeBench paper/navy/orange palette | Smooth pull-back `1.85x -> 1.0x`, cross-dissolve (0.4s) to clean end slate showing `forgebench` cube, 3 CLI commands (`forge harbor generate`, `harbor run -a nop`, `harbor run -a oracle`), and Team `PunjabiAgye oye` / `Diya Narula`. | Clean hold for judges to read CLI commands and validation summary (`5/18 Harbor-validated`, `13 rejected`, `27 feature tests`, `nop 0.0 / oracle 1.0`, `17/20 feature-only & 20/20 packaged-reg AST kills`, `5/5 CQ PASS`). | "ForgeBench: automated Harbor task creation, Docker verification, mutation strength, and clean-code grading in one repeatable pipeline." | Clean gentle finish |

---

## Automated Rendering Recipe (Ready to Execute Once Final Polish Is Complete)

We can render this exact 1080p60 video programmatically without manual video editing using tools already installed on this machine (`Playwright` + `ffmpeg`):

1. **High-DPI Capture (`2880x1800`, 60fps):**
   - Launch ForgeBench SPA + live FastAPI server on localhost.
   - Drive each UI scene deterministically with Playwright (`record_video_size={"width": 1920, "height": 1080}` or PNG frame sequence at 2x Retina for razor-sharp `2.3x` zoom-ins without pixelation).
   - Record the real `harbor run -a nop` and `harbor run -a oracle` terminal segment using clean terminal capture (or styled HTML terminal replay of the verified raw Harbor trial logs so font sharpness matches the UI).
2. **Scripted Virtual Camera (`FFmpeg` filtergraph):**
   - Apply smooth cosine-eased `crop` + `scale=1920:1080:flags=lanczos` keyframes per shot (converting each `(scale, cx, cy)` keyframe in the table above into an exact animated crop rectangle over the 2x Retina canvas).
   - Splice shots with clean 0.25s cuts or 0.4s cross-dissolves (`xfade`).
3. **Audio Track:**
   - Synthesize subtle non-distracting UI Foley cues (click, pen stroke, stamp thud, ribbon chime) with Python/NumPy WAV generation + mix clean recorded voiceover narration (`-af loudnorm`).
4. **Output Verification:**
   - Inspect extracted keyframes from the final MP4 at `0:18`, `0:56`, `1:18`, `1:45`, and `2:06` to confirm zero blurry text and perfect zoom centering before submission.
