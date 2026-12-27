# PLE Baseline

This is a standalone starter harness for the Physical-Engineering's Last Exam
(PLE). It adapts the repository's `custom-openai` reference agent to the
competition entry layout:

- `submission.yaml` currently selects `google-cloud/gemini-3.1-pro-preview`.
- `serve.py` starts the PLE WebSocket protocol handler.
- `harness.py` contains the tool-using agent loop.
- `harness_tools/` groups tool definitions and dispatch by discipline while
  preserving the ordered tool interface exposed to the model.
- `taskbridge.py` implements the task-side protocol and tool bridge.

The harness is intended as a general-purpose baseline. Optional engineering
checks cover limited steel-beam,
flexible- and semi-rigid diaphragm, pier-spring, wind-load, settlement, fill-compaction, interval-load, equipment-list, Screen D/prior-memo, power/data dependency and operation-specific readiness reviews, and limited cable
calculations and candidate comparisons, including bounded joint
interior-raceway and shared-thermal selection, a partial cable-pulling screen,
and partial device-takeoff
aggregation and assembly pricing. Their limitations
are part of their documented scope.
Civil tools also include a partial confined-water uplift screen for a
caller-supplied excavation plug; it does not verify groundwater control,
shoring, or excavation safety.
Structural tools also provide partial panel-connection batch reports and review
workbooks using supplied diaphragm reactions, and one-story seismic weight
and force-term calculations from supplied coefficients. A jointed precast
wall segment tool provides partial elastic unit responses, and an envelope
screen compares supplied model results with supplied capacities. These are
not complete designs.
An IFC roof-cell review conservatively flags opening contacts and partial
perimeter cells. A project-specific single-face snow-drift screen is also
available, together with a rectangular roof-cell drift envelope for supplied
obstructions and parapets. None performs deck design.
The NORDECK B-36 candidate screen compares selected uniform-load gravity and
uplift checks and accepts separately sourced diaphragm shear demands; it does
not generate a lateral model or establish a complete design.
A separate rectangular pure-shear panel model supports explicit framing,
springs and area or edge loading, with an optional opening-geometry conflict
screen and independent framing nodes inside disabled panels. It requires
independently reviewed inputs and does not establish a complete design.
The civil tools also include a rectangular site IFC4 generator, partial
phased site reviews, an IFC-to-layout comparison, and partial
source-backed frame programme and temporary-works reviews, plus a candidate
frame schedule generator. They do not establish overall site feasibility or
approve construction.
The mechanical tools include a partial cooling-system life-cycle cost ledger,
federal present-value factors, an electric EIR chiller point calculator, and
tower point and coupled annual scenario calculators, with optional loss-factor
and saturated-exit water-use estimates. A partial federal cost comparison
combines annual results, supplied tariffs and published factors; a partial
limit check compares water and electrical results with supplied limits. They do not model all
plant systems, size equipment, or determine project compliance.

## Folder map

- The repository root contains the PLE entry point, protocol bridge, model
  configuration, and dependencies.
- `engineering/structural/`, `engineering/civil/`, `engineering/electrical/`
  and `engineering/mechanical/` group implemented calculators by capability;
  their README files define supported scope and limitations.
- `tests/structural/`, `tests/civil/`, `tests/electrical/` and
  `tests/mechanical/` contain calculation and harness-tool tests.
- `engineering/common/` contains shared validation and federal economic
  factor utilities, a source-referenced Word draft tool, cross-discipline
  source-claim and package reviews, and a
  partial IFC schema and bounding-box candidate screen. Drawing-review tools
  reconcile selected PDF annotations and trace caller-reviewed view references;
  neither establishes drawing-reference completeness or comment validity.
- `engineering/common/visual_geometry/` groups the shared image preparation,
  drawing observation/review and IFC geometry implementations. Discipline-specific
  geometry and routing checks remain in their discipline folders.
- `harness_tools/` contains common and discipline-specific tool schemas and
  dispatch; register new tool names in its ordered registry.
- The PLE benchmark/toolkit checkout is separate from this submission folder.

## Engineering tools

`review_design_workflow` provides a shared source-hashed requirement/case
ledger and feasibility-before-cost gate. Missing hard-requirement cases, unverified model
checks or unreviewed deliverables cannot become a passing candidate.
It coordinates independently reviewed evidence; it does not turn the
limited-scope calculators into complete or certified engineering designs.

The discipline folders organize optional, deterministic checks. Only tools
that have been implemented and tested should be described as supported; other
discipline folders remain planned.
Harness tool names are unchanged by the capability grouping. Direct Python
imports must use the new module paths.
The former `engineering.common` drawing and IFC module imports remain available
as compatibility aliases.

`view_image` sends a PDF page, DXF layout, PNG or JPEG from the task container to the configured
multimodal model, either as an overview or a selected source-pixel crop
`[left, top, right, bottom]`. The model can inspect at most four images per
tool-call turn. Optional `zoom` 2 to 4 enlarges an explicitly selected crop;
its output must fit within 1800 pixels per side. Resampling cannot recover
missing detail. Images are otherwise resized to at most 1800 pixels per side, and source
and prepared-image limits apply. The image is supplied on the next model turn
and removed from subsequent context; it can be opened again when needed.
The output includes the source SHA-256, source dimensions and crop bounds.
PDF crops use page pixels at 200 dpi, are redrawn rather than enlarged when zoomed,
and come with the page's stored text lines and their positions. Lines that touch the
crop are returned whole, so a value is not cut at its edge. Stored text can omit
symbols or be hidden on the sheet, and scanned pages have none. An optional
`second_reading` question is answered by a fresh call to the same model that sees
only that view; agreement does not prove a reading is right.

The viewer can also mark up the view it sends:

- `grid` labels positions in source pixels.
- `find_like_px` numbers symbols that match one framed example. Areas up to 6 million
  pixels are also searched every 15 degrees, at 0.7 to 1.45 times the size and mirrored;
  those matches are always listed as possible. It is a candidate list, not a count:
  covered symbols can be missed, and look-alikes match.
- `marks_px` numbers the agent's own points, to check a count for gaps and repeats.
- `trace_from` follows stored PDF or DXF line work of one style from a point, joining
  ends that touch and keeping mere crossings apart, and lists its ends, drawn length
  and nearby text. It jumps breaks of up to 60 pixels where the line carries straight
  on, and reports each one; `trace_gap_px` allows others. Without stored lines it looks
  for straight lines in the image, in 15-degree steps, which is less exact.

On DXF files and sheets of 12 inches or more, a view also lists identical small shapes
counted from the file, and DXF pages list their inserted blocks. If the agent viewed
such sheets but never counted symbols or traced a line, it is asked once before
finishing to check any result that depends on them.

DXF layouts are drawn as pages with substituted fonts; their text comes from the
file. Views without stored text are enlarged and read by Tesseract in four directions
when the task container has it. Crops with numbers or doubtful text also get a second
reading automatically, at most 40 times per agent, and numbers found by only one of the
two readings are listed. These aids reduce misreadings; they do not
verify a drawing.
Visual interpretation and source applicability still need independent
verification; this is not an OCR or drawing-completeness guarantee. The model
endpoint must support image input, and image processing may increase usage cost.

When a file read reports that a path does not exist, the harness searches
common task folders for an exact filename match and reports candidates to the
agent. Text reads report invalid UTF-8 rather than silently replacing bytes;
the agent must determine the correct encoding before using such content.
File writes and edits reject non-boolean `append` and `replace_all` values
before modifying a file.
Before accepting a final answer, it also searches for output filenames
explicitly introduced by an output verb and “named”, “called”, or “as” in a
simple task instruction, as “saved as”, written to a quoted path, or listed under
a deliverables heading. A relative path is also accepted below a project folder
when exactly one file matches it. Identified `.docx` files are also checked for a
readable Word package and basic required XML parts. When that wording gives an
explicit `.docx` path, it checks that exact location instead of accepting a
same-named file elsewhere. If an identified file is
missing or invalid, the agent has two chances to correct it, and up to six while
the reported issues keep changing and at least ten minutes remain; unresolved
checks and time-limit summaries are marked unverified. These bounded checks
also check that explicitly named non-Word output paths introduced with
`named`, `called`, or `as` contain a nonempty regular file at that exact
location. Named `.xlsx`, `.dxf`, `.pdf`, `.json` and `.ifc` files are then opened
with the same parsers as ZIP members, described below. A filename without a path is
reported only when no copy found in the task folders opens.
The checks also recognize certain directly requested, quoted `output/*.zip` paths and
check the exact path for a nonempty readable ZIP with valid member CRCs.
Archives over 10,000 entries or 512 MiB uncompressed are unverified, as are
checks that time out. ZIP completion checks also open `.xlsx`, `.dxf`, `.pdf`
and `.json` members with real parsers, and report unreadable files, empty files
(including `.csv`) and workbook cells holding errors such as `#REF!`; `#N/A` is
allowed. IFC4 members up to 5 MB get EXPRESS validation; larger models and other
IFC versions are logged as not checked. This format check is logged and skipped when the ZIP cannot be
transferred (10 MB limit), a parser fails unexpectedly, or little time remains.
Where the project has a `templates/` folder, members are also compared with the
matching `name`, `name_template` or `name.schema.json` file. Missing sheets,
row-1 columns or top-level JSON fields are reported; extras are allowed, and
ambiguous matches are skipped. These checks do not verify required members or
content; use `review_submission_package` for an explicit contract. All these checks remain structural, not
engineering verification. Filename-only checks do not
confirm the required location. These checks do not cover every way a task can
specify a deliverable.
For a narrowly recognized standalone `output/*.py` IFC4 generator contract
listed under a deliverables or output heading and writing to `sys.argv[1]`,
completion also runs the script once in the task
container with a temporary working directory and output path. It checks IFC4
EXPRESS rules and reports elements with unresolved spatial containment for
review. This executes the generated code with the task container's permissions;
the temporary directory is **not a security sandbox**, and code can still
access or alter other paths available to it. Cleanup is attempted, but cannot
be guaranteed if the task session terminates. The generator process is capped
at 300 seconds; its child processes are not guaranteed to be terminated. The
check reserves time for execution, transfer and cleanup and respects the session
execution limit, so its actual budget may be shorter. Timeouts and IFCs larger
than 9 MB are unverified. This check does not establish
route connectivity, drawing entry locations, clash freedom, completeness or
compliance; review those separately against the final model and source drawings.
For requested external actions, the agent is instructed to inspect service
responses and report failures, but completion checks do not independently
verify that an OpenProject work package was created.
For a deeper, explicitly configured file-and-format review, the agent can
invoke `review_submission_package`; see `engineering/common/README.md`.
It can also be used manually for other tasks; it does not establish engineering
adequacy.

In tasks of an hour or more, the harness also checks the saved deliverables after
35% and 70% of the time and shortly before the end, and reminds the agent to save
a complete version if any is missing or invalid.

Before accepting an answer, the same model reviews the deliverables once in a
fresh conversation that has the task and the summary but not the agent's working.
It has only `bash`, `read_file` and `view_image`, at most 40 steps and 25 minutes, and
is skipped without a deadline or when little time or few tokens remain. It is told
to work read-only, but its shell does not enforce that. The agent must confirm each
reported point against the source before changing anything. The review can miss
errors or be wrong; it is not engineering verification.

Rate limits, server errors and dropped connections are retried with increasing,
slightly random waits, honouring `Retry-After` up to five minutes. With a deadline,
retries continue through an outage of up to an hour while time remains. The harness
counts reported tokens, logs the total, and wraps up at 90 million, below the
100 million per-task limit.

While a model request is running, the harness logs its start and an elapsed-time
heartbeat every 60 seconds. A heartbeat confirms only that the request has not
completed; it does not prove that the model is making progress. Runtime
diagnostic logs omit tool arguments, task-derived paths, and exception messages;
error categories and status codes are retained where available.

Each future calculator should document its supported scope, required inputs
and units, assumptions, and checks it does not perform. The harness must be
able to complete tasks without calling an engineering calculator.

### Automatic self-checks

At the start, the harness reads common project files (up to 400 files, 150 MB and four
minutes) and gives the agent a short list of apparent document versions, status words
such as "draft", and statements that one document replaces another. It also lists the names
that current project tables give to walls, equipment, sheets and similar items, with
statements about naming and required rows. It does not decide which document governs.

Before the first answer is accepted, `engineering/common/self_check/` compares the
finished files with each other and with the project files, and any points are sent back
once. The final reviewer receives what is still raised. The checks cover:

- values that differ between tables listing the same items, in deliverables or sources.
  Tables are matched by the items they contain, so headings, units and direction may
  differ, and a file for one item is compared with a table of all items;
- names that differ from the same kind of name in another sheet or in the project's tables,
  such as `Pump-A` where the project has `P-1A` and `P-1B`;
- stated maxima, minima and totals that the related column does not support, and
  sentences that contradict a table;
- arithmetic written out in reports, which is recalculated, and report numbers that no
  project file, other deliverable or shown arithmetic explains;
- combinations missing from a nearly complete table, gaps in numbering, and items that a
  source lists but the deliverable does not;
- spreadsheet formulas without saved results, typed numbers among formulas, formulas
  that break their column's pattern, wrong typed totals, text numbers and mixed units;
- in the general mode, open checklist items and rows listed in
  `/tmp/required_rows.json` that are missing, extra, repeated or named differently.

In the general mode the agent can also call `check_deliverables` at any time. These are
text and number comparisons that can miss errors and raise harmless points; they do not
verify the engineering.

### Tool guides

The `engineering/<discipline>/README.md` guides are part of the harness, not the
task container. When the agent opens one with `read_file`, the harness returns an
index, or one section for `README.md#<tool name or heading>`. A file at the same
path in the task container takes precedence. Rejected tool inputs name the guide.

### Full and general modes

`HARNESS_MODE` in `submission.yaml` selects how the agent is instructed; the
submission uses `general`. `full`, which applies when the variable is unset, sends
all guidance and offered tools on every request. `general` sends shorter
discipline-neutral instructions with only the basic and shared review tools; the
agent looks up specialist tools with `find_engineering_tools`
and runs them with `run_engineering_tool`. It is also asked to save a requirements
checklist at `/tmp/requirements_checklist.md`, is reminded once if it has not, sees
it again when older context is replaced by notes, and the final reviewer goes
through it. Neither mode recognizes particular tasks. Which one scores better has
not been measured.

## Validate

The submission configuration installs Python 3.12. The civil site review
requires Shapely and IfcOpenShell; the existing local Python 3.15 environment
may not support their installation. For local testing, use a separate Python 3.12 virtual
environment and install `requirements.txt` there rather than replacing an
existing environment.

For example, if `.venv-py312` does not already exist:

```sh
uv venv --python 3.12 .venv-py312
uv pip install --python .venv-py312/bin/python -r requirements.txt
```

In VS Code, select `.venv-py312/bin/python` as the Python interpreter for this
workspace. The submission creates its own separate environment.

From the root of the PLE repository, run:

```bash
uv run python -m kit check ../ple-submission --env-file local.env
uv run python eval/run.py ../ple-submission --env-file local.env
uv run python -m kit artifacts ../ple-submission
```

The first run also requires Docker Desktop, Harbor 0.20.0 with `websockets`,
access to the gated PLE dataset, and model and judge endpoints. See the PLE
repository's `eval/README.md` for setup and cost details. `artifacts/` must be
generated by `eval/run.py`; do not create placeholder artifacts. Before
submission, record the evaluated model and judge setup and commit the generated,
unpacked artifacts directory.

For local runs with the selected Google Cloud model, configure
`MODEL_PROXY_URL` and `MODEL_PROXY_KEY` outside this entry, for example in an
ignored `local.env` at the root of the PLE repository. Before submission,
confirm `model_api` is currently approved and that the model used to generate
artifacts is documented in your writeup.
