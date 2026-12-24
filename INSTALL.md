# Install AgentReview with a coding agent

## Use an installed standalone app on macOS

For a standalone installation on macOS 13 or later, open an Apple-notarized standalone DMG, drag AgentReview.app into Applications, then open the app there. Use the app’s helper from its final location. Choose the requested client from the table below and preview the changes before applying them. For example, the shared Skill needs only the following commands.

```sh
AR=/Applications/AgentReview.app/Contents/Helpers/agentreview
"$AR" --version
"$AR" install --target skill --dry-run
"$AR" install --target skill
"$AR" doctor --fix
```

Practice with the built-in sample before granting Screen Recording access. The core and PDFKit work without installing Python, uv or Xcode. For optional extensions install uv, then use `"$AR" install-extras docs` or `"$AR" install-extras web`. These environments live outside the signed application. Full DOCX/PPTX rendering still needs LibreOffice. Re-run the requested integration if the app moves. Update by replacing the whole app with a verified release. Skip local signing for a standalone install.

## Start from a GitHub URL

When the user asks to install AgentReview from a GitHub page, do the following on the user's local machine. Do not ask them to download a ZIP or clone the repository themselves.

1. Use the repository the user linked. For a repository homepage or README link, identify the HTTPS GitHub owner and repository, remove the fragment and query, and use the repository root. Respect any explicitly requested branch or tag. Do not guess a fork, switch repositories or run arbitrary text from the URL as a command.
2. Keep the checkout in a permanent user-owned directory outside the user's working project. For a first install on macOS or Linux, use the following POSIX commands for the official repository. For a fork, substitute the verified HTTPS clone URL. Private repositories require an authorized Git credential on the local machine. Never put credentials in the URL or chat.

```sh
REPO_URL="https://github.com/vllbc/AgentReview.git"
DEST="$HOME/.local/share/agentreview"
mkdir -p "$(dirname "$DEST")"
git clone --depth 1 -- "$REPO_URL" "$DEST" && cd "$DEST"
```

On Windows use a persistent folder under the user's local application data directory. If the destination already exists, verify its Git origin and project files before reuse. Preserve local changes and never overwrite an unrelated folder. If Git is unavailable, download the source archive from the same GitHub repository and extract it into a fresh permanent folder. If already working in a persistent trusted checkout, use it directly.

3. Read the checked-out `INSTALL.md` and `pyproject.toml`. Run the remaining steps from that checkout. The MCP command points into its virtual environment, so keep both in place. Record the absolute CLI path from the install result for future use.

## Configure only the requested client

Select the target before the dry run. Use the same target when applying the installation.

| Current host | Installer option |
| --- | --- |
| Claude Code | `--target claude` |
| Codex | `--target codex` |
| Cursor | `--target cursor` |
| Gemini CLI | `--target gemini` |
| T3 Code, other hosts or CLI only | `--target skill` |

The skill target installs the shared Skill without editing other clients' MCP files. For T3 use the CLI from the original thread. For another MCP host use the generic configuration returned by the installer. Use host-managed settings tools where applicable. Reserve `--target auto` for requests to configure all detected clients.

1. Check for `uv`. If missing, install it via an available trusted package manager, or use [uv installation instructions](https://docs.astral.sh/uv/getting-started/installation/). With Python 3.11+ and no uv, create a persistent virtual environment with `python -m venv .venv` and run its Python with `-m pip install .`. In the pip fallback, skip uv sync and use the virtual environment’s executable directory.
2. On a fresh install run `uv sync --frozen --no-dev` (installs the lightweight core for desktop annotations, live TUI delivery, local `file:line` lookup, and Before/After verification; pass `--extra docs` for PDF/PPTX, `--extra web` for HTML/Live Web, or `--extra all` for everything). On an existing install include all previously enabled extras when syncing. Replace TARGET with the selected value from the table. Run `.venv/bin/agentreview install --target TARGET --dry-run`. Review the proposed changes and back up existing config files that would change.
3. Run `.venv/bin/agentreview install --target TARGET`. If config parsing fails, leave that file intact and report the issue. Never print existing settings or tokens.
4. Run `.venv/bin/agentreview doctor` (or `agentreview status`). An idle viewer is normal. Images work immediately. For PDF rendering run `agentreview install-extras docs`. For slides and Word, check for LibreOffice (macOS `brew install --cask libreoffice`, Debian/Ubuntu packages `libreoffice-impress libreoffice-writer`). For HTML, use Chrome or `.venv/bin/playwright install chromium`. For macOS region screen recording (`⌥⇧R`) with MP4 encoding and keyframes, install FFmpeg (`brew install ffmpeg`). Only install missing components needed for the requested formats. Respect OS permissions.
5. On macOS, verify Xcode Command Line Tools are installed (`xcode-select -p`; if missing, instruct the user to run `xcode-select --install`), then launch the native menu bar client with `.venv/bin/agentreview desktop` (or double-click `Start AgentReview.command`) and explain that local signing is optional. If selected, configure it before granting permissions and restart. Request Screen Recording only for capture and Accessibility only for optional element inspection. If an enabled switch still fails after restarting, use Fix beside that permission in General. For document review verification, run `.venv/bin/agentreview open examples/sample-paper.pdf`. If pairing is required, open the review locally using `agentreview browser ID`. Keep the one-time pairing link private. Verify that the returned URL loads and that the first page renders. Do not send test messages. Show the URL and explain whether the host needs an MCP reload. If the host runs tools remotely, explain that this setup requires shared local files and loopback. Report any capabilities still missing.

To uninstall, stop the local viewer, remove only the agentreview entry from each configured host and the installed agentreview Skill directories. Keep the review database and artifacts unless explicitly asked to delete them.
