# Setup on Windows 11 with VS Code

These steps were written for Windows but **tested only on Linux**. If something differs, note the exact error; the usual ones are listed at the end.

## 1. Install the tools

1. **Python 3.12** from [python.org](https://www.python.org/downloads/windows/). Keep the "py launcher" option selected.
2. **VS Code** from [code.visualstudio.com](https://code.visualstudio.com/), then its **Python** extension.
3. **Node.js 22 or newer** from [nodejs.org](https://nodejs.org/). Needed only to change the web interface or to build it after cloning from GitHub. The ZIP contains a built copy.

## 2. Open the project

1. Unzip to a short path without special characters, for example `C:\dev\resilienceai`. Avoid OneDrive folders, which can lock the database.
2. In VS Code choose **File > Open Folder** and select the folder that contains `pyproject.toml`.
3. Open **Terminal > New Terminal**. It should say PowerShell.

## 3. Create the Python environment

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements-tested.txt
python -m pip install -e ".[dev]"
```

If PowerShell refuses to run the activation script, allow it for this window only and try again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
```

In VS Code press **Ctrl+Shift+P**, choose **Python: Select Interpreter**, and pick the one in `.venv`.

## 4. Train the models

```powershell
resilienceai verify-data
resilienceai train
resilienceai train-phase2
```

Each training command takes about half a minute on the machine used for development.

## 5. Start the laboratory

```powershell
resilienceai serve
```

Open <http://127.0.0.1:8000>, go to **Experiment lab** and choose **Start session**. Stop the server with **Ctrl+C**.

A five-minute demonstration:

1. Start a session and wait one minute.
2. Tick **Gateway log outage** and choose **Apply faults**.
3. Open **Overview**. The gateway row turns red and one incident opens.
4. Choose **Restore telemetry**, wait 30 seconds, then set **Missing fields** to 50%.
5. In **Investigation**, open a decision and explain it before revealing the truth.

## 6. Run the tests

```powershell
pytest
cd frontend
npm ci
npm test
cd ..
```

Run Python commands from the project folder. They look for `config\` and `data\` there.

## 7. Change the web interface

Keep `resilienceai serve` running. In a second terminal:

```powershell
cd frontend
npm ci
npm run dev
```

Open the address it prints (normally <http://localhost:5173>). Run `npm run build` when finished, then restart the server.

## Common problems

| Message | What to do |
|---|---|
| `resilienceai` is not recognized | Activate the environment again (step 3) |
| Config file not found | Go to the folder that contains `pyproject.toml` |
| No Phase 2 model at models\phase2.joblib | Run both training commands (step 4) |
| Address already in use | Another program uses port 8000: `resilienceai serve --port 8010` |
| Page shows `{"detail":"Not Found"}` | The interface has not been built (step 7, `npm run build`) |
| Database is locked | Stop other running copies; move the project out of OneDrive |
| Windows Firewall asks for access | Not needed. The server uses only this computer, so you can cancel |
