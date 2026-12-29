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

The `f` button shows the edit status and how many requests are queued (`+N`), even while you read an answer or browse source. The panel shows why an edit is waiting and reports its result.

Use `/teach-save` to keep your place, `/teach-list` to find saved walkthroughs, and `/teach-resume` to reopen one. Browsing is read-only unless you explicitly request an edit.

## Uninstall

Close the walkthrough, run `sh install.sh remove` from the checkout, then run `/reload` in OMP. Restart Neovim if it already loaded Teach.
