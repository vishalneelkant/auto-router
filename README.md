# Copilot Router

Copilot Router is a GitHub Copilot CLI plugin MVP that reduces large direct file reads. It blocks full-file `view` requests above 350 lines, guides Copilot to the `bulk-reader` skill, and delegates bounded summaries to a nested authenticated Copilot CLI process.

## Requirements

- GitHub Copilot CLI 1.0.83 or later
- An authenticated Copilot CLI session:

```text
copilot login
```

- Python 3.10 or later
- PyYAML for `workers/resolver.py`:

```powershell
python -m pip install pyyaml
```

No `COPILOT_ROUTER_API_KEY` or `COPILOT_ROUTER_API_URL` is required. Model access is provided by the authenticated Copilot CLI.

## Plugin Layout

```text
copilot-router/
├── plugin.json
├── skills/
│   ├── bulk-reader/SKILL.md
│   └── bulk-writer/SKILL.md
├── com.github.copilot/hooks/hooks.json
├── scripts/
│   ├── bulk_read.sh
│   ├── bulk_write.sh
│   ├── bulk_read.ps1
│   ├── bulk_write.ps1
│   └── check_file_size.py
├── workers/
│   ├── profiles.yaml
│   └── resolver.py
└── tests/
```

Load the plugin for a local session:

```powershell
copilot --plugin-dir .\copilot-router
```

The hook is intentionally limited to the `view` tool. Small files and targeted line ranges are allowed. A full-file read above 350 lines is denied with recovery guidance.

## Delegated Reads

Unix/macOS:

```bash
bash ./copilot-router/scripts/bulk_read.sh \
  --question "Explain the request flow" \
  --paths src/service.py src/client.py
```

Windows PowerShell:

```powershell
.\copilot-router\scripts\bulk_read.ps1 `
  --question "Explain the request flow" `
  --paths src/service.py src/client.py
```

The script selects the `bulk-reader` logical profile. The resolver tries models in priority order from `workers/profiles.yaml` and invokes Copilot CLI with the selected model.

The resolver keeps each Copilot prompt below 7000 characters because the current CLI invocation passes the prompt as a command-line argument. Larger corpora are split into bounded chunks and summarized independently. Chunking supports large files but can increase worker token usage.

## Delegated Writes

Bulk-writer is for predictable, reference-based boilerplate only. It returns candidate content for review; it does not overwrite source files.

```powershell
.\copilot-router\scripts\bulk_write.ps1 `
  --question "Generate a test matching the reference style" `
  --paths tests\ExistingTest.java
```

Review generated output, apply it through the primary agent, and run the narrowest relevant test or compiler check. Do not use bulk-writer for debugging, security-sensitive code, migrations, deployments, or architectural decisions.

## Model Profiles

Profiles are logical capabilities, not provider credentials:

```yaml
profiles:
  bulk-reader:
    models:
      - id: fast
        model: <Copilot-supported-model>
        priority: 1
```

The model identifiers in `workers/profiles.yaml` must be accepted by the installed Copilot CLI and available to the authenticated account. You can override a profile for an experiment:

```powershell
$env:COPILOT_ROUTER_BULK_READER_MODEL = "<Copilot-supported-model>"
```

## Tests

Run the offline tests from the repository root:

```powershell
python -m unittest discover -s copilot-router\tests -p "test_*.py" -v
```

The tests mock Copilot subprocess execution. They do not consume Copilot quota or send source files to an external API.

## Limitations

- The nested worker is a second Copilot CLI process and may consume additional Copilot quota.
- The prompt-size limit is conservative because the current resolver uses `--prompt <text>`.
- Bulk-writer does not write candidate files automatically.
- Bash scripts require Bash or WSL on Windows; use the PowerShell wrappers on Windows.
- A live smoke test requires an existing Copilot login and confirmed model identifiers.

To disable the plugin, remove `--plugin-dir .\copilot-router` from the Copilot invocation or disable the installed plugin through Copilot CLI plugin management.
