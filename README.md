# Teach — code walkthroughs in Neovim

Tested on macOS with OMP 19.8.15 and Neovim 0.12.4. Put `nvim` on your `PATH` and enable skills and `skills.enableSkillCommands` in OMP. No build is required.

## Install from a clone

From the repository root:

```sh
cd omp-teach
sh install.sh
```

Run `/reload` in OMP or open a new session. The installer links the skill, extension, and Lua module to files in this checkout. Do not move the checkout after installation. If Teach is already installed from a different directory, run `sh install.sh remove` there first. The installer does not replace files it did not install.

## Start a walkthrough

Run `omp` from the project root. Enter `/skill:teach How does an authentication request go from entry point to response?` or use `/skill:teach` on its own if the conversation already has a topic. To try the example, run `cd example && omp` from `omp-teach`, then enter `/skill:teach Trace login from reading the email through password verification to the 200 response. Show what triggers a 401 separately.`

The walkthrough uses the language of your request. Typed follow-ups can switch languages; quick prompts and nested walkthroughs keep the current step's language.

If `$NVIM` is set, Teach uses that instance. Otherwise, on macOS, it looks for Neovim instances owned by the current user that have a UI and a local Unix socket. If it finds one, it opens the walkthrough there. If it finds several, it uses an instance only if exactly one has a working directory that matches the OMP session root. If there is no unambiguous choice, Teach opens a new Neovim in an Orca terminal tab when OMP is running in one, or in the macOS default terminal otherwise. To make Ghostty the default, choose **Set Ghostty as Default Terminal App** in Ghostty. If the terminal asks for confirmation, confirm the launch there.

To select an instance explicitly, run `NVIM=/path/to/socket omp`. Get the socket address in Neovim with `:echo v:servername`. If the editor does not open, run the command shown by OMP in another terminal without closing OMP. Use `/teach-stop` to cancel from OMP.

## Neovim controls

| Panel key | Action |
|---|---|
| Enter / Backspace | Next / previous step. Enter on the last step finishes the walkthrough. |
| Tab | Open the step list and select a step with Enter. |
| m | Toggle the route sidebar on wide screens (120 columns or more). |
| ? | Ask a question or retry a failed one. Enter submits; Esc cancels. |
| s / d / e | Explain more simply / in more detail / with an example. |
| w / b | Why is it done this way? / What happens if this code is removed? |
| g | Walk through a call's implementation. To identify the call, place the cursor on it in the code window, then return to the panel. |
| f | Request a code change and update the walkthrough in place. |
| c | Focus the source window to browse the whole file with normal Neovim keys. `Ctrl-W j` returns to the panel. |
| r | Recheck the snippet after an error. |
| q | Close the entire walkthrough. |

In a nested route, Backspace on the first step or Enter on the last step returns to the parent step and its history. The source window shows the highlighted range with surrounding lines. The buttons above the explanation are clickable. Closing the tab stops the walkthrough.

Navigation is local. Questions, quick explanations, nested walkthroughs, and edit requests use the configured OMP model and count toward its usage limits. Questions and walkthroughs remain read-only. If the main OMP session is busy, retry the question after it finishes. Files must be local, no larger than 2 MiB, and accessible on the same filesystem as the editor.

Use **f Правка** to describe a change. A separate OMP agent edits and checks the files in the background; you can keep navigating and asking questions. Further requests run one at a time in the order submitted and keep the step you queued them from. If a project buffer becomes unsaved while a request is waiting, the queue pauses until you save or discard those buffer changes.

Teach applies each verified update without leaving your current step and reloads changed clean buffers even if `autoread` is off. Unsaved buffers are left untouched. Closing the walkthrough cancels the running edit and drops the queue without rolling back writes already made. If a change lands but the walkthrough cannot update, the old explanation is hidden. Use **f** to ask for a refresh without further edits.

## Save and resume in OMP

- `/teach-save` — create a snapshot of the open walkthrough, including the current step, nested routes, and successful answers. Wait for any active question to finish first.
- `/teach-list` — show snapshot IDs and topics for the current project.
- `/teach-resume` — open the latest snapshot. Use `/teach-resume ID` to open a specific one. Close the active walkthrough first. Teach rechecks the source files and locates moved snippets by content when there is a unique match.

Unless explicitly saved, the route exists only until you close it. Snapshots are stored by project root in `${XDG_STATE_HOME:-~/.local/state}/omp-teach/`. Only hashes of the source lines are stored. Topics, explanations, and conversations are stored in plain text and may include code excerpts. Do not use Teach to explore secrets.

## Run checks from the Teach directory

- `python3 test.py` — test the installer and a real Neovim interface with simulated answers (requires Python 3 and `msgpack`).
- `python3 test_omp.py` — test a real OMP session with a local test provider, without calling a model.
- `python3 test.py --live` — test a real OMP session with the configured model, without saving the session. This counts toward model usage limits. Use `--config` to launch Neovim with your configuration instead of a clean one.

## Uninstall

Close the walkthrough, run `sh install.sh remove` from `omp-teach`, then run `/reload` in OMP. Restart Neovim to unload the Lua module if it was already loaded. The source files remain in the repository.
# omp-teach
