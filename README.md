# omp-teach

Walk through unfamiliar code without leaving Neovim. Oh My Pi (OMP) traces a real code path, highlights each step in the source, and answers follow-up questions in the editor.

## Install

Tested on macOS with OMP 19.8.15 and Neovim 0.12.4. Put `nvim` on your `PATH` and enable skills and `skills.enableSkillCommands` in OMP.

```sh
git clone https://github.com/P4ll/omp-teach.git
cd omp-teach
sh install.sh
```

Run `/reload` in OMP or start a new session. The installer links to this checkout, so keep it in place.

## Try it

Run `omp` from a project root (or from `example/` in this checkout), then enter:

```text
/skill:teach Trace a login request from input to response.
```

| Key | Action |
| --- | --- |
| Enter / Backspace | Next / previous step |
| Tab | Pick a step |
| `?` | Ask a follow-up question |
| `g` | Walk through a call under the cursor in the source window |
| `f` | Request a code change |
| `c` | Focus the source; `Ctrl-W j` returns to the panel |
| `q` | Close the walkthrough |

The source window shows the current file above the code. The `f` button shows edit status and how many requests are queued (`+N`). In Orca, the first edit opens a pane beside OMP with the edit agent's live tool activity, results, and walkthrough file changes. It is a view of the same worker, not a second edit session. If the pane is unavailable, recent activity and the current file appear above the OMP prompt instead.

After closing Teach, run `/teach-resume` in the same OMP session to reopen the last walkthrough at the same step with its nested routes and answers. No save or model call is needed. To keep a walkthrough across OMP sessions, use `/teach-save` and `/teach-list`; `/teach-resume <id>` opens that saved version. If the current session has no walkthrough to reopen, `/teach-resume` opens the latest saved one. Browsing is read-only unless you explicitly request an edit.

## Uninstall

Close the walkthrough, run `sh install.sh remove` from the checkout, then run `/reload` in OMP. Restart Neovim if it already loaded Teach.
