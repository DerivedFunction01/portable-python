# Windows Test

A self-contained test brief for a reader on a Windows machine with no Python installed on Windows itself (Python inside WSL does not count and must not be used). The reader needs a terminal: PowerShell, or Git Bash. Run one variant, then report.

## Preconditions to confirm first

In PowerShell:

```powershell
where.exe python
py --version
```

Both are expected to find nothing or fail. If a Windows Python is already installed, say so in the report and continue anyway; the install must not use it.

## Variant A: PowerShell

```powershell
cd $env:USERPROFILE\Downloads
$null = New-Item -ItemType Directory -Force pp-test
cd pp-test
Invoke-WebRequest https://huggingface.co/buckets/DerivedFunction1/portable-python/resolve/consumer/bootstrap.ps1 -OutFile bootstrap.ps1
Invoke-WebRequest https://huggingface.co/buckets/DerivedFunction1/portable-python/resolve/consumer/runner.py -OutFile runner.py
powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1 -Bucket hf://buckets/DerivedFunction1/portable-python/core/windows-x86_64/py312 -Root $env:LOCALAPPDATA\portable-python-test -SmokeImport packaging
& $env:LOCALAPPDATA\portable-python-test\bin\run.ps1 -c "import sys, packaging; print(sys.version); print(packaging.__version__)"
```

## Variant B: Git Bash

Git Bash detects as Windows and installs the Windows runtime from the Windows prefix.

```sh
cd $HOME/Downloads && mkdir -p pp-test && cd pp-test
curl -LO https://huggingface.co/buckets/DerivedFunction1/portable-python/resolve/consumer/bootstrap.sh
curl -LO https://huggingface.co/buckets/DerivedFunction1/portable-python/resolve/consumer/runner.py
bash bootstrap.sh --bucket hf://buckets/DerivedFunction1/portable-python/core/windows-x86_64/py312 --root $HOME/portable-python-test --smoke-import packaging
PY=$(find $HOME/portable-python-test/instances -name python.exe -print -quit)
"$PY" -c "import sys, packaging; print(sys.version); print(packaging.__version__)"
```

## Pass criteria

- The bootstrap exits cleanly and prints the install JSON with `"smoke": "24.2"`.
- The launcher prints a Python 3.12.8 version line and `24.2`.
- Nothing was installed globally: no PATH change, no admin prompt.

## Report

State which variant ran, the precondition results, the full bootstrap output, the launcher output, and any error verbatim. A failure is a valid result: report where it stopped and the exact error text.
