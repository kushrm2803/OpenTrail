# OpenTrail

OpenTrail is a local contribution assistant. Discover open-source projects, explore unfamiliar Python code, investigate GitHub issues and review proposed fixes with source citations. Inference runs locally without a paid API.

## Demo

<details>
<summary>Investigation</summary>

See the plan, activity log and cited findings for a saved PyJWT snapshot.

![OpenTrail investigation with a plan, activity log and cited report](docs/screenshots/investigation.png)

</details>

<details>
<summary>Repository discovery</summary>

Find and import repositories based on your language, experience and interests.

![OpenTrail repository recommendations alongside the search preferences](docs/screenshots/repository-discovery.png)

</details>

<details>
<summary>Architecture graph</summary>

Trace which indexed Python files use `jwt/algorithms.py` and which files it depends on.

![OpenTrail architecture graph centered on jwt/algorithms.py](docs/screenshots/architecture.png)

</details>

<details>
<summary>Repository onboarding</summary>

Read a short project overview with links to source documentation and setup commands.

![OpenTrail onboarding guide with project sources and setup commands](docs/screenshots/onboarding.png)

</details>

## How it works

1. **Discover a repository.** Find public GitHub projects and issues that match your preferences.
2. **Import a snapshot.** OpenTrail pins a commit, filters files, indexes Python definitions in SQLite, and uses NetworkX to map static relationships.
3. **Explore the code.** Browse files and dependencies, generate an onboarding guide from the repository docs, or search the snapshot. Hybrid search combines SQLite keyword results with BGE embeddings stored in Qdrant. The first vector search builds those embeddings locally.
4. **Investigate an issue.** Pick a GitHub issue or describe a failure. The repository MCP server reads pinned code and documentation, and the local Qwen model uses that evidence to report a probable cause or ask for clarification. LangGraph saves progress so you can resume.
5. **Review and export a fix.** When the evidence supports a fix, review the proposed changes file by file. Download the Git-compatible diff for your clone, or approve it for application to a separate copy. The bundled exercises also offer separately approved checks through the validation MCP server.

## Architecture and technologies

| Component | Role in OpenTrail |
| --- | --- |
| React, TypeScript, Vite, Tailwind CSS | Repository explorer, live progress, review and test selection |
| FastAPI | Local API and server-sent progress events |
| Python AST and NetworkX | Parse Python without importing it and build a static dependency graph |
| SQLite, FTS5 and LangGraph | Persist profiles, snapshots and checkpoints, search keywords and coordinate investigation, approval and bounded retries |
| BGE and local Qdrant | Embed Python sections and retrieve semantically similar code |
| Retrieval-augmented generation (RAG) | Ground answers in retrieved code and use related definitions and documentation during investigation |
| Model Context Protocol (MCP) | Give agents structured GitHub, repository and controlled validation tools |
| LangChain, Ollama and Qwen | Send bounded prompts to the local CPU model for planning, diagnosis and proposed edits |

## Installation and local setup

Use Windows x64, Miniconda with Python 3.12, Git, Node.js 22.14+ (22.x) and Ollama. Put Git, Node and the Ollama CLI on PATH. On a 16 GB laptop, allow at least 4.5 GiB of free RAM before generation and several GB of disk space for dependencies, models and snapshots.

In a Conda-enabled PowerShell, enter the repository’s **Code → HTTPS** URL when prompted.

```powershell
$repoUrl = Read-Host 'Repository HTTPS URL'
git clone -- $repoUrl OpenTrail
cd OpenTrail
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
conda create -n opentrail python=3.12 pip -y
conda activate opentrail
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r backend/requirements.txt
python -m pip check
cd frontend
npm.cmd ci
cd ..
```

Download the embedding model once from the repository root.

```powershell
python -c "from huggingface_hub import snapshot_download; snapshot_download('BAAI/bge-small-en-v1.5', revision='5c38ec7c405ec4b44b94cc5a9bb96e735b38267a', local_dir='models/bge-small-en-v1.5', allow_patterns=['*.json','*.txt','1_Pooling/*','model.safetensors'])"
```

SQLite tables are created on first use. The first semantic search indexes the selected snapshot. Public GitHub reads use unauthenticated requests and are subject to rate limits. No GitHub token or `.env` file is required.

## Configuration

Edit `.env` in the repository root to change local ports or service URLs. Both the backend and frontend fall back to the checked-in [.env.example](.env.example) defaults. Environment variables set in a terminal override the file for processes started from that terminal. Restart the affected services after changing settings.

| Settings | Purpose |
| --- | --- |
| `UVICORN_HOST`, `UVICORN_PORT` | FastAPI address used by the launcher, the Vite proxy and repository MCP |
| `OPENTRAIL_WEB_HOST`, `OPENTRAIL_WEB_PORT`, `OPENTRAIL_PREVIEW_PORT` | Vite development and preview addresses |
| `OLLAMA_HOST`, `OLLAMA_MODEL` | Local Ollama address and the model used for generation |
| `OPENTRAIL_GITHUB_API_URL` | GitHub REST API base URL |
| `OPENTRAIL_GITHUB_WEB_URL`, `OPENTRAIL_GITHUB_AVATAR_URL` | Public origins for repository links, clone URLs and avatars |

Commit `.env.example` to share defaults. Git ignores `.env`.

## Running OpenTrail

Open three PowerShell terminals in the repository root. Keep all three services running.

**1. Ollama.** Use the project port so the backend can find the model.

```powershell
conda activate opentrail
$env:OLLAMA_HOST = python -c "from backend.app.config import OLLAMA_HOST; print(OLLAMA_HOST)"
$env:OLLAMA_MODELS = "$PWD\workspace\models"
$env:OLLAMA_NO_CLOUD = '1'
$env:OLLAMA_MAX_LOADED_MODELS = '1'
$env:OLLAMA_NUM_PARALLEL = '1'
New-Item -ItemType Directory -Force $env:OLLAMA_MODELS | Out-Null
ollama serve
```

If you use the Windows standalone ZIP, extract it to `workspace/ollama/` and replace `ollama` in both terminals with `.\workspace\ollama\ollama.exe`.

**2. Backend.** Pull Qwen once after Ollama starts. On later starts you can omit the pull. Keep a single API worker for local Qdrant.

```powershell
conda activate opentrail
$env:OLLAMA_HOST = python -c "from backend.app.config import OLLAMA_HOST; print(OLLAMA_HOST)"
$model = python -c "from backend.app.config import OLLAMA_MODEL; print(OLLAMA_MODEL)"
ollama pull $model
ollama list
cd backend
python -m app.main
```

**3. Frontend.** Start Vite after the backend has started.

```powershell
cd frontend
npm.cmd run dev
```

Open the local URL printed by Vite. GitHub discovery and imports require internet access. The local exercise and saved investigations work offline.

## Basic usage

1. Set preferences under **Discover** and browse suggested issues.
2. Choose **Import repository**, then **Open explorer**.
3. Use **Files**, **Architecture** or **Ask & search** to trace a symbol. In **Onboarding**, select **Generate guide** for a project overview, key files and documented steps from forking through pull request review. The guide links to its sources, flags missing steps and is saved for that commit.
4. In **Investigations**, open an issue and choose **Investigate automatically**.
5. Check cited lines. If the report identifies a probable cause, choose **Propose a fix** and review the diff.
6. Approve the exact diff and apply it to a separate copy, or export it unverified. To try execution, choose **Explorer → Start local validation exercise**. Review and approve the selected checks separately.

## Scope and limitations

Discovery supports multiple languages, including C++. Source indexing and the architecture graph cover Python files (`.py` and `.pyi`). A C++ repository may show Python build scripts or tooling in the graph. Repositories without eligible Python files have no architecture graph.

Above 100,000 KB of GitHub-reported repository size, OpenTrail downloads a shallow, pinned Git snapshot and fetches only selected source and documentation blobs. The selection budget is 1,000 candidate files, 20 MiB combined and 256 KiB per file. Explorer and investigation reports identify partial coverage. If import indexing stops, retry from the last saved batch.

Keyword search is available after the import. The first semantic or hybrid search builds embeddings on the CPU in batches. A large snapshot can take several minutes. Completed vector batches are saved in Qdrant and reused on retry.

Static links can miss dynamic calls. CPU inference can take a minute or more, and the small local model can misinterpret evidence or propose incomplete fixes. Review every citation and edit. If a task pauses for memory, close other apps and retry from the saved investigation.

Drafts can edit up to three existing Python files, including tests, with one bounded replacement per file. File creation, deletion and renaming are unsupported. The complete approved patch goes into a separate copy under `workspace/validation/`. Automated execution is restricted to separately approved checks on trusted variants of the bundled exercises. Each correction requires fresh review, with at most two attempts after failure.

## Apply an exported patch

The investigation downloads one standard Git-compatible `.diff` with every proposed change. The download and report show the base commit and verification status. GitHub issues use names such as `pallets-markupsafe-issue-523-fix.diff`. A manually described issue uses a short description in place of the issue number.

1. Open a terminal **inside your local clone of the target repository**. Check for unrelated changes with `git status --short`. Start from the base commit shown in OpenTrail and create a branch with `git switch -c markupsafe-fix`.
2. Save the download at the root of that clone and use its exact filename. OpenTrail shows copyable commands for your patch. For the example above, run these commands in order. Continue only if the check succeeds.

   ```powershell
   git apply --check -- "pallets-markupsafe-issue-523-fix.diff"
   git apply -- "pallets-markupsafe-issue-523-fix.diff"
   git diff --stat
   git diff --check
   git diff
   ```

3. Run the tests listed in the project’s contribution guide. Stage only the reviewed files, commit them, and push the branch to your fork. Open a pull request to the original repository on GitHub and include the issue, what changed and the tests you ran. Use the pull request discussion to respond to review. OpenTrail keeps GitHub access read-only.

## Development checks

- From `backend` in the `opentrail` Conda environment, run `python -m pytest -q`.
- From `frontend`, run `npm.cmd run build` to type-check the frontend and build the production bundle.

## Project structure

```text
backend/
  app/main.py             FastAPI entry point
  app/agents/             LangGraph workflows and review
  app/mcp_servers/        GitHub, repository and validation tools
  app/ingestion/          Snapshot import and Python parsing
  app/rag/                Search and grounded answers
  tests/                  Backend checks
frontend/src/main.tsx     React entry point
scripts/                  CPU inference benchmark
```
