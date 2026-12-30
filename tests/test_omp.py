"""Real OMP with a local scripted provider and a Unix-socket client instead of Neovim."""
from pathlib import Path
import tempfile

from omp_harness import open_harness
import omp_scenarios as scenarios


def socket_scenarios(harness):
    peer = scenarios.open_initial_route(harness)
    scenarios.ask_questions(harness, peer)
    scenarios.dive_and_disconnect(harness, peer)
    peer, original = scenarios.persist_and_reopen(harness, peer.route['id'])
    refresh = scenarios.verified_edit(harness, peer, original)
    scenarios.refresh_after_shell(harness, peer, refresh)
    scenarios.cancel_while_busy(harness, peer)
    scenarios.restart_session(harness, original)
    print('PASS: OMP, same-session reopen without saving, save/resume by ID, session isolation, verified edits and cancellation')

    peer = scenarios.start_partial_route(harness)
    updated_route = scenarios.cancel_partial_edits(harness, peer)
    scenarios.prepare_git(harness, original, updated_route)
    scenarios.git_review(harness)
    print('PASS: partial stream is atomic; active partial edit cancels in place; Git branch review uses committed diff and stays read-only')


def main():
    for in_orca in (False, True):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            with open_harness(Path(tmp).resolve(), in_orca) as harness:
                if in_orca:
                    scenarios.orca_activity(harness)
                else:
                    socket_scenarios(harness)


if __name__ == '__main__':
    main()
